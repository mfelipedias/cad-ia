"""Geometria dos percursos: gerar as linhas de um percurso (eletroduto, eletrocalha...) a partir do
eixo e inferir o perfil (eixo + largura + linhas paralelas) a partir de entidades existentes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from shapely.geometry import LineString

from cad_ia.modelos_projeto.esquema import LinhaPerfil, ModeloPercurso

Pt = tuple[float, float]
_JOIN = {"vivo": 2, "chanfrado": 3, "arco": 1}


class ErroPercurso(ValueError):
    """Entrada que não dá para tratar (mensagem em português para o usuário/IA)."""


def _d(a: Pt, b: Pt) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def limpar(pontos) -> list[Pt]:
    saida: list[Pt] = []
    for p in pontos:
        q = (float(p[0]), float(p[1]))
        if not saida or _d(saida[-1], q) > 1e-9:
            saida.append(q)
    return saida


def deslocar(pontos: list[Pt], d: float, cantos: str = "vivo") -> list[Pt]:
    """Polilinha paralela à esquerda (d > 0) ou à direita (d < 0) do eixo, com cantos concordados."""
    if abs(d) < 1e-12:
        return list(pontos)
    r = LineString(pontos).offset_curve(d, join_style=_JOIN[cantos], mitre_limit=10.0, quad_segs=6)
    if r.is_empty or r.geom_type != "LineString":
        raise ErroPercurso("a largura é grande demais para esse trajeto (as bordas se cruzam nos cantos): "
                           "afaste os cantos ou use uma largura menor")
    cs = [(x, y) for x, y, *_ in r.coords]
    if _d(cs[0], pontos[0]) > _d(cs[-1], pontos[0]):
        cs.reverse()
    if not LineString(cs).is_simple:
        raise ErroPercurso("a largura é grande demais para esse trajeto (a borda interna se cruza): "
                           "afaste os cantos ou use uma largura menor")
    return cs


@dataclass
class Traco:
    camada: str
    pontos: list[Pt]
    perfil: LinhaPerfil | None = None  # None: linha sem propriedades próprias (tampa)
    papel: str = "linha"  # linha | tampa


@dataclass
class DesenhoPercurso:
    tracos: list[Traco] = field(default_factory=list)
    texto: dict | None = None  # {ponto, texto, rotacao, altura, camada}
    avisos: list[str] = field(default_factory=list)


def largura_do_pedido(m: ModeloPercurso, largura: float | None, variante: str | None) -> float:
    if largura is not None and variante:
        raise ErroPercurso("informe a largura OU a variante, não as duas")
    if variante:
        achada = next((v for k, v in m.variantes.items() if k.casefold() == variante.casefold()), None)
        if achada is None:
            disp = ", ".join(m.variantes) or "nenhuma variante cadastrada"
            raise ErroPercurso(f"variante {variante!r} não existe no modelo '{m.nome}' (disponíveis: {disp})")
        return float(achada)
    if largura is not None:
        if largura < 0:
            raise ErroPercurso("a largura não pode ser negativa")
        return float(largura)
    return float(m.largura)


def desenhar(m: ModeloPercurso, pontos, largura: float | None = None, variante: str | None = None,
             tampa: bool | None = None, texto: str | None = None, altura_texto: float = 0.0) -> DesenhoPercurso:
    eixo = limpar(pontos)
    if len(eixo) < 2:
        raise ErroPercurso("o percurso precisa de ao menos 2 pontos diferentes")
    L = largura_do_pedido(m, largura, variante)
    if L == 0 and any(abs(p.fator) > 1e-9 for p in m.perfil):
        raise ErroPercurso(f"o modelo '{m.nome}' tem largura; informe a largura ou uma variante")
    out = DesenhoPercurso()
    ext: dict[float, list[Pt]] = {}
    for p in m.perfil:
        pts = deslocar(eixo, p.fator * L / 2, m.cantos)
        out.tracos.append(Traco(p.camada, pts, p))
        ext[p.fator] = pts
    quer_tampa = (m.tampa == "reta") if tampa is None else tampa
    if quer_tampa and len(ext) >= 2:
        a, b = ext[min(ext)], ext[max(ext)]
        cam = next(p.camada for p in m.perfil if p.fator == min(ext))
        out.tracos.append(Traco(cam, [a[0], b[0]], None, "tampa"))
        out.tracos.append(Traco(cam, [a[-1], b[-1]], None, "tampa"))
    if texto:
        seg = max(range(len(eixo) - 1), key=lambda i: _d(eixo[i], eixo[i + 1]))
        p0, p1 = eixo[seg], eixo[seg + 1]
        ang = math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0]))
        if ang > 90 or ang <= -90:
            ang += 180 if ang <= -90 else -180
        h = (m.anotacao.altura if m.anotacao and m.anotacao.altura else 0) or altura_texto or 1.0
        rad = math.radians(ang)
        nx, ny = -math.sin(rad), math.cos(rad)
        dist = L / 2 + 0.6 * h
        meio = ((p0[0] + p1[0]) / 2 + nx * dist, (p0[1] + p1[1]) / 2 + ny * dist)
        cam = (m.anotacao.camada if m.anotacao and m.anotacao.camada else None) or m.perfil[0].camada
        out.texto = {"ponto": [meio[0] - math.cos(rad) * len(texto) * h * 0.3,
                               meio[1] - math.sin(rad) * len(texto) * h * 0.3],
                     "texto": texto, "rotacao": ang, "altura": h, "camada": cam}
    return out


# ---------------------------------------------------------------- inferência


def _unit(a: Pt, b: Pt) -> Pt:
    n = _d(a, b)
    return ((b[0] - a[0]) / n, (b[1] - a[1]) / n)


def inferir_paralelas(linhas: list[list[Pt]]) -> tuple[list[Pt], float, list[float], str]:
    """De 2+ polilinhas abertas com o mesmo número de vértices, tira (eixo, largura, fator de cada uma,
    cantos). Confere reconstruindo as bordas a partir do eixo; se não bater, recusa."""
    linhas = [limpar(l) for l in linhas]
    if len(linhas) < 2:
        raise ErroPercurso("preciso de ao menos 2 linhas paralelas")
    n = len(linhas[0])
    if n < 2 or any(len(l) != n for l in linhas):
        raise ErroPercurso("as linhas precisam ter o mesmo número de vértices para eu tratá-las como paralelas "
                           "(selecione só as bordas do percurso, sem linhas soltas)")
    base = linhas[0]
    alin = [base]
    for l in linhas[1:]:
        if _d(l[0], base[0]) + _d(l[-1], base[-1]) > _d(l[-1], base[0]) + _d(l[0], base[-1]):
            l = l[::-1]
        alin.append(l)
    ux, uy = _unit(base[0], base[1])
    nx, ny = -uy, ux
    ds = [(l[0][0] - base[0][0]) * nx + (l[0][1] - base[0][1]) * ny for l in alin]
    dmin, dmax = min(ds), max(ds)
    L = dmax - dmin
    if L < 1e-9:
        raise ErroPercurso("as linhas estão sobrepostas (largura zero)")
    ia, ib = ds.index(dmin), ds.index(dmax)
    eixo = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(alin[ia], alin[ib])]
    fatores = [(d - (dmin + dmax) / 2) / (L / 2) for d in ds]
    for cantos in ("vivo", "chanfrado"):
        try:
            ok = True
            for l, f in zip(alin, fatores):
                rec = deslocar(eixo, f * L / 2, cantos)
                if len(rec) != len(l) or max(_d(a, b) for a, b in zip(rec, l)) > 0.02 * L + 1e-6:
                    ok = False
                    break
            if ok:
                return eixo, L, fatores, cantos
        except ErroPercurso:
            continue
    raise ErroPercurso("não consegui confirmar que as linhas são paralelas e de largura constante; selecione só "
                       "as bordas (e a linha de centro, se houver) de UM trecho, com os mesmos vértices")


def inferir_retangulo(pts: list[Pt]) -> tuple[list[Pt], float]:
    p = limpar(pts)
    if len(p) >= 2 and _d(p[0], p[-1]) < 1e-9:
        p = p[:-1]
    if len(p) != 4:
        raise ErroPercurso("a polilinha fechada precisa ser um retângulo (4 vértices)")
    a, b, c, d = p
    for u, v, w in ((a, b, c), (b, c, d), (c, d, a), (d, a, b)):
        if abs((v[0] - u[0]) * (w[0] - v[0]) + (v[1] - u[1]) * (w[1] - v[1])) > 1e-6 * _d(u, v) * _d(v, w):
            raise ErroPercurso("a polilinha fechada não é um retângulo")
    s1, s2 = _d(a, b), _d(b, c)
    if max(s1, s2) < 2 * min(s1, s2):
        raise ErroPercurso("o retângulo não é alongado (comprimento menos que 2x a largura); selecione as "
                           "duas bordas como linhas")
    if s1 >= s2:  # lados longos a-b e c-d
        return [((b[0] + c[0]) / 2, (b[1] + c[1]) / 2), ((a[0] + d[0]) / 2, (a[1] + d[1]) / 2)][::-1], s2
    return [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), ((c[0] + d[0]) / 2, (c[1] + d[1]) / 2)], s1
