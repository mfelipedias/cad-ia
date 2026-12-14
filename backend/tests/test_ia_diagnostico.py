"""Correções do diagnóstico do banco de pedidos (idas a mais e edições além do pedido), um teste por causa."""

from __future__ import annotations

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, carregar_ferramentas
from cad_ia.ia.contexto import descrever_preselecoes, preselecionar
from cad_ia.modelos import Caixa, Marcacao

REG = carregar_ferramentas()


def F(ctx, nome, **a):
    return REG[nome].chamar(ctx, a)


def _desenho(tmp_path):
    doc = ezdxf.new("R2018", setup=True, units=6)
    for nome in ("TOMADA", "LUZ", "ELETRODUTO", "PAREDE"):
        doc.layers.add(nome)
    b = doc.blocks.new("TUG")
    b.add_circle((0, 0), 0.1)
    b.add_attdef("POTENCIA", (0, 0.1), dxfattribs={"height": 0.1})
    b.add_attdef("CIRCUITO", (0, -0.2), dxfattribs={"height": 0.1})
    msp = doc.modelspace()
    # t1 inteira dentro da janela; t2 com o ponto dentro mas o atributo pendurado para fora da borda de cima
    for pt in ((1.0, 1.0), (2.0, 4.95)):
        r = msp.add_blockref("TUG", pt, dxfattribs={"layer": "TOMADA"})
        r.add_auto_attribs({"POTENCIA": "100VA", "CIRCUITO": "6"})
    # t3 com o ponto fora da janela, caixa só parcialmente dentro
    r = msp.add_blockref("TUG", (3.05, 2.0), dxfattribs={"layer": "TOMADA"})
    r.add_auto_attribs({"POTENCIA": "100VA", "CIRCUITO": "6"})
    # t4: ponto de inserção dentro, mas só uma ponta da caixa (atributo longe) dentro
    msp.add_line((0, 0), (10, 0), dxfattribs={"layer": "PAREDE"})
    msp.add_line((1.2, 1.0), (1.2, 3.0), dxfattribs={"layer": "ELETRODUTO"})
    p = tmp_path / "t.dxf"
    doc.saveas(p)
    return p


@pytest.fixture
def proj(dados_tmp, tmp_path):
    return arm.importar_projeto(_desenho(tmp_path), "t.dxf", nome="Diag")


def test_janela_inclui_simbolo_com_ponto_dentro_e_caixa_um_pouco_alem_da_borda(proj):
    doc = abrir_documento(proj.id)
    marc = Marcacao(id="m1", tipo="retangulo", pontos=[(0.5, 0.5), (3.0, 5.0)])
    p = preselecionar(doc, [marc])[0]
    tugs = {h for h in p.handles if doc.entidade_dxf(h).dxftype() == "INSERT"}
    pts = {tuple(round(v, 2) for v in doc.entidade_dxf(h).dxf.insert)[:2] for h in tugs}
    assert (2.0, 4.95) in pts and (1.0, 1.0) in pts  # a de cima só passa a caixa dos atributos
    assert (3.05, 2.0) not in pts  # ponto de inserção fora da janela: continua fora
    assert len(p.quase) == 1
    assert "inclui 1 símbolo" in descrever_preselecoes(doc, [p])


def test_modo_cruzando_e_cuidado_com_o_circulo_nao_mudam(proj):
    doc = abrir_documento(proj.id)
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(2.0, 4.95), (2.3, 4.95)])
    p = preselecionar(doc, [marc])[0]
    assert p.quase == []


def test_exemplo_de_atributos_na_selecao_grande(proj):
    from cad_ia.ia.contexto import _exemplos_de_blocos

    doc = abrir_documento(proj.id)
    hs = [h for h in doc.handles_msp if doc.entidade_dxf(h).dxftype() == "INSERT"]
    texto = _exemplos_de_blocos(doc, hs)
    assert texto.startswith("TUG 3 {") and "POTENCIA=100VA" in texto


def test_alterar_atributos_avisa_valor_sem_unidade(proj):
    ctx = Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={})
    doc = abrir_documento(proj.id)
    hs = [h for h in doc.handles_msp if doc.entidade_dxf(h).dxftype() == "INSERT"]
    r = F(ctx, "alterar_atributos", handles=hs, atributos={"POTENCIA": "200"})
    alertas = r["checagem"]["alertas"]
    assert any("POTENCIA=200 sem unidade" in a and "100VA" in a for a in alertas)
    ok = F(ctx, "alterar_atributos", handles=hs, atributos={"POTENCIA": "200VA", "CIRCUITO": "7"})
    assert ok["checagem"]["alertas"] == "nenhum"  # com unidade (e circuito numérico sobre numérico): nada a avisar


def test_referencia_por_eixo_literal(proj):
    ctx = Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={})
    sel = F(ctx, "buscar", camada="TOMADA")["conjunto"]
    r = F(ctx, "aproximar", selecao=sel, referencia="y=6", folga=1.0)
    assert r["distancia_final"] in ("1", "0.95 a 1")  # pegada do bloco sem atributos: ~1 m do eixo
    ops = [op for op in ctx.rascunho.operacoes if op.op == "transformar"]
    assert ops and all(abs(op.dx) < 1e-9 for op in ops)  # só em y
    r2 = F(ctx, "alinhar", selecao=sel, eixo="x", referencia="x=2,5", modo="centro")
    assert "x=2.5" in r2["feito"]


def test_levar_conexoes_informa_o_que_levou(proj):
    ctx = Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={})
    h1 = [h for h in abrir_documento(proj.id).handles_msp if abrir_documento(proj.id).entidade(h).tipo == "INSERT"][0]
    r = F(ctx, "mover", handles=[h1], dx=0.0, dy=0.5, levar_conexoes=True)
    assert "ponta(s) de eletroduto" in r["levou_junto"]
    sem = F(Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={}), "mover", handles=[h1], dx=0.0, dy=0.5)
    assert "levou_junto" not in sem


def test_filtro_de_conjunto_por_bloco_tipo_e_camada(proj):
    ctx = Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={})
    todos = F(ctx, "consultar_regiao", x0=-1, y0=-1, x1=11, y1=6)["conjunto"]
    from cad_ia.ferramentas_cad.cad import _conjunto

    assert len(_conjunto(ctx, f"{todos}:TUG")) == 3
    assert len(_conjunto(ctx, f"{todos}:insert:TOMADA")) == 3
    assert len(_conjunto(ctx, f"{todos}:LINE")) == 2
    assert len(_conjunto(ctx, f"{todos}:PAREDE")) == 1
    with pytest.raises(Exception, match="nenhuma entidade"):
        _conjunto(ctx, f"{todos}:PONTO_LUZ")
    r = F(ctx, "alterar_propriedades", selecao=f"{todos}:TUG", camada="LUZ")
    assert r["alvo"]["total"] == 3


def test_selecionar_por_marcacao_acompanha_a_preselecao(proj):
    marc = Marcacao(id="m1", tipo="retangulo", pontos=[(0.5, 0.5), (3.0, 5.0)])
    ctx = Contexto(proj.id, 1, arm.nova_proposta(proj.id, "t"), extras={"marcacoes": [marc]})
    r = F(ctx, "selecionar", marcacao="M1", tipos=["INSERT"])
    assert r["total"] == 2  # a de cima só passa a caixa dos atributos
    assert F(ctx, "selecionar", marcacao="M1", tipos=["INSERT"], modo="janela")["total"] == 1  # modo explícito: regra estrita


def test_vizinhanca_para_criar_traz_apoio_e_simbolos_proximos(proj):
    from cad_ia.ia.contexto import _CRIAR, _vizinhanca_para_criar

    assert _CRIAR.search("adicione uma TUG nesta parede") and not _CRIAR.search("mova esta tomada")
    doc = abrir_documento(proj.id)
    marc = Marcacao(id="m1", tipo="retangulo", pontos=[(1.1, 2.0), (1.3, 3.0)])  # só toca o eletroduto vertical
    texto = _vizinhanca_para_criar(doc, [marc], Caixa(x0=0, y0=0, x1=4, y1=5), [])
    assert "Tocam a marcação" in texto and "ELETRODUTO" in texto
    assert "Símbolos mais próximos" in texto and "bloco=TUG" in texto and "POTENCIA=100VA" in texto


def test_buscar_texto_aceita_curinga(proj):
    doc = abrir_documento(proj.id)
    base, _ = doc.buscar_handles(texto="100VA")
    assert base
    for padrao in ("*100VA*", "100*", "*100V?", "*1?0VA"):
        achados, _ = doc.buscar_handles(texto=padrao)
        assert set(achados) >= set(base), padrao
    assert doc.buscar_handles(texto="*nao-existe*")[1] == 0
