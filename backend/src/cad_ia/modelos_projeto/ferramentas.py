"""Ferramentas da IA sobre os modelos do projeto (grupo "cad"). Edições só acrescentam ao rascunho."""

from __future__ import annotations

from pydantic import Field

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import contar_novos
from cad_ia.ferramentas_cad.cad import EntradaEdicao, Ponto, _doc, _validar_e_acrescentar
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos_projeto import programa as PG
from cad_ia.modelos_projeto import servico as V
from cad_ia.modelos_projeto import uso as U
from cad_ia.modelos_projeto.esquema import ModeloPercurso, ModeloSimbolo

G = "cad"


def _c(ctx: Contexto) -> V.Ctx:
    try:
        return V.Ctx(ctx.projeto_id, ctx.versao_base)
    except arm.ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None


def _modelo(c: V.Ctx, ref: str, classe):
    try:
        m = V.achar_modelo(c, ref)
    except LookupError as e:
        raise ErroFerramenta(str(e)) from None
    if not isinstance(m, classe):
        raise ErroFerramenta(f"'{m.nome}' é um modelo de {'percurso' if isinstance(m, ModeloPercurso) else 'símbolo'}; "
                             f"use {'desenhar_percurso' if isinstance(m, ModeloPercurso) else 'inserir_modelo'}")
    return m


def _centro(doc, h: str) -> list[float]:
    cx = doc.caixa_de(h)
    if cx is None:
        raise ErroFerramenta(f"a entidade {h} não existe ou não tem posição")
    return [(cx[0] + cx[2]) / 2, (cx[1] + cx[3]) / 2]


def _resumo(m) -> dict:
    d = {"id": m.id, "nome": m.nome, "tipo": m.tipo, "origem": m.origem, "ocorrencias": m.ocorrencias}
    if m.origem_modelo == "programa":
        d["origem_modelo"] = "programa"
    if m.descricao:
        d["descricao"] = m.descricao
    if m.situacao != "ok":
        d["situacao"] = m.situacao
    if m.ativo:
        d["ativo"] = True
    if isinstance(m, ModeloSimbolo):
        d.update(bloco=m.bloco, camada=m.camada,
                 atributos={t: (a.exemplo if a.formato != "vazio" else "") + f" [{a.formato}]" for t, a in m.atributos.items()})
    else:
        d.update(camada=m.camada, largura=m.largura, variantes=m.variantes, tampa=m.tampa)
        if m.anotacao:
            d["anotacao"] = m.anotacao.exemplo
    return d


class EntradaVazia(Entrada):
    pass


@ferramenta("listar_modelos", "Lista os modelos do projeto (símbolos e percursos que o usuário confirmou: tomada, "
            "eletrocalha...), os da biblioteca do programa e as sugestões pendentes. Use o nome ou o id em inserir_modelo/desenhar_percurso.", grupo=G)
def listar_modelos(ctx: Contexto, entrada: EntradaVazia) -> dict:
    c = _c(ctx)
    est = V.estado(ctx.projeto_id, ctx.versao_base)
    return {"modelos": [_resumo(m) for m in est["modelos"] if m.origem_modelo == "projeto"],
            "modelos_programa": [{"id": m.id, "nome": m.nome, "tipo": m.tipo, **({"ativo": True} if m.ativo else {})}
                                 for m in est["modelos"] if m.origem_modelo == "programa"],
            "sugestoes_pendentes": [{"id": m.id, "nome": m.nome, "tipo": m.tipo, "ocorrencias": m.ocorrencias}
                                    for m in est["sugestoes"]][:30],
            "ativos": c.arquivo.ativos}


class EntradaInserirModelo(EntradaEdicao):
    modelo: str = Field(description="Nome, id ou tipo (usa o ativo do tipo) do modelo de símbolo")
    ponto: Ponto | None = None
    pontos: list[Ponto] = Field(default_factory=list, description="Vários pontos: um símbolo em cada")
    junto_a: str | None = Field(None, description="Handle de uma entidade: insere ao lado dela (use dx/dy para ajustar)")
    dx: float = 0.0
    dy: float = 0.0
    atributos: dict[str, str] = Field(default_factory=dict, description="TAG: valor (ajustado ao formato do modelo)")
    rotacao: float | None = Field(None, description="Padrão: a do modelo")
    camada: str | None = Field(None, description="Padrão: a do modelo")


@ferramenta("inserir_modelo", "Insere um símbolo igual ao modelo do projeto (mesmo bloco, camada, escala, rotação e "
            "atributos no formato do modelo).", edita=True, grupo=G)
def inserir_modelo(ctx: Contexto, entrada: EntradaInserirModelo) -> dict:
    c = _c(ctx)
    m = _modelo(c, entrada.modelo, ModeloSimbolo)
    pts = [list(p) for p in entrada.pontos] + ([list(entrada.ponto)] if entrada.ponto else [])
    if entrada.junto_a:
        cx = c.doc.caixa_de(entrada.junto_a)
        if cx is None:
            raise ErroFerramenta(f"junto_a: entidade {entrada.junto_a} não encontrada")
        folga = max(cx[2] - cx[0], c.doc.altura_texto_tipica() * 2) * 0.75
        pts.append([cx[2] + folga + entrada.dx, (cx[1] + cx[3]) / 2 + entrada.dy])
    if not pts:
        raise ErroFerramenta("informe ponto, pontos ou junto_a")
    try:
        ops, avisos, sem_valor = U.inserir_ops(c.doc, m, pts, entrada.atributos, entrada.rotacao, entrada.camada)
    except U.ErroUso as e:
        raise ErroFerramenta(str(e)) from None
    n_ins = len(ops)
    imp = PG.op_importar(c.doc, [m], c.fator)
    if imp is not None:
        ops = PG.sem_repetir([imp, *ops], ctx.rascunho.operacoes)
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = f"{n_ins}x {m.nome} (bloco {m.bloco}) na camada {entrada.camada or m.camada}"
    if avisos or m.avisos:
        r["avisos_modelo"] = avisos + m.avisos
    if sem_valor:
        r["atributos_sem_valor"] = sem_valor
    return r


class EntradaPercurso(EntradaEdicao):
    modelo: str = Field(description="Nome, id ou tipo do modelo de percurso (eletroduto, eletrocalha...)")
    pontos: list[Ponto] = Field(default_factory=list, description="Vértices do eixo, em ordem")
    de: str | None = Field(None, description="Handle de um símbolo: o percurso começa no centro dele")
    para: str | None = Field(None, description="Handle de um símbolo: o percurso termina no centro dele")
    largura: float | None = Field(None, description="Largura (unidades do desenho); padrão: a do modelo")
    variante: str | None = Field(None, description="Nome de uma variante do modelo (ex.: 'Eletrocalha 200')")
    tampa: bool | None = Field(None, description="Fecha as pontas com tampa reta; padrão: o do modelo")
    texto: str | None = Field(None, description="Anotação ao longo do trecho (ex.: '#2,5')")


@ferramenta("desenhar_percurso", "Desenha um percurso (eletroduto, eletrocalha, perfilado...) pelo eixo dado, "
            "seguindo o modelo do projeto: bordas paralelas na largura pedida, cantos concordados, tampa e anotação.",
            edita=True, grupo=G)
def desenhar_percurso(ctx: Contexto, entrada: EntradaPercurso) -> dict:
    c = _c(ctx)
    m = _modelo(c, entrada.modelo, ModeloPercurso)
    pts = [list(p) for p in entrada.pontos]
    if entrada.de:
        pts.insert(0, _centro(c.doc, entrada.de))
    if entrada.para:
        pts.append(_centro(c.doc, entrada.para))
    try:
        ops, _ = U.percurso_ops(c.doc, m, pts, entrada.largura, entrada.variante, entrada.tampa, entrada.texto,
                                contar_novos(ctx.rascunho.operacoes))
    except U.ErroUso as e:
        raise ErroFerramenta(str(e)) from None
    imp = PG.op_importar(c.doc, [m], c.fator)
    if imp is not None:
        ops = PG.sem_repetir([imp, *ops], ctx.rascunho.operacoes)
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = f"{m.nome} com {len(pts)} pontos"
    if m.avisos:
        r["avisos_modelo"] = m.avisos
    return r


@ferramenta("conferir_legenda", "Confere a legenda do desenho com os modelos e com o que o desenho usa: itens sem "
            "modelo, modelos sem uso, itens da legenda não usados e itens usados que a legenda não mostra.", grupo=G)
def conferir_legenda(ctx: Contexto, entrada: EntradaVazia) -> dict:
    c = _c(ctx)
    from cad_ia.modelos_projeto import legenda as L

    return L.conferir(c.doc, V.usaveis(c), c.indice, c.catalogo, c.ajustes)


class EntradaGerarLegenda(EntradaEdicao):
    ponto: Ponto = Field(description="Canto superior esquerdo da legenda")
    titulo: str = "LEGENDA"
    incluir_sugeridos: bool = False


@ferramenta("gerar_legenda", "Gera a legenda (título, um símbolo/linha por modelo com nome e descrição, moldura) no "
            "ponto dado, como proposta para o usuário aceitar.", edita=True, grupo=G)
def gerar_legenda(ctx: Contexto, entrada: EntradaGerarLegenda) -> dict:
    c = _c(ctx)
    try:
        ops, avisos = V.operacoes_legenda(c, entrada.ponto, None, entrada.incluir_sugeridos, entrada.titulo,
                                          contar_novos(ctx.rascunho.operacoes))
    except arm.ErroEntrada as e:
        raise ErroFerramenta(str(e)) from None
    ops = PG.sem_repetir(ops, ctx.rascunho.operacoes)
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = "legenda gerada"
    if avisos:
        r["avisos_modelo"] = avisos
    return r


class EntradaTrocar(EntradaEdicao):
    modelo: str = Field(description="Modelo do projeto (nome ou id)")
    programa: str = Field(description="Modelo do programa (id prog:... ou nome)")
    camada: str = Field("manter", description="manter | sugerida")
    handles: list[str] = Field(default_factory=list, description="Só estas (vazio = todas)")
    area: list[float] | None = Field(None, description="[x0,y0,x1,y1]")


@ferramenta("trocar_modelo", "Troca as ocorrências de um modelo do projeto pelo do programa (mesmo tipo), "
            "mantendo posição, rotação e atributos. Só a pedido do usuário. Percurso: só simples.", edita=True, grupo=G)
def trocar_modelo(ctx: Contexto, entrada: EntradaTrocar) -> dict:
    from cad_ia.modelos_projeto import troca as TR

    c = _c(ctx)
    try:
        velho = V.achar_modelo(c, entrada.modelo, permitir_sugerido=False)
        novo = V.achar_modelo(c, entrada.programa, permitir_sugerido=False)
    except LookupError as e:
        raise ErroFerramenta(str(e)) from None
    if velho.origem_modelo != "projeto" or novo.origem_modelo != "programa":
        raise ErroFerramenta("informe um modelo do projeto em 'modelo' e um modelo do programa em 'programa'")
    try:
        ops, avisos = TR.operacoes_troca(c, velho.id, novo.id, entrada.handles or None, entrada.area, entrada.camada)
    except arm.ErroArmazenamento as e:
        raise ErroFerramenta(str(e)) from None
    r = _validar_e_acrescentar(ctx, ops)
    r["feito"] = f"troca de '{velho.nome}' por '{novo.nome}'"
    r["avisos_modelo"] = avisos
    return r
