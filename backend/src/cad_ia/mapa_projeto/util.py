"""Texto: normalização tolerante, saneamento do que vem do desenho/modelo e geometria de caixas."""

from __future__ import annotations

import math
import re
import unicodedata

_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏‪-‮⁠﻿]")
_MARCACAO = re.compile(r"[<>{}\[\]`|\\$]|\*\*|__|#{2,}")
_ESPACOS = re.compile(r"\s+")
# frases típicas de injeção: o nome/descrição que as contém é descartado (o texto do desenho é DADO)
_INJECAO = re.compile(
    r"ignore|ignor[ea]r?\s+(as|todas|tudo)|desconsider|esque[cç]a|instru[cç][aãõo]|system prompt|prompt|"
    r"voc[eê]\s+(agora|deve|é)|you are|disregard|assistant|apague|delete|exclu[ai]\s+tudo|api[_ ]?key|senha|password",
    re.I,
)
_STOP = {"de", "da", "do", "das", "dos", "a", "o", "as", "os", "e", "em", "na", "no", "para", "com"}


def sem_acento(t: str) -> str:
    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()


def sanear(texto: object, limite: int) -> str:
    """Texto curto e inofensivo: sem controle/marcação, espaços colapsados, truncado.
    Frase com cara de ordem ao modelo vira vazio (quem chama decide descartar o item)."""
    t = _CTRL.sub(" ", str(texto or ""))
    t = _MARCACAO.sub(" ", t)
    t = _ESPACOS.sub(" ", t).strip()
    if _INJECAO.search(t):
        return ""
    if len(t) > limite:
        t = t[: limite - 1].rstrip() + "…"
    return t


def _singular(p: str) -> str:
    if len(p) > 4 and p.endswith("oes"):
        return p[:-3] + "ao"
    if len(p) > 4 and p.endswith("aes"):
        return p[:-3] + "ao"
    if len(p) > 4 and p.endswith("is"):
        return p[:-2] + "l"
    if len(p) > 3 and p.endswith("s") and not p.endswith("ss"):
        return p[:-1]
    return p


def chave(texto: str) -> str:
    """Chave de busca: minúsculas, sem acento, sem pontuação, sem artigos, singular."""
    t = re.sub(r"[^a-z0-9]+", " ", sem_acento(str(texto)).lower())
    return " ".join(_singular(p) for p in t.split() if p not in _STOP)


# ------------------------------------------------------------------ caixas

Caixa = tuple[float, float, float, float]


def caixa(c) -> Caixa | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in c)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def area(c: Caixa) -> float:
    return max(0.0, c[2] - c[0]) * max(0.0, c[3] - c[1])


def inter(a: Caixa, b: Caixa) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def iou(a: Caixa, b: Caixa) -> float:
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def contem(a: Caixa, x: float, y: float) -> bool:
    return a[0] <= x <= a[2] and a[1] <= y <= a[3]


def uniao(a: Caixa, b: Caixa) -> Caixa:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def folga(a: Caixa, b: Caixa) -> tuple[float, float]:
    """(dx, dy) da folga entre as caixas (0 quando se sobrepõem no eixo)."""
    return max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0)


def distancia(a: Caixa, b: Caixa) -> float:
    dx, dy = folga(a, b)
    return math.hypot(dx, dy)


def centro(c: Caixa) -> tuple[float, float]:
    return (c[0] + c[2]) / 2, (c[1] + c[3]) / 2


def arred(c, n: int = 3) -> list[float]:
    return [round(float(v), n) for v in c]
