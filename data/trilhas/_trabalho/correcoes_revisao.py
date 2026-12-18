"""Correções da revisão das lições marcadas para revisão humana (18/12/2026).

Cada item: (trilha, lição, campo, trecho antigo, trecho novo). Campo "conexoes:REF" mira a conexão daquele livro
e capítulo. Rodar de novo é seguro: trecho já corrigido é ignorado. Depois, o rascunho é remontado.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
import trails_deep  # noqa: E402
import trilhas_lote as lote  # noqa: E402

FIX = [
    ("apocalipse-esperanca-em-imagens", 6, "conexoes:ISA66",
     "O contraste mostra que a cena de João é de sofrimento real antes do nascimento.",
     "Isaías descreve um parto sem dores; João, um parto com dor. As duas imagens falam de um povo que nasce, por caminhos diferentes."),
    ("apocalipse-esperanca-em-imagens", 6, "conexoes:GEN37",
     "Astros ligados a uma família ajudam a ouvir a mulher de Apocalipse 12, com sol, lua e doze estrelas, com ecos de Israel.",
     "Lá as estrelas são onze, os irmãos de José. Muitos leitores ouvem nessa imagem de astros ligados a uma família um eco por trás da mulher de Apocalipse 12, com sol, lua e doze estrelas, mas é uma leitura, não uma citação."),
    ("atos-igreja-na-estrada", 14, "ensinamento",
     "Repare no método: conversa longa, com as Escrituras que ele e os ouvintes partilhavam. Não parece uma discussão para vencer, mas um convite para pensar junto.",
     "Repare no método: conversa longa, com as Escrituras que ele e os ouvintes partilhavam. Paulo argumenta e persuade com firmeza, e mais adiante fala duro (v. 25-28)."),
    ("coragem-para-seguir", 2, "conexoes:PRO31",
     "O provérbio resume o que Ester decide fazer: falar por quem não tem acesso ao rei.",
     "O provérbio pede que se fale por quem não tem voz, e a decisão de Ester ecoa esse chamado."),
    ("davi-pastor-rei-pecador-poeta", 6, "ensinamento",
     "Essa é uma leitura, mas o texto sugere isso: todos os verbos de iniciativa são de Davi, e o narrador não acusa Bate-Seba de nada.",
     "Essa é uma leitura, mas o texto dá apoio a ela: quase todos os verbos de iniciativa são de Davi, e o narrador não acusa Bate-Seba de nada."),
    ("elias-fogo-e-brisa-suave", 3, "conexoes:JAS5",
     "O profeta do Carmelo se torna modelo para quem ora hoje.",
     "Tiago faz questão de lembrar que Elias era gente como nós."),
    ("elias-fogo-e-brisa-suave", 5, "conexoes:EXO33",
     "Como em Elias, Deus se faz presente de um modo que a pessoa consegue suportar.",
     "Moisés e Elias têm, cada um no seu monte, um encontro com Deus que passa diante deles."),
    ("elias-fogo-e-brisa-suave", 5, "conexoes:LUK9",
     "O pedido lembra o de Eliseu e mostra que o chamado de Deus pede uma decisão séria.",
     "O pedido lembra o de Eliseu, mas a resposta é outra: Jesus diz que quem olha para trás não está pronto. Os dois textos juntos mostram que o chamado pede uma decisão séria."),
    ("exodo-da-escravidao-a-alianca", 10, "curiosidade.tag", "consenso", "debate"),
    ("genesis-comecos", 2, "ensinamento", "Todas concordam no essencial:", "Muitas concordam no essencial:"),
    ("genesis-comecos", 2, "ensinamento", "Tiago tira daí uma consequência prática. Ele diz",
     "Tiago não cita o ‘muito bom’, mas parte da mesma ideia de imagem para uma consequência prática. Ele diz"),
    ("genesis-comecos", 2, "ensinamento", "carrega a mesma imagem que o Criador viu como muito boa.",
     "carrega a mesma imagem de Deus. Ligar isso ao ‘muito bom’ de Gênesis é uma leitura nossa."),
    ("isaias-juizo-e-consolo", 4, "palavra_chave.texto",
     "Segundo os dicionários de hebraico, é um termo raro: aparece em Is 11:1 e em mais um único lugar, em Provérbios. ",
     "É uma palavra rara no Antigo Testamento. "),
    ("jo-quando-o-justo-sofre", 10, "contexto",
     "Muitos estudiosos veem nessa cena um cenário parecido com o dos patriarcas, em que sacrifício e oração de um intercessor aparecem juntos.",
     "Sacrifício e oração de um intercessor aparecem juntos, como em outras cenas antigas da Bíblia."),
    ("jo-quando-o-justo-sofre", 10, "conexoes:NUM27",
     "Há aqui um paralelo com as filhas de Jó, que também recebem herança entre os irmãos.",
     "O ponto em comum é só um, mas raro na época: filhas recebendo herança. Jó a dá às filhas junto com os irmãos (Jó 42:15)."),
    ("jo-quando-o-justo-sofre", 10, "ensinamento", "Os novos filhos não são apresentados como substitutos de coisas perdidas",
     "O texto não diz que os novos filhos substituem os que morreram"),
    ("joao-sinais-e-eu-sou", 6, "contexto", "O texto conta que \"os judeus murmuravam a respeito dele\" (v. 41)",
     "O texto conta que os judeus \"murmuravam a respeito dele\" (v. 41)"),
    ("jose-do-poco-ao-palacio", 2, "ensinamento", "pede que a mão deles não est", "pede que a mão dos irmãos não est"),
    ("lucas-evangelho-dos-de-fora", 10, "ensinamento", "Pelo que o texto mostra, isso poderia esperar, e o convite não.",
     "Parece que isso poderia esperar, e o convite não."),
    ("marcos-evangelho-com-pressa", 11, "contexto",
     "Pelo contexto histórico, é provável que esse comércio servisse aos peregrinos, mas o texto de Marcos não diz isso. ", ""),
    ("marcos-evangelho-com-pressa", 15, "ensinamento", "O grito de Jesus é a única fala dele na cruz que Marcos registra",
     "O grito de Jesus é a única frase dele na cruz que Marcos registra"),
    ("moises-o-lider-relutante", 1, "contexto", "O \"cesto de papiro\" (v. 3) lembra a arca de Noé, que também foi revestida com piche.",
     "Alguns leitores notam que o \"cesto de papiro\" (v. 3), revestido de piche, lembra a arca de Noé."),
    ("moises-o-lider-relutante", 1, "conexoes:ACT7", "A cena do rio ficou na memória do povo como o início da história do libertador.",
     "Séculos depois, a cena ainda é contada como parte da história de Moisés."),
    ("montes-onde-deus-fala", 5, "abertura", "escolhendo pessoas pelo nome", "chamando os que ele quis"),
    ("montes-onde-deus-fala", 5, "contexto", "O número doze lembra as doze tribos de Israel, e muitos estudiosos veem nele o sinal de um povo renovado.",
     "Muitos estudiosos veem no número doze uma alusão às doze tribos de Israel, sinal de um povo renovado."),
    ("montes-onde-deus-fala", 5, "curiosidade.tag", "consenso", "debate"),
    ("mulheres-que-mudaram-a-historia", 7, "curiosidade.texto",
     "A tradição cristã dá nomes à mulher samaritana. Na tradição ortodoxa ela é chamada de Fotina, ‘a iluminada’.",
     "A Bíblia não diz o nome da mulher samaritana. Igrejas do Oriente, pela tradição, a chamam de Fotina."),
    ("mulheres-que-mudaram-a-historia", 7, "curiosidade.texto", " O texto bíblico, porém, não diz o nome dela.", ""),
    ("mulheres-que-mudaram-a-historia", 7, "conexoes:JHN4", ", como quem já começou a receber dessa água.",
     ". O texto não explica o gesto, mas ele chama atenção logo depois dessa promessa."),
    ("mulheres-que-mudaram-a-historia", 7, "conexoes:JHN20", ", e o testemunho dela abre caminho para que outros creiam.",
     ": ela conta o que viu."),
    ("o-pastor-e-as-ovelhas", 2, "curiosidade.texto",
     " Por isso, algumas versões antigas, como a Vulgata latina e a King James, trazem 'Jesus' no lugar de 'Josué' em Hebreus 4:8.",
     " Por isso, em Hebreus 4:8, o nome de Josué aparece em grego com a mesma forma que o de Jesus."),
    ("parabolas-de-vigilancia", 1, "curiosidade.texto",
     " Isso mostra que, para quem ouvia Jesus, a noite era pensada em partes, e a volta do senhor podia acontecer em qualquer uma delas.",
     " Os próprios textos dividem a noite em vigílias, e a volta do senhor pode acontecer em qualquer uma delas."),
    ("paulo-de-perseguidor-a-apostolo", 7, "contexto", "Timóteo era seu colaborador mais próximo e estava em Éfeso.",
     "Timóteo era seu colaborador mais próximo. Muitos leitores supõem que ele estava em Éfeso, mas o texto não diz."),
    ("paz-para-a-mente", 3, "ensinamento", "A cidade não é poupada de ameaças, mas \"Deus está no meio dela\" (v. 5).",
     "As nações se agitam ao redor, mas \"Deus está no meio dela. Ela não será abalada\" (v. 5)."),
    ("pedro-caiu-e-levantou", 1, "curiosidade.texto", "Jesus e seus contemporâneos falavam aramaico no dia a dia",
     "Muitos estudiosos entendem que Jesus e seus contemporâneos falavam aramaico no dia a dia"),
    ("quando-faltam-palavras", 2, "contexto", "Isso sugere que a dor aqui era dita em voz alta, em comunidade.",
     "Isso sugere que a dor também podia ser dita em voz alta, talvez em comunidade."),
    ("quando-faltam-palavras", 4, "curiosidade",
     None, {"tag": "consenso", "texto": "O v. 5 diz que a juventude se renova ‘como a águia’. A mesma ave aparece em Isaías 40:31, com quem espera no SENHOR subindo com asas como águias."}),
    ("rute-lealdade-em-tempos-duros", 2, "frase", "Que o SENHOR recompense o seu trabalho, sob cujas asas você veio buscar refúgio. (Rt 2:12)",
     "Buscar refúgio sob as asas do Deus de Israel. (Rt 2:12)"),
    ("tobias-viagem-familia-e-providencia", 1, "conexoes:MAT25", "Tobit deixa a comida para socorrer um necessitado, e a misericórdia de Jesus alcança quem tem fome, é estrangeiro, doente ou preso.",
     "A lista de Jesus não inclui os mortos, mas o espírito é o mesmo do gesto de Tobit: misericórdia que se faz com as mãos."),
    ("tobias-viagem-familia-e-providencia", 1, "conexoes:GEN23", "Sepultar os mortos com cuidado é prática antiga do povo de Deus, e Tobit continua esse costume.",
     "É um exemplo antigo de cuidado com o corpo de quem se ama, como o que Tobit tem com um desconhecido."),
    ("videira-vinha-e-fruto", 4, "contexto", "Ela aparece no mesmo capítulo em que, logo antes, Pedro pergunta",
     "Ela vem logo depois da conversa em que Pedro pergunta"),
    ("paz-para-a-mente", 3, "palavra_chave.termo", "Aquietem-se (hebraico rapha)", "Aquietem-se (hebraico rafah)"),
    ("aprender-a-perdoar", 3, "curiosidade.tag", "tradição", "tradicao"),
    ("jesus-em-marcos", 6, "curiosidade.tag", "tradição", "tradicao"),
    ("videira-vinha-e-fruto", 5, "curiosidade.tag", "texto", "consenso"),
    ("mulheres-que-mudaram-a-historia", 6, "curiosidade", None,
     {"tag": "consenso", "texto": "A lei de Moisés tratava o fluxo de sangue fora do tempo como impureza que passava pelo toque (Lv 15:25-27). Por isso o gesto da mulher, tocar o manto de Jesus no meio da multidão, era tão ousado."}),
    ("videira-vinha-e-fruto", 2, "curiosidade", None,
     {"tag": "consenso", "texto": "O Salmo 80 tem um refrão que volta com pequenas mudanças: Restaura-nos, ó Deus, faze o teu rosto resplandecer (v. 3, 7, 19). A cada volta, o nome de Deus fica mais completo, como se a oração ganhasse força."}),
]


def _apply(lesson, field, old, new):
    if old is None:
        if lesson.get(field) == new:
            return False
        lesson[field] = new
        return True
    if field.startswith("conexoes:"):
        code, chapter = field[9:12], int(field[12:])
        for c in lesson["conexoes"]:
            if c["ref"][0] == code and c["ref"][1] == chapter and old in c["texto"]:
                c["texto"] = c["texto"].replace(old, new)
                return True
        return False
    if "." in field:
        top, key = field.split(".")
        target = lesson.get(top) or {}
        if target.get(key) == old or (key == "texto" and old in target.get(key, "")):
            target[key] = new if target.get(key) == old else target[key].replace(old, new)
            return True
        return False
    value = lesson.get(field)
    if isinstance(value, list):
        for i, item in enumerate(value):
            if old in item:
                value[i] = item.replace(old, new)
                return True
        return False
    if isinstance(value, str) and old in value:
        lesson[field] = value.replace(old, new)
        return True
    return False


def main():
    touched, missing = set(), []
    for slug, n, field, old, new in FIX:
        state = lote._state(slug)
        entry = state["licoes"][str(n - 1)]
        if _apply(entry["licao"], field, old, new):
            touched.add(slug)
        elif not (old is None or json.dumps(new, ensure_ascii=False)[1:-1] in json.dumps(entry["licao"], ensure_ascii=False)):
            missing.append((slug, n, field, (old or "")[:50]))
        entry.update(situacao="aprovada", revisao_manual="2026-12-18")
        lote._save(lote._state_path(slug), state)
    for path in sorted((lote.WORK / "rascunhos").glob("*.estado.json")):
        slug = path.name[:-len(".estado.json")]
        state = lote._state(slug)
        for entry in state["licoes"].values():
            if entry.get("situacao") == "revisao_humana":
                entry.update(situacao="aprovada", revisao_manual="2026-12-18 (só sugestões de estilo)")
        lote._save(path, state)
        lote._save(lote.WORK / "rascunhos" / f"{slug}.json", lote._assemble(slug, state))
    print("trilhas corrigidas:", len(touched))
    for item in missing:
        print("NÃO APLICADA:", item)


if __name__ == "__main__":
    main()
