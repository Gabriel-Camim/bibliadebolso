"""Índice vetorial das trilhas para o estudo com IA.

Cada dia de cada trilha vira um documento (título, contexto, ensinamento e prática). O vetor é o mesmo TF-IDF da Bíblia
(corpus._words): cada dimensão é uma palavra, o peso é (1 + log tf) × idf, e a busca é a similaridade cosseno. O índice é
montado na memória na primeira consulta: são poucas centenas de dias e o conteúdo só muda com um novo deploy.
"""
import math
from collections import Counter

import corpus

_INDEX = None
MIN_SCORE = 0.12


def _document(plan, number, reading):
    extra = reading.extra or {}
    teaching = extra.get("ensinamento") or []
    parts = [plan.title, reading.title, reading.context, *(teaching if isinstance(teaching, list) else [teaching]), reading.practice]
    text = "\n".join(p for p in parts if p)
    return {"slug": plan.slug, "day": number, "reference": f"Trilha “{plan.title}”, dia {number}: {reading.title}",
            "text": text, "summary": (reading.context or "")[:600]}


def _build():
    from reading_plans import PLANS
    docs = [_document(plan, n, r) for plan in PLANS.values() for n, r in enumerate(plan.readings, start=1)]
    df = Counter()
    vectors = []
    for doc in docs:
        tf = Counter(corpus._words(doc["text"]))
        vectors.append(tf)
        df.update(tf.keys())
    total = len(docs) or 1
    idf = {word: math.log((1 + total) / (1 + n)) + 1 for word, n in df.items()}
    for doc, tf in zip(docs, vectors):
        weights = {w: (1 + math.log(n)) * idf[w] for w, n in tf.items()}
        norm = math.sqrt(sum(v * v for v in weights.values())) or 1
        doc["vector"] = {w: v / norm for w, v in weights.items()}
    return {"docs": docs, "idf": idf}


def search(query, limit=2):
    """Os dias de trilha mais próximos da pergunta, com nota mínima para não trazer ruído."""
    global _INDEX
    if _INDEX is None:
        _INDEX = _build()
    tf = Counter(corpus._words(query or ""))
    weights = {w: (1 + math.log(n)) * _INDEX["idf"][w] for w, n in tf.items() if w in _INDEX["idf"]}
    norm = math.sqrt(sum(v * v for v in weights.values()))
    if not norm:
        return []
    scored = []
    for doc in _INDEX["docs"]:
        score = sum(v / norm * doc["vector"].get(w, 0) for w, v in weights.items())
        if score >= MIN_SCORE:
            scored.append((score, doc))
    scored.sort(key=lambda s: -s[0])
    return [{"slug": d["slug"], "day": d["day"], "reference": d["reference"], "text": d["summary"], "score": round(s, 3)}
            for s, d in scored[:limit]]
