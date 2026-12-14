"""Ferramentas gerais de CAD (espelhar, escalar, offset, aparar, estender, concordar, matrizes,
cotar, hachurar, medir, vértices, combinar propriedades) e a geometria por trás (curvas)."""

from __future__ import annotations

import math

import pytest

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import aceitar_proposta, concluir_rascunho, simular
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad import curvas as cv
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas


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


def _linha(ctx, F, a, b, camada="0"):
    r = F(ctx, "desenhar_linha", inicio=a, fim=b, camada=camada)
    return r["handles_novos"][-1]


def _estado(ctx, h):
    ap = simular(ctx.rascunho)
    return ap.novos[h] if h in ap.novos else ap.estado[h]


def _aceitar(ctx):
    prop = concluir_rascunho(ctx.rascunho)
    return aceitar_proposta(prop.id)


# ---------------------------------------------------------------- curvas (puro)


def test_curvas_intersecoes_e_area():
    s1 = cv.Seg((0, 0), (10, 0))
    s2 = cv.Seg((5, -5), (5, 5))
    assert cv.intersecoes([s1], [s2], 1e-9) == [(5.0, 0.0)]
    c = cv.Arco((0, 0), 5, 0, 360)
    pts = cv.intersecoes([s1], [c], 1e-9)
    assert len(pts) == 1 and math.isclose(pts[0][0], 5)
    quadrado = cv.caminho_de_polilinha([(0, 0), (2, 0), (2, 2), (0, 2)], None, True)
    assert math.isclose(cv.area(quadrado), 4) and math.isclose(cv.comprimento(quadrado), 8)
    # semicírculo com bulge 1 + diâmetro
    meia = cv.caminho_de_polilinha([(-1, 0), (1, 0)], [1.0, 0.0], True)
    assert math.isclose(cv.area(meia), math.pi / 2, rel_tol=1e-9)
    assert math.isclose(cv.area([c]), math.pi * 25)


def test_curvas_offset_polilinha_com_arco():
    caminho = cv.caminho_de_polilinha([(0, 0), (10, 0), (10, 10)], [0, 0, 0], False)
    novo = cv.offset(caminho, False, 1.0, (5, 1))  # esquerda (lado de dentro do L)
    assert novo[0].p0 == pytest.approx((0, 1))
    assert novo[0].p1 == pytest.approx((9, 1))
    assert novo[1].p1 == pytest.approx((9, 10))
    arco = cv.caminho_de_polilinha([(0, 0), (10, 0)], [1.0, 0], False)  # semicírculo r=5 anti-horário
    fora = cv.offset(arco, False, 1.0, (5, -10))
    assert fora[0].r == pytest.approx(6)


# ---------------------------------------------------------------- transformações


def test_espelhar_copia_texto_legivel(ctx, F, achar):
    doc = abrir_documento(ctx.projeto_id, 1)
    texto = achar(doc, "TEXT", "TEXTOS")
    bloco = achar(doc, "INSERT", bloco="TOMADA")
    r = F(ctx, "espelhar", handles=[texto, bloco], p1=[0, -10], p2=[0, 10])
    assert r["handles_novos"] == ["novo-1", "novo-2"]
    ap = simular(ctx.rascunho)
    t2 = ap.novos["novo-1"]
    assert t2.dxf.text == doc.entidade_dxf(texto).dxf.text
    assert abs(t2.dxf.rotation) < 1e-6  # continua legível
    assert t2.dxf.insert.x < 0  # do outro lado do eixo x=0
    ins = ap.novos["novo-2"]
    assert ins.dxf.xscale < 0 and ins.dxf.yscale > 0
    original = doc.entidade_dxf(bloco).dxf.insert
    assert ins.dxf.insert.x == pytest.approx(-original.x)
    # sem cópia: modifica o original
    F(ctx, "desfazer_operacao")
    F(ctx, "espelhar", handles=[bloco], p1=[0, 0], p2=[1, 0], manter_original=False)
    assert bloco in simular(ctx.rascunho).estado


def test_escalar_e_matrizes(ctx, F):
    h = F(ctx, "desenhar_circulo", centro=[100, 100], raio=1, camada="0")["handles_novos"][0]
    F(ctx, "escalar", handles=[h], fator=2, base=[100, 100])
    assert _estado(ctx, h).dxf.radius == pytest.approx(2)
    r = F(ctx, "matriz_retangular", handles=[h], linhas=2, colunas=3, dx=10, dy=5)
    assert len(r["handles_novos"]) == 5
    centros = sorted((round(_estado(ctx, x).dxf.center.x), round(_estado(ctx, x).dxf.center.y)) for x in r["handles_novos"])
    assert centros == [(100, 105), (110, 100), (110, 105), (120, 100), (120, 105)]
    r = F(ctx, "matriz_polar", handles=[h], centro=[90, 100], quantidade=4)
    assert len(r["handles_novos"]) == 3
    c = _estado(ctx, r["handles_novos"][0]).dxf.center  # 90°
    assert (c.x, c.y) == pytest.approx((90, 110))
    with pytest.raises(ErroFerramenta, match="zero"):
        F(ctx, "matriz_retangular", handles=[h], linhas=1, colunas=3)


# ---------------------------------------------------------------- offset, aparar, estender, concordar


def test_offset_linha_circulo_polilinha(ctx, F, achar):
    h = _linha(ctx, F, [100, 0], [110, 0])
    r = F(ctx, "offset", handle=h, distancia=2, lado=[105, -1])
    e = _estado(ctx, r["handles_novos"][0])
    assert (e.dxf.start.y, e.dxf.end.y) == pytest.approx((-2, -2))
    c = F(ctx, "desenhar_circulo", centro=[200, 0], raio=5, camada="0")["handles_novos"][0]
    r = F(ctx, "offset", handle=c, distancia=1, lado=[200, 1])
    assert _estado(ctx, r["handles_novos"][0]).dxf.radius == pytest.approx(4)
    doc = abrir_documento(ctx.projeto_id, 1)
    parede = achar(doc, "LWPOLYLINE", "PAREDES")  # cômodo 4x3 em (0,0)
    r = F(ctx, "offset", handle=parede, distancia=0.1, lado=[2, 1.5], camada="NOVA")
    nova = _estado(ctx, r["handles_novos"][0])
    pts = [tuple(round(v, 6) for v in p[:2]) for p in nova.get_points()]
    assert pts == [(0.1, 0.1), (3.9, 0.1), (3.9, 2.9), (0.1, 2.9)]
    assert nova.closed and nova.dxf.layer == "NOVA"


def test_aparar_linha_no_meio_e_circulo(ctx, F):
    alvo = _linha(ctx, F, [100, 0], [110, 0])
    c1 = _linha(ctx, F, [103, -1], [103, 1])
    c2 = _linha(ctx, F, [106, -1], [106, 1])
    r = F(ctx, "aparar", handle=alvo, ponto=[104, 0], arestas=[c1, c2])
    assert "2 pedaço" in r["feito"]
    a = _estado(ctx, alvo)
    assert (a.dxf.start.x, a.dxf.end.x) == pytest.approx((100, 103))
    copia = _estado(ctx, r["handles_novos"][0])
    assert (copia.dxf.start.x, copia.dxf.end.x) == pytest.approx((106, 110))
    # aparar a ponta: sobra um pedaço; modo rápido (sem arestas: o que encosta)
    _linha(ctx, F, [101, -1], [101, 1])
    F(ctx, "aparar", handle=alvo, ponto=[100.5, 0])
    a = _estado(ctx, alvo)
    assert (a.dxf.start.x, a.dxf.end.x) == pytest.approx((101, 103))
    # círculo cortado por uma linha que o atravessa vira arco
    circ = F(ctx, "desenhar_circulo", centro=[200, 0], raio=5, camada="0")["handles_novos"][0]
    corte = _linha(ctx, F, [200, -10], [200, 10])
    F(ctx, "aparar", handle=circ, ponto=[195, 0], arestas=[corte])
    ap = simular(ctx.rascunho)
    assert ap.novos[circ] is None  # o círculo saiu
    arco = [e for e in ap.novos.values() if e is not None and e.dxftype() == "ARC"][-1]
    assert (arco.dxf.start_angle % 360, arco.dxf.end_angle % 360) == pytest.approx((270, 90))
    with pytest.raises(ErroFerramenta, match="nenhuma"):
        solta = _linha(ctx, F, [300, 0], [310, 0])
        F(ctx, "aparar", handle=solta, ponto=[305, 0], arestas=[corte])


def test_estender_linha_e_arco(ctx, F):
    h = _linha(ctx, F, [100, 0], [105, 0])
    limite = _linha(ctx, F, [110, -5], [110, 5])
    r = F(ctx, "estender", handle=h, ponto=[104, 0], arestas=[limite])
    assert r["feito"].endswith("(fim)")
    assert _estado(ctx, h).dxf.end.x == pytest.approx(110)
    arco = F(ctx, "desenhar_arco", centro=[200, 0], raio=5, angulo_inicial=0, angulo_final=45, camada="0")["handles_novos"][0]
    lim2 = _linha(ctx, F, [190, 0], [210, 10])  # passa pelo círculo em algum ângulo > 45
    F(ctx, "estender", handle=arco, ponto=[203.5, 3.5], arestas=[lim2])
    a = _estado(ctx, arco)
    assert a.dxf.end_angle > 45
    p = (200 + 5 * math.cos(math.radians(a.dxf.end_angle)), 5 * math.sin(math.radians(a.dxf.end_angle)))
    assert abs((p[1] - 0) - 0.5 * (p[0] - 190)) < 1e-6  # o fim caiu na reta y = (x-190)/2
    with pytest.raises(ErroFerramenta, match="prolongamento"):
        F(ctx, "estender", handle=h, ponto=[100, 0], arestas=[limite])


def test_concordar_linhas_e_polilinha(ctx, F):
    a = _linha(ctx, F, [0, 100], [10, 100])
    b = _linha(ctx, F, [12, 102], [12, 110])
    r = F(ctx, "concordar", handles=[a, b], raio=0)
    assert "canto vivo" in r["feito"]
    assert (_estado(ctx, a).dxf.end.x, _estado(ctx, b).dxf.start.y) == pytest.approx((12, 100))
    F(ctx, "desfazer_operacao")
    r = F(ctx, "concordar", handles=[a, b], raio=1)
    arco = _estado(ctx, r["handles_novos"][0])
    assert arco.dxf.radius == pytest.approx(1)
    assert (arco.dxf.center.x, arco.dxf.center.y) == pytest.approx((11, 101))
    assert _estado(ctx, a).dxf.end.x == pytest.approx(11)
    assert _estado(ctx, b).dxf.start.y == pytest.approx(101)
    p = F(ctx, "desenhar_polilinha", pontos=[[0, 0], [10, 0], [10, 10]], camada="0")["handles_novos"][0]
    r = F(ctx, "concordar", handles=[p], raio=2)
    pl = _estado(ctx, p)
    assert len(pl) == 4 and "1 canto" in r["feito"]
    assert pl.get_points()[1][4] == pytest.approx(math.tan(math.pi / 8))
    with pytest.raises(ErroFerramenta, match="paralelas"):
        c = _linha(ctx, F, [0, 200], [10, 200])
        d = _linha(ctx, F, [0, 201], [10, 201])
        F(ctx, "concordar", handles=[c, d], raio=1)


# ---------------------------------------------------------------- vértices e propriedades


def test_editar_vertices(ctx, F):
    p = F(ctx, "desenhar_polilinha", pontos=[[0, 0], [10, 0], [10, 10]], camada="0")["handles_novos"][0]
    F(ctx, "editar_vertices", handle=p, acao="inserir", ponto=[5, 1])
    assert [tuple(v[:2]) for v in _estado(ctx, p).get_points()] == [(0, 0), (5, 1), (10, 0), (10, 10)]
    F(ctx, "editar_vertices", handle=p, acao="mover", indice=1, ponto=[5, 0])
    F(ctx, "editar_vertices", handle=p, acao="remover", perto=[5.1, 0.1])
    assert [tuple(v[:2]) for v in _estado(ctx, p).get_points()] == [(0, 0), (10, 0), (10, 10)]
    with pytest.raises(ErroFerramenta, match="menos de 2"):
        F(ctx, "editar_vertices", handle=p, acao="remover", indice=0)
        F(ctx, "editar_vertices", handle=p, acao="remover", indice=0)


def test_combinar_propriedades(ctx, F, achar):
    doc = abrir_documento(ctx.projeto_id, 1)
    origem = achar(doc, "LWPOLYLINE", "PAREDES")
    alvo = achar(doc, "LINE", "ELETRODUTOS")
    F(ctx, "combinar_propriedades", origem=origem, handles=[alvo, origem], propriedades=["camada"])
    ops = ctx.rascunho.operacoes
    assert len(ops) == 1 and ops[0].handle == alvo and ops[0].alteracoes == {"camada": "PAREDES"}


# ---------------------------------------------------------------- cota, hachura, medir


def test_cotar_e_aceitar(ctx, F):
    c = F(ctx, "desenhar_circulo", centro=[50, 50], raio=2, camada="0")["handles_novos"][0]
    F(ctx, "cotar", tipo="horizontal", p1=[0, 0], p2=[4, 0], posicao=[2, -1])
    F(ctx, "cotar", tipo="vertical", p1=[0, 0], p2=[0, 3], posicao=[-1, 1.5])
    F(ctx, "cotar", tipo="alinhada", p1=[0, 0], p2=[4, 3], posicao=[1, 2])
    F(ctx, "cotar", tipo="diametro", handle=c)
    previa = simular(ctx.rascunho).previa()
    cotas = [e for e in previa.adicionadas if e.tipo == "DIMENSION"]
    assert len(cotas) == 4 and all(e.camada == "TEXTOS" for e in cotas)  # camada das cotas existentes
    _prop, versao = _aceitar(ctx)
    doc = abrir_documento(ctx.projeto_id, versao.numero)
    medidas = sorted(round(d.get_measurement(), 6) for d in doc.msp.query("DIMENSION") if d.dxf.layer == "TEXTOS")
    assert 3.0 in medidas and 5.0 in medidas and 4.0 in medidas
    with pytest.raises(ErroFerramenta):
        F(ctx, "cotar", tipo="raio")


def test_hachurar_por_handle_pontos_e_ponto_interno(ctx, F, achar):
    doc = abrir_documento(ctx.projeto_id, 1)
    parede = achar(doc, "LWPOLYLINE", "PAREDES")
    r = F(ctx, "hachurar", handles=[parede], padrao="ANSI31", escala=0.05)
    assert "PAREDES" in r["feito"]
    F(ctx, "hachurar", pontos=[[100, 0], [101, 0], [101, 1]])
    # ponto interno: quatro linhas formando um quadrado
    for a, b in [([200, 0], [210, 0]), ([210, 0], [210, 10]), ([210, 10], [200, 10]), ([200, 10], [200, 0])]:
        _linha(ctx, F, a, b)
    _prop, versao = _aceitar(ctx)
    doc2 = abrir_documento(ctx.projeto_id, versao.numero)
    assert len(doc2.msp.query("HATCH")) == 3
    ctx2 = Contexto(projeto_id=ctx.projeto_id, versao_base=versao.numero, rascunho=arm.nova_proposta(ctx.projeto_id), extras={})
    F(ctx2, "hachurar", ponto_interno=[205, 5])
    h = simular(ctx2.rascunho).novos["novo-1"]
    from cad_ia.ferramentas_cad.gerais import _area_hachura

    assert _area_hachura(h) == pytest.approx(100)
    with pytest.raises(ErroFerramenta, match="região fechada"):
        F(ctx2, "hachurar", ponto_interno=[5000, 5000])


def test_medir(ctx, F, achar):
    doc = abrir_documento(ctx.projeto_id, 1)
    r = F(ctx, "medir", pontos=[[0, 0], [3, 4]])
    assert r["distancia"] == 5 and r["angulo"] == pytest.approx(53.1301, abs=1e-3)
    parede = achar(doc, "LWPOLYLINE", "PAREDES")
    eletroduto = achar(doc, "LINE", "ELETRODUTOS")
    r = F(ctx, "medir", handles=[parede, eletroduto], intersecoes=True)
    p = next(e for e in r["entidades"] if e["handle"] == parede)
    assert p["area"] == 12 and p["perimetro"] == 14
    assert "total_comprimento" in r
    linha = _linha(ctx, F, [-1, 1], [5, 1])
    r = F(ctx, "medir", handles=[parede, linha], intersecoes=True)
    assert sorted(tuple(i["ponto"]) for i in r["intersecoes"]) == [(0, 1), (4, 1)]


def test_rascunho_com_script_bloqueia_edicao_de_entidade(ctx, F):
    from cad_ia.modelos import OpScript

    ctx.rascunho.operacoes = [OpScript(codigo="pass")]
    with pytest.raises(ErroFerramenta, match="script"):
        F(ctx, "offset", handle="novo-1", distancia=1, lado=[0, 0])
