"""Fase 6: o contexto inicial depois dos ajustes estruturais (seta que aponta o símbolo pelo ponto de inserção, papel das
marcações, vizinho de referência para criar, pergunta pendente vinda só da conversa). Sem modelo real."""

from __future__ import annotations

import re
from datetime import datetime
from types import SimpleNamespace

import pytest

from cad_ia.armazenamento import anexar_conversa
from cad_ia.ia import memoria
from cad_ia.ia.contexto import _CRIAR, _bloco_do_pedido, montar_contexto, preselecionar
from cad_ia.ia.nucleo import Nucleo
from cad_ia.modelos import Marcacao, Pedido


def _ped(projeto, texto, marcs=()):
    return Pedido(id="novo", projeto_id=projeto.id, versao_base=projeto.versao_atual, texto=texto, marcacoes=list(marcs),
                  provedor="local", criado_em=datetime.now())


def _ctx(projeto, texto, marcs=(), mem=None, plano=True):
    n = Nucleo()
    pre = preselecionar(n.abrir_documento(projeto.id), list(marcs)) if marcs else None
    return montar_contexto(n, projeto, _ped(projeto, texto, marcs), None, pre, plano, False, mem)


def test_seta_curta_sobre_o_simbolo_aponta_o_item_pelo_ponto_de_insercao(projeto):
    # TOMADA em (0,3; 0,3): a caixa dela (com os atributos) é bem maior que uma seta de 0,3 m
    seta = Marcacao(id="m1", tipo="seta", pontos=[(0.3, 0.3), (0.6, 0.3)])
    pre = preselecionar(Nucleo().abrir_documento(projeto.id), [seta])
    assert pre and pre[0].sid == "S1" and len(pre[0].handles) == 1
    from cad_ia.documento import abrir_documento

    e = abrir_documento(projeto.id).entidade(pre[0].handles[0])
    assert e.tipo == "INSERT" and e.bloco.nome == "TOMADA"


def test_papel_das_marcacoes_no_contexto_do_plano(projeto):
    c = Marcacao(id="m1", tipo="circulo", pontos=[(0.3, 0.3), (0.45, 0.3)])
    seta = Marcacao(id="m2", tipo="seta", pontos=[(3.7, 0.3), (3.7, 1.3)])
    texto = _ctx(projeto, "apaga essa e move a outra pra cá", [c, seta]).texto
    assert "M2 (seta) → S2" in texto and "[item na origem; destino = cad.ponta('M2')]" in texto
    assert "na ordem em que o engenheiro as desenhou" in texto
    um = _ctx(projeto, "apaga essa", [c]).texto
    assert "na ordem em que" not in um and "cad.ponta" not in um


def test_marcacao_vazia_diz_como_usar_como_ponto(projeto):
    vazio = Marcacao(id="m1", tipo="retangulo", pontos=[(1.5, 1.2), (1.6, 1.3)])
    assert "como ponto/destino: cad.centro('M1')" in _ctx(projeto, "põe algo aqui", [vazio]).texto


@pytest.mark.parametrize("t", ["poe um interruptor aqui", "põe uma tomada", "bota um ponto de luz", "instala uma tomada", "coloque uma TUG", "ponha aqui"])
def test_verbos_de_criar_informais_ativam_a_vizinhanca(t):
    assert _CRIAR.search(t)
    assert not _CRIAR.search("apaga esse poema") and not _CRIAR.search("pontos de luz")


def test_vizinho_de_referencia_do_mesmo_bloco_na_vizinhanca(projeto):
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(1.0, 0.1), (1.6, 0.5)])
    texto = _ctx(projeto, "põe uma tomada aqui", [m]).texto
    assert "Vizinho de referência (mesmo bloco TOMADA, o mais perto" in texto and "cad.inserir_bloco('TOMADA', junto_a='M1')" in texto
    agente = _ctx(projeto, "põe uma tomada aqui", [m], plano=False).texto
    assert "posicionar_junto(bloco='TOMADA', junto_a='M1')" in agente


def test_bloco_do_pedido_so_com_um_bloco_citado(projeto):
    from cad_ia.documento.indice_servico import indice_de
    from cad_ia.documento import abrir_documento

    ind = indice_de(abrir_documento(projeto.id))
    assert _bloco_do_pedido("coloca uma tomada ali", ind) == "TOMADA"
    assert _bloco_do_pedido("coloca uma luminaria", ind) == "LUMINARIA"
    assert _bloco_do_pedido("coloca uma tomada e um interruptor", ind) is None  # dois blocos: não chuta
    assert _bloco_do_pedido("coloca algo", ind) is None


def test_pergunta_pendente_vem_da_conversa_quando_nao_ha_sessao(projeto):
    n = Nucleo()
    from cad_ia.documento import abrir_documento

    h = next(e.handle for e in abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=9) if any(c.isalpha() for c in e.handle) and any(c.isdigit() for c in e.handle))
    anexar_conversa(projeto.id, {"tipo": "pedido", "papel": "usuario", "pedido_id": "a", "texto": "muda o circuito da tomada da sala"})
    anexar_conversa(projeto.id, {"tipo": "resposta", "papel": "ia", "pedido_id": "a", "status": "concluido", "proposta_id": None,
                                 "texto": f"A tomada {h} está no circuito 1. Para qual circuito devo passar: 2 ou 3?"})
    mem = memoria.abrir(n, projeto, _ped(projeto, "pro 2"))
    assert mem is not None and not mem.tem_historico and mem.pendente_ativa
    assert mem.conjuntos == {"ANT": [h]} and "Opções citadas: 2; 3" in mem.texto
    c = _ctx(projeto, "pro 2", [], mem=mem)
    assert "PERGUNTA PENDENTE" in c.texto and "Conversa recente" in c.texto  # a conversa continua como reserva
    assert c.selecoes == {"ANT": [h]} and c.selecoes_anteriores == {"ANT": [h]}
    # pedido novo e longo com marcação: não é resposta
    assert not memoria.abrir(n, projeto, _ped(projeto, "apaga tudo isso aqui agora mesmo",
                                              [Marcacao(id="m1", tipo="retangulo", pontos=[(0, 0), (1, 1)])])).pendente_ativa
    # resposta do IA que gerou proposta não deixa pergunta
    anexar_conversa(projeto.id, {"tipo": "resposta", "papel": "ia", "pedido_id": "b", "status": "concluido", "proposta_id": "p1", "texto": "Pronto. Ok?"})
    assert not memoria.abrir(n, projeto, _ped(projeto, "ok")).pendente_ativa


def test_ant_de_consulta_com_marcacao_e_a_area_toda_e_o_texto_avisa(projeto):
    from cad_ia.armazenamento import sessao

    marcs = {1: "S1"}
    sel = {"S1": ["A1", "A2", "A3"], "S2": ["Z9"]}
    conj, principal = memoria._nomes_ant(sel, marcs, [])
    assert conj == {"ANT": ["A1", "A2", "A3"]}  # consulta com marcação: a área marcada, não o último conjunto criado
    conj2, _ = memoria._nomes_ant({"S1": ["A1"], "S2": ["B1"]}, {1: "S1", 2: "S2"}, ["X1"])
    assert conj2 == {"ANT": ["X1"], "ANT1": ["A1"], "ANT2": ["B1"]}  # edição: o que foi tocado; ANTn por marcação (2 ou mais)
    assert memoria._nomes_ant({"S1": ["A"], "S2": ["B"]}, {}, [])[0] == {"ANT": ["B"]}  # sem marcação: o último conjunto
    from cad_ia.documento import abrir_documento

    h = abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=1)[0].handle
    sessao.registrar_pedido(projeto.id, pedido_id="p", texto="quais as tomadas de 600VA aqui?", resumo="respondeu: 4 tomadas", proposta_id=None,
                            versao_base=projeto.versao_atual, conjuntos={"ANT": [h]}, rotulos={"ANT": "1 TOMADA"}, marcacoes=[], pergunta=None, opcoes=[])
    mem = memoria.abrir(Nucleo(), projeto, _ped(projeto, "passa aquelas pra 800VA"))
    assert mem.conjuntos == {"ANT": [h]} and "aplique de novo o filtro dela" in mem.texto
