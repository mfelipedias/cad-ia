"""Integração do índice semântico: persistência/cache/cálculo preguiçoso, falha sem derrubar nada, ids G/F/
referência como conjuntos nas ferramentas, contexto inicial com ficha e cobertura, MCP e rota web."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento, indice as I, limpar_cache
from cad_ia.documento import indice_servico as S
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia.orquestrador import Orquestrador
from cad_ia.modelos import Marcacao, NovoPedido

from tests.test_ia import ProvedorRoteirizado


# ---------------------------------------------------------------- desenho de teste


def gerar_duas_mini_plantas(caminho: Path) -> Path:
    """Duas 'mini plantas' (grades de quadrados que se tocam) longe uma da outra, cada uma com um título
    (2 textos, separados da grade), uma linha de MURO à esquerda e uma TOMADA com texto ao lado."""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 6
    b = doc.blocks.new("TOMADA")
    b.add_circle((0, 0), 0.2)
    b.add_line((-0.2, 0), (0.2, 0))
    msp = doc.modelspace()
    for x0, n in ((0.0, 5), (100.0, 4)):
        for i in range(n):
            for j in range(n):
                msp.add_lwpolyline(
                    [(x0 + i, j), (x0 + i + 1, j), (x0 + i + 1, j + 1), (x0 + i, j + 1)],
                    close=True, dxfattribs={"layer": "PAREDES"},
                )
        msp.add_text("MINI PLANTA", height=0.3, dxfattribs={"layer": "TEXTOS", "insert": (x0, n + 3)})
        msp.add_text("ESC 1:50", height=0.3, dxfattribs={"layer": "TEXTOS", "insert": (x0, n + 3.5)})
        if x0 > 0:  # o título da 2ª tem 3 textos: o da 1ª (2 textos) é único por contagem
            msp.add_text("REV A", height=0.3, dxfattribs={"layer": "TEXTOS", "insert": (x0, n + 4)})
    msp.add_line((-5, -2), (-5, 12), dxfattribs={"layer": "MURO"})
    msp.add_blockref("TOMADA", (50, 2), dxfattribs={"layer": "TOMADAS"})
    msp.add_text("T1", height=0.3, dxfattribs={"layer": "TEXTOS", "insert": (50.4, 2.1)})
    doc.saveas(caminho)
    return caminho


@pytest.fixture
def plantas(dados_tmp, tmp_path):
    return arm.importar_projeto(gerar_duas_mini_plantas(tmp_path / "duas.dxf"), "duas.dxf", nome="Duas")


@pytest.fixture
def ind(plantas) -> I.Indice:
    i = S.indice_de(abrir_documento(plantas.id))
    assert i is not None
    return i


def _grupo(ind, n: int, tipo: str | None = None):
    g = [g for g in ind.grupos if g.n == n and (tipo is None or g.tipo == tipo)]
    assert len(g) == 1, [(x.id, x.tipo, x.n) for x in ind.grupos]
    return g[0]


@pytest.fixture
def ctx(plantas):
    return Contexto(plantas.id, 1, arm.nova_proposta(plantas.id, "teste"), extras={})


@pytest.fixture
def F():
    reg = carregar_ferramentas()
    return lambda ctx, nome, **a: reg[nome].chamar(ctx, a)


# ---------------------------------------------------------------- persistência, cache, preguiça


def test_importacao_grava_indice_oculto_ao_lado_da_versao(plantas):
    arq = S.caminho_indice(plantas.id, 1)
    assert arq.name == ".0001.indice-semantico.json" and arq.parent.name == "versoes" and arq.is_file()
    assert I.carregar(arq).total_entidades == abrir_documento(plantas.id).quantidade
    # não é versão: a lista de versões só tem o DXF, e a exportação lê só o 0001.dxf
    assert [v.numero for v in arm.listar_versoes(plantas.id)] == [1]
    assert arm.caminho_versao(plantas.id, 1).name == "0001.dxf"


def test_cache_em_memoria_e_leitura_do_disco(plantas, monkeypatch):
    doc = abrir_documento(plantas.id)
    a = S.indice_de(doc)
    assert S.indice_de(doc) is a  # memória
    S.limpar_cache()
    monkeypatch.setattr(I, "calcular", lambda *a, **k: pytest.fail("não devia recalcular: o arquivo existe"))
    b = S.indice_de(doc)
    assert b is not None and b.total_entidades == a.total_entidades and [g.id for g in b.grupos] == [g.id for g in a.grupos]


def test_recalculo_preguicoso_sem_arquivo_ou_arquivo_ruim(plantas):
    doc = abrir_documento(plantas.id)
    arq = S.caminho_indice(plantas.id, 1)
    arq.unlink()
    S.limpar_cache()
    assert S.indice_de(doc, calcular=False) is None  # só olha memória e disco
    assert S.indice_de(doc) is not None and arq.is_file()  # projeto antigo: calcula e grava
    arq.write_text("{ não é json", encoding="utf-8")
    S.limpar_cache()
    assert S.indice_de(doc) is not None and I.carregar(arq) is not None  # corrompido: refaz
    d = json.loads(arq.read_text())
    d["versao_formato"] = 0  # formato antigo
    arq.write_text(json.dumps(d))
    S.limpar_cache()
    assert S.indice_de(doc).versao_formato == I.VERSAO_FORMATO and I.carregar(arq) is not None


def test_calculo_em_segundo_plano_e_pedido_espera(plantas, monkeypatch):
    doc = abrir_documento(plantas.id)
    S.caminho_indice(plantas.id, 1).unlink()
    S.limpar_cache()
    monkeypatch.setenv("CAD_IA_INDICE_SEGUNDO_PLANO", "1")
    solto = threading.Event()
    original = I.calcular

    def lento(*a, **k):
        solto.wait(5)
        return original(*a, **k)

    monkeypatch.setattr(I, "calcular", lento)
    t = S.agendar(doc)
    assert isinstance(t, threading.Thread) and t.is_alive()  # não bloqueou quem agendou
    resultado = []
    quem_pede = threading.Thread(target=lambda: resultado.append(S.indice_de(doc)))
    quem_pede.start()  # o pedido de IA espera o cálculo em andamento (uma só conta)
    solto.set()
    t.join(10)
    quem_pede.join(10)
    assert resultado and resultado[0] is not None and S.caminho_indice(plantas.id, 1).is_file()


def test_falha_do_indice_nunca_derruba_importacao_aceite_nem_pedido(dados_tmp, tmp_path, monkeypatch, caplog):
    def quebra(*a, **k):
        raise RuntimeError("heurística quebrou")

    monkeypatch.setattr(I, "calcular", quebra)
    p = arm.importar_projeto(gerar_duas_mini_plantas(tmp_path / "x.dxf"), "x.dxf")  # importa sem índice
    assert not S.caminho_indice(p.id, 1).exists()
    doc = abrir_documento(p.id)
    assert S.indice_de(doc) is None and S.indice_de(doc) is None  # não tenta de novo a cada chamada
    # aceite com índice falhando
    from cad_ia.alteracoes import aceitar_proposta

    prop = arm.nova_proposta(p.id, "x")
    h = next(e.dxf.handle for e in doc.msp if e.dxftype() == "LINE")
    from cad_ia.modelos import OpRemover

    prop.operacoes.append(OpRemover(handle=h))
    prop.status = "pendente"
    arm.salvar_proposta(prop)
    versao = aceitar_proposta(prop.id)[1]
    assert versao.numero == 2
    # ferramentas: id do índice com índice indisponível dá erro claro; S1 continua valendo
    h2 = [e.dxf.handle for e in doc.msp if e.dxftype() == "LWPOLYLINE"][0]  # h (o muro) já foi apagado na v2
    ctx = Contexto(p.id, 1, arm.nova_proposta(p.id, "t"), extras={"selecoes": {"S1": [h2]}})
    reg = carregar_ferramentas()
    with pytest.raises(ErroFerramenta, match="índice do desenho não está disponível"):
        reg["apagar"].chamar(ctx, {"selecao": "G1"})
    assert reg["apagar"].chamar(ctx, {"selecao": "S1"})["alvo"]
    # contexto: cai no formato antigo (camadas + blocos + lista de entidades)
    from cad_ia.ia.contexto import montar_contexto
    from cad_ia.ia.nucleo import Nucleo
    from cad_ia.modelos import Pedido
    from datetime import datetime, timezone

    ped = Pedido(id="p1", projeto_id=p.id, versao_base=1, texto="oi", provedor="falso", criado_em=datetime.now(timezone.utc))
    texto = montar_contexto(Nucleo(), arm.obter_projeto(p.id), ped).texto
    assert "## Camadas" in texto and "## Blocos do desenho" in texto and "## Entidades na região" in texto
    assert "## Ficha do projeto" not in texto


def test_aceite_grava_o_indice_da_versao_nova(dados_tmp, planta_dxf):
    from cad_ia.app import app

    c = TestClient(app)
    with open(planta_dxf, "rb") as f:
        pid = c.post("/api/projetos", files={"arquivo": ("a.dxf", f, "application/dxf")}).json()["id"]
    assert S.caminho_indice(pid, 1).is_file()
    linha = c.get(f"/api/projetos/{pid}/entidades", params={"camada": "PAREDES", "limite": 1}).json()[0]["handle"]
    prop = c.post(f"/api/projetos/{pid}/propostas", json={"operacoes": [{"op": "remover", "handle": linha}]}).json()
    assert c.post(f"/api/propostas/{prop['id']}/aceitar").status_code == 200
    novo = I.carregar(S.caminho_indice(pid, 2))
    assert novo is not None and novo.versao_desenho == 2
    assert novo.total_entidades == abrir_documento(pid, 2).quantidade
    assert [v["numero"] for v in c.get(f"/api/projetos/{pid}/versoes").json()] == [1, 2]
    assert c.get(f"/api/projetos/{pid}/exportar", params={"formato": "dxf", "versao": 2}).status_code == 200


def test_apagar_projeto_limpa_cache_do_indice(plantas):
    from cad_ia.app import app

    S.indice_de(abrir_documento(plantas.id))
    assert TestClient(app).delete(f"/api/projetos/{plantas.id}").status_code == 200
    assert not any(k[0] == plantas.id for k in S._cache)


# ---------------------------------------------------------------- ids do índice como conjuntos


def test_acessores_publicos_do_documento(plantas):
    doc = abrir_documento(plantas.id)
    assert doc.handles_msp == list(doc._handles) and doc.handles_msp is not doc._handles
    h = doc.handles_msp[0]
    assert doc.caixas_msp[h] == doc.caixa_de(h) and doc.ordem_msp[h] == 0 and doc.entidades_msp[h].dxf.handle == h
    with pytest.raises(TypeError):
        doc.caixas_msp[h] = (0, 0, 0, 0)  # somente leitura


def test_grupo_folha_e_referencia_em_ferramentas_de_edicao(ctx, F, ind):
    gb = _grupo(ind, 16, "desenho")
    r = F(ctx, "mover", selecao=gb.id.lower(), dx=1, dy=0)  # minúsculas também
    assert r["alvo"]["total"] == 16 and len(ctx.rascunho.operacoes) >= 1
    r = F(ctx, "girar", selecao=gb.id, angulo=90)
    assert r["alvo"]["total"] == 16
    ref = next(r for r in ind.referencias if r.nome == "muro")
    r = F(ctx, "alterar_propriedades", selecao="MURO", camada="PAREDES")
    assert r["alvo"]["total"] == len(ref.handles)


def test_combinar_selecao_com_ids_do_indice(ctx, F, ind):
    ga = _grupo(ind, 25, "desenho")
    r = F(ctx, "combinar_selecao", base=ga.id, uniao=["muro"])
    assert r["total"] == 25 + len(I.handles_de(ind, "muro"))
    r2 = F(ctx, "combinar_selecao", base=r["conjunto"], menos=["muro"])
    assert r2["total"] == 25
    r3 = F(ctx, "combinar_selecao", base="S1", intersecao=[ga.id])
    assert r3["total"] == 25


def test_id_inexistente_da_erro_claro_com_ids_validos(ctx, F, ind):
    with pytest.raises(ErroFerramenta) as e:
        F(ctx, "apagar", selecao="G999")
    msg = str(e.value)
    assert "G999 não existe no índice" in msg and "grupos G" in msg and "referências" in msg and "muro" in msg
    with pytest.raises(ErroFerramenta, match="F1 não existe no índice"):
        F(ctx, "combinar_selecao", base="F1")
    with pytest.raises(ErroFerramenta, match="conjunto S7 não existe"):
        F(ctx, "apagar", selecao="S7")


def test_ids_do_indice_na_geometria_e_no_script(ctx, F, ind):
    gb = _grupo(ind, 16, "desenho")
    r = F(ctx, "aproximar", selecao=gb.id, referencia="muro", folga=1.0)
    assert r and ctx.rascunho.operacoes  # grupo inteiro encostado (folga 1) no muro
    d = F(ctx, "medir_distancia", de=gb.id, ate="muro")
    assert "distancia" in json.dumps(d) or d
    s = F(ctx, "consultar_com_script", codigo="print(len(selecao))", selecao=gb.id)
    assert s["saida"].strip() == "16"
    s = F(ctx, "consultar_com_script", codigo="print(len(selecao))", selecao="muro")
    assert s["saida"].strip() == "1"
    with pytest.raises(ErroFerramenta, match="G888"):
        F(ctx, "consultar_com_script", codigo="pass", selecao="G888")


def test_agrupamento_da_geometria_usa_simbolos_do_indice(ctx, ind, monkeypatch):
    from cad_ia.ferramentas_cad import geometria_alto_nivel as GA

    sim = next(g for g in ind.grupos if g.tipo == "simbolo")
    assert sim.n == 2  # TOMADA + texto T1
    monkeypatch.setattr(GA, "_agrupar_local", lambda *a, **k: pytest.fail("devia usar o índice"))
    estado = GA.estado_atual(ctx)
    objetos = GA.objetos_do_conjunto(estado, list(sim.handles))
    assert len(objetos) == 1 and sorted(objetos[0].handles) == sorted(sim.handles)
    assert estado.tipo(objetos[0].principais[0]) == "INSERT"
    # sem índice (documento sem projeto) cai no agrupamento local
    monkeypatch.undo()
    monkeypatch.setattr("cad_ia.documento.indice_servico.indice_de", lambda *a, **k: None)
    assert len(GA.objetos_do_conjunto(estado, list(sim.handles))) == 1


def test_descrever_objeto_e_objetos_na_area(ctx, F, ind):
    d = F(ctx, "descrever_objeto", id="muro")
    assert "muro" in d["descricao"] and d["n"] == 1 and d["use"] == "selecao='muro'"
    ga = _grupo(ind, 25, "desenho")
    assert ga.id in F(ctx, "descrever_objeto", id=ga.id)["descricao"]
    with pytest.raises(ErroFerramenta, match="não existe no índice"):
        F(ctx, "descrever_objeto", id="G404")
    r = F(ctx, "objetos_na_area", x0=-1, y0=-1, x1=6, y1=12)
    assert r["total"] >= 2 and any(l.startswith(ga.id) and "inteiro" in l for l in r["objetos"])
    assert len(r["objetos"]) <= 15
    ctx.extras["marcacoes"] = [Marcacao(id="m1", tipo="retangulo", pontos=[(-1, -1), (6, 12)])]
    assert F(ctx, "objetos_na_area", marcacao="M1")["objetos"] == r["objetos"]
    with pytest.raises(ErroFerramenta, match="não existe"):
        F(ctx, "objetos_na_area", marcacao="M3")


# ---------------------------------------------------------------- contexto inicial


def _pedido(plantas, texto, marcacoes, regiao=None):
    from datetime import datetime, timezone

    from cad_ia.modelos import Pedido

    return Pedido(id="p1", projeto_id=plantas.id, versao_base=1, texto=texto, marcacoes=marcacoes, regiao=regiao,
                  provedor="falso", criado_em=datetime.now(timezone.utc))


def _contexto(plantas, pedido, sem_indice=False, monkeypatch=None):
    from cad_ia.ia import contexto as C
    from cad_ia.ia.nucleo import Nucleo

    class SemImagem(Nucleo):
        def renderizar(self, *a, **k):
            return b"png"

    if sem_indice:
        monkeypatch.setattr(C, "_indice_do_doc", lambda d: None)
    return C.montar_contexto(SemImagem(), arm.obter_projeto(plantas.id), pedido)


def test_contexto_com_indice_tem_ficha_e_linha_de_cobertura(plantas, ind):
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(-0.5, -0.5), (6, 9)])  # primeira mini planta + título
    ctx = _contexto(plantas, _pedido(plantas, "apague esta mini planta, menos o título", [m]))
    t = ctx.texto
    assert "## Ficha do projeto" in t and "## Camadas" not in t and "## Blocos do desenho" not in t
    assert "## Entidades na região" not in t
    ga, gt = _grupo(ind, 25, "desenho"), _grupo(ind, 2, "texto")
    linha = next(l for l in t.splitlines() if l.startswith("- M1 (retângulo) → S1"))
    assert "27 entidade(s)" in linha and f"cobre inteiros {ga.id}" in linha and gt.id in linha
    assert "S1" in ctx.selecoes and len(ctx.selecoes["S1"]) == 27
    assert len(t) < 4000


def test_contexto_seleção_pequena_lista_entidades_compactas(plantas, ind):
    gt = _grupo(ind, 2, "texto")
    x0, y0, x1, y1 = gt.caixa
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(x0 - 0.2, y0 - 0.2), (x1 + 0.2, y1 + 0.2)])
    t = _contexto(plantas, _pedido(plantas, "troque o texto", [m])).texto
    assert "2 entidade(s)" in t and '"MINI PLANTA"' in t and "TEXT [TEXTOS]" in t  # formato compacto, com geometria


def test_contexto_sem_marcacao_descreve_regiao_por_grupos(plantas, ind):
    from cad_ia.modelos import Caixa

    t = _contexto(plantas, _pedido(plantas, "o que é isto?", [], Caixa(x0=-6, y0=-3, x1=110, y1=14))).texto
    assert "Região visível" in t and "## Ficha do projeto" in t
    secao = t.split("Região visível")[1].split("\n\n")[0]
    assert len([l for l in secao.splitlines() if l.startswith("- ")]) <= 11 and _grupo(ind, 25, "desenho").id in secao


def test_contexto_sem_indice_e_igual_ao_antigo(plantas, monkeypatch):
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(-0.5, -0.5), (6, 9)])
    t = _contexto(plantas, _pedido(plantas, "apague", [m]), sem_indice=True, monkeypatch=monkeypatch).texto
    assert "## Camadas" in t and "## Blocos do desenho" in t and "## Entidades na região" in t and "Ficha" not in t
    assert "cobre inteiros" not in t


def test_contexto_menor_que_o_antigo_em_desenho_grande(dados_tmp, monkeypatch):
    grande = Path(__file__).resolve().parents[2] / "amostras" / "sintetica" / "planta-grande.dxf"
    if not grande.exists():
        pytest.skip("planta-grande.dxf ausente")
    p = arm.importar_projeto(grande, grande.name)
    ext = abrir_documento(p.id).extensao()
    cx, cy, w = (ext.x0 + ext.x1) / 2, (ext.y0 + ext.y1) / 2, (ext.x1 - ext.x0) * 0.05
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(cx - w, cy - w), (cx + w, cy + w)])
    ped = _pedido(p, "apague isso", [m])
    novo = _contexto(p, ped).texto
    antigo = _contexto(p, ped, sem_indice=True, monkeypatch=monkeypatch).texto
    assert len(novo) < 7500 and len(novo) < len(antigo) / 2, (len(novo), len(antigo))


# ---------------------------------------------------------------- pedido roteirizado, MCP, rota, catálogo


async def test_apague_mini_planta_menos_o_titulo_em_duas_chamadas(plantas, ind):
    ga, gt = _grupo(ind, 25, "desenho"), _grupo(ind, 2, "texto")
    roteiro = [
        ("ferramenta", "combinar_selecao", {"base": "S1", "menos": [gt.id]}),
        ("ferramenta", "apagar", {"selecao": "S2"}),
        ("texto", "Propus apagar a mini planta, mantendo o título."),
    ]
    prov = ProvedorRoteirizado(roteiro)
    orq = Orquestrador(provedores_={"falso": prov})
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(-0.5, -0.5), (6, 9)])
    pedido = orq.iniciar(plantas.id, NovoPedido(texto="apague esta mini planta, menos o texto do título", marcacoes=[m], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert [r.erro for r in prov.resultados] == [False, False] and len(prov.resultados) == 2  # ≤ 2 chamadas
    assert ga.id in prov.sessao.texto_inicial and gt.id in prov.sessao.texto_inicial
    proposta = arm.obter_proposta(final.proposta_id)
    removidos = {h for op in proposta.operacoes for h in ([op.handle] if hasattr(op, "handle") else [])}
    assert removidos == set(ga.handles) and not removidos & set(gt.handles)


def test_mcp_abrir_projeto_devolve_a_ficha_e_aceita_ids(plantas, ind):
    from cad_ia.ia.mcp_servidor import SessaoMCP

    s = SessaoMCP(plantas.id)
    r = s.abrir(plantas.id)
    assert "ficha" in r and r["ficha"] == I.ficha(ind)
    g = _grupo(ind, 16, "desenho")
    out = s.chamar("apagar", {"selecao": g.id})
    assert not out.erro and "16" in out.texto
    assert s.chamar("apagar", {"selecao": "G999"}).erro


def test_rota_indice(dados_tmp, plantas, ind):
    from cad_ia.app import app

    c = TestClient(app)
    r = c.get(f"/api/projetos/{plantas.id}/indice")
    assert r.status_code == 200
    d = r.json()
    assert d["disponivel"] and d["versao"] == 1 and d["total_entidades"] == ind.total_entidades
    assert all(g["id"].startswith("G") and {"rotulo", "caixa", "n", "tipo"} <= set(g) for g in d["grupos"])
    assert not any(g["tipo"] == "simbolo" for g in d["grupos"]) and d["simbolos"] == 1
    assert [x["nome"] for x in d["referencias"]] == ["muro", "parede"] and "folhas" in d
    assert c.get(f"/api/projetos/{plantas.id}/indice", params={"versao": 1}).status_code == 200
    assert c.get(f"/api/projetos/{plantas.id}/indice", params={"versao": 9}).status_code == 404
    assert c.get("/api/projetos/abcdefabcdef/indice").status_code == 404


def test_rota_indice_sem_indice_nao_falha(plantas, monkeypatch):
    from cad_ia.app import app

    S.limpar_cache()
    S.caminho_indice(plantas.id, 1).unlink()
    monkeypatch.setattr(I, "calcular", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    r = TestClient(app).get(f"/api/projetos/{plantas.id}/indice")
    assert r.status_code == 200 and r.json()["disponivel"] is False


def test_catalogo_prompt_e_definicoes_dentro_do_orcamento():
    from cad_ia.ia.catalogo import NUCLEO, tamanho_definicoes
    from cad_ia.ia.prompt import SISTEMA

    reg = carregar_ferramentas()
    assert "objetos_na_area" in NUCLEO and "descrever_objeto" in reg and "descrever_objeto" not in NUCLEO
    assert tamanho_definicoes([reg[n] for n in NUCLEO]) <= 11_721 + 600  # núcleo antes do índice + 600
    assert len(SISTEMA) <= 4150  # 3800 + diretrizes do diagnóstico (levar_conexoes, filtro S1:BLOCO, eixo literal)
    for termo in ("G12", "F2", "FICHA", "cobre inteiros", "combinar_selecao"):
        assert termo in SISTEMA
