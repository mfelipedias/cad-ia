"""Ferramentas consolidadas (Fase 4, item 7): poucas ferramentas com `operacao` + `dados`, validação pelos
modelos do registro, nomes antigos intactos, definições pequenas e uso no modo agente, no Claude e no MCP."""

from __future__ import annotations

import json

import pytest

from cad_ia import config
from cad_ia.armazenamento import nova_proposta, obter_proposta
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia import execucao
from cad_ia.ia.catalogo import Catalogo, CatalogoConsolidado, separar_ferramentas, tamanho_definicoes
from cad_ia.ia.consolidadas import GRUPOS, FerramentaConsolidada, consolidar, tamanho
from cad_ia.ia.orquestrador import Orquestrador
from cad_ia.ia.pedidos import ler_eventos
from cad_ia.ia.provedores import Sessao
from cad_ia.modelos import Marcacao, NovoPedido

from tests.test_ia import ProvedorRoteirizado

RET_TOMADA = Marcacao(id="m1", tipo="retangulo", pontos=[(0.1, 0.1), (0.7, 0.55)])


@pytest.fixture
def ctx(projeto):
    return Contexto(projeto_id=projeto.id, versao_base=projeto.versao_atual, rascunho=nova_proposta(projeto.id, "t"),
                    extras={"pedido_id": "p", "selecoes": {}, "marcacoes": [RET_TOMADA]})


def test_toda_ferramenta_do_registro_esta_em_exatamente_uma_consolidada():
    reg = carregar_ferramentas()
    cons = consolidar(reg)
    assert set(cons) == {"consultar", "selecao", "editar", "geometria", "desenhar", "eletrica", "script", "ver"}
    vistos = [op for c in cons.values() for op in c.operacoes]
    assert sorted(vistos) == sorted(reg)  # nenhuma de fora, nenhuma repetida
    assert all(op in reg for ops in GRUPOS.values() for op in ops), "nome em GRUPOS que não existe no registro"
    assert {op for op, f in cons["eletrica"].operacoes.items()} == {n for n, f in reg.items() if f.grupo == "eletrica"}


def test_ferramenta_nova_nao_fica_de_fora():
    from tests.test_ia import EntradaVazia, Ferramenta

    reg = {"consultar_nova": Ferramenta("consultar_nova", "x", EntradaVazia, lambda c, e: {}),
           "editar_nova": Ferramenta("editar_nova", "x", EntradaVazia, lambda c, e: {}, edita=True)}
    cons = consolidar(reg)
    assert "consultar_nova" in cons["consultar"].operacoes and "editar_nova" in cons["editar"].operacoes


def test_definicoes_cabem_em_6_mil_caracteres_e_a_lista_antiga_era_bem_maior():
    reg = carregar_ferramentas()
    cons = consolidar(reg)
    antes = tamanho_definicoes(reg.values())
    nucleo = tamanho_definicoes(Catalogo(reg, separar_ferramentas(reg, "mova isso")[0]).ativas())
    depois_sem = tamanho({k: v for k, v in cons.items() if k != "eletrica"})
    depois_todas = tamanho(cons)
    print(f"definições: registro inteiro {antes}, núcleo + meta {nucleo}, consolidadas {depois_sem} (com elétrica {depois_todas})")
    assert depois_sem <= 6000 and depois_todas <= 6700  # Fase 6: +anotar +posicionar_junto (5 245 -> 5 606; 6 165 -> 6 526 com a elétrica); modelos do projeto: 5 694 / 6 614
    assert depois_sem < nucleo / 2 and depois_todas < antes / 5
    # uma linha por operação, com os campos; * = obrigatório
    d = cons["editar"].descricao.splitlines()
    assert any(l.startswith("alterar_atributos(atributos*)") for l in d)
    assert any(l.startswith("mover(") and "dx" in l for l in d)
    assert len([l for l in cons["geometria"].descricao.splitlines() if "(" in l]) == 7 + 1  # 7 operações (com afastar) + a introdução


def test_chamar_equivale_a_ferramenta_antiga(ctx):
    reg = carregar_ferramentas()
    cons = consolidar(reg)
    r1 = cons["consultar"].chamar(ctx, {"operacao": "buscar", "dados": {"bloco": "TOMADA", "limite": 2}})
    r2 = reg["buscar"].chamar(ctx, {"bloco": "TOMADA", "limite": 2})
    assert r1["total"] == r2["total"] == 8 and r1["conjunto"] != r2["conjunto"]  # cada chamada cria o seu conjunto
    # edição: operação normal no rascunho + checagem
    r = cons["editar"].chamar(ctx, {"operacao": "alterar_atributos", "dados": {"selecao": r1["conjunto"], "atributos": {"CIRCUITO": "9"}}})
    assert "checagem" in r and len(ctx.rascunho.operacoes) == 8
    assert {op.op for op in ctx.rascunho.operacoes} == {"modificar"}


def test_argumentos_soltos_e_dados_em_texto_sao_tolerados(ctx):
    cons = consolidar(carregar_ferramentas())
    a = cons["consultar"].chamar(ctx, {"operacao": "buscar", "bloco": "TOMADA"})  # sem 'dados'
    b = cons["consultar"].chamar(ctx, {"operacao": "buscar", "dados": json.dumps({"bloco": "TOMADA"})})
    c = cons["consultar"].chamar(ctx, {"op": "buscar", "dados": {"bloco": "TOMADA"}})
    assert a["total"] == b["total"] == c["total"] == 8


def test_erros_de_validacao_trazem_os_campos_esperados(ctx):
    cons = consolidar(carregar_ferramentas())
    r = execucao.executar_ferramenta(cons["editar"], ctx, {"operacao": "alterar_atributos", "dados": {"selecao": "S1"}})
    assert r.erro and "dados inválidos para alterar_atributos" in r.texto and "atributos*: object" in r.texto and "selecao" in r.texto
    r = execucao.executar_ferramenta(cons["geometria"], ctx, {"operacao": "alinhar", "dados": {"selecao": "S1", "eixo": "z"}})
    assert r.erro and "eixo*" in r.texto
    r = execucao.executar_ferramenta(cons["editar"], ctx, {"operacao": "voar", "dados": {}})
    assert r.erro and "operação 'voar' desconhecida em editar" in r.texto and "apagar" in r.texto
    r = execucao.executar_ferramenta(cons["editar"], ctx, {"dados": {}})
    assert r.erro and "informe 'operacao'" in r.texto
    r = execucao.executar_ferramenta(cons["editar"], ctx, {"operacao": "apagar", "dados": "{nao json"})
    assert r.erro and "objeto JSON" in r.texto
    # erro de ferramenta (não de validação) passa como veio
    r = execucao.executar_ferramenta(cons["editar"], ctx, {"operacao": "apagar", "dados": {"handles": []}})
    assert r.erro and "informe handles" in r.texto


def test_esquema_para_o_modelo_e_enxuto(ctx):
    cons = consolidar(carregar_ferramentas())
    for f in cons.values():
        e = f.schema()
        assert e["required"] == ["operacao"] and set(e["properties"]) == {"operacao", "dados"}
        assert isinstance(f, FerramentaConsolidada) and f.nome == f.nome.lower()


def test_catalogo_consolidado_aceita_nomes_antigos_e_filtra_eletrica():
    reg = carregar_ferramentas()
    c = CatalogoConsolidado(reg, eletrico=False)
    assert [f.nome for f in c.ativas()] == ["consultar", "selecao", "editar", "geometria", "desenhar", "script", "ver"]
    assert c.inativas() == [] and c.meta is None and c.sob_demanda() == []
    assert c.obter("apagar") is reg["apagar"] and c.obter("editar").nome == "editar" and c.obter("nada") is None
    assert "eletrica" in [f.nome for f in CatalogoConsolidado(reg, eletrico=True).ativas()]
    assert c.obter("eletrica") is not None  # chamável mesmo sem estar na lista


def test_claude_sem_stubs_com_as_consolidadas():
    from cad_ia.ia.provedores.claude import montar_ferramentas_sdk, tamanho_definicoes_sdk

    reg = carregar_ferramentas()
    cat = CatalogoConsolidado(reg)
    sessao = Sessao("s", "t", None, cat.ativas(), None, lambda *a: None, catalogo=cat)  # type: ignore[arg-type]
    ferr = montar_ferramentas_sdk(sessao)
    assert [t.name for t in ferr] == [f.nome for f in cat.ativas()]
    assert not any(t.description.startswith("(sob demanda)") for t in ferr)
    assert all(t.input_schema["required"] == ["operacao"] for t in ferr)
    antes_cat = Catalogo(reg, separar_ferramentas(reg, "x")[0], definicoes_no_resultado=True)
    antes = Sessao("s", "t", None, antes_cat.ativas(), None, lambda *a: None, catalogo=antes_cat)  # type: ignore[arg-type]
    n_antes, n_depois = tamanho_definicoes_sdk(montar_ferramentas_sdk(antes)), tamanho_definicoes_sdk(ferr)
    print(f"Claude: definições com stubs {n_antes} -> consolidadas {n_depois}")
    assert n_depois < n_antes / 3


async def test_agente_usa_as_consolidadas_e_o_evento_traz_a_operacao(projeto):
    prov = ProvedorRoteirizado([
        ("ferramenta", "editar", {"operacao": "apagar", "dados": {"selecao": "S1"}}),
        ("ferramenta", "apagar", {"selecao": "S1"}),  # nome antigo continua valendo (e é recusado: já apagado)
        ("texto", "Apaguei a tomada."),
    ])
    orq = Orquestrador(provedores_={"falso": prov})
    p = orq.iniciar(projeto.id, NovoPedido(texto="apague só a tomada", marcacoes=[RET_TOMADA], provedor="falso"))
    final = await orq.aguardar(p.id, timeout=60)
    assert final.status == "concluido", final.erro
    nomes = [f.nome for f in prov.sessao.ferramentas]
    assert nomes == ["consultar", "selecao", "editar", "geometria", "desenhar", "script", "ver"]
    assert not prov.resultados[0].erro, prov.resultados[0].texto
    evs = [e["dados"] for e in ler_eventos(projeto.id, final.id) if e["tipo"] == "ferramenta"]
    assert evs[0]["nome"] == "apagar" and evs[0]["argumentos"] == {"selecao": "S1"}  # operação + dados, como a interface já via
    assert [op.op for op in obter_proposta(final.proposta_id).operacoes] == ["remover"]
    ti = final.uso["tamanho_inicial"]
    assert ti["ferramentas"] <= 6500 and "`operacao`" in prov.sessao.sistema and "usar_ferramentas" not in prov.sessao.sistema
    assert final.uso["modo"] == "agente"


async def test_detalhadas_continua_disponivel(projeto, monkeypatch):
    monkeypatch.setattr(config, "FERRAMENTAS_IA", "detalhadas")
    prov = ProvedorRoteirizado([("texto", "ok")])
    orq = Orquestrador(provedores_={"falso": prov})
    p = orq.iniciar(projeto.id, NovoPedido(texto="olhe", provedor="falso"))
    await orq.aguardar(p.id, timeout=60)
    nomes = [f.nome for f in prov.sessao.ferramentas]
    assert "apagar" in nomes and nomes[-1] == "usar_ferramentas" and "usar_ferramentas" in prov.sessao.sistema
