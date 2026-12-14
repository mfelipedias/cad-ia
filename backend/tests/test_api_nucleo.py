"""API do núcleo com TestClient: importar, consultar, render, propostas, versões, exportar."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def cliente(dados_tmp):
    from cad_ia.app import app

    return TestClient(app)


@pytest.fixture
def pid(cliente, planta_dxf):
    with open(planta_dxf, "rb") as f:
        r = cliente.post("/api/projetos", files={"arquivo": ("cliente.dxf", f, "application/dxf")}, data={"nome": "Casa"})
    assert r.status_code == 200, r.text
    assert r.json()["nome"] == "Casa"
    return r.json()["id"]


def test_upload_invalido(cliente, tmp_path):
    r = cliente.post("/api/projetos", files={"arquivo": ("a.pdf", b"%PDF", "application/pdf")})
    assert r.status_code == 400
    r = cliente.post("/api/projetos", files={"arquivo": ("a.dxf", b"", "application/dxf")})
    assert r.status_code == 400
    r = cliente.post("/api/projetos", files={"arquivo": ("a.dxf", b"isto nao e dxf", "application/dxf")})
    assert r.status_code == 400
    assert cliente.get("/api/projetos").json() == []


def test_fluxo_completo(cliente, pid):
    assert cliente.get("/api/projetos").json()[0]["id"] == pid
    assert cliente.get(f"/api/projetos/{pid}").json()["versao_atual"] == 1
    assert cliente.get("/api/projetos/abcdefabcdef").status_code == 404

    camadas = cliente.get(f"/api/projetos/{pid}/camadas").json()
    assert "TOMADAS" in [c["nome"] for c in camadas]
    blocos = cliente.get(f"/api/projetos/{pid}/blocos").json()
    assert "LUMINARIA" in [b["nome"] for b in blocos]

    r = cliente.get(f"/api/projetos/{pid}/entidades", params={"x0": 0, "y0": 0, "x1": 4, "y1": 3, "tipo": "INSERT,LINE"})
    ents = r.json()
    assert ents and {e["tipo"] for e in ents} <= {"INSERT", "LINE"}
    assert int(r.headers["X-Total"]) == len(ents)
    r = cliente.get(f"/api/projetos/{pid}/entidades", params={"camada": "PAREDES", "limite": 2})
    assert len(r.json()) == 2 and int(r.headers["X-Total"]) == 5
    assert cliente.get(f"/api/projetos/{pid}/entidades", params={"x0": 0}).status_code == 400
    linha = next(e for e in ents if e["tipo"] == "LINE")["handle"]
    assert cliente.get(f"/api/projetos/{pid}/entidades/{linha}").json()["tipo"] == "LINE"
    assert cliente.get(f"/api/projetos/{pid}/entidades/FFFFFF").status_code == 404

    r = cliente.get(f"/api/projetos/{pid}/dxf")
    assert r.status_code == 200 and b"SECTION" in r.content[:2000]

    marc = json.dumps([{"id": "1", "tipo": "circulo", "pontos": [[2, 1.5], [2.5, 1.5]]}])
    r = cliente.get(f"/api/projetos/{pid}/render.png", params={"x0": 0, "y0": 0, "x1": 8, "y1": 6, "largura": 400, "marcacoes": marc})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert cliente.get(f"/api/projetos/{pid}/render.png", params={"largura": 300}).status_code == 200
    assert cliente.get(f"/api/projetos/{pid}/render.png", params={"marcacoes": "{x"}).status_code == 400

    # proposta manual
    corpo = {
        "descricao": "tomada nova e apaga linha",
        "operacoes": [
            {"op": "adicionar", "entidade": {"tipo": "INSERT", "camada": "TOMADAS", "geometria": {"ponto": [1, 1]}, "bloco": {"nome": "TOMADA", "atributos": {"CIRCUITO": "5"}}}},
            {"op": "remover", "handle": linha},
        ],
    }
    r = cliente.post(f"/api/projetos/{pid}/propostas", json=corpo)
    assert r.status_code == 200, r.text
    prop = r.json()
    assert prop["status"] == "pendente" and prop["previa"]["adicionadas"][0]["handle"] == "novo-1"
    assert cliente.get(f"/api/propostas/{prop['id']}").json()["id"] == prop["id"]
    assert len(cliente.get(f"/api/projetos/{pid}/propostas", params={"status": "pendente"}).json()) == 1
    r = cliente.get(f"/api/projetos/{pid}/render.png", params={"proposta": prop["id"], "largura": 300})
    assert r.status_code == 200

    # segunda proposta sobre a mesma linha (vai conflitar)
    r2 = cliente.post(f"/api/projetos/{pid}/propostas", json={"descricao": "", "operacoes": [{"op": "transformar", "handles": [linha], "dx": 1}]})
    p2 = r2.json()["id"]
    ruim = cliente.post(f"/api/projetos/{pid}/propostas", json={"operacoes": [{"op": "remover", "handle": "FFFF"}]})
    assert ruim.status_code == 400 and "FFFF" in ruim.json()["detail"]
    assert cliente.post(f"/api/projetos/{pid}/propostas", json={"operacoes": [{"op": "xyz"}]}).status_code == 422

    r = cliente.post(f"/api/propostas/{prop['id']}/aceitar")
    assert r.status_code == 200, r.text
    assert r.json()["versao"]["numero"] == 2 and r.json()["proposta"]["status"] == "aceita"
    r = cliente.post(f"/api/propostas/{p2}/aceitar")
    assert r.status_code == 409 and linha in r.json()["detail"]
    assert cliente.post(f"/api/propostas/{p2}/rejeitar").json()["status"] == "rejeitada"

    versoes = cliente.get(f"/api/projetos/{pid}/versoes").json()
    assert [v["numero"] for v in versoes] == [1, 2]
    r = cliente.get(f"/api/projetos/{pid}/exportar", params={"formato": "dxf"})
    assert r.status_code == 200
    assert 'cliente_rev2.dxf' in r.headers["content-disposition"]
    r = cliente.get(f"/api/projetos/{pid}/exportar", params={"formato": "dxf", "versao": 1})
    assert 'cliente_rev1.dxf' in r.headers["content-disposition"]
    assert cliente.get(f"/api/projetos/{pid}/exportar", params={"formato": "pdf"}).status_code == 400

    r = cliente.post(f"/api/projetos/{pid}/versoes/1/restaurar")
    assert r.json()["numero"] == 3
    assert cliente.post(f"/api/projetos/{pid}/versoes/9/restaurar").status_code == 404
    assert cliente.get(f"/api/projetos/{pid}/entidades/{linha}").status_code == 200

    conversa = cliente.get(f"/api/projetos/{pid}/conversa").json()
    assert [c["tipo"] for c in conversa] == ["proposta_aceita", "proposta_rejeitada", "versao_restaurada"]

    assert cliente.delete(f"/api/projetos/{pid}").json() == {"ok": True}
    assert cliente.get(f"/api/projetos/{pid}").status_code == 404


def test_exportar_dwg(cliente, pid):
    r = cliente.get(f"/api/projetos/{pid}/exportar", params={"formato": "dwg"})
    # 200 quando a conversão tem rota DWG; 501/500 com mensagem clara quando não tem
    assert r.status_code in (200, 500, 501)
    if r.status_code == 200:
        assert "cliente_rev1.dwg" in r.headers["content-disposition"]
        assert r.content[:4] == b"AC10"
    else:
        assert r.json()["detail"]
