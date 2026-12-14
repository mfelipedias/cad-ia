"""Modelos do projeto ligados à IA: ficha do projeto, API `cad` (inserir, percurso, modelos, legenda), Nível 0 de
legenda e agente/MCP. Sem modelo real (a medição com Qwen/Haiku está em `tests/test_ia_real_validacao.py`)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cad_ia.armazenamento import nova_proposta
from cad_ia.ferramentas_cad.registro import Contexto, carregar_ferramentas
from cad_ia.ia import consolidadas, contexto
from cad_ia.ia.comandos import reconhecer_legenda
from cad_ia.modelos import Marcacao
from cad_ia.modelos_projeto import servico as V
from cad_ia.script import api_cad
from cad_ia.script.sandbox import executar_plano

RET_TOMADA = Marcacao(id="m1", tipo="retangulo", pontos=[(0.1, 0.1), (0.7, 0.55)])


@pytest.fixture
def api(projeto):
    prop = nova_proposta(projeto.id, descricao="t")
    ctx = Contexto(projeto_id=projeto.id, versao_base=projeto.versao_atual, rascunho=prop,
                   extras={"pedido_id": "p", "selecoes": {}, "marcacoes": [RET_TOMADA]})
    return api_cad.ApiCad(ctx, carregar_ferramentas())


def rodar(api, codigo):
    return executar_plano(codigo, api.atender, api_cad.nomes_para_sandbox(), timeout=30)


@pytest.fixture
def com_modelo(projeto, api):
    h = api._doc().buscar_handles(bloco="TOMADA")[0][0]
    V.criar_de_selecao(projeto.id, [h], "tomada_tug", "Tomada baixa")
    return projeto


# ---------------------------------------------------------------- ficha do projeto


def test_ficha_sem_modelos_nao_muda_nada(projeto):
    assert contexto._secao_modelos(projeto.id, projeto.versao_atual) == ""


def test_ficha_lista_o_modelo_ativo_e_as_sugestoes(com_modelo):
    t = contexto._secao_modelos(com_modelo.id, com_modelo.versao_atual)
    assert t.startswith("## Modelos do projeto")
    assert "tomada_tug: «Tomada baixa» bloco TOMADA" in t and "CIRCUITO=" in t
    assert len(t) < 600


def test_ficha_teto_de_8_linhas_e_mais_n(monkeypatch):
    fakes = [SimpleNamespace(classe="simbolo", tipo=f"t{i}", nome=f"M{i}", bloco=f"B{i}", atributos={}, ativo=True,
                             origem="manual", situacao="ok") for i in range(11)]
    monkeypatch.setattr(V, "estado", lambda *a, **k: {"modelos": fakes, "sugestoes": [object()] * 3})
    linhas = contexto._secao_modelos("x", 1).splitlines()
    assert len(linhas) == 1 + 8 + 1 + 1 and linhas[-2] == "+3" and linhas[-1] == "3 sugestões pendentes de confirmação"


def test_ficha_so_sugestoes_nao_entra(monkeypatch):
    monkeypatch.setattr(V, "estado", lambda *a, **k: {"modelos": [], "sugestoes": [object()] * 4})
    assert contexto._secao_modelos("x", 1) == ""


def test_ficha_falha_dos_modelos_nao_derruba_o_contexto(monkeypatch):
    def quebra(*a, **k):
        raise RuntimeError("modelos.json ilegível")

    monkeypatch.setattr(V, "estado", quebra)
    assert contexto._secao_modelos("x", 1) == ""


# ---------------------------------------------------------------- API cad


def test_cad_modelos_e_inserir_por_tipo_parcial(api, com_modelo):
    r = rodar(api, "print(cad.modelos())\nn = cad.inserir('tomada', [2.0, 1.0], atributos={'CIRCUITO': '9'})\nprint(len(n))\n")
    assert r.ok, r.erro
    assert "Tomada baixa" in r.saida
    op = [o for o in api.ctx.rascunho.operacoes if o.op == "adicionar"][-1]
    assert op.entidade.bloco.nome == "TOMADA" and op.entidade.bloco.atributos["CIRCUITO"] == "9"
    assert tuple(op.entidade.geometria["ponto"][:2]) == (2.0, 1.0)


def test_cad_inserir_junto_a_marcacao_usa_a_parede(api, com_modelo):
    r = rodar(api, "cad.inserir('Tomada baixa', junto_a='M1')\n")
    assert r.ok, r.erro
    assert any(o.op == "adicionar" for o in api.ctx.rascunho.operacoes)


def test_cad_inserir_modelo_inexistente_ou_sem_ponto(api, com_modelo):
    r = rodar(api, "cad.inserir('banheira', [1, 1])\n")
    assert not r.ok and "banheira" in (r.erro or "")
    r = rodar(api, "cad.inserir('tomada')\n")
    assert not r.ok and "ponto" in (r.erro or "")


def test_cad_inserir_sem_modelos_diz_o_que_fazer(api):
    r = rodar(api, "cad.inserir('tomada', [1, 1])\n")
    assert not r.ok


def test_cad_percurso_exige_dois_pontos_e_modelo_de_percurso(api, com_modelo):
    r = rodar(api, "cad.percurso('tomada', pontos=[[0, 0], [1, 1]])\n")
    assert not r.ok  # modelo de símbolo, não de percurso
    r = rodar(api, "cad.percurso('eletroduto', pontos=[[0, 0]])\n")
    assert not r.ok


def test_cad_conferir_legenda_devolve_texto(api, com_modelo):
    r = rodar(api, "t = cad.conferir_legenda()\nprint(isinstance(t, str), bool(t))\n")
    assert r.ok, r.erro
    assert r.saida.strip() == "True True"


def test_item_sem_texto_ou_bloco_tem_texto_vazio_e_nao_none(api):
    r = rodar(api, "t = cad.buscar(bloco='TOMADA')\nfor i in t:\n    print(repr(i.texto), repr(i.bloco), 'x' in i.texto)\n    break\n"
                   "u = cad.buscar(tipo='LINE')\nfor i in u:\n    print(repr(i.texto), repr(i.bloco))\n    break\n")
    assert r.ok, r.erro
    linhas = r.saida.splitlines()
    assert linhas[0].endswith("False") and linhas[1] == "'' ''"


def test_funcoes_novas_estao_na_tabela_e_na_cola():
    cola = api_cad.cola()
    for f in ("inserir(", "percurso(", "modelos()", "conferir_legenda()", "gerar_legenda("):
        assert f"cad.{f}" in cola
    assert "cad.inserir/cad.percurso" in __import__("cad_ia.ia.plano", fromlist=["x"]).SISTEMA_PLANO


# ---------------------------------------------------------------- Nível 0: legenda


RET = Marcacao(id="m1", tipo="retangulo", pontos=[(0, 0), (1, 1)])
CIRC = Marcacao(id="m2", tipo="circulo", pontos=[(2, 2), (2.2, 2)])
SETA = Marcacao(id="m3", tipo="seta", pontos=[(1.0, 2.0), (4.0, 3.5)])
VAZIA = [SimpleNamespace(indice=1, sid="S1", handles=[], tipo="retangulo")]
CHEIA = [SimpleNamespace(indice=1, sid="S1", handles=["A1"], tipo="retangulo")]


@pytest.mark.parametrize("texto", ["gera a legenda aqui", "Gere a legenda", "cria uma legenda aqui", "cria legenda aqui por favor".replace("cria legenda", "cria a legenda"),
                                   "monta a legenda nessa area", "faz a legenda ali"])
def test_legenda_gerar_reconhece(texto):
    c = reconhecer_legenda(texto, [RET], VAZIA)
    assert c is not None and c.nome == "legenda_gerar" and "gerar_legenda" in c.programa


@pytest.mark.parametrize("texto,marcas,pre", [
    ("gera a legenda aqui", [], None),  # sem marcação
    ("gera a legenda aqui", [RET], CHEIA),  # há desenho na área: decide a IA
    ("gera a legenda aqui", [RET, RET], VAZIA * 2),  # duas marcações
    ("gera a legenda aqui", [CIRC], VAZIA),  # círculo não é área
    ("gera a legenda aqui", [SETA], VAZIA),
    ("falta legenda, cria uma aqui", [RET], VAZIA),  # frase fora da gramática
    ("gera a legenda aqui e depois confere", [RET], VAZIA),
    ("gera a legenda so com as tomadas", [RET], VAZIA),
    ("gera a legenda aqui?", [RET], VAZIA),
    ("apaga a legenda", [RET], VAZIA),
    ("gera a legenda da prancha 2", [RET], VAZIA),
])
def test_legenda_gerar_nao_reconhece(texto, marcas, pre):
    assert reconhecer_legenda(texto, marcas, pre) is None


@pytest.mark.parametrize("texto", ["confere a legenda", "Confira a legenda", "verifica a legenda por favor", "confere se a legenda esta ok"])
def test_legenda_conferir_reconhece_sem_marcacao(texto):
    c = reconhecer_legenda(texto, [], None)
    assert c is not None and c.nome == "legenda_conferir" and c.programa.startswith("print(cad.conferir_legenda()")


@pytest.mark.parametrize("texto", ["confere a legenda?", "confere a legenda e corrige", "confere a legenda de novo na prancha 2",
                                   "confere", "a legenda esta certa", "confere a planta", "confere a legenda das tomadas"])
def test_legenda_conferir_nao_reconhece(texto):
    assert reconhecer_legenda(texto, [], None) is None


def test_legenda_ajuste_de_proposta_vai_para_a_ia():
    assert reconhecer_legenda("confere a legenda", [], None, ajuste=True) is None


# ---------------------------------------------------------------- agente e MCP (ferramentas consolidadas)


def test_consolidadas_trazem_as_ferramentas_de_modelos():
    cons = consolidadas.consolidar(carregar_ferramentas())
    assert {"inserir_modelo", "desenhar_percurso", "gerar_legenda"} <= set(cons["desenhar"].operacoes)
    assert {"listar_modelos", "conferir_legenda"} <= set(cons["consultar"].operacoes)
    assert "trocar_modelo" in cons["editar"].operacoes
    assert "inserir_modelo" in cons["desenhar"].descricao


def test_prompt_do_agente_cita_os_modelos_e_cabe():
    from cad_ia.ia.prompt import SISTEMA, SISTEMA_CONSOLIDADO

    assert "inserir_modelo" in SISTEMA and len(SISTEMA) <= 4150
    assert "inserir_modelo" in SISTEMA_CONSOLIDADO


def test_programa_filtra_itens_de_circuito_misto_sem_tropeçar_em_none(api):
    """Regressão da Fase 6 (val_texto_condicional): `cad.circuito(n)` traz blocos e textos misturados; `"#2,5" in i.texto`
    quebrava com TypeError nos blocos (texto None) e o plano escalava para o agente (~40 mil tokens)."""
    r = rodar(api, "c = cad.buscar(bloco='TOMADA') | cad.buscar(tipo='TEXT')\nalvo = cad.conjunto([i for i in c if 'TOM' in i.bloco or '1' in i.texto])\nprint(len(alvo) > 0)\n")
    assert r.ok, r.erro
    assert r.saida.strip() == "True"
