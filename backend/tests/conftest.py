"""Fixtures do núcleo: plantas elétricas sintéticas geradas com ezdxf e dados num tmp."""

from __future__ import annotations

import math
import os
from pathlib import Path

import ezdxf
import pytest
from ezdxf.enums import TextEntityAlignment

# o índice semântico calcula na hora nos testes (em produção vai para uma thread)
os.environ.setdefault("CAD_IA_INDICE_SEGUNDO_PLANO", "0")
# o mapa do projeto não dispara a leitura com IA ao importar nos testes (os testes dele ligam na mão)
os.environ.setdefault("CAD_IA_MAPA_AUTO", "0")
os.environ.setdefault("CAD_IA_MAPA_SEGUNDO_PLANO", "0")


def _definir_blocos(doc) -> None:
    attr = {"height": 0.08, "layer": "0"}

    b = doc.blocks.new("TOMADA")
    b.add_circle((0, 0), 0.1)
    b.add_line((-0.1, 0), (0.1, 0))
    b.add_attdef("CIRCUITO", (0.12, 0.02), "1", dxfattribs=attr)
    b.add_attdef("POTENCIA", (0.12, -0.1), "100", dxfattribs=attr)

    b = doc.blocks.new("INTERRUPTOR")
    b.add_circle((0, 0), 0.06)
    b.add_line((0, 0), (0.12, 0.12))
    b.add_attdef("COMANDO", (0.1, 0.0), "a", dxfattribs=attr)

    b = doc.blocks.new("LUMINARIA")
    b.add_circle((0, 0), 0.15)
    b.add_line((-0.1, -0.1), (0.1, 0.1))
    b.add_line((-0.1, 0.1), (0.1, -0.1))
    b.add_attdef("CIRCUITO", (0.18, 0.05), "2", dxfattribs=attr)
    b.add_attdef("POTENCIA", (0.18, -0.07), "100", dxfattribs=attr)
    b.add_attdef("COMANDO", (-0.3, 0.05), "a", dxfattribs=attr)

    b = doc.blocks.new("QDL")
    b.add_lwpolyline([(-0.3, -0.1), (0.3, -0.1), (0.3, 0.1), (-0.3, 0.1)], close=True)
    b.add_attdef("NOME", (0, 0.15), "QDL", dxfattribs=attr)


def _comodo(msp, x: float, y: float, i: int, largura=4.0, altura=3.0) -> None:
    """Um cômodo: paredes, 2 tomadas, 1 luminária, 1 interruptor, eletroduto e texto."""
    msp.add_lwpolyline(
        [(x, y), (x + largura, y), (x + largura, y + altura), (x, y + altura)],
        close=True,
        dxfattribs={"layer": "PAREDES"},
    )
    circ = str(1 + i % 6)
    for k, (tx, ty) in enumerate([(x + 0.3, y + 0.3), (x + largura - 0.3, y + 0.3)]):
        t = msp.add_blockref("TOMADA", (tx, ty), dxfattribs={"layer": "TOMADAS"})
        t.add_auto_attribs({"CIRCUITO": circ, "POTENCIA": str(100 + 100 * k)})
    lum = msp.add_blockref(
        "LUMINARIA", (x + largura / 2, y + altura / 2), dxfattribs={"layer": "ILUMINACAO"}
    )
    lum.add_auto_attribs({"CIRCUITO": str(10 + i % 3), "POTENCIA": "60", "COMANDO": "a"})
    inter = msp.add_blockref(
        "INTERRUPTOR", (x + 0.4, y + altura - 0.3), dxfattribs={"layer": "ILUMINACAO", "rotation": 90}
    )
    inter.add_auto_attribs({"COMANDO": "a"})
    # eletroduto: polilinha com arco + linha reta
    msp.add_lwpolyline(
        [(x + 0.3, y + 0.3, 0), (x + largura / 2, y + altura / 2, 0.3), (x + largura - 0.3, y + 0.3, 0)],
        format="xyb",
        dxfattribs={"layer": "ELETRODUTOS"},
    )
    msp.add_line((x + 0.4, y + altura - 0.3), (x + largura / 2, y + altura / 2), dxfattribs={"layer": "ELETRODUTOS"})
    msp.add_text(
        f"SALA {i + 1}", height=0.15, dxfattribs={"layer": "TEXTOS", "insert": (x + 0.2, y + altura / 2 - 0.5)}
    )


def _prancha(doc) -> None:
    """Prancha A3 com uma viewport mostrando a planta e um carimbo (texto + bloco com atributo)."""
    lay = doc.layouts.new("A3 - ELETRICA")
    lay.page_setup(size=(420, 297), margins=(0, 0, 0, 0), units="mm")
    lay.add_viewport(center=(200, 150), size=(300, 200), view_center_point=(4, 3), view_height=10)
    lay.add_lwpolyline([(10, 10), (410, 10), (410, 287), (10, 287)], close=True, dxfattribs={"layer": "0"})
    lay.add_text("PROJETO ELETRICO", height=5, dxfattribs={"layer": "TEXTOS", "insert": (300, 20)})
    b = doc.blocks.new("CARIMBO")
    b.add_lwpolyline([(0, 0), (100, 0), (100, 30), (0, 30)], close=True)
    b.add_attdef("FOLHA", (5, 5), "01", dxfattribs={"height": 3})
    c = lay.add_blockref("CARIMBO", (300, 30))
    c.add_auto_attribs({"FOLHA": "01/03"})


def gerar_planta(caminho: Path, nx: int = 2, ny: int = 2, extras: bool = True, prancha: bool = False) -> Path:
    """Planta elétrica sintética em metros. Cada cômodo gera ~8 entidades no model space."""
    doc = ezdxf.new("R2018", setup=True, units=6)
    for nome, cor in [("PAREDES", 7), ("TOMADAS", 1), ("ILUMINACAO", 2), ("ELETRODUTOS", 4), ("TEXTOS", 3), ("QUADRO", 5)]:
        doc.layers.add(nome, color=cor)
    _definir_blocos(doc)
    msp = doc.modelspace()
    i = 0
    for ix in range(nx):
        for iy in range(ny):
            _comodo(msp, ix * 4.0, iy * 3.0, i)
            i += 1
    if extras:
        qdl = msp.add_blockref("QDL", (-1.0, 1.0), dxfattribs={"layer": "QUADRO"})
        qdl.add_auto_attribs({"NOME": "QDL-01"})
        msp.add_circle((-1.0, 3.0), 0.25, dxfattribs={"layer": "QUADRO"})
        msp.add_arc((-1.0, 4.0), 0.3, 0, 90, dxfattribs={"layer": "QUADRO"})
        msp.add_mtext("NOTAS:\\PCondutores em cobre", dxfattribs={"layer": "TEXTOS", "insert": (-2.0, -1.0), "char_height": 0.12, "width": 3})
        t = msp.add_text("LEGENDA", height=0.2, dxfattribs={"layer": "TEXTOS"})
        t.set_placement((-1.0, -2.0), align=TextEntityAlignment.MIDDLE_CENTER)
        msp.add_point((-1.5, -1.5), dxfattribs={"layer": "0"})
        msp.add_ellipse((-1.0, 6.0), major_axis=(0.5, 0), ratio=0.5, dxfattribs={"layer": "0"})
        msp.add_spline([(0, -3), (1, -2.5), (2, -3), (3, -2.5)], dxfattribs={"layer": "0"})
        h = msp.add_hatch(color=8, dxfattribs={"layer": "PAREDES"})
        h.paths.add_polyline_path([(-3, 0), (-2.8, 0), (-2.8, 3), (-3, 3)], is_closed=True)
        dim = msp.add_linear_dim(base=(0, -0.6), p1=(0, 0), p2=(4, 0), dxfattribs={"layer": "TEXTOS"})
        dim.render()
        # arco com extrusão invertida (comum em DWG espelhado)
        msp.add_arc((2.0, 0.0), 0.2, 0, 90, dxfattribs={"layer": "0", "extrusion": (0, 0, -1)})
    if prancha:
        _prancha(doc)
    doc.saveas(caminho)
    return caminho


@pytest.fixture
def dados_tmp(tmp_path, monkeypatch) -> Path:
    d = tmp_path / "dados"
    d.mkdir()
    monkeypatch.setenv("CAD_IA_DADOS", str(d))
    from cad_ia import documento

    documento.limpar_cache()
    return d


@pytest.fixture
def planta_dxf(tmp_path) -> Path:
    return gerar_planta(tmp_path / "planta teste.dxf")


@pytest.fixture
def projeto(dados_tmp, planta_dxf):
    from cad_ia.armazenamento import importar_projeto

    return importar_projeto(planta_dxf, "planta teste.dxf", nome="Planta teste")


@pytest.fixture
def projeto_prancha(dados_tmp, tmp_path):
    from cad_ia.armazenamento import importar_projeto

    caminho = gerar_planta(tmp_path / "planta prancha.dxf", prancha=True)
    return importar_projeto(caminho, "planta prancha.dxf", nome="Planta com prancha")


def _handle(doc, tipo: str, camada: str | None = None, bloco: str | None = None) -> str:
    for e in doc.doc.modelspace():
        if e.dxftype() != tipo:
            continue
        if camada and e.dxf.layer != camada:
            continue
        if bloco and e.dxf.name != bloco:
            continue
        return e.dxf.handle
    raise AssertionError(f"sem {tipo} {camada} {bloco}")


@pytest.fixture
def achar():
    return _handle


if os.environ.get("CAD_IA_GERAR_GRANDE"):
    # uv run python -c "import tests.conftest" com CAD_IA_GERAR_GRANDE=caminho gera a planta grande
    gerar_planta(Path(os.environ["CAD_IA_GERAR_GRANDE"]), nx=50, ny=50)

