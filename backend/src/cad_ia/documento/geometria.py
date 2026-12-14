"""Serialização de entidades ezdxf no formato do CONTRATO e caixas (bbox) rápidas.

Tudo em WCS (coordenadas do model space). Entidades com extrusão invertida (0,0,-1), comuns em
desenhos espelhados no AutoCAD, são convertidas para WCS na leitura.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

from ezdxf import bbox as ezbbox
from ezdxf.entities import DXFGraphic
from ezdxf.math import Vec3, bulge_to_arc

from cad_ia.modelos import BlocoInfo, Caixa, Entidade

CaixaT = tuple[float, float, float, float]  # x0, y0, x1, y1

CASAS = 6


def r(v: float, casas: int = CASAS) -> float:
    v = round(float(v), casas)
    return 0.0 if v == 0 else v  # sem -0.0


def xy(p: Any, casas: int = CASAS) -> list[float]:
    return [r(p[0], casas), r(p[1], casas)]


def extrusao_normal(e: DXFGraphic) -> bool:
    if not e.dxf.hasattr("extrusion"):
        return True
    z = Vec3(e.dxf.extrusion)
    return z.isclose(Vec3(0, 0, 1), abs_tol=1e-9)


def extrusao_invertida(e: DXFGraphic) -> bool:
    if not e.dxf.hasattr("extrusion"):
        return False
    return Vec3(e.dxf.extrusion).isclose(Vec3(0, 0, -1), abs_tol=1e-9)


def ocs_para_wcs(e: DXFGraphic, p: Any) -> Vec3:
    if extrusao_normal(e):
        return Vec3(p)
    return e.ocs().to_wcs(Vec3(p))


def _ang(v: float) -> float:
    v = math.fmod(v, 360.0)
    return v + 360.0 if v < 0 else v


# ---------------------------------------------------------------- textos


def texto_puro(e: DXFGraphic) -> str:
    t = e.dxftype()
    try:
        if t in ("TEXT", "ATTRIB", "ATTDEF"):
            return e.plain_text()
        if t == "MTEXT":
            return e.plain_text(split=False)
    except Exception:
        pass
    return str(e.dxf.get("text", ""))


def alinhamento_texto(e: DXFGraphic) -> str | None:
    halign = e.dxf.get("halign", 0)
    valign = e.dxf.get("valign", 0)
    if halign == 0 and valign == 0:
        return None
    try:
        return e.get_align_enum().name
    except Exception:
        return None


def ponto_texto(e: DXFGraphic) -> Vec3:
    """Ponto de referência do TEXT/ATTRIB: inserção (esquerda) ou ponto de alinhamento."""
    halign = e.dxf.get("halign", 0)
    valign = e.dxf.get("valign", 0)
    if (halign or valign) and halign not in (3, 5) and e.dxf.hasattr("align_point"):
        return ocs_para_wcs(e, e.dxf.align_point)
    return ocs_para_wcs(e, e.dxf.insert)


def atributos_insert(e: DXFGraphic) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for a in getattr(e, "attribs", []):
        tag = a.dxf.get("tag", "")
        if tag:
            attrs[tag] = a.dxf.get("text", "")
    return attrs


# ---------------------------------------------------------------- geometria por tipo


def _pontos_lwpolyline(e) -> tuple[list[list[float]], list[float]]:
    pts = []
    bulges = []
    inv = extrusao_invertida(e)
    normal = extrusao_normal(e)
    elev = e.dxf.get("elevation", 0.0)
    for x, y, b in e.get_points("xyb"):
        if normal:
            pts.append(xy((x, y)))
        elif inv:
            pts.append(xy((-x, y)))
        else:
            pts.append(xy(e.ocs().to_wcs((x, y, elev))))
        bulges.append(r(-b if inv else b))
    return pts, bulges


def _pontos_polyline2d(e) -> tuple[list[list[float]], list[float]]:
    pts, bulges = [], []
    inv = extrusao_invertida(e)
    for v in e.vertices:
        loc = v.dxf.location
        if e.is_2d_polyline:
            loc = ocs_para_wcs(e, loc)
        pts.append(xy(loc))
        b = v.dxf.get("bulge", 0.0)
        bulges.append(r(-b if inv else b))
    return pts, bulges


def _arco_wcs(e) -> tuple[Vec3, float, float, float]:
    """(centro, raio, ângulo inicial, ângulo final) em WCS, sentido anti-horário."""
    centro = Vec3(e.dxf.center)
    raio = float(e.dxf.radius)
    a0 = float(e.dxf.get("start_angle", 0.0))
    a1 = float(e.dxf.get("end_angle", 360.0))
    if extrusao_normal(e):
        return centro, raio, _ang(a0), _ang(a1)
    if extrusao_invertida(e):
        c = Vec3(-centro.x, centro.y, centro.z)
        return c, raio, _ang(180.0 - a1), _ang(180.0 - a0)
    ocs = e.ocs()
    c = ocs.to_wcs(centro)
    p0 = ocs.to_wcs(centro + Vec3.from_deg_angle(a0, raio))
    p1 = ocs.to_wcs(centro + Vec3.from_deg_angle(a1, raio))
    return c, raio, _ang((p0 - c).angle_deg), _ang((p1 - c).angle_deg)


def geometria(e: DXFGraphic) -> dict[str, Any]:
    t = e.dxftype()
    d = e.dxf
    try:
        if t == "LINE":
            return {"inicio": xy(d.start), "fim": xy(d.end)}
        if t == "LWPOLYLINE":
            pts, bulges = _pontos_lwpolyline(e)
            g: dict[str, Any] = {"pontos": pts, "fechada": bool(e.closed)}
            if any(bulges):
                g["bulges"] = bulges
            w = d.get("const_width", 0.0)
            if w:
                g["largura"] = r(w)
            return g
        if t == "POLYLINE":
            pts, bulges = _pontos_polyline2d(e)
            g = {"pontos": pts, "fechada": bool(e.is_closed)}
            if any(bulges):
                g["bulges"] = bulges
            w = d.get("default_start_width", 0.0)
            if w and w == d.get("default_end_width", 0.0):
                g["largura"] = r(w)
            return g
        if t == "CIRCLE":
            return {"centro": xy(ocs_para_wcs(e, d.center)), "raio": r(d.radius)}
        if t == "ARC":
            c, raio, a0, a1 = _arco_wcs(e)
            return {"centro": xy(c), "raio": r(raio), "angulo_inicial": r(a0), "angulo_final": r(a1)}
        if t == "ELLIPSE":
            p0, p1 = float(d.get("start_param", 0.0)), float(d.get("end_param", math.tau))
            if extrusao_invertida(e):
                # centro e eixo maior já são WCS; com extrusão -Z o eixo menor aponta para o outro
                # lado, então o ponto de parâmetro t é o ponto -t da mesma elipse com +Z
                cheia = math.isclose((p1 - p0) % math.tau, 0.0, abs_tol=1e-9)
                p0, p1 = (0.0, math.tau) if cheia else ((-p1) % math.tau, (-p0) % math.tau)
            return {
                "centro": xy(d.center),
                "eixo_maior": xy(d.major_axis),
                "razao": r(d.ratio),
                "param_inicial": r(p0),
                "param_final": r(p1),
            }
        if t == "SPLINE":
            g = {"pontos_controle": [xy(p) for p in e.control_points], "fechada": bool(e.closed)}
            if len(e.fit_points):
                g["pontos_ajuste"] = [xy(p) for p in e.fit_points]
            return g
        if t == "POINT":
            return {"ponto": xy(d.location)}
        if t in ("TEXT", "ATTRIB", "ATTDEF"):
            g = {
                "ponto": xy(ponto_texto(e)),
                "texto": texto_puro(e),
                "altura": r(d.get("height", 1.0)),
                "rotacao": r(d.get("rotation", 0.0)),
                "estilo": d.get("style", "Standard"),
            }
            al = alinhamento_texto(e)
            if al:
                g["alinhamento"] = al
            return g
        if t == "MTEXT":
            return {
                "ponto": xy(d.insert),
                "texto": texto_puro(e),
                "texto_bruto": e.text,
                "altura": r(d.get("char_height", 1.0)),
                "largura": r(d.get("width", 0.0)),
                "rotacao": r(e.get_rotation()),
                "estilo": d.get("style", "Standard"),
            }
        if t == "INSERT":
            return {"ponto": xy(ocs_para_wcs(e, d.insert))}
        if t == "HATCH":
            return {"padrao": d.get("pattern_name", ""), "solida": bool(d.get("solid_fill", 0))}
        if t == "DIMENSION":
            try:
                medida = e.get_measurement()
                medida = r(medida) if isinstance(medida, (int, float)) else None
            except Exception:
                medida = None
            pontos = {}
            for nome in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "defpoint5", "text_midpoint"):
                if d.hasattr(nome):
                    pontos[nome] = xy(d.get(nome))
            return {"medida": medida, "texto": d.get("text", ""), "estilo": d.get("dimstyle", "Standard"), "pontos": pontos}
    except Exception:  # entidade malformada: só caixa
        return {}
    return {}


def bloco_info(e: DXFGraphic) -> BlocoInfo:
    d = e.dxf
    rot = d.get("rotation", 0.0)
    if extrusao_invertida(e):
        rot = 180.0 - rot
    return BlocoInfo(
        nome=d.get("name", ""),
        atributos=atributos_insert(e),
        escala=(r(d.get("xscale", 1.0)), r(d.get("yscale", 1.0)), r(d.get("zscale", 1.0))),
        rotacao=r(_ang(rot)),
    )


def serializar(
    e: DXFGraphic, caixa: CaixaT | None = None, handle: str | None = None, layout: str | None = None
) -> Entidade:
    t = e.dxftype()
    cor = e.dxf.get("color", 256)
    return Entidade(
        handle=handle or e.dxf.get("handle", "") or "",
        tipo=t,
        camada=e.dxf.get("layer", "0"),
        cor=cor,
        caixa=Caixa(x0=r(caixa[0]), y0=r(caixa[1]), x1=r(caixa[2]), y1=r(caixa[3])) if caixa else None,
        geometria=geometria(e),
        bloco=bloco_info(e) if t == "INSERT" else None,
        layout=layout,
    )


# ---------------------------------------------------------------- caixas rápidas


def unir(caixas: Iterable[CaixaT | None]) -> CaixaT | None:
    x0 = y0 = math.inf
    x1 = y1 = -math.inf
    for c in caixas:
        if c is None:
            continue
        x0, y0 = min(x0, c[0]), min(y0, c[1])
        x1, y1 = max(x1, c[2]), max(y1, c[3])
    if x0 == math.inf:
        return None
    return (x0, y0, x1, y1)


def _caixa_pontos(pts: Iterable[Any]) -> CaixaT | None:
    xs, ys = [], []
    for p in pts:
        xs.append(float(p[0]))
        ys.append(float(p[1]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def pontos_arco(centro: Any, raio: float, a0: float, a1: float, n_min: int = 2) -> list[tuple[float, float]]:
    """Pontos do arco (anti-horário de a0 a a1), incluindo os quadrantes no intervalo."""
    a0, a1 = _ang(a0), _ang(a1)
    span = (a1 - a0) % 360.0 or 360.0
    angs = [a0, a0 + span]
    q = math.ceil(a0 / 90.0) * 90.0
    while q < a0 + span:
        angs.append(q)
        q += 90.0
    cx, cy = float(centro[0]), float(centro[1])
    return [(cx + raio * math.cos(math.radians(a)), cy + raio * math.sin(math.radians(a))) for a in angs]


def pontos_polilinha(pts: list, bulges: list | None, fechada: bool, segs_por_arco: int = 8) -> list[tuple[float, float]]:
    """Polilinha achatada (arcos dos bulges amostrados)."""
    if not pts:
        return []
    n = len(pts)
    saida: list[tuple[float, float]] = [(float(pts[0][0]), float(pts[0][1]))]
    ultimo = n if fechada else n - 1
    for i in range(ultimo):
        a = pts[i]
        b = pts[(i + 1) % n]
        bulge = bulges[i] if bulges and i < len(bulges) else 0.0
        if bulge:
            c, s, e_, raio = bulge_to_arc(Vec3(a[0], a[1]), Vec3(b[0], b[1]), bulge)
            s, e_ = math.degrees(s), math.degrees(e_)
            span = (e_ - s) % 360.0
            amostra = []
            for k in range(1, segs_por_arco):
                ang = math.radians(s + span * k / segs_por_arco)
                amostra.append((c.x + raio * math.cos(ang), c.y + raio * math.sin(ang)))
            if bulge < 0:  # arco horário: bulge_to_arc devolve de b para a
                amostra.reverse()
            saida.extend(amostra)
        saida.append((float(b[0]), float(b[1])))
    return saida


def _caixa_texto(ancora: Vec3, largura: float, altura: float, dx0: float, dy0: float, rot: float) -> CaixaT:
    """Retângulo (dx0, dy0)–(dx0+largura, dy0+altura) relativo à âncora, girado de `rot` graus."""
    c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
    cantos = [(dx0, dy0), (dx0 + largura, dy0), (dx0 + largura, dy0 + altura), (dx0, dy0 + altura)]
    return _caixa_pontos([(ancora.x + u * c - v * s, ancora.y + u * s + v * c) for u, v in cantos])


def caixa_texto_simples(e: DXFGraphic) -> CaixaT | None:
    d = e.dxf
    h = float(d.get("height", 1.0)) or 1.0
    txt = texto_puro(e)
    w = max(len(txt), 1) * h * 0.65 * float(d.get("width", 1.0) or 1.0)
    halign = d.get("halign", 0)
    valign = d.get("valign", 0)
    rot = float(d.get("rotation", 0.0))
    if extrusao_invertida(e):
        rot = 180.0 - rot
    if halign in (3, 5) and d.hasattr("align_point"):  # ALIGNED/FIT: entre os dois pontos
        p0, p1 = ocs_para_wcs(e, d.insert), ocs_para_wcs(e, d.align_point)
        return _caixa_texto(p0, max((p1 - p0).magnitude, w * 0.1), h, 0.0, -0.25 * h, (p1 - p0).angle_deg)
    ancora = ponto_texto(e)
    dx0 = {0: 0.0, 1: -w / 2, 2: -w, 4: -w / 2}.get(halign, 0.0)
    dy0 = {0: -0.25 * h, 1: 0.0, 2: -h / 2, 3: -h}.get(valign, -0.25 * h)
    if halign == 4 and valign == 0:  # MIDDLE
        dy0 = -h / 2
    return _caixa_texto(ancora, w, h * 1.25 if valign == 0 else h, dx0, dy0, rot)


def caixa_mtext(e: DXFGraphic) -> CaixaT | None:
    d = e.dxf
    h = float(d.get("char_height", 1.0)) or 1.0
    linhas = texto_puro(e).split("\n")
    w = float(d.get("width", 0.0) or 0.0)
    if w <= 0:
        w = max(len(x) for x in linhas) * h * 0.65 if linhas else h
    altura = max(len(linhas), 1) * h * 1.67
    ap = int(d.get("attachment_point", 1) or 1)
    col, lin = (ap - 1) % 3, (ap - 1) // 3
    dx0 = -w * col / 2
    dy0 = {0: -altura, 1: -altura / 2, 2: 0.0}[min(lin, 2)]
    try:
        rot = e.get_rotation()
    except Exception:
        rot = 0.0
    return _caixa_texto(Vec3(d.insert), w, altura, dx0, dy0, rot)


class CalculadoraCaixas:
    """Calcula caixas de entidades rapidamente (aproximações seguras) com cache de blocos."""

    def __init__(self, doc) -> None:
        self.doc = doc
        self.cache_ez = ezbbox.Cache()
        self.blocos: dict[str, CaixaT | None] = {}

    def caixa_bloco(self, nome: str) -> CaixaT | None:
        if nome in self.blocos:
            return self.blocos[nome]
        self.blocos[nome] = None  # proteção contra recursão
        blk = self.doc.blocks.get(nome) if self.doc is not None else None
        caixa = None
        if blk is not None:
            caixa = unir(self.caixa(x) for x in blk if x.dxftype() != "ATTDEF")
        self.blocos[nome] = caixa
        return caixa

    def _fallback(self, e: DXFGraphic) -> CaixaT | None:
        try:
            ext = ezbbox.extents([e], cache=self.cache_ez, fast=True)
        except Exception:
            return None
        if not ext.has_data:
            return None
        return (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)

    def caixa(self, e: DXFGraphic) -> CaixaT | None:
        t = e.dxftype()
        try:
            if t == "LINE":
                return _caixa_pontos([e.dxf.start, e.dxf.end])
            if t in ("LWPOLYLINE", "POLYLINE"):
                if t == "POLYLINE" and not (e.is_2d_polyline or e.is_3d_polyline):
                    return self._fallback(e)
                g = geometria(e)
                return _caixa_pontos(pontos_polilinha(g["pontos"], g.get("bulges"), g["fechada"], 4))
            if t == "CIRCLE":
                c = ocs_para_wcs(e, e.dxf.center)
                rr = float(e.dxf.radius)
                return (c.x - rr, c.y - rr, c.x + rr, c.y + rr)
            if t == "ARC":
                c, rr, a0, a1 = _arco_wcs(e)
                return _caixa_pontos(pontos_arco(c, rr, a0, a1))
            if t == "POINT":
                p = e.dxf.location
                return (p[0], p[1], p[0], p[1])
            if t in ("TEXT", "ATTRIB"):
                return caixa_texto_simples(e)
            if t == "MTEXT":
                return caixa_mtext(e)
            if t == "INSERT":
                if e.dxf.get("row_count", 1) > 1 or e.dxf.get("column_count", 1) > 1:
                    return self._fallback(e)
                cb = self.caixa_bloco(e.dxf.name)
                caixas = []
                if cb is not None:
                    m = e.matrix44()
                    cantos = [(cb[0], cb[1]), (cb[2], cb[1]), (cb[2], cb[3]), (cb[0], cb[3])]
                    caixas.append(_caixa_pontos(m.transform_vertices(Vec3(x, y) for x, y in cantos)))
                for a in e.attribs:
                    if not a.dxf.get("flags", 0) & 1 and a.dxf.get("text", ""):
                        caixas.append(caixa_texto_simples(a))
                caixa = unir(caixas)
                if caixa is None:
                    p = ocs_para_wcs(e, e.dxf.insert)
                    caixa = (p.x, p.y, p.x, p.y)
                return caixa
            if t == "DIMENSION":
                c = self._fallback(e)
                if c is not None:
                    return c
                pts = [e.dxf.get(n) for n in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "text_midpoint")]
                return _caixa_pontos([p for p in pts if p is not None])
        except Exception:
            pass
        return self._fallback(e)
