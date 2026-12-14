"""Modelos do projeto: sugestão, definição por seleção, ocorrências, inserção, percursos, legenda, rotas."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.modelos_projeto import percurso as P
from cad_ia.modelos_projeto import repositorio as R
from cad_ia.modelos_projeto import servico as V
from cad_ia.modelos_projeto.esquema import ModeloPercurso, ModeloSimbolo, detectar_formato

SINTETICA = Path(__file__).resolve().parents[2] / "amostras" / "sintetica" / "planta-eletrica.dxf"


@pytest.fixture
def cliente(dados_tmp):
    from cad_ia.app import app

    return TestClient(app)


@pytest.fixture
def sint(dados_tmp, tmp_path):
    c = tmp_path / "sint.dxf"
    shutil.copy(SINTETICA, c)
    return arm.importar_projeto(c, "sint.dxf", nome="Sintética")


def _poli(msp, pts, camada, **kw):
    return msp.add_lwpolyline(pts, dxfattribs={"layer": camada, **kw})


@pytest.fixture
def calhas(dados_tmp, tmp_path):
    """TUGs (a maioria igual, uma girada), eletroduto, eletrocalhas de 0,2 e 0,1 e uma calha em U."""
    doc = ezdxf.new("R2018", setup=True, units=6)
    for n in ("ELE-TOMADA", "ELETRODUTO", "ELETROCALHA", "TEXTOS", "LEGENDA"):
        doc.layers.add(n)
    b = doc.blocks.new("TUG")
    b.add_circle((0, 0), 0.1)
    b.add_attdef("CIRCUITO", (0.12, 0), "1", dxfattribs={"height": 0.08})
    b.add_attdef("POTENCIA", (0.12, -0.1), "100VA", dxfattribs={"height": 0.08})
    msp = doc.modelspace()
    for i in range(5):
        t = msp.add_blockref("TUG", (i, 0), dxfattribs={"layer": "ELE-TOMADA", "rotation": 90 if i == 4 else 0})
        t.add_auto_attribs({"CIRCUITO": str(i + 1), "POTENCIA": "100VA"})
    msp.add_line((0, 2), (3, 2), dxfattribs={"layer": "ELETRODUTO"})
    msp.add_line((0, 2.5), (3, 2.5), dxfattribs={"layer": "ELETRODUTO"})
    msp.add_text("#2,5", height=0.1, dxfattribs={"layer": "TEXTOS", "insert": (1, 2.15)})
    # eletrocalha 0,2: duas bordas paralelas
    _poli(msp, [(0, 5.1), (4, 5.1)], "ELETROCALHA", linetype="DASHED")
    _poli(msp, [(0, 4.9), (4, 4.9)], "ELETROCALHA", linetype="DASHED")
    # eletrocalha 0,1 (inclinada 45 graus)
    d = 0.05 / math.sqrt(2)
    _poli(msp, [(10 - d, 5 + d), (13 - d, 8 + d)], "ELETROCALHA", linetype="DASHED")
    _poli(msp, [(10 + d, 5 - d), (13 + d, 8 - d)], "ELETROCALHA", linetype="DASHED")
    msp.add_text("LEGENDA-FALSA", height=0.1, dxfattribs={"layer": "TEXTOS", "insert": (20, 20)})
    caminho = tmp_path / "calhas.dxf"
    doc.saveas(caminho)
    return arm.importar_projeto(caminho, "calhas.dxf", nome="Calhas")


def _h(pid, camada=None, tipo=None, bloco=None):
    doc = abrir_documento(pid)
    return [e.dxf.handle for e in doc.doc.modelspace()
            if (camada is None or e.dxf.layer == camada) and (tipo is None or e.dxftype() == tipo)
            and (bloco is None or (e.dxftype() == "INSERT" and e.dxf.name == bloco))]


def _ferr(pid, nome, args, versao=1):
    ctx = Contexto(pid, versao, arm.nova_proposta(pid, "t"), extras={})
    r = carregar_ferramentas()[nome].chamar(ctx, args)
    return ctx, r


# ---------------------------------------------------------------- formato


def test_formato_de_atributo():
    assert detectar_formato("100VA")[:2] == ("numero_unidade", "VA")
    assert detectar_formato("5,4 kW") == ("numero_unidade", "kW", True)
    assert detectar_formato("3")[0] == "inteiro"
    assert detectar_formato("a")[0] == "letra"
    assert detectar_formato("C-3")[0] == "circuito"
    assert detectar_formato("")[0] == "vazio"
    assert detectar_formato("CHUVEIRO")[0] == "texto"


# ---------------------------------------------------------------- sugestão


def test_sugerir_na_sintetica(sint):
    est = V.estado(sint.id)
    sug = {m.nome: m for m in est["sugestoes"]}
    assert {"Tomada de uso geral (TUG)", "Ponto de luz no teto", "Interruptor simples", "Quadro de distribuição",
            "Tomada de uso específico (TUE)"} <= set(sug)
    tug = sug["Tomada de uso geral (TUG)"]
    assert tug.bloco == "TUG" and tug.camada == "ELE-TOMADA" and tug.origem == "sugerido"
    assert tug.ocorrencias == 18  # a legenda (camada ignorada) não conta
    assert tug.atributos["POTENCIA"].formato == "numero_unidade" and tug.atributos["POTENCIA"].unidade == "VA"
    assert tug.atributos["CIRCUITO"].formato == "inteiro"
    eld = next(m for m in est["sugestoes"] if m.classe == "percurso")
    assert eld.tipo == "eletroduto" and eld.camada == "ELE-ELETRODUTO"
    assert eld.ocorrencias == 14  # a amostra de eletroduto dentro da legenda não conta
    assert eld.anotacao and eld.anotacao.formato == "bitola"
    assert [m for m in est["modelos"] if m.origem_modelo == "projeto"] == []


def test_exemplar_e_o_mais_tipico(calhas):
    tug = next(m for m in V.estado(calhas.id)["sugestoes"] if m.classe == "simbolo")
    assert tug.rotacao == 0.0 and tug.ocorrencias == 5  # 4 de 5 sem rotação


def test_sugere_eletrocalha_por_pares_paralelos(calhas):
    ec = next(m for m in V.estado(calhas.id)["sugestoes"] if m.tipo == "eletrocalha")
    assert [p.fator for p in ec.perfil] == [-1.0, 1.0]
    assert ec.largura in (0.2, 0.1) and set(ec.variantes.values()) == {0.2, 0.1}
    assert ec.perfil[0].tipo_linha == "DASHED" and not ec.perfil[0].tipo_linha_da_camada
    assert ec.avisos


# ---------------------------------------------------------------- definir por seleção


def test_definir_simbolo_por_selecao_e_persistencia(calhas):
    h = _h(calhas.id, bloco="TUG")[2]
    m = V.criar_de_selecao(calhas.id, [h], "tomada_tug", "Tomada baixa", "Tomada 2P+T a 30 cm")
    assert m.origem == "manual" and m.handle_origem == h and m.ocorrencias == 5 and m.versao_definicao == 1
    arq = R.caminho(calhas.id)
    dados = json.loads(arq.read_text())
    assert dados["simbolos"][0]["nome"] == "Tomada baixa"
    assert not [p for p in arq.parent.iterdir() if p.name.endswith(".tmp")]
    # mesmo bloco/camada: atualiza em vez de duplicar
    m2 = V.criar_de_selecao(calhas.id, [h], "tomada_tug", "Tomada baixa 2", "")
    assert m2.id == m.id and len(R.carregar(calhas.id).simbolos) == 1
    est = V.estado(calhas.id)
    assert [x.nome for x in est["modelos"] if x.origem_modelo == "projeto"] == ["Tomada baixa 2"]
    assert not any(s.bloco == "TUG" for s in est["sugestoes"] if s.classe == "simbolo")


def test_selecao_invalida_e_recusada(calhas):
    with pytest.raises(arm.ErroEntrada, match="explodidos"):
        V.criar_de_selecao(calhas.id, _h(calhas.id, tipo="TEXT")[:1], None, "x")
    with pytest.raises(arm.ErroEntrada, match="tipo de símbolo inválido"):
        V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "banana", "x")
    with pytest.raises(arm.ErroEntrada, match="nome"):
        V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], None, " ")


def test_definir_percurso_simples_e_com_largura(calhas):
    ed = _h(calhas.id, "ELETRODUTO", "LINE")[:1]
    m = V.criar_de_selecao(calhas.id, ed + _h(calhas.id, tipo="TEXT")[:1], "eletroduto", "Eletroduto PVC")
    assert isinstance(m, ModeloPercurso) and m.largura == 0 and len(m.perfil) == 1
    assert m.anotacao and m.anotacao.exemplo == "#2,5" and m.anotacao.formato == "secao"
    calha = _h(calhas.id, "ELETROCALHA", "LWPOLYLINE")[:2]
    c = V.criar_de_selecao(calhas.id, calha, "eletrocalha", "Eletrocalha 200")
    assert c.largura == pytest.approx(0.2) and [p.fator for p in c.perfil] == [-1.0, 1.0]
    assert c.variantes == {"Eletrocalha 0,2": pytest.approx(0.2)} or list(c.variantes.values()) == [pytest.approx(0.2)]
    # dois eletrodutos não paralelos "quase": recusa
    with pytest.raises(arm.ErroEntrada, match="paralelas"):
        V.criar_de_selecao(calhas.id, _h(calhas.id, "ELETROCALHA", "LWPOLYLINE")[1:3], "eletrocalha", "x")


def test_inferir_retangulo_e_recusa():
    eixo, L = P.inferir_retangulo([(0, 0), (4, 0), (4, 0.3), (0, 0.3)])
    assert L == pytest.approx(0.3) and eixo[0][0] != eixo[1][0] and eixo[0][1] == pytest.approx(0.15)
    with pytest.raises(P.ErroPercurso, match="alongado"):
        P.inferir_retangulo([(0, 0), (1, 0), (1, 1), (0, 1)])
    with pytest.raises(P.ErroPercurso, match="mesmo número de vértices"):
        P.inferir_paralelas([[(0, 0), (4, 0)], [(0, 1), (2, 1), (4, 1)]])


def test_inferir_paralelas_em_L_com_centro():
    eixo = [(0.0, 0.0), (4.0, 0.0), (4.0, 3.0)]
    lins = [P.deslocar(eixo, d) for d in (0.15, 0.0, -0.15)]
    ex, L, f, cantos = P.inferir_paralelas(lins)
    assert L == pytest.approx(0.3) and cantos == "vivo"
    assert sorted(round(x, 3) for x in f) == [-1.0, 0.0, 1.0]


# ---------------------------------------------------------------- ocorrências e inserção


def test_ocorrencias_rota(cliente, calhas):
    m = V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "tomada_tug", "TUG")
    r = cliente.get(f"/api/projetos/{calhas.id}/modelos/{m.id}/ocorrencias").json()
    assert r["total"] == 5 and len(r["handles"]) == 5 and len(r["caixa"]) == 4
    assert cliente.get(f"/api/projetos/{calhas.id}/modelos/naoexiste/ocorrencias").status_code == 404


def test_inserir_igual_ao_modelo(calhas):
    ex = _h(calhas.id, bloco="TUG")[1]
    m = V.criar_de_selecao(calhas.id, [ex], "tomada_tug", "TUG padrão")
    ctx, r = _ferr(calhas.id, "inserir_modelo", {"modelo": "TUG padrão", "ponto": [7, 7], "atributos": {"CIRCUITO": "9", "POTENCIA": "150"}})
    op = ctx.rascunho.operacoes[0]
    e = op.entidade
    assert e.bloco.nome == "TUG" and e.camada == "ELE-TOMADA" and tuple(e.bloco.escala) == m.escala
    assert e.bloco.atributos == {"CIRCUITO": "9", "POTENCIA": "150VA"}  # unidade do modelo
    assert any("unidade" in a for a in r["avisos_modelo"])
    # sem atributos: o que varia fica vazio e a ferramenta avisa
    ctx, r = _ferr(calhas.id, "inserir_modelo", {"modelo": "tomada_tug", "pontos": [[1, 1], [2, 2]]})
    assert len(ctx.rascunho.operacoes) == 2 and r["atributos_sem_valor"] == ["CIRCUITO"]
    assert ctx.rascunho.operacoes[0].entidade.bloco.atributos["POTENCIA"] == "100VA"
    with pytest.raises(ErroFerramenta, match="não tem o atributo"):
        _ferr(calhas.id, "inserir_modelo", {"modelo": "TUG padrão", "ponto": [1, 1], "atributos": {"X": "1"}})
    with pytest.raises(ErroFerramenta, match="não encontrado"):
        _ferr(calhas.id, "inserir_modelo", {"modelo": "nada", "ponto": [1, 1]})
    ctx, r = _ferr(calhas.id, "inserir_modelo", {"modelo": "TUG padrão", "junto_a": ex, "atributos": {"CIRCUITO": "2"}})
    assert r["ok"]


def test_inserir_usa_sugestao_com_aviso_e_modelo_ativo(calhas):
    ctx, r = _ferr(calhas.id, "inserir_modelo", {"modelo": "tomada_tug", "ponto": [1, 1]})
    assert "ainda não confirmado" in " ".join(r["avisos_modelo"])
    a = V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "tomada_tug", "A")
    est = V.estado(calhas.id)
    assert est["modelos"][0].ativo  # o primeiro do tipo vale como ativo
    V.definir_ativo(calhas.id, "tomada_tug", a.id)
    assert V.estado(calhas.id)["ativos"] == {"tomada_tug": a.id}
    with pytest.raises(arm.ErroEntrada):
        V.definir_ativo(calhas.id, "quadro", a.id)


# ---------------------------------------------------------------- percursos


def _pontos(op):
    g = op.entidade.geometria
    return [tuple(p) for p in g["pontos"]] if "pontos" in g else [tuple(g["inicio"]), tuple(g["fim"])]


def _calha(calhas):
    return V.criar_de_selecao(calhas.id, _h(calhas.id, "ELETROCALHA", "LWPOLYLINE")[:2], "eletrocalha", "Calha")


def test_percurso_simples_igual_a_linha(calhas):
    V.criar_de_selecao(calhas.id, _h(calhas.id, "ELETRODUTO", "LINE")[:1], "eletroduto", "Duto")
    ctx, r = _ferr(calhas.id, "desenhar_percurso", {"modelo": "Duto", "pontos": [[0, 0], [3, 0], [3, 2]]})
    ops = ctx.rascunho.operacoes
    assert len(ops) == 1 and ops[0].entidade.camada == "ELETRODUTO" and ops[0].entidade.tipo == "LWPOLYLINE"
    assert _pontos(ops[0]) == [(0, 0), (3, 0), (3, 2)]


def test_calha_reta_com_largura_variante_e_tampa(calhas):
    _calha(calhas)
    ctx, r = _ferr(calhas.id, "desenhar_percurso", {"modelo": "Calha", "pontos": [[0, 10], [5, 10]], "largura": 0.4, "tampa": True})
    ops = ctx.rascunho.operacoes
    bordas = [op for op in ops if isinstance(getattr(op, "entidade", None), object) and getattr(op, "op", "") == "adicionar"]
    ys = sorted(_pontos(op)[0][1] for op in bordas[:2])
    assert ys == [pytest.approx(9.8), pytest.approx(10.2)]
    assert len(bordas) == 4  # 2 bordas + 2 tampas
    assert any(getattr(op, "op", "") == "modificar" and op.alteracoes["tipo_linha"] == "DASHED" for op in ops)
    with pytest.raises(ErroFerramenta, match="variante"):
        _ferr(calhas.id, "desenhar_percurso", {"modelo": "Calha", "pontos": [[0, 0], [1, 0]], "variante": "Calha 999"})
    with pytest.raises(ErroFerramenta, match="largura OU"):
        _ferr(calhas.id, "desenhar_percurso", {"modelo": "Calha", "pontos": [[0, 0], [1, 0]], "variante": "x", "largura": 1})
    nome = next(iter(V.estado(calhas.id)["modelos"][0].variantes))
    ctx, _ = _ferr(calhas.id, "desenhar_percurso", {"modelo": "Calha", "pontos": [[0, 0], [1, 0]], "variante": nome})
    assert ctx.rascunho.operacoes


def test_percurso_em_L_e_U_sem_autointersecao(calhas):
    m = _calha(calhas)
    for eixo in ([(0, 0), (4, 0), (4, 3)], [(0, 0), (4, 0), (4, 3), (0, 3)]):
        d = P.desenhar(m, eixo, largura=0.3)
        assert len(d.tracos) == 2
        for t in d.tracos:
            from shapely.geometry import LineString

            assert LineString(t.pontos).is_simple and len(t.pontos) == len(eixo)  # cantos vivos: mesmo nº de vértices
        # a borda externa do canto do L fica a 0,15 do eixo nos dois lados (canto concordado por offset)
        esq = next(t for t in d.tracos if t.perfil.fator < 0)
        dir_ = next(t for t in d.tracos if t.perfil.fator > 0)
        assert {round(p[1], 6) for p in esq.pontos[:2]} == {-0.15} or {round(p[1], 6) for p in dir_.pontos[:2]} == {-0.15}
    with pytest.raises(P.ErroPercurso, match="grande demais"):
        P.desenhar(m, [(0, 0), (4, 0), (4, 0.2), (0, 0.2)], largura=1.0)


def test_percurso_inclinado_e_larguras_diferentes(calhas):
    m = _calha(calhas)
    d = P.desenhar(m, [(0, 0), (3, 3)], largura=0.2)
    a, b = (t.pontos for t in d.tracos)
    dist = abs((b[0][0] - a[0][0]) * (-1 / math.sqrt(2)) + (b[0][1] - a[0][1]) * (1 / math.sqrt(2)))
    assert dist == pytest.approx(0.2)
    d2 = P.desenhar(m, [(0, 0), (3, 3)], largura=0.5)
    assert math.dist(d2.tracos[0].pontos[0], d2.tracos[1].pontos[0]) == pytest.approx(0.5)


def test_percurso_anotacao_e_ligacao_entre_simbolos(calhas):
    V.criar_de_selecao(calhas.id, _h(calhas.id, "ELETRODUTO", "LINE")[:1] + _h(calhas.id, tipo="TEXT")[:1],
                       "eletroduto", "Duto")
    tugs = _h(calhas.id, bloco="TUG")
    ctx, r = _ferr(calhas.id, "desenhar_percurso", {"modelo": "Duto", "de": tugs[0], "pontos": [[2, 1]], "para": tugs[3], "texto": "#4"})
    ops = ctx.rascunho.operacoes
    poli = _pontos(ops[0])
    assert poli[0] == pytest.approx((0, 0), abs=0.2) and poli[-1] == pytest.approx((3, 0), abs=0.2)
    txt = ops[-1].entidade
    assert txt.tipo == "TEXT" and txt.geometria["texto"] == "#4" and txt.geometria["altura"] == pytest.approx(0.1)


def test_percurso_previa_e_aceite(cliente, calhas):
    _calha(calhas)
    r = cliente.post(f"/api/projetos/{calhas.id}/ferramentas/desenhar_percurso", json={
        "argumentos": {"modelo": "Calha", "pontos": [[0, 10], [5, 10], [5, 14]], "largura": 0.3, "tampa": True}})
    assert r.status_code == 200, r.text
    prop = r.json()["proposta"]
    assert prop["status"] == "pendente" and len(prop["previa"]["adicionadas"]) == 4
    ac = cliente.post(f"/api/propostas/{prop['id']}/aceitar")
    assert ac.status_code == 200, ac.text
    doc = abrir_documento(calhas.id)
    novas = [e for e in doc.doc.modelspace() if e.dxf.layer == "ELETROCALHA" and e.dxftype() in ("LWPOLYLINE", "LINE")]
    assert len(novas) == 4 + 4
    assert any(e.dxf.get("linetype", "").upper() == "DASHED" for e in novas[-4:])


# ---------------------------------------------------------------- legenda


def test_conferir_legenda_sem_legenda(calhas):
    r = V.conferir_legenda(calhas.id)
    assert r["legenda"]["existe"] is False and any("não tem legenda" in m for m in r["mensagens"])
    assert {x["bloco"] for x in r["usados_sem_modelo"] if "bloco" in x} == {"TUG"}


def test_conferir_legenda_da_sintetica(sint):
    r = V.conferir_legenda(sint.id)
    assert r["legenda"]["existe"]
    assert {x["bloco"] for x in r["usados_fora_da_legenda"]} == {"SOBE"}
    assert not r["na_legenda_nao_usados"]
    assert len(r["usados_sem_modelo"]) >= 6


def test_gerar_legenda_proposta_aplicavel_e_conferencia(cliente, calhas):
    r = cliente.post(f"/api/projetos/{calhas.id}/modelos/legenda/gerar", json={"ponto": [20, 0]})
    assert r.status_code == 400 and "confirme" in r.json()["detail"]
    V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "tomada_tug", "Tomada baixa", "2P+T")
    _calha(calhas)
    r = cliente.post(f"/api/projetos/{calhas.id}/modelos/legenda/gerar", json={"ponto": [20, 0], "titulo": "LEGENDA"})
    assert r.status_code == 200, r.text
    prop = r.json()["proposta"]
    assert prop["status"] == "pendente" and prop["previa"]["adicionadas"]
    textos = [e["geometria"]["texto"] for e in prop["previa"]["adicionadas"] if e["tipo"] == "TEXT"]
    assert "LEGENDA" in textos and "Tomada baixa - 2P+T" in textos
    assert {e["camada"] for e in prop["previa"]["adicionadas"] if e["tipo"] in ("TEXT", "INSERT")} == {"LEGENDA"}
    assert cliente.post(f"/api/propostas/{prop['id']}/aceitar").status_code == 200
    # depois de aceita, a legenda é reconhecida; o símbolo dentro dela não conta como uso
    c = cliente.get(f"/api/projetos/{calhas.id}/modelos/legenda/conferir").json()
    assert c["legenda"]["existe"] and not c["na_legenda_nao_usados"]
    assert [x["camada"] for x in c["usados_fora_da_legenda"]] == ["ELETRODUTO"]  # sem modelo, não entrou na legenda
    assert V.estado(calhas.id)["modelos"][0].ocorrencias == 5


def test_conferir_acusa_item_da_legenda_que_o_desenho_nao_usa(cliente, calhas):
    V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "tomada_tug", "Tomada")
    prop = cliente.post(f"/api/projetos/{calhas.id}/modelos/legenda/gerar", json={"ponto": [20, 0]}).json()["proposta"]
    cliente.post(f"/api/propostas/{prop['id']}/aceitar")
    doc = abrir_documento(calhas.id)
    cons = [e.dxf.handle for e in doc.doc.modelspace() if e.dxftype() == "INSERT" and e.dxf.layer == "ELE-TOMADA"]
    cliente.post(f"/api/projetos/{calhas.id}/acoes", json={"acao": "apagar", "handles": cons, "aplicar": True})
    c = cliente.get(f"/api/projetos/{calhas.id}/modelos/legenda/conferir").json()
    assert [x["bloco"] for x in c["na_legenda_nao_usados"]] == ["TUG"]
    assert c["modelos_sem_ocorrencia"] and any("não usa" in m for m in c["mensagens"])


def test_gerar_legenda_como_ferramenta(calhas):
    V.criar_de_selecao(calhas.id, _h(calhas.id, bloco="TUG")[:1], "tomada_tug", "Tomada")
    ctx, r = _ferr(calhas.id, "gerar_legenda", {"ponto": [20, 0]})
    assert r["ok"] and ctx.rascunho.operacoes
    _, c = _ferr(calhas.id, "conferir_legenda", {})
    assert "mensagens" in c


# ---------------------------------------------------------------- rotas e persistência


def test_rotas_crud(cliente, calhas):
    base = f"/api/projetos/{calhas.id}/modelos"
    g = cliente.get(base).json()
    assert [m for m in g["modelos"] if m["origem_modelo"] == "projeto"] == [] and g["sugestoes"] and {"id", "nome"} <= set(g["tipos_simbolo"][0])
    sug = next(s for s in g["sugestoes"] if s["classe"] == "simbolo")
    c = cliente.post(f"{base}/{sug['id']}/confirmar")
    assert c.status_code == 200 and c.json()["origem"] == "confirmado"
    assert cliente.post(f"{base}/{sug['id']}/confirmar").json()["origem"] == "confirmado"
    u = cliente.put(f"{base}/{sug['id']}", json={"nome": "Minha tomada", "descricao": "d", "tipo": "tomada_tue"})
    assert u.status_code == 200 and u.json()["nome"] == "Minha tomada" and u.json()["tipo"] == "tomada_tue"
    assert cliente.put(f"{base}/{sug['id']}", json={"tipo": "xx"}).status_code == 400
    assert cliente.put(f"{base}/{sug['id']}", json={"bloco": "outro"}).status_code == 400
    assert cliente.put(f"{base}/zzz", json={"nome": "a"}).status_code == 404
    novo = cliente.post(base, json={"handles": _h(calhas.id, "ELETROCALHA", "LWPOLYLINE")[:2], "tipo": "eletrocalha", "nome": "Calha"})
    assert novo.status_code == 200 and novo.json()["classe"] == "percurso"
    pid = novo.json()["id"]
    up = cliente.put(f"{base}/{pid}", json={"variantes": {"Calha 100": 0.1, "Calha 200": 0.2}, "largura": 0.2, "tampa": "reta"})
    assert up.status_code == 200 and up.json()["variantes"]["Calha 100"] == 0.1
    assert cliente.put(f"{base}/{pid}", json={"largura": -1}).status_code == 400
    assert cliente.put(f"{base}/ativos", json={"tipo": "eletrocalha", "modelo": pid}).json() == {"ativos": {"eletrocalha": pid}}
    assert cliente.post(base, json={"handles": ["ffff"], "nome": "x"}).status_code == 400
    s = cliente.post(f"{base}/sugerir", json={}).json()["sugestoes"]
    assert all(x["id"] != sug["id"] for x in s)
    assert cliente.delete(f"{base}/{pid}").status_code == 200
    assert cliente.delete(f"{base}/{pid}").status_code == 404
    # descartar uma sugestão a esconde até restaurar
    outra = s[0]["id"]
    assert cliente.delete(f"{base}/{outra}").status_code == 200
    assert all(x["id"] != outra for x in cliente.get(base).json()["sugestoes"])
    r = cliente.post(f"{base}/sugerir", json={"restaurar_descartados": True}).json()["sugestoes"]
    assert any(x["id"] == outra for x in r)
    assert cliente.get("/api/projetos/000000000000/modelos").status_code == 404


def test_arquivo_ilegivel_da_409_e_nao_sobrescreve(cliente, calhas):
    R.caminho(calhas.id).write_text("{ quebrado")
    assert cliente.get(f"/api/projetos/{calhas.id}/modelos").status_code == 409
    assert R.caminho(calhas.id).read_text() == "{ quebrado"


def test_revalidacao_quando_o_exemplar_some(cliente, calhas):
    ex = _h(calhas.id, bloco="TUG")[0]
    m = V.criar_de_selecao(calhas.id, [ex], "tomada_tug", "TUG")
    assert V.estado(calhas.id)["modelos"][0].situacao == "ok"
    cliente.post(f"/api/projetos/{calhas.id}/acoes", json={"acao": "apagar", "handles": [ex], "aplicar": True})
    est = V.estado(calhas.id)
    assert est["versao"] == 2
    m2 = est["modelos"][0]
    assert m2.id == m.id and m2.situacao == "exemplar_ausente" and m2.ocorrencias == 4 and m2.versao_definicao == 1
    assert m2.avisos and "continua valendo" in m2.avisos[0]
    # o modelo ainda insere (vale pelo bloco)
    ctx, r = _ferr(calhas.id, "inserir_modelo", {"modelo": "TUG", "ponto": [0, 0]}, versao=2)
    assert r["ok"]
    # a versão antiga continua vendo o exemplar
    assert V.estado(calhas.id, 1)["modelos"][0].situacao == "ok"


def test_ferramentas_registradas_e_listar(calhas):
    reg = carregar_ferramentas()
    assert {"listar_modelos", "inserir_modelo", "desenhar_percurso", "conferir_legenda", "gerar_legenda"} <= set(reg)
    _, r = _ferr(calhas.id, "listar_modelos", {})
    assert r["modelos"] == [] and r["sugestoes_pendentes"]
