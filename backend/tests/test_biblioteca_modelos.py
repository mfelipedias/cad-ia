"""Biblioteca padrão de modelos do programa: conteúdo, regeneração, inserção, escala, legenda, troca, rotas."""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import aceitar_proposta
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto import servico as V
from cad_ia.modelos_projeto.biblioteca import gerar_biblioteca as G
from cad_ia.modelos_projeto.esquema import tipos_simbolo, TIPOS_PERCURSO

PASTA = Path(__file__).resolve().parent


@pytest.fixture
def cliente(dados_tmp):
    from cad_ia.app import app

    return TestClient(app)


def _salvar(doc, tmp_path, nome):
    c = tmp_path / nome
    doc.saveas(c)
    return arm.importar_projeto(c, nome, nome=nome)


@pytest.fixture
def vazio(dados_tmp, tmp_path):
    """Desenho em metros com texto típico de 0,1 e uma camada de tomadas do cliente; sem blocos."""
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("TOMADAS-CLIENTE")
    doc.modelspace().add_text("x", height=0.1, dxfattribs={"layer": "0"})
    doc.modelspace().add_line((0, 0), (10, 10))
    return _salvar(doc, tmp_path, "vazio.dxf")


@pytest.fixture
def cliente_dwg(dados_tmp, tmp_path):
    """Desenho com bloco TOM do cliente (círculo + 2 atributos de nomes diferentes + um sem par), 3 ocorrências."""
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("CLI-TOM")
    doc.layers.add("CLI-ELD")
    b = doc.blocks.new("TOM")
    b.add_circle((0, 0), 0.1)
    b.add_attdef("CIRC", (0.12, 0), "1", dxfattribs={"height": 0.08})
    b.add_attdef("POT", (0.12, -0.1), "100", dxfattribs={"height": 0.08})
    b.add_attdef("OBS", (0.12, -0.2), "", dxfattribs={"height": 0.08})
    msp = doc.modelspace()
    for i, (x, rot) in enumerate([(0, 0), (2, 90), (20, 0)]):
        t = msp.add_blockref("TOM", (x, 0), dxfattribs={"layer": "CLI-TOM", "rotation": rot})
        t.add_auto_attribs({"CIRC": f"C{i + 1}", "POT": "200VA", "OBS": "so aqui"})
    msp.add_text("x", height=0.1, dxfattribs={"layer": "0"})
    for k in range(3):
        msp.add_line((0, 3 + k), (4, 3 + k), dxfattribs={"layer": "CLI-ELD"})
    return _salvar(doc, tmp_path, "cliente.dxf")


def _ferr(pid, nome, args, versao=1):
    ctx = Contexto(pid, versao, arm.nova_proposta(pid, "t"), extras={})
    return ctx, carregar_ferramentas()[nome].chamar(ctx, args)


def _aceitar(ctx):
    from cad_ia.alteracoes import concluir_rascunho

    p = concluir_rascunho(ctx.rascunho)
    return aceitar_proposta(p.id)


# ---------------------------------------------------------------- biblioteca


def test_biblioteca_carrega_e_regenera_igual(tmp_path):
    novo = G.montar()
    assert json.loads(B.ARQUIVO_JSON.read_text(encoding="utf-8")) == json.loads(json.dumps(novo))
    G.escrever(tmp_path)
    assert (tmp_path / "biblioteca.json").read_bytes() == B.ARQUIVO_JSON.read_bytes()
    a, b = ezdxf.readfile(tmp_path / "biblioteca.dxf"), ezdxf.readfile(B.ARQUIVO_DXF)

    def resumo(d):
        return {blk.name: [(e.dxftype(), str(e.dxf.layer)) for e in blk] for blk in d.blocks if blk.name.startswith("CADIA_")}

    assert resumo(a) == resumo(b) and len(resumo(a)) >= 28
    B.carregar.cache_clear()


def test_itens_validos():
    its = B.itens()
    ids = [i["id"] for i in its]
    assert len(ids) == len(set(ids)) and len(its) >= 30
    simbolos = [i for i in its if i["classe"] == "simbolo"]
    assert {"tomada_baixa", "tomada_media", "tomada_alta", "tomada_tue", "interruptor_paralelo", "interruptor_intermediario",
            "luz_teto", "luz_parede", "quadro_distribuicao", "quadro_medicao", "caixa_passagem_parede",
            "caixa_passagem_piso", "eletroduto_sobe", "eletroduto_desce", "eletroduto_passa", "campainha", "telefone",
            "dados", "tv", "sensor_presenca", "motor", "aterramento"} <= set(ids)
    assert "luz_teto" in ids and any(i["id"].startswith("eletrocalha") for i in its)
    for it in its:
        assert it["nome"] and len(it["descricao"]) > 15 and "\n" not in it["descricao"]
        if it["classe"] == "simbolo":
            assert it["tipo"] in tipos_simbolo() and it["bloco"].startswith("CADIA_") and it["tamanho_mm"] > 0
            assert it["primitivas"] and it["camada"].startswith("ELE-")
            x0, y0, x1, y1 = it["caixa"]
            assert 0.7 <= max(x1 - x0, y1 - y0) <= 1.2, it["id"]  # unidade = tamanho nominal
            assert it["portas"], it["id"]
            for p in it["portas"]:
                assert x0 - 1e-9 <= p["p"][0] <= x1 + 1e-9 and y0 - 1e-9 <= p["p"][1] <= y1 + 1e-9, (it["id"], p["id"])
            tags = [a["tag"] for a in it["atributos"]]
            assert len(tags) == len(set(tags))
        else:
            assert it["tipo"] in TIPOS_PERCURSO and it["perfil"]
            for tl in (p["tipo_linha"] for p in it["perfil"]):
                assert tl in B.tipos_linha()
    assert {i["tipo"] for i in simbolos} >= {"tomada_tug", "tomada_tue", "interruptor_simples", "quadro", "medicao"}
    tomada = B.item("tomada_baixa")
    assert {a["tag"] for a in tomada["atributos"]} >= {"CIRCUITO", "POTENCIA", "ALTURA"}
    assert "convenção usual de mercado" in B.carregar()["aviso"] and "não é certificação" in B.carregar()["aviso"]
    for w in (50, 100, 150, 200, 300):
        assert B.item("eletrocalha")["variantes_mm"][f"Eletrocalha {w}"] == w


def test_miniatura_svg():
    for it in B.itens():
        s = B.svg_miniatura(it)
        assert s.startswith("<svg") and s.endswith("</svg>") and "<" in s[10:]


# ---------------------------------------------------------------- listagem, escala, ativos


def test_listar_programa_sem_gravar_e_escala(vazio):
    est = V.estado(vazio.id)
    prog = [m for m in est["modelos"] if m.origem_modelo == "programa"]
    assert len(prog) == len(B.itens()) and all(m.id.startswith("prog:") for m in prog)
    assert not (arm.dir_projeto(vazio.id) / "modelos.json").exists()
    f = est["fator_programa"]
    assert f["fonte"] == "texto típico do desenho" and f["estimado"] == pytest.approx(0.1 / 2.5)
    tb = next(m for m in prog if m.id == "prog:tomada_baixa")
    assert tb.escala[0] == pytest.approx(5.0 * 0.04) and tb.camada == "ELE-TOMADAS" and tb.no_desenho is False
    ec = next(m for m in prog if m.id == "prog:eletrocalha")
    assert ec.largura == pytest.approx(0.1) and ec.variantes["Eletrocalha 200"] == pytest.approx(0.2)  # mm -> m


def test_escala_pelos_modelos_do_projeto(cliente_dwg):
    h = [e.dxf.handle for e in abrir_documento(cliente_dwg.id).doc.modelspace() if e.dxftype() == "INSERT"][0]
    V.criar_de_selecao(cliente_dwg.id, [h], "tomada_tug", "Tomada do cliente")
    f = V.estado(cliente_dwg.id)["fator_programa"]
    assert f["fonte"] == "modelos do projeto"
    tb = B.item("tomada_baixa")
    dim = max(tb["caixa"][2] - tb["caixa"][0], tb["caixa"][3] - tb["caixa"][1]) * tb["tamanho_mm"] * f["estimado"]
    assert dim == pytest.approx(0.2, rel=1e-3)  # o círculo do cliente mede 0,2
    V.definir_fator(cliente_dwg.id, 0.05)
    assert V.estado(cliente_dwg.id)["fator_programa"]["usado"] == 0.05
    assert json.loads((arm.dir_projeto(cliente_dwg.id) / "modelos.json").read_text())["fator_programa"] == 0.05


def test_ativo_do_programa_e_camada_do_projeto(cliente_dwg):
    h = [e.dxf.handle for e in abrir_documento(cliente_dwg.id).doc.modelspace() if e.dxftype() == "INSERT"][0]
    mp = V.criar_de_selecao(cliente_dwg.id, [h], "tomada_tug", "Tomada do cliente")
    V.definir_ativo(cliente_dwg.id, "tomada_tug", "prog:tomada_media")
    est = V.estado(cliente_dwg.id)
    ativos = [m.id for m in est["modelos"] if m.ativo and m.tipo == "tomada_tug"]
    assert ativos == ["prog:tomada_media"]
    assert next(m for m in est["modelos"] if m.id == "prog:tomada_media").camada == "CLI-TOM"  # camada do cliente
    with pytest.raises(arm.ErroEntrada):
        V.definir_ativo(cliente_dwg.id, "quadro", "prog:tomada_media")
    V.definir_ativo(cliente_dwg.id, "tomada_tug", mp.id)
    assert [m.id for m in V.estado(cliente_dwg.id)["modelos"] if m.ativo and m.tipo == "tomada_tug"] == [mp.id]


# ---------------------------------------------------------------- inserir / percurso / legenda


def test_inserir_modelo_do_programa_importa_bloco_uma_vez(vazio):
    ctx, r = _ferr(vazio.id, "inserir_modelo", {"modelo": "prog:tomada_baixa", "ponto": [1, 1], "atributos": {"CIRCUITO": "C3"}})
    _, r2 = (ctx, carregar_ferramentas()["inserir_modelo"].chamar(ctx, {"modelo": "Tomada baixa (TUG)", "ponto": [2, 1]}))
    ops = [op.op for op in ctx.rascunho.operacoes]
    assert ops.count("importar_biblioteca") == 1 and ops.count("adicionar") == 2
    # a prévia mostra a camada nova e o bloco na tabela
    from cad_ia.alteracoes import calcular_previa

    previa = calcular_previa(ctx.rascunho)
    assert any("CADIA_TOMADA_BAIXA" in t for t in previa.tabelas) and len(previa.adicionadas) == 2
    assert abrir_documento(vazio.id).bloco_existe("CADIA_TOMADA_BAIXA") is None  # prévia não mexe no desenho
    _, versao = _aceitar(ctx)
    doc = abrir_documento(vazio.id, versao.numero)
    assert doc.bloco_existe("CADIA_TOMADA_BAIXA") and "ele-tomadas" in doc.nomes_camadas()
    ins = [e for e in doc.doc.modelspace() if e.dxftype() == "INSERT"]
    assert len(ins) == 2 and ins[0].dxf.xscale == pytest.approx(0.2)
    assert {a.dxf.tag: a.dxf.text for a in ins[0].attribs}["CIRCUITO"] == "C3"
    assert {a.dxf.tag: a.dxf.text for a in ins[0].attribs}["POTENCIA"] == "100VA"
    # segunda proposta: o bloco já existe, não é recriado
    ctx2, _ = _ferr(vazio.id, "inserir_modelo", {"modelo": "prog:tomada_baixa", "ponto": [3, 1]}, versao=versao.numero)
    assert not [o for o in ctx2.rascunho.operacoes if o.op == "importar_biblioteca"]
    _, v2 = _aceitar(ctx2)
    nomes = [b.name for b in abrir_documento(vazio.id, v2.numero).doc.blocks if b.name == "CADIA_TOMADA_BAIXA"]
    assert nomes == ["CADIA_TOMADA_BAIXA"]


def test_tipo_sem_ativo_orienta(vazio):
    with pytest.raises(ErroFerramenta, match="modelos do programa disponíveis"):
        _ferr(vazio.id, "inserir_modelo", {"modelo": "tomada_tug", "ponto": [0, 0]})
    V.definir_ativo(vazio.id, "tomada_tug", "prog:tomada_alta")
    ctx, _ = _ferr(vazio.id, "inserir_modelo", {"modelo": "tomada_tug", "ponto": [0, 0]})
    assert ctx.rascunho.operacoes[1].entidade.bloco.nome == "CADIA_TOMADA_ALTA"


def test_percurso_do_programa_cria_linetype_e_camada(vazio):
    ctx, _ = _ferr(vazio.id, "desenhar_percurso", {"modelo": "prog:eletroduto_piso", "pontos": [[0, 0], [3, 0], [3, 2]]})
    _, v = _aceitar(ctx)
    doc = abrir_documento(vazio.id, v.numero)
    assert "CADIA_TRACEJADA" in {lt.dxf.name for lt in doc.doc.linetypes} and "ele-eletroduto-piso" in doc.nomes_camadas()
    linhas = [e for e in doc.doc.modelspace() if e.dxftype() in ("LINE", "LWPOLYLINE") and e.dxf.layer == "ELE-ELETRODUTO-PISO"]
    assert linhas and all(e.dxf.linetype == "CADIA_TRACEJADA" for e in linhas)
    # eletrocalha 200 mm em metros: bordas a 0,2 m uma da outra
    ctx2, _ = _ferr(vazio.id, "desenhar_percurso", {"modelo": "prog:eletrocalha", "pontos": [[0, 5], [4, 5]], "variante": "Eletrocalha 200"}, versao=v.numero)
    _, v2 = _aceitar(ctx2)
    ys = sorted({round(e.dxf.start[1], 3) if e.dxftype() == "LINE" else round(e.get_points()[0][1], 3)
                 for e in abrir_documento(vazio.id, v2.numero).doc.modelspace()
                 if e.dxf.layer == "ELE-ELETROCALHA" and e.dxftype() in ("LINE", "LWPOLYLINE")})
    assert 4.9 in ys and 5.1 in ys


def test_legenda_com_modelos_do_programa(vazio):
    V.definir_ativo(vazio.id, "tomada_tug", "prog:tomada_baixa")
    V.definir_ativo(vazio.id, "eletroduto", "prog:eletroduto_parede")
    ctx, r = _ferr(vazio.id, "gerar_legenda", {"ponto": [0, 20]})
    assert ctx.rascunho.operacoes[0].op == "importar_biblioteca"
    _, v = _aceitar(ctx)
    doc = abrir_documento(vazio.id, v.numero)
    assert doc.bloco_existe("CADIA_TOMADA_BAIXA")
    textos = [e.dxf.text for e in doc.doc.modelspace() if e.dxftype() == "TEXT"]
    assert any("Tomada baixa" in t for t in textos) and any("parede" in t for t in textos)


# ---------------------------------------------------------------- trocar


def _modelo_cliente(pid):
    h = [e.dxf.handle for e in abrir_documento(pid).doc.modelspace() if e.dxftype() == "INSERT"][0]
    return V.criar_de_selecao(pid, [h], "tomada_tug", "Tomada do cliente")


def test_trocar_simbolo_preserva_e_avisa(cliente_dwg):
    from cad_ia.alteracoes import criar_proposta
    from cad_ia.modelos_projeto import troca as TR

    m = _modelo_cliente(cliente_dwg.id)
    c = V.Ctx(cliente_dwg.id)
    ops, avisos = TR.operacoes_troca(c, m.id, "prog:tomada_baixa")
    assert any("OBS='so aqui'" in a for a in avisos) and any("MUDA o padrão" in a for a in avisos)
    p = criar_proposta(cliente_dwg.id, "troca", ops)
    assert p.status == "pendente" and len(p.previa.removidas) == 3 and len(p.previa.adicionadas) == 3
    assert any("OBS" in a for a in p.avisos)  # o que não tem par fica no aviso da proposta
    p, v = aceitar_proposta(p.id)
    doc = abrir_documento(cliente_dwg.id, v.numero)
    ins = sorted((e for e in doc.doc.modelspace() if e.dxftype() == "INSERT"), key=lambda e: e.dxf.insert.x)
    assert [e.dxf.name for e in ins] == ["CADIA_TOMADA_BAIXA"] * 3 and all(e.dxf.layer == "CLI-TOM" for e in ins)
    assert [round(e.dxf.rotation) for e in ins] == [0, 90, 0]
    tb = B.item("tomada_baixa")
    cx = ((tb["caixa"][0] + tb["caixa"][2]) / 2, (tb["caixa"][1] + tb["caixa"][3]) / 2)
    s = ins[0].dxf.xscale
    assert s == pytest.approx(0.2 / max(tb["caixa"][2] - tb["caixa"][0], tb["caixa"][3] - tb["caixa"][1]))  # círculo de 0,2
    # o centro da caixa nova cai no centro do círculo antigo (origem em x=0)
    assert ins[0].dxf.insert.x + cx[0] * s == pytest.approx(0.0, abs=1e-6)
    vals = {a.dxf.tag: a.dxf.text for a in ins[0].attribs}
    assert vals["CIRCUITO"] == "C1" and vals["POTENCIA"] == "200VA"
    assert "OBS" not in vals


def test_trocar_so_na_selecao_e_camada_sugerida(cliente_dwg):
    from cad_ia.modelos_projeto import troca as TR

    m = _modelo_cliente(cliente_dwg.id)
    c = V.Ctx(cliente_dwg.id)
    hs = [e.dxf.handle for e in abrir_documento(cliente_dwg.id).doc.modelspace() if e.dxftype() == "INSERT"]
    ops, _ = TR.operacoes_troca(c, m.id, "prog:tomada_baixa", handles=hs[:1])
    assert sum(o.op == "remover" for o in ops) == 1
    ops, _ = TR.operacoes_troca(c, m.id, "prog:tomada_baixa", area=[-1, -1, 5, 1], camada="sugerida")
    assert sum(o.op == "remover" for o in ops) == 2  # a terceira está em x=20
    assert {o.entidade.camada for o in ops if o.op == "adicionar"} == {"ELE-TOMADAS"} or \
        {o.entidade.camada for o in ops if o.op == "adicionar"} == {"CLI-TOM"}  # camada do modelo do projeto do mesmo tipo
    with pytest.raises(arm.ErroEntrada, match="nada a trocar"):
        TR.operacoes_troca(c, m.id, "prog:tomada_baixa", area=[100, 100, 101, 101])
    with pytest.raises(arm.ErroEntrada, match="mesmo tipo"):
        TR.operacoes_troca(c, m.id, "prog:quadro_distribuicao")


def test_trocar_percurso_simples_e_recusa_eletrocalha(cliente_dwg):
    from cad_ia.alteracoes import criar_proposta
    from cad_ia.modelos_projeto import troca as TR

    hs = [e.dxf.handle for e in abrir_documento(cliente_dwg.id).doc.modelspace() if e.dxftype() == "LINE" and e.dxf.layer == "CLI-ELD"]
    m = V.criar_de_selecao(cliente_dwg.id, hs[:1], "eletroduto", "Eletroduto do cliente")
    c = V.Ctx(cliente_dwg.id)
    V.atualizar(cliente_dwg.id, m.id, {"tipo": "eletrocalha"})
    with pytest.raises(arm.ErroEntrada, match="regenerar a geometria"):
        TR.operacoes_troca(V.Ctx(cliente_dwg.id), m.id, "prog:eletrocalha")
    V.atualizar(cliente_dwg.id, m.id, {"tipo": "eletroduto"})
    ops, _ = TR.operacoes_troca(c, m.id, "prog:eletroduto_piso")
    p = criar_proposta(cliente_dwg.id, "troca", ops)
    _, v = aceitar_proposta(p.id)
    linhas = [e for e in abrir_documento(cliente_dwg.id, v.numero).doc.modelspace() if e.dxftype() == "LINE" and e.dxf.layer == "CLI-ELD"]
    assert len(linhas) == 3 and all(e.dxf.linetype == "CADIA_TRACEJADA" for e in linhas)


def test_trocar_ferramenta(cliente_dwg):
    _modelo_cliente(cliente_dwg.id)
    ctx, r = _ferr(cliente_dwg.id, "trocar_modelo", {"modelo": "Tomada do cliente", "programa": "prog:tomada_baixa"})
    assert r["avisos_modelo"] and ctx.rascunho.operacoes[0].op == "importar_biblioteca"
    with pytest.raises(ErroFerramenta):
        _ferr(cliente_dwg.id, "trocar_modelo", {"modelo": "prog:tomada_baixa", "programa": "prog:tomada_baixa"})


# ---------------------------------------------------------------- rotas


def test_rotas(cliente, cliente_dwg):
    r = cliente.get("/api/biblioteca").json()
    assert "não é certificação" in r["aviso"] and len(r["itens"]) == len(B.itens())
    s = cliente.get("/api/biblioteca/tomada_baixa/miniatura.svg")
    assert s.status_code == 200 and s.headers["content-type"].startswith("image/svg+xml")
    assert cliente.get("/api/biblioteca/nao_existe/miniatura.svg").status_code == 404
    base = f"/api/projetos/{cliente_dwg.id}/modelos"
    g = cliente.get(base).json()
    assert sum(m["origem_modelo"] == "programa" for m in g["modelos"]) == len(B.itens()) and g["fator_programa"]["usado"] > 0
    assert cliente.put(f"{base}/ativos", json={"tipo": "tomada_tug", "modelo": "prog:tomada_alta"}).status_code == 200
    assert cliente.put(f"{base}/programa/fator", json={"fator": 0.1}).json()["usado"] == 0.1
    assert cliente.put(f"{base}/programa/fator", json={"fator": -1}).status_code == 400
    mid = _modelo_cliente(cliente_dwg.id).id
    t = cliente.post(f"{base}/{mid}/trocar", json={"programa": "prog:tomada_baixa", "area": [-1, -1, 5, 1]})
    assert t.status_code == 200 and t.json()["proposta"]["status"] == "pendente" and len(t.json()["proposta"]["previa"]["removidas"]) == 2
    assert cliente.post(f"{base}/{mid}/trocar", json={"programa": "prog:quadro_distribuicao"}).status_code == 400
    assert cliente.post(f"{base}/naoexiste/trocar", json={"programa": "prog:tomada_baixa"}).status_code == 404


def test_trocar_respeita_limite_da_proposta(cliente_dwg, monkeypatch):
    """Acima de MAX_CRIADAS/MAX_TOCADAS a troca é recusada com mensagem clara (nunca corta em silêncio)."""
    from cad_ia.ferramentas_cad import cad
    from cad_ia.modelos_projeto import troca as TR

    m = _modelo_cliente(cliente_dwg.id)
    monkeypatch.setattr(cad, "MAX_CRIADAS", 2)
    with pytest.raises(arm.ErroEntrada, match="acima do limite"):
        TR.operacoes_troca(V.Ctx(cliente_dwg.id), m.id, "prog:tomada_baixa")
    monkeypatch.setattr(cad, "MAX_CRIADAS", 5000)
    monkeypatch.setattr(cad, "MAX_TOCADAS", 4)
    with pytest.raises(arm.ErroEntrada, match="acima do limite"):
        TR.operacoes_troca(V.Ctx(cliente_dwg.id), m.id, "prog:tomada_baixa")
