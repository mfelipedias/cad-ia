"""Fase 2 do plano-eficiencia: geometria de alto nível (aproximar, alinhar, deslocar, distribuir,
medir_distancia, grudar), objetos, conexões, checagem determinística, com_previa e imagem inicial.
Sem modelo de IA."""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import aceitar_proposta
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad import geometria_alto_nivel as gan
from cad_ia.ferramentas_cad.checagem import Estado, simulacao
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia.orquestrador import Orquestrador
from cad_ia.modelos import Marcacao, NovoPedido

from tests.test_ia import ProvedorRoteirizado

SENO = math.sin(math.radians(16))
COS = math.cos(math.radians(16))
AMOSTRA = Path(__file__).resolve().parents[2] / "amostras" / "sintetica" / "planta-eletrica.dxf"


def _y_muro(x: float) -> float:
    return x * math.tan(math.radians(16))


def _desenho(caminho: Path, n_postes: int = 4) -> Path:
    """Muro inclinado 16° (LINE em MURO) e `n_postes` postes (INSERT com rótulo TEXT) acima dele,
    cada um com um eletroduto vertical (LINE) saindo do centro e um trecho horizontal ligando-os."""
    doc = ezdxf.new("R2018", setup=True, units=6)
    for nome in ("MURO", "POSTE", "ELETRODUTO", "TEXTO"):
        doc.layers.add(nome)
    b = doc.blocks.new("POSTE")
    b.add_circle((0, 0), 0.2)
    b.add_line((-0.2, 0), (0.2, 0))
    msp = doc.modelspace()
    msp.add_line((0, 0), (30, _y_muro(30)), dxfattribs={"layer": "MURO"})
    for i in range(n_postes):
        x = 4.0 + 5.0 * i
        y = _y_muro(x) + 2.0 + 0.5 * i  # cada um a uma distância diferente do muro
        msp.add_blockref("POSTE", (x, y), dxfattribs={"layer": "POSTE"})
        msp.add_text(f"P{i + 1}", height=0.15, dxfattribs={"layer": "TEXTO", "insert": (x + 0.35, y + 0.25)})
        msp.add_line((x, y), (x, y + 3.0), dxfattribs={"layer": "ELETRODUTO"})  # vertical, sai do poste
    for i in range(n_postes - 1):  # trecho horizontal entre as pontas de cima
        x0, x1 = 4.0 + 5.0 * i, 4.0 + 5.0 * (i + 1)
        msp.add_line((x0, _y_muro(x0) + 2.0 + 0.5 * i + 3.0), (x1, _y_muro(x1) + 2.0 + 0.5 * (i + 1) + 3.0), dxfattribs={"layer": "ELETRODUTO"})
    doc.saveas(caminho)
    return caminho


@pytest.fixture
def proj(dados_tmp, tmp_path):
    return arm.importar_projeto(_desenho(tmp_path / "muro.dxf"), "muro.dxf", nome="Muro")


@pytest.fixture
def ctx(proj):
    return Contexto(proj.id, 1, arm.nova_proposta(proj.id, "teste"), extras={})


@pytest.fixture
def F():
    reg = carregar_ferramentas()
    return lambda ctx, nome, **a: reg[nome].chamar(ctx, a)


def _postes(ctx, F) -> str:
    """Conjunto com os postes e rótulos (sem muro nem eletrodutos)."""
    todos = F(ctx, "buscar", camada="POSTE")["conjunto"]
    textos = F(ctx, "buscar", camada="TEXTO")["conjunto"]
    return F(ctx, "combinar_selecao", base=todos, uniao=[textos])["conjunto"]


def _muro_linhas(ctx):
    doc = abrir_documento(ctx.projeto_id, ctx.versao_base)
    est = Estado(doc, simulacao(ctx))
    hs, _ = doc.buscar_handles(None, "MURO", None, None, None, None)
    return est, gan.linhas_da_referencia(est, hs)


def _distancias_postes(ctx) -> list[float]:
    est, muro = _muro_linhas(ctx)
    doc = est.doc
    hs, _ = doc.buscar_handles(None, "POSTE", None, None, None, None)
    return [gan.pegada(est, h).distance(muro) for h in hs]


# ---------------------------------------------------------------- aproximar


def test_aproximar_cada_um_com_muro_inclinado_deixa_todos_na_folga(ctx, F):
    antes = _distancias_postes(ctx)
    assert max(antes) - min(antes) > 1.0
    sel = _postes(ctx, F)
    r = F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.05)
    assert r["ok"] and "handles" not in json.dumps(r)
    depois = _distancias_postes(ctx)
    assert all(abs(d - 0.05) < 1e-6 for d in depois), depois
    assert r["distancia_final"] == "0.05"
    # o deslocamento é perpendicular ao muro (nenhuma componente ao longo dele)
    ops = ctx.rascunho.operacoes
    for op in ops:
        along = op.dx * COS + op.dy * SENO
        assert abs(along) < 1e-6
    # postes e rótulos andam juntos: um OpTransformar por deslocamento distinto, 8 entidades no total
    assert sum(len(op.handles) for op in ops) == 8


def test_aproximar_rigido_usa_um_deslocamento_e_encosta_o_primeiro(ctx, F):
    sel = _postes(ctx, F)
    F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, modo="rigido")
    ops = ctx.rascunho.operacoes
    assert len(ops) == 1 and len(ops[0].handles) == 8
    depois = sorted(_distancias_postes(ctx))
    assert abs(depois[0]) < 1e-6 and depois[-1] > 1.0  # o mais perto encosta; os outros mantêm o espaçamento


def test_aproximar_lado_oposto_passa_para_o_outro_lado(ctx, F):
    sel = _postes(ctx, F)
    F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.1, lado="oposto")
    est, muro = _muro_linhas(ctx)
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    for h in hs:
        c = est.caixa(h)
        cy = (c[1] + c[3]) / 2
        cx = (c[0] + c[2]) / 2
        assert cy < _y_muro(cx)  # agora abaixo do muro
        assert abs(gan.pegada(est, h).distance(muro) - 0.1) < 1e-6


def test_aproximar_ja_na_folga_nao_cria_operacao(ctx, F):
    sel = _postes(ctx, F)
    F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.05)
    n = len(ctx.rascunho.operacoes)
    r = F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.05)
    assert len(ctx.rascunho.operacoes) == n and "nada a mover" in r["feito"]


def test_referencia_invalida_explica(ctx, F):
    with pytest.raises(ErroFerramenta, match="não é conjunto, handle nem camada"):
        F(ctx, "aproximar", selecao=_postes(ctx, F), referencia="NAOEXISTE")


# ---------------------------------------------------------------- objetos


def test_objetos_agrupam_simbolo_e_rotulo_e_podem_ser_desligados(ctx):
    doc = abrir_documento(ctx.projeto_id, 1)
    est = Estado(doc, None)
    hs, _ = doc.buscar_handles(None, "POSTE", None, None, None, None)
    ts, _ = doc.buscar_handles(None, "TEXTO", None, None, None, None)
    objs = gan.objetos_do_conjunto(est, hs + ts)
    assert len(objs) == 4 and all(len(o.handles) == 2 and len(o.principais) == 1 for o in objs)
    soltos = gan.objetos_do_conjunto(est, hs + ts, agrupar=False)
    assert len(soltos) == 8


def test_sem_agrupar_o_rotulo_nao_acompanha_o_calculo(ctx, F):
    sel = _postes(ctx, F)
    F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, agrupar=False)
    # cada rótulo (texto) foi aproximado do muro por conta própria: deslocamentos diferentes dos postes
    deltas = {(round(op.dx, 6), round(op.dy, 6)) for op in ctx.rascunho.operacoes}
    assert len(deltas) > 4


# ---------------------------------------------------------------- alinhar


def test_alinhar_por_eixo_centro_e_borda(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    F(ctx, "alinhar", selecao=sel, eixo="y")
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx))
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    ys = [(est.caixa(h)[1] + est.caixa(h)[3]) / 2 for h in hs]
    assert max(ys) - min(ys) < 1e-9
    F(ctx, "alinhar", selecao=sel, eixo="x", modo="borda_min", valor=2.0)
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx))
    assert all(abs(est.caixa(h)[0] - 2.0) < 1e-9 for h in hs)


def test_alinhar_paralelo_a_referencia_inclinada_depois_dela(ctx, F):
    sel = _postes(ctx, F)
    F(ctx, "alinhar", selecao=sel, eixo="paralelo", referencia="MURO", distancia=0.3, lado="oposto")
    assert all(abs(d - 0.3) < 1e-6 for d in _distancias_postes(ctx))
    est, _ = _muro_linhas(ctx)
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    assert all((est.caixa(h)[1] + est.caixa(h)[3]) / 2 < _y_muro((est.caixa(h)[0] + est.caixa(h)[2]) / 2) for h in hs)


def test_alinhar_paralelo_sem_distancia_usa_a_media(ctx, F):
    antes = _distancias_postes(ctx)
    F(ctx, "alinhar", selecao=_postes(ctx, F), eixo="paralelo", referencia="MURO")
    depois = _distancias_postes(ctx)
    media = sum(antes) / len(antes)
    assert all(abs(d - media) < 1e-6 for d in depois)


# ---------------------------------------------------------------- deslocar / distribuir / medir / grudar


def test_deslocar_perpendicular_e_ao_longo(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    antes = _distancias_postes(ctx)
    F(ctx, "deslocar", selecao=sel, distancia=1.0, direcao="perpendicular", referencia="MURO")
    depois = _distancias_postes(ctx)
    # + é a esquerda do muro (o lado onde os postes estão): afastam 1.0
    assert all(abs((d1 - d0) - 1.0) < 1e-6 for d0, d1 in zip(antes, depois))
    n = len(ctx.rascunho.operacoes)
    F(ctx, "deslocar", selecao=sel, distancia=2.0, direcao="ao_longo", referencia="MURO")
    op = ctx.rascunho.operacoes[n]
    assert abs(op.dx - 2.0 * COS) < 1e-6 and abs(op.dy - 2.0 * SENO) < 1e-6
    assert all(abs(d1 - d2) < 1e-6 for d1, d2 in zip(depois, _distancias_postes(ctx)))  # distância ao muro não muda


def test_deslocar_afastando_aproximando_angulo_e_vetor(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    F(ctx, "deslocar", selecao=sel, distancia=0.5, direcao="aproximando", referencia="MURO")
    a = _distancias_postes(ctx)
    F(ctx, "deslocar", selecao=sel, distancia=0.5, direcao="afastando", referencia="MURO")
    b = _distancias_postes(ctx)
    assert all(abs(y - x - 0.5) < 1e-6 for x, y in zip(a, b))
    n = len(ctx.rascunho.operacoes)
    F(ctx, "deslocar", selecao=sel, distancia=2, angulo=90)
    F(ctx, "deslocar", selecao=sel, distancia=3, vetor=[5, 0])
    o1, o2 = ctx.rascunho.operacoes[n], ctx.rascunho.operacoes[n + 1]
    assert (round(o1.dx, 9), round(o1.dy, 9)) == (0, 2) and (round(o2.dx, 9), round(o2.dy, 9)) == (3, 0)
    with pytest.raises(ErroFerramenta, match="exatamente uma direção"):
        F(ctx, "deslocar", selecao=sel, distancia=1)
    with pytest.raises(ErroFerramenta, match="precisa de 'referencia'"):
        F(ctx, "deslocar", selecao=sel, distancia=1, direcao="afastando")


def test_distribuir_entre_pontos_e_ao_longo_de_linha(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    F(ctx, "distribuir", selecao=sel, de=[0, 0], ate=[30, 0])
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx))
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    xs = sorted((est.caixa(h)[0] + est.caixa(h)[2]) / 2 for h in hs)
    assert xs == pytest.approx([0, 10, 20, 30], abs=1e-6)
    ctx2 = Contexto(ctx.projeto_id, 1, arm.nova_proposta(ctx.projeto_id, "x"), extras={})
    sel2 = F(ctx2, "buscar", camada="POSTE")["conjunto"]
    F(ctx2, "distribuir", selecao=sel2, ao_longo_de="MURO", espacamento=6)
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx2))
    # posição ao longo do muro (projeção no sentido dele): passos de 6, mantendo o afastamento lateral
    ss = sorted(((est.caixa(h)[0] + est.caixa(h)[2]) / 2 * COS + (est.caixa(h)[1] + est.caixa(h)[3]) / 2 * SENO) for h in hs)
    assert [round(b - a, 6) for a, b in zip(ss, ss[1:])] == [6, 6, 6]


def test_medir_distancia_par_e_por_objeto(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "medir_distancia", de=sel, ate="MURO")
    assert r["distancia"] > 0 and abs(r["angulo_da_referencia_graus"] - 16) < 0.01
    # a direção do par de pontos mais próximos é perpendicular ao muro: 16° - 90° = -74°
    assert abs(r["direcao_graus"] - (-74)) < 0.01
    po = F(ctx, "medir_distancia", de=sel, ate="MURO", por_objeto=True)
    assert po["objetos"] == 4 and po["minima"] < po["media"] < po["maxima"]
    assert po["minima"] == pytest.approx(min(_distancias_postes(ctx)), abs=1e-3)


def test_grudar_acha_ponto_notavel_ou_diz_que_nao_ha(ctx, F):
    r = F(ctx, "grudar", ponto=[4.05, _y_muro(4) + 2.04])
    assert r["encontrado"] and r["tipo"] in ("insercao", "centro", "extremidade")
    assert F(ctx, "grudar", ponto=[100, 100], raio=0.5)["encontrado"] is False


# ---------------------------------------------------------------- conexões


def _pontas(ctx, camada: str) -> list[tuple]:
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx))
    hs, _ = est.doc.buscar_handles(None, camada, None, None, None, None)
    return [(h, [tuple(round(v, 6) for v in est.geom(h)[k]) for k in ("inicio", "fim")]) for h in hs if est.tipo(h) == "LINE"]


def test_conexoes_acompanham_o_simbolo_e_a_checagem_conta_os_trechos_inclinados(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, levar_conexoes=True)
    assert r["conexoes_levadas"] == 4
    ck = r["checagem"]
    assert "sobreposi" not in json.dumps(ck) and "soltas" not in json.dumps(ck)
    # os 4 verticais agora têm a ponta de baixo deslocada (inclinados) e os horizontais acompanham
    assert any("inclinados" in a for a in ck["alertas"])
    est = Estado(abrir_documento(ctx.projeto_id, 1), simulacao(ctx))
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    for h in hs:  # as pontas dos eletrodutos continuam dentro da caixa do poste
        c = est.caixa(h)
        n_dentro = 0
        eh, _ = est.doc.buscar_handles(None, "ELETRODUTO", None, None, None, None)
        for e in eh:
            g = est.geom(e)
            for k in ("inicio", "fim"):
                p = g[k]
                if c[0] - 1e-6 <= p[0] <= c[2] + 1e-6 and c[1] - 1e-6 <= p[1] <= c[3] + 1e-6:
                    n_dentro += 1
        assert n_dentro >= 1


def test_sem_levar_conexoes_a_checagem_acusa_pontas_soltas(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "deslocar", selecao=sel, distancia=1.0, angulo=90)
    alertas = r["checagem"]["alertas"]
    assert any("soltas" in a and "não refaça" in a for a in alertas)
    assert "4 ponta" in " ".join(alertas)


def test_mover_com_conexoes(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "mover", selecao=sel, dx=0.0, dy=1.0, levar_conexoes=True)
    assert r["conexoes_levadas"] == 4
    assert all("soltas" not in a for a in r["checagem"]["alertas"])
    mods = [op for op in ctx.rascunho.operacoes if op.op == "modificar"]
    assert len(mods) == 4 and all("geometria" in m.alteracoes for m in mods)


def test_ligacoes_do_conjunto_nao_sao_aproximadas_do_muro(ctx, F):
    """Com levar_conexoes, os eletrodutos que estão no conjunto são ligações, não objetos."""
    amplo = F(ctx, "consultar_regiao", x0=-1, y0=-1, x1=40, y1=20)["conjunto"]
    sem_muro = F(ctx, "combinar_selecao", base=amplo, excluir_camadas=["MURO"])["conjunto"]
    r = F(ctx, "aproximar", selecao=sem_muro, referencia="MURO", folga=0.0, levar_conexoes=True)
    assert r["ligacoes_ignoradas"] == 7
    assert all(abs(d) < 1e-6 for d in _distancias_postes(ctx))


# ---------------------------------------------------------------- checagem


def test_checagem_curta_com_resumo_e_deslocamento(ctx, F):
    sel = _postes(ctx, F)
    r = F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, levar_conexoes=True)
    ck = r["checagem"]
    assert "moveu" in ck["mudou"] and "INSERT" in ck["mudou"] and "deslocamento" in ck
    assert len(json.dumps(ck, ensure_ascii=False)) < 600
    assert len(json.dumps({k: v for k, v in r.items()}, ensure_ascii=False)) < 1200


def test_toda_ferramenta_de_edicao_devolve_checagem(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "alterar_propriedades", selecao=sel, camada="MURO")
    assert "checagem" in r and r["checagem"]["alertas"] == "nenhum"
    r = F(ctx, "inserir_bloco", bloco="POSTE", ponto=[10, 10])
    assert "criou 1" in r["checagem"]["mudou"]


def test_checagem_acusa_sobreposicao_nova(ctx, F):
    hs = F(ctx, "buscar", camada="POSTE")["conjunto"]
    est = Estado(abrir_documento(ctx.projeto_id, 1), None)
    postes, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    a, b = est.caixa(postes[0]), est.caixa(postes[1])
    r = F(ctx, "mover", handles=[postes[0]], dx=b[0] - a[0] + 0.05, dy=b[1] - a[1])
    assert any("sobreposi" in x for x in r["checagem"]["alertas"])


def test_checagem_acusa_item_fora_da_extensao(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "mover", selecao=sel, dx=500, dy=0)
    assert any("extensão" in x for x in r["checagem"]["alertas"])


def test_checagem_de_apagar_em_area_conta_inteiras_e_so_na_borda(ctx, F):
    # janela x 3..8: poste 1 e seu rótulo/eletroduto vertical ficam inteiros dentro; muro e o trecho
    # horizontal só cruzam a borda
    ctx.extras["marcacoes"] = [Marcacao(id="m1", tipo="retangulo", pontos=[(3.0, -1.0), (8.0, 12.0)])]
    so_postes = F(ctx, "selecionar", marcacao="M1", camadas=["POSTE"])["selecao"]
    r = F(ctx, "apagar", selecao=so_postes)
    texto = " ".join(r["checagem"]["alertas"])
    assert "M1: restam 2 inteiras dentro" in texto and "só cruzam a borda" in texto
    # apagando também o rótulo e o eletroduto vertical, só restam os que cruzam a borda
    ctx2 = Contexto(ctx.projeto_id, 1, arm.nova_proposta(ctx.projeto_id, "x"), extras={"marcacoes": ctx.extras["marcacoes"]})
    tudo = F(ctx2, "selecionar", marcacao="M1")["selecao"]
    r2 = F(ctx2, "apagar", selecao=tudo)
    texto2 = " ".join(r2["checagem"]["alertas"])
    assert "restam" not in texto2 and "só cruzam a borda e ficaram" in texto2


def test_com_previa_devolve_imagem_da_regiao_afetada(ctx, F):
    sel = F(ctx, "buscar", camada="POSTE")["conjunto"]
    r = F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, com_previa=True)
    assert base64.b64decode(r["imagem_png_base64"])[:4] == b"\x89PNG"
    assert r["previa"]["regiao"]
    sem = F(ctx, "deslocar", selecao=sel, distancia=0.1, angulo=0)
    assert "imagem_png_base64" not in sem


# ---------------------------------------------------------------- proposta: prévia e aceite


def test_proposta_com_pontas_arrastadas_aplica_e_aceita(ctx, F, proj):
    sel = _postes(ctx, F)
    F(ctx, "aproximar", selecao=sel, referencia="MURO", folga=0.0, levar_conexoes=True)
    from cad_ia.alteracoes import calcular_previa, concluir_rascunho

    ctx.rascunho.descricao = "aproximar do muro"
    p = concluir_rascunho(ctx.rascunho)
    assert p.previa and len(p.previa.modificadas) >= 8
    p, v = aceitar_proposta(p.id)
    assert v.numero == 2
    est = Estado(abrir_documento(proj.id, 2), None)
    muro = gan.linhas_da_referencia(est, est.doc.buscar_handles(None, "MURO", None, None, None, None)[0])
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    assert all(abs(gan.pegada(est, h).distance(muro)) < 1e-6 for h in hs)


# ---------------------------------------------------------------- roteiro: 2 chamadas no máximo


async def test_roteiro_aproxime_estes_postes_do_muro_colado(proj, F):
    # retângulo marcando os postes e rótulos (e o que mais cruzar, mas a pré-seleção é janela)
    ret = Marcacao(id="m1", tipo="retangulo", pontos=[(3.0, 0.5), (22.0, 12.0)])
    prov = ProvedorRoteirizado([
        ("ferramenta", "combinar_selecao", {"base": "S1", "camadas": ["POSTE", "TEXTO"]}),
        ("ferramenta", "aproximar", {"selecao": "S2", "referencia": "MURO", "folga": 0, "levar_conexoes": True}),
        ("texto", "Aproximei os postes do muro, colados."),
    ])
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(proj.id, NovoPedido(texto="aproxime estes postes do muro, colado", marcacoes=[ret], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert [r.erro for r in prov.resultados] == [False, False]
    assert len(prov.resultados) <= 2
    texto = prov.resultados[-1].texto
    assert "checagem" in texto and "alertas" in texto
    p = arm.obter_proposta(final.proposta_id)
    p, v = aceitar_proposta(p.id)
    est = Estado(abrir_documento(proj.id, v.numero), None)
    muro = gan.linhas_da_referencia(est, est.doc.buscar_handles(None, "MURO", None, None, None, None)[0])
    hs, _ = est.doc.buscar_handles(None, "POSTE", None, None, None, None)
    assert all(gan.pegada(est, h).distance(muro) < 1e-6 for h in hs)


async def test_roteiro_direto_com_selecao_pronta_em_uma_chamada(proj):
    ret = Marcacao(id="m1", tipo="retangulo", pontos=[(3.0, 0.5), (22.0, 12.0)])
    prov = ProvedorRoteirizado([
        ("ferramenta", "aproximar", {"selecao": "S1", "referencia": "MURO", "folga": 0.2, "agrupar": True}),
        ("texto", "Pronto."),
    ])
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(proj.id, NovoPedido(texto="aproxime tudo do muro", marcacoes=[ret], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert [r.erro for r in prov.resultados] == [False]


# ---------------------------------------------------------------- planta de amostra


@pytest.mark.skipif(not AMOSTRA.exists(), reason="amostra ausente")
def test_planta_eletrica_de_amostra_deslocar_com_conexoes_e_medir(dados_tmp):
    p = arm.importar_projeto(AMOSTRA, AMOSTRA.name, nome="Amostra")
    ctx = Contexto(p.id, 1, arm.nova_proposta(p.id, "t"), extras={})
    reg = carregar_ferramentas()
    F = lambda nome, **a: reg[nome].chamar(ctx, a)  # noqa: E731
    ext = abrir_documento(p.id).extensao()
    tudo = F("consultar_regiao", x0=ext.x0, y0=ext.y0, x1=ext.x1, y1=ext.y1, tipos=["INSERT"])
    assert tudo["total"] > 3
    paredes = F("buscar", camada="PAREDE*")
    if paredes["total"]:
        m = F("medir_distancia", de=tudo["conjunto"], ate=paredes["conjunto"], por_objeto=True)
        assert m["objetos"] >= 1 and m["minima"] <= m["maxima"]
    r = F("deslocar", selecao=tudo["conjunto"], distancia=0.5, angulo=0, levar_conexoes=True)
    assert r["ok"] and "checagem" in r and len(json.dumps(r["checagem"], ensure_ascii=False)) < 800


# ---------------------------------------------------------------- imagem inicial


def test_criterio_da_imagem_inicial():
    from cad_ia.ia.contexto import PreSelecao, precisa_imagem_inicial

    area = Marcacao(id="a", tipo="retangulo", pontos=[(0, 0), (1, 1)])
    seta = Marcacao(id="b", tipo="seta", pontos=[(0, 0), (1, 1)])
    nota = Marcacao(id="c", tipo="texto", pontos=[(0, 0)], texto="aqui")
    pre = [PreSelecao(indice=1, tipo="retangulo", modo="janela", handles=["1"], tocando=0, sid="S1")]
    vazia = [PreSelecao(indice=1, tipo="retangulo", modo="janela", handles=[], tocando=0)]

    assert precisa_imagem_inicial("apague o que está marcado", [area], pre) is False
    assert precisa_imagem_inicial("troque a camada para ILUMINACAO", [area], pre) is False
    assert precisa_imagem_inicial("mude o circuito para 5", [area], pre) is False
    assert precisa_imagem_inicial("troque o texto 2,5 por 4,0", [area], pre) is False
    assert precisa_imagem_inicial("mude a cor para vermelho", [area], pre) is False
    # espacial, sem marcação, seta, nota de texto, seleção vazia ou ajuste de proposta: com imagem
    assert precisa_imagem_inicial("aproxime do muro", [area], pre) is True
    assert precisa_imagem_inicial("apague e mova para a direita", [area], pre) is True
    assert precisa_imagem_inicial("apague isso", [], []) is True
    assert precisa_imagem_inicial("apague isso", [seta], pre) is True
    assert precisa_imagem_inicial("apague isso", [area, nota], pre) is True
    assert precisa_imagem_inicial("apague isso", [area], vazia) is True
    assert precisa_imagem_inicial("apague isso", [area], pre, ajuste=True) is True


def test_largura_da_imagem_padrao_768_e_configuravel(monkeypatch):
    from cad_ia import config

    assert config.LARGURA_IMAGEM == 768
    monkeypatch.setenv("CAD_IA_LARGURA_IMAGEM", "5000")
    assert config._largura_imagem() == 1600
    monkeypatch.setenv("CAD_IA_LARGURA_IMAGEM", "abc")
    assert config._largura_imagem() == 768
    monkeypatch.setenv("CAD_IA_LARGURA_IMAGEM", "1000")
    assert config._largura_imagem() == 1000
