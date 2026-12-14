"""Leitura: armazenamento, serialização por tipo, índice espacial, busca, camadas, blocos, pontos."""

from __future__ import annotations

import json
import os

import pytest

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento, limpar_cache


def test_importar_cria_estrutura(projeto, dados_tmp):
    d = dados_tmp / "projetos" / projeto.id
    assert len(projeto.id) == 12
    assert (d / "projeto.json").is_file()
    assert (d / "original.dxf").is_file()
    assert not os.access(d / "original.dxf", os.W_OK)  # original somente leitura
    assert (d / "versoes" / "0001.dxf").is_file()
    assert (d / "importacao.json").is_file()
    indice = json.loads((d / "versoes" / "indice.json").read_text())
    assert indice[0]["numero"] == 1
    assert projeto.unidades == "m"
    assert projeto.extensao is not None and projeto.extensao.x1 > projeto.extensao.x0
    assert projeto.nome == "Planta teste"
    assert arm.listar_projetos()[0].id == projeto.id


def test_importar_formato_invalido(dados_tmp, tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("oi")
    with pytest.raises(arm.ErroEntrada):
        arm.importar_projeto(f, "x.txt")


def test_projeto_inexistente(dados_tmp):
    with pytest.raises(arm.NaoEncontrado):
        arm.obter_projeto("000000000000")
    with pytest.raises(arm.NaoEncontrado):
        arm.obter_projeto("../../etc")


def test_conversa_e_apagar(projeto):
    arm.anexar_conversa(projeto.id, {"tipo": "pedido", "texto": "olá"})
    arm.anexar_conversa(projeto.id, {"tipo": "resposta", "texto": "oi"})
    linhas = arm.ler_conversa(projeto.id)
    assert [x["texto"] for x in linhas] == ["olá", "oi"]
    assert "em" in linhas[0]
    arm.apagar_projeto(projeto.id)
    assert arm.listar_projetos() == []


def test_nova_proposta_rascunho(projeto):
    p = arm.nova_proposta(projeto.id, "teste")
    assert p.status == "rascunho" and p.versao_base == 1
    assert arm.obter_proposta(p.id).id == p.id
    assert arm.listar_propostas(projeto.id, "rascunho")[0].id == p.id


def _por_tipo(doc, tipo):
    return [doc.entidade(h) for h, e in doc._entidades.items() if e.dxftype() == tipo]


def test_serializacao_por_tipo(projeto):
    doc = abrir_documento(projeto.id)
    linha = _por_tipo(doc, "LINE")[0]
    assert set(linha.geometria) == {"inicio", "fim"} and linha.camada == "ELETRODUTOS"
    assert linha.caixa is not None

    polis = _por_tipo(doc, "LWPOLYLINE")
    parede = next(p for p in polis if p.camada == "PAREDES")
    assert parede.geometria["fechada"] is True and len(parede.geometria["pontos"]) == 4
    assert "bulges" not in parede.geometria
    eletroduto = next(p for p in polis if p.camada == "ELETRODUTOS")
    assert eletroduto.geometria["bulges"] == [0.0, 0.3, 0.0]

    circ = _por_tipo(doc, "CIRCLE")[0]
    assert circ.geometria == {"centro": [-1.0, 3.0], "raio": 0.25}

    arcos = _por_tipo(doc, "ARC")
    normal = next(a for a in arcos if a.camada == "QUADRO")
    assert normal.geometria == {"centro": [-1.0, 4.0], "raio": 0.3, "angulo_inicial": 0.0, "angulo_final": 90.0}
    invertido = next(a for a in arcos if a.camada == "0")  # extrusão (0,0,-1): convertido p/ WCS
    assert invertido.geometria["centro"] == [-2.0, 0.0]
    assert (invertido.geometria["angulo_inicial"], invertido.geometria["angulo_final"]) == (90.0, 180.0)

    el = _por_tipo(doc, "ELLIPSE")[0]
    assert el.geometria["razao"] == 0.5 and el.geometria["eixo_maior"] == [0.5, 0.0]
    sp = _por_tipo(doc, "SPLINE")[0]
    assert len(sp.geometria["pontos_ajuste"]) == 4
    assert _por_tipo(doc, "POINT")[0].geometria == {"ponto": [-1.5, -1.5]}

    textos = _por_tipo(doc, "TEXT")
    sala = next(t for t in textos if t.geometria["texto"] == "SALA 1")
    assert sala.geometria["altura"] == 0.15 and "alinhamento" not in sala.geometria
    legenda = next(t for t in textos if t.geometria["texto"] == "LEGENDA")
    assert legenda.geometria["alinhamento"] == "MIDDLE_CENTER" and legenda.geometria["ponto"] == [-1.0, -2.0]

    mt = _por_tipo(doc, "MTEXT")[0]
    assert mt.geometria["texto"] == "NOTAS:\nCondutores em cobre"
    assert mt.geometria["texto_bruto"] == "NOTAS:\\PCondutores em cobre"

    lum = next(e for e in _por_tipo(doc, "INSERT") if e.bloco.nome == "LUMINARIA")
    assert lum.bloco.atributos == {"CIRCUITO": "10", "POTENCIA": "60", "COMANDO": "a"}
    assert lum.geometria == {"ponto": [2.0, 1.5]}
    inter = next(e for e in _por_tipo(doc, "INSERT") if e.bloco.nome == "INTERRUPTOR")
    assert inter.bloco.rotacao == 90.0

    hatch = _por_tipo(doc, "HATCH")[0]
    assert hatch.geometria == {"padrao": "SOLID", "solida": True} and hatch.cor == 8
    dim = _por_tipo(doc, "DIMENSION")[0]
    assert dim.geometria["medida"] == 4.0 and "defpoint" in dim.geometria["pontos"]


def test_entidades_na_caixa_teste_fino(projeto):
    doc = abrir_documento(projeto.id)
    # caixa pequena no meio da SALA 1, perto do canto inferior direito: a linha diagonal do
    # interruptor (0.4,2.7)-(2,1.5) tem caixa que cobre o ponto, mas não passa por ele
    ents = doc.entidades_na_caixa((1.6, 2.4, 1.9, 2.6))
    assert all(e.tipo != "LINE" for e in ents)
    ents = doc.entidades_na_caixa((0, 0, 4, 3))
    tipos = {e.tipo for e in ents}
    assert {"LINE", "LWPOLYLINE", "INSERT", "TEXT"} <= tipos
    # filtros e limite
    so_insert = doc.entidades_na_caixa((0, 0, 8, 6), tipos=["INSERT"])
    assert so_insert and all(e.tipo == "INSERT" for e in so_insert)
    so_paredes = doc.entidades_na_caixa((0, 0, 8, 6), camadas=["paredes"])
    assert so_paredes and all(e.camada == "PAREDES" for e in so_paredes)
    handles, total = doc.consultar((0, 0, 8, 6), limite=3)
    assert len(handles) == 3 and total > 3


def test_buscar(projeto):
    doc = abrir_documento(projeto.id)
    assert [e.geometria["texto"] for e in doc.buscar(texto="sala 3")] == ["SALA 3"]
    assert len(doc.buscar(bloco="tomada")) == 8
    assert len(doc.buscar(bloco="LUM*")) == 4
    assert {e.camada for e in doc.buscar(camada="ILUMINACAO")} == {"ILUMINACAO"}
    # texto em atributo e sem acento
    assert doc.buscar(texto="qdl-01")[0].bloco.nome == "QDL"
    assert doc.buscar(texto="NOTAS")[0].tipo == "MTEXT"
    assert len(doc.buscar(tipo="insert", limite=2)) == 2


def test_camadas_blocos_extensao(projeto):
    doc = abrir_documento(projeto.id)
    camadas = {c.nome: c for c in doc.camadas()}
    assert camadas["TOMADAS"].cor == 1 and camadas["TOMADAS"].quantidade == 8
    blocos = {b.nome: b for b in doc.blocos()}
    assert blocos["LUMINARIA"].atributos == ["CIRCUITO", "POTENCIA", "COMANDO"]
    assert blocos["TOMADA"].quantidade == 8
    assert blocos["LUMINARIA"].caixa.x1 == pytest.approx(0.15)
    assert doc.unidades() == "m"
    ext = doc.extensao()
    assert ext.x0 <= -3 and ext.x1 >= 8 and ext.y1 >= 6


def test_pontos_notaveis(projeto):
    doc = abrir_documento(projeto.id)
    pts = doc.pontos_notaveis((-1.5, 2.5, -0.5, 4.5))
    tipos = {(p["tipo"], tuple(p["ponto"])) for p in pts}
    assert ("centro", (-1.0, 3.0)) in tipos
    assert ("quadrante", (-0.75, 3.0)) in tipos
    assert ("extremidade", (-0.7, 4.0)) in tipos  # arco 0-90 raio 0.3
    pts = doc.pontos_notaveis((0, 0, 4, 3))
    assert pts[0]["tipo"] == "insercao"
    assert {p["tipo"] for p in pts} >= {"insercao", "extremidade", "meio"}
    assert len(doc.pontos_notaveis((0, 0, 8, 6), limite=5)) == 5


def test_cache_por_versao(projeto):
    a = abrir_documento(projeto.id)
    assert abrir_documento(projeto.id, 1) is a
    limpar_cache(projeto.id)
    assert abrir_documento(projeto.id) is not a
