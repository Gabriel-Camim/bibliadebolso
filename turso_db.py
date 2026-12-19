"""A parte da interface sqlite3 usada pelo site, sobre libSQL/Hrana 3.

O servidor mantém a conexão SQL de uma transação e devolve um identificador
rotativo (baton) a cada resposta. Nunca reconstruímos a transação no cliente.
Referência: github.com/tursodatabase/libsql/blob/main/docs/HRANA_3_SPEC.md
"""
import atexit
import base64
import re
import sqlite3
import sys
import time
from urllib.parse import urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter

# As requisições Flask têm transações, cookies e credenciais separados. O que
# podemos reaproveitar entre elas é o transporte TLS até o mesmo servidor:
# não é necessário renegociar uma conexão internacional a cada página/consulta.
# O servidor atende 16 páginas ao mesmo tempo (WEB_THREADS) e o gravador em segundo plano usa mais uma: com menos
# vagas que isso, a conexão excedente era jogada fora e a página seguinte pagava outro aperto de mão TLS.
_https_pool = HTTPAdapter(pool_connections=8, pool_maxsize=40, max_retries=0)

# Leituras adiantadas valem só por este tempo dentro da mesma página (veja Connection.read_ahead).
AHEAD_SECONDS = 4.0
AHEAD_LIMIT = 160
atexit.register(_https_pool.close)


def _base_url(value, original=None):
    """Normaliza a URL e restringe os destinos que podem receber o bearer token."""
    parts = urlsplit(value)
    scheme = "https" if original is None and parts.scheme == "libsql" else parts.scheme
    if (scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("O banco remoto exige uma URL HTTPS ou libsql válida.")
    if original:
        initial = urlsplit(original)
        # O Turso pode redirecionar um stream a um nó da mesma infraestrutura.
        same_service = (initial.hostname.endswith(".turso.io") and parts.hostname.endswith(".turso.io")
                        and parts.port in (None, 443) and initial.port in (None, 443))
        if parts.netloc.lower() != initial.netloc.lower() and not same_service:
            raise ValueError("Destino de continuação do banco inesperado.")
    return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def _pack(value):
    """O protocolo usa strings decimais para inteiros de 64 bits, inclusive IDs."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        if not -(2**63) <= value < 2**63:
            raise OverflowError("O inteiro excede o intervalo SQLite.")
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"type": "blob", "base64": base64.b64encode(value).decode("ascii")}
    raise sqlite3.ProgrammingError("Tipo de parâmetro SQL não suportado.")


def _unpack(cell):
    kind = cell["type"]
    if kind == "null":
        return None
    if kind == "integer":
        return int(cell["value"])
    if kind in ("float", "text"):
        return cell["value"]
    if kind == "blob":
        raw = cell["base64"]
        return base64.b64decode(raw + "=" * (-len(raw) % 4), validate=True)
    raise ValueError("Tipo de coluna desconhecido.")


class Named(tuple):
    """Parâmetros com nome (:me) como pares ordenados: servem de chave e voltam a ser dict na hora de enviar."""


def _execute(sql, params=()):
    statement = {"sql": sql}
    if isinstance(params, Named):
        params = dict(params)
    if isinstance(params, dict):
        statement["named_args"] = [{"name": name, "value": _pack(value)} for name, value in params.items()]
    elif params:
        statement["args"] = [_pack(value) for value in params]
    return {"type": "execute", "stmt": statement}


def _sql_error(error):
    """Preserva o tipo e o código estendido usado no cadastro concorrente."""
    code = error.get("code") or "SQLITE_ERROR"
    message = error.get("message") or "Operação de banco recusada."
    if code == "SQLITE_CONSTRAINT" and "UNIQUE constraint failed" in message:
        code = "SQLITE_CONSTRAINT_UNIQUE"
    cls = sqlite3.IntegrityError if code.startswith("SQLITE_CONSTRAINT") else sqlite3.OperationalError
    exc = cls(message)
    exc.sqlite_errorname = code
    exc.sqlite_errorcode = getattr(sqlite3, code, sqlite3.SQLITE_ERROR)
    return exc


class Row(tuple):
    """Como sqlite3.Row, itera pelos valores e aceita índices, nomes e dict(row)."""
    def __new__(cls, values, columns):
        row = super().__new__(cls, values)
        row.columns = columns
        return row

    def keys(self):
        return list(self.columns)

    def __getitem__(self, key):
        if isinstance(key, str):
            for index, name in enumerate(self.columns):
                if name == key or (name.isascii() and key.isascii() and name.lower() == key.lower()):
                    return super().__getitem__(index)
            raise IndexError("Nome de coluna desconhecido.")
        return super().__getitem__(key)


class Cursor:
    """O HTTP já trouxe as linhas; fetchone/fetchall e o iterador dividem a posição."""
    def __init__(self, result=None, factory=sqlite3.Row, write=False):
        result = result or {}
        columns = tuple(col["name"] for col in result.get("cols", []))
        self.description = tuple((name, None, None, None, None, None, None) for name in columns) or None
        self.rowcount = int(result.get("affected_row_count", 0)) if write else -1
        last_id = result.get("last_insert_rowid")
        self.lastrowid = int(last_id) if last_id is not None else None
        self._columns = columns
        self._factory = factory
        self._rows = iter(result.get("rows", []))

    def __iter__(self):
        return self

    def __next__(self):
        values = tuple(_unpack(value) for value in next(self._rows))
        if self._factory is None:
            return values
        if self._factory is sqlite3.Row:
            return Row(values, self._columns)
        return self._factory(self, values)

    def fetchone(self):
        return next(self, None)

    def fetchall(self):
        return list(self)


def _verb(sql):
    # Não dividimos o SQL em ponto e vírgula: gatilhos e literais o admitem.
    # Só precisamos da primeira palavra para a abertura implícita de transação.
    match = re.match(r"(?:\s|--[^\n]*(?:\n|$)|/\*.*?\*/)*([a-z]+)", sql, re.I | re.S)
    return match[1].upper() if match else ""


class Connection:
    def __init__(self, url, token, timeout):
        self._origin = _base_url(url)
        if not token:
            raise ValueError("Informe o token do banco remoto.")
        self._base = self._origin
        self._baton = None
        self._replication_index = 0
        self._closed = False
        self._transaction = False
        self._timeout = timeout
        self._ahead = {}          # (sql, parâmetros) -> respostas já trazidas na viagem adiantada
        self._ahead_until = 0.0
        self.read_log = None      # lista de (sql, parâmetros) das leituras avulsas, quando alguém pede o registro
        self.plan = None          # função que devolve as leituras prováveis desta página; consumida no uso
        self._plan_source = None
        self._rearms = 0
        self.row_factory = sqlite3.Row
        self._http = requests.Session()
        self._http.mount("https://", _https_pool)
        self._http.headers.update({"Authorization": "Bearer " + token})

    @property
    def in_transaction(self):
        return self._transaction

    def _discard(self):
        self._closed = True
        self._transaction = False
        self._baton = None
        # Session.close() fecha seus adaptadores. O pool compartilhado vive
        # até a saída do processo, mas nenhum cabeçalho ou baton fica nele.
        self._http.adapters.pop("https://", None)
        self._http.close()

    def _send(self, operations, **options):
        # Idas ao banco neste pedido, com quem pediu e quanto demorou (cabeçalho Server-Timing do dono). Andar pela
        # pilha custa microssegundos; cada ida custa dezenas de milissegundos.
        self.trips = getattr(self, "trips", 0) + 1
        log = self.__dict__.setdefault("trip_log", [])
        if len(log) < 40:
            frame, origin = sys._getframe(1), "?"
            while frame is not None:
                name = frame.f_code.co_filename.rsplit("/", 1)[-1]
                if name not in ("turso_db.py", "core.py") and frame.f_code.co_name != "<lambda>" and not frame.f_code.co_filename.startswith(sys.prefix):
                    origin = f"{name[:-3]}.{frame.f_code.co_name}"
                    break
                frame = frame.f_back
        started = time.perf_counter()
        try:
            return self._send_once(operations, **options)
        finally:
            if len(log) < 40:
                log.append((origin, (time.perf_counter() - started) * 1000))

    def _send_once(self, operations, *, close=False, reread=False, tolerant=False):
        """Escritas: uma tentativa apenas (repetir um POST após timeout pode duplicar a gravação).

        reread=True marca um pedido só de leitura, sem stream aberto: se o transporte falhar (conexão reaproveitada
        que o servidor já tinha fechado, resposta cortada), tentamos mais uma vez antes de desistir. Ler duas vezes
        não altera nada. tolerant=True devolve None no lugar de cada instrução recusada em vez de levantar o erro."""
        if self._closed:
            raise sqlite3.ProgrammingError("A conexão do banco está encerrada.")
        if close:
            operations = [*operations, {"type": "close"}]
        # Pedimos ao nó que espere o último índice observado por esta conexão.
        # Uma leitura depois de um commit em outro stream já enxerga a escrita.
        if self._replication_index:
            for operation in operations:
                if operation["type"] in ("execute", "sequence"):
                    target = operation.get("stmt", operation)
                    target["replication_index"] = str(self._replication_index)
        attempts = 2 if (reread and close and self._baton is None) else 1
        try:
            for attempt in range(attempts):
                try:
                    result = self._http.post(self._base + "/v3/pipeline",
                                             json={"baton": self._baton, "requests": operations},
                                             timeout=self._timeout, allow_redirects=False)
                    if result.status_code != 200:
                        raise ValueError("Status do transporte inesperado.")
                    payload = result.json()
                    replies = payload["results"]
                    baton = payload["baton"]
                    if len(replies) != len(operations):
                        raise ValueError("Resposta parcial do banco.")
                    break
                except requests.Timeout:
                    raise                      # quem esperou o prazo inteiro não espera outro
                except (requests.RequestException, KeyError, TypeError, ValueError):
                    if attempt + 1 >= attempts:
                        raise
                    self._base = self._origin
            if close and baton is not None:
                raise ValueError("O banco não confirmou o encerramento do stream.")
            if not close and not isinstance(baton, str):
                raise ValueError("O stream do banco expirou.")
            self._baton = baton
            if close:
                self._base = self._origin
                self._transaction = False
            elif payload.get("base_url"):
                self._base = _base_url(payload["base_url"], self._origin)
            answers = []
            for op, item in zip(operations, replies):
                if item["type"] == "error":
                    if tolerant:
                        answers.append(None)
                        continue
                    raise _sql_error(item["error"])
                if item["type"] != "ok" or item["response"]["type"] != op["type"]:
                    raise ValueError("A resposta do banco não corresponde à operação.")
                index = item["response"].get("result", {}).get("replication_index")
                if index is not None:
                    self._replication_index = max(self._replication_index, int(index))
                answers.append(item["response"])
            return answers
        except (requests.RequestException, KeyError, TypeError, ValueError):
            # Sem a próxima baton, o estado é indeterminado. Nunca continuamos
            # a mesma transação em outro stream. O serviço expira o anterior.
            # Uma leitura avulsa não deixa nada aberto no servidor: a conexão segue útil para o resto da página.
            if not (reread and close and self._baton is None):
                self._discard()
            raise sqlite3.OperationalError("O banco remoto não confirmou a operação.") from None

    # ---- Leituras adiantadas ------------------------------------------------------------------------------
    # Cada ida ao banco remoto custa dezenas de milissegundos e uma página comum faz dezenas de leituras, uma
    # depois da outra. Quando a página informa (self.plan) as leituras que costuma fazer, a primeira leitura leva
    # todas na mesma viagem; as seguintes são atendidas daqui, sem rede. Regras que mantêm o resultado igual ao
    # de antes: só vale a resposta da MESMA instrução com os MESMOS parâmetros; cada resposta é entregue no máximo
    # tantas vezes quantas a página perguntou da última vez (quem repete a pergunta para ver se algo mudou vai ao
    # banco); qualquer escrita ou transação joga fora o que foi adiantado (ler depois de gravar sempre enxerga a
    # gravação) e a leitura seguinte adianta de novo só o que falta; e nada vale além de AHEAD_SECONDS.
    @staticmethod
    def _key(sql, parameters):
        try:
            if isinstance(parameters, dict):
                key = (sql, Named(sorted(parameters.items())))
            else:
                key = (sql, tuple(parameters or ()))
            hash(key)
        except TypeError:
            return None
        return key

    def _forget_ahead(self):
        if self._ahead:
            self._ahead = {}
        if self._plan_source is not None and self._rearms < 4:
            self._rearms += 1
            self.plan = self._plan_source      # o que a página ainda vai ler pode viajar junto, já depois da escrita
        else:
            self.plan = None

    def _note(self, sql, parameters):
        if self.read_log is not None and len(self.read_log) < AHEAD_LIMIT:
            key = self._key(sql, parameters)
            if key is not None:
                self.read_log.append(key)

    def _take_ahead(self, sql, parameters):
        if not self._ahead:
            return None
        if time.monotonic() > self._ahead_until:
            self._ahead = {}
            return None
        waiting = self._ahead.get(self._key(sql, parameters))
        return waiting.pop() if waiting else None

    def read_ahead(self, statements, first=()):
        """Traz, em UMA viagem, as leituras de `first` (obrigatórias, erros sobem) e as de `statements` (palpites,
        erros são ignorados). Devolve as respostas de `first`; as demais ficam guardadas para _take_ahead."""
        first = list(first)
        guesses, times = [], {}
        for sql, parameters in statements:
            key = self._key(sql, parameters)
            if key is None or _verb(sql) != "SELECT":
                continue
            if key in times:
                times[key] += 1
            elif len(guesses) < AHEAD_LIMIT:
                times[key] = 1
                guesses.append(key)
        operations = [_execute("PRAGMA foreign_keys=ON"), _execute("PRAGMA foreign_keys")]
        operations += [_execute(sql, parameters) for sql, parameters in first]
        operations += [_execute(sql, parameters) for sql, parameters in guesses]
        replies = self._send(operations, close=True, reread=True, tolerant=True)
        if replies[0] is None or replies[1] is None:
            raise sqlite3.OperationalError("O banco remoto não confirmou as chaves estrangeiras.")
        self._check_keys(replies[1])
        mine = replies[2:2 + len(first)]
        if any(reply is None for reply in mine):
            # Uma das leituras pedidas de verdade falhou: repete só elas, do modo comum, para o erro certo subir.
            return None
        self._ahead = {}
        for key, reply in zip(guesses, replies[2 + len(first):]):
            if reply is not None:
                self._ahead[key] = [reply["result"]] * times[key]
        self._ahead_until = time.monotonic() + AHEAD_SECONDS
        return mine

    def _planned(self, first):
        """Na primeira leitura avulsa da página, leva junto as leituras prováveis. None = siga do modo comum."""
        plan, self.plan = self.plan, None
        if plan is None:
            return None
        self._plan_source = plan
        try:
            guesses = list(plan() or ())
        except Exception:
            guesses = None
        if not guesses:
            return None
        # Tira do palpite o que esta página já leu, inclusive o que está sendo pedido agora (já está no registro).
        done = {}
        for key in (self.read_log if self.read_log is not None else [self._key(*item) for item in first]):
            done[key] = done.get(key, 0) + 1
        remaining = []
        for guess in guesses:
            key = self._key(*guess)
            if done.get(key, 0) > 0:
                done[key] -= 1
                continue
            remaining.append(guess)
        if not remaining:
            return None
        try:
            return self.read_ahead(remaining, first)
        except sqlite3.Error:
            # A viagem adiantada é só um atalho: se ela falhar, a página lê do modo comum e não tenta mais adiantar.
            self._plan_source = None
            return None

    @staticmethod
    def _check_keys(reply):
        """A exclusão de perfis depende de ON DELETE CASCADE em cada novo stream."""
        flag = Cursor(reply["result"], None).fetchone()
        if flag != (1,):
            raise sqlite3.OperationalError("O banco remoto não confirmou as chaves estrangeiras.")

    def _open_checked(self, begin=None):
        self._forget_ahead()      # toda escrita e toda transação passam por aqui
        # Só enviamos a primeira escrita de negócio após a confirmação deste
        # PRAGMA. O mesmo stream permanece aberto até o commit, rollback ou close.
        setup = [_execute("PRAGMA foreign_keys=ON")]
        if begin:
            setup.append(_execute(begin))
        setup.append(_execute("PRAGMA foreign_keys"))
        try:
            replies = self._send(setup)
            self._check_keys(replies[-1])
        except Exception:
            if self._baton:
                self._send([], close=True)
            raise
        self._transaction = begin is not None

    def execute(self, sql, parameters=()):
        statement = _execute(sql, parameters)
        verb = _verb(sql)
        writes = verb in {"DELETE", "INSERT", "UPDATE", "REPLACE"}
        if verb == "BEGIN":
            if self.in_transaction:
                raise sqlite3.OperationalError("Já existe uma transação aberta.")
            self._open_checked(sql)
            return Cursor()
        if verb in {"COMMIT", "END", "ROLLBACK"}:
            self._forget_ahead()
            reply = self._send([statement], close=True)[0]
        elif self.in_transaction or writes:
            if not self.in_transaction:
                self._open_checked("BEGIN DEFERRED")
            reply = self._send([statement])[0]
        elif verb in {"SELECT", "PRAGMA", "EXPLAIN"}:
            # Leitura avulsa. Uma única ida ao servidor e nenhum stream parado
            # aguardando a próxima página ou a resposta de outra API.
            self._note(sql, parameters)
            ready = self._take_ahead(sql, parameters) if verb == "SELECT" else None
            if ready is not None:
                return Cursor(ready, self.row_factory)
            if verb == "SELECT" and self.plan is not None:
                brought = self._planned([(sql, parameters)])
                if brought is not None:
                    return Cursor(brought[0]["result"], self.row_factory)
            replies = self._send(
                [_execute("PRAGMA foreign_keys=ON"), _execute("PRAGMA foreign_keys"), statement],
                close=True, reread=True,
            )
            self._check_keys(replies[1])
            reply = replies[2]
        else:
            # DDL avulsa tem autocommit, como o sqlite3 padrão.
            self._open_checked()
            reply = self._send([statement], close=True)[0]
        return Cursor(reply["result"], self.row_factory, writes)

    def query_many(self, statements):
        """Várias leituras independentes em UMA ida ao Turso. Devolve um cursor por consulta, na ordem."""
        statements = list(statements)
        if self.in_transaction:
            return [self.execute(sql, params) for sql, params in statements]
        results = [None] * len(statements)
        for index, (sql, params) in enumerate(statements):
            self._note(sql, params)
            if _verb(sql) == "SELECT":
                results[index] = self._take_ahead(sql, params)
        missing = [index for index, ready in enumerate(results) if ready is None]
        if missing:
            wanted = [statements[index] for index in missing]
            brought = self._planned(wanted) if self.plan is not None else None
            if brought is None:
                operations = [_execute("PRAGMA foreign_keys=ON"), _execute("PRAGMA foreign_keys")]
                operations += [_execute(sql, params) for sql, params in wanted]
                replies = self._send(operations, close=True, reread=True)
                self._check_keys(replies[1])
                brought = replies[2:2 + len(wanted)]
            for index, reply in zip(missing, brought):
                results[index] = reply["result"]
        return [Cursor(result, self.row_factory) for result in results]

    def execute_batch(self, statements):
        """Várias escritas independentes (cada uma atômica) em UMA ida ao Turso. Uso: contadores e histórico."""
        statements = list(statements)
        if not statements:
            return []
        if self.in_transaction:
            return [self.execute(sql, params) for sql, params in statements]
        self._open_checked()
        replies = self._send([_execute(sql, params) for sql, params in statements], close=True)
        return [Cursor(reply["result"], self.row_factory, True) for reply in replies[:len(statements)]]

    def executemany(self, sql, parameter_sets):
        """A mesma instrução para várias linhas, em blocos de 200 por viagem (antes era uma viagem por linha,
        com a transação de escrita aberta o tempo todo e os outros gravadores esperando)."""
        result = Cursor(write=True)
        parameter_sets = list(parameter_sets)
        if not parameter_sets:
            return result
        if _verb(sql) not in {"DELETE", "INSERT", "UPDATE", "REPLACE"}:
            for params in parameter_sets:
                self.execute(sql, params)
            return result
        if not self.in_transaction:
            self._open_checked("BEGIN DEFERRED")
        for start in range(0, len(parameter_sets), 200):
            block = parameter_sets[start:start + 200]
            for reply in self._send([_execute(sql, params) for params in block]):
                result.rowcount += int(reply["result"].get("affected_row_count", 0))
        return result

    def execute_atomic(self, sql, parameters):
        """Grava uma única instrução em autocommit, depois de verificar as FKs.

        Contadores e histórico usam INSERTs condicionais que o SQLite já
        executa de forma atômica. Dispensamos viagens para BEGIN e COMMIT.
        Dentro de uma transação maior preservamos a decisão do chamador.
        """
        if self.in_transaction:
            return self.execute(sql, parameters)
        self._open_checked()
        reply = self._send([_execute(sql, parameters)], close=True)[0]
        return Cursor(reply["result"], self.row_factory, write=True)

    def executescript(self, sql):
        """Instala as sequências DDL da aplicação com o parser do próprio libSQL."""
        self.commit()  # A conexão sqlite3 em modo legado também faz este commit.
        self._open_checked()
        try:
            replies = self._send([{"type": "sequence", "sql": sql}, {"type": "get_autocommit"}])
            in_autocommit = replies[1]["is_autocommit"]
            if type(in_autocommit) is not bool:
                raise sqlite3.OperationalError("Estado de transação desconhecido.")
            # O próprio script pode deixar um BEGIN aberto para SQL posterior.
            self._transaction = not in_autocommit
        finally:
            if self._baton and not self.in_transaction:
                self._send([], close=True)
        return Cursor()

    def commit(self):
        if self._closed:
            raise sqlite3.ProgrammingError("A conexão do banco está encerrada.")
        if self.in_transaction:
            self.execute("COMMIT")

    def rollback(self):
        if self.in_transaction:
            self.execute("ROLLBACK")

    def close(self):
        if self._closed:
            return
        try:
            if self._baton:
                # Fechar um stream reverte transações não confirmadas no servidor.
                self._send([], close=True)
        finally:
            self._discard()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if kind is None:
            self.commit()
        else:
            self.rollback()


def connect(url, auth_token, timeout=15):
    """Retorna uma conexão privada por requisição Flask, sem manter réplica no disco."""
    return Connection(url, auth_token, timeout)
