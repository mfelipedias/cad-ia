"""Pranchas (paper space) no aplicador e na API; endpoints de ferramentas diretas e snap."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cad_ia.alteracoes import aceitar_proposta, criar_proposta
from cad_ia.armazenamento import ErroEntrada
from cad_ia.documento import abrir_documento
from cad_ia.modelos import NovaEntidade, OpAdicionar, OpModificar, OpRemover, OpTransformar

PRANCHA = "A3 - ELETRICA"


@pytest.fixture
def cliente(dados_tmp):
    from cad_ia.app import app

    return TestClient(app)


def _texto_prancha(doc):
    return next(h for h in doc.handles_layout(PRANCHA) if doc.entidade_dxf(h).dxftype() == "TEXT")


# ---------------------------------------------------------------- aplicador


def test_edita_e_cria_na_prancha(projeto_prancha):
    pid = projeto_prancha.id
    doc = abrir_documento(pid, 1)
    texto = _texto_prancha(doc)
    assert doc.entidade(texto).layout == PRANCHA
    ops = [
        OpModificar(handle=texto, alteracoes={"texto": "PROJETO REVISADO"}),
        OpTransformar(handles=[texto], dx=10),
        OpAdicionar(entidade=NovaEntidade(tipo="LINE", camada="0", layout="a3 - eletrica",
                                          geometria={"inicio": [10, 50], "fim": [400, 50]})),
    ]
    prop = criar_proposta(pid, "prancha", ops)
    p = prop.previa
    assert p.adicionadas[0].layout == PRANCHA and p.modificadas[0].depois.layout == PRANCHA
    assert p.caixa is None  # nada mudou no model space
    _prop, versao = aceitar_proposta(prop.id)
    doc2 = abrir_documento(pid, versao.numero)
    assert doc2.entidade_dxf(texto).dxf.text == "PROJETO REVISADO"
    linhas = [h for h in doc2.handles_layout(PRANCHA) if doc2.entidade_dxf(h).dxftype() == "LINE"]
    assert len(linhas) == 1 and not doc2.tem(linhas[0])
    # apagar na prancha
    prop = criar_proposta(pid, "apagar", [OpRemover(handle=texto)])
    _p, v3 = aceitar_proposta(prop.id)
    assert not abrir_documento(pid, v3.numero).tem_qualquer(texto)


def test_prancha_inexistente(projeto_prancha):
    with pytest.raises(ErroEntrada, match="prancha inexistente"):
        criar_proposta(projeto_prancha.id, "x", [OpAdicionar(entidade=NovaEntidade(
            tipo="POINT", camada="0", layout="NAO EXISTE", geometria={"ponto": [0, 0]}))])


def test_espelho_com_atributos_legiveis(projeto, achar):
    doc = abrir_documento(projeto.id, 1)
    lum = achar(doc, "INSERT", bloco="LUMINARIA")
    prop = criar_proposta(projeto.id, "esp", [OpTransformar(handles=[lum], espelho=((0, 0), (0, 1)))])
    _p, v = aceitar_proposta(prop.id)
    e = abrir_documento(projeto.id, v.numero).entidade_dxf(lum)
    assert e.dxf.xscale == -1 and e.dxf.yscale == 1
    assert all(abs(a.dxf.rotation) < 1e-6 and a.dxf.insert.x < 0 for a in e.attribs)


# ---------------------------------------------------------------- API


def _pid(cliente, planta):
    with open(planta, "rb") as f:
        r = cliente.post("/api/projetos", files={"arquivo": ("p.dxf", f, "application/dxf")})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_api_ferramentas(cliente, planta_dxf):
    lista = cliente.get("/api/ferramentas?grupo=cad").json()
    nomes = {f["nome"] for f in lista}
    assert {"aparar", "contar", "renomear_camada", "mover"} <= nomes
    assert all(f["grupo"] == "cad" and f["esquema"]["type"] == "object" for f in lista)
    pid = _pid(cliente, planta_dxf)
    # leitura: sem proposta
    r = cliente.post(f"/api/projetos/{pid}/ferramentas/contar", json={"argumentos": {"por": "bloco"}})
    assert r.status_code == 200 and r.json()["proposta"] is None
    assert ["TOMADA", 8] in r.json()["resultado"]["grupos"]
    # edição com marcação + aplicar
    marc = {"id": "m", "tipo": "retangulo", "pontos": [[0, 0], [4, 3]]}
    r = cliente.post(f"/api/projetos/{pid}/ferramentas/selecionar", json={"argumentos": {"marcacao": "M1"}, "marcacoes": [marc]})
    sel = r.json()["selecoes"]["S1"]
    assert len(sel) > 3
    r = cliente.post(
        f"/api/projetos/{pid}/ferramentas/mover",
        json={"argumentos": {"selecao": "S1", "dx": 1}, "selecoes": {"S1": sel}, "aplicar": True},
    )
    corpo = r.json()
    assert r.status_code == 200, r.text
    assert corpo["proposta"]["status"] == "aceita" and corpo["versao"]["numero"] == 2
    conversa = cliente.get(f"/api/projetos/{pid}/conversa").json()
    assert conversa[-2]["tipo"] == "acao" and conversa[-2]["ferramenta"] == "mover"
    # erros
    assert cliente.post(f"/api/projetos/{pid}/ferramentas/nao_existe", json={}).status_code == 404
    r = cliente.post(f"/api/projetos/{pid}/ferramentas/mover", json={"argumentos": {"handles": ["FFFFFF"], "dx": 1}})
    assert r.status_code == 400 and "não encontrada" in r.json()["detail"]
    r = cliente.post(f"/api/projetos/{pid}/ferramentas/escalar", json={"argumentos": {"fator": "x"}})
    assert r.status_code == 400


def test_api_snap(cliente, planta_dxf):
    pid = _pid(cliente, planta_dxf)
    pts = cliente.get(f"/api/projetos/{pid}/snap", params={"x": 0.05, "y": 0.02, "raio": 0.2}).json()
    assert pts[0]["tipo"] == "fim" and (pts[0]["x"], pts[0]["y"]) == (0, 0)
    # interseção de duas linhas novas
    cliente.post(f"/api/projetos/{pid}/ferramentas/desenhar_linha",
                     json={"argumentos": {"inicio": [100, 0], "fim": [110, 10], "camada": "0"}, "aplicar": True})
    cliente.post(f"/api/projetos/{pid}/ferramentas/desenhar_linha",
                     json={"argumentos": {"inicio": [100, 10], "fim": [110, 0], "camada": "0"}, "aplicar": True})
    pts = cliente.get(f"/api/projetos/{pid}/snap", params={"x": 105.1, "y": 5, "raio": 0.5}).json()
    assert pts[0]["tipo"] == "intersecao" and (pts[0]["x"], pts[0]["y"]) == (105, 5)
    assert cliente.get(f"/api/projetos/{pid}/snap", params={"x": 0, "y": 0, "raio": 0}).status_code == 422


def test_api_layouts(cliente, tmp_path):
    from tests.conftest import gerar_planta

    pid = _pid(cliente, gerar_planta(tmp_path / "pr.dxf", prancha=True))
    lays = cliente.get(f"/api/projetos/{pid}/layouts").json()
    lay = next(x for x in lays if x["nome"] == PRANCHA)
    assert lay["papel"]["largura"] == 420 and lay["papel"]["unidade"] == "mm"
    assert len(lay["viewports"]) == 1 and lay["viewports"][0]["escala"] == pytest.approx(20)
    assert lay["total_entidades"] == 4
    ents = cliente.get(f"/api/projetos/{pid}/layouts/{PRANCHA}/entidades").json()
    assert {e["tipo"] for e in ents} == {"VIEWPORT", "LWPOLYLINE", "TEXT", "INSERT"}
    assert all(e["layout"] == PRANCHA for e in ents)
    r = cliente.get(f"/api/projetos/{pid}/layouts/{PRANCHA}/imagem.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in r.content[:500] and r.headers["x-caixa-papel"]
    r = cliente.get(f"/api/projetos/{pid}/layouts/{PRANCHA}/imagem.png", params={"largura": 800})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert cliente.get(f"/api/projetos/{pid}/layouts/NAO/entidades").status_code == 404
    assert cliente.get(f"/api/projetos/{pid}/layouts/{PRANCHA}/imagem.gif").status_code == 404
