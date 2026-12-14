"""Testes da conversão DWG⇄DXF e da auditoria de fidelidade.

Os que dependem de binário externo (ODA, CADCraft, LibreDWG) pulam se ele faltar."""

from __future__ import annotations

import filecmp
import shutil
from pathlib import Path

import ezdxf
import pytest

from cad_ia import config
from cad_ia.conversao import (
    ErroConversao,
    auditar,
    detectar_formato,
    exportar,
    exportar_com_relatorio,
    importar,
)
from cad_ia.conversao import auditoria as aud
from cad_ia.conversao import rotas

PLANTA = config.AMOSTRAS / "sintetica" / "planta-eletrica.dxf"
RECURSOS = config.AMOSTRAS / "sintetica" / "planta-recursos.dxf"

tem_oda = pytest.mark.skipif(not rotas.ROTAS["oda"].disponivel(), reason="ODA File Converter ausente")
tem_cadcraft = pytest.mark.skipif(not rotas.ROTAS["cadcraft"].disponivel(), reason="CADCraft CLI ausente")
tem_libredwg = pytest.mark.skipif(not rotas.ROTAS["libredwg"].disponivel(), reason="LibreDWG ausente")
alguma_rota = pytest.mark.skipif(
    not any(r.disponivel() for r in rotas.ROTAS.values()), reason="nenhuma rota DWG instalada"
)


@pytest.fixture(autouse=True)
def _sem_cache():
    aud._CACHE.clear()
    yield
    aud._CACHE.clear()


@pytest.fixture
def planta(tmp_path: Path) -> Path:
    destino = tmp_path / "planta.dxf"
    shutil.copyfile(PLANTA, destino)
    return destino


def _editar(origem: Path, destino: Path, funcao) -> Path:
    doc = ezdxf.readfile(origem)
    funcao(doc)
    doc.saveas(destino)
    return destino


# ----------------------------------------------------------------- amostra sintética


def test_amostra_sintetica_tem_o_que_o_plano_pede():
    doc = ezdxf.readfile(PLANTA)
    assert doc.header["$INSUNITS"] == 6
    msp = doc.modelspace()
    tipos = {e.dxftype() for e in msp}
    assert {"LINE", "LWPOLYLINE", "TEXT", "MTEXT", "INSERT", "HATCH", "DIMENSION"} <= tipos
    blocos = {
        "TUG": {"CIRCUITO", "POTENCIA", "ALTURA"},
        "TUE": {"CIRCUITO", "POTENCIA", "DESCRICAO"},
        "INTERRUPTOR": {"CIRCUITO", "COMANDO"},
        "PONTO_LUZ": {"CIRCUITO", "POTENCIA", "COMANDO"},
    }
    for nome, tags in blocos.items():
        assert {a.dxf.tag for a in doc.blocks.get(nome).attdefs()} == tags
    assert "QDC" in doc.blocks
    for nome in ("TUG", "TUE", "INTERRUPTOR", "PONTO_LUZ", "QDC"):
        refs = msp.query(f"INSERT[name=='{nome}']")
        assert len(refs) > 0 and all(r.dxf.layer.startswith("ELE-") for r in refs)
    assert msp.query("LWPOLYLINE[layer=='ELE-ELETRODUTO']")
    assert msp.query("LWPOLYLINE[layer=='ARQ-PAREDE']")
    assert doc.styles.get("ROMANS").dxf.font == "romans.shx"
    assert "PRANCHA-01" in [l.name for l in doc.layouts]
    assert len(doc.audit().errors) == 0


# ----------------------------------------------------------------- auditoria


def test_auditar_mesmo_arquivo_ok(planta):
    rel = auditar(planta, planta)
    assert rel.veredito == "ok"
    assert rel.a.total_entidades == 259
    assert rel.a.insercoes["TUG"] > 0
    assert any(k.startswith("TUG|CIRCUITO=") for k in rel.a.atributos)
    assert rel.a.estilos_texto["ROMANS"] == "romans.shx"
    assert rel.a.layouts.get("PRANCHA-01", 0) > 0
    assert "Veredito: ok" in rel.markdown()


def test_auditar_detecta_perdas_graves(planta, tmp_path):
    def estragar(doc):
        msp = doc.modelspace()
        msp.delete_entity(msp.query("INSERT[name=='TUG']").first)
        tue = msp.query("INSERT[name=='TUE']").first
        tue.get_attrib("POTENCIA").dxf.text = "9999W"
        texto = msp.query("TEXT").first
        texto.dxf.text = "OUTRO TEXTO"
        for e in msp.query("*[layer=='ELE-INTERRUPTOR']"):
            e.dxf.layer = "0"

    b = _editar(planta, tmp_path / "estragada.dxf", estragar)
    rel = auditar(planta, b)
    assert rel.veredito == "perdas_graves"
    categorias = {d.categoria for d in rel.diferencas if d.gravidade == "grave"}
    assert {"entidades", "blocos", "atributos", "textos", "camadas", "geometria"} <= categorias
    md = rel.markdown()
    assert "perdas graves" in md and "TUG" in md


def test_auditar_perda_leve_de_fonte(planta, tmp_path):
    b = _editar(planta, tmp_path / "fonte.dxf", lambda doc: setattr(doc.styles.get("ROMANS").dxf, "font", "txt.shx"))
    rel = auditar(planta, b)
    assert rel.veredito == "perdas"
    assert [d.item for d in rel.diferencas if d.categoria == "estilos"] == ["ROMANS"]


def test_auditar_geometria_movida(planta, tmp_path):
    def mover(doc):
        doc.modelspace().query("LINE").first.translate(0.5, 0, 0)

    rel = auditar(planta, _editar(planta, tmp_path / "movida.dxf", mover))
    geo = [d for d in rel.diferencas if d.categoria == "geometria"]
    assert geo and "LINE 1" in geo[0].detalhe
    assert rel.veredito == "perdas"  # 1 de 259 entidades: abaixo de 1%


def test_auditar_unidade_mudou(planta, tmp_path):
    b = _editar(planta, tmp_path / "mm.dxf", lambda doc: doc.header.__setitem__("$INSUNITS", 4))
    rel = auditar(planta, b)
    assert rel.veredito == "perdas_graves"
    assert any(d.categoria == "unidades" for d in rel.diferencas)


def test_relatorio_serializa_em_json(planta):
    rel = auditar(planta, planta)
    dados = rel.model_dump(mode="json")
    assert dados["veredito"] == "ok"
    assert "geometria" not in dados["a"]  # assinaturas ficam só em memória


# ----------------------------------------------------------------- importar / exportar (DXF)


def test_detectar_formato(planta, tmp_path):
    assert detectar_formato(planta) == "dxf"
    falso = tmp_path / "x.dwg"
    falso.write_bytes(b"AC1032" + b"\0" * 100)
    assert detectar_formato(falso) == "dwg"
    dxf_com_nome_errado = tmp_path / "y.dwg"
    shutil.copyfile(planta, dxf_com_nome_errado)
    assert detectar_formato(dxf_com_nome_errado) == "dxf"


def test_importar_dxf_copia_byte_a_byte(planta, tmp_path):
    destino = tmp_path / "versoes" / "0001.dxf"
    rel = importar(planta, destino)
    assert rel.rota == "ezdxf" and rel.formato_origem == "dxf"
    assert filecmp.cmp(planta, destino, shallow=False)
    assert rel.auditoria is not None and rel.auditoria.veredito == "ok"
    assert not rel.recuperado


def test_importar_dxf_com_defeito_usa_recover(tmp_path):
    # DXF com um grupo de código inválido no meio das entidades: readfile falha, recover conserta
    texto = PLANTA.read_text(encoding="utf-8")
    i = texto.index("\nENTITIES\n") + len("\nENTITIES\n")
    quebrado = texto[:i] + "  0\nLINE\n  5\nFFFF01\n  8\n0\n 10\n1.5x\n 20\n0\n 11\n1\n 21\n1\n" + texto[i:]
    origem = tmp_path / "quebrado.dxf"
    origem.write_text(quebrado, encoding="utf-8")
    destino = tmp_path / "importado.dxf"
    rel = importar(origem, destino)
    ezdxf.readfile(destino)  # tem que abrir direto depois da importação
    assert rel.rota == "ezdxf"
    assert rel.recuperado or any("correção" in a or "recuper" in a for a in rel.avisos)


def test_importar_lixo_da_erro_claro(tmp_path):
    lixo = tmp_path / "lixo.dxf"
    lixo.write_text("  0\nSECTION\n  2\nENTITIES\n  0\nLINE\n 10\nabc\n 20\nxyz\n  0\nENDSEC\n  0\nEOF\n")
    with pytest.raises(ErroConversao):
        importar(lixo, tmp_path / "saida.dxf")


def test_exportar_dxf_copia(planta, tmp_path):
    destino = tmp_path / "saida.dxf"
    assert exportar(planta, destino, "dxf") == []
    assert filecmp.cmp(planta, destino, shallow=False)


def test_exportar_formato_invalido(planta, tmp_path):
    with pytest.raises(ErroConversao):
        exportar(planta, tmp_path / "x.pdf", "pdf")  # type: ignore[arg-type]


def test_ordem_das_rotas(monkeypatch):
    monkeypatch.setenv("CAD_IA_ROTA_DWG", "cadcraft, oda")
    assert rotas.ordem_importacao() == ["cadcraft", "oda"]
    assert rotas.ordem_exportacao() == ["cadcraft", "oda"]
    monkeypatch.setenv("CAD_IA_ROTA_DWG_EXPORTAR", "libredwg")
    assert rotas.ordem_exportacao() == ["libredwg"]
    monkeypatch.setenv("CAD_IA_ROTA_DWG", "autocad")
    with pytest.raises(ErroConversao):
        rotas.ordem_importacao()
    monkeypatch.setenv("CAD_IA_VERSAO_DWG", "2019")
    with pytest.raises(ErroConversao):
        rotas.versao_dwg()


def test_sem_rota_disponivel_da_erro_claro(planta, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_ODA", str(tmp_path / "nao-existe"))
    monkeypatch.setenv("CAD_IA_LIBREDWG", str(tmp_path / "nao-existe"))
    monkeypatch.setattr(config, "CADCRAFT_CLI", tmp_path / "nao-existe")
    with pytest.raises(ErroConversao, match="nenhuma rota"):
        exportar(planta, tmp_path / "x.dwg", "dwg")


# ----------------------------------------------------------------- rotas externas


@tem_oda
def test_oda_ida_e_volta_sem_perdas(planta, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_ROTA_DWG", "oda")
    dwg = tmp_path / "planta.dwg"
    avisos, rel, rota = exportar_com_relatorio(RECURSOS, dwg, "dwg")
    assert rota == "oda" and dwg.read_bytes()[:6] == b"AC1032"
    assert rel is not None and rel.veredito == "ok", rel.markdown()
    assert avisos == []
    imp = importar(dwg, tmp_path / "volta.dxf")
    assert imp.rota == "oda" and imp.formato_origem == "dwg"
    ezdxf.readfile(tmp_path / "volta.dxf")
    rel2 = auditar(RECURSOS, tmp_path / "volta.dxf")
    assert rel2.veredito == "ok", rel2.markdown()


@tem_oda
def test_oda_versao_dwg_2010(planta, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_ROTA_DWG", "oda")
    monkeypatch.setenv("CAD_IA_VERSAO_DWG", "2010")
    dwg = tmp_path / "planta.dwg"
    exportar(planta, dwg, "dwg")
    assert dwg.read_bytes()[:6] == b"AC1024"


@tem_cadcraft
def test_cadcraft_converte_planta(planta, tmp_path):
    dwg = tmp_path / "p.dwg"
    rotas.ROTAS["cadcraft"].dxf_para_dwg(planta, dwg)
    dxf = tmp_path / "p.dxf"
    rotas.ROTAS["cadcraft"].dwg_para_dxf(dwg, dxf)
    rel = auditar(planta, dxf)
    assert rel.b.total_entidades == rel.a.total_entidades


@tem_libredwg
@tem_oda
def test_libredwg_le_dwg_da_oda(planta, tmp_path):
    dwg = tmp_path / "p.dwg"
    rotas.ROTAS["oda"].dxf_para_dwg(planta, dwg)
    rel = aud.comparar(aud.resumir(planta), aud.resumir(dwg, "libredwg"))
    assert rel.veredito == "ok", rel.markdown()


@tem_cadcraft
def test_fallback_quando_a_primeira_rota_falta(planta, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_ODA", str(tmp_path / "nao-existe"))
    monkeypatch.setenv("CAD_IA_ROTA_DWG", "oda,cadcraft")
    monkeypatch.setenv("CAD_IA_VERIFICAR_CONVERSAO", "0")
    dwg = tmp_path / "p.dwg"
    avisos, _, rota = exportar_com_relatorio(planta, dwg, "dwg")
    assert rota == "cadcraft"
    assert any("fallback" in a for a in avisos)
    rel = importar(dwg, tmp_path / "p.dxf")
    assert rel.rota == "cadcraft"
    assert [t.rota for t in rel.tentativas] == ["oda", "cadcraft"]
    assert rel.tentativas[0].erro == "indisponível"


@alguma_rota
def test_cli_fidelidade_escreve_relatorio(tmp_path):
    from cad_ia.conversao import fidelidade

    saida = tmp_path / "fidelidade.md"
    rota = next(n for n, r in rotas.ROTAS.items() if r.disponivel())
    assert fidelidade.main([str(PLANTA), "--saida", str(saida), "--rotas", rota]) == 0
    texto = saida.read_text(encoding="utf-8")
    assert "Placar por rota" in texto and "planta-eletrica.dxf" in texto and "Recomendação" in texto
