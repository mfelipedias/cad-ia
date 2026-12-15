"""Ferramentas CAD da IA: consulta da planta e edição (que só monta a proposta).

As edições acrescentam operações em `ctx.rascunho` e são validadas simulando a proposta inteira;
nada é gravado no desenho. Entidades criadas recebem handle provisório "novo-N", que pode ser
usado nas operações seguintes (mover, apagar, alterar...).
"""

from __future__ import annotations

import base64
import math
import re
from collections import Counter
from typing import Any, Literal

from pydantic import Field

from cad_ia.ferramentas_cad.esquema import Entrada

from cad_ia import config as _config
from cad_ia.alteracoes import ErroOperacao, contar_novos, simular
from cad_ia.armazenamento import ErroArmazenamento
from cad_ia.documento import Documento, abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos import (
    BlocoInfo,
    Entidade,
    NovaEntidade,
    OpAdicionar,
    OpModificar,
    OpRemover,
    OpTransformar,
    Operacao,
)

Ponto = list[float]


# ---------------------------------------------------------------- utilidades


def _doc(ctx: Contexto) -> Documento:
    try:
        return abrir_documento(ctx.projeto_id, ctx.versao_base)
    except ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None


def _casas(doc: Documento) -> int:
    """Casas decimais proporcionais ao tamanho do desenho (~1/100000 da extensão)."""
    if getattr(doc, "_casas_ia", None) is None:
        ext = doc.extensao()
        tam = max(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 100.0
        doc._casas_ia = int(min(6, max(0, math.ceil(-math.log10(max(tam, 1e-9) * 1e-5)))))
    return doc._casas_ia


def _arred(v: Any, casas: int) -> Any:
    if isinstance(v, float):
        x = round(v, casas)
        if x == 0:
            return 0
        return int(x) if x == int(x) and abs(x) < 1e15 else x
    if isinstance(v, (list, tuple)):
        return [_arred(x, casas) for x in v]
    if isinstance(v, dict):
        return {k: _arred(x, casas) for k, x in v.items()}
    return v


MAX_PONTOS = 40


def compacta(e: Entidade, casas: int, com_caixa: bool = False) -> dict:
    """Entidade no formato do contrato, enxuta para a IA."""
    d: dict[str, Any] = {"handle": e.handle, "tipo": e.tipo, "camada": e.camada}
    if e.cor not in (None, 256):
        d["cor"] = e.cor
    g = dict(e.geometria)
    if e.tipo == "MTEXT" and g.get("texto_bruto", "").replace("\\P", "\n") == g.get("texto"):
        g.pop("texto_bruto", None)
    if e.tipo in ("TEXT", "MTEXT") and g.get("estilo") == "Standard":
        g.pop("estilo")
    if g.get("rotacao") == 0:
        g.pop("rotacao")
    for chave in ("pontos", "pontos_controle", "pontos_ajuste"):
        if isinstance(g.get(chave), list) and len(g[chave]) > MAX_PONTOS:
            g[f"{chave}_total"] = len(g[chave])
            g[chave] = g[chave][:MAX_PONTOS]
            if chave == "pontos" and "bulges" in g:
                g["bulges"] = g["bulges"][:MAX_PONTOS]
    if g:
        d["geometria"] = _arred(g, casas)
    if e.bloco is not None:
        b: dict[str, Any] = {"nome": e.bloco.nome}
        if e.bloco.atributos:
            b["atributos"] = e.bloco.atributos
        if tuple(e.bloco.escala) != (1.0, 1.0, 1.0):
            b["escala"] = _arred(list(e.bloco.escala), 4)
        if e.bloco.rotacao:
            b["rotacao"] = _arred(e.bloco.rotacao, 2)
        d["bloco"] = b
    if com_caixa and e.caixa is not None:
        d["caixa"] = _arred([e.caixa.x0, e.caixa.y0, e.caixa.x1, e.caixa.y1], casas)
    return d


MAX_CRIADAS = 5000  # entidades criadas por rascunho (e por chamada de copiar)
MAX_TOCADAS = 20000  # handles tocados (alterados, apagados, copiados, criados) por rascunho


def tamanho_ops(ops: list[Operacao]) -> tuple[int, int]:
    """(tocadas, criadas) de uma lista de operações, sem simular nada."""
    tocadas = criadas = 0
    for op in ops:
        hs = getattr(op, "handles", None)
        if hs is not None:
            tocadas += len(hs)
            if getattr(op, "copiar", False):
                criadas += len(hs)
        elif getattr(op, "op", "") == "adicionar":
            tocadas += 1
            criadas += 1
        else:
            tocadas += 1
    return tocadas, criadas


def _checar_tamanho(ctx: Contexto, novas: list[Operacao]) -> None:
    t0, c0 = tamanho_ops(ctx.rascunho.operacoes)
    t1, c1 = tamanho_ops(novas)
    if c0 + c1 > MAX_CRIADAS:
        raise ErroFerramenta(
            f"limite de {MAX_CRIADAS} entidades criadas por proposta ({c0} já no rascunho + {c1} desta chamada): "
            "reduza o conjunto ou o número de cópias"
        )
    if t0 + t1 > MAX_TOCADAS:
        raise ErroFerramenta(f"limite de {MAX_TOCADAS} entidades tocadas por proposta: divida o pedido em partes menores")


def _validar_e_acrescentar(ctx: Contexto, ops: list[Operacao]) -> dict:
    """Acrescenta as operações ao rascunho e simula tudo; em erro, desfaz e avisa a IA."""
    rascunho = ctx.rascunho
    _checar_tamanho(ctx, ops)
    n_antes = len(rascunho.operacoes)
    novos_antes = contar_novos(rascunho.operacoes)
    rascunho.operacoes.extend(ops)
    try:
        ap = simular(rascunho)
    except ErroOperacao as e:
        del rascunho.operacoes[n_antes:]
        raise ErroFerramenta(str(e)) from None
    except ErroArmazenamento as e:
        del rascunho.operacoes[n_antes:]
        raise ErroFerramenta(str(e)) from None
    rascunho.avisos = list(ap.avisos)
    from cad_ia.ferramentas_cad.checagem import guardar_simulacao

    guardar_simulacao(ctx, ap)  # a checagem (registro.py) reaproveita esta simulação
    novos = [f"novo-{i}" for i in range(novos_antes + 1, contar_novos(rascunho.operacoes) + 1)]
    r: dict[str, Any] = {"ok": True, "operacoes_no_rascunho": len(rascunho.operacoes)}
    if novos:
        r["handles_novos"] = novos[-20:]  # só os últimos; nunca a lista inteira
        if len(novos) > 20:
            r["novos_total"] = len(novos)
    if ap.avisos:
        r["avisos"] = ap.avisos
    return r


def _pt(v: list[float], nome: str) -> list[float]:
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        raise ErroFerramenta(f"'{nome}' precisa ser [x, y]")
    return [float(v[0]), float(v[1])]


def _caixa(e: "EntradaRegiao") -> tuple[float, float, float, float]:
    if e.x1 == e.x0 or e.y1 == e.y0:
        raise ErroFerramenta("a região precisa ter largura e altura (x0≠x1 e y0≠y1)")
    return (min(e.x0, e.x1), min(e.y0, e.y1), max(e.x0, e.x1), max(e.y0, e.y1))


def _handles(handles: list[str]) -> list[str]:
    hs = [str(h).strip() for h in handles if str(h).strip()]
    if not hs:
        raise ErroFerramenta("informe ao menos um handle")
    return list(dict.fromkeys(hs))


class EntradaEdicao(Entrada):
    """Base das entradas das ferramentas de edição."""

    com_previa: bool = False  # devolve junto a imagem da região afetada (com o rascunho)


def largura_padrao() -> int:
    """Largura (px) das imagens que a IA pede: padrão 768 (CAD_IA_LARGURA_IMAGEM), teto 1600."""
    from cad_ia import config

    return config.LARGURA_IMAGEM


MAX_HANDLES_ARGUMENTO = 50  # acima disso o dado não deve passar pelo modelo: use um conjunto (selecao)


def _selecoes(ctx: Contexto) -> dict[str, list[str]]:
    return ctx.extras.setdefault("selecoes", {})


_RE_ID_INDICE = re.compile(r"[FG]\d+", re.IGNORECASE)
_RE_ID_SELECAO = re.compile(r"S\d+", re.IGNORECASE)


def _indice(ctx: Contexto):
    """Índice semântico da versão base (None se indisponível; calcula na 1ª vez, ~3 s em 20 mil entidades)."""
    from cad_ia.documento.indice_servico import indice_de

    try:
        return indice_de(_doc(ctx))
    except ErroFerramenta:
        return None


def _ids_validos(ind) -> str:
    """Alguns ids válidos do índice, para a mensagem de erro."""
    grandes = sorted((g for g in ind.grupos if g.tipo != "simbolo"), key=lambda g: -g.n)[:4]
    partes = []
    if ind.folhas:
        partes.append("folhas " + ", ".join(f.id for f in ind.folhas[:6]))
    if grandes:
        partes.append("grupos " + ", ".join(f"{g.id} «{g.rotulo[:24]}»" for g in grandes) + f" (G1..G{len(ind.grupos)})")
    if ind.referencias:
        partes.append("referências " + ", ".join(r.nome for r in ind.referencias))
    return "; ".join(partes) or "o desenho não tem folhas, grupos nem referências"


def conjunto_do_indice(ctx: Contexto, nome: str) -> list[str] | None:
    """Handles de uma folha (F2), grupo (G12) ou referência (muro) do índice; None se `nome` não parece um
    id do índice (e não é um conjunto S*). Levanta ErroFerramenta se parece mas não existe."""
    ident = str(nome).strip()
    if not ident or _RE_ID_SELECAO.fullmatch(ident):
        return None
    from cad_ia.documento import indice as I

    ind = _indice(ctx)
    if ind is None:
        if _RE_ID_INDICE.fullmatch(ident):
            raise ErroFerramenta(f"{ident}: o índice do desenho não está disponível; use conjuntos criados por selecionar/consultar_regiao")
        return None
    try:
        return I.handles_de(ind, ident)
    except KeyError:
        if _RE_ID_INDICE.fullmatch(ident):
            raise ErroFerramenta(f"{ident} não existe no índice; há {_ids_validos(ind)}") from None
        return None  # um nome qualquer (camada, handle): quem chamou decide


def _conjunto(ctx: Contexto, nome: str) -> list[str]:
    """Conjunto por nome: S1... (criados nesta sessão), ou G12/F2/referência (`muro`) do índice semântico."""
    base, *filtros = [t.strip() for t in str(nome).split(":")]
    if filtros:  # S1:TUG, S1:INSERT, S1:ELE-TOMADA, S1:INSERT:TUG (todos os termos valem)
        return _filtrar_conjunto(ctx, base, filtros)
    sel = _selecoes(ctx).get(str(nome).strip().upper())
    if sel is not None:
        return sel
    do_indice = conjunto_do_indice(ctx, nome)
    if do_indice is not None:
        return do_indice
    existentes = ", ".join(_selecoes(ctx)) or "nenhum ainda"
    ind = _indice(ctx)
    extra = f"; do índice: {_ids_validos(ind)}" if ind is not None else ""
    raise ErroFerramenta(
        f"conjunto {nome} não existe (existentes: {existentes}{extra}); crie um com selecionar, consultar_regiao, buscar ou combinar_selecao"
    )


def _filtrar_conjunto(ctx: Contexto, base: str, termos: list[str]) -> list[str]:
    """Parte de um conjunto: cada termo é o nome do bloco, o tipo (INSERT, TEXT...) ou a camada (aceita * e ?)."""
    import fnmatch

    hs = _conjunto(ctx, base)
    doc = _doc(ctx)
    termos = [t.casefold() for t in termos if t]
    saida = []
    for h in hs:
        if h.startswith("novo-"):
            continue
        try:
            e = doc.entidade_dxf(h)
        except Exception:  # noqa: BLE001
            continue
        rotulos = {e.dxftype().casefold(), str(e.dxf.get("layer", "0")).casefold()}
        if e.dxftype() == "INSERT":
            rotulos.add(str(e.dxf.get("name", "")).casefold())
        if all(any(fnmatch.fnmatchcase(r, t) for r in rotulos) for t in termos):
            saida.append(h)
    if not saida:
        raise ErroFerramenta(f"nenhuma entidade de {base} bate com {':'.join(termos)} (use nome de bloco, tipo ou camada)")
    return saida


def _novo_conjunto(ctx: Contexto, hs: list[str]) -> str:
    """Guarda TODOS os handles no servidor e devolve o nome (S1, S2...), sem teto."""
    selecoes = _selecoes(ctx)
    n = max((int(k[1:]) for k in selecoes if k[1:].isdigit()), default=0) + 1
    selecoes[f"S{n}"] = list(hs)
    return f"S{n}"


def _alvos(ctx: Contexto, entrada: "EntradaAlvos") -> list[str]:
    hs = [str(h).strip() for h in (entrada.handles or []) if str(h).strip()]
    # o teto vale para a IA (pedido) e o MCP; a interface web manda a seleção do usuário em handles
    vem_do_modelo = "pedido_id" in ctx.extras or "origem" in ctx.extras
    if vem_do_modelo and len(hs) > MAX_HANDLES_ARGUMENTO:
        raise ErroFerramenta(
            f"{len(hs)} handles demais (máximo {MAX_HANDLES_ARGUMENTO}): não repasse handles em massa. "
            "Use selecao='S1' (conjunto criado por consultar_regiao, buscar, selecionar ou combinar_selecao) ou um id do índice (G12, F2, muro)"
        )
    if entrada.selecao:
        hs = _conjunto(ctx, entrada.selecao) + hs
    if not hs:
        raise ErroFerramenta("informe handles (até 50) ou uma seleção (selecao='S1')")
    return _handles(hs)


def _resumo_alvo(doc: Documento, hs: list[str]) -> dict:
    """Resumo compacto do que uma edição atingiu (nunca os handles)."""
    from cad_ia.documento.selecao import resumo_selecao

    try:
        r = resumo_selecao(doc, hs, 6, com_caixa=False)
    except Exception:  # noqa: BLE001 - handle de entidade nova etc.
        return {"total": len(hs)}
    return {k: v for k, v in r.items() if v}


def _com_alvo(ctx: Contexto, r: dict, hs: list[str]) -> dict:
    r["alvo"] = _resumo_alvo(_doc(ctx), [h for h in hs if not h.startswith("novo-")])
    return r


# ---------------------------------------------------------------- seleção por área


class EntradaSelecionar(Entrada):
    marcacao: str | None = Field(None, description="M1... (ou a caixa x0..y1)")
    x0: float | None = None
    y0: float | None = None
    x1: float | None = None
    y1: float | None = None
    modo: Literal["janela", "cruzando"] | None = Field(None, description="padrão: o da marcação, senão janela")
    camadas: list[str] | None = None
    tipos: list[str] | None = None
    excluir_camadas: list[str] | None = None


@ferramenta(
    "selecionar",
    "Seleciona numa área (marcação ou caixa) com filtros; devolve S1, S2... para o campo `selecao`.",
)
def selecionar(ctx: Contexto, entrada: EntradaSelecionar) -> dict:
    from cad_ia.documento.selecao import ErroSelecao, geometria_da_area, resumo_selecao
    from cad_ia.documento.selecao import selecionar as _sel

    doc = _doc(ctx)
    marc = None
    if entrada.marcacao:
        rotulo = entrada.marcacao.strip().upper().lstrip("M")
        marcs = list(ctx.extras.get("marcacoes") or [])
        if not rotulo.isdigit() or not (1 <= int(rotulo) <= len(marcs)):
            raise ErroFerramenta(f"marcação {entrada.marcacao} não existe (há {len(marcs)})")
        marc = marcs[int(rotulo) - 1]
    caixa = None
    if marc is None:
        if None in (entrada.x0, entrada.y0, entrada.x1, entrada.y1):
            raise ErroFerramenta("informe 'marcacao' (ex.: M1) ou a caixa x0,y0,x1,y1")
        caixa = (entrada.x0, entrada.y0, entrada.x1, entrada.y1)
    modo = entrada.modo
    if modo is None:  # o modo que o engenheiro viu na tela (retângulo da direita p/ esquerda = cruzando)
        modo_marc = marc.get("modo") if isinstance(marc, dict) else getattr(marc, "modo", None)
        modo = modo_marc if modo_marc in ("janela", "cruzando") else "janela"
    # camadas ocultas na tela do engenheiro também ficam fora (além das desligadas no DXF)
    excluir = list(entrada.excluir_camadas or []) + list(ctx.extras.get("camadas_ocultas") or [])
    try:
        area = geometria_da_area(marcacao=marc, caixa=caixa)
        hs = _sel(doc, area, modo, entrada.camadas, entrada.tipos, excluir or None)
        tipo_marc = marc.get("tipo") if isinstance(marc, dict) else getattr(marc, "tipo", None)
        if modo == "janela" and entrada.modo is None and tipo_marc in ("retangulo", "nuvem", "livre"):
            # igual à pré-seleção do contexto: símbolo com o ponto dentro e a caixa um pouco além da borda
            from cad_ia.documento.selecao import simbolos_quase_dentro

            cruz = _sel(doc, area, "cruzando", entrada.camadas, entrada.tipos, excluir or None)
            hs = list(hs) + simbolos_quase_dentro(doc, area, hs, cruz)
    except ErroSelecao as e:
        raise ErroFerramenta(str(e)) from None
    sid = _novo_conjunto(ctx, hs)
    r = {"selecao": sid, "modo": modo, **resumo_selecao(doc, hs)}
    if not hs:
        r["aviso"] = "nada selecionado; tente modo='cruzando' ou confira os filtros"
    return r


# ---------------------------------------------------------------- consulta


class EntradaRegiao(Entrada):
    x0: float
    y0: float
    x1: float
    y1: float


LIMITE_AMOSTRA = 20  # entidades de exemplo por consulta; o conjunto completo fica no servidor
LIMITE_AMOSTRA_MAX = 60


def _resposta_conjunto(ctx: Contexto, doc: Documento, hs: list[str], limite: int, com_caixa: bool) -> dict:
    """Registra o resultado COMPLETO como conjunto e devolve resumo + amostra."""
    from cad_ia.documento.selecao import resumo_selecao

    sid = _novo_conjunto(ctx, hs)
    casas = _casas(doc)
    r: dict[str, Any] = {"conjunto": sid, **resumo_selecao(doc, hs, 10, casas=casas)}
    amostra = hs[:limite]
    r["mostrando"] = len(amostra)
    r["entidades"] = [compacta(doc.entidade(h), casas, com_caixa) for h in amostra]
    if len(hs) > len(amostra):
        r["dica"] = f"amostra de {len(amostra)}; use selecao='{sid}' nas edições ou refine com combinar_selecao/filtros"
    return r


class EntradaConsultarRegiao(EntradaRegiao):
    camadas: list[str] | None = None
    tipos: list[str] | None = None
    limite: int = Field(LIMITE_AMOSTRA, ge=1, le=LIMITE_AMOSTRA_MAX, description="tamanho da amostra devolvida (o conjunto é completo)")


@ferramenta(
    "consultar_regiao",
    "Entidades que tocam a região (versão base). Registra TODAS num conjunto (S1...) e devolve total, "
    "contagem por tipo/camada/bloco, caixa e uma amostra; use selecao='S1' nas edições.",
)
def consultar_regiao(ctx: Contexto, entrada: EntradaConsultarRegiao) -> dict:
    doc = _doc(ctx)
    handles, _ = doc.consultar(_caixa(entrada), entrada.camadas, entrada.tipos, limite=None)
    return _resposta_conjunto(ctx, doc, handles, entrada.limite, False)


class EntradaBuscar(Entrada):
    texto: str | None = None
    camada: str | None = None
    bloco: str | None = None
    tipo: str | None = None
    regiao: list[float] | None = Field(None, description="[x0, y0, x1, y1]")
    limite: int = Field(LIMITE_AMOSTRA, ge=1, le=LIMITE_AMOSTRA_MAX, description="tamanho da amostra devolvida (o conjunto é completo)")


@ferramenta(
    "buscar",
    "Busca por texto (inclui atributos), camada, bloco e/ou tipo; nomes aceitam * e ?. Registra TODOS os "
    "achados num conjunto (S1...) e devolve resumo + amostra.",
)
def buscar(ctx: Contexto, entrada: EntradaBuscar) -> dict:
    if not any([entrada.texto, entrada.camada, entrada.bloco, entrada.tipo]):
        raise ErroFerramenta("informe ao menos um critério: texto, camada, bloco ou tipo")
    doc = _doc(ctx)
    caixa = None
    if entrada.regiao:
        if len(entrada.regiao) != 4:
            raise ErroFerramenta("'regiao' precisa ser [x0, y0, x1, y1]")
        caixa = tuple(entrada.regiao)
    handles, _ = doc.buscar_handles(entrada.texto, entrada.camada, entrada.bloco, entrada.tipo, None, caixa)
    return _resposta_conjunto(ctx, doc, handles, entrada.limite, True)


class EntradaCombinar(Entrada):
    base: str = Field(description="conjunto de partida (S1...)")
    uniao: list[str] = Field(default_factory=list, description="soma estes conjuntos")
    intersecao: list[str] = Field(default_factory=list, description="mantém só o que também está nestes")
    menos: list[str] = Field(default_factory=list, description="tira o que está nestes")
    tipos: list[str] | None = Field(None, description="filtro: só estes tipos")
    camadas: list[str] | None = Field(None, description="filtro: só estas camadas (* e ?)")
    excluir_tipos: list[str] | None = None
    excluir_camadas: list[str] | None = None
    bloco: str | None = Field(None, description="filtro: só inserções deste bloco (* e ?)")
    texto: str | None = Field(None, description="filtro: contém este texto/atributo (* e ?)")
    cor: int | str | list[int | str] | None = Field(None, description="filtro: cor efetiva (ACI 8, ou 'cinza', 'vermelho'...)")


@ferramenta(
    "combinar_selecao",
    "Opera sobre conjuntos sem handles: (base + uniao) ∩ intersecao − menos, depois filtra por tipos, "
    "camadas, bloco, texto ou cor. Devolve um conjunto novo + resumo.",
)
def combinar_selecao(ctx: Contexto, entrada: EntradaCombinar) -> dict:
    from cad_ia.documento.selecao import ErroSelecao, filtrar_handles, resumo_selecao

    doc = _doc(ctx)
    hs = list(_conjunto(ctx, entrada.base))
    for n in entrada.uniao:
        vistos = set(hs)
        hs += [h for h in _conjunto(ctx, n) if h not in vistos]
    for n in entrada.intersecao:
        outro = set(_conjunto(ctx, n))
        hs = [h for h in hs if h in outro]
    for n in entrada.menos:
        outro = set(_conjunto(ctx, n))
        hs = [h for h in hs if h not in outro]
    try:
        hs = filtrar_handles(
            doc, hs, tipos=entrada.tipos, camadas=entrada.camadas, excluir_tipos=entrada.excluir_tipos,
            excluir_camadas=entrada.excluir_camadas, bloco=entrada.bloco, texto=entrada.texto, cor=entrada.cor,
        )
    except ErroSelecao as e:
        raise ErroFerramenta(str(e)) from None
    sid = _novo_conjunto(ctx, hs)
    r = {"conjunto": sid, **resumo_selecao(doc, hs, 10, casas=_casas(doc))}
    if not hs:
        r["aviso"] = "o conjunto ficou vazio; confira os filtros"
    return r


class EntradaHandle(Entrada):
    handle: str


@ferramenta("obter_entidade", "Dados completos de uma entidade.")
def obter_entidade(ctx: Contexto, entrada: EntradaHandle) -> dict:
    doc = _doc(ctx)
    if entrada.handle.startswith("novo-"):
        ap = simular(ctx.rascunho)
        e = ap.novos.get(entrada.handle)
        if e is None:
            raise ErroFerramenta(f"{entrada.handle} não existe (ou foi apagada) no rascunho")
        from cad_ia.documento import serializar

        return compacta(serializar(e, ap.caixa(e), handle=entrada.handle), _casas(doc), True)
    try:
        ent = doc.entidade(entrada.handle)
    except ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None
    return compacta(ent, _casas(doc), True)


class EntradaVazia(Entrada):
    pass


@ferramenta("listar_camadas", "Camadas com cor, quantidade e estado.")
def listar_camadas(ctx: Contexto, entrada: EntradaVazia) -> dict:
    doc = _doc(ctx)
    saida = []
    for c in doc.camadas():
        d: dict[str, Any] = {"nome": c.nome, "cor": c.cor, "qtd": c.quantidade}
        if not c.ligada:
            d["desligada"] = True
        if c.congelada:
            d["congelada"] = True
        if c.travada:
            d["travada"] = True
        saida.append(d)
    lim = 80
    r = {"total": len(saida), "camadas": saida[:lim]}
    if len(saida) > lim:
        r["dica"] = f"mostrando {lim} de {len(saida)}; para o resto use buscar(camada='PADRAO*') ou contar"
    return r


@ferramenta(
    "listar_blocos",
    "Blocos do desenho (mais usados primeiro) com TAGs, quantidade, tamanho e camada.",
)
def listar_blocos(ctx: Contexto, entrada: EntradaVazia) -> dict:
    doc = _doc(ctx)
    casas = _casas(doc)
    camadas_por_bloco: dict[str, Counter] = {}
    for e in doc.msp.query("INSERT"):
        camadas_por_bloco.setdefault(e.dxf.name, Counter())[e.dxf.layer] += 1
    saida = []
    for b in doc.blocos():
        d: dict[str, Any] = {"nome": b.nome, "qtd": b.quantidade}
        if b.atributos:
            d["atributos"] = b.atributos
        if b.caixa:
            d["tamanho"] = _arred([b.caixa.x1 - b.caixa.x0, b.caixa.y1 - b.caixa.y0], casas)
        if b.nome in camadas_por_bloco:
            d["camada"] = camadas_por_bloco[b.nome].most_common(1)[0][0]
        saida.append(d)
    lim = 60
    r = {"total": len(saida), "mostrando": min(len(saida), lim), "blocos": saida[:lim]}
    if len(saida) > lim:
        r["dica"] = f"mostrando os {lim} mais usados de {len(saida)}; para um bloco específico use buscar(bloco='NOME*')"
    return r


class EntradaPontos(EntradaRegiao):
    limite: int = Field(40, ge=1, le=100)


@ferramenta(
    "pontos_notaveis",
    "Pontos de encaixe (fim, meio, centro, quadrante, inserção) na região; use em vez de chutar.",
)
def pontos_notaveis(ctx: Contexto, entrada: EntradaPontos) -> dict:
    doc = _doc(ctx)
    pts = doc.pontos_notaveis(_caixa(entrada), limite=entrada.limite + 1)
    casas = _casas(doc)
    mostrando = pts[: entrada.limite]
    return {
        "mostrando": len(mostrando),
        "truncado": len(pts) > entrada.limite,
        "pontos": [{"ponto": _arred(p["ponto"], casas), "tipo": p["tipo"], "handle": p["handle"]} for p in mostrando],
    }


class EntradaVerRegiao(EntradaRegiao):
    largura: int = Field(_config.LARGURA_IMAGEM, ge=200, le=1600, description="px; 768 basta para conferir")
    com_rascunho: bool = True
    com_marcacoes: bool = True


@ferramenta(
    "ver_regiao",
    "PNG da região, com o rascunho (verde novo, vermelho apagado, laranja mudado) e as marcações.",
)
def ver_regiao(ctx: Contexto, entrada: EntradaVerRegiao) -> dict:
    from cad_ia.render import renderizar

    caixa = _caixa(entrada)
    proposta = ctx.rascunho if (entrada.com_rascunho and ctx.rascunho.operacoes) else None
    marcacoes = ctx.extras.get("marcacoes") if entrada.com_marcacoes else None
    try:
        png = renderizar(ctx.projeto_id, caixa, entrada.largura, proposta, marcacoes, ctx.versao_base)
    except ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None
    w = caixa[2] - caixa[0]
    return {
        "imagem_png_base64": base64.b64encode(png).decode("ascii"),
        "regiao": [round(v, 4) for v in caixa],
        "pixels_por_unidade": round(entrada.largura / w, 4),
    }


# ---------------------------------------------------------------- edição


class EntradaInserirBloco(EntradaEdicao):
    bloco: str
    ponto: Ponto
    camada: str | None = Field(None, description="padrão: a usual do bloco")
    rotacao: float = 0.0
    escala: float = Field(1.0, gt=0)
    atributos: dict[str, str] = Field(default_factory=dict, description="TAG: valor")


@ferramenta(
    "inserir_bloco",
    "Insere um bloco existente (tomada, luminária...) com atributos.",
    edita=True,
)
def inserir_bloco(ctx: Contexto, entrada: EntradaInserirBloco) -> dict:
    doc = _doc(ctx)
    nome = doc.bloco_existe(entrada.bloco)
    if nome is None:
        parecidos = [b.nome for b in doc.blocos() if entrada.bloco.casefold() in b.nome.casefold()][:10]
        dica = f" Parecidos: {', '.join(parecidos)}" if parecidos else " Use listar_blocos."
        raise ErroFerramenta(f"bloco inexistente: {entrada.bloco!r}.{dica}")
    camada = entrada.camada
    if not camada:
        cont = Counter(e.dxf.layer for e in doc.msp.query("INSERT") if e.dxf.name == nome)
        camada = cont.most_common(1)[0][0] if cont else "0"
    op = OpAdicionar(
        entidade=NovaEntidade(
            tipo="INSERT",
            camada=camada,
            geometria={"ponto": _pt(entrada.ponto, "ponto")},
            bloco=BlocoInfo(nome=nome, atributos=entrada.atributos, escala=(entrada.escala,) * 3, rotacao=entrada.rotacao),
        )
    )
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"bloco {nome} em {_arred(entrada.ponto, 4)} na camada {camada}"
    return r


class EntradaLinha(EntradaEdicao):
    inicio: Ponto
    fim: Ponto
    camada: str
    cor: int | None = None


@ferramenta("desenhar_linha", "Desenha uma linha.", edita=True)
def desenhar_linha(ctx: Contexto, entrada: EntradaLinha) -> dict:
    op = OpAdicionar(entidade=NovaEntidade(tipo="LINE", camada=entrada.camada, cor=entrada.cor, geometria={"inicio": _pt(entrada.inicio, "inicio"), "fim": _pt(entrada.fim, "fim")}))
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"linha na camada {entrada.camada}"
    return r


class EntradaPolilinha(EntradaEdicao):
    pontos: list[Ponto]
    camada: str
    fechada: bool = False
    bulges: list[float] | None = Field(None, description="1 por vértice")
    largura: float | None = None
    cor: int | None = None


@ferramenta("desenhar_polilinha", "Desenha uma polilinha (eletroduto, contorno...).", edita=True)
def desenhar_polilinha(ctx: Contexto, entrada: EntradaPolilinha) -> dict:
    if len(entrada.pontos) < 2:
        raise ErroFerramenta("a polilinha precisa de ao menos 2 pontos")
    g: dict[str, Any] = {"pontos": [_pt(p, "pontos") for p in entrada.pontos], "fechada": entrada.fechada}
    if entrada.bulges:
        g["bulges"] = entrada.bulges
    if entrada.largura:
        g["largura"] = entrada.largura
    op = OpAdicionar(entidade=NovaEntidade(tipo="LWPOLYLINE", camada=entrada.camada, cor=entrada.cor, geometria=g))
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"polilinha com {len(entrada.pontos)} vértices na camada {entrada.camada}"
    return r


class EntradaCirculo(EntradaEdicao):
    centro: Ponto
    raio: float = Field(gt=0)
    camada: str
    cor: int | None = None


@ferramenta("desenhar_circulo", "Desenha um círculo.", edita=True)
def desenhar_circulo(ctx: Contexto, entrada: EntradaCirculo) -> dict:
    op = OpAdicionar(entidade=NovaEntidade(tipo="CIRCLE", camada=entrada.camada, cor=entrada.cor, geometria={"centro": _pt(entrada.centro, "centro"), "raio": entrada.raio}))
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"círculo raio {entrada.raio} na camada {entrada.camada}"
    return r


class EntradaArco(EntradaEdicao):
    centro: Ponto
    raio: float = Field(gt=0)
    angulo_inicial: float
    angulo_final: float
    camada: str
    cor: int | None = None


@ferramenta("desenhar_arco", "Desenha um arco.", edita=True)
def desenhar_arco(ctx: Contexto, entrada: EntradaArco) -> dict:
    op = OpAdicionar(
        entidade=NovaEntidade(
            tipo="ARC",
            camada=entrada.camada,
            cor=entrada.cor,
            geometria={"centro": _pt(entrada.centro, "centro"), "raio": entrada.raio, "angulo_inicial": entrada.angulo_inicial, "angulo_final": entrada.angulo_final},
        )
    )
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"arco na camada {entrada.camada}"
    return r


class EntradaTexto(EntradaEdicao):
    ponto: Ponto
    texto: str
    camada: str
    altura: float | None = Field(None, gt=0)
    rotacao: float = 0.0
    alinhamento: str | None = Field(None, description="LEFT, CENTER, MIDDLE_CENTER...")
    multilinha: bool = False
    estilo: str | None = None


@ferramenta("escrever_texto", "Escreve um texto.", edita=True)
def escrever_texto(ctx: Contexto, entrada: EntradaTexto) -> dict:
    multilinha = entrada.multilinha or "\n" in entrada.texto
    g: dict[str, Any] = {"ponto": _pt(entrada.ponto, "ponto"), "texto": entrada.texto}
    if entrada.altura:
        g["altura"] = entrada.altura
    if entrada.rotacao:
        g["rotacao"] = entrada.rotacao
    if entrada.estilo:
        g["estilo"] = entrada.estilo
    if entrada.alinhamento and not multilinha:
        g["alinhamento"] = entrada.alinhamento
    op = OpAdicionar(entidade=NovaEntidade(tipo="MTEXT" if multilinha else "TEXT", camada=entrada.camada, geometria=g))
    r = _validar_e_acrescentar(ctx, [op])
    r["feito"] = f"texto {entrada.texto[:40]!r} na camada {entrada.camada}"
    return r


class EntradaAlvos(EntradaEdicao):
    handles: list[str] = Field(default_factory=list)
    selecao: str | None = None  # S1... (da ferramenta selecionar), junto ou no lugar de handles


class EntradaDeslocar(EntradaAlvos):
    dx: float = 0.0
    dy: float = 0.0
    de: Ponto | None = Field(None, description="com para, em vez de dx/dy")
    para: Ponto | None = None


def _deslocamento(e: EntradaDeslocar) -> tuple[float, float]:
    if e.de is not None or e.para is not None:
        if e.de is None or e.para is None:
            raise ErroFerramenta("informe 'de' e 'para' juntos (ou use dx/dy)")
        de, para = _pt(e.de, "de"), _pt(e.para, "para")
        return para[0] - de[0], para[1] - de[1]
    return e.dx, e.dy


class EntradaMover(EntradaDeslocar):
    levar_conexoes: bool = Field(False, description="só se pedido: leva pontas de eletroduto")


@ferramenta("mover", "Move entidades por dx/dy ou de/para.", edita=True)
def mover(ctx: Contexto, entrada: EntradaMover) -> dict:
    dx, dy = _deslocamento(entrada)
    if dx == 0 and dy == 0:
        raise ErroFerramenta("deslocamento zero: informe dx/dy ou de/para")
    hs = _alvos(ctx, entrada)
    if entrada.levar_conexoes:
        from cad_ia.ferramentas_cad.geometria_alto_nivel import estado_atual, mover_com_conexoes

        doc = _doc(ctx)
        ops, info = mover_com_conexoes(ctx, doc, estado_atual(ctx, doc), [(hs, dx, dy)], True)
        r = _validar_e_acrescentar(ctx, ops)
        r["conexoes_levadas"] = info.get("pontas", 0)
        r["levou_junto"] = f"{info.get('pontas', 0)} ponta(s) de eletroduto em {info.get('eletrodutos', 0)} trecho(s)"
    else:
        r = _validar_e_acrescentar(ctx, [OpTransformar(handles=hs, dx=dx, dy=dy)])
    r["feito"] = f"{len(hs)} entidade(s) movida(s) ({round(dx, 4)}, {round(dy, 4)})"
    _com_alvo(ctx, r, hs)
    return r


class EntradaCopiar(EntradaDeslocar):
    vezes: int = Field(1, ge=1, le=50, description="cópias em fileira")


@ferramenta(
    "copiar",
    "Copia entidades deslocadas por dx/dy ou de/para.",
    edita=True,
)
def copiar(ctx: Contexto, entrada: EntradaCopiar) -> dict:
    dx, dy = _deslocamento(entrada)
    if dx == 0 and dy == 0:
        raise ErroFerramenta("deslocamento zero: a cópia ficaria em cima do original")
    hs = _alvos(ctx, entrada)
    if len(hs) * entrada.vezes > MAX_CRIADAS:
        raise ErroFerramenta(
            f"{len(hs)} itens x {entrada.vezes} cópias = {len(hs) * entrada.vezes} entidades novas; "
            f"o limite é {MAX_CRIADAS} por proposta (reduza o conjunto ou as cópias)"
        )
    ops: list[Operacao] = [OpTransformar(handles=hs, dx=dx * k, dy=dy * k, copiar=True) for k in range(1, entrada.vezes + 1)]
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = f"{len(hs) * entrada.vezes} cópia(s)"
    _com_alvo(ctx, r, hs)
    return r


class EntradaGirar(EntradaAlvos):
    angulo: float
    centro: Ponto | None = None


@ferramenta("girar", "Gira entidades em torno de um ponto.", edita=True)
def girar(ctx: Contexto, entrada: EntradaGirar) -> dict:
    hs = _alvos(ctx, entrada)
    centro = tuple(_pt(entrada.centro, "centro")) if entrada.centro else None
    r = _validar_e_acrescentar(ctx, [OpTransformar(handles=hs, rotacao=entrada.angulo, centro=centro)])
    r["feito"] = f"{len(hs)} entidade(s) girada(s) {entrada.angulo}°"
    _com_alvo(ctx, r, hs)
    return r


class EntradaHandles(EntradaAlvos):
    pass


@ferramenta("apagar", "Apaga entidades.", edita=True)
def apagar(ctx: Contexto, entrada: EntradaHandles) -> dict:
    hs = _alvos(ctx, entrada)
    r = _validar_e_acrescentar(ctx, [OpRemover(handle=h) for h in hs])
    r["feito"] = f"{len(hs)} entidade(s) apagada(s)"
    _com_alvo(ctx, r, hs)
    return r


class EntradaPropriedades(EntradaAlvos):
    camada: str | None = None
    cor: int | None = Field(None, ge=0, le=256)


@ferramenta("alterar_propriedades", "Muda camada e/ou cor.", edita=True)
def alterar_propriedades(ctx: Contexto, entrada: EntradaPropriedades) -> dict:
    alt: dict[str, Any] = {}
    if entrada.camada:
        alt["camada"] = entrada.camada
    if entrada.cor is not None:
        alt["cor"] = entrada.cor
    if not alt:
        raise ErroFerramenta("informe camada e/ou cor")
    hs = _alvos(ctx, entrada)
    r = _validar_e_acrescentar(ctx, [OpModificar(handle=h, alteracoes=alt) for h in hs])
    r["feito"] = f"{len(hs)} entidade(s) alterada(s): {alt}"
    _com_alvo(ctx, r, hs)
    return r


class EntradaAtributos(EntradaAlvos):
    atributos: dict[str, str] = Field(description="TAG: valor")


@ferramenta("alterar_atributos", "Muda valores de atributos de blocos.", edita=True)
def alterar_atributos(ctx: Contexto, entrada: EntradaAtributos) -> dict:
    if not entrada.atributos:
        raise ErroFerramenta("informe ao menos um atributo")
    hs = _alvos(ctx, entrada)
    r = _validar_e_acrescentar(ctx, [OpModificar(handle=h, alteracoes={"atributos": entrada.atributos}) for h in hs])
    r["feito"] = f"atributos {entrada.atributos} em {len(hs)} bloco(s)"
    _com_alvo(ctx, r, hs)
    avisos = _avisos_formato_atributos(_doc(ctx), hs, entrada.atributos)
    if avisos:
        r["_alertas"] = avisos  # a checagem (anexar_checagem) junta aos alertas dela
    return r


_RE_NUM_UNIDADE = re.compile(r"^\s*-?\d+(?:[.,]\d+)?\s*[A-Za-zµ%°Ω][\w/.]*\s*$")
_RE_NUM_PURO = re.compile(r"^\s*-?\d+(?:[.,]\d+)?\s*$")


def _avisos_formato_atributos(doc, handles: list[str], novos: dict[str, str]) -> list[str]:
    """Valor novo só numérico onde TODOS os atuais têm unidade (100VA -> 200): quase sempre esqueceu a unidade."""
    avisos: list[str] = []
    for tag, valor in novos.items():
        if not _RE_NUM_PURO.match(str(valor)):
            continue
        atuais = []
        for h in handles:
            try:
                atuais += [a.dxf.text for a in doc.entidade_dxf(h).attribs if a.dxf.tag.upper() == tag.upper()]
            except Exception:  # noqa: BLE001
                continue
        if atuais and all(_RE_NUM_UNIDADE.match(str(a)) for a in atuais):
            avisos.append(f"{tag}={valor} sem unidade, mas os valores atuais têm (ex.: {atuais[0]}); corrija com alterar_atributos")
    return avisos


class EntradaAlterarTexto(EntradaEdicao):
    handle: str
    texto: str


@ferramenta("alterar_texto", "Troca o conteúdo de um TEXT/MTEXT.", edita=True)
def alterar_texto(ctx: Contexto, entrada: EntradaAlterarTexto) -> dict:
    r = _validar_e_acrescentar(ctx, [OpModificar(handle=entrada.handle.strip(), alteracoes={"texto": entrada.texto})])
    r["feito"] = f"texto de {entrada.handle} = {entrada.texto[:40]!r}"
    return r


def _resumo_op(op: Operacao) -> str:
    if isinstance(op, OpAdicionar):
        e = op.entidade
        extra = f" {e.bloco.nome}" if e.bloco else ""
        return f"adicionar {e.tipo}{extra} na camada {e.camada}"
    if isinstance(op, OpRemover):
        return f"apagar {op.handle}"
    if isinstance(op, OpModificar):
        return f"modificar {op.handle}: {', '.join(op.alteracoes)}"
    if isinstance(op, OpTransformar):
        partes = []
        if op.dx or op.dy:
            partes.append(f"deslocar ({round(op.dx, 4)}, {round(op.dy, 4)})")
        if op.rotacao:
            partes.append(f"girar {op.rotacao}°")
        if op.escala != 1:
            partes.append(f"escala {op.escala}")
        verbo = "copiar" if op.copiar else "transformar"
        return f"{verbo} {', '.join(op.handles[:10])}{'…' if len(op.handles) > 10 else ''}: {' '.join(partes)}"
    return str(op)


def _resumo_ops(ops: list[Operacao], lim: int = 25) -> list[str]:
    """Operações do rascunho, agrupando as repetidas (apagar 2000 entidades vira 1 linha)."""
    if len(ops) <= lim:
        return [f"{i}. {_resumo_op(op)}" for i, op in enumerate(ops, 1)]
    grupos: list[list] = []  # [descricao_sem_alvo, primeiro_indice, n]
    for i, op in enumerate(ops, 1):
        chave = type(op).__name__
        if grupos and grupos[-1][0] == chave and isinstance(op, (OpRemover, OpModificar)):
            grupos[-1][2] += 1
            continue
        grupos.append([chave, i, 1, op])
    linhas = []
    for chave, i, n, op in grupos:
        linhas.append(f"{i}. {_resumo_op(op)}" if n == 1 else f"{i}-{i + n - 1}. {n} operações {chave[2:].lower()} (ex.: {_resumo_op(op)})")
    if len(linhas) > lim:
        linhas = linhas[:lim] + [f"… +{len(linhas) - lim} linhas de operações"]
    return linhas


@ferramenta("ver_rascunho", "Operações do rascunho e resumo da prévia.")
def ver_rascunho(ctx: Contexto, entrada: EntradaVazia) -> dict:
    ops = ctx.rascunho.operacoes
    if not ops:
        return {"operacoes": [], "previa": None, "nota": "rascunho vazio"}
    resumo_ops = _resumo_ops(ops)
    doc = _doc(ctx)
    casas = _casas(doc)
    try:
        ap = simular(ctx.rascunho)
    except ErroOperacao as e:
        return {"operacoes": resumo_ops, "erro": str(e)}
    previa = ap.previa()
    lim = 10
    return {
        "operacoes": resumo_ops,
        "previa": {
            "adicionadas": [compacta(e, casas) for e in previa.adicionadas[:lim]],
            "apagadas": [f"{e.handle} {e.tipo} ({e.camada})" for e in previa.removidas[:lim]],
            "modificadas": [f"{m.depois.handle} {m.depois.tipo} ({m.depois.camada})" for m in previa.modificadas[:lim]],
            "totais": {"adicionadas": len(previa.adicionadas), "apagadas": len(previa.removidas), "modificadas": len(previa.modificadas)},
            "caixa": _arred([previa.caixa.x0, previa.caixa.y0, previa.caixa.x1, previa.caixa.y1], casas) if previa.caixa else None,
        },
        "avisos": ap.avisos,
    }


@ferramenta("desfazer_operacao", "Remove a última operação do rascunho.", edita=True)
def desfazer_operacao(ctx: Contexto, entrada: EntradaVazia) -> dict:
    if not ctx.rascunho.operacoes:
        raise ErroFerramenta("o rascunho já está vazio")
    op = ctx.rascunho.operacoes.pop()
    try:
        ctx.rascunho.avisos = simular(ctx.rascunho).avisos if ctx.rascunho.operacoes else []
    except ErroOperacao:
        pass
    return {"ok": True, "desfeita": _resumo_op(op), "operacoes_no_rascunho": len(ctx.rascunho.operacoes)}
