"""Gera plantas elétricas sintéticas para testes do CAD-IA.

    cd backend && uv run python ../amostras/sintetica/gerar.py [--sem-grande] [--sem-dwg]

Saídas (nesta pasta):
- planta-eletrica.dxf: apartamento de 2 quartos, projeto elétrico no estilo brasileiro, em metros.
- planta-recursos.dxf: a mesma planta com MLEADER, WIPEOUT, SPLINE, ELLIPSE, POLYLINE 2D, SOLID,
  cor RGB, MTEXT formatado, XDATA, grupo e bloco aninhado (para pegar perdas de conversores).
- planta-grande.dxf: a mesma planta repetida em grade (~20 mil entidades no model space).
- planta-eletrica.dwg / planta-recursos.dwg: versões DWG 2018 pela rota de exportação do CAD-IA
  (se houver rota disponível; `--sem-dwg` pula).

Conteúdo: paredes (ARQ-PAREDE), portas (bloco PORTA), janelas, nomes e áreas dos cômodos
(TEXT/MTEXT com estilo ROMANS = romans.shx), blocos com atributos (TUG, TUE, INTERRUPTOR,
PONTO_LUZ, QDC) em camadas ELE-*, eletrodutos (LWPOLYLINE com arcos) com textos de fiação,
quadro de cargas, legenda, hachura, cotas e layout de prancha A3 com carimbo.

O conteúdo é determinístico (sem aleatoriedade); só datas e GUIDs do cabeçalho mudam a cada geração.
"""

from __future__ import annotations

import sys
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

PASTA = Path(__file__).resolve().parent

ESTILO = "ROMANS"
H_TEXTO = 0.15  # altura de texto padrão (m)
H_ATRIB = 0.08

CAMADAS = {
    # nome: (cor ACI, tipo de linha)
    "ARQ-PAREDE": (8, "Continuous"),
    "ARQ-PORTA": (9, "Continuous"),
    "ARQ-JANELA": (4, "Continuous"),
    "ARQ-TEXTO": (7, "Continuous"),
    "ARQ-HACHURA": (253, "Continuous"),
    "ARQ-COTA": (3, "Continuous"),
    "ELE-TOMADA": (1, "Continuous"),
    "ELE-TUE": (6, "Continuous"),
    "ELE-ILUMINACAO": (2, "Continuous"),
    "ELE-INTERRUPTOR": (30, "Continuous"),
    "ELE-QUADRO": (5, "Continuous"),
    "ELE-ELETRODUTO": (1, "DASHED"),
    "ELE-FIACAO": (7, "Continuous"),
    "ELE-QUADRO-CARGAS": (7, "Continuous"),
    "ELE-LEGENDA": (7, "Continuous"),
    "PRANCHA": (7, "Continuous"),
}

# ----------------------------------------------------------------- arquitetura (metros)
# Cômodos: nome, (x0, y0, x1, y1)
COMODOS = [
    ("SALA / JANTAR", (0.0, 0.0, 5.5, 4.5)),
    ("COZINHA", (5.5, 0.0, 10.0, 3.0)),
    ("ÁREA DE SERVIÇO", (5.5, 3.0, 10.0, 4.5)),
    ("CIRCULAÇÃO", (0.0, 4.5, 10.0, 5.5)),
    ("QUARTO 1", (0.0, 5.5, 4.0, 9.0)),
    ("BANHEIRO", (4.0, 5.5, 6.5, 9.0)),
    ("QUARTO 2", (6.5, 5.5, 10.0, 9.0)),
]

# Paredes: eixo (x0, y0, x1, y1) horizontal ou vertical, espessura, vãos [(a, b)] ao longo do eixo
PAREDES = [
    # externas
    ((0.0, 0.0, 10.0, 0.0), 0.15, [(0.6, 1.5), (2.5, 4.5), (7.0, 8.5)]),
    ((10.0, 0.0, 10.0, 9.0), 0.15, [(3.4, 4.2), (6.5, 8.0)]),
    ((0.0, 9.0, 10.0, 9.0), 0.15, [(1.2, 2.8), (4.8, 5.6), (7.5, 9.0)]),
    ((0.0, 0.0, 0.0, 9.0), 0.15, []),
    # internas
    ((5.5, 0.0, 5.5, 4.5), 0.10, [(1.2, 2.4)]),
    ((5.5, 3.0, 10.0, 3.0), 0.10, [(7.8, 8.6)]),
    ((0.0, 4.5, 5.5, 4.5), 0.10, [(2.0, 3.6)]),
    ((5.5, 4.5, 10.0, 4.5), 0.10, []),
    ((0.0, 5.5, 10.0, 5.5), 0.10, [(3.0, 3.8), (4.6, 5.3), (6.8, 7.6)]),
    ((4.0, 5.5, 4.0, 9.0), 0.10, []),
    ((6.5, 5.5, 6.5, 9.0), 0.10, []),
]

# Portas: (x, y) dobradiça, rotação, largura
PORTAS = [
    ((0.6, 0.0), 0.0, 0.9),  # entrada
    ((7.8, 3.0), 0.0, 0.8),  # cozinha -> serviço
    ((3.0, 5.5), 0.0, 0.8),  # quarto 1
    ((4.6, 5.5), 0.0, 0.7),  # banheiro
    ((6.8, 5.5), 0.0, 0.8),  # quarto 2
]

# Janelas nos vãos das paredes externas (sem porta): (x0, y0, x1, y1)
JANELAS = [
    (2.5, 0.0, 4.5, 0.0),
    (7.0, 0.0, 8.5, 0.0),
    (10.0, 3.4, 10.0, 4.2),
    (10.0, 6.5, 10.0, 8.0),
    (1.2, 9.0, 2.8, 9.0),
    (4.8, 9.0, 5.6, 9.0),
    (7.5, 9.0, 9.0, 9.0),
]

# ----------------------------------------------------------------- elétrica
# Circuitos: número, descrição, potência (VA), tensão, seção (mm²), disjuntor (A), fases
CIRCUITOS = [
    (1, "Iluminação social", 400, 127, "1,5", 10, "A"),
    (2, "Iluminação íntima", 300, 127, "1,5", 10, "B"),
    (3, "TUG sala e circulação", 600, 127, "2,5", 16, "B"),
    (4, "TUG cozinha", 1900, 127, "2,5", 20, "A"),
    (5, "TUG serviço e banheiro", 1800, 127, "2,5", 20, "B"),
    (6, "TUG quartos", 600, 127, "2,5", 16, "A"),
    (7, "TUE chuveiro", 5400, 220, "6,0", 32, "A+B"),
    (8, "TUE ar-condicionado Q1", 1400, 220, "2,5", 16, "A+B"),
    (9, "TUE micro-ondas", 1500, 127, "2,5", 20, "B"),
]

# Pontos de luz: (x, y), circuito, potência, comando
PONTOS_LUZ = [
    ((2.75, 2.25), 1, 160, "a"),
    ((7.75, 1.5), 1, 100, "b"),
    ((7.75, 3.75), 1, 60, "c"),
    ((2.5, 5.0), 1, 60, "d"),
    ((7.5, 5.0), 1, 60, "d"),
    ((2.0, 7.25), 2, 100, "e"),
    ((5.25, 7.25), 2, 100, "f"),
    ((8.25, 7.25), 2, 100, "g"),
]

# Interruptores: (x, y), rotação, circuito, comando
INTERRUPTORES = [
    ((1.7, 0.25), 0.0, 1, "a"),
    ((5.75, 2.6), 0.0, 1, "b"),
    ((8.75, 3.25), 0.0, 1, "c"),
    ((1.0, 4.75), 0.0, 1, "d"),
    ((2.75, 5.75), 0.0, 2, "e"),
    ((4.35, 5.75), 0.0, 2, "f"),
    ((7.8, 5.75), 0.0, 2, "g"),
]

# TUG: (x, y), rotação, circuito, potência, altura
TUGS = [
    ((0.25, 1.5), 90.0, 3, 100, "BAIXA"),
    ((0.25, 3.5), 90.0, 3, 100, "BAIXA"),
    ((4.5, 0.25), 0.0, 3, 100, "BAIXA"),
    ((5.25, 3.8), 270.0, 3, 100, "BAIXA"),
    ((9.0, 4.75), 0.0, 3, 100, "BAIXA"),
    ((6.0, 0.25), 0.0, 4, 600, "MÉDIA"),
    ((8.8, 0.25), 0.0, 4, 600, "MÉDIA"),
    ((9.75, 1.8), 90.0, 4, 600, "MÉDIA"),
    ((5.75, 2.8), 0.0, 4, 100, "BAIXA"),
    ((6.2, 4.25), 180.0, 5, 600, "MÉDIA"),
    ((9.75, 3.75), 90.0, 5, 600, "MÉDIA"),
    ((6.25, 6.5), 270.0, 5, 600, "MÉDIA"),
    ((0.25, 6.5), 90.0, 6, 100, "BAIXA"),
    ((3.75, 8.0), 270.0, 6, 100, "BAIXA"),
    ((1.0, 8.75), 180.0, 6, 100, "BAIXA"),
    ((6.75, 6.5), 90.0, 6, 100, "BAIXA"),
    ((9.75, 6.0), 90.0, 6, 100, "BAIXA"),
    ((9.0, 8.75), 180.0, 6, 100, "BAIXA"),
]

# TUE: (x, y), rotação, circuito, potência, descrição
TUES = [
    ((5.25, 8.6), 0.0, 7, 5400, "CHUVEIRO"),
    ((2.0, 8.75), 180.0, 8, 1400, "AR-COND. 12000 BTU"),
    ((7.2, 0.25), 0.0, 9, 1500, "MICRO-ONDAS"),
]

QDC_POS = (5.75, 5.0)

# Eletrodutos: lista de pontos (x, y[, bulge]), texto de fiação, bitola
ELETRODUTOS = [
    ([(5.75, 5.0), (4.0, 4.0, 0.25), (2.75, 2.25)], "1-3 #2,5", "Ø20"),
    ([(5.75, 5.0), (6.8, 3.2, -0.2), (7.75, 1.5)], "1-4-9 #2,5", "Ø25"),
    ([(7.75, 1.5), (7.75, 3.75)], "1 #1,5", "Ø20"),
    ([(5.75, 5.0), (7.5, 5.0)], "1-5 #2,5", "Ø20"),
    ([(5.75, 5.0), (2.5, 5.0)], "1-3-6 #2,5", "Ø25"),
    ([(2.5, 5.0), (2.0, 7.25, 0.15)], "2-6-8 #2,5", "Ø25"),
    ([(5.75, 5.0), (5.25, 7.25)], "2-5-7 #6,0", "Ø25"),
    ([(5.75, 5.0), (8.25, 7.25, -0.15)], "2-6 #2,5", "Ø20"),
    ([(2.75, 2.25), (1.7, 0.25)], "1 #1,5", "Ø20"),
    ([(2.75, 2.25), (0.25, 1.5, 0.3)], "3 #2,5", "Ø20"),
    ([(7.75, 1.5), (9.75, 1.8)], "4 #2,5", "Ø20"),
    ([(7.75, 3.75), (9.75, 3.75)], "5 #2,5", "Ø20"),
    ([(2.0, 7.25), (2.0, 8.75)], "8 #2,5", "Ø20"),
    ([(5.25, 7.25), (5.25, 8.6)], "7 #6,0", "Ø25"),
]


# ----------------------------------------------------------------- utilidades


def _texto(espaco, texto, ponto, camada, altura=H_TEXTO, rot=0.0, alinh=None):
    t = espaco.add_text(
        texto, height=altura, rotation=rot, dxfattribs={"layer": camada, "style": ESTILO}
    )
    if alinh:
        t.set_placement(ponto, align=alinh)
    else:
        t.set_placement(ponto)
    return t


def _parede(msp, eixo, esp, vaos, ox, oy):
    x0, y0, x1, y1 = eixo
    horizontal = y0 == y1
    a0, a1 = (x0, x1) if horizontal else (y0, y1)
    pedacos = []
    atual = a0
    for va, vb in sorted(vaos):
        pedacos.append((atual, va))
        atual = vb
    pedacos.append((atual, a1))
    h = esp / 2
    for pa, pb in pedacos:
        if pb - pa < 1e-6:
            continue
        if horizontal:
            pts = [(pa - h, y0 - h), (pb + h, y0 - h), (pb + h, y0 + h), (pa - h, y0 + h)]
        else:
            pts = [(x0 - h, pa - h), (x0 + h, pa - h), (x0 + h, pb + h), (x0 - h, pb + h)]
        msp.add_lwpolyline(
            [(x + ox, y + oy) for x, y in pts], close=True, dxfattribs={"layer": "ARQ-PAREDE"}
        )


def _inserir(msp, bloco, ponto, camada, valores, rot=0.0):
    ref = msp.add_blockref(bloco, ponto, dxfattribs={"layer": camada, "rotation": rot})
    ref.add_auto_attribs(valores)
    return ref


# ----------------------------------------------------------------- definição de estilos e blocos


def _preparar(doc):
    doc.header["$INSUNITS"] = 6  # metros
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LUNITS"] = 2
    doc.header["$TEXTSTYLE"] = ESTILO
    doc.styles.new(ESTILO, dxfattribs={"font": "romans.shx", "width": 0.8})
    if "DASHED" not in doc.linetypes:
        doc.linetypes.add("DASHED", [0.6, 0.5, -0.1], description="Tracejada __ __ __")
    for nome, (cor, lt) in CAMADAS.items():
        doc.layers.add(nome, color=cor, linetype=lt)

    ds = doc.dimstyles.new("COTA-M")
    ds.dxf.dimtxsty = ESTILO
    ds.dxf.dimtxt = 0.12
    ds.dxf.dimasz = 0.08
    ds.dxf.dimexe = 0.05
    ds.dxf.dimexo = 0.05
    ds.dxf.dimgap = 0.03
    ds.dxf.dimdec = 2
    ds.dxf.dimdsep = ord(",")
    ds.dxf.dimtsz = 0.05  # tique de arquitetura

    def attdef(blk, tag, ponto, prompt, padrao="", invisivel=False):
        a = blk.add_attdef(
            tag, ponto, padrao, height=H_ATRIB, dxfattribs={"style": ESTILO, "prompt": prompt}
        )
        if invisivel:
            a.dxf.flags = 1
        return a

    # Porta de giro (largura 1 m; escalar na inserção)
    b = doc.blocks.new("PORTA")
    b.add_line((0, 0), (0, 1.0))
    b.add_arc((0, 0), 1.0, 0, 90)

    # Tomada de uso geral: triângulo (símbolo NBR) com circuito e potência
    b = doc.blocks.new("TUG")
    b.add_lwpolyline([(-0.1, 0), (0.1, 0), (0, 0.16)], close=True)
    b.add_line((0, -0.05), (0, 0))
    attdef(b, "CIRCUITO", (0.12, 0.08), "Circuito")
    attdef(b, "POTENCIA", (0.12, -0.04), "Potência (VA)", "100")
    attdef(b, "ALTURA", (0.12, -0.16), "Altura", "BAIXA", invisivel=True)

    # Tomada de uso específico: triângulo cheio
    b = doc.blocks.new("TUE")
    b.add_lwpolyline([(-0.1, 0), (0.1, 0), (0, 0.16)], close=True)
    h = b.add_hatch(color=256)
    h.paths.add_polyline_path([(-0.1, 0), (0.1, 0), (0, 0.16)], is_closed=True)
    attdef(b, "CIRCUITO", (0.12, 0.08), "Circuito")
    attdef(b, "POTENCIA", (0.12, -0.04), "Potência (W)")
    attdef(b, "DESCRICAO", (0.12, -0.16), "Descrição")

    # Interruptor simples
    b = doc.blocks.new("INTERRUPTOR")
    b.add_circle((0, 0), 0.06)
    b.add_line((0.04, 0.04), (0.14, 0.14))
    attdef(b, "COMANDO", (-0.06, 0.09), "Comando")
    attdef(b, "CIRCUITO", (-0.06, -0.17), "Circuito")

    # Ponto de luz no teto: círculo com divisões (potência / circuito / comando)
    b = doc.blocks.new("PONTO_LUZ")
    b.add_circle((0, 0), 0.15)
    b.add_line((-0.15, 0), (0.15, 0))
    b.add_line((0, 0), (0, -0.15))
    attdef(b, "POTENCIA", (-0.08, 0.03), "Potência (VA)")
    attdef(b, "CIRCUITO", (-0.12, -0.1), "Circuito")
    attdef(b, "COMANDO", (0.03, -0.1), "Comando")

    # Quadro de distribuição: retângulo com metade hachurada
    b = doc.blocks.new("QDC")
    b.add_lwpolyline([(-0.25, -0.08), (0.25, -0.08), (0.25, 0.08), (-0.25, 0.08)], close=True)
    h = b.add_hatch(color=256)
    h.paths.add_polyline_path([(0, -0.08), (0.25, -0.08), (0.25, 0.08), (0, 0.08)], is_closed=True)
    attdef(b, "NOME", (-0.25, 0.14), "Nome do quadro", "QDC")
    attdef(b, "ALIMENTACAO", (-0.25, -0.22), "Alimentação", "2F+N+T #10,0")

    # Seta de subida/descida de eletroduto (bloco sem atributos)
    b = doc.blocks.new("SOBE")
    b.add_line((0, 0), (0.2, 0.2))
    b.add_lwpolyline([(0.2, 0.2), (0.14, 0.18), (0.18, 0.14)], close=True)


# ----------------------------------------------------------------- desenho


def _apartamento(msp, ox=0.0, oy=0.0, completo=True):
    """Desenha um apartamento com origem em (ox, oy). Retorna a quantidade aproximada de entidades."""

    def p(x, y):
        return (x + ox, y + oy)

    for eixo, esp, vaos in PAREDES:
        _parede(msp, eixo, esp, vaos, ox, oy)

    for (x, y), rot, larg in PORTAS:
        msp.add_blockref(
            "PORTA",
            p(x, y),
            dxfattribs={"layer": "ARQ-PORTA", "rotation": rot, "xscale": larg, "yscale": larg},
        )

    for x0, y0, x1, y1 in JANELAS:
        horizontal = y0 == y1
        for d in (-0.075, 0.0, 0.075):
            if horizontal:
                msp.add_line(p(x0, y0 + d), p(x1, y1 + d), dxfattribs={"layer": "ARQ-JANELA"})
            else:
                msp.add_line(p(x0 + d, y0), p(x1 + d, y1), dxfattribs={"layer": "ARQ-JANELA"})

    for nome, (x0, y0, x1, y1) in COMODOS:
        area = (x1 - x0) * (y1 - y0)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if nome == "CIRCULAÇÃO":
            _texto(msp, nome, p(cx - 1.2, cy), "ARQ-TEXTO", 0.12, alinh=TextEntityAlignment.MIDDLE_CENTER)
            continue
        m = msp.add_mtext(
            f"{nome}\\PA = {area:.2f} m²".replace(".", ","),
            dxfattribs={"layer": "ARQ-TEXTO", "style": ESTILO, "char_height": H_TEXTO},
        )
        m.set_location(p(cx, cy - 0.6), attachment_point=5)
        _texto(msp, f"PD = 2,70 m", p(cx, cy - 1.0), "ARQ-TEXTO", 0.1, alinh=TextEntityAlignment.MIDDLE_CENTER)

    # Hachura de piso molhado no banheiro (ANSI31)
    h = msp.add_hatch(color=256, dxfattribs={"layer": "ARQ-HACHURA"})
    h.set_pattern_fill("ANSI31", scale=0.02)
    h.paths.add_polyline_path(
        [p(4.05, 7.8), p(6.45, 7.8), p(6.45, 8.95), p(4.05, 8.95)], is_closed=True
    )

    # Elétrica
    q = _inserir(msp, "QDC", p(*QDC_POS), "ELE-QUADRO", {"NOME": "QDC", "ALIMENTACAO": "2F+N+T #10,0"})
    for (x, y), circ, pot, cmd in PONTOS_LUZ:
        _inserir(
            msp, "PONTO_LUZ", p(x, y), "ELE-ILUMINACAO",
            {"CIRCUITO": str(circ), "POTENCIA": str(pot), "COMANDO": cmd},
        )
    for (x, y), rot, circ, cmd in INTERRUPTORES:
        _inserir(msp, "INTERRUPTOR", p(x, y), "ELE-INTERRUPTOR", {"CIRCUITO": str(circ), "COMANDO": cmd}, rot)
    for (x, y), rot, circ, pot, alt in TUGS:
        _inserir(
            msp, "TUG", p(x, y), "ELE-TOMADA",
            {"CIRCUITO": str(circ), "POTENCIA": f"{pot}VA", "ALTURA": alt}, rot,
        )
    for (x, y), rot, circ, pot, desc in TUES:
        _inserir(
            msp, "TUE", p(x, y), "ELE-TUE",
            {"CIRCUITO": str(circ), "POTENCIA": f"{pot}W", "DESCRICAO": desc}, rot,
        )
    msp.add_blockref("SOBE", p(QDC_POS[0] + 0.3, QDC_POS[1] + 0.1), dxfattribs={"layer": "ELE-ELETRODUTO"})

    for pontos, fiacao, bitola in ELETRODUTOS:
        pts = []
        for i, pt in enumerate(pontos):
            # bulge pertence ao segmento que começa no ponto anterior
            pts.append([pt[0] + ox, pt[1] + oy, 0.0])
            if len(pt) == 3:
                pts[i - 1][2] = pt[2]
        msp.add_lwpolyline(pts, format="xyb", dxfattribs={"layer": "ELE-ELETRODUTO"})
        (xa, ya), (xb, yb) = pontos[0][:2], pontos[1][:2]
        mx, my = (xa + xb) / 2, (ya + yb) / 2
        _texto(msp, fiacao, p(mx + 0.05, my + 0.05), "ELE-FIACAO", 0.07)
        _texto(msp, bitola, p(mx + 0.05, my - 0.1), "ELE-FIACAO", 0.07)

    if completo:
        _cotas(msp, ox, oy)
    return q


def _cotas(msp, ox, oy):
    def p(x, y):
        return (x + ox, y + oy)

    msp.add_linear_dim(base=p(0, -0.8), p1=p(0, 0), p2=p(10, 0), dimstyle="COTA-M",
                       dxfattribs={"layer": "ARQ-COTA"}).render()
    msp.add_linear_dim(base=p(-0.8, 0), p1=p(0, 0), p2=p(0, 9), angle=90, dimstyle="COTA-M",
                       dxfattribs={"layer": "ARQ-COTA"}).render()
    for x0, x1 in ((0, 5.5), (5.5, 10)):
        msp.add_linear_dim(base=p(0, -0.5), p1=p(x0, 0), p2=p(x1, 0), dimstyle="COTA-M",
                           dxfattribs={"layer": "ARQ-COTA"}).render()
    for y0, y1 in ((0, 4.5), (4.5, 5.5), (5.5, 9)):
        msp.add_linear_dim(base=p(10.5, 0), p1=p(10, y0), p2=p(10, y1), angle=90,
                           dimstyle="COTA-M", dxfattribs={"layer": "ARQ-COTA"}).render()


def _quadro_de_cargas(msp, x0, y0):
    """Tabela do quadro de cargas com canto superior esquerdo em (x0, y0)."""
    cab = ["CIRC.", "DESCRIÇÃO", "POT. (VA)", "TENSÃO (V)", "SEÇÃO (mm²)", "DISJ. (A)", "FASES"]
    larg = [0.8, 3.2, 1.2, 1.2, 1.3, 1.0, 1.0]
    alt = 0.35
    linhas = [cab] + [
        [str(n), d, str(pot), str(v), s, str(dj), f] for n, d, pot, v, s, dj, f in CIRCUITOS
    ]
    total = sum(c[2] for c in CIRCUITOS)
    linhas.append(["", "TOTAL INSTALADO", str(total), "", "", "", ""])
    w = sum(larg)
    camada = "ELE-QUADRO-CARGAS"
    _texto(msp, "QUADRO DE CARGAS - QDC", (x0, y0 + 0.25), camada, 0.2)
    n = len(linhas)
    for i in range(n + 1):
        msp.add_line((x0, y0 - i * alt), (x0 + w, y0 - i * alt), dxfattribs={"layer": camada})
    x = x0
    for lc in larg + [0]:
        msp.add_line((x, y0), (x, y0 - n * alt), dxfattribs={"layer": camada})
        x += lc
    for i, linha in enumerate(linhas):
        x = x0
        for lc, valor in zip(larg, linha):
            if valor:
                _texto(msp, valor, (x + 0.06, y0 - (i + 1) * alt + 0.11), camada, 0.12)
            x += lc
    m = msp.add_mtext(
        "NOTAS:\\P1. Condutores de cobre, isolação PVC 750 V.\\P"
        "2. Eletrodutos de PVC rígido embutidos, Ø mínimo 20 mm.\\P"
        "3. DR 30 mA geral no QDC; DPS classe II.\\P"
        "4. Tomadas conforme NBR 14136.",
        dxfattribs={"layer": camada, "style": ESTILO, "char_height": 0.12},
    )
    m.set_location((x0, y0 - (n + 1) * alt), attachment_point=1)
    m.dxf.width = w


def _legenda(msp, x0, y0):
    camada = "ELE-LEGENDA"
    _texto(msp, "LEGENDA", (x0, y0), camada, 0.2)
    itens = [
        ("PONTO_LUZ", {"POTENCIA": "100", "CIRCUITO": "1", "COMANDO": "a"},
         "Ponto de luz no teto (potência / circuito / comando)"),
        ("INTERRUPTOR", {"COMANDO": "a", "CIRCUITO": "1"}, "Interruptor simples"),
        ("TUG", {"CIRCUITO": "3", "POTENCIA": "100VA", "ALTURA": "BAIXA"}, "Tomada de uso geral 2P+T"),
        ("TUE", {"CIRCUITO": "7", "POTENCIA": "5400W", "DESCRICAO": "CHUVEIRO"}, "Tomada de uso específico"),
        ("QDC", {"NOME": "QDC", "ALIMENTACAO": "2F+N+T #10,0"}, "Quadro de distribuição de circuitos"),
    ]
    for i, (bloco, attrs, desc) in enumerate(itens):
        y = y0 - 0.6 - i * 0.6
        _inserir(msp, bloco, (x0 + 0.3, y), camada, attrs)
        _texto(msp, desc, (x0 + 1.2, y - 0.05), camada, 0.12)
    y = y0 - 0.6 - len(itens) * 0.6
    msp.add_line((x0, y), (x0 + 0.6, y), dxfattribs={"layer": "ELE-ELETRODUTO"})
    _texto(msp, "Eletroduto embutido (laje/parede)", (x0 + 1.2, y - 0.05), camada, 0.12)


def _prancha(doc, extensao):
    """Layout A3 (mm) com viewport 1:50 sobre a planta e carimbo."""
    layout = doc.layouts.new("PRANCHA-01")
    layout.page_setup(size=(420, 297), margins=(10, 10, 10, 10), units="mm")
    camada = "PRANCHA"
    # moldura
    layout.add_lwpolyline([(10, 10), (410, 10), (410, 287), (10, 287)], close=True,
                          dxfattribs={"layer": camada})
    (ex0, ey0), (ex1, ey1) = extensao
    cx, cy = (ex0 + ex1) / 2, (ey0 + ey1) / 2
    altura_vista = (ey1 - ey0) * 1.05
    layout.add_viewport(center=(160, 150), size=(290, 260), view_center_point=(cx, cy),
                        view_height=altura_vista)
    # carimbo
    x0, y0 = 310, 10
    layout.add_lwpolyline([(x0, y0), (410, y0), (410, y0 + 60), (x0, y0 + 60)], close=True,
                          dxfattribs={"layer": camada})
    for dy in (15, 30, 45):
        layout.add_line((x0, y0 + dy), (410, y0 + dy), dxfattribs={"layer": camada})
    campos = [
        (y0 + 49, "PROJETO ELÉTRICO RESIDENCIAL", 3.0),
        (y0 + 34, "APARTAMENTO TIPO - 2 QUARTOS", 2.5),
        (y0 + 19, "PLANTA BAIXA - PONTOS E CIRCUITOS", 2.5),
        (y0 + 4, "ESCALA 1:50   PRANCHA 01/01   REV. 0", 2.5),
    ]
    for y, t, h in campos:
        layout.add_text(t, height=h, dxfattribs={"layer": camada, "style": ESTILO}).set_placement(
            (x0 + 3, y)
        )
    return layout


def _recursos_extras(doc, msp):
    """Entidades e dados que costumam quebrar conversores (só na planta-recursos.dxf)."""
    from ezdxf.math import Vec2
    from ezdxf.render import mleader

    doc.layers.add("ELE-NOTAS", color=2)
    doc.appids.add("CADIA_ELETRICA")
    # chamada com MLEADER apontando para o QDC
    ml = msp.add_multileader_mtext("Standard", dxfattribs={"layer": "ELE-NOTAS"})
    ml.set_content("QDC embutido\\Ph = 1,50 m", char_height=0.1, alignment=1)
    ml.add_leader_line(mleader.ConnectionSide.left, [Vec2(5.9, 5.05)])
    ml.build(insert=Vec2(7.0, 6.2))
    # WIPEOUT atrás do texto do QDC
    msp.add_wipeout([(5.4, 4.75), (6.3, 4.75), (6.3, 4.9), (5.4, 4.9)], dxfattribs={"layer": "ELE-NOTAS"})
    # spline (fio flexível) e elipse (luminária oval)
    msp.add_spline([(1.0, 3.0), (1.5, 3.4), (2.2, 3.1), (2.8, 3.6)], dxfattribs={"layer": "ELE-ELETRODUTO"})
    msp.add_ellipse((8.25, 7.9), major_axis=(0.3, 0), ratio=0.5, dxfattribs={"layer": "ELE-ILUMINACAO"})
    # polilinha 2D "antiga" (POLYLINE) e sólido
    msp.add_polyline2d([(0.3, 0.3), (0.9, 0.3), (0.9, 0.6)], dxfattribs={"layer": "ARQ-PAREDE"})
    msp.add_solid([(9.6, 0.1), (9.9, 0.1), (9.6, 0.3), (9.9, 0.3)], dxfattribs={"layer": "ELE-QUADRO"})
    msp.add_point((5.0, 2.0), dxfattribs={"layer": "ELE-NOTAS"})
    # cor verdadeira (RGB), espessura e escala de tipo de linha
    ln = msp.add_line((0.2, 4.2), (5.0, 4.2), dxfattribs={"layer": "ELE-ELETRODUTO", "ltscale": 0.5})
    ln.rgb = (255, 128, 0)
    ln.dxf.lineweight = 35
    # MTEXT formatado e textos com acentos e símbolos
    m = msp.add_mtext(
        "{\\fArial|b1;ATENÇÃO:} circuitos \\C1;7\\C256; e \\C1;8\\C256; em 220 V\\P"
        "Ø 25 mm · 2,5 mm² · 90° · ±5 %",
        dxfattribs={"layer": "ELE-NOTAS", "style": ESTILO, "char_height": 0.1},
    )
    m.set_location((0.3, -1.6))
    # XDATA de um "plugin" elétrico num ponto de tomada
    tug = next(e for e in msp.query("INSERT[name=='TUG']"))
    tug.set_xdata("CADIA_ELETRICA", [(1000, "TUG"), (1070, 3), (1040, 100.0)])
    # grupo com o QDC e a seta de subida
    grupo = doc.groups.new("QDC_E_SUBIDA")
    grupo.extend([e for e in msp.query("INSERT[name=='QDC' | name=='SOBE']")][:2])
    # bloco aninhado: quadro com TUG dentro
    b = doc.blocks.new("PAINEL_COM_TOMADA")
    b.add_lwpolyline([(0, 0), (0.6, 0), (0.6, 0.4), (0, 0.4)], close=True)
    b.add_blockref("TUG", (0.3, 0.1))
    msp.add_blockref("PAINEL_COM_TOMADA", (8.6, 2.4), dxfattribs={"layer": "ELE-TOMADA"})


def gerar(destino: Path, copias: tuple[int, int] = (1, 1), recursos: bool = False) -> int:
    doc = ezdxf.new("R2018", setup=True)
    _preparar(doc)
    msp = doc.modelspace()
    nx, ny = copias
    passo_x, passo_y = 13.0, 12.0
    for j in range(ny):
        for i in range(nx):
            _apartamento(msp, i * passo_x, j * passo_y, completo=(i == 0 and j == 0) or nx * ny > 1)
    _quadro_de_cargas(msp, nx * passo_x + 0.5, 9.0)
    _legenda(msp, nx * passo_x + 0.5, 3.0)
    if recursos:
        _recursos_extras(doc, msp)
    x1 = nx * passo_x + 11.5
    y1 = (ny - 1) * passo_y + 9.5
    _prancha(doc, ((-1.5, -1.5), (x1, y1)))
    doc.set_modelspace_vport(height=(y1 + 2), center=((x1 - 1.5) / 2, (y1 - 1.5) / 2))
    destino.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(destino)
    return len(msp)


def _gerar_dwg(dxf: Path) -> None:
    """Versão DWG (2018) pela rota de exportação do CAD-IA, se houver uma disponível."""
    try:
        from cad_ia.conversao import ErroConversao, exportar
    except ImportError:
        print("  (sem cad_ia no ambiente: DWG não gerado; rode de dentro de backend/ com uv run)")
        return
    try:
        avisos = exportar(dxf, dxf.with_suffix(".dwg"), "dwg")
        print(f"{dxf.with_suffix('.dwg').name}: gerado" + (f" com avisos: {avisos}" if avisos else ""))
    except ErroConversao as e:
        print(f"  DWG não gerado: {e}")


def main(argv: list[str]) -> None:
    n = gerar(PASTA / "planta-eletrica.dxf")
    print(f"planta-eletrica.dxf: {n} entidades no model space")
    n = gerar(PASTA / "planta-recursos.dxf", recursos=True)
    print(f"planta-recursos.dxf: {n} entidades no model space (MLEADER, WIPEOUT, XDATA, grupo...)")
    if "--sem-dwg" not in argv:
        _gerar_dwg(PASTA / "planta-eletrica.dxf")
        _gerar_dwg(PASTA / "planta-recursos.dxf")
    if "--sem-grande" not in argv:
        n = gerar(PASTA / "planta-grande.dxf", copias=(12, 11))
        print(f"planta-grande.dxf: {n} entidades no model space")


if __name__ == "__main__":
    main(sys.argv[1:])
