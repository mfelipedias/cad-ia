"""Ferramentas elétricas da IA (grupo "eletrica"). As contas são feitas aqui, nunca pela IA.

Edições (numerar_circuitos, inserir_quadro_de_cargas) só acrescentam operações em ctx.rascunho.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from cad_ia.eletrica import nbr5410
from cad_ia.eletrica.desenho import desenhar_quadro, numerar_circuitos as _numerar
from cad_ia.eletrica.quadro import quadro_de_cargas as _quadro
from cad_ia.eletrica.quantitativo import quantitativo as _quantitativo
from cad_ia.eletrica.servico import contexto_projeto
from cad_ia.eletrica.verificacoes import verificar
from cad_ia.ferramentas_cad.cad import EntradaAlvos, _alvos
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta

G = "eletrica"


def _ctx(ctx: Contexto):
    try:
        return contexto_projeto(ctx.projeto_id, ctx.versao_base)
    except (LookupError, FileNotFoundError) as e:
        raise ErroFerramenta(f"projeto/versão não encontrado: {e}") from e


def _calc(func, *args, **kw) -> dict:
    try:
        return func(*args, **kw)
    except ValueError as e:
        raise ErroFerramenta(str(e)) from e


# ---------------------------------------------------------------- leitura


class EntradaClassificar(Entrada):
    limite: int = Field(30, ge=1, le=200, description="Máximo de blocos listados por grupo")


@ferramenta("classificar_simbolos", "Classifica os blocos do desenho em símbolos elétricos (TUG, TUE, interruptor, "
            "ponto de luz, quadro...) pelo catálogo; devolve contagem, confiança e os não classificados.", grupo=G)
def classificar_simbolos(ctx: Contexto, entrada: EntradaClassificar) -> dict:
    analise, *_ = _ctx(ctx)
    cl = analise.classificacao
    return {
        "resumo": cl.resumo(),
        "classificados": [{"bloco": g["bloco"], "categoria": g["categoria"], "qtd": g["quantidade"],
                           "confianca": g["confianca"], "motivo": g["motivo"]} for g in cl.classificados[: entrada.limite]],
        "nao_classificados": [{"bloco": g["bloco"], "qtd": g["quantidade"], "camadas": g["camadas"][:3]}
                              for g in cl.nao_classificados[: entrada.limite]],
        "avisos": analise.avisos,
    }


class EntradaQuantitativo(Entrada):
    incluir_fiacao: bool = Field(False, description="Inclui estimativa grosseira de cabos por seção")


@ferramenta("quantitativo", "Quantitativo elétrico: símbolos por categoria/bloco/camada e metragem de eletroduto "
            "por camada e bitola (em metros).", grupo=G)
def quantitativo(ctx: Contexto, entrada: EntradaQuantitativo) -> dict:
    analise, ajustes, *_ = _ctx(ctx)
    q = _quantitativo(analise, ajustes, entrada.incluir_fiacao)
    r = {
        "unidades": q["unidades"],
        "por_categoria": {c["categoria"]: c["quantidade"] for c in q["por_categoria"]},
        "eletrodutos": [{"camada": d["camada"], "bitola": d["bitola"], "m": d["comprimento_m"]} for d in q["eletrodutos"]],
        "eletroduto_total_m": q["eletroduto_total_m"],
        "avisos": q["avisos"],
    }
    if entrada.incluir_fiacao:
        r["fiacao_por_secao_m"] = q["fiacao_estimada"]["por_secao_m"]
    return r


class EntradaQuadro(Entrada):
    quadro: str | None = Field(None, description="Nome do quadro; vazio = todos")


@ferramenta("quadro_de_cargas", "Quadro de cargas por circuito: potência (VA/W), tensão, fases, corrente, disjuntor e "
            "seção sugeridos (NBR 5410), balanceamento de fases e totais.", grupo=G)
def quadro_de_cargas(ctx: Contexto, entrada: EntradaQuadro) -> dict:
    analise, ajustes, *_ = _ctx(ctx)
    qc = _quadro(analise, ajustes, entrada.quadro)
    quadros = []
    for q in qc["quadros"]:
        quadros.append({
            "quadro": q["quadro"],
            "colunas": ["circ", "tipo", "pts", "VA", "W", "V", "fases", "Ib", "disj", "mm2", "L_m", "dV%"],
            "circuitos": [[c["circuito"], c["tipo"], c["pontos"], c["potencia_va"], c["potencia_w"], c["tensao_v"],
                           "+".join(c["fases"]), c["corrente_a"], c["disjuntor_a"], c["secao_mm2"], c["comprimento_m"],
                           c["queda_tensao_pct"]] for c in q["circuitos"]],
            "msgs_circuitos": {c["circuito"]: c["mensagens"] for c in q["circuitos"] if c["mensagens"]},
            "totais": q["totais"],
            "mensagens": q["mensagens"],
        })
    return {"quadros": quadros, "sem_circuito": qc["sem_circuito"]["quantidade"], "mensagens": qc["mensagens"]}


class EntradaVerificar(Entrada):
    incluir_ok: bool = Field(False, description="Inclui também os itens aprovados")


@ferramenta("verificar_nbr5410", "Verifica o projeto pela NBR 5410 (seção mínima, coordenação, queda de tensão, "
            "circuitos independentes, separação iluminação/tomadas, previsão mínima por cômodo).", grupo=G)
def verificar_nbr5410(ctx: Contexto, entrada: EntradaVerificar) -> dict:
    analise, ajustes, *_ = _ctx(ctx)
    v = verificar(analise, ajustes)
    itens = [i for i in v["itens"] if entrada.incluir_ok or i["status"] != "ok"]
    compacto = [{k: i[k] for k in ("status", "titulo", "detalhe", "norma", "handles", "conferir") if k in i and i[k]}
                for i in itens]
    for c in compacto:
        if "handles" in c:
            c["handles"] = c["handles"][:5]
    r = {"resumo": v["resumo"], "itens": compacto[:25]}
    if len(compacto) > 25:
        r["itens_omitidos"] = len(compacto) - 25  # os problemas (não "ok") vêm primeiro
    return r


# ---------------------------------------------------------------- calculadoras


class EntradaQueda(Entrada):
    corrente_a: float | None = Field(None, gt=0, description="ou potencia_va")
    potencia_va: float | None = Field(None, gt=0)
    tensao_v: float = Field(..., gt=0, description="Tensão do circuito: F-N no mono, F-F no bi e no tri")
    comprimento_m: float = Field(..., ge=0)
    secao_mm2: float = Field(..., description="1,5 a 120")
    esquema: Literal["mono", "bi", "tri"] = Field("mono", description="mono = F+N; bi = F+F; tri = 3F")
    fator_potencia: float = Field(1.0, gt=0, le=1)
    classe_condutor: Literal[2, 5] = 5
    trecho: Literal["terminal", "total"] = "terminal"
    origem: Literal["entrega_bt", "transformador_proprio", "transformador_distribuidora", "gerador"] = "entrega_bt"

    @model_validator(mode="after")
    def _corrente(self):
        if self.corrente_a is None and self.potencia_va is None:
            raise ValueError("informe corrente_a ou potencia_va")
        return self

    def ib(self) -> float:
        return self.corrente_a or nbr5410.corrente_projeto(self.potencia_va, self.tensao_v, self.esquema)


def calcular_queda(entrada: EntradaQueda) -> dict:
    ib = entrada.ib()
    r = _calc(nbr5410.queda_tensao, ib, entrada.comprimento_m, entrada.secao_mm2, entrada.tensao_v, entrada.esquema,
              entrada.fator_potencia, entrada.classe_condutor, trecho=entrada.trecho, origem=entrada.origem)
    return {"corrente_a": round(ib, 2), **r}


@ferramenta("calcular_queda_tensao", "Queda de tensão de um trecho (NBR 5410 6.2.7): % e status frente ao limite.", grupo=G)
def calcular_queda_tensao(ctx: Contexto, entrada: EntradaQueda) -> dict:
    return calcular_queda(entrada)


class EntradaDimensionar(Entrada):
    corrente_a: float | None = Field(None, gt=0)
    potencia_va: float | None = Field(None, gt=0)
    tensao_v: float | None = Field(None, gt=0, description="Tensão do circuito (obrigatória com potencia_va ou comprimento)")
    tipo_circuito: Literal["iluminacao", "tug", "tue", "misto", "forca"] = "tug"
    esquema: Literal["mono", "bi", "tri"] = "mono"
    metodo: Literal["A1", "A2", "B1", "B2", "C", "D"] = "B1"
    temperatura_c: float | None = Field(None, description="Ambiente (padrão 30 °C) ou solo no método D (padrão 20 °C)")
    circuitos_agrupados: int = Field(1, ge=1)
    comprimento_m: float | None = Field(None, ge=0)
    fator_potencia: float = Field(1.0, gt=0, le=1)
    classe_condutor: Literal[2, 5] = 5

    @model_validator(mode="after")
    def _corrente(self):
        if self.corrente_a is None and (self.potencia_va is None or self.tensao_v is None):
            raise ValueError("informe corrente_a ou potencia_va + tensao_v")
        return self


def calcular_dimensionamento(entrada: EntradaDimensionar) -> dict:
    ib = entrada.corrente_a or nbr5410.corrente_projeto(entrada.potencia_va, entrada.tensao_v, entrada.esquema)
    return _calc(nbr5410.dimensionar_condutor, ib, entrada.tipo_circuito, entrada.metodo, entrada.esquema,
                 entrada.temperatura_c, entrada.circuitos_agrupados, entrada.comprimento_m, entrada.tensao_v,
                 entrada.fator_potencia, entrada.classe_condutor)


@ferramenta("dimensionar_condutor", "Disjuntor e seção do condutor pela NBR 5410 (Tabelas 36/40/42/47, 5.3.4.1 e "
            "queda de tensão se houver comprimento).", grupo=G)
def dimensionar_condutor(ctx: Contexto, entrada: EntradaDimensionar) -> dict:
    r = calcular_dimensionamento(entrada)
    return {k: v for k, v in r.items() if k not in ("i_tabela_a",)}


class Condutor(Entrada):
    secao_mm2: float
    quantidade: int = Field(1, ge=1)
    diametro_externo_mm: float | None = Field(None, gt=0, description="padrão: cabo flexível 750 V")


class EntradaOcupacao(Entrada):
    condutores: list[Condutor] = Field(..., min_length=1)
    dn: int | None = Field(None, description="DN do eletroduto rígido de PVC (16, 20, 25, 32, 40, 50, 60, 75, 85)")
    diametro_interno_mm: float | None = Field(None, gt=0, description="prioridade sobre dn")


def calcular_ocupacao(entrada: EntradaOcupacao) -> dict:
    return _calc(nbr5410.ocupacao_eletroduto, [c.model_dump() for c in entrada.condutores],
                 entrada.diametro_interno_mm, entrada.dn)


@ferramenta("ocupacao_eletroduto", "Taxa de ocupação de eletroduto (NBR 5410 6.2.11.1.6: 53/31/40%) e menor DN que atende.",
            grupo=G)
def ocupacao_eletroduto(ctx: Contexto, entrada: EntradaOcupacao) -> dict:
    return calcular_ocupacao(entrada)


# ---------------------------------------------------------------- edição (entram na proposta)


class Atribuicao(Entrada):
    handles: list[str] = Field(default_factory=list, description="até 50; acima disso use selecao")
    selecao: str | None = Field(None, description="conjunto (S1...) dos símbolos deste circuito")
    circuito: str = Field(..., min_length=1, max_length=12)


class EntradaNumerar(Entrada):
    atribuicoes: list[Atribuicao] = Field(default_factory=list, description="Define o circuito destes símbolos")
    renumerar: dict[str, str] = Field(default_factory=dict, description="Troca números de circuito {antigo: novo}")
    gravar_em_atributos: bool = Field(False, description="Copia para o atributo CIRCUITO o número achado em texto próximo")
    tag: str | None = Field(None, description="padrão: a de circuito do bloco")
    criar_texto_se_sem_atributo: bool = True


@ferramenta("numerar_circuitos", "Propõe a numeração de circuitos dos símbolos (atributo do bloco ou texto ao lado); "
            "também renumera circuitos.", edita=True, grupo=G)
def numerar_circuitos(ctx: Contexto, entrada: EntradaNumerar) -> dict:
    if not (entrada.atribuicoes or entrada.renumerar or entrada.gravar_em_atributos):
        raise ErroFerramenta("informe atribuicoes, renumerar ou gravar_em_atributos")
    analise, *_ = _ctx(ctx)
    textos = {t.handle: t for t in analise.textos}
    atribs = [(_alvos(ctx, EntradaAlvos(handles=a.handles, selecao=a.selecao)), a.circuito) for a in entrada.atribuicoes]
    r = _numerar(analise, textos, atribs, entrada.renumerar,
                 entrada.gravar_em_atributos, entrada.tag, entrada.criar_texto_se_sem_atributo)
    ctx.rascunho.operacoes.extend(r["operacoes"])
    return {"operacoes_adicionadas": len(r["operacoes"]), "alterados": len(r["alterados"]),
            "exemplos": r["alterados"][:15], "avisos": r["avisos"][:15]}


class EntradaInserirQuadro(Entrada):
    ponto: tuple[float, float] = Field(..., description="canto superior esquerdo")
    quadro: str | None = Field(None, description="padrão: o primeiro")
    altura_texto: float | None = Field(None, gt=0, description="padrão: 2,5 mm no papel a 1:50")
    camada: str | None = Field(None, description="Padrão: ELE-QUADRO-CARGAS")


@ferramenta("inserir_quadro_de_cargas", "Propõe desenhar a tabela do quadro de cargas (linhas e textos) a partir de um "
            "ponto, na escala do desenho.", edita=True, grupo=G)
def inserir_quadro_de_cargas(ctx: Contexto, entrada: EntradaInserirQuadro) -> dict:
    analise, ajustes, *_ = _ctx(ctx)
    qc = _quadro(analise, ajustes, entrada.quadro)
    if not qc["quadros"]:
        raise ErroFerramenta("nenhum circuito encontrado" + (f" no quadro {entrada.quadro}" if entrada.quadro else ""))
    r = desenhar_quadro(analise, qc["quadros"][0], entrada.ponto, entrada.camada, entrada.altura_texto)
    ctx.rascunho.operacoes.extend(r["operacoes"])
    return {"operacoes_adicionadas": len(r["operacoes"]), "quadro": qc["quadros"][0]["quadro"],
            "caixa": r["caixa"].model_dump(), "linhas": r["linhas"], "altura_texto": round(r["altura_texto"], 4),
            "avisos": qc["mensagens"][:5]}
