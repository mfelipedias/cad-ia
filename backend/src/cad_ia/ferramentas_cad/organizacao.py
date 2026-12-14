"""Organização e padronização (grupo "cad"): camadas, blocos, estilos e contagens.

Mudanças de tabela viram uma `OpScript` com código fixo de `cad_ia.alteracoes.scripts_prontos`
(prévia por diferença + resumo em `Previa.tabelas`). Por isso precisam ir numa proposta só
delas: várias mudanças de tabela seguidas se juntam no mesmo script; misturar com edições de
entidade (mover, apagar...) dá erro com instrução clara. As validações rodam antes, no próprio
processo, para o erro de digitação não custar uma ida ao sandbox.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Literal

from pydantic import Field

from cad_ia.alteracoes import ErroOperacao, scripts_prontos as sp, simular
from cad_ia.armazenamento import ErroArmazenamento
from cad_ia.documento import Documento
from cad_ia.documento.geometria import geometria
from cad_ia.ferramentas_cad.cad import EntradaAlvos, _alvos, _arred, _doc, _novo_conjunto, _validar_e_acrescentar
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos import OpModificar, OpScript

_INVALIDOS = '<>/\\":;?*|=`'


# ---------------------------------------------------------------- script de tabela


def _resumo_previa(previa) -> dict:
    r: dict[str, Any] = {
        "adicionadas": len(previa.adicionadas),
        "apagadas": len(previa.removidas),
        "modificadas": len(previa.modificadas),
    }
    if previa.tabelas:
        r["tabelas"] = previa.tabelas[:20]
    return r


def acrescentar_script(ctx: Contexto, codigo: str, descricao: str) -> dict:
    """Põe o trecho no rascunho (junta com o script de tabela que já estiver lá) e simula."""
    ops = list(ctx.rascunho.operacoes)
    if ops and not (len(ops) == 1 and isinstance(ops[0], OpScript)):
        raise ErroFerramenta(
            "mudança de tabela (camadas, blocos, estilos) precisa de uma proposta só dela; o rascunho já "
            "tem edições de entidade. Termine este pedido e faça a mudança de tabela num pedido separado"
        )
    if ops:
        velho = ops[0]
        novo = OpScript(
            codigo=velho.codigo.rstrip() + "\n\n\n" + codigo,
            descricao="; ".join(x for x in (velho.descricao, descricao) if x),
        )
    else:
        novo = OpScript(codigo=codigo, descricao=descricao)
    ctx.rascunho.operacoes = [novo]
    try:
        ap = simular(ctx.rascunho)
    except (ErroOperacao, ErroArmazenamento) as e:
        ctx.rascunho.operacoes = ops
        raise ErroFerramenta(str(e)) from None
    ctx.rascunho.avisos = list(ap.avisos)
    if not ctx.rascunho.descricao:
        ctx.rascunho.descricao = novo.descricao
    r: dict[str, Any] = {"ok": True, "feito": descricao, "previa": _resumo_previa(ap.previa())}
    avisos = [a for a in ap.avisos if not a.startswith("saída do script")]
    if avisos:
        r["avisos"] = avisos
    return r


def _nome_valido(nome: str, o_que: str) -> str:
    nome = str(nome or "").strip()
    if not nome:
        raise ErroFerramenta(f"informe o nome {o_que}")
    if any(c in nome for c in _INVALIDOS):
        raise ErroFerramenta(f"nome {o_que} inválido: {nome!r} (sem {_INVALIDOS})")
    return nome


def _camada(doc: Documento, nome: str) -> str:
    for c in doc.doc.layers:
        if c.dxf.name.casefold() == str(nome).strip().casefold():
            return c.dxf.name
    parecidas = [c.dxf.name for c in doc.doc.layers if str(nome).strip().casefold() in c.dxf.name.casefold()][:8]
    dica = f" Parecidas: {', '.join(parecidas)}" if parecidas else " Use listar_camadas."
    raise ErroFerramenta(f"camada inexistente: {nome!r}.{dica}")


def _bloco(doc: Documento, nome: str) -> str:
    achado = doc.bloco_existe(str(nome).strip())
    if achado is None:
        parecidos = [b.nome for b in doc.blocos() if str(nome).strip().casefold() in b.nome.casefold()][:8]
        dica = f" Parecidos: {', '.join(parecidos)}" if parecidos else " Use listar_blocos."
        raise ErroFerramenta(f"bloco inexistente: {nome!r}.{dica}")
    return achado


# ---------------------------------------------------------------- camadas


class EntradaRenomear(Entrada):
    de: str
    para: str


@ferramenta("renomear_camada", "Renomeia uma camada (as entidades acompanham).", edita=True)
def renomear_camada(ctx: Contexto, entrada: EntradaRenomear) -> dict:
    doc = _doc(ctx)
    de = _camada(doc, entrada.de)
    para = _nome_valido(entrada.para, "da camada")
    if de.casefold() in ("0", "defpoints"):
        raise ErroFerramenta(f"a camada {de} não pode ser renomeada")
    if de == para:
        raise ErroFerramenta("o nome novo é igual ao atual")
    if para.casefold() != de.casefold() and para.casefold() in doc.nomes_camadas():
        raise ErroFerramenta(f"já existe a camada {para}; use mesclar_camadas")
    return acrescentar_script(ctx, sp.renomear_camada(de, para), f"Renomear camada {de} → {para}")


class EntradaMesclar(Entrada):
    origens: list[str]
    destino: str


@ferramenta("mesclar_camadas", "Move o conteúdo das origens para o destino e apaga as origens.", edita=True)
def mesclar_camadas(ctx: Contexto, entrada: EntradaMesclar) -> dict:
    doc = _doc(ctx)
    origens = [_camada(doc, o) for o in entrada.origens]
    destino = _nome_valido(entrada.destino, "da camada")
    origens = [o for o in dict.fromkeys(origens) if o.casefold() != destino.casefold()]
    if not origens:
        raise ErroFerramenta("informe ao menos uma camada de origem diferente do destino")
    if any(o.casefold() in ("0", "defpoints") for o in origens):
        raise ErroFerramenta("as camadas 0 e Defpoints não podem ser mescladas (não podem ser apagadas)")
    return acrescentar_script(
        ctx, sp.mesclar_camadas(origens, destino), f"Mesclar camadas {', '.join(origens)} em {destino}"
    )


class EntradaPropsCamada(Entrada):
    camada: str
    cor: int | None = Field(None, ge=1, le=255)
    tipo_linha: str | None = None
    espessura: int | None = Field(None, ge=-3, le=211, description="centésimos de mm")
    plotavel: bool | None = None
    congelada: bool | None = None
    desligada: bool | None = None
    travada: bool | None = None


@ferramenta("propriedades_camada", "Muda cor, tipo de linha, espessura e estados da camada.", edita=True)
def propriedades_camada(ctx: Contexto, entrada: EntradaPropsCamada) -> dict:
    doc = _doc(ctx)
    camada = _camada(doc, entrada.camada)
    props = {
        k: v
        for k, v in entrada.model_dump().items()
        if k != "camada" and v is not None
    }
    if not props:
        raise ErroFerramenta("informe ao menos uma propriedade")
    if "tipo_linha" in props:
        nomes = {lt.dxf.name.casefold(): lt.dxf.name for lt in doc.doc.linetypes}
        if str(props["tipo_linha"]).casefold() not in nomes:
            raise ErroFerramenta(f"tipo de linha inexistente: {props['tipo_linha']!r}. Tipos: {', '.join(nomes.values())}")
        props["tipo_linha"] = nomes[str(props["tipo_linha"]).casefold()]
    return acrescentar_script(
        ctx, sp.propriedades_camada(camada, props), f"Camada {camada}: {', '.join(f'{k}={v}' for k, v in props.items())}"
    )


class EntradaApagarCamada(Entrada):
    camada: str
    mover_para: str | None = Field(None, description="recebe o conteúdo")


@ferramenta("apagar_camada", "Apaga a camada (vazia, ou movendo o conteúdo).", edita=True)
def apagar_camada(ctx: Contexto, entrada: EntradaApagarCamada) -> dict:
    doc = _doc(ctx)
    camada = _camada(doc, entrada.camada)
    if camada.casefold() in ("0", "defpoints"):
        raise ErroFerramenta(f"a camada {camada} não pode ser apagada")
    destino = _nome_valido(entrada.mover_para, "da camada") if entrada.mover_para else None
    if destino and destino.casefold() == camada.casefold():
        raise ErroFerramenta("mover_para precisa ser outra camada")
    if destino is None:
        qtd = next((c.quantidade for c in doc.camadas() if c.nome == camada), 0)
        if qtd:
            raise ErroFerramenta(f"a camada {camada} tem {qtd} entidade(s); informe mover_para")
    desc = f"Apagar camada {camada}" + (f" (conteúdo para {destino})" if destino else "")
    return acrescentar_script(ctx, sp.apagar_camada(camada, destino), desc)


# ---------------------------------------------------------------- blocos


@ferramenta("renomear_bloco", "Renomeia um bloco (as inserções acompanham).", edita=True)
def renomear_bloco(ctx: Contexto, entrada: EntradaRenomear) -> dict:
    doc = _doc(ctx)
    de = _bloco(doc, entrada.de)
    para = _nome_valido(entrada.para, "do bloco")
    if de.startswith("*"):
        raise ErroFerramenta("blocos anônimos (*) não podem ser renomeados")
    if de == para:
        raise ErroFerramenta("o nome novo é igual ao atual")
    outro = doc.bloco_existe(para)
    if outro is not None and outro != de:
        raise ErroFerramenta(f"já existe o bloco {outro}; use substituir_bloco")
    return acrescentar_script(ctx, sp.renomear_bloco(de, para), f"Renomear bloco {de} → {para}")


class EntradaSubstituirBloco(EntradaAlvos):
    de: str
    para: str
    handles: list[str] = Field(default_factory=list, description="só estas inserções; vazio = todas")


@ferramenta(
    "substituir_bloco",
    "Troca inserções do bloco de pelo para, mantendo posição, rotação, escala e atributos de mesma TAG.",
    edita=True,
)
def substituir_bloco(ctx: Contexto, entrada: EntradaSubstituirBloco) -> dict:
    doc = _doc(ctx)
    de, para = _bloco(doc, entrada.de), _bloco(doc, entrada.para)
    if de == para:
        raise ErroFerramenta("os blocos de origem e destino são o mesmo")
    hs = _alvos(ctx, entrada) if (entrada.handles or entrada.selecao) else None
    if hs is not None:
        hs = [h for h in hs if doc.tem_qualquer(h) and doc.entidade_dxf(h).dxftype() == "INSERT"
              and doc.entidade_dxf(h).dxf.name == de]
        if not hs:
            raise ErroFerramenta(f"nenhuma das entidades informadas é inserção de {de}")
    else:
        if not any(e.dxf.name == de for lay in doc.doc.layouts for e in lay.query("INSERT")):
            raise ErroFerramenta(f"o bloco {de} não tem inserções no desenho")
    alvo = f"{len(hs)} inserção(ões) de" if hs else "todas as inserções de"
    return acrescentar_script(ctx, sp.substituir_bloco(de, para, hs), f"Trocar {alvo} {de} por {para}")


TipoPurge = Literal["blocos", "camadas", "estilos"]


class EntradaPurge(Entrada):
    tipos: list[TipoPurge] = Field(default_factory=lambda: ["blocos", "camadas", "estilos"])
    so_listar: bool = False


@ferramenta("limpar_nao_usados", "Purge: apaga (ou lista) blocos, camadas e estilos de texto sem uso.", edita=True)
def limpar_nao_usados(ctx: Contexto, entrada: EntradaPurge) -> dict:
    doc = _doc(ctx)
    tipos = list(dict.fromkeys(entrada.tipos)) or ["blocos", "camadas", "estilos"]
    try:
        achados = sp.listar_nao_usados(doc.doc, tipos)
    except Exception as e:  # noqa: BLE001 - o código é fixo; erro aqui é desenho estranho
        raise ErroFerramenta(f"não consegui analisar o desenho: {e}") from None
    resumo = {k: {"qtd": len(v), "nomes": v[:15]} for k, v in achados.items() if k in tipos}
    total = sum(len(v) for v in achados.values())
    if entrada.so_listar or not total:
        return {"nao_usados": resumo, "nota": "nada para limpar" if not total else "só listado"}
    r = acrescentar_script(
        ctx, sp.limpar_nao_usados(tipos), f"Limpar não usados ({', '.join(f'{len(achados[t])} {t}' for t in tipos)})"
    )
    r["nao_usados"] = resumo
    return r


# ---------------------------------------------------------------- estilos


class EntradaVazia(Entrada):
    pass


@ferramenta("listar_estilos", "Estilos de texto e de cota, com fonte, altura e uso.")
def listar_estilos(ctx: Contexto, entrada: EntradaVazia) -> dict:
    doc = _doc(ctx)
    usos_txt: Counter = Counter()
    usos_cota: Counter = Counter()
    for e in doc.doc.entitydb.values():
        if not e.is_alive:
            continue
        t = e.dxftype()
        if t in ("TEXT", "MTEXT", "ATTRIB"):
            usos_txt[str(e.dxf.get("style", "Standard")).casefold()] += 1
        elif t == "DIMENSION":
            usos_cota[str(e.dxf.get("dimstyle", "Standard")).casefold()] += 1
    textos = []
    for s in doc.doc.styles:
        if not s.dxf.name:
            continue
        d: dict[str, Any] = {"nome": s.dxf.name, "fonte": s.dxf.get("font", "")}
        if s.dxf.get("height", 0):
            d["altura"] = _arred(float(s.dxf.height), 6)
        d["usos"] = usos_txt.get(s.dxf.name.casefold(), 0)
        textos.append(d)
    cotas = []
    for ds in doc.doc.dimstyles:
        d = {"nome": ds.dxf.name, "altura_texto": _arred(float(ds.dxf.get("dimtxt", 2.5)), 6),
             "escala": _arred(float(ds.dxf.get("dimscale", 1.0)), 6), "seta": _arred(float(ds.dxf.get("dimasz", 2.5)), 6),
             "usos": usos_cota.get(ds.dxf.name.casefold(), 0)}
        cotas.append(d)
    return {
        "texto": textos[:30],
        "cota": cotas[:30],
        "atual": {"texto": doc.doc.header.get("$TEXTSTYLE"), "cota": doc.doc.header.get("$DIMSTYLE")},
    }


class EntradaEstiloTexto(Entrada):
    estilo: str
    fonte: str | None = Field(None, description="ex.: arial.ttf, romans.shx")
    altura: float | None = Field(None, ge=0, description="0 = variável")


@ferramenta("alterar_estilo_texto", "Muda a fonte e/ou a altura fixa de um estilo de texto.", edita=True)
def alterar_estilo_texto(ctx: Contexto, entrada: EntradaEstiloTexto) -> dict:
    doc = _doc(ctx)
    nomes = {s.dxf.name.casefold(): s.dxf.name for s in doc.doc.styles if s.dxf.name}
    estilo = nomes.get(entrada.estilo.strip().casefold())
    if estilo is None:
        raise ErroFerramenta(f"estilo de texto inexistente: {entrada.estilo!r}. Estilos: {', '.join(nomes.values())}")
    if entrada.fonte is None and entrada.altura is None:
        raise ErroFerramenta("informe fonte e/ou altura")
    fonte = entrada.fonte.strip() if entrada.fonte else None
    if fonte is not None and not fonte.lower().endswith((".ttf", ".shx", ".otf", ".ttc")):
        raise ErroFerramenta("fonte é o arquivo: arial.ttf, romans.shx...")
    partes = ([f"fonte {fonte}"] if fonte else []) + ([f"altura {entrada.altura}"] if entrada.altura is not None else [])
    return acrescentar_script(
        ctx, sp.alterar_estilo_texto(estilo, fonte, entrada.altura), f"Estilo {estilo}: {', '.join(partes)}"
    )


class EntradaPadronizar(EntradaAlvos):
    estilo: str | None = None
    altura: float | None = Field(None, gt=0)
    camada: str | None = None


@ferramenta("padronizar_textos", "Aplica estilo, altura e/ou camada aos TEXT/MTEXT dos alvos.", edita=True)
def padronizar_textos(ctx: Contexto, entrada: EntradaPadronizar) -> dict:
    if entrada.estilo is None and entrada.altura is None and not entrada.camada:
        raise ErroFerramenta("informe estilo, altura e/ou camada")
    doc = _doc(ctx)
    hs = _alvos(ctx, entrada)
    textos = []
    for h in hs:
        if h.startswith("novo-"):
            textos.append(h)
            continue
        try:
            if doc.entidade_dxf(h).dxftype() in ("TEXT", "MTEXT"):
                textos.append(h)
        except ErroArmazenamento:
            raise ErroFerramenta(f"entidade não encontrada: {h}") from None
    if not textos:
        raise ErroFerramenta("nenhum TEXT/MTEXT entre os alvos")
    geo: dict[str, Any] = {}
    if entrada.estilo:
        geo["estilo"] = entrada.estilo
    if entrada.altura:
        geo["altura"] = entrada.altura
    alt: dict[str, Any] = {}
    if geo:
        alt["geometria"] = geo
    if entrada.camada:
        alt["camada"] = entrada.camada
    r = _validar_e_acrescentar(ctx, [OpModificar(handle=h, alteracoes=alt) for h in textos])
    r["feito"] = f"{len(textos)} texto(s) padronizado(s)"
    if len(textos) < len(hs):
        r["ignorados"] = len(hs) - len(textos)
    return r


# ---------------------------------------------------------------- contagem (só leitura)


class EntradaEscopo(Entrada):
    selecao: str | None = None
    marcacao: str | None = None
    regiao: list[float] | None = Field(None, description="x0,y0,x1,y1")


def _escopo(ctx: Contexto, doc: Documento, entrada: EntradaEscopo) -> list[str] | None:
    """Handles do escopo (None = desenho todo). Área: entra quem tem o centro dentro."""
    from shapely import Point

    from cad_ia.documento.selecao import ErroSelecao, geometria_da_area

    if entrada.selecao:
        return _alvos(ctx, EntradaAlvos(selecao=entrada.selecao))
    area = None
    try:
        if entrada.marcacao:
            rotulo = entrada.marcacao.strip().upper().lstrip("M")
            marcs = list(ctx.extras.get("marcacoes") or [])
            if not rotulo.isdigit() or not (1 <= int(rotulo) <= len(marcs)):
                raise ErroFerramenta(f"marcação {entrada.marcacao} não existe (há {len(marcs)})")
            area = geometria_da_area(marcacao=marcs[int(rotulo) - 1])
        elif entrada.regiao:
            if len(entrada.regiao) != 4:
                raise ErroFerramenta("'regiao' precisa ser [x0, y0, x1, y1]")
            area = geometria_da_area(caixa=tuple(entrada.regiao))
    except ErroSelecao as e:
        raise ErroFerramenta(str(e)) from None
    if area is None:
        return None
    hs, _ = doc.consultar(area.bounds, limite=None, precisa=False)
    saida = []
    for h in hs:
        c = doc.caixa_de(h)
        if c is not None and area.covers(Point((c[0] + c[2]) / 2, (c[1] + c[3]) / 2)):
            saida.append(h)
    return saida


class EntradaContar(EntradaEscopo):
    por: Literal["bloco", "atributo", "camada", "tipo", "cor"] = "bloco"
    atributo: str | None = Field(None, description="TAG")
    bloco: str | None = Field(None, description="filtro, aceita *")
    limite: int = Field(40, ge=1, le=300)


@ferramenta("contar", "Conta por bloco, bloco+atributo, camada, tipo ou cor (desenho, seleção ou área).")
def contar(ctx: Contexto, entrada: EntradaContar) -> dict:
    import fnmatch

    from cad_ia.documento.documento import normalizar

    doc = _doc(ctx)
    hs = _escopo(ctx, doc, entrada)
    ents = (doc.entidade_dxf(h) for h in hs) if hs is not None else doc._entidades.values()
    if entrada.por == "atributo" and not entrada.atributo:
        raise ErroFerramenta("por=atributo precisa da TAG em 'atributo'")
    cores_camada = {c.dxf.name.casefold(): abs(int(c.dxf.get("color", 7))) for c in doc.doc.layers}
    filtro = normalizar(entrada.bloco) if entrada.bloco else None
    cont: Counter = Counter()
    for e in ents:
        t = e.dxftype()
        so_blocos = entrada.por in ("bloco", "atributo") or filtro
        if so_blocos and t != "INSERT":
            continue
        if filtro:
            nome = normalizar(e.dxf.get("name", ""))
            if not (fnmatch.fnmatchcase(nome, filtro) if any(c in filtro for c in "*?[") else nome == filtro):
                continue
        if entrada.por == "bloco":
            chave = e.dxf.name
        elif entrada.por == "atributo":
            tag = entrada.atributo.casefold()
            valor = next((a.dxf.get("text", "") for a in e.attribs if a.dxf.get("tag", "").casefold() == tag), None)
            chave = f"{e.dxf.name} | {valor if valor is not None else '(sem atributo)'}"
        elif entrada.por == "camada":
            chave = e.dxf.get("layer", "0")
        elif entrada.por == "tipo":
            chave = t
        else:
            cor = e.dxf.get("color", 256)
            if cor == 256:
                chave = f"{cores_camada.get(str(e.dxf.get('layer', '0')).casefold(), 7)} (da camada)"
            elif cor == 0:
                chave = "do bloco"
            else:
                chave = str(cor)
        cont[chave] += 1
    grupos = cont.most_common(entrada.limite)
    r: dict[str, Any] = {"total": sum(cont.values()), "grupos": [[k, v] for k, v in grupos]}
    if len(cont) > entrada.limite:
        r["outros"] = {"grupos": len(cont) - entrada.limite, "qtd": sum(cont.values()) - sum(v for _, v in grupos)}
    return r


# ---------------------------------------------------------------- semelhantes


_TIPOS_FORMA = ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "ELLIPSE")


def _q(v: float) -> float:
    """3 algarismos significativos: só para ordenar e descrever (a comparação é tolerante)."""
    return float(f"{v:.3g}") if v else 0.0


# Formas são "iguais" se cada número da assinatura bate com tolerância relativa ao tamanho do
# símbolo (ruído de ponto flutuante e desenho levemente impreciso não separam grupos).
TOL_SEMELHANCA = 2e-3


def _quantizada(x: Any) -> Any:
    if isinstance(x, float):
        return _q(x)
    if isinstance(x, tuple):
        return tuple(_quantizada(v) for v in x)
    return x


def _variantes(itens: list[tuple], fechada: bool, inverso: list[tuple]) -> list[tuple]:
    if not fechada:
        return [tuple(itens), tuple(inverso)]
    saida = []
    for seq in (itens, inverso):
        n = len(seq)
        saida += [tuple(seq[i:] + seq[:i]) for i in range(n)] if n else [()]
    return saida


def _sequencia_canonica(itens: list[tuple], fechada: bool, inverso: list[tuple]) -> tuple:
    """Variante (ponto de partida/sentido) de menor ordem pelos valores arredondados; devolve os
    valores crus. Arredonda cada item uma vez só e compara tuplas (rápido em polilinha longa)."""
    q_itens = [_quantizada(it) for it in itens]
    q_inv = [_quantizada(it) for it in inverso]
    q_vars = _variantes(q_itens, fechada, q_inv)
    k = min(range(len(q_vars)), key=q_vars.__getitem__)
    return _variantes(itens, fechada, inverso)[k]


def _inverter_itens(itens: tuple, fechada: bool) -> list[tuple]:
    """Mesma polilinha percorrida ao contrário (comprimento, bulge, giro no fim do trecho)."""
    nseg = len(itens)
    inverso = []
    for i in reversed(range(nseg)):
        giro_ant = itens[i - 1][2] if (fechada or i > 0) else 0.0
        inverso.append((itens[i][0], -itens[i][1], -giro_ant if giro_ant else 0.0))
    return inverso


def _plano(x: Any, nums: list[float]) -> Any:
    if isinstance(x, float):
        nums.append(x)
        return "#"
    if isinstance(x, tuple):
        return tuple(_plano(v, nums) for v in x)
    return x


def _iguais(a: Any, b: Any, escala: float) -> bool:
    """Assinaturas iguais com tolerância (polilinhas: em qualquer ponto de partida e sentido)."""
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= TOL_SEMELHANCA * max(escala, abs(a), abs(b), 1e-12)
    if isinstance(a, tuple) and isinstance(b, tuple):
        if len(a) != len(b):
            return False
        if len(a) == 3 and a[0] == "POLY" and b[0] == "POLY" and isinstance(a[2], tuple) and isinstance(b[2], tuple):
            if a[1] != b[1] or len(a[2]) != len(b[2]):
                return False
            if _iguais_seq(a[2], b[2], escala):  # as duas canônicas: quase sempre já alinhadas
                return True
            fechada = bool(b[1])
            return any(
                _iguais_seq(a[2], v, escala) for v in _variantes(list(b[2]), fechada, _inverter_itens(b[2], fechada))
            )
        return all(_iguais(x, y, escala) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) <= TOL_SEMELHANCA * max(escala, abs(a), abs(b), 1e-12)
    return a == b


def _iguais_seq(a: tuple, b: tuple, escala: float) -> bool:
    """Sequências de itens (comprimento, bulge, giro) iguais com tolerância (laço direto)."""
    for (l1, b1, g1), (l2, b2, g2) in zip(a, b):
        if abs(l1 - l2) > TOL_SEMELHANCA * max(escala, abs(l1), abs(l2), 1e-12):
            return False
        if abs(b1 - b2) > TOL_SEMELHANCA * max(1.0, abs(b1), abs(b2)):
            return False
        if abs(g1 - g2) > TOL_SEMELHANCA * max(escala, abs(g1), abs(g2), 1.0):
            return False
    return True


class _Agrupador:
    """Agrupa assinaturas por igualdade tolerante. Separa por estrutura e, dentro dela, só
    compara com grupos cujo 1º número está perto (busca binária): rápido em planta grande."""

    def __init__(self) -> None:
        self._por_estrutura: dict[Any, tuple[list[float], list[list]]] = {}
        self.grupos: list[list] = []  # [representante, escala, [itens]]

    def adicionar(self, assin: Any, escala: float, item: Any) -> Any:
        import bisect

        nums: list[float] = []
        estrutura = _plano(assin, nums)
        if isinstance(assin, tuple) and len(assin) == 3 and assin[0] == "POLY" and isinstance(assin[2], tuple):
            estrutura = ("POLY", assin[1], len(assin[2]))  # o 1º número muda com o ponto de partida
            nums = [sum(it[0] for it in assin[2])]
        chave = nums[0] if nums else 0.0
        primeiros, grupos = self._por_estrutura.setdefault(estrutura, ([], []))
        folga = TOL_SEMELHANCA * max(escala, abs(chave), 1e-12) * 2
        i0 = bisect.bisect_left(primeiros, chave - folga)
        i1 = bisect.bisect_right(primeiros, chave + folga)
        for k in range(i0, i1):
            g = grupos[k]
            if _iguais(g[0], assin, max(escala, g[1])):
                g[2].append(item)
                return g[0]
        k = bisect.bisect_left(primeiros, chave)
        g = [assin, escala, [item]]
        primeiros.insert(k, chave)
        grupos.insert(k, g)
        self.grupos.append(g)
        return assin


def assinatura(e) -> tuple | None:
    """Assinatura de forma e tamanho, sem posição nem rotação (nem espelhamento)."""
    t = e.dxftype()
    try:
        g = geometria(e)
        if t == "LINE":
            return ("LINE", float(math.dist(g["inicio"], g["fim"])))
        if t == "CIRCLE":
            return ("CIRCLE", float(g["raio"]))
        if t == "ARC":
            return ("ARC", float(g["raio"]), float((g["angulo_final"] - g["angulo_inicial"]) % 360 or 360))
        if t == "ELLIPSE":
            return ("ELLIPSE", float(math.hypot(*g["eixo_maior"])), float(g["razao"]), float((g["param_final"] - g["param_inicial"]) % (2 * math.pi)))
        if t in ("LWPOLYLINE", "POLYLINE") and g.get("pontos"):
            pts = [tuple(p[:2]) for p in g["pontos"]]
            fechada = bool(g.get("fechada"))
            bul = g.get("bulges") or [0.0] * len(pts)
            n = len(pts)
            nseg = n if fechada else n - 1
            if nseg < 1:
                return None
            if nseg > 200:
                compr = sum(math.dist(pts[i], pts[(i + 1) % n]) for i in range(nseg))
                return ("POLY", fechada, nseg, float(compr))

            def direcao(i):
                a, b = pts[i], pts[(i + 1) % n]
                return math.atan2(b[1] - a[1], b[0] - a[0])

            itens = []
            for i in range(nseg):
                giro = 0.0
                if fechada or i < nseg - 1:
                    d = math.degrees(direcao((i + 1) % n) - direcao(i))
                    giro = (d + 180) % 360 - 180
                itens.append((float(math.dist(pts[i], pts[(i + 1) % n])), float(bul[i]), float(giro)))
            return ("POLY", fechada, _sequencia_canonica(itens, fechada, _inverter_itens(tuple(itens), fechada)))
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return None


def _ancora(e) -> tuple[float, float] | None:
    g = geometria(e)
    t = e.dxftype()
    if t == "LINE":
        return ((g["inicio"][0] + g["fim"][0]) / 2, (g["inicio"][1] + g["fim"][1]) / 2)
    if t in ("CIRCLE", "ARC", "ELLIPSE"):
        return tuple(g["centro"])
    if g.get("pontos"):
        pts = g["pontos"]
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    return None


def _descrever(assin: tuple) -> str:
    assin = _quantizada(assin)
    t = assin[0]
    if t == "LINE":
        return f"linha {assin[1]:g}"
    if t == "CIRCLE":
        return f"círculo r={assin[1]:g}"
    if t == "ARC":
        return f"arco r={assin[1]:g} {assin[2]:g}°"
    if t == "ELLIPSE":
        return f"elipse {assin[1]:g}"
    if t == "POLY":
        tipo = "fechada" if assin[1] else "aberta"
        if isinstance(assin[2], tuple):
            total = _q(sum(item[0] for item in assin[2]))
            return f"polilinha {tipo} {len(assin[2])} trecho(s) {total:g}"
        return f"polilinha {tipo} {assin[2]} trechos {assin[3]:g}"
    return t


class EntradaSemelhantes(EntradaEscopo):
    modelo: str | None = Field(None, description="só os iguais a ele")
    modo: Literal["entidade", "grupo"] = Field("grupo", description="grupo: peças que se tocam")
    tamanho_max: float | None = Field(None, gt=0)
    limite: int = Field(10, ge=1, le=50)


@ferramenta(
    "contar_semelhantes",
    "Acha formas repetidas que não são bloco (símbolo explodido), em qualquer posição/rotação; devolve seleções.",
)
def contar_semelhantes(ctx: Contexto, entrada: EntradaSemelhantes) -> dict:
    doc = _doc(ctx)
    hs = _escopo(ctx, doc, entrada)
    if hs is None:
        hs = list(doc._entidades)
    modelo = entrada.modelo.strip() if entrada.modelo else None
    if modelo and modelo not in hs:
        hs.append(modelo)
    hs = [h for h in hs if doc.tem(h) and doc.entidade_dxf(h).dxftype() in _TIPOS_FORMA]
    if modelo and modelo not in hs:
        raise ErroFerramenta(f"{modelo} não é linha, arco, círculo, elipse ou polilinha do model space")
    assins = {}
    for h in hs:
        a = assinatura(doc.entidade_dxf(h))
        if a is not None:
            assins[h] = a
    if entrada.modo == "entidade":
        agr = _Agrupador()
        for h, a in assins.items():
            c = doc.caixa_de(h)
            agr.adicionar(a, math.hypot(c[2] - c[0], c[3] - c[1]) if c else 0.0, [h])
        grupos: dict[tuple, list[list[str]]] = {g[0]: g[2] for g in agr.grupos}
        descr = {a: _descrever(a) for a in grupos}
    else:
        grupos, descr = _grupos(doc, assins, entrada.tamanho_max, modelo)
    def nova_selecao(ocorrencias: list[list[str]]) -> str:
        return _novo_conjunto(ctx, [h for oc in ocorrencias for h in oc])

    if modelo:
        chave = next((a for a, ocs in grupos.items() if any(modelo in oc for oc in ocs)), None)
        if chave is None:
            raise ErroFerramenta(f"{modelo} ficou de fora (grande demais para 'grupo'? aumente tamanho_max)")
        ocs = grupos[chave]
        return {"forma": descr[chave], "qtd": len(ocs), "selecao": nova_selecao(ocs),
                "exemplos": [oc[0] for oc in ocs[:5]]}
    ordem = sorted(((a, ocs) for a, ocs in grupos.items() if len(ocs) >= 2), key=lambda x: -len(x[1]))
    saida = [
        {"forma": descr[a], "qtd": len(ocs), "selecao": nova_selecao(ocs), "exemplos": [oc[0] for oc in ocs[:3]]}
        for a, ocs in ordem[: entrada.limite]
    ]
    r: dict[str, Any] = {"grupos": saida, "analisadas": len(assins)}
    if len(ordem) > entrada.limite:
        r["outros_grupos"] = len(ordem) - entrada.limite
    if not saida:
        r["nota"] = "nenhuma forma repetida"
    return r


def _grupos(doc: Documento, assins: dict, tamanho_max: float | None, modelo: str | None):
    """Junta peças pequenas que se tocam (caixas encostadas) e assina o conjunto."""
    import numpy as np
    from shapely import STRtree, box

    caixas = {h: doc.caixa_de(h) for h in assins}
    caixas = {h: c for h, c in caixas.items() if c is not None}
    if tamanho_max is None:
        ext = doc.extensao()
        diag = math.hypot(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 1.0
        tamanho_max = diag * 0.02
        if modelo in caixas:
            c = caixas[modelo]
            tamanho_max = max(tamanho_max, math.hypot(c[2] - c[0], c[3] - c[1]) * 1.01)
    hs = [h for h, c in caixas.items() if math.hypot(c[2] - c[0], c[3] - c[1]) <= tamanho_max]
    if not hs:
        return {}, {}
    folga = tamanho_max * 1e-4
    arr = np.array([caixas[h] for h in hs], dtype=float)
    arvore = STRtree(box(arr[:, 0] - folga, arr[:, 1] - folga, arr[:, 2] + folga, arr[:, 3] + folga))
    pai = list(range(len(hs)))

    def raiz(i: int) -> int:
        while pai[i] != i:
            pai[i] = pai[pai[i]]
            i = pai[i]
        return i

    a_idx, b_idx = arvore.query(arvore.geometries, predicate="intersects")
    for i, j in zip(a_idx.tolist(), b_idx.tolist()):
        if i != j:
            ri, rj = raiz(i), raiz(j)
            if ri != rj:
                pai[ri] = rj
    comps: dict[int, list[str]] = {}
    for i, h in enumerate(hs):
        comps.setdefault(raiz(i), []).append(h)
    agr = _Agrupador()
    descr: dict[tuple, str] = {}
    for membros in comps.values():
        if len(membros) > 40:
            continue
        ancoras = [_ancora(doc.entidade_dxf(h)) for h in membros]
        if any(a is None for a in ancoras):
            continue
        cx = sum(a[0] for a in ancoras) / len(ancoras)
        cy = sum(a[1] for a in ancoras) / len(ancoras)
        partes_chave = [(assins[h], float(math.dist(a, (cx, cy)))) for h, a in zip(membros, ancoras)]
        chave = tuple(sorted(partes_chave, key=_quantizada))
        cs = [caixas[h] for h in membros]
        escala = math.hypot(max(c[2] for c in cs) - min(c[0] for c in cs), max(c[3] for c in cs) - min(c[1] for c in cs))
        membros.sort(key=lambda h: doc._ordem.get(h, 0))
        rep = agr.adicionar(chave, escala, membros)
        if rep not in descr:
            partes = Counter(_descrever(assins[h]) for h in membros)
            descr[rep] = " + ".join(f"{d}{f' x{n}' if n > 1 else ''}" for d, n in partes.most_common(4))
    grupos: dict[tuple, list[list[str]]] = {g[0]: g[2] for g in agr.grupos}
    return grupos, descr
