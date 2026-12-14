"""Ferramentas CAD da IA (registro): consulta, edição no rascunho, validação, imagem."""

from __future__ import annotations

import base64

import pytest

from cad_ia import armazenamento as arm
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas

NOMES = [
    "consultar_regiao", "buscar", "obter_entidade", "listar_camadas", "listar_blocos", "pontos_notaveis",
    "ver_regiao", "inserir_bloco", "desenhar_linha", "desenhar_polilinha", "desenhar_circulo", "desenhar_arco",
    "escrever_texto", "mover", "copiar", "girar", "apagar", "alterar_propriedades", "alterar_atributos",
    "alterar_texto", "ver_rascunho", "desfazer_operacao",
]


@pytest.fixture
def ctx(projeto):
    rascunho = arm.nova_proposta(projeto.id, "teste")
    return Contexto(projeto_id=projeto.id, versao_base=1, rascunho=rascunho, extras={})


@pytest.fixture
def F():
    reg = carregar_ferramentas()

    def chamar(ctx, nome, **args):
        return reg[nome].chamar(ctx, args)

    return chamar


def test_todas_registradas():
    reg = carregar_ferramentas()
    for nome in NOMES:
        assert nome in reg, nome
        assert reg[nome].grupo == "cad"
        assert reg[nome].schema()["type"] == "object"
    edicao = {"inserir_bloco", "desenhar_linha", "mover", "apagar", "alterar_atributos", "desfazer_operacao"}
    assert all(reg[n].edita for n in edicao)
    assert not reg["consultar_regiao"].edita


def test_consultas(ctx, F):
    r = F(ctx, "consultar_regiao", x0=0, y0=0, x1=4, y1=3, limite=5)
    assert r["total"] > 5 and r["mostrando"] == 5
    assert all("handle" in e and "tipo" in e for e in r["entidades"])
    r = F(ctx, "consultar_regiao", x0=0, y0=0, x1=4, y1=3, tipos=["INSERT"])
    lum = next(e for e in r["entidades"] if e["bloco"]["nome"] == "LUMINARIA")
    assert lum["bloco"]["atributos"]["CIRCUITO"] == "10"
    r = F(ctx, "buscar", texto="sala 2")
    assert r["total"] == 1 and r["entidades"][0]["geometria"]["texto"] == "SALA 2"
    with pytest.raises(ErroFerramenta):
        F(ctx, "buscar")
    e = F(ctx, "obter_entidade", handle=lum["handle"])
    assert e["caixa"] and e["bloco"]["nome"] == "LUMINARIA"
    with pytest.raises(ErroFerramenta):
        F(ctx, "obter_entidade", handle="FFFFF")
    cams = F(ctx, "listar_camadas")
    assert any(c["nome"] == "TOMADAS" and c["qtd"] == 8 for c in cams["camadas"])
    blocos = F(ctx, "listar_blocos")
    tomada = next(b for b in blocos["blocos"] if b["nome"] == "TOMADA")
    assert tomada["camada"] == "TOMADAS" and tomada["atributos"] == ["CIRCUITO", "POTENCIA"]
    pts = F(ctx, "pontos_notaveis", x0=-1.5, y0=2.5, x1=-0.5, y1=4.5)
    assert {"ponto": [-1, 3], "tipo": "centro"}.items() <= pts["pontos"][0].items() or any(
        p["tipo"] == "centro" and p["ponto"] == [-1, 3] for p in pts["pontos"]
    )


def test_edicao_no_rascunho(ctx, F, projeto):
    r = F(ctx, "inserir_bloco", bloco="tomada", ponto=[1, 1], atributos={"CIRCUITO": "4"})
    assert r["handles_novos"] == ["novo-1"] and "TOMADAS" in r["feito"]
    r = F(ctx, "desenhar_linha", inicio=[0, 0], fim=[1, 1], camada="ELETRODUTOS_NOVOS")
    assert r["handles_novos"] == ["novo-2"] and r["avisos"]
    F(ctx, "desenhar_polilinha", pontos=[[0, 0], [1, 0], [1, 1]], camada="ELETRODUTOS")
    F(ctx, "desenhar_circulo", centro=[5, 5], raio=0.3, camada="0")
    F(ctx, "desenhar_arco", centro=[5, 5], raio=0.5, angulo_inicial=0, angulo_final=90, camada="0")
    F(ctx, "escrever_texto", ponto=[1, 2], texto="QD-2", camada="TEXTOS")
    F(ctx, "escrever_texto", ponto=[1, 3], texto="a\nb", camada="TEXTOS")
    F(ctx, "mover", handles=["novo-1"], de=[1, 1], para=[1.5, 1])
    r = F(ctx, "copiar", handles=["novo-1"], dx=1, vezes=3)
    assert r["handles_novos"] == ["novo-8", "novo-9", "novo-10"]
    F(ctx, "girar", handles=["novo-2"], angulo=90)

    doc_handles = F(ctx, "consultar_regiao", x0=0, y0=0, x1=4, y1=3)["entidades"]
    lum = next(e["handle"] for e in doc_handles if e.get("bloco", {}).get("nome") == "LUMINARIA")
    texto = next(e["handle"] for e in doc_handles if e["tipo"] == "TEXT")
    linha = next(e["handle"] for e in doc_handles if e["tipo"] == "LINE")
    F(ctx, "alterar_atributos", handles=[lum], atributos={"circuito": "7"})
    F(ctx, "alterar_propriedades", handles=[lum], camada="TOMADAS", cor=1)
    F(ctx, "alterar_texto", handle=texto, texto="COZINHA")
    F(ctx, "apagar", handles=[linha])

    n = len(ctx.rascunho.operacoes)
    with pytest.raises(ErroFerramenta, match="bloco inexistente"):
        F(ctx, "inserir_bloco", bloco="XPTO", ponto=[0, 0])
    with pytest.raises(ErroFerramenta, match="já foi apagada"):
        F(ctx, "apagar", handles=[linha])
    with pytest.raises(ErroFerramenta, match="não tem o atributo"):
        F(ctx, "alterar_atributos", handles=[lum], atributos={"NADA": "1"})
    assert len(ctx.rascunho.operacoes) == n  # erros não deixam operação no rascunho

    r = F(ctx, "ver_rascunho")
    assert len(r["operacoes"]) == n
    assert r["previa"]["totais"] == {"adicionadas": 10, "apagadas": 1, "modificadas": 2}
    e = F(ctx, "obter_entidade", handle="novo-1")
    assert e["geometria"]["ponto"] == [1.5, 1] and e["bloco"]["atributos"]["CIRCUITO"] == "4"

    r = F(ctx, "desfazer_operacao")
    assert "apagar" in r["desfeita"] and r["operacoes_no_rascunho"] == n - 1
    # nada foi gravado no desenho
    assert arm.obter_projeto(projeto.id).versao_atual == 1


def test_ver_regiao(ctx, F):
    F(ctx, "desenhar_circulo", centro=[2, 1.5], raio=0.5, camada="0")
    ctx.extras["marcacoes"] = [{"id": "a", "tipo": "retangulo", "pontos": [[1, 1], [3, 2]]}]
    r = F(ctx, "ver_regiao", x0=0, y0=0, x1=4, y1=3, largura=400)
    png = base64.b64decode(r["imagem_png_base64"])
    assert png[:4] == b"\x89PNG" and r["pixels_por_unidade"] == 100
    with pytest.raises(ErroFerramenta):
        F(ctx, "ver_regiao", x0=0, y0=0, x1=0, y1=3)
