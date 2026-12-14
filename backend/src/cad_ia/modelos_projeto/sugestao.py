"""Varredura do desenho, sugestão de modelos, definição a partir de seleção e ocorrências."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass

from cad_ia.documento.geometria import bloco_info
from cad_ia.eletrica.catalogo import Catalogo, camada_ignorada, classificar_bloco
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.texto import bitola_em_texto, circuito_em_texto, normalizar
from cad_ia.modelos_projeto import percurso as P
from cad_ia.modelos_projeto.esquema import (
    TIPOS_PERCURSO,
    Anotacao,
    AtributoModelo,
    LinhaPerfil,
    ModeloPercurso,
    ModeloSimbolo,
    detectar_formato,
    tipos_simbolo,
)

TIPOS_TRACO = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE"}


class ErroSelecao(ValueError):
    """A seleção não serve como modelo (mensagem em português dizendo o que selecionar)."""


@dataclass
class Insercao:
    handle: str
    nome: str
    camada: str
    escala: tuple[float, float, float]
    rot: float
    atributos: dict[str, str]
    ordem: int


@dataclass
class Traco:
    handle: str
    tipo: str
    camada: str
    tipo_linha: str
    da_camada: bool
    cor: int | None
    espessura: int | None
    ordem: int


@dataclass
class Varredura:
    insercoes: list[Insercao]
    tracos: list[Traco]


def _id(prefixo: str, *partes: str) -> str:
    return prefixo + hashlib.sha1("|".join(p.casefold() for p in partes).encode()).hexdigest()[:8]


def id_simbolo_sugerido(bloco: str, camada: str) -> str:
    return _id("s", bloco, camada)


def id_percurso_sugerido(camada: str) -> str:
    return _id("p", camada)


def varrer(doc) -> Varredura:
    v = getattr(doc, "_varredura_modelos", None)
    if v is not None:
        return v
    ins: list[Insercao] = []
    tr: list[Traco] = []
    camadas_lt: dict[str, str] = {}
    try:
        for ly in doc.doc.layers:
            camadas_lt[ly.dxf.name.casefold()] = ly.dxf.get("linetype", "Continuous")
    except Exception:  # noqa: BLE001
        pass
    for h, e in doc.entidades_msp.items():
        t = e.dxftype()
        ordem = doc.ordem_msp.get(h, 0)
        if t == "INSERT":
            b = bloco_info(e)
            ins.append(Insercao(h, b.nome, e.dxf.get("layer", "0"), tuple(b.escala), b.rotacao, dict(b.atributos), ordem))
        elif t in TIPOS_TRACO:
            camada = e.dxf.get("layer", "0")
            lt = str(e.dxf.get("linetype", "BYLAYER"))
            da_camada = lt.upper() == "BYLAYER"
            if da_camada:
                lt = camadas_lt.get(camada.casefold(), "Continuous")
            cor = e.dxf.get("color", 256)
            lw = e.dxf.get("lineweight", -1)
            tr.append(Traco(h, t, camada, lt, da_camada, None if cor in (None, 256) else int(cor),
                            None if lw in (None, -1, -3) else int(lw), ordem))
    v = Varredura(ins, tr)
    doc._varredura_modelos = v
    return v


def _moda(valores):
    return Counter(valores).most_common(1)[0][0]


# ---------------------------------------------------------------- símbolos


def _modelo_de_insercao(doc, ex: Insercao, grupo: list[Insercao], tipo: str, nome: str, descricao: str,
                        origem: str, mid: str, categoria: str | None) -> ModeloSimbolo:
    atributos: dict[str, AtributoModelo] = {}
    for tag, val in ex.atributos.items():
        todos = [g.atributos.get(tag, "") for g in grupo]
        nao_vazios = [x for x in todos if str(x).strip()]
        comum = _moda(nao_vazios) if nao_vazios else None
        exemplo = val if str(val).strip() else (comum or "")
        fmt, un, esp = detectar_formato(exemplo)
        atributos[tag] = AtributoModelo(exemplo=exemplo, formato=fmt, unidade=un, espaco=esp,
                                        constante=len(set(todos)) == 1, comum=comum)
    estilo = altura = None
    try:
        e = doc.entidade_dxf(ex.handle)
        for a in getattr(e, "attribs", []):
            estilo, altura = a.dxf.get("style"), float(a.dxf.get("height", 0) or 0) or None
            break
    except Exception:  # noqa: BLE001
        pass
    return ModeloSimbolo(
        id=mid, tipo=tipo, nome=nome, descricao=descricao, bloco=ex.nome, camada=ex.camada,
        escala=tuple(round(x, 6) for x in ex.escala), rotacao=round(ex.rot, 4), estilo_texto=estilo,
        altura_texto=altura, atributos=atributos, handle_origem=ex.handle, ocorrencias=len(grupo),
        origem=origem, versao_definicao=getattr(doc, "versao", None), categoria=categoria,
    )


def _exemplar_tipico(grupo: list[Insercao]) -> Insercao:
    cam = _moda([g.camada for g in grupo])
    g1 = [g for g in grupo if g.camada == cam]
    esc = _moda([tuple(round(x, 4) for x in g.escala) for g in g1])
    g2 = [g for g in g1 if tuple(round(x, 4) for x in g.escala) == esc]
    rot = _moda([round(g.rot % 360, 1) for g in g2])
    g3 = [g for g in g2 if round(g.rot % 360, 1) == rot]
    return max(g3, key=lambda g: (sum(1 for x in g.atributos.values() if str(x).strip()), -g.ordem))


def blocos_usados(doc, catalogo: Catalogo, ajustes: AjustesProjeto | None, excluir: set[str] | None = None):
    """{nome_cf: {nome, grupo:[Insercao], categoria, camadas}} só de blocos classificados (elétricos)."""
    ajustes = ajustes or AjustesProjeto()
    por_bloco: dict[str, list[Insercao]] = {}
    for i in varrer(doc).insercoes:
        if camada_ignorada(i.camada, catalogo) or (excluir and i.handle in excluir):
            continue
        por_bloco.setdefault(i.nome.casefold(), []).append(i)
    saida = {}
    for k, grupo in por_bloco.items():
        cam = _moda([g.camada for g in grupo])
        cl = classificar_bloco(grupo[0].nome, cam, sorted({t for g in grupo for t in g.atributos}), catalogo, ajustes.blocos)
        if cl.categoria is None:
            continue
        saida[k] = {"nome": grupo[0].nome, "grupo": grupo, "categoria": cl.categoria, "camada": cam}
    return saida


def sugerir_simbolos(doc, catalogo, ajustes=None, excluir=None, ja_cobertos: set[str] = frozenset()) -> list[ModeloSimbolo]:
    usados = blocos_usados(doc, catalogo, ajustes, excluir)
    por_cat = Counter(u["categoria"].id for u in usados.values())
    saida = []
    for k, u in sorted(usados.items(), key=lambda kv: -len(kv[1]["grupo"])):
        if k in ja_cobertos:
            continue
        cat = u["categoria"]
        ex = _exemplar_tipico(u["grupo"])
        tipo = cat.id if cat.id in tipos_simbolo() else "outro"
        nome = cat.nome if por_cat[cat.id] == 1 else f"{cat.nome} ({u['nome']})"
        saida.append(_modelo_de_insercao(doc, ex, u["grupo"], tipo, nome,
                                         f"Bloco {u['nome']}, camada {ex.camada}", "sugerido",
                                         id_simbolo_sugerido(u["nome"], ex.camada), cat.id))
    return saida


# ---------------------------------------------------------------- percursos


_RE_TIPO = [
    (r"ELETROCALHA|CALHA", "eletrocalha"),
    (r"PERFILADO", "perfilado"),
    (r"LEITO", "leito"),
    (r"ELETRODUTO|DUTO|CONDUITE", "eletroduto"),
    (r"FIACAO|CONDUTOR|CABO", "fiacao"),
]


def tipo_percurso_da_camada(camada: str, papel: str = "") -> str | None:
    n = normalizar(camada)
    for rx, t in _RE_TIPO:
        if re.search(rx, n):
            return t
    p = normalizar(papel)
    if p.startswith("ELETRODUTO"):
        return "eletroduto"
    if p.startswith("FIACAO"):
        return "fiacao"
    return None


def _pontos_poli(doc, h: str):
    """(pontos, fechada) de LINE/LWPOLYLINE reta; None se tem arco ou outro tipo."""
    e = doc.entidade_dxf(h)
    t = e.dxftype()
    if t == "LINE":
        return [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)], False
    if t == "LWPOLYLINE":
        pts = e.get_points("xyb")
        if any(abs(b) > 1e-9 for *_, b in pts):
            return None
        return [(x, y) for x, y, _ in pts], bool(e.closed)
    return None


def _texto_de(e) -> str:
    try:
        return e.plain_text() if e.dxftype() == "MTEXT" else str(e.dxf.get("text", ""))
    except Exception:  # noqa: BLE001
        return ""


def _formato_anotacao(txt: str) -> str | None:
    if re.search(r"#\s*\d", txt):
        return "secao"
    if bitola_em_texto(txt):
        return "bitola"
    if re.fullmatch(r"\s*\d+\s*[xX×]\s*\d+\s*(mm)?\s*", txt):
        return "dimensao"
    if circuito_em_texto(txt):
        return "circuito"
    return None


def detectar_anotacao(doc, handles_exemplo: list[str], extra_textos: list[str] | None = None) -> Anotacao | None:
    """Texto junto ao trecho com padrão reconhecível (#2,5, Ø20, 100x50, circuito)."""
    cand = [doc.entidade_dxf(h) for h in (extra_textos or []) if doc.tem(h)]
    if not cand:
        cx = [doc.caixa_de(h) for h in handles_exemplo if doc.caixa_de(h)]
        if cx:
            alt = doc.altura_texto_tipica()
            cai = (min(c[0] for c in cx) - 3 * alt, min(c[1] for c in cx) - 3 * alt,
                   max(c[2] for c in cx) + 3 * alt, max(c[3] for c in cx) + 3 * alt)
            hs, _ = doc.consultar(cai, tipos=["TEXT", "MTEXT"], limite=40)
            cand = [doc.entidade_dxf(h) for h in hs]
    for e in cand:
        txt = _texto_de(e).strip()
        fmt = _formato_anotacao(txt)
        if fmt:
            h = float(e.dxf.get("height", 0) or e.dxf.get("char_height", 0) or 0) or None
            return Anotacao(formato=fmt, exemplo=txt, camada=e.dxf.get("layer"), altura=h, estilo=e.dxf.get("style"))
    return None


def _perfil_de(tr: Traco, fator: float) -> LinhaPerfil:
    return LinhaPerfil(fator=round(fator, 6), camada=tr.camada, tipo_linha=tr.tipo_linha,
                       tipo_linha_da_camada=tr.da_camada, cor=tr.cor, espessura=tr.espessura)


def _traco_de(doc, h: str) -> Traco:
    return next(t for t in varrer(doc).tracos if t.handle == h)


def inferir_percurso(doc, handles: list[str], tipo: str, nome: str, descricao: str, origem: str,
                     mid: str, textos: list[str] | None = None) -> ModeloPercurso:
    """Percurso a partir de entidades de linha já desenhadas. Recusa (ErroSelecao) se não der com segurança."""
    tracos = {t.handle: t for t in varrer(doc).tracos}
    hs = [h for h in handles if h in tracos]
    if not hs:
        raise ErroSelecao("selecione a linha (ou as linhas paralelas) do percurso")
    base = dict(id=mid, tipo=tipo, nome=nome, descricao=descricao, origem=origem, handles_origem=hs,
                versao_definicao=getattr(doc, "versao", None))
    anot = detectar_anotacao(doc, hs, textos)
    if len(hs) == 1:
        pp = _pontos_poli(doc, hs[0])
        t = tracos[hs[0]]
        if pp is not None and pp[1]:  # fechada: retângulo alongado?
            try:
                eixo, L = P.inferir_retangulo(pp[0])
            except P.ErroPercurso as e:
                raise ErroSelecao(f"{e}. Selecione uma linha aberta (percurso simples) ou as duas bordas do percurso") from None
            perfil = [_perfil_de(t, -1.0), _perfil_de(t, 1.0)]
            return ModeloPercurso(perfil=perfil, largura=round(L, 6), tampa="reta", anotacao=anot,
                                  variantes={f"{TIPOS_PERCURSO.get(tipo, tipo)} {_fmt(L)}": round(L, 6)}, **base)
        return ModeloPercurso(perfil=[_perfil_de(t, 0.0)], largura=0.0, anotacao=anot, **base)
    listas = []
    for h in hs:
        pp = _pontos_poli(doc, h)
        if pp is None or pp[1]:
            raise ErroSelecao("para inferir a largura preciso de linhas retas ou polilinhas abertas sem arcos; "
                              "selecione só as bordas do percurso")
        listas.append(pp[0])
    try:
        eixo, L, fatores, cantos = P.inferir_paralelas(listas)
    except P.ErroPercurso as e:
        raise ErroSelecao(str(e)) from None
    perfil = sorted((_perfil_de(tracos[h], f) for h, f in zip(hs, fatores)), key=lambda p: p.fator)
    return ModeloPercurso(perfil=perfil, largura=round(L, 6), cantos=cantos, anotacao=anot,
                          variantes={f"{TIPOS_PERCURSO.get(tipo, tipo)} {_fmt(L)}": round(L, 6)}, **base)


def _fmt(v: float) -> str:
    return f"{v:g}" if abs(v - round(v)) > 1e-9 else str(int(round(v)))


def sugerir_percursos(doc, indice, catalogo, ja_cobertos: set[str] = frozenset(), excluir: set[str] | None = None) -> list[ModeloPercurso]:
    papeis = {c.nome.casefold(): c.papel for c in (indice.camadas if indice else [])}
    por_camada: dict[str, list[Traco]] = {}
    for t in varrer(doc).tracos:
        if excluir and t.handle in excluir:
            continue
        por_camada.setdefault(t.camada, []).append(t)
    saida = []
    for camada, trs in sorted(por_camada.items()):
        tipo = tipo_percurso_da_camada(camada, papeis.get(camada.casefold(), ""))
        if tipo is None or id_percurso_sugerido(camada) in ja_cobertos:
            continue
        mid = id_percurso_sugerido(camada)
        desc = f"Camada {camada}"
        m = None
        if tipo in ("eletrocalha", "perfilado", "leito"):
            m = _achar_pares(doc, trs, tipo, mid, desc)
        if m is None:
            chave = _moda([(t.tipo_linha.casefold(), t.cor, t.espessura) for t in trs])
            ex_g = [t for t in trs if (t.tipo_linha.casefold(), t.cor, t.espessura) == chave]
            ex = ex_g[len(ex_g) // 2]
            m = ModeloPercurso(id=mid, tipo=tipo, nome=TIPOS_PERCURSO[tipo], descricao=desc,
                               perfil=[_perfil_de(ex, 0.0)], handles_origem=[ex.handle], origem="sugerido",
                               anotacao=detectar_anotacao(doc, [ex.handle]), versao_definicao=getattr(doc, "versao", None))
        m.ocorrencias = len(ocorrencias_percurso(doc, m)) - len([h for h in ocorrencias_percurso(doc, m) if excluir and h in excluir])
        saida.append(m)
    por_tipo = Counter(m.tipo for m in saida)
    for m in saida:
        if por_tipo[m.tipo] > 1:
            m.nome = f"{m.nome} ({m.camada})"
    return saida


def _achar_pares(doc, trs: list[Traco], tipo: str, mid: str, desc: str) -> ModeloPercurso | None:
    """Pares de linhas paralelas (mesmos vértices) de largura constante na camada. Heurística limitada: olha até
    80 entidades e, para cada uma, só as vizinhas dentro de uma faixa estreita."""
    cand = []
    for t in trs[:80]:
        pp = _pontos_poli(doc, t.handle)
        if pp and not pp[1]:
            cand.append((t, pp[0]))
    larguras: Counter = Counter()
    exemplo: dict[float, tuple[Traco, Traco, float]] = {}
    for i, (ta, pa) in enumerate(cand):
        ca = doc.caixa_de(ta.handle)
        for tb, pb in cand[i + 1:]:
            cb = doc.caixa_de(tb.handle)
            if not ca or not cb or len(pa) != len(pb):
                continue
            if max(ca[0], cb[0]) > min(ca[2], cb[2]) + 1e-9 and max(ca[1], cb[1]) > min(ca[3], cb[3]) + 1e-9:
                continue
            try:
                _, L, f, _c = P.inferir_paralelas([pa, pb])
            except P.ErroPercurso:
                continue
            k = round(L, 3)
            larguras[k] += 1
            exemplo.setdefault(k, (ta, tb, L))
    if not larguras:
        return None
    k = larguras.most_common(1)[0][0]
    ta, tb, L = exemplo[k]
    nome_t = TIPOS_PERCURSO[tipo]
    variantes = {f"{nome_t} {_fmt(w)}": w for w in sorted(larguras)}
    perfil = [_perfil_de(ta, -1.0), _perfil_de(tb, 1.0)]
    return ModeloPercurso(id=mid, tipo=tipo, nome=nome_t, descricao=desc, perfil=perfil, largura=k, variantes=variantes,
                          handles_origem=[ta.handle, tb.handle], origem="sugerido",
                          avisos=[f"largura inferida de pares paralelos (largura mais comum: {k:g})"],
                          versao_definicao=getattr(doc, "versao", None))


def contar_percurso(doc, m: ModeloPercurso) -> int:
    return len(ocorrencias_percurso(doc, m))


def ocorrencias_percurso(doc, m: ModeloPercurso) -> list[str]:
    if not m.perfil:
        return []
    chaves = {(p.camada.casefold(), p.tipo_linha.casefold()) for p in m.perfil}
    return [t.handle for t in varrer(doc).tracos if (t.camada.casefold(), t.tipo_linha.casefold()) in chaves]


# ---------------------------------------------------------------- definir a partir da seleção


def definir_de_selecao(doc, handles: list[str], tipo: str | None, nome: str, descricao: str, catalogo: Catalogo,
                       ajustes: AjustesProjeto | None, mid: str, origem: str = "manual"):
    """ModeloSimbolo (1 INSERT) ou ModeloPercurso (linhas, com textos opcionais). Recusa o resto."""
    hs = list(dict.fromkeys(h for h in handles if h))
    if not hs:
        raise ErroSelecao("nada selecionado: toque no símbolo (ou nas linhas) que serve de modelo")
    for h in hs:
        if not doc.tem(h):
            raise ErroSelecao(f"a entidade {h} não está no desenho (versão atual)")
    tipos = {h: doc.entidade_dxf(h).dxftype() for h in hs}
    inserts = [h for h, t in tipos.items() if t == "INSERT"]
    tracos = [h for h, t in tipos.items() if t in TIPOS_TRACO]
    textos = [h for h, t in tipos.items() if t in ("TEXT", "MTEXT")]
    if inserts and not tracos and not textos:
        por_nome = {doc.entidade_dxf(h).dxf.name.casefold() for h in inserts}
        if len(por_nome) > 1:
            raise ErroSelecao("a seleção tem blocos diferentes; selecione um símbolo de cada vez")
        v = {i.handle: i for i in varrer(doc).insercoes}
        ex = v[inserts[0]]
        grupo = [i for i in varrer(doc).insercoes if i.nome.casefold() == ex.nome.casefold()
                 and not camada_ignorada(i.camada, catalogo)] or [ex]
        cl = classificar_bloco(ex.nome, ex.camada, list(ex.atributos), catalogo, (ajustes or AjustesProjeto()).blocos)
        t = tipo or (cl.categoria.id if cl.categoria and cl.categoria.id in tipos_simbolo() else "outro")
        if t not in tipos_simbolo():
            raise ErroSelecao(f"tipo de símbolo inválido: {t!r}")
        return _modelo_de_insercao(doc, ex, grupo, t, nome, descricao, origem, mid, cl.categoria.id if cl.categoria else None)
    if tracos and not inserts:
        t = tipo or tipo_percurso_da_camada(_traco_de(doc, tracos[0]).camada) or "outro"
        if t not in TIPOS_PERCURSO:
            raise ErroSelecao(f"tipo de percurso inválido: {t!r} (use {', '.join(TIPOS_PERCURSO)})")
        m = inferir_percurso(doc, tracos, t, nome, descricao, origem, mid, textos)
        m.ocorrencias = contar_percurso(doc, m)
        return m
    raise ErroSelecao(
        "nesta versão só dá para usar como modelo: (1) um símbolo que seja bloco (um INSERT), ou (2) linhas de "
        "percurso (uma linha para eletroduto; as bordas paralelas para eletrocalha). Símbolos explodidos (traços "
        "soltos) ainda não são aceitos: reagrupe-os num bloco antes (ou peça à IA para criar o bloco)")


# ---------------------------------------------------------------- ocorrências


def ocorrencias_simbolo(doc, m: ModeloSimbolo, catalogo: Catalogo | None = None, excluir: set[str] | None = None) -> list[str]:
    alvo = m.bloco.casefold()
    return [i.handle for i in varrer(doc).insercoes
            if i.nome.casefold() == alvo and not (excluir and i.handle in excluir)
            and not (catalogo and camada_ignorada(i.camada, catalogo))]


def ocorrencias(doc, m, catalogo=None, excluir=None) -> list[str]:
    if isinstance(m, ModeloSimbolo):
        return ocorrencias_simbolo(doc, m, catalogo, excluir)
    hs = ocorrencias_percurso(doc, m)
    return [h for h in hs if not (excluir and h in excluir)]


def revalidar(doc, m, catalogo=None, excluir=None) -> None:
    """Atualiza ocorrências e situação contra a versão `doc` (não grava)."""
    m.avisos = [a for a in m.avisos if not a.startswith("versão:")]
    hs = [m.handle_origem] if isinstance(m, ModeloSimbolo) else list(m.handles_origem)
    cx = [doc.caixa_de(h) for h in hs if h and doc.caixa_de(h)]
    m.caixa_origem = ([min(c[0] for c in cx), min(c[1] for c in cx), max(c[2] for c in cx), max(c[3] for c in cx)]
                      if cx else None)
    if isinstance(m, ModeloSimbolo):
        m.ocorrencias = len(ocorrencias_simbolo(doc, m, catalogo, excluir))
        if doc.bloco_existe(m.bloco) is None:
            m.situacao = "bloco_ausente"
            m.avisos.append(f"versão: o bloco {m.bloco} não existe mais neste desenho")
        elif not m.handle_origem or not doc.tem(m.handle_origem) or \
                doc.entidade_dxf(m.handle_origem).dxftype() != "INSERT" or \
                doc.entidade_dxf(m.handle_origem).dxf.name.casefold() != m.bloco.casefold():
            m.situacao = "exemplar_ausente"
            m.avisos.append("versão: o símbolo de origem não existe mais; o modelo continua valendo pelo bloco")
        else:
            m.situacao = "ok"
    else:
        m.ocorrencias = len(ocorrencias(doc, m, catalogo, excluir))
        camadas = doc.nomes_camadas()
        falta = [p.camada for p in m.perfil if p.camada.casefold() not in camadas]
        if falta:
            m.situacao = "bloco_ausente"
            m.avisos.append(f"versão: camada {falta[0]} não existe neste desenho")
        elif not m.handles_origem or not all(doc.tem(h) for h in m.handles_origem):
            m.situacao = "exemplar_ausente"
            m.avisos.append("versão: as linhas de origem não existem mais; o modelo continua valendo pelo perfil")
        else:
            m.situacao = "ok"
