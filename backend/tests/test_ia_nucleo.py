"""Integração da camada de IA com o núcleo REAL (documento, ferramentas, prévia, render),
usando o provedor roteirizado (sem modelo de IA). Fixtures `projeto` e `dados_tmp` do conftest."""

from __future__ import annotations

import importlib.util
import json

import pytest

from cad_ia.ia.mcp_servidor import SessaoMCP
from cad_ia.ia.orquestrador import Orquestrador
from cad_ia.ia.pedidos import ler_eventos
from cad_ia.modelos import Marcacao, NovoPedido

from tests.test_ia import ProvedorRoteirizado

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("cad_ia.ferramentas_cad.cad") is None, reason="ferramentas do núcleo ausentes"
)


async def test_pedido_com_nucleo_real(projeto):
    from cad_ia.armazenamento import obter_proposta, ler_conversa

    roteiro = [
        ("ferramenta", "consultar_regiao", {"x0": 0, "y0": 0, "x1": 4, "y1": 3}),
        ("ferramenta", "pontos_notaveis", {"x0": 0, "y0": 0, "x1": 4, "y1": 1}),
        ("ferramenta", "inserir_bloco", {"bloco": "TOMADA", "ponto": [2.0, 0.3], "atributos": {"CIRCUITO": "3"}}),
        ("ferramenta", "ver_rascunho", {}),
        ("ferramenta", "ver_regiao", {"x0": 0, "y0": 0, "x1": 4, "y1": 3}),
        ("texto", "Propus 1 tomada do circuito 3 na parede sul."),
    ]
    prov = ProvedorRoteirizado(roteiro)
    orq = Orquestrador(provedores_={"falso": prov})
    marc = Marcacao(id="m1", tipo="retangulo", pontos=[(1.5, 0.0), (2.5, 0.6)])
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="adicione uma tomada do circuito 3", marcacoes=[marc], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)

    assert final.status == "concluido", final.erro
    erros = [r.texto for r in prov.resultados if r.erro]
    assert not erros, erros
    assert prov.sessao.imagem_inicial and prov.sessao.imagem_inicial[:4] == b"\x89PNG"
    texto = prov.sessao.texto_inicial  # ficha do índice no lugar de camadas + blocos + lista de entidades
    assert "## Ficha do projeto" in texto and "PAREDES" in texto and "TOMADA" in texto
    # pedido de criar: só a Vizinhança (<= 8 que tocam + 4 símbolos) lista entidades, nunca a região inteira
    assert "## Vizinhança" in texto and texto.count("[PAREDES]") <= 8
    assert prov.resultados[4].imagem_png[:4] == b"\x89PNG"

    proposta = obter_proposta(final.proposta_id)
    assert proposta.status == "pendente"
    assert proposta.previa is not None and len(proposta.previa.adicionadas) == 1
    assert proposta.previa.adicionadas[0].bloco.atributos["CIRCUITO"] == "3"
    assert [e["tipo"] for e in ler_eventos(projeto.id, pedido.id)][-3:] == ["mensagem", "proposta", "fim"]
    assert [r.get("papel") for r in ler_conversa(projeto.id)] == ["usuario", "ia"]


async def test_pedido_sem_operacoes_apaga_rascunho(projeto):
    from cad_ia.armazenamento import listar_propostas

    prov = ProvedorRoteirizado([("texto", "Qual parede?")])
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="mude", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=30)
    assert final.status == "concluido" and final.proposta_id is None
    assert listar_propostas(projeto.id) == []


def test_mcp_com_nucleo_real(projeto, achar):
    from cad_ia.armazenamento import obter_proposta
    from cad_ia.documento import abrir_documento

    h = achar(abrir_documento(projeto.id), "INSERT", bloco="TOMADA")
    s = SessaoMCP(projeto.id)
    assert json.loads(s.chamar("listar_projetos", {}).texto)["aberto"] == projeto.id
    r = s.chamar("alterar_atributos", {"handles": [h], "atributos": {"CIRCUITO": "5"}})
    assert not r.erro, r.texto
    r = s.chamar("finalizar_proposta", {"descricao": "Tomada para o circuito 5"})
    assert not r.erro, r.texto
    p = obter_proposta(json.loads(r.texto)["proposta_id"])
    assert p.status == "pendente" and len(p.previa.modificadas) == 1
