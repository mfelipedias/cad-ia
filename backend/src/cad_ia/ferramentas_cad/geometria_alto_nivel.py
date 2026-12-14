"""Geometria de alto nível, determinística: a IA diz O QUE quer (aproximar do muro, alinhar,
deslocar, distribuir) e o código faz a conta. Nada de trigonometria no raciocínio do modelo e
nenhuma conferência por imagem: a checagem (checagem.py) acompanha o retorno de toda edição.

Tudo opera sobre conjuntos (`selecao="S1"`) e referências dadas por conjunto, handle ou camada
(`referencia="MURO"`). A lógica pura (pegada de um objeto, deslocamento até a folga, direção,
posições de distribuição) fica em funções sem ferramenta, testáveis sem IA; as ferramentas só
resolvem argumentos, chamam a lógica e acrescentam as operações ao rascunho com as ops de sempre
(`OpTransformar` para mover; `OpModificar` com geometria parcial para arrastar as pontas de
eletroduto), então prévia e aceite funcionam sem operação nova.

OBJETOS, não entidades soltas: ao mover "um poste", o símbolo e o rótulo vão juntos.
`objetos_do_conjunto` é o ÚNICO ponto que agrupa: com índice semântico (`documento/indice.py`) usa os
grupos `tipo="simbolo"` (INSERT + seus textos, calculados no desenho inteiro); o que o índice não
cobre (e o desenho sem índice) cai no agrupamento por proximidade dentro do conjunto
(`_agrupar_local`: INSERT/CIRCLE + textos vizinhos).

`levar_conexoes` (mover_com_conexoes): ao mover um símbolo (INSERT), as pontas de LINE/LWPOLYLINE
que encostam na caixa dele (tolerância ~2 mm na unidade do desenho) acompanham o movimento; vértices
internos e junções ficam; trechos ortogonais que ficarem inclinados NÃO são recusados: a
checagem informa quantos. (Ideia de normalização de símbolos do autocad-mcp, MIT, só como abordagem.)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Literal

import shapely
import shapely.affinity
from pydantic import Field
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box
from shapely.geometry.base import BaseGeometry
from shapely.ops import linemerge, nearest_points, unary_union
from shapely.strtree import STRtree

from cad_ia.alteracoes import ErroOperacao
from cad_ia.documento import Documento
from cad_ia.documento.selecao import forma_real
from cad_ia.ferramentas_cad.cad import (
    EntradaAlvos,
    Ponto,
    _alvos,
    _arred,
    _casas,
    _conjunto,
    _doc,
    _pt,
    _selecoes,
    _RE_ID_INDICE,
    _validar_e_acrescentar,
    conjunto_do_indice,
)
from cad_ia.ferramentas_cad.checagem import Estado, e_condutor, pontas, simulacao, tolerancia, _dentro, _expandir
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos import OpModificar, OpTransformar, Operacao

TIPOS_TEXTO = ("TEXT", "MTEXT", "ATTRIB")
TIPOS_ANCORA = ("INSERT", "CIRCLE")  # o que um rótulo acompanha
MAX_OBJETOS = 5000
MAX_SEGMENTOS_REFERENCIA = 50_000
ZERO = 1e-9


# ---------------------------------------------------------------- leitura do estado


def estado_atual(ctx: Contexto, doc: Documento | None = None) -> Estado:
    """O desenho como está no rascunho (a IA e as ferramentas veem o que já foi proposto)."""
    doc = doc or _doc(ctx)
    try:
        return Estado(doc, simulacao(ctx))
    except ErroOperacao as e:
        raise ErroFerramenta(
            f"o rascunho não permite esta edição ({e}); edições de entidade vão numa proposta separada"
        ) from None


def resolver_conjunto(ctx: Contexto, doc: Documento, spec: str) -> list[str]:
    """Conjunto (S1), handle ('novo-3' ou hexadecimal) ou camada (aceita * e ?) -> handles."""
    s = str(spec).strip()
    if not s:
        raise ErroFerramenta("referência vazia: informe conjunto (S1), handle ou camada")
    if s.upper() in _selecoes(ctx):
        return list(_conjunto(ctx, s))
    if s.startswith("novo-"):
        return [s]
    # F2 pode ser handle hexadecimal e folha: se o índice tem a folha F2, vale o índice
    eh_handle = doc.tem_qualquer(s)
    do_indice = None
    if not eh_handle or _RE_ID_INDICE.fullmatch(s):
        try:
            do_indice = conjunto_do_indice(ctx, s)
        except ErroFerramenta:
            if not eh_handle:
                raise
    if do_indice is not None:
        return list(do_indice)
    if doc.tem_qualquer(s):
        return [s]
    hs, _ = doc.buscar_handles(None, s, None, None, None, None)
    if not hs:
        raise ErroFerramenta(f"'{s}' não é conjunto, handle nem camada com entidades (conjuntos: {', '.join(_selecoes(ctx)) or 'nenhum'}; também vale G12, F2 ou referência do índice)")
    return list(hs)


# ---------------------------------------------------------------- formas


def _linhas(g: BaseGeometry | None) -> list[LineString]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, LineString):
        return [g] if g.length > ZERO else []
    if isinstance(g, Polygon):
        return _linhas(g.boundary)
    if hasattr(g, "geoms"):
        return [ln for sub in g.geoms for ln in _linhas(sub)]
    return []


_RE_EIXO = re.compile(r"^\s*([xy])\s*=\s*(-?\d+(?:[.,]\d+)?)\s*$", re.IGNORECASE)


def linha_do_eixo(doc: Documento, spec: str) -> MultiLineString | None:
    """Referência literal `y=9` / `x=5,5`: reta horizontal/vertical que cobre a extensão do desenho
    (None se `spec` não tem esse formato)."""
    m = _RE_EIXO.match(str(spec))
    if not m:
        return None
    v = float(m.group(2).replace(",", "."))
    ext = doc.extensao()
    if ext is None:
        raise ErroFerramenta("desenho vazio: não há onde traçar o eixo de referência")
    x0, y0, x1, y1 = ext.x0, ext.y0, ext.x1, ext.y1
    folga = max(x1 - x0, y1 - y0, 1.0)
    if m.group(1).lower() == "y":
        return MultiLineString([[(x0 - folga, v), (x1 + folga, v)]])
    return MultiLineString([[(v, y0 - folga), (v, y1 + folga)]])


def linhas_da_referencia(estado: Estado, hs: list[str]) -> MultiLineString:
    """Traços das entidades de referência (linha, polilinha com arcos, círculo, hachura, bloco,
    texto: cada uma pelo seu traço real ou, sem traço, pela borda da caixa)."""
    linhas: list[LineString] = []
    for h in hs:
        e = estado.entidade(h)
        if e is None:
            continue
        g = forma_real(e)
        achadas = _linhas(g)
        if not achadas:
            achadas = _linhas(pegada(estado, h).boundary) or _linhas(box(*estado.caixa(h)).boundary if estado.caixa(h) else None)
        linhas += achadas
        if len(linhas) > MAX_SEGMENTOS_REFERENCIA:
            raise ErroFerramenta("a referência tem entidades demais; use um conjunto menor ou uma camada mais específica")
    if not linhas:
        raise ErroFerramenta("a referência não tem linhas, polilinhas, arcos ou bordas utilizáveis")
    return MultiLineString(linhas)


def pegada(estado: Estado, h: str) -> BaseGeometry:
    """Forma que ocupa o objeto: casco convexo do traço (bloco = geometria do bloco, sem
    atributos); sem traço (texto), a caixa."""
    e = estado.entidade(h)
    caixa = estado.caixa(h)
    formas: list[BaseGeometry] = []
    if e is not None:
        t = e.dxftype()
        try:
            if t == "INSERT":
                for ve in e.virtual_entities():
                    if ve.dxftype() in ("ATTDEF", "ATTRIB", "TEXT", "MTEXT"):
                        continue
                    f = forma_real(ve)
                    if f is not None and not f.is_empty:
                        formas.append(f)
            elif t not in TIPOS_TEXTO:
                f = forma_real(e)
                if f is not None and not f.is_empty:
                    formas.append(f)
        except Exception:  # noqa: BLE001 - bloco estranho: cai na caixa
            formas = []
    if formas:
        casco = unary_union(formas).convex_hull
        if not casco.is_empty:
            return casco
    if caixa is None:
        raise ErroFerramenta(f"não consegui calcular a forma de {h}")
    return box(*caixa)


# ---------------------------------------------------------------- objetos


@dataclass
class Objeto:
    handles: list[str]  # tudo o que anda junto (símbolo + rótulos)
    principais: list[str]  # o que define a pegada
    forma: BaseGeometry
    pontos: list[tuple[float, float]] = field(default_factory=list)

    @property
    def rotulo(self) -> str:
        return self.principais[0]


def _objeto(estado: Estado, handles: list[str], principais: list[str]) -> Objeto:
    formas = [pegada(estado, h) for h in principais]
    forma = formas[0] if len(formas) == 1 else unary_union(formas).convex_hull
    return Objeto(list(handles), list(principais), forma)


def _agrupar_local(estado: Estado, handles: list[str]) -> list[Objeto]:
    """Agrupamento por proximidade DENTRO do conjunto: cada rótulo (TEXT/MTEXT) vai com a âncora
    (INSERT ou CIRCLE) mais próxima, se estiver a até ~2,5 alturas de texto ou 75% do tamanho da
    âncora; o resto é objeto de uma entidade só."""
    ancoras = [h for h in handles if estado.tipo(h) in TIPOS_ANCORA and estado.caixa(h) is not None]
    textos = [h for h in handles if estado.tipo(h) in TIPOS_TEXTO and estado.caixa(h) is not None]
    grupos: dict[str, list[str]] = {a: [] for a in ancoras}
    soltos: list[str] = []
    if ancoras and textos:
        caixas = [box(*estado.caixa(a)) for a in ancoras]
        arvore = STRtree(caixas)
        for t in textos:
            ct = estado.caixa(t)
            gt = box(*ct)
            i = int(arvore.nearest(gt))
            ca = estado.caixa(ancoras[i])
            altura_texto = min(ct[2] - ct[0], ct[3] - ct[1])
            limite = max(2.5 * altura_texto, 0.75 * max(ca[2] - ca[0], ca[3] - ca[1]))
            if gt.distance(caixas[i]) <= limite:
                grupos[ancoras[i]].append(t)
            else:
                soltos.append(t)
    else:
        soltos = list(textos)
    em_grupo = set(ancoras) | set(textos)
    saida = [_objeto(estado, [a] + grupos[a], [a]) for a in ancoras]
    saida += [_objeto(estado, [h], [h]) for h in handles if h not in em_grupo and estado.caixa(h) is not None]
    saida += [_objeto(estado, [t], [t]) for t in soltos]
    return saida


def _agrupar_pelo_indice(estado: Estado, handles: list[str], ind) -> tuple[list[Objeto], list[str]]:
    """(objetos, restantes): cada INSERT do conjunto sai com os textos do seu grupo-símbolo que também
    estão no conjunto; o que não é símbolo do índice volta em `restantes` para o agrupamento local."""
    mapa = {h: g for g in ind.grupos if g.tipo == "simbolo" for h in g.handles}
    presentes = set(handles)
    usados: set[str] = set()
    objetos: list[Objeto] = []
    for h in handles:
        g = mapa.get(h)
        if g is None or h in usados or estado.tipo(h) != "INSERT" or estado.caixa(h) is None:
            continue
        membros = [m for m in g.handles if m in presentes and m != h and m not in usados and estado.caixa(m) is not None]
        usados.add(h)
        usados.update(membros)
        objetos.append(_objeto(estado, [h] + membros, [h]))
    return objetos, [h for h in handles if h not in usados]


def objetos_do_conjunto(estado: Estado, handles: list[str], agrupar: bool = True) -> list[Objeto]:
    """PONTO ÚNICO DE AGRUPAMENTO. `agrupar=False`: cada entidade é um objeto. Com índice, símbolo + seus
    textos pelos grupos do índice; sem índice (ou para o que ele não cobre), `_agrupar_local`."""
    vivos = [h for h in dict.fromkeys(handles) if estado.entidade(h) is not None]
    if len(vivos) > MAX_OBJETOS:
        raise ErroFerramenta(f"{len(vivos)} entidades no conjunto (máximo {MAX_OBJETOS}); filtre com combinar_selecao")
    if not agrupar:
        return [_objeto(estado, [h], [h]) for h in vivos if estado.caixa(h) is not None]
    from cad_ia.documento.indice_servico import indice_de

    ind = indice_de(estado.doc)
    if ind is None:
        return _agrupar_local(estado, vivos)
    objetos, resto = _agrupar_pelo_indice(estado, vivos, ind)
    return objetos + (_agrupar_local(estado, resto) if resto else [])


# ---------------------------------------------------------------- lógica pura


def _unit(x: float, y: float) -> tuple[float, float]:
    n = math.hypot(x, y)
    return (x / n, y / n) if n > ZERO else (0.0, 0.0)


def deslocamento_ate_folga(
    forma: BaseGeometry, ref: BaseGeometry, folga: float, lado: Literal["atual", "oposto"] = "atual"
) -> tuple[float, float, float]:
    """(dx, dy, distancia_antes): deslocamento perpendicular à referência (na direção do par de
    pontos mais próximos) que deixa a forma a `folga` da referência, do mesmo lado em que está
    (`atual`) ou do lado oposto (`oposto`, atravessando a referência)."""
    d = forma.distance(ref)
    if d > ZERO:
        p, q = nearest_points(forma, ref)
        n = _unit(p.x - q.x, p.y - q.y)
    else:  # a forma toca ou cruza a referência: o lado é o do centro dela
        c = forma.centroid
        q = nearest_points(c, ref)[1]
        n = _unit(c.x - q.x, c.y - q.y)
        if n == (0.0, 0.0):
            raise ErroFerramenta("o objeto está exatamente sobre a referência: não sei de que lado ele fica")
    coords = shapely.get_coordinates(forma)
    proj = [(x - q.x) * n[0] + (y - q.y) * n[1] for x, y in coords]
    s = folga - min(proj) if lado == "atual" else -folga - max(proj)
    return n[0] * s, n[1] * s, d


def tangente_em(ref: BaseGeometry, q: Point) -> tuple[float, float]:
    """Direção (unitária) da referência no ponto q (média das duas vizinhanças num vértice)."""
    linhas = _linhas(ref)
    if not linhas:
        return (1.0, 0.0)
    ln = min(linhas, key=lambda x: x.distance(q))
    s = ln.project(q)
    eps = max(ln.length * 1e-4, 1e-9)
    a, b = ln.interpolate(max(0.0, s - eps)), ln.interpolate(min(ln.length, s + eps))
    return _unit(b.x - a.x, b.y - a.y)


def posicoes_de_distribuicao(n: int, inicio: float, fim: float, espacamento: float | None) -> list[float]:
    """Parâmetros ao longo do caminho: `espacamento` fixo a partir de `inicio`, ou n posições
    igualmente espaçadas de `inicio` a `fim` (n = 1: no meio)."""
    if n <= 0:
        return []
    if espacamento:
        return [inicio + k * espacamento for k in range(n)]
    if n == 1:
        return [(inicio + fim) / 2]
    return [inicio + k * (fim - inicio) / (n - 1) for k in range(n)]


# ---------------------------------------------------------------- conexões


def conexoes_a_levar(
    doc: Documento, estado: Estado, simbolos: list[tuple[str, float, float]], excluir: set[str],
    camadas_excluir: set[str], tol: float,
) -> tuple[list[OpModificar], dict]:
    """Operações que arrastam as pontas de condutor encostadas nos símbolos movidos.

    `simbolos`: (handle do INSERT, dx, dy). Encostar = ponta dentro da caixa do símbolo (ampliada
    de `tol`). Cada ponta acompanha o primeiro símbolo que a reivindica; os demais vértices não
    se movem. Entidades em `excluir` (movidas junto, referência) e de camadas de parede/contorno
    ficam de fora."""
    pedidos: dict[str, dict[int, tuple[float, float]]] = {}
    for s, dx, dy in simbolos:
        c = estado.caixa(s)
        if c is None:
            continue
        cand, _ = doc.consultar(_expandir(c, tol * 2), None, ["LINE", "LWPOLYLINE"], limite=None, precisa=False)
        for h in cand:
            if h in excluir or estado.entidade(h) is None or not e_condutor(estado, h):
                continue
            if estado.camada(h).casefold() in camadas_excluir:
                continue
            for i, p in pontas(estado, h):
                if _dentro(p, c, tol) and i not in pedidos.get(h, {}):
                    pedidos.setdefault(h, {})[i] = (dx, dy)
    ops: list[OpModificar] = []
    n_pontas = 0
    for h, movs in pedidos.items():
        g = estado.geom(h)
        if estado.tipo(h) == "LINE":
            ini, fim = list(g["inicio"][:2]), list(g["fim"][:2])
            if 0 in movs:
                ini = [ini[0] + movs[0][0], ini[1] + movs[0][1]]
            if 1 in movs:
                fim = [fim[0] + movs[1][0], fim[1] + movs[1][1]]
            geo = {"inicio": ini, "fim": fim}
        else:
            pts = [list(p[:2]) for p in g["pontos"]]
            for i, (dx, dy) in movs.items():
                pts[i] = [pts[i][0] + dx, pts[i][1] + dy]
            geo = {"pontos": pts}
        ops.append(OpModificar(handle=h, alteracoes={"geometria": geo}))
        n_pontas += len(movs)
    return ops, {"pontas": n_pontas, "eletrodutos": len(ops)}


def mover_com_conexoes(
    ctx: Contexto, doc: Documento, estado: Estado, itens: list[tuple[list[str], float, float]],
    levar_conexoes: bool = False, ref_handles: set[str] | None = None,
) -> tuple[list[Operacao], dict]:
    """Operações para mover cada item (handles, dx, dy). Itens com o mesmo deslocamento viram uma
    OpTransformar só. Com `levar_conexoes`, acrescenta as pontas de eletroduto dos símbolos."""
    por_delta: dict[tuple[float, float], list[str]] = {}
    for hs, dx, dy in itens:
        if abs(dx) < ZERO and abs(dy) < ZERO:
            continue
        por_delta.setdefault((round(dx, 9), round(dy, 9)), []).extend(hs)
    ops: list[Operacao] = [OpTransformar(handles=list(dict.fromkeys(hs)), dx=dx, dy=dy) for (dx, dy), hs in por_delta.items()]
    info: dict = {}
    if levar_conexoes and ops:
        movidos = {h for hs, dx, dy in itens if abs(dx) >= ZERO or abs(dy) >= ZERO for h in hs}
        simbolos = [(h, dx, dy) for hs, dx, dy in itens for h in hs if estado.tipo(h) == "INSERT" and (abs(dx) >= ZERO or abs(dy) >= ZERO)]
        ref = ref_handles or set()
        camadas_ref = {estado.camada(h).casefold() for h in ref if estado.entidade(h) is not None}
        extra, info = conexoes_a_levar(doc, estado, simbolos, movidos | ref, camadas_ref, tolerancia(doc))
        ops += extra
    return ops, info


def _aplicar(
    ctx: Contexto, doc: Documento, estado: Estado, itens: list[tuple[list[str], float, float]],
    levar_conexoes: bool, feito: str, ref_handles: set[str] | None = None,
) -> dict:
    ops, info = mover_com_conexoes(ctx, doc, estado, itens, levar_conexoes, ref_handles)
    if not ops:
        return {"ok": True, "feito": "nada a mover: os objetos já estão na posição pedida", "operacoes_no_rascunho": len(ctx.rascunho.operacoes)}
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = feito
    if levar_conexoes:
        r["conexoes_levadas"] = info.get("pontas", 0)
        r["levou_junto"] = f"{info.get('pontas', 0)} ponta(s) de eletroduto em {info.get('eletrodutos', 0)} trecho(s)"
    return r


# ---------------------------------------------------------------- entradas


class EntradaGeometria(EntradaAlvos):
    agrupar: bool = Field(True, description="rótulo vai com o símbolo")
    levar_conexoes: bool = Field(False, description="só se pedido: leva pontas de eletroduto")


def _preparar(ctx: Contexto, entrada: EntradaGeometria, referencia: str | None = None):
    doc = _doc(ctx)
    estado = estado_atual(ctx, doc)
    hs = _alvos(ctx, entrada)
    ref_hs: list[str] = []
    ref = None
    if referencia:
        ref = linha_do_eixo(doc, referencia)
        if ref is None:
            ref_hs = resolver_conjunto(ctx, doc, referencia)
            ref = linhas_da_referencia(estado, ref_hs)
            hs = [h for h in hs if h not in set(ref_hs)]
            if not hs:
                raise ErroFerramenta("o conjunto só tem a própria referência")
    ligacoes = 0
    if entrada.levar_conexoes:  # os eletrodutos do conjunto são ligações: as pontas acompanham os símbolos
        sem = [h for h in hs if not (estado.tipo(h) in ("LINE", "LWPOLYLINE") and e_condutor(estado, h))]
        if sem:
            ligacoes, hs = len(hs) - len(sem), sem
    objetos = objetos_do_conjunto(estado, hs, entrada.agrupar)
    if not objetos:
        raise ErroFerramenta("nenhuma entidade com forma no conjunto")
    return doc, estado, objetos, ref, set(ref_hs), ligacoes


def _faixa(valores: list[float], casas: int) -> str:
    lo, hi = min(valores), max(valores)
    a, b = _arred(lo, casas), _arred(hi, casas)
    return f"{a}" if a == b else f"{a} a {b}"


# ---------------------------------------------------------------- aproximar


class EntradaAproximar(EntradaGeometria):
    referencia: str = Field(description="conjunto, handle, camada ou eixo 'y=9'")
    folga: float = Field(0.0, ge=0, description="distância final (0 = colado)")
    modo: Literal["cada_um", "rigido"] = Field("cada_um", description="rigido: um deslocamento só (encosta o primeiro)")
    lado: Literal["atual", "oposto"] = Field("atual", description="oposto: outro lado da referência")


@ferramenta(
    "aproximar",
    "Desloca objetos (símbolo+rótulo) perpendicularmente à referência (mesmo inclinada ou curva) até a `folga` dela.",
    edita=True,
)
def aproximar(ctx: Contexto, entrada: EntradaAproximar) -> dict:
    doc, estado, objetos, ref, ref_hs, ligacoes = _preparar(ctx, entrada, entrada.referencia)
    calc = [(o, *deslocamento_ate_folga(o.forma, ref, entrada.folga, entrada.lado)) for o in objetos]
    if entrada.modo == "rigido":
        _, dx, dy, _ = min(calc, key=lambda t: math.hypot(t[1], t[2]))
        itens = [(o.handles, dx, dy) for o in objetos]
    else:
        itens = [(o.handles, dx, dy) for o, dx, dy, _ in calc]
    casas = _casas(doc)
    finais = [shapely.affinity.translate(o.forma, i[1], i[2]).distance(ref) for o, i in zip(objetos, itens)]
    feito = f"{len(objetos)} objeto(s) aproximado(s) de {entrada.referencia} (modo {entrada.modo})"
    r = _aplicar(ctx, doc, estado, itens, entrada.levar_conexoes, feito, ref_hs)
    r["distancia_final"] = _faixa(finais, casas)
    if ligacoes:
        r["ligacoes_ignoradas"] = ligacoes
    return r


# ---------------------------------------------------------------- alinhar


class EntradaAlinhar(EntradaGeometria):
    eixo: Literal["x", "y", "paralelo"] = Field(description="x, y ou paralelo (à referência)")
    referencia: str | None = Field(None, description="conjunto, handle, camada ou eixo 'y=9'")
    modo: Literal["centro", "insercao", "borda_min", "borda_max"] = "centro"
    valor: float | None = Field(None, description="coordenada alvo (x/y)")
    distancia: float | None = Field(None, ge=0, description="paralelo: sem ela, a média")
    lado: Literal["atual", "oposto"] = "atual"


def _ancora(estado: Estado, o: Objeto, eixo: int, modo: str) -> float:
    x0, y0, x1, y1 = o.forma.bounds
    lo, hi = (x0, x1) if eixo == 0 else (y0, y1)
    if modo == "borda_min":
        return lo
    if modo == "borda_max":
        return hi
    if modo == "insercao":
        g = estado.geom(o.principais[0])
        if "ponto" in g:
            return float(g["ponto"][eixo])
    return (lo + hi) / 2


@ferramenta(
    "alinhar",
    "Alinha objetos em x ou y (centro, inserção ou borda) ou paralelos a uma referência, à mesma distância.",
    edita=True,
)
def alinhar(ctx: Contexto, entrada: EntradaAlinhar) -> dict:
    if entrada.eixo == "paralelo" and not entrada.referencia:
        raise ErroFerramenta("eixo 'paralelo' precisa de 'referencia'")
    doc, estado, objetos, ref, ref_hs, ligacoes = _preparar(ctx, entrada, entrada.referencia)
    casas = _casas(doc)
    if entrada.eixo == "paralelo":
        calc = [deslocamento_ate_folga(o.forma, ref, 0.0, entrada.lado) for o in objetos]
        # distância atual de cada borda até a referência (do lado em que está / vai ficar)
        atuais = [d for *_, d in calc]
        alvo = entrada.distancia if entrada.distancia is not None else sum(atuais) / len(atuais)
        itens = []
        for o in objetos:
            dx, dy, _ = deslocamento_ate_folga(o.forma, ref, alvo, entrada.lado)
            itens.append((o.handles, dx, dy))
        feito = f"{len(objetos)} objeto(s) alinhado(s) paralelos a {entrada.referencia}, a {_arred(alvo, casas)} dela"
    else:
        e = 0 if entrada.eixo == "x" else 1
        ancoras = [_ancora(estado, o, e, entrada.modo) for o in objetos]
        if entrada.valor is not None:
            alvo = entrada.valor
        elif ref is not None:
            x0, y0, x1, y1 = ref.bounds
            lo, hi = (x0, x1) if e == 0 else (y0, y1)
            alvo = lo if entrada.modo == "borda_min" else hi if entrada.modo == "borda_max" else (lo + hi) / 2
        else:
            alvo = sum(ancoras) / len(ancoras)
        itens = [(o.handles, (alvo - a) if e == 0 else 0.0, (alvo - a) if e == 1 else 0.0) for o, a in zip(objetos, ancoras)]
        feito = f"{len(objetos)} objeto(s) alinhado(s) em {entrada.eixo}={_arred(alvo, casas)} ({entrada.modo})"
    r = _aplicar(ctx, doc, estado, itens, entrada.levar_conexoes, feito, ref_hs)
    if ligacoes:
        r["ligacoes_ignoradas"] = ligacoes
    return r


# ---------------------------------------------------------------- deslocar


class EntradaDeslocarDir(EntradaGeometria):
    distancia: float = Field(description="negativa inverte")
    angulo: float | None = Field(None, description="graus (0 = +x)")
    vetor: Ponto | None = Field(None, description="[dx, dy]")
    direcao: Literal["perpendicular", "ao_longo", "afastando", "aproximando"] | None = Field(
        None, description="com referencia; perpendicular + = esquerda dela"
    )
    referencia: str | None = None


@ferramenta(
    "deslocar",
    "Move objetos uma distância: por ângulo, vetor ou direção relativa à referência.",
    edita=True,
)
def deslocar(ctx: Contexto, entrada: EntradaDeslocarDir) -> dict:
    dadas = [entrada.angulo is not None, entrada.vetor is not None, entrada.direcao is not None]
    if sum(dadas) != 1:
        raise ErroFerramenta("informe exatamente uma direção: angulo, vetor ou direcao (com referencia)")
    if entrada.direcao and not entrada.referencia:
        raise ErroFerramenta(f"direcao '{entrada.direcao}' precisa de 'referencia'")
    doc, estado, objetos, ref, ref_hs, ligacoes = _preparar(ctx, entrada, entrada.referencia)
    d = entrada.distancia
    itens = []
    if entrada.angulo is not None:
        a = math.radians(entrada.angulo)
        itens = [(o.handles, d * math.cos(a), d * math.sin(a)) for o in objetos]
        onde = f"no ângulo {entrada.angulo}°"
    elif entrada.vetor is not None:
        v = _pt(entrada.vetor, "vetor")
        ux, uy = _unit(*v)
        if (ux, uy) == (0.0, 0.0):
            raise ErroFerramenta("o vetor de direção tem comprimento zero")
        itens = [(o.handles, d * ux, d * uy) for o in objetos]
        onde = f"na direção ({_arred(ux, 3)}, {_arred(uy, 3)})"
    else:
        for o in objetos:
            p, q = nearest_points(o.forma, ref)
            if entrada.direcao in ("perpendicular", "ao_longo"):
                tx, ty = tangente_em(ref, q)
                ux, uy = (-ty, tx) if entrada.direcao == "perpendicular" else (tx, ty)
            else:
                c = o.forma.centroid
                ux, uy = _unit(p.x - q.x, p.y - q.y) if o.forma.distance(ref) > ZERO else _unit(c.x - q.x, c.y - q.y)
                if entrada.direcao == "aproximando":
                    ux, uy = -ux, -uy
            itens.append((o.handles, d * ux, d * uy))
        onde = f"{entrada.direcao.replace('_', ' ')} {entrada.referencia}"
    feito = f"{len(objetos)} objeto(s) deslocado(s) {_arred(abs(d), _casas(doc))} {onde}"
    r = _aplicar(ctx, doc, estado, itens, entrada.levar_conexoes, feito, ref_hs)
    if ligacoes:
        r["ligacoes_ignoradas"] = ligacoes
    return r


# ---------------------------------------------------------------- distribuir


class EntradaDistribuir(EntradaGeometria):
    ao_longo_de: str | None = Field(None, description="linha/polilinha (conjunto, handle ou camada); os extremos ficam onde estão")
    de: Ponto | None = Field(None, description="com ate: distribui entre os dois pontos")
    ate: Ponto | None = None
    espacamento: float | None = Field(None, gt=0, description="distância fixa entre centros (sem ela, igualmente espaçados)")


def _caminho(linhas: MultiLineString) -> LineString:
    unido = linemerge(list(linhas.geoms)) if len(linhas.geoms) > 1 else linhas.geoms[0]
    if isinstance(unido, MultiLineString):
        unido = max(unido.geoms, key=lambda g: g.length)
    return unido


@ferramenta(
    "distribuir",
    "Distribui objetos em intervalos iguais (ou `espacamento`) ao longo de uma linha ou entre dois pontos, mantendo o afastamento lateral.",
    edita=True,
)
def distribuir(ctx: Contexto, entrada: EntradaDistribuir) -> dict:
    entre = entrada.de is not None or entrada.ate is not None
    if entre == bool(entrada.ao_longo_de) or (entre and (entrada.de is None or entrada.ate is None)):
        raise ErroFerramenta("informe `ao_longo_de` OU os dois pontos `de` e `ate`")
    doc, estado, objetos, ref, ref_hs, ligacoes = _preparar(ctx, entrada, entrada.ao_longo_de)
    if entre:
        a, b = _pt(entrada.de, "de"), _pt(entrada.ate, "ate")
        if math.dist(a, b) < ZERO:
            raise ErroFerramenta("'de' e 'ate' são o mesmo ponto")
        caminho = LineString([a, b])
    else:
        caminho = _caminho(ref)
    centros = [o.forma.centroid for o in objetos]
    params = [caminho.project(c) for c in centros]
    ordem = sorted(range(len(objetos)), key=lambda i: params[i])
    if entre:
        ini, fim = 0.0, caminho.length
    else:
        ini, fim = params[ordem[0]], params[ordem[-1]]
    alvos = posicoes_de_distribuicao(len(objetos), ini, fim, entrada.espacamento)
    if alvos and alvos[-1] > caminho.length + ZERO:
        raise ErroFerramenta(f"não cabem: o último ficaria a {_arred(alvos[-1], 3)} e a linha tem {_arred(caminho.length, 3)}")
    itens = []
    for i, s in zip(ordem, alvos):
        p0, p1 = caminho.interpolate(params[i]), caminho.interpolate(min(s, caminho.length))
        itens.append((objetos[i].handles, p1.x - p0.x, p1.y - p0.y))
    feito = f"{len(objetos)} objeto(s) distribuído(s) " + (f"a cada {_arred(entrada.espacamento, 3)}" if entrada.espacamento else "em intervalos iguais")
    r = _aplicar(ctx, doc, estado, itens, entrada.levar_conexoes, feito, ref_hs)
    if ligacoes:
        r["ligacoes_ignoradas"] = ligacoes
    return r


# ---------------------------------------------------------------- medir_distancia


class EntradaMedirDist(Entrada):
    de: str = Field(description="conjunto, handle ou camada")
    ate: str
    por_objeto: bool = Field(False, description="de cada objeto: mín, máx, média")
    agrupar: bool = True


def _par(a: BaseGeometry, b: BaseGeometry, casas: int) -> tuple[dict, Point]:
    p, q = nearest_points(a, b)
    d = p.distance(q)
    r = {"distancia": _arred(d, casas), "de": _arred([p.x, p.y], casas), "ate": _arred([q.x, q.y], casas)}
    if d > ZERO:
        r["direcao_graus"] = round(math.degrees(math.atan2(q.y - p.y, q.x - p.x)), 2)
    return r, q


@ferramenta(
    "medir_distancia",
    "Distância mínima entre dois conjuntos/entidades (pontos e direção); por_objeto: resumo por objeto.",
)
def medir_distancia(ctx: Contexto, entrada: EntradaMedirDist) -> dict:
    doc = _doc(ctx)
    estado = estado_atual(ctx, doc)
    casas = _casas(doc)
    hs_de = resolver_conjunto(ctx, doc, entrada.de)
    ref = linhas_da_referencia(estado, resolver_conjunto(ctx, doc, entrada.ate))
    if not entrada.por_objeto:
        formas = [pegada(estado, h) for h in hs_de if estado.caixa(h) is not None]
        if not formas:
            raise ErroFerramenta("o primeiro conjunto não tem entidades com forma")
        r, q = _par(unary_union(formas), ref, casas)
        tx, ty = tangente_em(ref, q)
        r["angulo_da_referencia_graus"] = round(math.degrees(math.atan2(ty, tx)) % 180, 2)
        return r
    objetos = objetos_do_conjunto(estado, hs_de, entrada.agrupar)
    dist = sorted(((o.forma.distance(ref), o.rotulo) for o in objetos), key=lambda t: t[0])
    valores = [d for d, _ in dist]
    r = {
        "objetos": len(dist),
        "minima": _arred(valores[0], casas),
        "maxima": _arred(valores[-1], casas),
        "media": _arred(sum(valores) / len(valores), casas),
        "mais_perto": [{"handle": h, "dist": _arred(d, casas)} for d, h in dist[:3]],
    }
    if len(dist) > 3:
        r["mais_longe"] = [{"handle": h, "dist": _arred(d, casas)} for d, h in dist[-3:][::-1]]
    return r


# ---------------------------------------------------------------- grudar


class EntradaGrudar(Entrada):
    ponto: Ponto
    raio: float | None = Field(None, gt=0, description="padrão: ~4 alturas de texto")


@ferramenta(
    "grudar",
    "Ponto notável (fim, meio, centro, quadrante, inserção) mais próximo de um ponto, para não usar coordenada solta.",
)
def grudar(ctx: Contexto, entrada: EntradaGrudar) -> dict:
    doc = _doc(ctx)
    x, y = _pt(entrada.ponto, "ponto")
    raio = entrada.raio or doc.altura_texto_tipica() * 4
    cand = doc.pontos_notaveis((x - raio, y - raio, x + raio, y + raio), limite=2000)
    casas = _casas(doc)
    melhor = None
    for c in cand:
        d = math.dist((x, y), c["ponto"])
        if d <= raio and (melhor is None or d < melhor[0]):
            melhor = (d, c)
    if melhor is None:
        return {"encontrado": False, "raio": _arred(raio, casas), "dica": "nenhum ponto notável nesse raio; aumente `raio`"}
    d, c = melhor
    return {"encontrado": True, "ponto": _arred(c["ponto"], casas), "tipo": c["tipo"], "handle": c["handle"], "distancia": _arred(d, casas)}
