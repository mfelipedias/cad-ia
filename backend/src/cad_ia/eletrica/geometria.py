"""Geometria simples sobre Entidade: comprimentos, pontos de referência e busca por vizinhança."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Iterator

from cad_ia.modelos import Caixa, Entidade


def _xy(p: Any) -> tuple[float, float] | None:
    try:
        return float(p[0]), float(p[1])
    except (TypeError, IndexError, ValueError, KeyError):
        return None


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def comprimento_arco_bulge(a: tuple[float, float], b: tuple[float, float], bulge: float) -> float:
    """Comprimento do segmento a->b de polilinha com bulge (tan de 1/4 do ângulo do arco)."""
    corda = _dist(a, b)
    if abs(bulge) < 1e-12 or corda == 0:
        return corda
    theta = 4.0 * math.atan(abs(bulge))
    raio = corda / (2.0 * math.sin(theta / 2.0))
    return raio * theta


def comprimento_polilinha(pontos: list, fechada: bool = False, bulges: list | None = None) -> float:
    pts = [p for p in (_xy(q) for q in pontos or []) if p is not None]
    if len(pts) < 2:
        return 0.0
    bs = list(bulges or [])
    total = 0.0
    n = len(pts)
    for i in range(n if fechada else n - 1):
        a, b = pts[i], pts[(i + 1) % n]
        total += comprimento_arco_bulge(a, b, float(bs[i]) if i < len(bs) and bs[i] else 0.0)
    return total


def varredura_arco(inicial: float, final: float) -> float:
    """Ângulo varrido (graus, anti-horário) de inicial até final; 0 vira 360."""
    v = (final - inicial) % 360.0
    return 360.0 if v == 0 else v


def comprimento(ent: Entidade) -> tuple[float | None, bool]:
    """(comprimento nas unidades do desenho, aproximado?). None se o tipo não tem comprimento."""
    g = ent.geometria or {}
    t = ent.tipo.upper()
    if t == "LINE":
        a, b = _xy(g.get("inicio")), _xy(g.get("fim"))
        return (_dist(a, b), False) if a and b else (None, False)
    if t in ("LWPOLYLINE", "POLYLINE"):
        return comprimento_polilinha(g.get("pontos", []), bool(g.get("fechada")), g.get("bulges")), False
    if t == "ARC":
        r = float(g.get("raio", 0.0))
        return r * math.radians(varredura_arco(float(g.get("angulo_inicial", 0)), float(g.get("angulo_final", 0)))), False
    if t == "CIRCLE":
        return 2 * math.pi * float(g.get("raio", 0.0)), False
    if t == "SPLINE":
        pts = g.get("pontos_ajuste") or g.get("pontos_controle") or []
        return comprimento_polilinha(pts, bool(g.get("fechada"))), True
    if t == "ELLIPSE":
        eixo = _xy(g.get("eixo_maior"))
        if not eixo:
            return None, False
        a = math.hypot(*eixo)
        b = a * float(g.get("razao", 1.0))
        h = ((a - b) / (a + b)) ** 2 if a + b else 0
        perimetro = math.pi * (a + b) * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h)))  # Ramanujan
        p0, p1 = float(g.get("param_inicial", 0.0)), float(g.get("param_final", 2 * math.pi))
        frac = ((p1 - p0) % (2 * math.pi)) / (2 * math.pi) or 1.0
        return perimetro * frac, True
    return None, False


def pontos_amostra(ent: Entidade) -> list[tuple[float, float]]:
    """Vértices e pontos médios dos segmentos (para achar textos perto de uma linha)."""
    g = ent.geometria or {}
    t = ent.tipo.upper()
    if t == "LINE":
        pts = [_xy(g.get("inicio")), _xy(g.get("fim"))]
    elif t in ("LWPOLYLINE", "POLYLINE", "SPLINE"):
        pts = [_xy(p) for p in (g.get("pontos") or g.get("pontos_ajuste") or g.get("pontos_controle") or [])]
    else:
        r = ponto_referencia(ent)
        return [r] if r else []
    pts = [p for p in pts if p]
    meios = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(pts, pts[1:])]
    return pts + meios


def centro_caixa(c: Caixa) -> tuple[float, float]:
    return (c.x0 + c.x1) / 2.0, (c.y0 + c.y1) / 2.0


def ponto_referencia(ent: Entidade) -> tuple[float, float] | None:
    g = ent.geometria or {}
    for chave in ("ponto", "centro"):
        p = _xy(g.get(chave))
        if p:
            return p
    if ent.tipo.upper() == "LINE":
        a, b = _xy(g.get("inicio")), _xy(g.get("fim"))
        if a and b:
            return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    pts = g.get("pontos")
    if isinstance(pts, list) and pts:
        p = _xy(pts[len(pts) // 2])
        if p:
            return p
    return centro_caixa(ent.caixa) if ent.caixa else None


def distancia_ponto_caixa(p: tuple[float, float], c: Caixa) -> float:
    dx = max(min(c.x0, c.x1) - p[0], 0.0, p[0] - max(c.x0, c.x1))
    dy = max(min(c.y0, c.y1) - p[1], 0.0, p[1] - max(c.y0, c.y1))
    return math.hypot(dx, dy)


def distancia_entidade(p: tuple[float, float], ent: Entidade) -> float:
    """Distância do ponto à caixa da entidade (ou ao ponto de referência, se não houver caixa)."""
    if ent.caixa is not None:
        return distancia_ponto_caixa(p, ent.caixa)
    r = ponto_referencia(ent)
    return _dist(p, r) if r else math.inf


def dentro_caixa(p: tuple[float, float], c: Caixa) -> bool:
    return min(c.x0, c.x1) <= p[0] <= max(c.x0, c.x1) and min(c.y0, c.y1) <= p[1] <= max(c.y0, c.y1)


def ponto_no_poligono(p: tuple[float, float], poligono: list) -> bool:
    """Ray casting; poligono = [[x, y], ...] (fechado implicitamente)."""
    x, y = p
    dentro = False
    pts = [q for q in (_xy(v) for v in poligono) if q]
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xc = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xc:
                dentro = not dentro
    return dentro


def area_perimetro(poligono: list) -> tuple[float, float]:
    pts = [q for q in (_xy(v) for v in poligono) if q]
    n = len(pts)
    if n < 3:
        return 0.0, 0.0
    area = 0.0
    per = 0.0
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        area += a[0] * b[1] - b[0] * a[1]
        per += _dist(a, b)
    return abs(area) / 2.0, per


class Grade:
    """Índice espacial por grade uniforme (consulta por raio)."""

    def __init__(self, tamanho: float):
        self.t = tamanho if tamanho > 0 else 1.0
        self.cels: dict[tuple[int, int], list[tuple[float, float, Any]]] = defaultdict(list)

    def inserir(self, x: float, y: float, item: Any) -> None:
        self.cels[(math.floor(x / self.t), math.floor(y / self.t))].append((x, y, item))

    def proximos(self, x: float, y: float, raio: float) -> Iterator[Any]:
        n = max(1, math.ceil(raio / self.t))
        cx, cy = math.floor(x / self.t), math.floor(y / self.t)
        for i in range(cx - n, cx + n + 1):
            for j in range(cy - n, cy + n + 1):
                for px, py, item in self.cels.get((i, j), ()):
                    yield item


def cadeia_mais_proxima(origem: tuple[float, float], pontos: list[tuple[float, float]]) -> float:
    """Comprimento do caminho guloso (vizinho mais próximo) que sai da origem e passa por todos os
    pontos. Estimativa grosseira do trajeto de um circuito; não é o traçado real dos eletrodutos."""
    restantes = list(pontos)
    atual = origem
    total = 0.0
    while restantes:
        i = min(range(len(restantes)), key=lambda k: _dist(atual, restantes[k]))
        total += _dist(atual, restantes[i])
        atual = restantes.pop(i)
    return total
