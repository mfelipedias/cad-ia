"""Funções da ABNT NBR 5410:2004 (versão corrigida 2008) usadas no projeto de instalações de BT.

Escopo e fontes: docs/eletrica.md. Cada resultado traz `referencias` (item/tabela da norma) e, quando
algum valor não é da norma ou não foi conferido com segurança, `conferir` com o motivo.

Cobertura: condutores de COBRE, isolação PVC 70 °C (Tabela 36), métodos de referência A1, A2, B1,
B2, C e D, seções 1,5 a 120 mm². EPR/XLPE (Tabela 37) e alumínio NÃO estão cobertos.
"""

from __future__ import annotations

import math
from typing import Literal

Metodo = Literal["A1", "A2", "B1", "B2", "C", "D"]
Esquema = Literal["mono", "bi", "tri"]  # mono = F+N; bi = F+F (2 condutores); tri = 3F (equilibrado)
TipoCircuito = Literal["iluminacao", "tug", "tue", "misto", "forca", "sinalizacao"]

NORMA = "ABNT NBR 5410:2004"

SECOES = (1.5, 2.5, 4.0, 6.0, 10.0, 16.0, 25.0, 35.0, 50.0, 70.0, 95.0, 120.0)

# Tabela 36 — Capacidade de condução de corrente (A). Cobre, isolação PVC, 70 °C no condutor,
# ambiente 30 °C (ar) / 20 °C (solo). Valores: (2 condutores carregados, 3 condutores carregados).
# Mesmos valores da IEC 60364-5-52 (tabela B.52.2), que a NBR reproduz.
TABELA_36: dict[str, dict[float, tuple[float, float]]] = {
    "A1": {1.5: (14.5, 13.5), 2.5: (19.5, 18), 4: (26, 24), 6: (34, 31), 10: (46, 42), 16: (61, 56),
           25: (80, 73), 35: (99, 89), 50: (119, 108), 70: (151, 136), 95: (182, 164), 120: (210, 188)},
    "A2": {1.5: (14, 13), 2.5: (18.5, 17.5), 4: (25, 23), 6: (32, 29), 10: (43, 39), 16: (57, 52),
           25: (75, 68), 35: (92, 83), 50: (110, 99), 70: (139, 125), 95: (167, 150), 120: (192, 172)},
    "B1": {1.5: (17.5, 15.5), 2.5: (24, 21), 4: (32, 28), 6: (41, 36), 10: (57, 50), 16: (76, 68),
           25: (101, 89), 35: (125, 110), 50: (151, 134), 70: (192, 171), 95: (232, 207), 120: (269, 239)},
    "B2": {1.5: (16.5, 15), 2.5: (23, 20), 4: (30, 27), 6: (38, 34), 10: (52, 46), 16: (69, 62),
           25: (90, 80), 35: (111, 99), 50: (133, 118), 70: (168, 149), 95: (201, 179), 120: (232, 206)},
    "C": {1.5: (19.5, 17.5), 2.5: (27, 24), 4: (36, 32), 6: (46, 41), 10: (63, 57), 16: (85, 76),
          25: (112, 96), 35: (138, 119), 50: (168, 144), 70: (213, 184), 95: (258, 223), 120: (299, 259)},
    "D": {1.5: (22, 18), 2.5: (29, 24), 4: (38, 31), 6: (47, 39), 10: (63, 52), 16: (81, 67),
          25: (104, 86), 35: (125, 103), 50: (148, 122), 70: (183, 151), 95: (216, 179), 120: (246, 203)},
}
DESCRICAO_METODOS = {
    "A1": "condutores isolados em eletroduto embutido em parede termicamente isolante",
    "A2": "cabo multipolar em eletroduto embutido em parede termicamente isolante",
    "B1": "condutores isolados em eletroduto sobre parede ou embutido em alvenaria",
    "B2": "cabo multipolar em eletroduto sobre parede ou embutido em alvenaria",
    "C": "cabos unipolares ou multipolar sobre parede",
    "D": "cabo multipolar em eletroduto enterrado no solo",
}

# Tabela 40 — Fatores de correção para temperaturas ambientes ≠ 30 °C (ar) e do solo ≠ 20 °C. PVC.
TABELA_40_AR = {10: 1.22, 15: 1.17, 20: 1.12, 25: 1.06, 30: 1.00, 35: 0.94, 40: 0.87, 45: 0.79, 50: 0.71, 55: 0.61, 60: 0.50}
TABELA_40_SOLO = {10: 1.10, 15: 1.05, 20: 1.00, 25: 0.95, 30: 0.89, 35: 0.84, 40: 0.77, 45: 0.71, 50: 0.63, 55: 0.55, 60: 0.45}

# Tabela 42 — Fatores de correção para agrupamento de circuitos ou cabos multipolares.
# Linha 1: em feixe (ao ar livre ou sobre superfície; embutidos; em conduto fechado), métodos A a F.
TABELA_42_FEIXE = [(1, 1.00), (2, 0.80), (3, 0.70), (4, 0.65), (5, 0.60), (6, 0.57), (7, 0.54), (8, 0.52),
                   (11, 0.50), (15, 0.45), (19, 0.41), (10**9, 0.38)]  # (até n circuitos, fator)

# Tabela 47 — Seção mínima dos condutores (instalações fixas, cabos isolados, cobre).
TABELA_47 = {"iluminacao": 1.5, "forca": 2.5, "sinalizacao": 0.5}

# Resistência máxima em CC a 20 °C (Ω/km), cobre nu/não revestido — ABNT NBR NM 280 (IEC 60228).
RESISTENCIA_20C = {
    2: {1.5: 12.1, 2.5: 7.41, 4: 4.61, 6: 3.08, 10: 1.83, 16: 1.15, 25: 0.727, 35: 0.524, 50: 0.387,
        70: 0.268, 95: 0.193, 120: 0.153},
    5: {1.5: 13.3, 2.5: 7.98, 4: 4.95, 6: 3.30, 10: 1.91, 16: 1.21, 25: 0.780, 35: 0.554, 50: 0.386,
        70: 0.272, 95: 0.206, 120: 0.161},
}
ALFA_COBRE = 0.00393  # 1/°C a 20 °C
REATANCIA_TIPICA_OHM_KM = 0.10  # condutores isolados juntos em eletroduto (valor típico, não é da norma)

DISJUNTORES_PADRAO = (6, 10, 13, 16, 20, 25, 32, 40, 50, 63, 70, 80, 100, 125)

# Diâmetro externo típico (mm) de cabo flexível 450/750 V PVC (catálogos nacionais; varia por fabricante).
DIAMETRO_CABO_FLEXIVEL_MM = {1.5: 3.0, 2.5: 3.7, 4: 4.2, 6: 4.8, 10: 6.1, 16: 7.2, 25: 8.9, 35: 10.1,
                             50: 12.0, 70: 14.0, 95: 16.1, 120: 17.8}
# Diâmetro interno APROXIMADO (mm) de eletroduto rígido de PVC roscável, por DN (mm). Conferir catálogo.
DIAMETRO_INTERNO_ELETRODUTO_MM = {16: 12.7, 20: 16.1, 25: 21.0, 32: 26.8, 40: 35.0, 50: 39.8, 60: 50.2,
                                  75: 64.1, 85: 75.6}


def _ref(item: str) -> str:
    return f"{NORMA}, {item}"


def condutores_carregados(esquema: Esquema, com_neutro: bool = False) -> int:
    """Tabela 46: F+N = 2; F+F = 2; F+F+N = 3; 3F = 3; 3F+N = 3 (neutro sem harmônicas relevantes)."""
    if esquema == "bi" and com_neutro:
        return 3
    return 3 if esquema == "tri" else 2


def corrente_projeto(potencia_va: float, tensao_v: float, esquema: Esquema = "mono") -> float:
    """Ib (A). mono/bi: S/V (V = tensão do circuito: F-N ou F-F); tri: S/(√3·V_ff)."""
    if tensao_v <= 0:
        raise ValueError("tensão deve ser positiva")
    if esquema == "tri":
        return potencia_va / (math.sqrt(3) * tensao_v)
    return potencia_va / tensao_v


def tipo_para_secao_minima(tipo: str) -> str:
    if tipo == "iluminacao":
        return "iluminacao"
    if tipo == "sinalizacao":
        return "sinalizacao"
    return "forca"  # tug, tue, misto (tomadas são circuitos de força)


def secao_minima(tipo: str) -> dict:
    t = tipo_para_secao_minima(tipo)
    return {
        "secao_mm2": TABELA_47[t],
        "criterio": {"iluminacao": "circuito de iluminação", "forca": "circuito de força (inclui tomadas)",
                     "sinalizacao": "circuito de sinalização e controle"}[t],
        "referencias": [_ref("6.2.6.1.1, Tabela 47")],
    }


def fator_temperatura(temperatura_c: float, local: Literal["ar", "solo"] = "ar") -> dict:
    """Tabela 40 (PVC). Entre dois valores tabelados, usa o da temperatura MAIOR (a favor da segurança)."""
    tabela = TABELA_40_SOLO if local == "solo" else TABELA_40_AR
    if temperatura_c > 60:
        raise ValueError("temperatura acima de 60 °C: fora da Tabela 40 para PVC")
    chaves = sorted(tabela)
    escolhida = next((t for t in chaves if t >= temperatura_c), chaves[-1])
    if temperatura_c < chaves[0]:
        escolhida = chaves[0]
    return {"fator": tabela[escolhida], "temperatura_tabela_c": escolhida, "referencias": [_ref("6.2.5, Tabela 40")]}


def fator_agrupamento(circuitos: int) -> dict:
    """Tabela 42, linha 1 (feixe/conduto fechado). Conta circuitos (ou cabos multipolares) no trecho."""
    if circuitos < 1:
        raise ValueError("número de circuitos deve ser ≥ 1")
    fator = next(f for ate, f in TABELA_42_FEIXE if circuitos <= ate)
    return {"fator": fator, "referencias": [_ref("6.2.5, Tabela 42 (em feixe, em conduto fechado)")]}


def capacidade_conducao(
    secao_mm2: float,
    metodo: Metodo = "B1",
    carregados: int = 2,
    temperatura_c: float | None = None,
    circuitos_agrupados: int = 1,
) -> dict:
    """Iz = I_tabela × FCT × FCA (A). temperatura_c padrão: 30 °C no ar, 20 °C no solo (método D)."""
    if metodo not in TABELA_36:
        raise ValueError(f"método de referência desconhecido: {metodo}")
    if carregados not in (2, 3):
        raise ValueError("condutores carregados deve ser 2 ou 3")
    tab = TABELA_36[metodo]
    s = float(secao_mm2)
    if s not in tab:
        raise ValueError(f"seção {s:g} mm² fora da tabela coberta (1,5 a 120 mm²)")
    local = "solo" if metodo == "D" else "ar"
    if temperatura_c is None:
        temperatura_c = 20.0 if local == "solo" else 30.0
    itab = tab[s][0 if carregados == 2 else 1]
    ft = fator_temperatura(temperatura_c, local)
    fa = fator_agrupamento(circuitos_agrupados)
    r = {
        "secao_mm2": s,
        "metodo": metodo,
        "condutores_carregados": carregados,
        "i_tabela_a": itab,
        "fator_temperatura": ft["fator"],
        "fator_agrupamento": fa["fator"],
        "iz_a": round(itab * ft["fator"] * fa["fator"], 2),
        "referencias": [_ref("6.2.5, Tabela 36 (cobre, PVC 70 °C)")] + ft["referencias"] + fa["referencias"],
    }
    if metodo == "D":
        r["conferir"] = ("Método D: valores para resistividade térmica do solo 2,5 K·m/W; confira a Tabela 36 "
                         "e o fator de resistividade (Tabela 41) da norma.")
    return r


def resistencia_ohm_km(secao_mm2: float, classe: int = 5, temperatura_c: float = 70.0) -> float:
    """Resistência do condutor (Ω/km) na temperatura dada, a partir da NBR NM 280 a 20 °C."""
    tab = RESISTENCIA_20C.get(int(classe))
    if tab is None:
        raise ValueError("classe do condutor deve ser 2 (rígido/encordoado) ou 5 (flexível)")
    s = float(secao_mm2)
    if s not in tab:
        raise ValueError(f"seção {s:g} mm² fora da tabela coberta (1,5 a 120 mm²)")
    return tab[s] * (1 + ALFA_COBRE * (temperatura_c - 20.0))


def limite_queda(trecho: Literal["terminal", "total"] = "terminal", origem: str = "entrega_bt") -> dict:
    """6.2.7: terminal ≤ 4% (6.2.7.2). Total desde a origem (6.2.7.1): 7% de transformador próprio ou da
    distribuidora (ponto de entrega no secundário) ou de gerador próprio; 5% do ponto de entrega em BT."""
    if trecho == "terminal":
        return {"limite_pct": 4.0, "referencias": [_ref("6.2.7.2")]}
    limites = {"transformador_proprio": (7.0, "6.2.7.1 a)"), "transformador_distribuidora": (7.0, "6.2.7.1 b)"),
               "entrega_bt": (5.0, "6.2.7.1 c)"), "gerador": (7.0, "6.2.7.1 d)")}
    if origem not in limites:
        raise ValueError(f"origem desconhecida: {origem} (use {', '.join(limites)})")
    lim, item = limites[origem]
    return {"limite_pct": lim, "referencias": [_ref(item)]}


def queda_tensao(
    corrente_a: float,
    comprimento_m: float,
    secao_mm2: float,
    tensao_v: float,
    esquema: Esquema = "mono",
    fator_potencia: float = 1.0,
    classe: int = 5,
    temperatura_condutor_c: float = 70.0,
    reatancia_ohm_km: float = REATANCIA_TIPICA_OHM_KM,
    trecho: Literal["terminal", "total"] = "terminal",
    origem: str = "entrega_bt",
    limite_pct: float | None = None,
) -> dict:
    """ΔV = k · Ib · L · (R·cosφ + X·senφ); k = 2 (mono/bi, ida e volta), √3 (tri, queda de linha).
    `tensao_v` é a tensão do circuito (F-N no mono, F-F no bi e no tri). Comprimento até a carga (m)."""
    if not 0 < fator_potencia <= 1:
        raise ValueError("fator de potência deve estar em (0, 1]")
    if comprimento_m < 0 or corrente_a < 0:
        raise ValueError("corrente e comprimento não podem ser negativos")
    r = resistencia_ohm_km(secao_mm2, classe, temperatura_condutor_c)
    sen = math.sqrt(max(0.0, 1 - fator_potencia**2))
    k = math.sqrt(3) if esquema == "tri" else 2.0
    dv = k * corrente_a * (comprimento_m / 1000.0) * (r * fator_potencia + reatancia_ohm_km * sen)
    pct = 100.0 * dv / tensao_v
    lim = limite_queda(trecho, origem)
    limite = lim["limite_pct"] if limite_pct is None else min(limite_pct, lim["limite_pct"])
    return {
        "queda_v": round(dv, 3),
        "queda_pct": round(pct, 3),
        "limite_pct": limite,
        "status": "ok" if pct <= limite + 1e-9 else "erro",
        "r_ohm_km": round(r, 4),
        "x_ohm_km": reatancia_ohm_km,
        "formula": f"ΔV = {'√3' if esquema == 'tri' else '2'}·I·L·(R·cosφ + X·senφ)",
        "referencias": lim["referencias"] + ["ABNT NBR NM 280 (resistência a 20 °C, corrigida para "
                                             f"{temperatura_condutor_c:g} °C com α = {ALFA_COBRE})"],
        "hipoteses": [f"condutor classe {classe}", f"X = {reatancia_ohm_km:g} Ω/km (típico, conferir com o fabricante)"
                      if sen > 0 else "cosφ = 1 (reatância não influi)", "carga concentrada na extremidade"],
    }


def coordenacao(ib_a: float, in_a: float, iz_a: float) -> dict:
    """5.3.4.1: Ib ≤ In ≤ Iz e I2 ≤ 1,45·Iz. Com disjuntor conforme ABNT NBR NM 60898 / NBR IEC 60947-2,
    I2 ≤ 1,45·In, então a segunda condição é satisfeita quando In ≤ Iz."""
    ok1, ok2 = ib_a <= in_a + 1e-9, in_a <= iz_a + 1e-9
    problemas = []
    if not ok1:
        problemas.append(f"Ib = {ib_a:.2f} A maior que In = {in_a:g} A")
    if not ok2:
        problemas.append(f"In = {in_a:g} A maior que Iz = {iz_a:.2f} A")
    return {
        "status": "ok" if ok1 and ok2 else "erro",
        "ib_a": round(ib_a, 2), "in_a": in_a, "iz_a": round(iz_a, 2),
        "detalhe": "; ".join(problemas) or f"Ib {ib_a:.2f} ≤ In {in_a:g} ≤ Iz {iz_a:.2f}",
        "referencias": [_ref("5.3.4.1")],
        "hipoteses": ["disjuntor termomagnético conforme ABNT NBR NM 60898 (I2 = 1,45·In)"],
    }


def secao_protecao(secao_fase_mm2: float) -> dict:
    """Tabela 58: S ≤ 16 → S; 16 < S ≤ 35 → 16; S > 35 → S/2 (arredondada para a seção padronizada acima)."""
    s = float(secao_fase_mm2)
    if s <= 16:
        pe = s
    elif s <= 35:
        pe = 16.0
    else:
        pe = next(x for x in SECOES if x >= s / 2)
    return {"secao_mm2": pe, "referencias": [_ref("6.4.3.1.3, Tabela 58")],
            "hipoteses": ["condutor de proteção do mesmo material da fase"]}


def dimensionar_condutor(
    corrente_projeto_a: float,
    tipo_circuito: str = "tug",
    metodo: Metodo = "B1",
    esquema: Esquema = "mono",
    temperatura_c: float | None = None,
    circuitos_agrupados: int = 1,
    comprimento_m: float | None = None,
    tensao_v: float | None = None,
    fator_potencia: float = 1.0,
    classe: int = 5,
    limite_queda_pct: float = 4.0,
    disjuntores: tuple[float, ...] | list[float] = DISJUNTORES_PADRAO,
    com_neutro: bool = False,
) -> dict:
    """Escolhe disjuntor (menor In ≥ Ib) e a menor seção que atende: seção mínima (Tabela 47),
    capacidade de condução com fatores (Tabelas 36, 40, 42) e coordenação (5.3.4.1) e, se houver
    comprimento e tensão, queda de tensão no circuito terminal (6.2.7.2)."""
    ib = float(corrente_projeto_a)
    if ib <= 0:
        raise ValueError("corrente de projeto deve ser positiva")
    avisos: list[str] = []
    carregados = condutores_carregados(esquema, com_neutro)
    smin = secao_minima(tipo_circuito)
    refs = list(smin["referencias"])
    in_a = next((d for d in sorted(disjuntores) if d >= ib - 1e-9), None)
    if in_a is None:
        return {"status": "erro", "detalhe": f"Ib = {ib:.1f} A acima do maior disjuntor da lista ({max(disjuntores):g} A)",
                "referencias": [_ref("5.3.4.1")]}

    escolhida = None
    criterio = "seção mínima"
    for s in SECOES:
        if s < smin["secao_mm2"]:
            continue
        cap = capacidade_conducao(s, metodo, carregados, temperatura_c, circuitos_agrupados)
        if cap["iz_a"] >= in_a:
            escolhida = cap
            if s > smin["secao_mm2"]:
                criterio = "capacidade de condução (Iz ≥ In)"
            break
    if escolhida is None:
        return {"status": "erro", "detalhe": f"nenhuma seção até 120 mm² atende In = {in_a:g} A no método {metodo}",
                "referencias": [_ref("6.2.5, Tabela 36")]}
    refs += escolhida["referencias"]

    queda = None
    if comprimento_m and tensao_v:
        for s in SECOES:
            if s < escolhida["secao_mm2"]:
                continue
            queda = queda_tensao(ib, comprimento_m, s, tensao_v, esquema, fator_potencia, classe,
                                 limite_pct=limite_queda_pct)
            if queda["status"] == "ok":
                if s > escolhida["secao_mm2"]:
                    criterio = "queda de tensão"
                    escolhida = capacidade_conducao(s, metodo, carregados, temperatura_c, circuitos_agrupados)
                break
        else:
            avisos.append("nem 120 mm² atende a queda de tensão; reveja o trajeto ou a tensão")
        refs += queda["referencias"][:1]
    else:
        avisos.append("queda de tensão não verificada (informe comprimento e tensão)")

    if circuitos_agrupados == 1:
        avisos.append("considerado 1 circuito no eletroduto; com mais circuitos juntos o fator da Tabela 42 reduz Iz")
    s = escolhida["secao_mm2"]
    coord = coordenacao(ib, in_a, escolhida["iz_a"])
    r = {
        "status": coord["status"],
        "corrente_projeto_a": round(ib, 2),
        "disjuntor_a": in_a,
        "polos": {"mono": 1, "bi": 2, "tri": 3}[esquema],
        "secao_mm2": s,
        "secao_neutro_mm2": s if esquema != "bi" or com_neutro else None,
        "secao_protecao_mm2": secao_protecao(s)["secao_mm2"],
        "iz_a": escolhida["iz_a"],
        "i_tabela_a": escolhida["i_tabela_a"],
        "fator_temperatura": escolhida["fator_temperatura"],
        "fator_agrupamento": escolhida["fator_agrupamento"],
        "metodo": metodo,
        "condutores_carregados": carregados,
        "criterio_determinante": criterio,
        "secao_minima_mm2": smin["secao_mm2"],
        "referencias": sorted(set(refs + coord["referencias"] + [_ref("6.4.3.1.3, Tabela 58")])),
        "hipoteses": ["cobre, isolação PVC 70 °C", f"método {metodo}: {DESCRICAO_METODOS[metodo]}"] + coord["hipoteses"],
        "avisos": avisos,
    }
    if esquema == "tri" and s > 25:
        r["conferir"] = "neutro igual à fase (conservador); redução possível conforme 6.2.6.2.6 e Tabela 48"
    if "conferir" in escolhida:
        r["conferir"] = escolhida["conferir"]
    if queda:
        r["queda_tensao_pct"] = queda["queda_pct"]
        r["comprimento_m"] = comprimento_m
    return r


def taxa_maxima_ocupacao(n_condutores: int) -> dict:
    """6.2.11.1.6: 53% (1 condutor ou cabo), 31% (2), 40% (3 ou mais)."""
    if n_condutores < 1:
        raise ValueError("número de condutores deve ser ≥ 1")
    lim = 53.0 if n_condutores == 1 else 31.0 if n_condutores == 2 else 40.0
    return {"limite_pct": lim, "referencias": [_ref("6.2.11.1.6")]}


def ocupacao_eletroduto(
    condutores: list[dict], diametro_interno_mm: float | None = None, dn: int | None = None
) -> dict:
    """condutores: [{secao_mm2, quantidade, diametro_externo_mm?}]. Diâmetro interno explícito ou DN do
    eletroduto rígido de PVC roscável (tabela aproximada). Sem eletroduto: sugere o menor DN que atende."""
    conferir: list[str] = []
    area = 0.0
    n = 0
    for c in condutores:
        q = int(c.get("quantidade", 1))
        d = c.get("diametro_externo_mm")
        if d is None:
            s = float(c["secao_mm2"])
            if s not in DIAMETRO_CABO_FLEXIVEL_MM:
                raise ValueError(f"sem diâmetro típico para {s:g} mm²; informe diametro_externo_mm")
            d = DIAMETRO_CABO_FLEXIVEL_MM[s]
            conferir.append(f"diâmetro externo de {s:g} mm² = {d:g} mm (típico de cabo flexível 750 V)")
        area += q * math.pi * float(d) ** 2 / 4
        n += q
    lim = taxa_maxima_ocupacao(n)
    r: dict = {"condutores": n, "area_condutores_mm2": round(area, 1), "limite_pct": lim["limite_pct"],
               "referencias": lim["referencias"]}

    def taxa(di: float) -> float:
        return 100.0 * area / (math.pi * di**2 / 4)

    if diametro_interno_mm is None and dn is not None:
        if dn not in DIAMETRO_INTERNO_ELETRODUTO_MM:
            raise ValueError(f"DN {dn} fora da tabela ({', '.join(map(str, DIAMETRO_INTERNO_ELETRODUTO_MM))}); informe diametro_interno_mm")
        diametro_interno_mm = DIAMETRO_INTERNO_ELETRODUTO_MM[dn]
        conferir.append(f"diâmetro interno do DN {dn} = {diametro_interno_mm:g} mm (aproximado, PVC rígido roscável)")
    if diametro_interno_mm is not None:
        t = taxa(diametro_interno_mm)
        r.update({"diametro_interno_mm": diametro_interno_mm, "taxa_pct": round(t, 1),
                  "status": "ok" if t <= lim["limite_pct"] + 1e-9 else "erro"})
    sugerido = next((d for d, di in sorted(DIAMETRO_INTERNO_ELETRODUTO_MM.items()) if taxa(di) <= lim["limite_pct"]), None)
    r["dn_minimo_sugerido"] = sugerido
    if sugerido is not None and diametro_interno_mm is None:
        conferir.append("DN sugerido pela tabela aproximada de PVC rígido roscável; confira no catálogo do fabricante")
    if conferir:
        r["conferir"] = conferir
    return r


# ---------------------------------------------------------------- previsão de cargas (9.5.2)

COMODOS_MOLHADOS = {"banheiro", "cozinha", "copa", "copa_cozinha", "area_servico", "lavanderia"}
COMODOS_COZINHA = {"cozinha", "copa", "copa_cozinha", "area_servico", "lavanderia"}


def previsao_iluminacao(area_m2: float) -> dict:
    """9.5.2.1.2: ≤ 6 m² → 100 VA; > 6 m² → 100 VA + 60 VA a cada 4 m² inteiros acima de 6 m².
    9.5.2.1.1: pelo menos um ponto de luz fixo no teto, comandado por interruptor."""
    if area_m2 <= 6:
        va = 100.0
    else:
        va = 100.0 + 60.0 * math.floor((area_m2 - 6) / 4 + 1e-9)
    return {"potencia_minima_va": va, "pontos_minimos": 1, "referencias": [_ref("9.5.2.1.1"), _ref("9.5.2.1.2")]}


def previsao_tug(tipo: str, area_m2: float | None = None, perimetro_m: float | None = None) -> dict:
    """9.5.2.2.1 (quantidade) e 9.5.2.2.2 (potência) para um cômodo de habitação."""
    refs = [_ref("9.5.2.2.1"), _ref("9.5.2.2.2")]
    obs = []
    if tipo == "banheiro":
        n = 1
        obs.append("ponto próximo ao lavatório, respeitando as restrições de 9.1 (volumes)")
    elif tipo in COMODOS_COZINHA:
        if perimetro_m is None:
            return {"erro": "informe o perímetro do cômodo", "referencias": refs}
        n = math.ceil(perimetro_m / 3.5 - 1e-9)
        obs.append("acima da bancada da pia, no mínimo duas tomadas (no mesmo ponto ou em pontos distintos)")
    elif tipo == "varanda":
        n = 1
    elif tipo in ("sala", "dormitorio"):
        if perimetro_m is None:
            return {"erro": "informe o perímetro do cômodo", "referencias": refs}
        n = math.ceil(perimetro_m / 5 - 1e-9)
        obs.append("pontos espaçados tão uniformemente quanto possível")
    else:
        if area_m2 is None:
            return {"erro": "informe a área do cômodo", "referencias": refs}
        if area_m2 <= 6:
            n = 1
            if area_m2 <= 2.25:
                obs.append("admite-se o ponto fora do cômodo, a até 0,80 m da porta")
        else:
            if perimetro_m is None:
                return {"erro": "informe o perímetro do cômodo", "referencias": refs}
            n = math.ceil(perimetro_m / 5 - 1e-9)
    n = max(n, 1)
    if tipo in COMODOS_MOLHADOS:
        potencias = [600.0] * min(n, 3) + [100.0] * max(0, n - 3)
        obs.append("600 VA por ponto até 3 pontos e 100 VA nos excedentes; se o conjunto desses cômodos tiver "
                   "mais de 6 pontos, admite-se 600 VA até 2 pontos por cômodo")
    else:
        potencias = [100.0] * n
    return {"pontos_minimos": n, "potencias_va": potencias, "potencia_total_va": sum(potencias),
            "observacoes": obs, "referencias": refs}
