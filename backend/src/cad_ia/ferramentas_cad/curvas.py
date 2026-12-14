"""Geometria 2D das ferramentas de CAD: primitivas (segmento e arco), interseções, aparar,
estender, offset e concordância. Funções puras sobre tuplas, sem ezdxf (exceto `primitivas_de`).

Primitiva:
- `Seg(p0, p1)`: segmento de reta; ponto(t) = p0 + t (p1 - p0), t em [0, 1].
- `Arco(c, r, a0, varredura)`: arco com ângulo inicial `a0` e varredura com sinal (graus;
  positivo = anti-horário); ponto(t) = c + r (cos, sin)(a0 + t varredura).
Um caminho é uma lista de primitivas encadeadas; o parâmetro T = índice + t.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Union

P = tuple[float, float]
EPS = 1e-9


@dataclass(frozen=True)
class Seg:
    p0: P
    p1: P

    def ponto(self, t: float) -> P:
        return (self.p0[0] + t * (self.p1[0] - self.p0[0]), self.p0[1] + t * (self.p1[1] - self.p0[1]))

    @property
    def comprimento(self) -> float:
        return math.dist(self.p0, self.p1)

    def tangente(self, t: float) -> P:
        return _unit((self.p1[0] - self.p0[0], self.p1[1] - self.p0[1]))


@dataclass(frozen=True)
class Arco:
    c: P
    r: float
    a0: float  # graus
    varredura: float  # graus, com sinal

    def angulo(self, t: float) -> float:
        return self.a0 + t * self.varredura

    def ponto(self, t: float) -> P:
        a = math.radians(self.angulo(t))
        return (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))

    @property
    def p0(self) -> P:
        return self.ponto(0.0)

    @property
    def p1(self) -> P:
        return self.ponto(1.0)

    @property
    def comprimento(self) -> float:
        return abs(math.radians(self.varredura)) * self.r

    def tangente(self, t: float) -> P:
        a = math.radians(self.angulo(t))
        s = 1.0 if self.varredura >= 0 else -1.0
        return (-math.sin(a) * s, math.cos(a) * s)


Prim = Union[Seg, Arco]


class ErroGeometria(ValueError):
    pass


# ---------------------------------------------------------------- utilidades


def _unit(v: P) -> P:
    n = math.hypot(*v)
    if n < EPS:
        raise ErroGeometria("segmento de comprimento zero")
    return (v[0] / n, v[1] / n)


def _cross(a: P, b: P) -> float:
    return a[0] * b[1] - a[1] * b[0]


def _sub(a: P, b: P) -> P:
    return (a[0] - b[0], a[1] - b[1])


def _ang(c: P, p: P) -> float:
    return math.degrees(math.atan2(p[1] - c[1], p[0] - c[0]))


def tol_de(prims: Iterable[Prim]) -> float:
    tam = max((p.comprimento for p in prims), default=1.0)
    return max(tam * 1e-9, 1e-12)


def arco_de_bulge(p0: P, p1: P, bulge: float) -> Prim:
    """Segmento de polilinha com bulge (tan(θ/4), positivo = anti-horário) como Arco."""
    if abs(bulge) < 1e-12:
        return Seg(p0, p1)
    theta = 4.0 * math.atan(bulge)
    corda = math.dist(p0, p1)
    if corda < EPS:
        return Seg(p0, p1)
    r = corda / (2.0 * math.sin(abs(theta) / 2.0))
    meio = ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2)
    d = _unit(_sub(p1, p0))
    normal = (-d[1], d[0])  # esquerda da corda
    h = r * math.cos(theta / 2.0)  # distância com sinal do meio da corda ao centro
    s = 1.0 if theta > 0 else -1.0
    c = (meio[0] + normal[0] * h * s, meio[1] + normal[1] * h * s)
    return Arco(c, r, _ang(c, p0), math.degrees(theta))


def bulge_de(p: Prim) -> float:
    if isinstance(p, Seg):
        return 0.0
    return math.tan(math.radians(p.varredura) / 4.0)


def caminho_de_polilinha(pontos: list, bulges: list | None, fechada: bool) -> list[Prim]:
    pts = [(float(x), float(y)) for x, y, *_ in pontos]
    bul = list(bulges or [0.0] * len(pts))
    n = len(pts)
    prims: list[Prim] = []
    for i in range(n if fechada else n - 1):
        a, b = pts[i], pts[(i + 1) % n]
        if math.dist(a, b) < EPS:
            continue
        prims.append(arco_de_bulge(a, b, bul[i] if i < len(bul) else 0.0))
    return prims


def polilinha_de_caminho(prims: list[Prim], fechada: bool) -> tuple[list[list[float]], list[float]]:
    """Primitivas encadeadas -> (pontos, bulges) de LWPOLYLINE."""
    if not prims:
        return [], []
    pontos = [list(p.p0) for p in prims]
    bulges = [bulge_de(p) for p in prims]
    if not fechada:
        pontos.append(list(prims[-1].p1))
        bulges.append(0.0)
    return pontos, bulges


# ---------------------------------------------------------------- caminho a partir da geometria do contrato


def caminho_de_geometria(tipo: str, g: dict) -> tuple[list[Prim], bool]:
    """(primitivas, fechado) para LINE, ARC, CIRCLE, LWPOLYLINE/POLYLINE (geometria do contrato)."""
    if tipo == "LINE":
        return [Seg(tuple(g["inicio"]), tuple(g["fim"]))], False
    if tipo == "ARC":
        a0, a1 = float(g["angulo_inicial"]), float(g["angulo_final"])
        return [Arco(tuple(g["centro"]), float(g["raio"]), a0, (a1 - a0) % 360.0 or 360.0)], False
    if tipo == "CIRCLE":
        return [Arco(tuple(g["centro"]), float(g["raio"]), 0.0, 360.0)], True
    if tipo in ("LWPOLYLINE", "POLYLINE") and "pontos" in g:
        return caminho_de_polilinha(g["pontos"], g.get("bulges"), bool(g.get("fechada"))), bool(g.get("fechada"))
    raise ErroGeometria(f"{tipo} não é linha, arco, círculo nem polilinha")


# ---------------------------------------------------------------- interseções


def _inter_retas(a0: P, a1: P, b0: P, b1: P) -> list[P]:
    d1, d2 = _sub(a1, a0), _sub(b1, b0)
    den = _cross(d1, d2)
    if abs(den) < 1e-12 * max(1.0, math.hypot(*d1) * math.hypot(*d2)):
        return []
    t = _cross(_sub(b0, a0), d2) / den
    return [(a0[0] + t * d1[0], a0[1] + t * d1[1])]


def _inter_reta_circ(a0: P, a1: P, c: P, r: float) -> list[P]:
    d = _sub(a1, a0)
    f = _sub(a0, c)
    a = d[0] ** 2 + d[1] ** 2
    if a < EPS * EPS:
        return []
    b = 2 * (f[0] * d[0] + f[1] * d[1])
    cc = f[0] ** 2 + f[1] ** 2 - r * r
    disc = b * b - 4 * a * cc
    if disc < -1e-12 * max(1.0, b * b):
        return []
    disc = max(disc, 0.0)
    s = math.sqrt(disc)
    ts = {(-b - s) / (2 * a), (-b + s) / (2 * a)}
    return [(a0[0] + t * d[0], a0[1] + t * d[1]) for t in ts]


def _inter_circs(c1: P, r1: float, c2: P, r2: float) -> list[P]:
    d = math.dist(c1, c2)
    if d < EPS or d > r1 + r2 + 1e-9 * (r1 + r2) or d < abs(r1 - r2) - 1e-9 * (r1 + r2):
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2 * d)
    h = math.sqrt(max(r1 * r1 - a * a, 0.0))
    m = (c1[0] + a * (c2[0] - c1[0]) / d, c1[1] + a * (c2[1] - c1[1]) / d)
    ox, oy = -(c2[1] - c1[1]) * h / d, (c2[0] - c1[0]) * h / d
    if h < 1e-12:
        return [m]
    return [(m[0] + ox, m[1] + oy), (m[0] - ox, m[1] - oy)]


def inter_suportes(a: Prim, b: Prim) -> list[P]:
    """Interseções das curvas de suporte (reta infinita / círculo completo)."""
    if isinstance(a, Seg) and isinstance(b, Seg):
        return _inter_retas(a.p0, a.p1, b.p0, b.p1)
    if isinstance(a, Seg):
        return _inter_reta_circ(a.p0, a.p1, b.c, b.r)  # type: ignore[union-attr]
    if isinstance(b, Seg):
        return _inter_reta_circ(b.p0, b.p1, a.c, a.r)
    return _inter_circs(a.c, a.r, b.c, b.r)


def parametro(p: Prim, q: P, para_tras: bool = False) -> float:
    """t do ponto q (na curva de suporte de p). Arcos: medido no sentido da varredura a partir do
    início, em [0, 360/|varredura|); com para_tras=True, no sentido contrário (t <= 0)."""
    if isinstance(p, Seg):
        d = _sub(p.p1, p.p0)
        n2 = d[0] ** 2 + d[1] ** 2
        return ((q[0] - p.p0[0]) * d[0] + (q[1] - p.p0[1]) * d[1]) / n2 if n2 > 0 else 0.0
    delta = (_ang(p.c, q) - p.a0) * (1 if p.varredura >= 0 else -1)
    delta %= 360.0
    if para_tras:
        delta = delta - 360.0 if delta > 1e-9 else 0.0
    if abs(p.varredura) >= 360.0 - 1e-9 and not para_tras:
        return delta / 360.0
    return delta / abs(p.varredura)


def contem(p: Prim, q: P, tol: float) -> bool:
    if isinstance(p, Seg):
        t = parametro(p, q)
        L = p.comprimento
        return -tol / max(L, EPS) <= t <= 1 + tol / max(L, EPS) and math.dist(p.ponto(min(max(t, 0), 1)), q) <= tol * 10
    if abs(math.dist(p.c, q) - p.r) > tol * 10 + p.r * 1e-9:
        return False
    if abs(p.varredura) >= 360.0 - 1e-9:
        return True
    t = parametro(p, q)
    folga = math.degrees(tol / max(p.r, EPS)) / abs(p.varredura)
    return t <= 1 + folga or t >= 360.0 / abs(p.varredura) - folga


def intersecoes(a: Iterable[Prim], b: Iterable[Prim], tol: float) -> list[P]:
    saida: list[P] = []
    bl = list(b)
    for pa in a:
        for pb in bl:
            for q in inter_suportes(pa, pb):
                if contem(pa, q, tol) and contem(pb, q, tol):
                    if all(math.dist(q, s) > tol * 10 for s in saida):
                        saida.append(q)
    return saida


def mais_perto(caminho: list[Prim], q: P) -> tuple[float, P, float]:
    """(T, ponto, distância) do ponto do caminho mais perto de q."""
    melhor = (0.0, caminho[0].p0, math.inf)
    for i, p in enumerate(caminho):
        if isinstance(p, Seg):
            t = min(max(parametro(p, q), 0.0), 1.0)
        else:
            t = parametro(p, q)
            if t > 1.0:  # fora do arco: a ponta mais perto
                t = 0.0 if math.dist(p.p0, q) < math.dist(p.p1, q) else 1.0
        pt = p.ponto(t)
        d = math.dist(pt, q)
        if d < melhor[2]:
            melhor = (i + t, pt, d)
    return melhor


def parametros_no_caminho(caminho: list[Prim], arestas: list[Prim], tol: float) -> list[float]:
    ts: list[float] = []
    for i, p in enumerate(caminho):
        for q in intersecoes([p], arestas, tol):
            t = parametro(p, q)
            if abs(p.varredura if isinstance(p, Arco) else 0) >= 360.0 - 1e-9:
                t = t % 1.0
            elif isinstance(p, Arco) and t > 1.0:
                # fora da varredura só por tolerância: está numa das pontas. No vértice inicial o
                # ângulo dá ~360° (t >> 1) e não pode virar o fim do arco
                t = 0.0 if math.dist(q, p.p0) <= math.dist(q, p.p1) else 1.0
            t = min(max(t, 0.0), 1.0)
            ts.append(i + t)
    return sorted(set(round(t, 12) for t in ts))


def trecho(caminho: list[Prim], ta: float, tb: float) -> list[Prim]:
    """Primitivas entre T=ta e T=tb (ta < tb, ambos em [0, len])."""
    saida: list[Prim] = []
    n = len(caminho)
    i = int(math.floor(ta))
    while i < n and i < tb - 1e-12:
        p = caminho[i]
        t0 = max(ta - i, 0.0)
        t1 = min(tb - i, 1.0)
        if t1 - t0 > 1e-12:
            saida.append(_sub_prim(p, t0, t1))
        i += 1
    return saida


def _sub_prim(p: Prim, t0: float, t1: float) -> Prim:
    if isinstance(p, Seg):
        return Seg(p.ponto(t0), p.ponto(t1))
    return Arco(p.c, p.r, p.angulo(t0), p.varredura * (t1 - t0))


# ---------------------------------------------------------------- aparar


def aparar(caminho: list[Prim], fechado: bool, arestas: list[Prim], clique: P) -> list[list[Prim]]:
    """Remove o pedaço do caminho entre as interseções vizinhas ao clique. Devolve os pedaços que
    ficam (0, 1 ou 2 caminhos abertos)."""
    tol = tol_de(caminho)
    ts = parametros_no_caminho(caminho, arestas, tol)
    n = float(len(caminho))
    tp, _pt, _d = mais_perto(caminho, clique)
    if fechado:
        ts = sorted({t % n for t in ts})
        if len(ts) < 2:
            raise ErroGeometria("um contorno fechado precisa ser cortado por ao menos duas interseções")
        antes = [t for t in ts if t < tp]
        depois = [t for t in ts if t > tp]
        lo = antes[-1] if antes else ts[-1]
        hi = depois[0] if depois else ts[0]
        # o que fica vai de hi até lo, dando a volta
        if hi < lo:
            return [trecho(caminho, hi, lo)]
        return [trecho(caminho, hi, n) + trecho(caminho, 0.0, lo)]
    internos = [t for t in ts if 1e-9 < t < n - 1e-9]
    lo = max((t for t in internos if t < tp - 1e-9), default=None)
    hi = min((t for t in internos if t > tp + 1e-9), default=None)
    if lo is None and hi is None:
        raise ErroGeometria("nenhuma aresta de corte cruza esse objeto")
    pedacos = []
    if lo is not None:
        pedacos.append(trecho(caminho, 0.0, lo))
    if hi is not None:
        pedacos.append(trecho(caminho, hi, n))
    return [p for p in pedacos if p]


# ---------------------------------------------------------------- estender


def _ponta_estendida(p: Prim, arestas: list[Prim], no_fim: bool, tol: float) -> Prim | None:
    melhor: tuple[float, Prim] | None = None
    for aresta in arestas:
        for q in inter_suportes(p, aresta):
            if not contem(aresta, q, tol):
                continue
            if isinstance(p, Seg):
                t = parametro(p, q)
                if no_fim and t > 1 + 1e-9:
                    cand, chave = Seg(p.p0, q), t
                elif not no_fim and t < -1e-9:
                    cand, chave = Seg(q, p.p1), -t
                else:
                    continue
            else:
                if no_fim:
                    t = parametro(p, q)
                    if t <= 1 + 1e-9:
                        continue
                    cand, chave = Arco(p.c, p.r, p.a0, p.varredura * t), t
                else:
                    t = parametro(p, q, para_tras=True)
                    if t >= -1e-9:
                        continue
                    novo_a0 = p.a0 + p.varredura * t
                    cand, chave = Arco(p.c, p.r, novo_a0, p.varredura * (1 - t)), -t
                if abs(cand.varredura) >= 360.0:
                    continue
            if melhor is None or chave < melhor[0]:
                melhor = (chave, cand)
    return None if melhor is None else melhor[1]


def estender(caminho: list[Prim], arestas: list[Prim], clique: P) -> tuple[list[Prim], str]:
    """Estende a ponta (início ou fim) mais perto do clique até a primeira aresta."""
    if not caminho:
        raise ErroGeometria("objeto vazio")
    tol = tol_de(caminho)
    no_fim = math.dist(caminho[-1].p1, clique) <= math.dist(caminho[0].p0, clique)
    p = caminho[-1] if no_fim else caminho[0]
    novo = _ponta_estendida(p, arestas, no_fim, tol)
    if novo is None:
        raise ErroGeometria("nenhuma aresta limite no prolongamento dessa ponta")
    saida = list(caminho)
    saida[-1 if no_fim else 0] = novo
    return saida, "fim" if no_fim else "inicio"


# ---------------------------------------------------------------- offset


def lado(caminho: list[Prim], q: P) -> float:
    """+1 se q está à esquerda do caminho (no trecho mais perto), -1 à direita."""
    tp, pt, _d = mais_perto(caminho, q)
    i = min(int(tp), len(caminho) - 1)
    p = caminho[i]
    if isinstance(p, Seg):
        s = _cross(_sub(p.p1, p.p0), _sub(q, p.p0))
    else:
        dentro = math.dist(p.c, q) < p.r
        s = (1 if dentro else -1) * (1 if p.varredura > 0 else -1)
    if abs(s) < 1e-15:
        raise ErroGeometria("o ponto do lado está em cima do objeto; indique um ponto de um dos lados")
    return 1.0 if s > 0 else -1.0


def _deslocar(p: Prim, d: float) -> Prim:
    """d > 0: para a esquerda do sentido de percurso."""
    if isinstance(p, Seg):
        u = _unit(_sub(p.p1, p.p0))
        n = (-u[1] * d, u[0] * d)
        return Seg((p.p0[0] + n[0], p.p0[1] + n[1]), (p.p1[0] + n[0], p.p1[1] + n[1]))
    r = p.r - d if p.varredura > 0 else p.r + d
    if r <= EPS:
        raise ErroGeometria("distância maior que o raio de um arco: o offset desapareceria")
    return Arco(p.c, r, p.a0, p.varredura)


def _juncao(a: Prim, b: Prim, original: P) -> P:
    if math.dist(a.p1, b.p0) < 1e-9 * max(1.0, a.comprimento):
        return a.p1
    cands = inter_suportes(a, b)
    if cands:
        return min(cands, key=lambda q: math.dist(q, original))
    return ((a.p1[0] + b.p0[0]) / 2, (a.p1[1] + b.p0[1]) / 2)


def _reconstruir(prims: list[Prim], vertices: list[P], fechado: bool) -> list[Prim]:
    saida: list[Prim] = []
    n = len(prims)
    for i, p in enumerate(prims):
        a = vertices[i]
        b = vertices[(i + 1) % len(vertices)] if fechado else vertices[i + 1]
        if isinstance(p, Seg):
            saida.append(Seg(a, b))
        else:
            a0, a1 = _ang(p.c, a), _ang(p.c, b)
            if p.varredura > 0:
                v = (a1 - a0) % 360.0
            else:
                v = -((a0 - a1) % 360.0)
            if abs(v) < 1e-9 and abs(p.varredura) > 180:
                v = 360.0 if p.varredura > 0 else -360.0
            saida.append(Arco(p.c, math.dist(p.c, a), a0, v))
    del n
    return saida


def offset(caminho: list[Prim], fechado: bool, distancia: float, q_lado: P) -> list[Prim]:
    if distancia <= 0:
        raise ErroGeometria("a distância do offset precisa ser maior que zero")
    s = lado(caminho, q_lado)
    if len(caminho) == 1 and isinstance(caminho[0], Arco):
        return [_deslocar(caminho[0], s * distancia)]
    desl = [_deslocar(p, s * distancia) for p in caminho]
    n = len(desl)
    vertices: list[P] = []
    if fechado:
        for i in range(n):
            vertices.append(_juncao(desl[i - 1], desl[i], caminho[i].p0))
    else:
        vertices.append(desl[0].p0)
        for i in range(1, n):
            vertices.append(_juncao(desl[i - 1], desl[i], caminho[i].p0))
        vertices.append(desl[-1].p1)
    novo = _reconstruir(desl, vertices, fechado)
    _conferir_offset(caminho, novo, distancia)
    return novo


def _conferir_offset(caminho: list[Prim], novo: list[Prim], distancia: float) -> None:
    """Erro claro se algum trecho colapsou ou inverteu (offset para dentro maior que a largura)."""
    tol = tol_de(caminho) * 10
    for k, (a, b) in enumerate(zip(caminho, novo), start=1):
        if isinstance(a, Seg):
            d0, d1 = _sub(a.p1, a.p0), _sub(b.p1, b.p0)
            if math.hypot(*d1) <= tol or d0[0] * d1[0] + d0[1] * d1[1] <= 0:
                raise ErroGeometria(
                    f"distância {distancia:g} grande demais: o trecho {k} colapsaria ou inverteria "
                    "(o offset para esse lado não cabe na largura do objeto)"
                )
        elif (a.varredura > 0) != (b.varredura > 0) or abs(abs(b.varredura) - abs(a.varredura)) > 90.0:
            raise ErroGeometria(
                f"distância {distancia:g} grande demais: o arco do trecho {k} colapsaria ou inverteria"
            )


# ---------------------------------------------------------------- concordância (fillet)


def concordar_retas(l1: tuple[P, P], l2: tuple[P, P], raio: float, cliques: tuple[P | None, P | None] = (None, None)):
    """Concordância entre duas linhas. Devolve (nova_l1, nova_l2, arco|None).

    Fica de cada linha o lado do clique (ou, sem clique, a ponta mais longe da interseção)."""
    xs = _inter_retas(l1[0], l1[1], l2[0], l2[1])
    if not xs:
        raise ErroGeometria("as linhas são paralelas: não há canto para concordar")
    x = xs[0]

    def lado_mantido(linha: tuple[P, P], clique: P | None) -> tuple[P, P]:
        a, b = linha
        mais_longe = a if math.dist(a, x) >= math.dist(b, x) else b
        longe = mais_longe
        if clique is not None:
            d = _unit(_sub(b, a))

            def proj(p: P) -> float:
                return (p[0] - x[0]) * d[0] + (p[1] - x[1]) * d[1]

            tc = proj(clique)
            cands = [p for p in (a, b) if proj(p) * tc > 0]
            if cands:
                longe = max(cands, key=lambda p: math.dist(p, x))
        if math.dist(longe, x) < EPS:
            raise ErroGeometria("uma das linhas termina exatamente no canto e não tem o que manter")
        return longe, _unit(_sub(longe, x))

    far1, u1 = lado_mantido(l1, cliques[0])
    far2, u2 = lado_mantido(l2, cliques[1])
    if raio <= 0:
        return (far1, x), (far2, x), None
    cosang = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
    ang = math.acos(cosang)
    if ang < 1e-9 or abs(ang - math.pi) < 1e-9:
        raise ErroGeometria("as linhas estão alinhadas: não há canto para concordar")
    meio = ang / 2
    t = raio / math.tan(meio)
    if t > math.dist(far1, x) + 1e-9 or t > math.dist(far2, x) + 1e-9:
        raise ErroGeometria(f"raio grande demais para essas linhas (cabe no máximo {min(math.dist(far1, x), math.dist(far2, x)) * math.tan(meio):.6g})")
    t1 = (x[0] + u1[0] * t, x[1] + u1[1] * t)
    t2 = (x[0] + u2[0] * t, x[1] + u2[1] * t)
    bis = _unit((u1[0] + u2[0], u1[1] + u2[1]))
    dc = raio / math.sin(meio)
    c = (x[0] + bis[0] * dc, x[1] + bis[1] * dc)
    a1, a2 = _ang(c, t1), _ang(c, t2)
    if _cross(_sub(t1, c), _sub(t2, c)) > 0:
        arco = (c, raio, a1, a2)
    else:
        arco = (c, raio, a2, a1)
    return (far1, t1), (far2, t2), arco


def concordar_polilinha(
    pontos: list[P], bulges: list[float], fechada: bool, raio: float, origens: list | None = None
) -> tuple[list[P], list[float], int, int]:
    """Concorda todos os cantos entre trechos retos. Devolve (pontos, bulges, feitos, pulados).

    `origens` (opcional) recebe, para cada vértice novo, (índice do vértice original, "v" | "t1" |
    "t2"): serve para levar as larguras por vértice."""
    n = len(pontos)
    novos_p: list[P] = []
    novos_b: list[float] = []
    feitos = pulados = 0
    origem = origens if origens is not None else []
    for i in range(n):
        v = pontos[i]
        tem_ant = fechada or i > 0
        tem_prox = fechada or i < n - 1
        b_ant = bulges[i - 1] if tem_ant else 0.0
        b_prox = bulges[i] if i < len(bulges) else 0.0
        if not (tem_ant and tem_prox) or abs(b_ant) > 1e-12 or abs(b_prox) > 1e-12 or raio <= 0:
            novos_p.append(v)
            novos_b.append(b_prox)
            origem.append((i, "v"))
            continue
        a, c = pontos[i - 1], pontos[(i + 1) % n]
        try:
            u1, u2 = _unit(_sub(a, v)), _unit(_sub(c, v))
        except ErroGeometria:
            novos_p.append(v)
            novos_b.append(b_prox)
            origem.append((i, "v"))
            continue
        ang = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
        if ang < 1e-9 or abs(ang - math.pi) < 1e-9:
            novos_p.append(v)
            novos_b.append(b_prox)
            origem.append((i, "v"))
            continue
        t = raio / math.tan(ang / 2)
        # o trecho é dividido com o canto vizinho; numa ponta de polilinha aberta não há vizinho
        lim_ant = math.dist(a, v) if (not fechada and i - 1 == 0) else math.dist(a, v) / 2
        lim_prox = math.dist(c, v) if (not fechada and i + 1 == n - 1) else math.dist(c, v) / 2
        if t > lim_ant + 1e-9 or t > lim_prox + 1e-9:
            pulados += 1
            novos_p.append(v)
            novos_b.append(b_prox)
            origem.append((i, "v"))
            continue
        t1 = (v[0] + u1[0] * t, v[1] + u1[1] * t)
        t2 = (v[0] + u2[0] * t, v[1] + u2[1] * t)
        varredura = math.pi - ang  # ângulo de desvio
        giro = _cross(_sub(v, a), _sub(c, v))
        b = math.tan(varredura / 4) * (1 if giro > 0 else -1)
        novos_p += [t1, t2]
        novos_b += [b, b_prox]
        origem += [(i, "t1"), (i, "t2")]
        feitos += 1
    return novos_p, novos_b, feitos, pulados


# ---------------------------------------------------------------- medidas


def comprimento(caminho: list[Prim]) -> float:
    return sum(p.comprimento for p in caminho)


def area(caminho: list[Prim]) -> float:
    """Área (sem sinal) de um caminho fechado, inclusive com arcos."""
    soma = 0.0
    for p in caminho:
        a, b = p.p0, p.p1
        soma += _cross(a, b) / 2.0
        if isinstance(p, Arco):  # segmento circular entre a corda e o arco
            th = math.radians(p.varredura)
            soma += p.r * p.r * (th - math.sin(th)) / 2.0
    return abs(soma)
