"""Regressão dos achados da revisão de geometria e da revisão da interface/IA (backend).

Cada teste reproduz um caso que falhava (números dos achados entre parênteses)."""

from __future__ import annotations

import math
import random

import ezdxf
import pytest
from ezdxf import path as ezpath
from shapely.geometry import Polygon

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import aceitar_proposta, concluir_rascunho, simular
from cad_ia.armazenamento import importar_projeto
from cad_ia.documento import abrir_documento
from cad_ia.documento.geometria import geometria
from cad_ia.ferramentas_cad import curvas as cv
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.modelos import Marcacao, OpModificar

REG = carregar_ferramentas()


@pytest.fixture
def novo(dados_tmp, tmp_path):
    """novo(doc) -> Contexto sobre um projeto importado desse desenho."""
    cont = [0]

    def criar(doc) -> Contexto:
        cont[0] += 1
        p = tmp_path / f"rev{cont[0]}.dxf"
        doc.saveas(p)
        pr = importar_projeto(p, p.name, nome="rev")
        return Contexto(projeto_id=pr.id, versao_base=1, rascunho=arm.nova_proposta(pr.id, "t"), extras={})

    return criar


def outro(ctx: Contexto) -> Contexto:
    return Contexto(projeto_id=ctx.projeto_id, versao_base=1, rascunho=arm.nova_proposta(ctx.projeto_id, "t"), extras={})


def F(ctx, nome, **args):
    return REG[nome].chamar(ctx, args)


def est(ctx, h):
    ap = simular(ctx.rascunho)
    return ap.novos[h] if h in ap.novos else ap.estado[h]


def doc_novo():
    doc = ezdxf.new("R2018", setup=True, units=6)
    return doc, doc.modelspace()


def h(e):
    return e.dxf.handle


def area_hachura(e) -> float:
    reg = None
    for p in ezpath.from_hatch(e):
        g = Polygon([(v.x, v.y) for v in p.flattening(0.01)]).buffer(0)
        reg = g if reg is None else reg.symmetric_difference(g)
    return reg.area


# ---------------------------------------------------------------- (1) hachura por ponto interno


def test_hachura_ponto_interno_nao_vaza_e_desconta_ilha(novo):
    doc, msp = doc_novo()
    msp.add_lwpolyline([(0, 0), (20, 0), (20, 10), (0, 10)], close=True)
    msp.add_line((10, 0), (10, 10))  # divisória
    msp.add_lwpolyline([(12, 4), (14, 4), (14, 6), (12, 6)], close=True)  # pilar
    msp.add_line((0, 60), (1, 60))
    ctx = novo(doc)
    for q, esperado in (([2, 5], 100.0), ([18, 5], 96.0)):
        c = outro(ctx)
        r = F(c, "hachurar", ponto_interno=q)
        assert math.isclose(area_hachura(est(c, r["handles_novos"][-1])), esperado, rel_tol=1e-6)


def test_hachura_ponto_interno_usa_entidades_do_rascunho(novo):
    doc, msp = doc_novo()
    msp.add_lwpolyline([(0, 0), (4, 0), (4, 4), (0, 4)], close=True)
    ctx = novo(doc)
    F(ctx, "desenhar_linha", inicio=[2, 0], fim=[2, 4], camada="0")
    r = F(ctx, "hachurar", ponto_interno=[1, 2])
    xs = [v[0] for v in est(ctx, r["handles_novos"][-1]).paths[0].vertices]
    assert max(xs) == pytest.approx(2.0)


# ---------------------------------------------------------------- (2) contar_semelhantes


def test_contar_semelhantes_tolera_ruido(novo):
    random.seed(3)
    doc, msp = doc_novo()
    for _ in range(12):
        cx, cy, ang = random.uniform(0, 20), random.uniform(0, 10), random.choice([0, 30, 90, 17])
        msp.add_circle((cx, cy), 0.15)
        for a in (45, 135):
            t = math.radians(a + ang)
            dx, dy = 0.15 * math.cos(t), 0.15 * math.sin(t)
            msp.add_line((cx - dx, cy - dy), (cx + dx, cy + dy))
    ctx = novo(doc)
    r = F(ctx, "contar_semelhantes")
    assert [g["qtd"] for g in r["grupos"]] == [12]
    r = F(outro(ctx), "contar_semelhantes", modo="entidade")
    assert sorted(g["qtd"] for g in r["grupos"]) == [12, 24]


# ---------------------------------------------------------------- (3) elipse = caixa dos 2 cantos


def test_marcacao_elipse_usa_os_dois_cantos():
    from cad_ia.documento.selecao import geometria_da_marcacao
    from cad_ia.ia.contexto import caixa_das_marcacoes

    m = Marcacao(id="e", tipo="elipse", pontos=[(0, 0), (10, 4)])
    g = geometria_da_marcacao(m)
    assert g.bounds == pytest.approx((0, 0, 10, 4), abs=1e-6)
    assert g.area == pytest.approx(math.pi * 5 * 2, rel=1e-2)
    c = caixa_das_marcacoes([m])
    assert (c.x0, c.y0, c.x1, c.y1) == (0, 0, 10, 4)


# ---------------------------------------------------------------- (4) aparar com arco


def test_intersecao_no_vertice_inicial_do_arco_nao_vira_fim():
    random.seed(1)
    for _ in range(200):
        x0, y0 = random.uniform(-1000, 1000), random.uniform(-1000, 1000)
        pts = [(x0, y0), (x0 + 10.123, y0 + 0.37), (x0 + 20.7, y0 - 0.11), (x0 + 31, y0)]
        cam = cv.caminho_de_polilinha(pts, [0, 0.5, 0, 0], False)
        v = pts[1]
        ang = math.radians(random.uniform(0, 180))
        d = (math.cos(ang), math.sin(ang))
        ed = [cv.Seg((v[0] - 7 * d[0], v[1] - 7 * d[1]), (v[0] + 7 * d[0], v[1] + 7 * d[1]))]
        assert not any(abs(t - 2.0) < 1e-6 for t in cv.parametros_no_caminho(cam, ed, cv.tol_de(cam)))


# ---------------------------------------------------------------- (5) offset que inverte


def test_offset_para_dentro_maior_que_a_largura_da_erro(novo):
    doc, msp = doc_novo()
    r1 = msp.add_lwpolyline([(0, 0), (10, 0), (10, 2), (0, 2)], close=True)
    q = msp.add_lwpolyline([(20, 0), (30, 0), (30, 10), (20, 10)], close=True)
    ctx = novo(doc)
    for e, d, lado in ((r1, 1.5, [5, 1]), (q, 6, [25, 5])):
        with pytest.raises(ErroFerramenta, match="grande demais"):
            F(outro(ctx), "offset", handle=h(e), distancia=d, lado=lado)
    r = F(outro(ctx), "offset", handle=h(q), distancia=1, lado=[25, 5])
    assert r["ok"]


# ---------------------------------------------------------------- (6, 7) cotas espelhadas e escaladas


def _doc_com_cota():
    doc, msp = doc_novo()
    d = msp.add_linear_dim(base=(0, 2), p1=(0, 0), p2=(10, 0), dimstyle="EZDXF")
    d.render()
    return doc, d.dimension


def _textos_do_bloco(doc, dim):
    return [e for e in doc.blocks.get(dim.dxf.geometry) if e.dxftype() in ("MTEXT", "TEXT")]


def test_espelhar_cota_fica_em_mais_z_e_legivel(novo):
    doc, dim = _doc_com_cota()
    ctx = novo(doc)
    F(ctx, "espelhar", handles=[h(dim)], p1=[30, 0], p2=[30, 10], manter_original=False)
    _prop, v = aceitar_proposta(concluir_rascunho(ctx.rascunho).id)
    d2 = ezdxf.readfile(arm.caminho_versao(ctx.projeto_id, v.numero))
    e = d2.entitydb.get(h(dim))
    assert tuple(e.dxf.extrusion) == (0, 0, 1)
    assert e.get_measurement() == pytest.approx(10)
    xs = sorted(p.x for p in (e.dxf.defpoint2, e.dxf.defpoint3))
    assert xs == pytest.approx([50, 60])
    for t in _textos_do_bloco(d2, e):
        assert tuple(t.dxf.get("extrusion", (0, 0, 1))) == (0, 0, 1)
        if t.dxftype() == "MTEXT":
            assert t.dxf.get("text_direction", (1, 0, 0))[0] > 0  # não espelhado


def test_escalar_cota_refaz_o_texto(novo):
    doc, dim = _doc_com_cota()
    ctx = novo(doc)
    F(ctx, "escalar", handles=[h(dim)], fator=2, base=[0, 0])
    _prop, v = aceitar_proposta(concluir_rascunho(ctx.rascunho).id)
    d2 = ezdxf.readfile(arm.caminho_versao(ctx.projeto_id, v.numero))
    e = d2.entitydb.get(h(dim))
    assert e.get_measurement() == pytest.approx(20)
    assert any("20" in t.text for t in _textos_do_bloco(d2, e) if t.dxftype() == "MTEXT")


# ---------------------------------------------------------------- (8) atributos lidos do disco


def test_espelhar_insert_com_atributo_por_eixo_inclinado(novo):
    doc, msp = doc_novo()
    b = doc.blocks.new("TOM")
    b.add_line((0, 0), (2, 0))
    b.add_attdef("CIRC", (2.6, 0.1), "1", dxfattribs={"height": 0.3})
    i = msp.add_blockref("TOM", (10, 60))
    i.add_auto_attribs({"CIRC": "7"})
    ctx = novo(doc)  # o projeto lê do disco: a rotação 0 do ATTRIB não vem em dxfattribs()
    for ang in (30, 60):
        c = outro(ctx)
        p2 = [10 * math.cos(math.radians(ang)), 10 * math.sin(math.radians(ang))]
        r = F(c, "espelhar", handles=[h(i)], p1=[0, 0], p2=p2)
        a = est(c, r["handles_novos"][-1]).attribs[0]
        esperado = (2 * ang + 90) % 180 - 90  # direção da base espelhada, legível
        assert a.dxf.rotation == pytest.approx(esperado, abs=1e-6)


# ---------------------------------------------------------------- (9) elipse espelhada


def test_elipse_espelhada_tem_geometria_certa(novo):
    doc, msp = doc_novo()
    e = msp.add_ellipse((10, 50), major_axis=(4, 1), ratio=0.5, start_param=0.3, end_param=2.0)
    ctx = novo(doc)
    r = F(ctx, "espelhar", handles=[h(e)], p1=[50, 0], p2=[50, 10])
    n = est(ctx, r["handles_novos"][-1])
    assert tuple(n.dxf.extrusion) == (0, 0, 1)
    g = geometria(n)
    c, ax, rr = g["centro"], g["eixo_maior"], g["razao"]
    menor = (-ax[1] * rr, ax[0] * rr)
    for k in range(11):
        t = g["param_inicial"] + (g["param_final"] - g["param_inicial"]) * k / 10
        p = (c[0] + ax[0] * math.cos(t) + menor[0] * math.sin(t), c[1] + ax[1] * math.cos(t) + menor[1] * math.sin(t))
        espelho = (100 - p[0], p[1])
        assert min(math.dist(espelho, (v.x, v.y)) for v in e.flattening(0.0005)) < 0.05


# ---------------------------------------------------------------- (10, 22) hachura de entidades


def test_hachurar_circulo_e_recusar_spline_aberta(novo):
    doc, msp = doc_novo()
    c = msp.add_circle((0, 0), 5)
    sp = msp.add_spline([(0, 0), (3, 3), (6, 0)])
    ctx = novo(doc)
    r = F(ctx, "hachurar", handles=[h(c)])
    assert area_hachura(est(ctx, r["handles_novos"][-1])) == pytest.approx(math.pi * 25, rel=1e-2)
    with pytest.raises(ErroFerramenta, match="não é fechada"):
        F(outro(ctx), "hachurar", handles=[h(sp)])
    with pytest.raises(ErroFerramenta, match="não tem área"):
        F(outro(ctx), "hachurar", pontos=[[0, 0], [1, 0], [2, 0]])


# ---------------------------------------------------------------- (11) seleção pela forma real


def test_selecao_usa_a_forma_real(novo):
    doc, msp = doc_novo()
    dentro = msp.add_line((-9, -1), (-1, -9))  # inteira no círculo r=10, caixa não
    arco = msp.add_arc((0, 0), 9, 200, 250)
    fora = msp.add_line((4, 13), (13, 4))  # caixa toca o círculo, a linha não
    hach = msp.add_hatch()
    hach.paths.add_polyline_path([(-50, -50), (50, -50), (50, 50), (-50, 50)], is_closed=True)
    hach.paths.add_polyline_path([(-20, -20), (20, -20), (20, 20), (-20, 20)], is_closed=True, flags=16)
    ctx = novo(doc)
    ctx.extras["marcacoes"] = [{"id": "m1", "tipo": "circulo", "pontos": [[0, 0], [10, 0]]}]
    r = F(ctx, "selecionar", marcacao="M1", modo="janela")
    assert set(ctx.extras["selecoes"][r["selecao"]]) == {h(dentro), h(arco)}
    r = F(ctx, "selecionar", marcacao="M1", modo="cruzando")
    sel = set(ctx.extras["selecoes"][r["selecao"]])
    assert h(fora) not in sel and h(hach) not in sel  # hachura: a área está toda no furo
    r = F(ctx, "selecionar", x0=-5, y0=-5, x1=5, y1=5, modo="cruzando")
    assert h(hach) not in ctx.extras["selecoes"][r["selecao"]]


def test_selecao_ignora_camadas_desligadas_e_ocultas(novo):
    doc, msp = doc_novo()
    doc.layers.add("DESL").off()
    doc.layers.add("CONG").freeze()
    doc.layers.add("OCULTA")
    a = msp.add_line((0, 0), (1, 1), dxfattribs={"layer": "DESL"})
    b = msp.add_line((0, 0), (1, 1), dxfattribs={"layer": "CONG"})
    c = msp.add_line((0, 0), (1, 1), dxfattribs={"layer": "OCULTA"})
    d = msp.add_line((0, 0), (1, 1))
    ctx = novo(doc)
    r = F(ctx, "selecionar", x0=-1, y0=-1, x1=2, y1=2)
    assert set(ctx.extras["selecoes"][r["selecao"]]) == {h(c), h(d)}
    ctx.extras["camadas_ocultas"] = ["oculta"]
    r = F(ctx, "selecionar", x0=-1, y0=-1, x1=2, y1=2)
    assert ctx.extras["selecoes"][r["selecao"]] == [h(d)]
    del a, b


def test_selecionar_usa_o_modo_da_marcacao(novo):
    doc, msp = doc_novo()
    meio = msp.add_line((-5, 0), (5, 0))  # cruza a borda
    ctx = novo(doc)
    ctx.extras["marcacoes"] = [Marcacao(id="m", tipo="retangulo", pontos=[(0, -1), (10, 1)], modo="cruzando")]
    r = F(ctx, "selecionar", marcacao="M1")
    assert r["modo"] == "cruzando" and ctx.extras["selecoes"][r["selecao"]] == [h(meio)]


# ---------------------------------------------------------------- (12, 13) vértices e larguras


def test_larguras_por_vertice_sobrevivem(novo):
    doc, msp = doc_novo()
    w = msp.add_lwpolyline([(0, 0, 0.5, 1, 0), (10, 0, 1, 2, 0), (20, 0, 0, 0, 0)], format="xyseb")
    corte = msp.add_line((5, -1), (5, 1))
    ctx = novo(doc)
    c = outro(ctx)
    F(c, "editar_vertices", handle=h(w), acao="mover", indice=2, ponto=[25, 0])
    assert [tuple(p) for p in est(c, h(w)).get_points("se")][:2] == [(0.5, 1), (1, 2)]
    c = outro(ctx)
    F(c, "editar_vertices", handle=h(w), acao="inserir", indice=0, ponto=[5, 1])
    assert [tuple(p) for p in est(c, h(w)).get_points("se")][:3] == [(0.5, 0.75), (0.75, 1), (1, 2)]
    c = outro(ctx)
    F(c, "aparar", handle=h(w), ponto=[2, 0], arestas=[h(corte)])
    ws = [tuple(p) for p in est(c, h(w)).get_points("se")]
    assert ws[0] == pytest.approx((0.75, 1)) and ws[1] == pytest.approx((1, 2))


def test_editar_vertices_casos_de_borda(novo):
    doc, msp = doc_novo()
    dup = msp.add_lwpolyline([(0, 0), (0, 0), (10, 0), (10, 10), (20, 10)])
    arcf = msp.add_lwpolyline([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0.5)], format="xyb", close=True)
    ctx = novo(doc)
    c = outro(ctx)
    r = F(c, "editar_vertices", handle=h(dup), acao="inserir", ponto=[15, 10.5])
    assert r["feito"].endswith("3")
    assert geometria(est(c, h(dup)))["pontos"][4] == [15.0, 10.5]
    c = outro(ctx)
    F(c, "editar_vertices", handle=h(arcf), acao="remover", indice=0)
    assert not any(geometria(est(c, h(arcf))).get("bulges") or [])
    c = outro(ctx)
    F(c, "editar_vertices", handle=h(arcf), acao="remover", indice=1)
    with pytest.raises(ErroFerramenta, match="menos de 3"):
        F(c, "editar_vertices", handle=h(arcf), acao="remover", indice=1)


# ---------------------------------------------------------------- (14) NaN/inf e exceções


@pytest.mark.parametrize(
    "nome,args",
    [
        ("medir", {"pontos": [[0, 0], [float("nan"), 1]]}),
        ("selecionar", {"x0": float("-inf"), "y0": 0, "x1": 1, "y1": 1}),
        ("ver_regiao", {"x0": float("nan"), "y0": 0, "x1": 1, "y1": 1}),
        ("contar_semelhantes", {"regiao": [float("nan"), 0, 1, 1]}),
        ("aparar", {"handle": "1", "ponto": [float("nan"), 0]}),
    ],
)
def test_numeros_nao_finitos_viram_erro_claro(novo, nome, args):
    doc, msp = doc_novo()
    msp.add_line((0, 0), (1, 0))
    ctx = novo(doc)
    with pytest.raises(ErroFerramenta, match="infinito ou NaN"):
        F(ctx, nome, **args)


def test_concordar_ponto_curto_e_erro_claro(novo):
    doc, msp = doc_novo()
    a = msp.add_line((0, 0), (10, 0))
    b = msp.add_line((10, 0), (10, 10))
    ctx = novo(doc)
    with pytest.raises(ErroFerramenta, match=r"\[x, y\]"):
        F(ctx, "concordar", handles=[h(a), h(b)], raio=1, pontos=[[5]])


def test_endpoint_ferramenta_excecao_inesperada_vira_400(dados_tmp, planta_dxf, monkeypatch):
    from fastapi.testclient import TestClient

    from cad_ia.app import app

    cliente = TestClient(app)
    with open(planta_dxf, "rb") as f:
        pid = cliente.post("/api/projetos", files={"arquivo": ("p.dxf", f, "application/dxf")}).json()["id"]

    def quebra(ctx, entrada):
        raise IndexError("list index out of range")

    monkeypatch.setattr(REG["medir"], "funcao", quebra)
    r = cliente.post(f"/api/projetos/{pid}/ferramentas/medir", json={"argumentos": {"pontos": [[0, 0], [1, 1]]}})
    assert r.status_code == 400 and "medir" in r.text


# ---------------------------------------------------------------- (15) estender sem arestas


def test_estender_acha_limite_longe_sem_arestas(novo):
    doc, msp = doc_novo()
    perto = msp.add_line((0, 0), (5, 0))
    msp.add_line((10, -5), (10, 5))
    longe = msp.add_line((400, 0), (401, 0))
    msp.add_line((500, -5), (500, 5))
    circ_l = msp.add_line((600, 0), (605, 0))
    msp.add_circle((620, 0), 3)
    poli = msp.add_lwpolyline([(300, 0), (305, 0), (305, 5)])
    msp.add_line((295, 20), (315, 20))
    ctx = novo(doc)
    casos = [(perto, [4, 0], [10, 0]), (longe, [401, 0], [500, 0]), (circ_l, [605, 0], [617, 0])]
    for e, q, fim in casos:
        c = outro(ctx)
        F(c, "estender", handle=h(e), ponto=q)
        assert geometria(est(c, h(e)))["fim"] == pytest.approx(fim)
    c = outro(ctx)
    F(c, "estender", handle=h(poli), ponto=[305, 5])
    assert geometria(est(c, h(poli)))["pontos"][-1] == pytest.approx([305, 20])
    with pytest.raises(ErroFerramenta, match="prolongamento") as ex:
        F(outro(ctx), "estender", handle=h(perto), ponto=[1, 0])
    assert "informadas" not in str(ex.value)


def test_aparar_sem_arestas_mensagem_certa(novo):
    doc, msp = doc_novo()
    solta = msp.add_line((300, 0), (310, 0))
    ctx = novo(doc)
    with pytest.raises(ErroFerramenta) as ex:
        F(ctx, "aparar", handle=h(solta), ponto=[305, 0])
    assert "informadas" not in str(ex.value)


# ---------------------------------------------------------------- (16) escala padrão da hachura


def test_escala_padrao_da_hachura_pelo_tamanho(novo):
    doc, msp = doc_novo()  # metros
    pl = msp.add_lwpolyline([(0, 0), (4, 0), (4, 3), (0, 3)], close=True)
    ctx = novo(doc)
    r = F(ctx, "hachurar", handles=[h(pl)], padrao="ANSI31")
    n = est(ctx, r["handles_novos"][-1])
    ox, oy = n.pattern.lines[0].offset
    espacamento = math.hypot(ox, oy)
    assert 3 / 60 < espacamento < 3 / 8  # ~20 linhas no menor lado, não 3,175 m


# ---------------------------------------------------------------- (17) matriz polar


@pytest.mark.parametrize("total", [0, 720])
def test_matriz_polar_angulo_invalido(novo, total):
    doc, msp = doc_novo()
    a = msp.add_line((10, 0), (12, 0))
    ctx = novo(doc)
    with pytest.raises(ErroFerramenta, match="angulo_total"):
        F(ctx, "matriz_polar", handles=[h(a)], centro=[0, 0], quantidade=3, angulo_total=total)


# ---------------------------------------------------------------- (18) medir


def test_medir_area_de_oito_e_aberta_fechada_por_ponto(novo):
    doc, msp = doc_novo()
    oito = msp.add_lwpolyline([(0, 0), (10, 10), (10, 0), (0, 10)], close=True)
    aberta = msp.add_lwpolyline([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
    ctx = novo(doc)
    r = F(ctx, "medir", handles=[h(oito), h(aberta)])
    e8, ea = r["entidades"]
    assert e8["area"] == pytest.approx(50) and "aviso" in e8
    assert ea["area"] == pytest.approx(100)


# ---------------------------------------------------------------- (19) propriedades na recriação


def test_aparar_circulo_mantem_tipo_de_linha_e_espessura(novo):
    doc, msp = doc_novo()
    c = msp.add_circle((50, 0), 5, dxfattribs={"linetype": "DASHED", "lineweight": 35, "ltscale": 2.0})
    msp.add_line((50, -10), (50, 10))
    ctx = novo(doc)
    r = F(ctx, "aparar", handle=h(c), ponto=[55, 0])
    arco = est(ctx, r["handles_novos"][-1])
    assert arco.dxftype() == "ARC"
    assert (arco.dxf.linetype, arco.dxf.lineweight, arco.dxf.ltscale) == ("DASHED", 35, 2.0)


# ---------------------------------------------------------------- (20) concordar polilinha aberta


def test_concordar_polilinha_aberta_usa_o_trecho_da_ponta_inteiro(novo):
    doc, msp = doc_novo()
    p = msp.add_lwpolyline([(700, 0), (702, 0), (702, 10)])
    ctx = novo(doc)
    r = F(ctx, "concordar", handles=[h(p)], raio=1.5)
    assert r["feito"].startswith("1 canto")


# ---------------------------------------------------------------- (21) cotar


def test_cotar_validacoes(novo):
    doc, msp = doc_novo()
    arco = msp.add_arc((0, 0), 5, 100, 160)
    ctx = novo(doc)
    with pytest.raises(ErroFerramenta, match="mediria 0"):
        F(outro(ctx), "cotar", tipo="horizontal", p1=[0, 0], p2=[0, 5], posicao=[2, 1])
    c = outro(ctx)
    F(c, "cotar", tipo="raio", handle=h(arco))
    g = c.rascunho.operacoes[-1].entidade.geometria
    assert g["angulo"] == pytest.approx(130)


# ---------------------------------------------------------------- adendo (5, 7): TEXT com extrusão e escala de INSERT


def test_texto_com_extrusao_invertida_nao_pula(novo):
    doc, msp = doc_novo()
    t = msp.add_text("A", height=1, dxfattribs={"insert": (-5, 2), "extrusion": (0, 0, -1)})
    ctx = novo(doc)
    ctx.rascunho.operacoes.append(OpModificar(handle=h(t), alteracoes={"geometria": {"altura": 2}}))
    g = geometria(est(ctx, h(t)))
    assert g["ponto"] == pytest.approx([5, 2]) and g["altura"] == 2


def test_escala_de_insert_como_lista_leva_os_atributos(novo):
    doc, msp = doc_novo()
    b = doc.blocks.new("TOM")
    b.add_line((0, 0), (2, 0))
    b.add_attdef("CIRC", (2.6, 0.1), "1", dxfattribs={"height": 0.3})
    i = msp.add_blockref("TOM", (10, 60), dxfattribs={"rotation": 30})
    i.add_auto_attribs({"CIRC": "7"})
    ctx = novo(doc)
    ctx.rascunho.operacoes.append(OpModificar(handle=h(i), alteracoes={"geometria": {"escala": [3, 3]}}))
    n = est(ctx, h(i))
    assert (n.dxf.xscale, n.dxf.yscale) == pytest.approx((3, 3))
    assert n.dxf.rotation == pytest.approx(30)
    assert n.attribs[0].dxf.height == pytest.approx(0.9)


# ---------------------------------------------------------------- MTEXT: alterar_texto preserva formatação


def test_alterar_texto_mtext_preserva_formatacao(novo):
    from cad_ia.alteracoes.operacoes import mtext_com_formatacao

    assert mtext_com_formatacao(r"{\fArial|b1;PROJETO} \PELÉTRICO", "PROJETO EXECUTIVO \nELÉTRICO") == (
        r"{\fArial|b1;PROJETO EXECUTIVO} \PELÉTRICO"
    )
    assert mtext_com_formatacao(r"\H2.5x;\C1;Texto\P{\LSub}", "Novo\nSub") == r"\H2.5x;\C1;Novo\P{\LSub}"
    assert mtext_com_formatacao("ABC", "X\nY") == r"X\PY"
    doc, msp = doc_novo()
    m = msp.add_mtext(r"{\fArial|b1;PROJETO} \PELÉTRICO", dxfattribs={"insert": (0, 0), "char_height": 1})
    ctx = novo(doc)
    F(ctx, "alterar_texto", handle=h(m), texto="ANTEPROJETO \nELÉTRICO")
    assert est(ctx, h(m)).text == r"{\fArial|b1;ANTEPROJETO} \PELÉTRICO"


# ---------------------------------------------------------------- IA: pré-seleção, atalho, catálogo


def test_preselecao_respeita_modo_ocultas_e_teto_da_seta(novo):
    from cad_ia.ia.contexto import preselecionar

    doc, msp = doc_novo()
    doc.layers.add("OCULTA")
    meio = msp.add_line((-5, 0), (5, 0))
    oculta = msp.add_line((1, 0.2), (2, 0.2), dxfattribs={"layer": "OCULTA"})
    msp.add_text("T", height=0.25, dxfattribs={"insert": (100, 100)})
    perto = msp.add_circle((50, 0), 0.2)
    longe = msp.add_circle((50, 3), 0.2)  # dentro de 15% de uma seta de 30, fora de 3x a altura de texto
    ctx = novo(doc)
    d = abrir_documento(ctx.projeto_id, 1)
    marc = Marcacao(id="a", tipo="retangulo", pontos=[(0, -1), (10, 1)], modo="cruzando")
    p = preselecionar(d, [marc], ["oculta"])[0]
    assert p.modo == "cruzando" and p.handles == [h(meio)]
    seta = Marcacao(id="s", tipo="seta", pontos=[(50, 0), (80, 0)])
    p = preselecionar(d, [seta])[0]
    assert h(perto) in p.handles and h(longe) not in p.handles
    del oculta


def test_atalho_apagar_nao_dispara_em_pergunta():
    from cad_ia.ia.orquestrador import e_comando_apagar

    assert e_comando_apagar("apague isso") and e_comando_apagar("pode apagar")
    assert not e_comando_apagar("apague isso?") and not e_comando_apagar("pode apagar?")


def test_descricao_de_usar_ferramentas_diz_que_chama_direto():
    from cad_ia.ia.catalogo import NOME_META, Catalogo, separar_ferramentas

    cat = Catalogo(REG, separar_ferramentas(REG, "x")[0], definicoes_no_resultado=False)
    meta = cat.obter(NOME_META)
    assert "próxima resposta" not in meta.descricao and "pelo nome" in meta.descricao
