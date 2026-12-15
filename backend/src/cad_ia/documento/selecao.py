"""Seleção por área, como no CAD: janela (só o que está inteiro dentro) ou cruzando (o que toca).

A área vem de uma marcação do usuário (retângulo, círculo, elipse, caneta livre, nuvem), de uma
caixa ou de um polígono. Usada pela interface (ações diretas, sem IA) e pela ferramenta
`selecionar` da IA, para não ter de listar milhares de handles um a um.
"""

from __future__ import annotations

import fnmatch
import math
from collections import Counter
from typing import Any, Iterable, Literal

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import Point, Polygon, box
from shapely.geometry.base import BaseGeometry

from cad_ia.modelos import Caixa, Marcacao

ModoSelecao = Literal["janela", "cruzando"]


class ErroSelecao(ValueError):
    pass


def geometria_da_marcacao(m: Marcacao | dict) -> BaseGeometry:
    if isinstance(m, dict):
        m = Marcacao.model_validate(m)
    pts = [(float(x), float(y)) for x, y in m.pontos]
    if not all(math.isfinite(v) for p in pts for v in p):
        raise ErroSelecao("a marcação tem coordenadas inválidas (infinito ou NaN)")
    if m.tipo == "retangulo":
        if len(pts) < 2:
            raise ErroSelecao("retângulo sem os dois cantos")
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        return box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if m.tipo == "elipse":
        # a interface manda os 2 cantos da caixa da elipse (como o retângulo)
        if len(pts) < 2:
            raise ErroSelecao("elipse sem os dois cantos da caixa")
        if len(pts) >= 3:
            return Polygon(pts).convex_hull
        (x0, y0), (x1, y1) = pts[0], pts[1]
        rx, ry = abs(x1 - x0) / 2, abs(y1 - y0) / 2
        if rx <= 0 or ry <= 0:
            raise ErroSelecao("elipse sem largura ou sem altura")
        return shapely.affinity.scale(
            Point((x0 + x1) / 2, (y0 + y1) / 2).buffer(1.0, quad_segs=32), rx, ry, origin="center"
        )
    if m.tipo == "circulo":
        if len(pts) < 2:
            raise ErroSelecao("círculo sem centro e raio")
        (cx, cy), (px, py) = pts[0], pts[1]
        return Point(cx, cy).buffer(math.hypot(px - cx, py - cy), quad_segs=32)
    if m.tipo in ("livre", "nuvem"):
        if len(pts) < 3:
            raise ErroSelecao("traço curto demais para delimitar uma área")
        g = Polygon(pts)
        if not g.is_valid:
            g = shapely.make_valid(g)
        if g.area <= 0:
            g = Polygon(pts).convex_hull
        return g
    raise ErroSelecao(f"a marcação '{m.tipo}' não delimita uma área (use retângulo, círculo, caneta ou nuvem)")


def geometria_da_area(
    marcacao: Marcacao | dict | None = None,
    caixa: Caixa | dict | tuple | None = None,
    poligono: list | None = None,
) -> BaseGeometry:
    if marcacao is not None:
        return geometria_da_marcacao(marcacao)
    if caixa is not None:
        if isinstance(caixa, dict):
            caixa = Caixa.model_validate(caixa)
        if isinstance(caixa, Caixa):
            caixa = (caixa.x0, caixa.y0, caixa.x1, caixa.y1)
        x0, y0, x1, y1 = (float(v) for v in caixa)
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            raise ErroSelecao("a caixa tem coordenadas inválidas (infinito ou NaN)")
        return box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if poligono:
        g = Polygon([(float(x), float(y)) for x, y in poligono])
        return g if g.is_valid else shapely.make_valid(g)
    raise ErroSelecao("informe a área: marcação, caixa ou polígono")


def camadas_invisiveis(doc) -> set[str]:
    """Camadas desligadas ou congeladas (casefold): o CAD não seleciona o que está nelas."""
    cache = getattr(doc, "_camadas_invisiveis", None)
    if cache is not None:
        return cache
    fora: set[str] = set()
    try:
        for layer in doc.doc.layers:
            if layer.is_off() or layer.is_frozen():
                fora.add(str(layer.dxf.name).casefold())
    except Exception:  # noqa: BLE001 - documento falso nos testes
        pass
    try:
        doc._camadas_invisiveis = fora
    except Exception:  # noqa: BLE001
        pass
    return fora


# tipos cuja forma real (traço) é usada para decidir na borda da área; os outros (blocos, textos,
# cotas) continuam pela caixa
_TIPOS_REFINAVEIS = ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "ELLIPSE", "SPLINE", "HATCH")


def forma_real(e) -> BaseGeometry | None:
    """Geometria shapely do traço da entidade (hachura = região com furos). None = use a caixa."""
    t = e.dxftype()
    if t not in _TIPOS_REFINAVEIS:
        return None
    try:
        from ezdxf import bbox as ezbbox
        from ezdxf import path as ezpath
        from shapely.geometry import LineString, MultiLineString

        ext = ezbbox.extents([e], fast=True)
        tam = max(ext.size.x, ext.size.y) if ext.has_data else 0.0
        tol = max(tam * 1e-3, 1e-9)
        if t == "HATCH":
            regiao = None
            for caminho in ezpath.from_hatch(e):
                vs = [(v.x, v.y) for v in caminho.flattening(tol)]
                if len(vs) < 3:
                    continue
                g = Polygon(vs).buffer(0)
                regiao = g if regiao is None else regiao.symmetric_difference(g)
            return regiao
        if t == "POLYLINE" and not (e.is_2d_polyline or e.is_3d_polyline):
            return None
        caminho = ezpath.make_path(e)
        linhas = []
        for sub in caminho.sub_paths() if caminho.has_sub_paths else [caminho]:
            vs = [(v.x, v.y) for v in sub.flattening(tol)]
            if len(vs) == 1:
                vs = vs * 2
            if vs:
                linhas.append(vs)
        if not linhas:
            return None
        return LineString(linhas[0]) if len(linhas) == 1 else MultiLineString(linhas)
    except Exception:  # noqa: BLE001 - entidade estranha: decide pela caixa
        return None


def selecionar(
    doc,
    area: BaseGeometry,
    modo: ModoSelecao = "janela",
    camadas: Iterable[str] | None = None,
    tipos: Iterable[str] | None = None,
    excluir_camadas: Iterable[str] | None = None,
    incluir_invisiveis: bool = False,
) -> list[str]:
    """Handles do model space selecionados pela área (doc = cad_ia.documento.Documento).

    Como no CAD: camadas desligadas/congeladas ficam fora (salvo `incluir_invisiveis`). Na borda
    da área, linhas, arcos, polilinhas e hachuras são decididos pela forma real, não pela caixa."""
    if area.is_empty or area.area <= 0:
        raise ErroSelecao("a área de seleção está vazia")
    if not all(math.isfinite(v) for v in area.bounds):
        raise ErroSelecao("a área de seleção tem coordenadas inválidas (infinito ou NaN)")
    candidatos, _ = doc.consultar(area.bounds, camadas, tipos, limite=None, precisa=(modo == "cruzando"))
    fora = set() if incluir_invisiveis else set(camadas_invisiveis(doc))
    if excluir_camadas:
        fora |= {str(c).strip().casefold() for c in excluir_camadas}
    if fora:
        candidatos = [h for h in candidatos if str(doc.entidade_dxf(h).dxf.get("layer", "0")).casefold() not in fora]
    if not candidatos:
        return []
    caixas = [doc.caixa_de(h) for h in candidatos]
    validos = [(h, c) for h, c in zip(candidatos, caixas) if c is not None]
    if not validos:
        return []
    hs = [h for h, _ in validos]
    geoms = shapely.box(*np.array([c for _, c in validos], dtype=float).T)
    shapely.prepare(area)
    # tolerância mínima para objetos encostados na borda da janela
    alvo = area.buffer(max(1e-9, math.sqrt(area.area) * 1e-6))
    shapely.prepare(alvo)
    caixa_dentro = shapely.covers(alvo, geoms)
    if modo == "janela":
        dentro = caixa_dentro.copy()
        # caixa não cabe mas toca: a forma real pode caber (linha inteira dentro do círculo)
        duvida = np.nonzero(~caixa_dentro & shapely.intersects(area, geoms))[0]
    else:
        toca = shapely.intersects(area, geoms)
        dentro = toca.copy()
        # caixa toca mas não está inteira dentro: confere a forma real (linha que passa por fora,
        # hachura com a área inteira dentro do furo)
        duvida = np.nonzero(toca & ~caixa_dentro)[0]
    # área retangular: a caixa já decide a janela, e o cruzando já foi refinado em consultar()
    # (só a hachura com furo precisa da forma real)
    retangular = math.isclose(area.area, area.envelope.area, rel_tol=1e-9)
    if len(duvida):
        idx, formas = [], []
        for i in duvida:
            e = doc.entidade_dxf(hs[i])
            if retangular and (modo == "janela" or e.dxftype() != "HATCH"):
                continue
            g = forma_real(e)
            if g is not None and not g.is_empty:
                idx.append(i)
                formas.append(g)
        if formas:
            arr = np.array(formas, dtype=object)
            dentro[idx] = shapely.covers(alvo, arr) if modo == "janela" else shapely.intersects(area, arr)
    ordem = getattr(doc, "_ordem", {})
    escolhidos = [h for h, ok in zip(hs, dentro) if ok]
    escolhidos.sort(key=lambda h: ordem.get(h, 0))
    return escolhidos


def resumo_selecao(doc, handles: list[str], limite_lista: int = 12, com_caixa: bool = True, casas: int = 3) -> dict:
    """Total e contagem por tipo, camada e bloco (INSERT), mais a caixa envolvente."""
    tipos: Counter[str] = Counter()
    camadas: Counter[str] = Counter()
    blocos: Counter[str] = Counter()
    for h in handles:
        e = doc.entidade_dxf(h)
        t = e.dxftype()
        tipos[t] += 1
        camadas[str(e.dxf.get("layer", "0"))] += 1
        if t == "INSERT":
            blocos[str(e.dxf.get("name", ""))] += 1
    r: dict = {
        "total": len(handles),
        "por_tipo": dict(tipos.most_common(limite_lista)),
        "por_camada": dict(camadas.most_common(limite_lista)),
    }
    if blocos:
        r["por_bloco"] = dict(blocos.most_common(limite_lista))
    if com_caixa and handles:
        cxs = [c for c in (doc.caixa_de(h) for h in handles) if c is not None]
        if cxs:
            r["caixa"] = [
                round(min(c[0] for c in cxs), casas), round(min(c[1] for c in cxs), casas),
                round(max(c[2] for c in cxs), casas), round(max(c[3] for c in cxs), casas),
            ]
    return r


def _casa(valor: str, padrao: str) -> bool:
    """Compara sem acento/caixa; * ? [ ] viram curinga, senão igualdade."""
    from cad_ia.documento.documento import normalizar

    v, p = normalizar(valor), normalizar(padrao)
    if any(ch in p for ch in "*?["):
        return fnmatch.fnmatchcase(v, p)
    return v == p


# nomes de cor em português -> índices ACI (cinza = 8, 9 e a escala 250-254)
COR_NOMES: dict[str, frozenset[int]] = {
    "vermelho": frozenset({1}), "amarelo": frozenset({2}), "verde": frozenset({3}), "ciano": frozenset({4}),
    "azul": frozenset({5}), "magenta": frozenset({6}), "branco": frozenset({7}), "preto": frozenset({7}),
    "cinza": frozenset({8, 9, 250, 251, 252, 253, 254}), "cinzento": frozenset({8, 9, 250, 251, 252, 253, 254}),
    "laranja": frozenset({30, 40}), "marrom": frozenset({32, 34}),
}


def cores_aci(cor: Any) -> set[int]:
    """Índices ACI de `cor`: número (8), nome ("cinza") ou lista deles. Nome desconhecido = ErroSelecao."""
    if isinstance(cor, (list, tuple, set, frozenset)):
        return set().union(*(cores_aci(c) for c in cor)) if cor else set()
    if isinstance(cor, bool):
        raise ErroSelecao("cor inválida")
    if isinstance(cor, (int, float)):
        return {int(cor)}
    nome = _sem_acento(str(cor or "")).strip().lower()
    if nome.isdigit():
        return {int(nome)}
    if nome in COR_NOMES:
        return set(COR_NOMES[nome])
    raise ErroSelecao(f"cor '{cor}' desconhecida: use o número ACI (8) ou um nome ({', '.join(sorted(set(COR_NOMES) - {'cinzento'}))})")


def _sem_acento(t: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()


def cor_efetiva(doc, e) -> int | None:
    """Cor ACI que a entidade `e` (ezdxf) mostra: a dela, ou a da camada quando é ByLayer (256) ou ByBlock (0, fora de bloco).
    None = sem cor definida (cor verdadeira RGB sem ACI ou camada sem cor)."""
    c = e.dxf.get("color", 256)
    if c in (0, 256):
        try:
            mapa = getattr(doc, "_cores_camadas", None)
            if mapa is None:
                mapa = {l.dxf.name.casefold(): abs(int(l.dxf.get("color", 7))) for l in doc.doc.layers}
                doc._cores_camadas = mapa
            return mapa.get(str(e.dxf.get("layer", "0")).casefold())
        except Exception:  # noqa: BLE001 - núcleo falso
            return None
    return abs(int(c))


def filtrar_handles(
    doc,
    handles: list[str],
    tipos: Iterable[str] | None = None,
    camadas: Iterable[str] | None = None,
    excluir_tipos: Iterable[str] | None = None,
    excluir_camadas: Iterable[str] | None = None,
    bloco: str | None = None,
    texto: str | None = None,
    cor: Any = None,
) -> list[str]:
    """Filtra handles (mantém a ordem). Camada, bloco e texto aceitam * e ?; texto sem curinga é
    'contém' (em TEXT, MTEXT, atributos e cotas). `cor`: número ACI, nome ("cinza") ou lista; vale a cor EFETIVA
    (ByLayer = a da camada)."""
    from cad_ia.documento.documento import normalizar

    tps = {t.upper() for t in tipos} if tipos else None
    ex_tps = {t.upper() for t in excluir_tipos} if excluir_tipos else None
    cams = list(camadas) if camadas else None
    ex_cams = list(excluir_camadas) if excluir_camadas else None
    txt = normalizar(texto) if texto else None
    curinga = bool(txt) and any(ch in txt for ch in "*?[")
    buscaveis = doc._texto_buscavel() if txt else {}
    cores = cores_aci(cor) if cor not in (None, "", []) else None
    saida = []
    for h in handles:
        e = doc.entidade_dxf(h)
        t = e.dxftype()
        cam = str(e.dxf.get("layer", "0"))
        if cores is not None and cor_efetiva(doc, e) not in cores:
            continue
        if tps and t not in tps:
            continue
        if ex_tps and t in ex_tps:
            continue
        if cams and not any(_casa(cam, c) for c in cams):
            continue
        if ex_cams and any(_casa(cam, c) for c in ex_cams):
            continue
        if bloco and (t != "INSERT" or not _casa(str(e.dxf.get("name", "")), bloco)):
            continue
        if txt:
            b = buscaveis.get(h, "")
            if not (fnmatch.fnmatchcase(b, txt) if curinga else txt in b):
                continue
        saida.append(h)
    return saida


SIMBOLO_FRACAO_DENTRO = 0.5  # símbolo com o ponto de inserção na janela e >= 50% da caixa dentro conta como dentro


def simbolos_quase_dentro(doc: Any, area: Any, janela: list[str], cruzando: list[str]) -> list[str]:
    """Símbolos (INSERT) que a regra estrita de janela deixou de fora só porque a CAIXA (com atributos
    visíveis, rótulos pendurados) passa um pouco da borda: ponto de inserção dentro da área e pelo menos
    metade da caixa dentro. É o que o engenheiro quer dizer com "estas tomadas" ao contornar o símbolo."""
    dentro = set(janela)
    saida: list[str] = []
    for h in cruzando:
        if h in dentro:
            continue
        try:
            e = doc.entidade_dxf(h)
            c = doc.caixa_de(h)
            if e.dxftype() != "INSERT" or c is None:
                continue
            ins = e.dxf.insert
            if not area.covers(Point(float(ins.x), float(ins.y))):
                continue
            b = box(*c)
            if b.area > 0 and area.intersection(b).area / b.area >= SIMBOLO_FRACAO_DENTRO:
                saida.append(h)
        except Exception:  # noqa: BLE001 - entidade estranha: fica como a regra estrita decidiu
            continue
    return saida
