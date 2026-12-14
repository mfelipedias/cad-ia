"""Economia de chamadas/tokens: pré-seleção das marcações, atalho "apague isso" sem IA, catálogo
com núcleo + usar_ferramentas e listas de ferramentas por provedor. Sem modelo de IA."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia.catalogo import NOME_META, NUCLEO, Catalogo, separar_ferramentas, tamanho_definicoes
from cad_ia.ia.contexto import descrever_preselecoes, preselecionar
from cad_ia.ia.orquestrador import Orquestrador, e_comando_apagar
from cad_ia.ia.provedores import Sessao
from cad_ia.modelos import Marcacao, NovoPedido, Proposta

from tests.test_ia import ProvedorRoteirizado

# planta do conftest (metros): cômodo 0 em (0,0)-(4,3) com TOMADA em (0.3,0.3) e (3.7,0.3)
RET_TOMADA = Marcacao(id="m1", tipo="retangulo", pontos=[(0.1, 0.1), (0.7, 0.55)])
CIRC_TOMADA = Marcacao(id="m2", tipo="circulo", pontos=[(3.7, 0.3), (3.95, 0.3)])


# ---------------------------------------------------------------- comando de apagar


@pytest.mark.parametrize(
    "texto",
    ["apague", "Apague isso!", "apagar isso", "delete", "exclua tudo aqui", "remova isto", "por favor, apague tudo",
     "apaga esses itens", "Excluir o que está marcado", "tire isso aqui", "delete this"],
)
def test_comando_apagar_reconhece(texto):
    assert e_comando_apagar(texto)


@pytest.mark.parametrize(
    "texto",
    ["apague só os textos", "apague tudo menos a parede", "apague a marcação", "apague e redesenhe",
     "apague as tomadas", "apague isso e mova aquilo", "não apague isso", "apague isso?? não, mova", "mova isso",
     "", "apague a parede"],
)
def test_comando_apagar_rejeita_qualificadores(texto):
    assert not e_comando_apagar(texto)


# ---------------------------------------------------------------- pré-seleção


def test_preselecao_janela_item_e_texto(projeto):
    from cad_ia.documento import abrir_documento

    doc = abrir_documento(projeto.id)
    seta = Marcacao(id="m3", tipo="seta", pontos=[(3.7, 0.3), (3.7, 2.0)])
    nota = Marcacao(id="m4", tipo="texto", pontos=[(1, 1)], texto="aqui")
    pre = preselecionar(doc, [RET_TOMADA, CIRC_TOMADA, seta, nota])
    assert [(p.indice, p.sid, p.modo) for p in pre] == [(1, "S1", "janela"), (2, "S2", "item"), (3, "S3", "item")]
    for p in pre:
        tipos = {doc.entidade_dxf(h).dxftype() for h in p.handles}
        assert tipos == {"INSERT"} and all(doc.entidade_dxf(h).dxf.name == "TOMADA" for h in p.handles), p
    assert pre[0].tocando >= 1  # a parede e o eletroduto cruzam a borda e ficam fora
    texto = descrever_preselecoes(doc, pre)
    assert "M1 (retângulo) → S1: 1 entidade(s) inteiras dentro (INSERT 1; camadas TOMADAS 1)" in texto
    assert "M3 (seta) → S3: 1 entidade(s) o item apontado" in texto and "TOMADA [TOMADAS]" in texto


def test_preselecao_nucleo_falso_nao_quebra():
    assert preselecionar(object(), [RET_TOMADA]) == []


# ---------------------------------------------------------------- orquestrador com núcleo real


async def test_atalho_apague_isso_sem_chamar_a_ia(projeto):
    from cad_ia.armazenamento import obter_proposta
    from cad_ia.ia.pedidos import ler_eventos

    # provedor indisponível e roteiro que falharia: prova que o atalho não passa pela IA
    prov = ProvedorRoteirizado([("erro", "não devia chamar a IA")], disponivel=False)
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="apague isso", marcacoes=[RET_TOMADA, CIRC_TOMADA], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert prov.sessao is None
    assert {k: final.uso[k] for k in ("entrada", "saida", "chamadas_modelo", "atalho")} == {
        "entrada": 0, "saida": 0, "chamadas_modelo": 0, "atalho": "apagar"}
    assert final.resposta.startswith("Proposta: apagar 2 TOMADA") and final.uso["nivel"] == 0
    p = obter_proposta(final.proposta_id)
    assert p.status == "pendente" and [op.op for op in p.operacoes] == ["remover", "remover"]
    assert len(p.previa.removidas) == 2
    evs = ler_eventos(projeto.id, pedido.id)
    assert [e["dados"]["nome"] for e in evs if e["tipo"] == "ferramenta"] == ["cad.sel", "cad.sel", "cad.apagar"]
    assert "Resolvido sem IA" in [e["dados"]["texto"] for e in evs if e["tipo"] == "status"]


async def test_qualificador_vai_para_a_ia_com_selecao_pronta(projeto):
    """"apague só a tomada" não é atalho: vai para a IA, que usa S1 direto (1 chamada de edição)."""
    from cad_ia.armazenamento import obter_proposta

    prov = ProvedorRoteirizado(
        [
            ("ferramenta", "apagar", {"selecao": "S1"}),
            ("ferramenta", "selecionar", {"marcacao": "M1", "modo": "cruzando"}),
            ("texto", "Apaguei a tomada marcada."),
        ]
    )
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="apague só a tomada", marcacoes=[RET_TOMADA], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert prov.sessao is not None
    assert "## Seleções prontas" in prov.sessao.texto_inicial and "M1 (retângulo) → S1" in prov.sessao.texto_inicial
    assert not prov.resultados[0].erro, prov.resultados[0].texto
    assert json.loads(prov.resultados[1].texto)["selecao"] == "S2"  # a numeração continua
    p = obter_proposta(final.proposta_id)
    assert [op.op for op in p.operacoes] == ["remover"]
    # ferramentas consolidadas (Fase 4): sem meta nem sob demanda; as elétricas só quando o pedido é de conta
    nomes = [f.nome for f in prov.sessao.ferramentas]
    assert nomes == ["consultar", "selecao", "editar", "geometria", "desenhar", "script", "ver"]
    assert prov.sessao.catalogo.obter("quantitativo") is not None and prov.sessao.catalogo.meta is None


async def test_atalho_sem_selecao_vai_para_a_ia(projeto):
    vazio = Marcacao(id="m1", tipo="retangulo", pontos=[(1.5, 1.6), (1.6, 1.7)])  # nada inteiro dentro
    prov = ProvedorRoteirizado([("texto", "Não há nada inteiro dentro da marcação. Quer apagar a parede?")])
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="apague isso", marcacoes=[vazio], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido" and prov.sessao is not None and final.proposta_id is None


# ---------------------------------------------------------------- catálogo


def _ctx():
    return Contexto("p", 1, Proposta(id="x", projeto_id="p", versao_base=1, criada_em="2026-12-13T00:00:00Z"))


def test_catalogo_nucleo_e_carga_sob_demanda():
    todas = carregar_ferramentas()
    ativas, sob = separar_ferramentas(todas, "mova isso 30 cm")
    assert set(ativas) <= set(NUCLEO) and "executar_script" in ativas and "quantitativo" in sob
    cat = Catalogo(todas, ativas)
    antes = [f.nome for f in cat.ativas()]
    assert antes[-1] == NOME_META
    assert tamanho_definicoes(cat.ativas()) < 0.7 * tamanho_definicoes(todas.values())
    r = cat.meta.chamar(_ctx(), {"nomes": ["desenhar_circulo", "apagar", "nao_existe"]})
    assert r["carregadas"] == ["desenhar_circulo"] and r["ja_ativas"] == ["apagar"] and r["desconhecidas"] == ["nao_existe"]
    depois = [f.nome for f in cat.ativas()]
    assert depois[: len(antes) - 1] == antes[:-1]  # o começo não muda (cache de prompt)
    assert depois[-2:] == ["desenhar_circulo", NOME_META]
    r = cat.meta.chamar(_ctx(), {"grupo": "eletrica"})
    assert "quantitativo" in r["carregadas"] and "definicoes" not in r
    with pytest.raises(ErroFerramenta):
        cat.meta.chamar(_ctx(), {"nomes": ["nao_existe"]})
    with pytest.raises(ErroFerramenta):
        cat.meta.chamar(_ctx(), {"grupo": "xyz"})


def test_catalogo_eletrico_ativa_as_eletricas():
    todas = carregar_ferramentas()
    ativas, _ = separar_ferramentas(todas, "calcule a queda de tensão do circuito 3")
    assert "calcular_queda_tensao" in ativas


def test_catalogo_lista_fixa_devolve_definicoes():
    todas = carregar_ferramentas()
    cat = Catalogo(todas, separar_ferramentas(todas, "x")[0], definicoes_no_resultado=True)
    r = cat.meta.chamar(_ctx(), {"nomes": ["desenhar_arco"]})
    d = r["definicoes"]["desenhar_arco"]
    assert d["descricao"] and "centro" in d["parametros"]["properties"]


# ---------------------------------------------------------------- provedores


def test_claude_stubs_para_sob_demanda():
    from cad_ia.ia.provedores.claude import montar_ferramentas_sdk

    todas = carregar_ferramentas()
    cat = Catalogo(todas, separar_ferramentas(todas, "x")[0], definicoes_no_resultado=True)
    sessao = Sessao("s", "t", None, cat.ativas(), None, lambda *a: None, catalogo=cat)  # type: ignore[arg-type]
    ferr = {t.name: t for t in montar_ferramentas_sdk(sessao)}
    assert set(ferr) == set(todas) | {NOME_META}
    esq = ferr["desenhar_arco"].input_schema
    assert esq != {"type": "object", "additionalProperties": True} and esq["properties"] and "required" in esq
    assert ferr["desenhar_arco"].description.startswith("(sob demanda)")
    assert ferr["apagar"].input_schema != {"type": "object", "additionalProperties": True}


async def test_local_manda_a_lista_nova_depois_de_usar_ferramentas(monkeypatch):
    """O provedor local refaz `tools` a cada chamada; as carregadas entram no fim."""
    import openai

    from cad_ia import config
    from cad_ia.ia import execucao
    from cad_ia.ia.provedores.base import Disponibilidade
    from cad_ia.ia.provedores.local import ProvedorLocal

    todas = carregar_ferramentas()
    cat = Catalogo(todas, separar_ferramentas(todas, "x")[0])
    listas: list[list[str]] = []

    def resposta(tool_calls=None, texto=None):
        msg = SimpleNamespace(content=texto, tool_calls=tool_calls, model_extra={})
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=5),
            model_extra={"timings": {"cache_n": 80}},
        )

    chamada = SimpleNamespace(
        id="c1", function=SimpleNamespace(name=NOME_META, arguments=json.dumps({"nomes": ["desenhar_arco"]}))
    )
    roteiro = [resposta([chamada]), resposta(texto="pronto")]

    class Completions:
        async def create(self, **kw):
            listas.append([t["function"]["name"] for t in kw["tools"]])
            return roteiro.pop(0)

    class ClienteFalso:
        def __init__(self, **kw):
            self.chat = SimpleNamespace(completions=Completions())

        async def close(self):
            pass

    monkeypatch.setattr(openai, "AsyncOpenAI", ClienteFalso)
    prov = ProvedorLocal()

    async def estado(forcar=False):
        return Disponibilidade(True, "ok"), config.LOCAL_MODELO

    monkeypatch.setattr(prov, "_estado", estado)

    async def executar(nome, args):
        return execucao.executar_ferramenta(cat.obter(nome), _ctx(), args)

    uso: dict = {}
    sessao = Sessao("s", "t", None, cat.ativas(), executar, lambda *a: None, extras={"uso": uso}, catalogo=cat)
    assert await prov.executar(sessao) == "pronto"
    assert "desenhar_arco" not in listas[0]
    assert listas[1][: len(listas[0]) - 1] == listas[0][:-1] and listas[1][-2:] == ["desenhar_arco", NOME_META]
    assert {k: uso[k] for k in ("entrada", "saida", "chamadas_modelo", "entrada_cache")} == {
        "entrada": 200, "saida": 10, "chamadas_modelo": 2, "entrada_cache": 160}
    assert len(uso["por_ida"]) == 2 and uso["por_ida"][0] == {"entrada": 100, "saida": 5, "cache": 80}
