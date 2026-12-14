"""Índice semântico (documento/indice.py): folhas, grupos, referências, elétrica, ficha, consulta, persistência."""

from __future__ import annotations

import time
from pathlib import Path

import ezdxf
import pytest

from cad_ia.documento import indice as I
from cad_ia.documento.documento import Documento, ler_dxf

AMOSTRAS = Path(__file__).resolve().parents[2] / "amostras" / "sintetica"
PLANTA = AMOSTRAS / "planta-eletrica.dxf"
GRANDE = AMOSTRAS / "planta-grande.dxf"


@pytest.fixture(scope="module")
def doc() -> Documento:
    if not PLANTA.exists():
        pytest.skip("planta sintética ausente")
    return Documento(ler_dxf(PLANTA))


@pytest.fixture(scope="module")
def ind(doc) -> I.Indice:
    return I.calcular(doc)


def _por_tipo(ind, tipo):
    return [g for g in ind.grupos if g.tipo == tipo]


def test_simbolos_com_textos_formam_grupos(doc, ind):
    inserts = {e.dxf.handle: e.dxf.name for e in doc.msp if e.dxftype() == "INSERT"}
    simbolos = _por_tipo(ind, "simbolo")
    # cada INSERT está em exatamente um grupo de símbolo, do próprio bloco
    donos = {}
    for g in simbolos:
        ins = [h for h in g.handles if h in inserts]
        assert len(ins) == 1
        assert g.bloco == inserts[ins[0]]
        donos[ins[0]] = g
    assert set(donos) == set(inserts)
    # pelo menos um símbolo levou o texto ao lado (fiação "2-6 #2,5") e nenhum levou texto longe
    assert any(g.por_tipo.get("TEXT") for g in simbolos)
    for g in simbolos:
        assert g.n <= 6
    tug = [g for g in simbolos if g.bloco == "TUG"]
    assert len(tug) == sum(1 for n in inserts.values() if n == "TUG")


def test_quadro_de_cargas_e_um_grupo(doc, ind):
    tabelas = _por_tipo(ind, "tabela")
    assert len(tabelas) == 1
    t = tabelas[0]
    camadas_doc = {h: doc.entidade_dxf(h).dxf.layer for h in t.handles}
    assert set(camadas_doc.values()) == {"ELE-QUADRO-CARGAS"}
    total = sum(1 for e in doc.msp if e.dxf.layer == "ELE-QUADRO-CARGAS")
    assert t.n == total  # a tabela inteira, sem partir em colunas
    assert "QUADRO DE CARGAS" in t.rotulo.upper()


def test_planta_principal_e_legenda(ind):
    desenhos = _por_tipo(ind, "desenho")
    assert desenhos and desenhos[0].n > 100  # a planta é o maior grupo de desenho
    assert any(g.tipo == "legenda" for g in ind.grupos)


def test_paredes_como_referencia(doc, ind):
    ref = next(r for r in ind.referencias if r.nome == "parede")
    esperado = {e.dxf.handle for e in doc.msp if e.dxf.layer == "ARQ-PAREDE"}
    assert set(ref.handles) == esperado
    assert ref.comprimento > 0 and ref.comprimento_m and ref.caixa[2] > ref.caixa[0]
    assert I.handles_de(ind, "Parede") == ref.handles  # sem diferenciar maiúsculas
    assert "parede" in I.descrever(ind, "parede")


def test_eletrica(ind):
    e = ind.eletrica
    assert [q.nome for q in e.quadros] == ["QDC"] and e.quadros[0].grupo
    assert len(e.circuitos) == 9
    c1 = next(c for c in e.circuitos if c.numero == "1")
    assert c1.pontos and c1.tag == "CIRCUITO" and c1.identificacao == "atributo:CIRCUITO"
    assert "CIRCUITO" in e.padrao_circuito
    ligados = [t for t in e.eletrodutos if t.pontas[0] or t.pontas[1]]
    assert len(ligados) >= 10  # a maioria dos trechos encosta em algum símbolo


def test_papeis(ind):
    camadas = {c.nome: c.papel for c in ind.camadas}
    assert camadas["ARQ-PAREDE"] == "parede"
    assert camadas["ELE-ELETRODUTO"] == "eletroduto"
    assert camadas["ARQ-COTA"] == "cota"
    blocos = {b.nome: b for b in ind.blocos}
    assert "tomada" in blocos["TUG"].papel.lower() and "CIRCUITO" in blocos["TUG"].tags
    assert blocos["PORTA"].papel == "porta"


def test_ficha_cabe_no_tamanho(ind):
    f = I.ficha(ind)
    assert len(f) <= 1200
    for trecho in ("Camadas:", "Blocos:", "Elétrica:", "Referências:", "Grupos:", "Desenho em m"):
        assert trecho in f


def test_ficha_pior_caso_cortada():
    camadas = [I.CamadaPapel(nome=f"CAMADA-MUITO-LONGA-{i}", papel="desenho (sem papel claro)", n=1000 - i) for i in range(300)]
    blocos = [I.BlocoPapel(nome=f"BLOCO_COM_NOME_GRANDE_{i}", papel="sem papel claro", n=50, tags=["A", "B", "C"]) for i in range(300)]
    grupos = [I.Grupo(id=f"G{i}", tipo="desenho", caixa=[0, 0, 1, 1], rotulo="um rótulo comprido de grupo " * 2, n=10) for i in range(1, 400)]
    folhas = [I.Folha(id=f"F{i}", caixa=[0, 0, 1, 1], rotulo="título de folha bem comprido " * 2, n=5) for i in range(1, 50)]
    ind = I.Indice(extensao=[0, 0, 100, 100], unidade_efetiva="m", total_entidades=99999, camadas=camadas, blocos=blocos,
                   grupos=grupos, folhas=folhas)
    f = I.ficha(ind)
    assert len(f) <= 2000
    assert "+" in f


def test_ids_estaveis(doc, ind):
    outro = I.calcular(Documento(ler_dxf(PLANTA)))
    a, b = ind.model_dump(), outro.model_dump()
    a.pop("tempo_s"), b.pop("tempo_s")
    assert a == b


def test_cobertura_inteira_e_parcial(ind):
    tabela = _por_tipo(ind, "tabela")[0]
    x0, y0, x1, y1 = tabela.caixa
    cob = I.cobertura(ind, [x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5])
    assert [c.id for c in cob if c.cobertura == "inteiro"] == [tabela.id]
    meio = I.cobertura(ind, [x0 - 0.5, y0 - 0.5, (x0 + x1) / 2, y1 + 0.5])
    parcial = next(c for c in meio if c.id == tabela.id)
    assert parcial.cobertura == "parcial" and 0.2 < parcial.fracao < 0.8
    # polígono (triângulo que cobre a tabela toda)
    tri = [(x0 - 10, y0 - 10), (x1 + 50, y0 - 10), (x0 - 10, y1 + 50)]
    assert any(c.id == tabela.id and c.cobertura == "inteiro" for c in I.cobertura(ind, tri))
    assert I.cobertura(ind, [1e6, 1e6, 1e6 + 1, 1e6 + 1]) == []


def test_descrever_e_handles(ind):
    g = _por_tipo(ind, "tabela")[0]
    linha = I.descrever(ind, g.id)
    assert linha.startswith(f"{g.id}: tabela") and str(g.n) in linha
    assert I.handles_de(ind, g.id.lower()) == g.handles
    with pytest.raises(KeyError):
        I.handles_de(ind, "G9999")


def test_persistencia(ind, tmp_path):
    p = tmp_path / "sub" / "indice.json"
    I.salvar(ind, p)
    volta = I.carregar(p)
    assert volta is not None and volta.model_dump() == ind.model_dump()
    # outra versão de formato, arquivo corrompido ou ausente: None (o chamador recalcula)
    import json

    dados = json.loads(p.read_text())
    dados["versao_formato"] = I.VERSAO_FORMATO + 1
    p.write_text(json.dumps(dados))
    assert I.carregar(p) is None
    p.write_text("{truncado")
    assert I.carregar(p) is None
    assert I.carregar(tmp_path / "nao-existe.json") is None


def test_folhas_e_grupos_isolados(tmp_path):
    """Duas folhas (uma dentro da outra) com desenho dentro; mini planta isolada recebe um grupo próprio."""
    d = ezdxf.new("R2018", setup=True)
    d.header["$INSUNITS"] = 6
    msp = d.modelspace()
    msp.add_lwpolyline([(0, 0), (100, 0), (100, 70), (0, 70)], close=True, dxfattribs={"layer": "MOLDURA"})
    msp.add_lwpolyline([(5, 5), (60, 5), (60, 65), (5, 65)], close=True, dxfattribs={"layer": "MOLDURA"})
    for i in range(40):  # desenho grande na folha interna
        msp.add_line((6 + i, 6), (6 + i, 64), dxfattribs={"layer": "PAREDE"})
    msp.add_text("PLANTA BAIXA", height=2, dxfattribs={"insert": (10, 60)})
    for i in range(35):  # mini planta isolada na folha externa
        msp.add_line((70, 10 + i * 0.5), (90, 10 + i * 0.5), dxfattribs={"layer": "MINI"})
    msp.add_text("IMPLANTACAO", height=2, dxfattribs={"insert": (70, 6)})
    caminho = tmp_path / "t.dxf"
    d.saveas(caminho)
    ind = I.calcular(Documento(ler_dxf(caminho)), com_eletrica=False)
    assert len(ind.folhas) == 2
    assert ind.folhas[1].pai == "F1"
    assert "PLANTA" in ind.folhas[1].rotulo.upper()
    mini = [g for g in ind.grupos if "MINI" in g.por_camada]
    assert len(mini) == 1 and mini[0].n >= 35 and mini[0].folha == "F1"
    assert "IMPLANTACAO" in mini[0].rotulo.upper()
    cob = I.cobertura(ind, [65, 0, 95, 40])
    assert any(c.id == mini[0].id and c.cobertura == "inteiro" for c in cob)


def test_planta_grande_rapida():
    if not GRANDE.exists():
        pytest.skip("planta grande ausente")
    d = Documento(ler_dxf(GRANDE))
    t0 = time.perf_counter()
    ind = I.calcular(d)
    dt = time.perf_counter() - t0  # meta 5 s (3,1 s medido isolado); folga para a suíte rodando em paralelo
    assert d.quantidade > 15000
    assert dt < 8.0, f"índice levou {dt:.1f} s"
    assert len(I.ficha(ind)) <= 1500
