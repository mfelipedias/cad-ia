"""Ferramentas gerais de CAD (grupo "cad"): espelhar, escalar, offset, aparar, estender,
concordar, matrizes, cotar, hachurar, medir, editar vértices e combinar propriedades.

Como as de `cad.py`, as de edição só acrescentam operações ao rascunho (viram proposta com
prévia). Todas enxergam o estado do rascunho: dá para aparar uma linha recém-desenhada (novo-N).
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Literal

from pydantic import Field

from cad_ia.alteracoes import ErroOperacao, simular
from cad_ia.alteracoes.script_op import op_script_unica
from cad_ia.armazenamento import ErroArmazenamento
from cad_ia.documento import Documento
from cad_ia.documento.geometria import geometria
from cad_ia.ferramentas_cad import curvas as cv
from cad_ia.ferramentas_cad.cad import (
    EntradaAlvos,
    EntradaEdicao,
    Ponto,
    _alvos,
    _arred,
    _casas,
    _doc,
    _pt,
    _validar_e_acrescentar,
)
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos import NovaEntidade, OpAdicionar, OpModificar, OpRemover, OpTransformar, Operacao

LIMITE_COPIAS = 5000  # entidades criadas por uma matriz


# ---------------------------------------------------------------- estado do rascunho


def _simulacao(ctx: Contexto):
    """Aplicador com o rascunho simulado (None se vazio)."""
    if not ctx.rascunho.operacoes:
        return None
    try:
        if op_script_unica(ctx.rascunho.operacoes) is not None:
            raise ErroFerramenta(
                "o rascunho tem um script (mudança de tabela); edições de entidade vão numa proposta separada"
            )
        return simular(ctx.rascunho)
    except ErroOperacao as e:
        raise ErroFerramenta(f"o rascunho atual tem erro: {e}") from None


def _atual(doc: Documento, ap, handle: str):
    """Entidade ezdxf como está no rascunho (cópia virtual) ou na versão base."""
    h = str(handle).strip()
    if ap is not None:
        if h in ap.novos:
            e = ap.novos[h]
            if e is None:
                raise ErroFerramenta(f"{h} foi apagada neste rascunho")
            return e
        if h in ap.estado:
            e = ap.estado[h]
            if e is None:
                raise ErroFerramenta(f"{h} foi apagada neste rascunho")
            return e
    if h.startswith("novo-"):
        raise ErroFerramenta(f"handle provisório inexistente: {h}")
    try:
        return doc.entidade_dxf(h)
    except ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None


def _caminho(e) -> tuple[list[cv.Prim], bool]:
    t = e.dxftype()
    if t == "POLYLINE" and not e.is_2d_polyline:
        raise ErroFerramenta("polilinha 3D/malha não suportada")
    try:
        prims, fechado = cv.caminho_de_geometria(t, geometria(e))
    except (cv.ErroGeometria, KeyError) as ex:
        raise ErroFerramenta(f"{e.dxf.handle} ({t}): {ex}") from None
    if not prims:
        raise ErroFerramenta(f"{e.dxf.handle} não tem comprimento")
    return prims, fechado


def arestas_de(e, prof: int = 0) -> list[cv.Prim]:
    """Primitivas de qualquer entidade linear (blocos explodidos virtualmente, splines achatadas)."""
    t = e.dxftype()
    try:
        if t in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE") or (t == "POLYLINE" and e.is_2d_polyline):
            return cv.caminho_de_geometria(t, geometria(e))[0]
        if t in ("ELLIPSE", "SPLINE", "POLYLINE"):
            pts = [(v.x, v.y) for v in e.flattening(_tol_achatar(e))]
            return [cv.Seg(a, b) for a, b in zip(pts, pts[1:]) if math.dist(a, b) > 0]
        if t == "INSERT" and prof < 3:
            saida: list[cv.Prim] = []
            for ve in e.virtual_entities():
                if ve.dxftype() not in ("ATTDEF", "ATTRIB", "TEXT", "MTEXT"):
                    saida += arestas_de(ve, prof + 1)
            return saida
    except Exception:
        return []
    return []


def _tol_achatar(e) -> float:
    try:
        from ezdxf import bbox

        b = bbox.extents([e], fast=True)
        return max(b.size.x, b.size.y, 1e-6) * 1e-3
    except Exception:
        return 0.01


def _arestas(doc: Documento, ap, handles: list[str], excluir: str, informadas: bool = True) -> list[cv.Prim]:
    prims: list[cv.Prim] = []
    for h in handles:
        if h == excluir:
            continue
        prims += arestas_de(_atual(doc, ap, h))
    if not prims:
        if informadas:
            raise ErroFerramenta("as arestas informadas não têm linhas, arcos ou polilinhas")
        raise ErroFerramenta("nada encosta nesse objeto para servir de aresta; informe as arestas")
    return prims


def _arestas_perto(doc: Documento, ap, alvo, fator: float, excluir: str) -> list[str]:
    """Modo rápido: tudo o que toca a caixa do alvo (ampliada por `fator` do tamanho)."""
    c = ap.caixa(alvo) if ap is not None else doc._calc.caixa(alvo)
    if c is None:
        raise ErroFerramenta("não consegui achar a caixa do objeto; informe as arestas")
    w, h = c[2] - c[0], c[3] - c[1]
    m = max(w, h) * fator + 1e-9
    hs, _ = doc.consultar((c[0] - m, c[1] - m, c[2] + m, c[3] + m), limite=2000, precisa=fator == 0)
    hs = [x for x in hs if x != excluir and (ap is None or ap.estado.get(x, 1) is not None)]
    if ap is not None:  # entidades novas do rascunho também cortam
        hs += [x for x, e in ap.novos.items() if e is not None and x != excluir]
    return hs


def _p(v) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        raise ErroFerramenta(f"ponto precisa ser [x, y] (recebi {v!r})")
    x, y = float(v[0]), float(v[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ErroFerramenta("ponto com número inválido (infinito ou NaN)")
    return (x, y)


def _larguras_lw(e) -> list[tuple[float, float]] | None:
    """Larguras por vértice (inicial, final) da LWPOLYLINE; None se todas são zero."""
    if e.dxftype() != "LWPOLYLINE":
        return None
    ws = [(float(a), float(b)) for a, b in e.get_points("se")]
    return ws if any(a or b for a, b in ws) else None


def _larguras_pedaco(g: dict, ws: list[tuple[float, float]], pedaco: list[cv.Prim], fechado: bool) -> list[list[float]]:
    """Larguras por vértice de um pedaço (aparado/estendido) a partir das do original: cada trecho
    novo herda a largura do trecho original em que está, interpolada no ponto de corte."""
    pts, bul, fech = g["pontos"], g.get("bulges") or [0.0] * len(g["pontos"]), bool(g.get("fechada"))
    n = len(pts)
    segs = []
    for k in range(n if fech else n - 1):
        a, b = _p(pts[k]), _p(pts[(k + 1) % n])
        if math.dist(a, b) >= cv.EPS:
            segs.append((k, cv.arco_de_bulge(a, b, bul[k])))
    saida: list[list[float]] = []
    for p in pedaco:
        meio = p.ponto(0.5)
        k, s = min(segs, key=lambda ks: cv.mais_perto([ks[1]], meio)[2] + (0.0 if type(ks[1]) is type(p) else 1e300))
        t0 = min(max(cv.mais_perto([s], p.p0)[0], 0.0), 1.0)
        t1 = min(max(cv.mais_perto([s], p.p1)[0], 0.0), 1.0)
        w0, w1 = ws[k]
        saida.append([w0 + (w1 - w0) * t0, w0 + (w1 - w0) * t1])
    if not fechado:
        saida.append([0.0, 0.0])
    return saida


def _geo_do_caminho(tipo: str, prims: list[cv.Prim], fechado: bool) -> tuple[str, dict]:
    """Caminho -> (tipo, geometria) no formato do contrato, mantendo o tipo quando dá."""
    if tipo == "LINE":
        return "LINE", {"inicio": list(prims[0].p0), "fim": list(prims[-1].p1)}
    if tipo in ("ARC", "CIRCLE"):
        arcos = [p for p in prims if isinstance(p, cv.Arco)]
        a0 = arcos[0].a0 if arcos[0].varredura > 0 else arcos[0].a0 + arcos[0].varredura
        total = sum(abs(a.varredura) for a in arcos)
        if arcos[0].varredura < 0:  # arco no sentido horário: inverte para anti-horário
            a0 = arcos[-1].a0 + arcos[-1].varredura
        if total >= 360 - 1e-9:
            return "CIRCLE", {"centro": list(arcos[0].c), "raio": arcos[0].r}
        return "ARC", {"centro": list(arcos[0].c), "raio": arcos[0].r, "angulo_inicial": a0 % 360, "angulo_final": (a0 + total) % 360}
    pontos, bulges = cv.polilinha_de_caminho(prims, fechado)
    g: dict[str, Any] = {"pontos": pontos, "fechada": fechado, "bulges": bulges}
    return "LWPOLYLINE", g


def _ops_substituir(h: str, e, pedacos: list[tuple[str, dict]]) -> list[Operacao]:
    """O 1º pedaço modifica a entidade; os demais são cópias dela (mesmas propriedades) modificadas."""
    tipo = e.dxftype()
    ops: list[Operacao] = []
    if not pedacos:
        return [OpRemover(handle=h)]
    t0, g0 = pedacos[0]
    if t0 != tipo and not (tipo == "POLYLINE" and t0 == "LWPOLYLINE"):
        ops.append(OpRemover(handle=h))
        restantes = pedacos
    else:
        if tipo == "POLYLINE":
            raise ErroFerramenta("polilinha antiga (POLYLINE): converta para LWPOLYLINE antes")
        ops.append(OpModificar(handle=h, alteracoes={"geometria": g0}))
        restantes = pedacos[1:]
    for t, g in restantes:
        if t == tipo:
            ops.append(OpTransformar(handles=[h], copiar=True))
            ops.append(OpModificar(handle="__copia__", alteracoes={"geometria": g}))
        else:
            ops += _nova_igual(e, t, g)
    return ops


def _nova_igual(e, tipo: str, g: dict, camada: str | None = None) -> list[Operacao]:
    """Entidade nova (outro tipo) com as propriedades da original: camada, cor, tipo de linha,
    escala do tipo de linha e espessura (as três últimas por um OpModificar logo depois)."""
    cor = e.dxf.get("color", 256)
    ops: list[Operacao] = [
        OpAdicionar(entidade=NovaEntidade(tipo=tipo, camada=camada or e.dxf.get("layer", "0"), cor=None if cor == 256 else cor, geometria=g))
    ]
    props: dict[str, Any] = {}
    tl = e.dxf.get("linetype", "ByLayer")
    if str(tl).casefold() != "bylayer":
        props["tipo_linha"] = tl
    esc = float(e.dxf.get("ltscale", 1.0))
    if not math.isclose(esc, 1.0):
        props["escala_tipo_linha"] = esc
    esp = int(e.dxf.get("lineweight", -1))
    if esp != -1:
        props["espessura"] = esp
    if props:
        ops.append(OpModificar(handle="__copia__", alteracoes=props))
    return ops


def _resolver_copias(ctx: Contexto, ops: list[Operacao]) -> list[Operacao]:
    """Troca o marcador "__copia__" pelo handle novo-N da cópia criada logo antes."""
    from cad_ia.alteracoes import contar_novos

    base = contar_novos(ctx.rascunho.operacoes)
    saida: list[Operacao] = []
    for op in ops:
        if isinstance(op, OpModificar) and op.handle == "__copia__":
            op = OpModificar(handle=f"novo-{base + contar_novos(saida)}", alteracoes=op.alteracoes)
        saida.append(op)
    return saida


def _acrescentar(ctx: Contexto, ops: list[Operacao], feito: str) -> dict:
    r = _validar_e_acrescentar(ctx, _resolver_copias(ctx, ops))
    r["feito"] = feito
    return r


# ---------------------------------------------------------------- transformações


class EntradaEspelhar(EntradaAlvos):
    p1: Ponto
    p2: Ponto
    manter_original: bool = True


@ferramenta("espelhar", "Espelha pela reta p1-p2 (textos continuam legíveis).", edita=True)
def espelhar(ctx: Contexto, entrada: EntradaEspelhar) -> dict:
    hs = _alvos(ctx, entrada)
    p1, p2 = _pt(entrada.p1, "p1"), _pt(entrada.p2, "p2")
    if p1 == p2:
        raise ErroFerramenta("p1 e p2 precisam ser pontos diferentes")
    op = OpTransformar(handles=hs, espelho=(tuple(p1), tuple(p2)), copiar=entrada.manter_original)
    return _acrescentar(ctx, [op], f"{len(hs)} entidade(s) espelhada(s){' (cópia)' if entrada.manter_original else ''}")


class EntradaEscalar(EntradaAlvos):
    fator: float = Field(gt=0)
    base: Ponto | None = None


@ferramenta("escalar", "Escala entidades a partir de um ponto base.", edita=True)
def escalar(ctx: Contexto, entrada: EntradaEscalar) -> dict:
    hs = _alvos(ctx, entrada)
    centro = tuple(_pt(entrada.base, "base")) if entrada.base else None
    op = OpTransformar(handles=hs, escala=entrada.fator, centro=centro)
    return _acrescentar(ctx, [op], f"{len(hs)} entidade(s) escalada(s) {entrada.fator}x")


class EntradaMatrizRet(EntradaAlvos):
    linhas: int = Field(1, ge=1, le=100)
    colunas: int = Field(1, ge=1, le=100)
    dx: float = Field(0.0, description="entre colunas")
    dy: float = Field(0.0, description="entre linhas")


@ferramenta("matriz_retangular", "Copia entidades em linhas e colunas.", edita=True)
def matriz_retangular(ctx: Contexto, entrada: EntradaMatrizRet) -> dict:
    hs = _alvos(ctx, entrada)
    n = entrada.linhas * entrada.colunas - 1
    if n < 1:
        raise ErroFerramenta("informe mais de 1 linha ou coluna")
    if (entrada.colunas > 1 and entrada.dx == 0) or (entrada.linhas > 1 and entrada.dy == 0):
        raise ErroFerramenta("dx (colunas) e dy (linhas) não podem ser zero")
    if n * len(hs) > LIMITE_COPIAS:
        raise ErroFerramenta(f"cópias demais ({n * len(hs)}); máximo {LIMITE_COPIAS}")
    ops: list[Operacao] = [
        OpTransformar(handles=hs, dx=entrada.dx * j, dy=entrada.dy * i, copiar=True)
        for i in range(entrada.linhas)
        for j in range(entrada.colunas)
        if i or j
    ]
    return _acrescentar(ctx, ops, f"matriz {entrada.linhas}x{entrada.colunas}: {n * len(hs)} cópia(s)")


class EntradaMatrizPolar(EntradaAlvos):
    centro: Ponto
    quantidade: int = Field(ge=2, le=360, description="itens, contando o original")
    angulo_total: float = 360.0
    girar_itens: bool = True


@ferramenta("matriz_polar", "Copia entidades em volta de um centro.", edita=True)
def matriz_polar(ctx: Contexto, entrada: EntradaMatrizPolar) -> dict:
    if abs(entrada.angulo_total) < 1e-9:
        raise ErroFerramenta("angulo_total não pode ser 0 (as cópias ficariam empilhadas)")
    if abs(entrada.angulo_total) > 360.0 + 1e-9:
        raise ErroFerramenta("angulo_total vai de -360 a 360 (acima disso as cópias se sobrepõem)")
    hs = _alvos(ctx, entrada)
    n = entrada.quantidade
    if n - 1 > 0 and (n - 1) * len(hs) > LIMITE_COPIAS:
        raise ErroFerramenta(f"cópias demais ({(n - 1) * len(hs)}); máximo {LIMITE_COPIAS}")
    cheio = abs(abs(entrada.angulo_total) - 360.0) < 1e-9
    passo = entrada.angulo_total / (n if cheio else n - 1)
    c = _pt(entrada.centro, "centro")
    ops: list[Operacao] = []
    if entrada.girar_itens:
        ops = [OpTransformar(handles=hs, rotacao=passo * k, centro=tuple(c), copiar=True) for k in range(1, n)]
    else:
        doc = _doc(ctx)
        ap = _simulacao(ctx)
        from cad_ia.documento.geometria import unir

        caixa = unir((ap.caixa(_atual(doc, ap, h)) if ap else doc._calc.caixa(_atual(doc, ap, h))) for h in hs)
        if caixa is None:
            raise ErroFerramenta("não consegui achar o centro do conjunto")
        mx, my = (caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2
        for k in range(1, n):
            a = math.radians(passo * k)
            x = c[0] + (mx - c[0]) * math.cos(a) - (my - c[1]) * math.sin(a)
            y = c[1] + (mx - c[0]) * math.sin(a) + (my - c[1]) * math.cos(a)
            ops.append(OpTransformar(handles=hs, dx=x - mx, dy=y - my, copiar=True))
    return _acrescentar(ctx, ops, f"matriz polar de {n} item(ns): {(n - 1) * len(hs)} cópia(s)")


# ---------------------------------------------------------------- offset, aparar, estender, concordar


class EntradaOffset(EntradaEdicao):
    handle: str
    distancia: float = Field(gt=0)
    lado: Ponto = Field(description="ponto do lado")
    camada: str | None = None


@ferramenta("offset", "Paralela (offset) de linha, arco, círculo ou polilinha.", edita=True)
def offset(ctx: Contexto, entrada: EntradaOffset) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    h = entrada.handle.strip()
    e = _atual(doc, ap, h)
    tipo = e.dxftype()
    prims, fechado = _caminho(e)
    try:
        novo = cv.offset(prims, fechado, entrada.distancia, _p(_pt(entrada.lado, "lado")))
    except cv.ErroGeometria as ex:
        raise ErroFerramenta(str(ex)) from None
    t, g = _geo_do_caminho(tipo, novo, fechado)
    ops: list[Operacao] = [OpTransformar(handles=[h], copiar=True)]
    alt: dict[str, Any] = {"geometria": g}
    if entrada.camada:
        alt["camada"] = entrada.camada
    if t == tipo:
        ops.append(OpModificar(handle="__copia__", alteracoes=alt))
    else:  # POLYLINE antiga vira LWPOLYLINE
        ops = _nova_igual(e, t, g, entrada.camada)
    return _acrescentar(ctx, ops, f"offset de {h} a {entrada.distancia}")


class EntradaCorte(EntradaEdicao):
    handle: str
    ponto: Ponto
    arestas: list[str] = Field(default_factory=list, description="vazio = tudo o que encosta")
    selecao: str | None = Field(None, description="arestas")


def _handles_arestas(ctx: Contexto, entrada: EntradaCorte) -> list[str]:
    if not entrada.arestas and not entrada.selecao:
        return []
    return _alvos(ctx, EntradaAlvos(handles=entrada.arestas, selecao=entrada.selecao))


@ferramenta("aparar", "Apara (trim) o trecho do objeto, entre arestas de corte, que fica no ponto.", edita=True)
def aparar(ctx: Contexto, entrada: EntradaCorte) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    h = entrada.handle.strip()
    e = _atual(doc, ap, h)
    tipo = e.dxftype()
    prims, fechado = _caminho(e)
    informadas = _handles_arestas(ctx, entrada)
    hs = informadas or _arestas_perto(doc, ap, e, 0.0, h)
    arestas = _arestas(doc, ap, hs, h, informadas=bool(informadas))
    try:
        pedacos = cv.aparar(prims, fechado, arestas, _p(_pt(entrada.ponto, "ponto")))
    except cv.ErroGeometria as ex:
        msg = str(ex)
        if not informadas and "nenhuma aresta" in msg:
            msg = "nada cruza esse objeto para servir de aresta de corte; informe as arestas"
        raise ErroFerramenta(msg) from None
    geos = [_geo_do_caminho(tipo, p, False) for p in pedacos]
    ws = _larguras_lw(e)
    if ws:
        gorig = geometria(e)
        for (t, g), p in zip(geos, pedacos):
            if t == "LWPOLYLINE":
                g["larguras"] = _larguras_pedaco(gorig, ws, p, False)
    ops = _ops_substituir(h, e, geos)
    return _acrescentar(ctx, ops, f"{h} aparada: ficam {len(geos)} pedaço(s)")


def _estender_auto(doc: Documento, ap, e, h: str, prims: list[cv.Prim], clique) -> tuple[list[cv.Prim], str]:
    """Sem arestas informadas: procura o limite mais próximo no prolongamento da ponta, numa
    caixa em volta dela que cresce até a extensão do desenho. Uma interseção a uma distância d da
    ponta está dentro da caixa de meia-largura d, então a 1ª achada dentro da caixa é a mais perto."""
    no_fim = math.dist(prims[-1].p1, clique) <= math.dist(prims[0].p0, clique)
    ponta = prims[-1].p1 if no_fim else prims[0].p0
    c = ap.caixa(e) if ap is not None else doc._calc.caixa(e)
    tam = max(c[2] - c[0], c[3] - c[1]) if c else 1.0
    ext = doc.extensao()
    teto = max(tam, (max(ext.x1 - ext.x0, ext.y1 - ext.y0) * 2) if ext else tam) * 1.01
    if ext is not None:  # cobre a distância da ponta até o canto mais longe do desenho
        teto = max(teto, max(abs(ponta[0] - x) for x in (ext.x0, ext.x1)) + max(abs(ponta[1] - y) for y in (ext.y0, ext.y1)))
    novos = [x for x, n in (ap.novos.items() if ap is not None else []) if n is not None and x != h]
    raio = max(tam, 1e-9)
    while True:
        hs, _ = doc.consultar((ponta[0] - raio, ponta[1] - raio, ponta[0] + raio, ponta[1] + raio), limite=None, precisa=False)
        hs = [x for x in hs if x != h and (ap is None or ap.estado.get(x, 1) is not None)] + novos
        prims_ar: list[cv.Prim] = []
        for x in hs:
            prims_ar += arestas_de(_atual(doc, ap, x))
        if prims_ar:
            try:
                novo, lado = cv.estender(prims, prims_ar, clique)
            except cv.ErroGeometria:
                novo = None
            if novo is not None:
                fim = novo[-1].p1 if lado == "fim" else novo[0].p0
                if math.dist(fim, ponta) <= raio or raio >= teto:
                    return novo, lado
        if raio >= teto:
            raise ErroFerramenta("nenhum objeto no prolongamento dessa ponta até o limite do desenho; informe a aresta limite")
        raio = min(raio * 4, teto)


@ferramenta("estender", "Estende (extend) a ponta mais perto do ponto até a aresta limite.", edita=True)
def estender(ctx: Contexto, entrada: EntradaCorte) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    h = entrada.handle.strip()
    e = _atual(doc, ap, h)
    tipo = e.dxftype()
    if tipo not in ("LINE", "ARC", "LWPOLYLINE"):
        raise ErroFerramenta(f"só linha, arco e polilinha podem ser estendidos ({tipo})")
    prims, fechado = _caminho(e)
    if fechado:
        raise ErroFerramenta("polilinha fechada não tem ponta para estender")
    clique = _p(_pt(entrada.ponto, "ponto"))
    informadas = _handles_arestas(ctx, entrada)
    if informadas:
        arestas = _arestas(doc, ap, informadas, h)
        try:
            novo, ponta = cv.estender(prims, arestas, clique)
        except cv.ErroGeometria as ex:
            raise ErroFerramenta(f"{ex} (entre as arestas informadas)") from None
    else:
        novo, ponta = _estender_auto(doc, ap, e, h, prims, clique)
    _t, g = _geo_do_caminho(tipo, novo, False)
    return _acrescentar(ctx, [OpModificar(handle=h, alteracoes={"geometria": g})], f"{h} estendida ({ponta})")


class EntradaConcordar(EntradaAlvos):
    raio: float = Field(0.0, ge=0, description="0 = canto vivo")
    pontos: list[Ponto] | None = Field(None, description="lado a manter, 1 por linha")


@ferramenta("concordar", "Concorda (fillet) duas linhas, ou os cantos de uma polilinha.", edita=True)
def concordar(ctx: Contexto, entrada: EntradaConcordar) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    hs = _alvos(ctx, entrada)
    ents = [_atual(doc, ap, h) for h in hs]
    if len(hs) == 1 and ents[0].dxftype() == "LWPOLYLINE":
        if entrada.raio <= 0:
            raise ErroFerramenta("para polilinha informe raio > 0")
        g = geometria(ents[0])
        pts = [_p(p) for p in g["pontos"]]
        bul = g.get("bulges") or [0.0] * len(pts)
        origens: list = []
        novos, bulges, feitos, pulados = cv.concordar_polilinha(pts, bul, bool(g.get("fechada")), entrada.raio, origens)
        if not feitos:
            raise ErroFerramenta("nenhum canto reto coube esse raio")
        geo: dict[str, Any] = {"pontos": [list(p) for p in novos], "bulges": bulges}
        ws = _larguras_lw(ents[0])
        if ws:
            geo["larguras"] = [list(ws[i]) if k != "t1" else [ws[i][0], ws[i][0]] for i, k in origens]
        op = OpModificar(handle=hs[0], alteracoes={"geometria": geo})
        r = _acrescentar(ctx, [op], f"{feitos} canto(s) concordado(s)")
        if pulados:
            r["aviso"] = f"{pulados} canto(s) pulado(s): raio grande demais para os trechos"
        return r
    if len(hs) != 2 or any(e.dxftype() != "LINE" for e in ents):
        raise ErroFerramenta("informe duas linhas (LINE) ou uma polilinha")
    cliques: list = [_p(c) for c in list(entrada.pontos or [])[:2]]
    cliques += [None] * (2 - len(cliques))
    linhas = [(_p(geometria(e)["inicio"]), _p(geometria(e)["fim"])) for e in ents]
    try:
        n1, n2, arco = cv.concordar_retas(linhas[0], linhas[1], entrada.raio, tuple(cliques))
    except cv.ErroGeometria as ex:
        raise ErroFerramenta(str(ex)) from None
    ops: list[Operacao] = []
    for h, orig, (longe, novo) in zip(hs, linhas, (n1, n2)):
        # mantém o sentido original: troca só a ponta que não é a "longe"
        if math.dist(orig[0], longe) <= math.dist(orig[1], longe):
            g = {"inicio": list(longe), "fim": list(novo)}
        else:
            g = {"inicio": list(novo), "fim": list(longe)}
        ops.append(OpModificar(handle=h, alteracoes={"geometria": g}))
    if arco is not None:
        c, rr, a0, a1 = arco
        e0 = ents[0]
        ops += _nova_igual(e0, "ARC", {"centro": list(c), "raio": rr, "angulo_inicial": a0, "angulo_final": a1})
    return _acrescentar(ctx, ops, "canto vivo" if arco is None else f"concordância raio {entrada.raio}")


# ---------------------------------------------------------------- polilinha e propriedades


class EntradaVertices(EntradaEdicao):
    handle: str
    acao: Literal["inserir", "mover", "remover"]
    indice: int | None = Field(None, ge=0, description="0 = 1º; inserir: após ele")
    ponto: Ponto | None = Field(None, description="posição nova")
    perto: Ponto | None = Field(None, description="sem indice: o vértice/trecho mais perto")


@ferramenta("editar_vertices", "Insere, move ou remove um vértice de polilinha.", edita=True)
def editar_vertices(ctx: Contexto, entrada: EntradaVertices) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    h = entrada.handle.strip()
    e = _atual(doc, ap, h)
    if e.dxftype() != "LWPOLYLINE":
        raise ErroFerramenta(f"{h} não é LWPOLYLINE")
    g = geometria(e)
    pts = [_p(p) for p in g["pontos"]]
    bul = list(g.get("bulges") or [0.0] * len(pts))
    fechada = bool(g.get("fechada"))
    n = len(pts)
    ws = _larguras_lw(e)
    ponto = _p(_pt(entrada.ponto, "ponto")) if entrada.ponto is not None else None
    perto = _p(_pt(entrada.perto, "perto")) if entrada.perto is not None else None
    aviso = None
    if entrada.acao == "inserir":
        if ponto is None:
            raise ErroFerramenta("inserir precisa de 'ponto'")
        i = entrada.indice
        if i is None:
            # trecho mais perto pelo índice do vértice (vértices repetidos não deslocam o índice)
            ref = perto or ponto
            melhor = None
            for k in range(n if fechada else n - 1):
                a, b = pts[k], pts[(k + 1) % n]
                if math.dist(a, b) < cv.EPS:
                    continue
                d = cv.mais_perto([cv.arco_de_bulge(a, b, bul[k])], ref)[2]
                if melhor is None or d < melhor[0]:
                    melhor = (d, k)
            if melhor is None:
                raise ErroFerramenta("a polilinha não tem trecho com comprimento")
            i = melhor[1]
        if i >= n or (not fechada and i >= n - 1):
            raise ErroFerramenta(f"índice fora da polilinha (0 a {n - 1 if fechada else n - 2})")
        if bul[i]:
            aviso = "o trecho tinha arco; os dois pedaços ficam retos"
            bul[i] = 0.0
        pts.insert(i + 1, ponto)
        bul.insert(i + 1, 0.0)
        if ws:
            w0, w1 = ws[i]
            ws[i] = (w0, (w0 + w1) / 2)
            ws.insert(i + 1, ((w0 + w1) / 2, w1))
        feito = f"vértice inserido após o {i}"
    else:
        i = entrada.indice
        if i is None:
            ref = perto or (ponto if entrada.acao == "remover" else None)
            if ref is None:
                raise ErroFerramenta("informe 'indice' ou 'perto'")
            i = min(range(n), key=lambda k: math.dist(pts[k], ref))
        if i >= n:
            raise ErroFerramenta(f"índice fora da polilinha (0 a {n - 1})")
        if entrada.acao == "mover":
            if ponto is None:
                raise ErroFerramenta("mover precisa de 'ponto'")
            pts[i] = ponto
            feito = f"vértice {i} movido"
        else:
            if n <= 2:
                raise ErroFerramenta("a polilinha ficaria com menos de 2 vértices")
            if fechada and n <= 3:
                raise ErroFerramenta("a polilinha fechada ficaria com menos de 3 vértices; abra-a ou apague-a")
            del pts[i]
            del bul[i]
            if ws:
                del ws[i]
            # o trecho que agora liga o vértice anterior ao seguinte fica reto (no vértice 0 de uma
            # fechada, o anterior é o último: o trecho de fechamento)
            if i > 0:
                bul[i - 1] = 0.0
            elif fechada:
                bul[-1] = 0.0
            feito = f"vértice {i} removido"
    geo: dict[str, Any] = {"pontos": [list(p) for p in pts], "bulges": bul}
    if ws:
        geo["larguras"] = [list(w) for w in ws]
    op = OpModificar(handle=h, alteracoes={"geometria": geo})
    r = _acrescentar(ctx, [op], feito)
    if aviso:
        r["aviso"] = aviso
    return r


PropriedadeCopiavel = Literal["camada", "cor", "tipo_linha", "espessura", "escala_tipo_linha"]


class EntradaCombinar(EntradaAlvos):
    origem: str
    propriedades: list[PropriedadeCopiavel] | None = Field(None, description="padrão: todas")


@ferramenta("combinar_propriedades", "Copia camada, cor e tipo de linha da origem para os alvos (matchprop).", edita=True)
def combinar_propriedades(ctx: Contexto, entrada: EntradaCombinar) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    o = _atual(doc, ap, entrada.origem)
    valores = {
        "camada": o.dxf.get("layer", "0"),
        "cor": o.dxf.get("color", 256),
        "tipo_linha": o.dxf.get("linetype", "ByLayer"),
        "espessura": o.dxf.get("lineweight", -1),
        "escala_tipo_linha": o.dxf.get("ltscale", 1.0),
    }
    alt = {k: valores[k] for k in dict.fromkeys(entrada.propriedades or valores)}
    if not alt:
        raise ErroFerramenta("informe ao menos uma propriedade")
    hs = [h for h in _alvos(ctx, entrada) if h != entrada.origem.strip()]
    if not hs:
        raise ErroFerramenta("informe as entidades de destino")
    return _acrescentar(ctx, [OpModificar(handle=h, alteracoes=alt) for h in hs], f"{len(hs)} entidade(s) com {alt}")


# ---------------------------------------------------------------- cotas e hachuras


class EntradaCotar(EntradaEdicao):
    tipo: Literal["horizontal", "vertical", "alinhada", "raio", "diametro"]
    p1: Ponto | None = None
    p2: Ponto | None = None
    posicao: Ponto | None = Field(None, description="ponto da linha de cota")
    handle: str | None = Field(None, description="círculo/arco")
    angulo: float | None = Field(None, description="raio/diâmetro: direção (padrão: meio do arco, 45° no círculo)")
    texto: str | None = None
    estilo: str | None = None
    camada: str | None = None


def _camada_cotas(doc: Documento) -> str:
    cont = Counter(e.dxf.get("layer", "0") for e in doc.msp.query("DIMENSION"))
    if cont:
        return cont.most_common(1)[0][0]
    for c in doc.doc.layers:
        n = c.dxf.name
        if "cota" in n.casefold() or "dim" in n.casefold():
            return n
    return "COTAS"


@ferramenta("cotar", "Cota linear (p1, p2, posicao) ou de raio/diâmetro (handle), no estilo do desenho.", edita=True)
def cotar(ctx: Contexto, entrada: EntradaCotar) -> dict:
    doc = _doc(ctx)
    estilo = entrada.estilo or str(doc.doc.header.get("$DIMSTYLE", "Standard") or "Standard")
    g: dict[str, Any] = {"estilo": estilo}
    if entrada.texto:
        g["texto"] = entrada.texto
    if entrada.tipo in ("raio", "diametro"):
        if not entrada.handle:
            raise ErroFerramenta("cota de raio/diâmetro precisa do 'handle' do círculo ou arco")
        ap = _simulacao(ctx)
        e = _atual(doc, ap, entrada.handle)
        if e.dxftype() not in ("CIRCLE", "ARC"):
            raise ErroFerramenta(f"{entrada.handle} não é círculo nem arco")
        geo = geometria(e)
        ang = entrada.angulo
        if ang is None:
            if e.dxftype() == "ARC":  # no meio do arco (45° podia cair fora dele)
                a0, a1 = geo["angulo_inicial"], geo["angulo_final"]
                ang = (a0 + ((a1 - a0) % 360.0) / 2) % 360.0
            else:
                ang = 45.0
        g.update(tipo_cota=entrada.tipo, centro=geo["centro"], raio=geo["raio"], angulo=ang)
    else:
        if entrada.p1 is None or entrada.p2 is None or entrada.posicao is None:
            raise ErroFerramenta("cota linear precisa de p1, p2 e posicao")
        p1, p2 = _pt(entrada.p1, "p1"), _pt(entrada.p2, "p2")
        eixo = {"horizontal": 0, "vertical": 1}.get(entrada.tipo)
        if eixo is not None:
            tam = max(abs(p2[0] - p1[0]), abs(p2[1] - p1[1]), 1e-300)
            if abs(p2[eixo] - p1[eixo]) <= tam * 1e-9:
                outro = "vertical" if entrada.tipo == "horizontal" else "horizontal"
                raise ErroFerramenta(
                    f"p1 e p2 estão na mesma {'vertical' if eixo == 0 else 'horizontal'}: a cota {entrada.tipo} "
                    f"mediria 0; use tipo '{outro}' ou 'alinhada'"
                )
        g.update(p1=p1, p2=p2, posicao=_pt(entrada.posicao, "posicao"))
        if entrada.tipo == "alinhada":
            g["tipo_cota"] = "alinhada"
        else:
            g.update(tipo_cota="linear", angulo=0.0 if entrada.tipo == "horizontal" else 90.0)
    camada = entrada.camada or _camada_cotas(doc)
    op = OpAdicionar(entidade=NovaEntidade(tipo="DIMENSION", camada=camada, geometria=g))
    return _acrescentar(ctx, [op], f"cota {entrada.tipo} na camada {camada}")


class EntradaHachurar(EntradaAlvos):
    pontos: list[Ponto] | None = Field(None, description="contorno")
    ponto_interno: Ponto | None = Field(None, description="acha o contorno em volta")
    padrao: str = Field("SOLID", description="ANSI31, AR-CONC, NET...")
    escala: float | None = Field(None, gt=0, description="padrão: pelo tamanho do contorno")
    angulo: float = 0.0
    camada: str | None = None
    cor: int | None = Field(None, ge=0, le=256)


def _contorno_entidade(e) -> list:
    t = e.dxftype()
    g = geometria(e)
    if t == "CIRCLE":
        c, r = g["centro"], g["raio"]
        return [{"pontos": [[c[0] + r, c[1]], [c[0] - r, c[1]]], "bulges": [1.0, 1.0]}]
    if t in ("LWPOLYLINE", "POLYLINE") and g.get("pontos"):
        pts = g["pontos"]
        fechada = g.get("fechada") or (len(pts) > 2 and math.dist(pts[0], pts[-1]) < 1e-9)
        if not fechada:
            raise ErroFerramenta(f"{e.dxf.handle}: a polilinha não é fechada")
        if math.dist(pts[0], pts[-1]) < 1e-9:
            pts = pts[:-1]
        return [{"pontos": pts, "bulges": (g.get("bulges") or [0.0] * len(g["pontos"]))[: len(pts)]}]
    if t == "ELLIPSE" or t == "SPLINE":
        pts = [[v.x, v.y] for v in e.flattening(_tol_achatar(e))]
        tam = max((math.dist(pts[0], q) for q in pts), default=0.0)
        if len(pts) < 3 or math.dist(pts[0], pts[-1]) > max(tam * 1e-6, 1e-9):
            nome = "a spline" if t == "SPLINE" else "o arco de elipse"
            raise ErroFerramenta(f"{e.dxf.handle}: {nome} não é fechad{'a' if t == 'SPLINE' else 'o'}; não serve de contorno")
        return [{"pontos": pts[:-1]}]
    raise ErroFerramenta(f"{e.dxf.handle} ({t}) não serve de contorno: use polilinha fechada ou círculo")


LIMITE_CONTORNO = 4000  # entidades lidas para achar a região em volta do ponto


def _linhas_shapely(e) -> list:
    from shapely import LineString

    linhas = []
    for p in arestas_de(e):
        if isinstance(p, cv.Seg):
            linhas.append(LineString([p.p0, p.p1]))
        else:
            n = max(8, int(abs(p.varredura) / 5))
            linhas.append(LineString([p.ponto(k / n) for k in range(n + 1)]))
    return linhas


def _face_do_ponto(linhas: list, q):
    """Menor face fechada formada pelas linhas que contém q, já sem as ilhas (faces dentro dela)."""
    from shapely import polygonize, unary_union

    if not linhas:
        return None
    uniao = unary_union(linhas)
    faces = list(polygonize(list(getattr(uniao, "geoms", [uniao]))).geoms)
    com_q = [f for f in faces if f.contains(q)]
    if not com_q:
        return None
    face = min(com_q, key=lambda f: f.area)
    ilhas = [f for f in faces if f is not face and f.within(face)]
    if ilhas:
        face = face.difference(unary_union(ilhas))
        if face.geom_type != "Polygon":  # escolhe o pedaço que tem o ponto
            partes = [g for g in getattr(face, "geoms", []) if g.geom_type == "Polygon" and g.contains(q)]
            if not partes:
                return None
            face = partes[0]
    return face


def _contorno_por_ponto(doc: Documento, ap, q: tuple[float, float]) -> list:
    """Região fechada em volta do ponto (como o "ponto interno" do CAD): a menor face formada
    pelas linhas, arcos e polilinhas do desenho e do rascunho, sem as ilhas de dentro.

    Amplia a busca até achar uma face com o ponto; depois relê tudo o que toca a caixa dessa face
    (uma divisória fora da busca inicial ainda pode cortá-la) até a face parar de mudar."""
    from shapely import Point

    pq = Point(q)
    ext = doc.extensao()
    tam = max(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 100.0
    usados: set[str] = set()
    linhas: list = []
    if ap is not None:  # entidades novas do rascunho (novo-N) também fecham regiões
        for h, e in ap.novos.items():
            if e is not None:
                usados.add(h)
                linhas += _linhas_shapely(e)

    def carregar(caixa) -> tuple[int, int]:
        hs, total = doc.consultar(caixa, limite=LIMITE_CONTORNO, precisa=False)
        novos = 0
        for h in hs:
            if h in usados:
                continue
            usados.add(h)
            if ap is not None and ap.estado.get(h, 1) is None:
                continue
            e = ap.estado[h] if ap is not None and h in ap.estado else doc.entidade_dxf(h)
            ls = _linhas_shapely(e)
            if ls:
                linhas.extend(ls)
                novos += 1
        return novos, total

    raio = max(tam / 200, 1e-9)
    face = None
    while True:
        _n, total = carregar((q[0] - raio, q[1] - raio, q[0] + raio, q[1] + raio))
        face = _face_do_ponto(linhas, pq)
        if face is not None or total >= LIMITE_CONTORNO or raio > tam * 2:
            break
        raio *= 3
    for _ in range(20):
        if face is None:
            break
        n, total = carregar(face.bounds)
        if not n:
            break
        face = _face_do_ponto(linhas, pq)
        if total >= LIMITE_CONTORNO:
            break
    if face is None:
        raise ErroFerramenta("não achei uma região fechada em volta desse ponto")
    saida = [{"pontos": [list(p) for p in list(face.exterior.coords)[:-1]]}]
    for furo in face.interiors:
        saida.append({"pontos": [list(p) for p in list(furo.coords)[:-1]]})
    return saida


def _escala_padrao(padrao: str, contornos: list) -> float:
    """Escala da hachura pelo tamanho do contorno: ~20 linhas no menor lado, arredondada (1, 2, 2,5
    ou 5 x 10^k). O espaçamento dos padrões do ezdxf é em mm (ANSI31 = 3,175), o que num desenho em
    metros daria linhas a 3 m de distância."""
    from ezdxf.tools import pattern as padroes

    linhas = padroes.load().get(padrao.upper())
    if not linhas:
        return 1.0
    esp = []
    for ang, _base, (ox, oy), *_ in linhas:
        a = math.radians(ang)
        d = abs(math.cos(a) * oy - math.sin(a) * ox)
        if d > 1e-12:
            esp.append(d)
    if not esp:
        return 1.0
    xs, ys = [], []
    for c in contornos[:1]:
        pts = c["pontos"] if isinstance(c, dict) else c
        bul = c.get("bulges") if isinstance(c, dict) else None
        for p in _pontos_contorno(pts, bul):
            xs.append(p[0])
            ys.append(p[1])
    if not xs:
        return 1.0
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    lado = min(w, h) if min(w, h) > 0 else max(w, h)
    if lado <= 0:
        return 1.0
    alvo = lado / 20 / min(esp)
    k = math.floor(math.log10(alvo))
    m = alvo / 10**k
    m = min((1, 2, 2.5, 5, 10), key=lambda v: abs(math.log(m / v)))
    return float(f"{m * 10**k:.6g}")


def _pontos_contorno(pts: list, bulges: list | None) -> list[tuple[float, float]]:
    """Pontos (com arcos achatados) de um contorno fechado, para medir o tamanho."""
    from cad_ia.documento.geometria import pontos_polilinha

    return pontos_polilinha([_p(p) for p in pts], bulges, True)


@ferramenta("hachurar", "Hachura polilinhas fechadas/círculos (handles), um contorno (pontos) ou a região em volta de ponto_interno.", edita=True)
def hachurar(ctx: Contexto, entrada: EntradaHachurar) -> dict:
    doc = _doc(ctx)
    ap = _simulacao(ctx)
    contornos: list = []
    camada = entrada.camada
    if entrada.handles or entrada.selecao:
        for h in _alvos(ctx, entrada):
            e = _atual(doc, ap, h)
            contornos += _contorno_entidade(e)
            camada = camada or e.dxf.get("layer", "0")
    if entrada.pontos:
        if len(entrada.pontos) < 3:
            raise ErroFerramenta("o contorno precisa de ao menos 3 pontos")
        pts = [_pt(p, "pontos") for p in entrada.pontos]
        from shapely.geometry import Polygon

        if Polygon(pts).buffer(0).area <= 0:
            raise ErroFerramenta("o contorno não tem área (pontos alinhados ou repetidos)")
        contornos.append({"pontos": pts})
    if entrada.ponto_interno is not None:
        contornos += _contorno_por_ponto(doc, ap, _p(_pt(entrada.ponto_interno, "ponto_interno")))
    if not contornos:
        raise ErroFerramenta("informe handles/selecao, pontos ou ponto_interno")
    padrao = entrada.padrao.upper()
    escala = entrada.escala if entrada.escala is not None else (1.0 if padrao == "SOLID" else _escala_padrao(padrao, contornos))
    g = {"contornos": contornos, "padrao": padrao, "escala": escala, "angulo": entrada.angulo}
    camada = camada or "HACHURA"
    op = OpAdicionar(entidade=NovaEntidade(tipo="HATCH", camada=camada, cor=entrada.cor, geometria=g))
    esc = f" escala {escala:g}" if padrao != "SOLID" else ""
    return _acrescentar(ctx, [op], f"hachura {padrao}{esc} com {len(contornos)} contorno(s) na camada {camada}")


# ---------------------------------------------------------------- medir (só leitura)


def _area_hachura(e) -> float | None:
    """Área da hachura pela regra par-ímpar dos contornos (furos descontados)."""
    try:
        from ezdxf import path as ezpath
        from shapely.geometry import Polygon

        tol = _tol_achatar(e)
        regiao = None
        for p in ezpath.from_hatch(e):
            vs = [(v.x, v.y) for v in p.flattening(tol)]
            if len(vs) < 3:
                continue
            g = Polygon(vs).buffer(0)
            regiao = g if regiao is None else regiao.symmetric_difference(g)
        return None if regiao is None else float(regiao.area)
    except Exception:
        return None


def _area_caminho(prims: list[cv.Prim]) -> tuple[float, bool]:
    """(área, cruza_a_si_mesmo). Contorno simples: fórmula exata com arcos. Se cruza a si mesmo
    (um "8"), a fórmula com sinal cancela os laços; aí soma as partes (make_valid)."""
    import shapely
    from shapely.geometry import Polygon

    pts = []
    for p in prims:
        if isinstance(p, cv.Seg):
            pts.append(p.p0)
        else:
            n = max(8, int(abs(p.varredura) / 2))
            pts += [p.ponto(k / n) for k in range(n)]
    if len(pts) >= 3:
        poli = Polygon(pts)
        if not poli.is_valid:
            return float(shapely.make_valid(poli).area), True
    return cv.area(prims), False


class EntradaMedir(Entrada):
    pontos: list[Ponto] | None = None
    handles: list[str] = Field(default_factory=list)
    selecao: str | None = None
    intersecoes: bool = False


@ferramenta("medir", "Mede distâncias entre pontos e comprimento, área e interseções de entidades.")
def medir(ctx: Contexto, entrada: EntradaMedir) -> dict:
    doc = _doc(ctx)
    casas = _casas(doc)
    r: dict[str, Any] = {}
    if entrada.pontos:
        pts = [_p(_pt(p, "pontos")) for p in entrada.pontos]
        if len(pts) < 2:
            raise ErroFerramenta("informe ao menos 2 pontos")
        trechos = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
        r["distancia"] = _arred(sum(trechos), casas)
        if len(pts) == 2:
            dx, dy = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
            r.update(dx=_arred(dx, casas), dy=_arred(dy, casas), angulo=round(math.degrees(math.atan2(dy, dx)) % 360, 4))
        else:
            r["trechos"] = _arred(trechos, casas)
    hs = _alvos(ctx, EntradaAlvos(handles=entrada.handles, selecao=entrada.selecao)) if (entrada.handles or entrada.selecao) else []
    if hs:
        ap = _simulacao(ctx)
        itens = []
        caminhos = {}
        tot_c = tot_a = 0.0
        for h in hs[:500]:
            e = _atual(doc, ap, h)
            t = e.dxftype()
            d: dict[str, Any] = {"handle": h, "tipo": t}
            try:
                prims, fechado = cv.caminho_de_geometria(t, geometria(e))
            except (cv.ErroGeometria, KeyError):
                prims, fechado = arestas_de(e), False
            if prims:
                caminhos[h] = prims
                L = cv.comprimento(prims)
                tot_c += L
                if not fechado and len(prims) > 1 and math.dist(prims[0].p0, prims[-1].p1) <= cv.tol_de(prims) * 10:
                    fechado = True  # aberta, mas o último ponto é o primeiro: tem área
                d["perimetro" if fechado else "comprimento"] = _arred(L, casas)
                if fechado:
                    A, cruza = _area_caminho(prims)
                    tot_a += A
                    d["area"] = _arred(A, casas)
                    if cruza:
                        d["aviso"] = "o contorno cruza a si mesmo: área = soma das partes"
            elif t == "HATCH":
                A = _area_hachura(e)
                if A is not None:
                    tot_a += A
                    d["area"] = _arred(A, casas)
            itens.append(d)
        r["entidades"] = itens[:20]
        if len(itens) > 20:
            r["entidades_omitidas"] = len(itens) - 20  # os totais abaixo valem para todas
        if len(itens) > 1:
            r["total_comprimento"] = _arred(tot_c, casas)
            if tot_a:
                r["total_area"] = _arred(tot_a, casas)
        if entrada.intersecoes:
            lista = list(caminhos.items())[:200]
            pontos = []
            for i in range(len(lista)):
                for j in range(i + 1, len(lista)):
                    tol = cv.tol_de(lista[i][1] + lista[j][1])
                    for q in cv.intersecoes(lista[i][1], lista[j][1], tol):
                        pontos.append({"ponto": _arred(list(q), casas), "entre": [lista[i][0], lista[j][0]]})
                        if len(pontos) >= 200:
                            break
            r["intersecoes"] = pontos
    if not r:
        raise ErroFerramenta("informe pontos ou handles/selecao")
    return r
