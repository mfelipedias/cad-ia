"""Critérios de referência resolvidos por código (camada, cor efetiva, tipo de linha, caixa)."""

from __future__ import annotations

import math
from collections.abc import Iterable

from cad_ia.documento.documento import normalizar
from cad_ia.documento.selecao import cor_efetiva
from cad_ia.mapa_projeto import util as U
from cad_ia.mapa_projeto.esquema import Criterio

LINEARES = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "ELLIPSE")

NOMES_COR = {
    1: "vermelha", 2: "amarela", 3: "verde", 4: "ciano", 5: "azul", 6: "magenta", 7: "branca/preta",
    8: "cinza", 9: "cinza", 30: "laranja", 40: "laranja", 32: "marrom", 34: "marrom",
}
for _c in (250, 251, 252, 253, 254):
    NOMES_COR[_c] = "cinza"

COR_POR_NOME = {
    "vermelho": 1, "vermelha": 1, "amarelo": 2, "amarela": 2, "verde": 3, "ciano": 4, "azul": 5, "magenta": 6,
    "branco": 7, "branca": 7, "preto": 7, "preta": 7, "cinza": 8, "laranja": 30, "marrom": 32,
}


def nome_cor(aci: int | None) -> str:
    if aci is None:
        return "sem cor"
    return NOMES_COR.get(int(aci), f"cor {int(aci)}")


def cor_de(valor) -> int | None:
    """Aceita número ACI ou nome em português ("cinza")."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        v = int(valor)
        return v if 0 < v <= 255 else None
    t = U.sem_acento(str(valor)).strip().lower()
    if t.isdigit():
        v = int(t)
        return v if 0 < v <= 255 else None
    return COR_POR_NOME.get(t)


def tipo_linha_efetivo(doc, e) -> str:
    lt = str(e.dxf.get("linetype", "BYLAYER") or "BYLAYER").upper()
    if lt in ("BYLAYER", "BYBLOCK"):
        try:
            mapa = getattr(doc, "_tipos_camadas", None)
            if mapa is None:
                mapa = {l.dxf.name.casefold(): str(l.dxf.get("linetype", "CONTINUOUS")).upper() for l in doc.doc.layers}
                doc._tipos_camadas = mapa
            return mapa.get(str(e.dxf.get("layer", "0")).casefold(), "CONTINUOUS")
        except Exception:  # noqa: BLE001
            return "CONTINUOUS"
    return lt


def handles_do_criterio(doc, crit: Criterio, limite: int = 20000) -> list[str]:
    """Handles do model space que casam com o critério (somente leitura; nunca levanta)."""
    try:
        cx = U.caixa(crit.caixa) if crit.caixa else None
        if cx is not None:
            ids, _ = doc.consultar(cx, limite=limite, precisa=False)
        else:
            ids = doc.handles_msp
        cams = {normalizar(c) for c in crit.camadas} or None
        tipos = {t.upper() for t in crit.tipos} if crit.tipos else set(LINEARES)
        lt = crit.tipo_linha.upper() if crit.tipo_linha else None
        saida = []
        for h in ids:
            e = doc.entidades_msp.get(h)
            if e is None or e.dxftype() not in tipos:
                continue
            if cams and normalizar(str(e.dxf.get("layer", "0"))) not in cams:
                continue
            if crit.cor is not None and cor_efetiva(doc, e) != crit.cor:
                continue
            if lt and tipo_linha_efetivo(doc, e) != lt:
                continue
            saida.append(h)
        return saida
    except Exception:  # noqa: BLE001
        return []


def _comprimento(doc, h: str) -> float:
    e = doc.entidades_msp.get(h)
    if e is None:
        return 0.0
    try:
        t = e.dxftype()
        if t == "LINE":
            return math.dist(tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2])
        if t == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if len(pts) < 2:
                return 0.0
            if e.closed:
                pts.append(pts[0])
            return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    except Exception:  # noqa: BLE001
        pass
    c = doc.caixas_msp.get(h)
    return math.hypot(c[2] - c[0], c[3] - c[1]) if c else 0.0


def medir(doc, crit: Criterio, fator_m: float | None = None, handles: Iterable[str] | None = None) -> dict:
    """n, caixa e comprimento do que casa com o critério."""
    hs = list(handles) if handles is not None else handles_do_criterio(doc, crit)
    cs = [doc.caixas_msp[h] for h in hs if h in doc.caixas_msp]
    if not cs:
        return {"n": 0, "caixa": None, "comprimento_m": None, "comprimento": 0.0}
    comp = sum(_comprimento(doc, h) for h in hs[:3000])
    return {
        "n": len(hs),
        "caixa": U.arred((min(c[0] for c in cs), min(c[1] for c in cs), max(c[2] for c in cs), max(c[3] for c in cs))),
        "comprimento": comp,
        "comprimento_m": round(comp * fator_m, 1) if fator_m else None,
    }
