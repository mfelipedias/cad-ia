"""Gera a planta de exemplo do mock (DXF + fixture JSON com entidades no formato do contrato).

Uso: cd backend && uv run python ../frontend/mock/gerar_amostra.py
Só serve ao modo mock do frontend. A amostra oficial é amostras/sintetica/planta-eletrica.dxf.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import ezdxf

AQUI = Path(__file__).resolve().parent
OX, OY = 250_000.0, 120_000.0  # deslocamento grande de propósito (testa o origin do dxf-viewer)

doc = ezdxf.new("R2018", setup=True)
doc.header["$INSUNITS"] = 4  # mm
msp = doc.modelspace()

camadas = {
    "ARQ-PAREDES": 8,
    "ARQ-TEXTOS": 9,
    "ELE-TOMADAS": 1,
    "ELE-ILUMINACAO": 2,
    "ELE-INTERRUPTORES": 6,
    "ELE-ELETRODUTOS": 4,
    "ELE-QUADROS": 5,
    "ELE-TEXTOS": 3,
}
for nome, cor in camadas.items():
    doc.layers.add(nome, color=cor)


def p(x: float, y: float) -> tuple[float, float]:
    return (OX + x, OY + y)


# ---------------------------------------------------------------- blocos
b = doc.blocks.new("TOMADA_TUG")
b.add_lwpolyline([(-100, 0), (100, 0), (0, 170)], close=True)
b.add_line((0, 0), (0, -60))
b.add_attdef("CIRCUITO", (130, 40), dxfattribs={"height": 90})
b.add_attdef("POT", (130, -80), dxfattribs={"height": 60})

b = doc.blocks.new("TOMADA_TUE")
b.add_lwpolyline([(-100, 0), (100, 0), (0, 170)], close=True)
b.add_hatch(color=256).paths.add_polyline_path([(-100, 0), (100, 0), (0, 170)])
b.add_attdef("CIRCUITO", (130, 40), dxfattribs={"height": 90})
b.add_attdef("POT", (130, -80), dxfattribs={"height": 60})

b = doc.blocks.new("LUMINARIA")
b.add_circle((0, 0), 150)
b.add_line((-106, -106), (106, 106))
b.add_line((-106, 106), (106, -106))
b.add_attdef("CIRCUITO", (180, 40), dxfattribs={"height": 90})
b.add_attdef("COMANDO", (180, -90), dxfattribs={"height": 70})

b = doc.blocks.new("INTERRUPTOR_S")
b.add_circle((0, 0), 60)
b.add_line((40, 40), (140, 140))
b.add_attdef("COMANDO", (90, -100), dxfattribs={"height": 70})

b = doc.blocks.new("QDC")
b.add_lwpolyline([(-300, -120), (300, -120), (300, 120), (-300, 120)], close=True)
b.add_line((-300, -120), (300, 120))
b.add_attdef("NOME", (-300, 180), dxfattribs={"height": 120})

# ---------------------------------------------------------------- paredes (casa 12 x 9 m)
E = 150
ext = [(0, 0), (12000, 0), (12000, 9000), (0, 9000)]
msp.add_lwpolyline([p(*q) for q in ext], close=True, dxfattribs={"layer": "ARQ-PAREDES"})
msp.add_lwpolyline([p(E, E), p(12000 - E, E), p(12000 - E, 9000 - E), p(E, 9000 - E)],
                   close=True, dxfattribs={"layer": "ARQ-PAREDES"})
for linha in [((5000, E), (5000, 4200)), ((5000, 5200), (5000, 9000 - E)),
              ((E, 5000), (3200, 5000)), ((4000, 5000), (5000, 5000)),
              ((5000, 4500), (8000, 4500)), ((8800, 4500), (12000 - E, 4500))]:
    msp.add_line(p(*linha[0]), p(*linha[1]), dxfattribs={"layer": "ARQ-PAREDES"})
# porta (arco)
msp.add_arc(p(5000, 4200), 1000, 90, 180, dxfattribs={"layer": "ARQ-PAREDES"})

comodos = [("SALA", 2500, 2500), ("COZINHA", 8500, 2200), ("QUARTO 1", 2500, 7000),
           ("QUARTO 2", 8500, 6800), ("CIRCULAÇÃO", 5900, 4900)]
for nome, x, y in comodos:
    msp.add_text(nome, height=220, dxfattribs={"layer": "ARQ-TEXTOS"}).set_placement(
        p(x, y), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
msp.add_mtext("PLANTA BAIXA — INSTALAÇÕES ELÉTRICAS\nESC. 1:50", dxfattribs={
    "layer": "ELE-TEXTOS", "char_height": 250, "insert": p(0, -900)})

# ---------------------------------------------------------------- elétrica


def inserir(bloco, x, y, camada, attrs, rot=0.0):
    ins = msp.add_blockref(bloco, p(x, y), dxfattribs={"layer": camada, "rotation": rot})
    ins.add_auto_attribs(attrs)
    return ins


inserir("QDC", 6500, 600, "ELE-QUADROS", {"NOME": "QDC-1"})
tomadas = [
    (300, 1500, 90, "TOMADA_TUG", "3", "100VA"), (300, 3500, 90, "TOMADA_TUG", "3", "100VA"),
    (2500, 300, 0, "TOMADA_TUG", "3", "100VA"), (4700, 2500, 270, "TOMADA_TUG", "3", "100VA"),
    (7000, 300, 0, "TOMADA_TUE", "6", "5400W"), (9500, 300, 0, "TOMADA_TUG", "4", "600VA"),
    (11700, 2000, 270, "TOMADA_TUG", "4", "600VA"), (10500, 4200, 180, "TOMADA_TUG", "4", "600VA"),
    (300, 6500, 90, "TOMADA_TUG", "5", "100VA"), (2500, 8700, 180, "TOMADA_TUG", "5", "100VA"),
    (8500, 8700, 180, "TOMADA_TUG", "5", "100VA"), (11700, 6800, 270, "TOMADA_TUE", "7", "1500W"),
]
for x, y, r, bl, c, pot in tomadas:
    inserir(bl, x, y, "ELE-TOMADAS", {"CIRCUITO": c, "POT": pot}, r)
lums = [(2500, 2500 + 900, "1", "a"), (8500, 2200 + 900, "1", "b"), (2500, 7000 - 900, "2", "c"),
        (8500, 6800 - 900, "2", "d"), (6500, 4900 - 600, "1", "e")]
for x, y, c, cmd in lums:
    inserir("LUMINARIA", x, y, "ELE-ILUMINACAO", {"CIRCUITO": c, "COMANDO": cmd})
for x, y, cmd in [(4700, 4000, "a"), (5300, 3900, "b"), (3500, 5300, "c"), (8000, 4800, "d")]:
    inserir("INTERRUPTOR_S", x, y, "ELE-INTERRUPTORES", {"COMANDO": cmd})

eletrodutos = [
    [(6500, 720), (6500, 4300)],
    [(6500, 4300), (2500, 3400)],
    [(6500, 4300), (8500, 3100)],
    [(6500, 4300), (6500, 5900), (8500, 5900)],
    [(6500, 5900), (2500, 6100)],
    [(6500, 720), (7000, 470)],
    [(6500, 720), (2500, 470), (300, 1500), (300, 3500)],
]
for pts in eletrodutos:
    msp.add_lwpolyline([p(*q) for q in pts], dxfattribs={"layer": "ELE-ELETRODUTOS"})
for x, y, t in [(6600, 2500, "3#2,5(2,5)"), (4300, 3900, "1#1,5"), (7400, 3700, "1#1,5")]:
    msp.add_text(t, height=90, dxfattribs={"layer": "ELE-TEXTOS"}).set_placement(p(x, y))

saida = AQUI / "planta-exemplo.dxf"
doc.saveas(saida)

# ---------------------------------------------------------------- fixture (formato do contrato)


def caixa_de(e):
    from ezdxf import bbox
    bb = bbox.extents([e], fast=True)
    if not bb.has_data:
        return None
    return {"x0": bb.extmin.x, "y0": bb.extmin.y, "x1": bb.extmax.x, "y1": bb.extmax.y}


def ser(e):
    d = {"handle": e.dxf.handle, "tipo": e.dxftype(), "camada": e.dxf.layer,
         "cor": e.dxf.get("color", 256), "caixa": caixa_de(e), "geometria": {}, "bloco": None}
    t = e.dxftype()
    if t == "INSERT":
        d["geometria"] = {"ponto": list(e.dxf.insert)[:2]}
        d["bloco"] = {"nome": e.dxf.name,
                      "atributos": {a.dxf.tag: a.dxf.text for a in e.attribs},
                      "escala": [e.dxf.xscale, e.dxf.yscale, e.dxf.zscale],
                      "rotacao": e.dxf.rotation}
    elif t == "LWPOLYLINE":
        d["geometria"] = {"pontos": [list(q)[:2] for q in e.get_points("xy")],
                          "fechada": e.closed}
    elif t == "LINE":
        d["geometria"] = {"inicio": list(e.dxf.start)[:2], "fim": list(e.dxf.end)[:2]}
    elif t == "TEXT":
        d["geometria"] = {"ponto": list(e.dxf.insert)[:2], "texto": e.dxf.text,
                          "altura": e.dxf.height, "rotacao": e.dxf.rotation,
                          "estilo": e.dxf.style}
    elif t == "CIRCLE":
        d["geometria"] = {"centro": list(e.dxf.center)[:2], "raio": e.dxf.radius}
    elif t == "ARC":
        d["geometria"] = {"centro": list(e.dxf.center)[:2], "raio": e.dxf.radius,
                          "angulo_inicial": e.dxf.start_angle, "angulo_final": e.dxf.end_angle}
    elif t == "MTEXT":
        d["geometria"] = {"ponto": list(e.dxf.insert)[:2], "texto": e.plain_text(),
                          "texto_bruto": e.text, "altura": e.dxf.char_height,
                          "largura": e.dxf.get("width", 0), "rotacao": 0, "estilo": e.dxf.style}
    return d


ents = [ser(e) for e in msp]
blocos = []
for bl in doc.blocks:
    if bl.name.startswith("*"):
        continue
    blocos.append({"nome": bl.name,
                   "atributos": [a.dxf.tag for a in bl if a.dxftype() == "ATTDEF"],
                   "quantidade": sum(1 for e in msp.query(f'INSERT[name=="{bl.name}"]')),
                   "caixa": None})
contagem = {}
for e in msp:
    contagem[e.dxf.layer] = contagem.get(e.dxf.layer, 0) + 1
camadas_out = [{"nome": l.dxf.name, "cor": l.dxf.color, "ligada": l.is_on(),
                "congelada": l.is_frozen(), "travada": l.is_locked(),
                "quantidade": contagem.get(l.dxf.name, 0)} for l in doc.layers]
from ezdxf import bbox as _bb
ext = _bb.extents(msp)
fixture = {"entidades": ents, "blocos": blocos, "camadas": camadas_out, "unidades": "mm",
           "extensao": {"x0": ext.extmin.x, "y0": ext.extmin.y,
                        "x1": ext.extmax.x, "y1": ext.extmax.y}}
(AQUI / "planta-exemplo.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=1))
print("ok", saida, len(ents), "entidades")
