"""NBR 5410: casos numéricos conferidos à mão (contas no comentário de cada teste)."""

from __future__ import annotations

import math

import pytest

from cad_ia.eletrica import nbr5410 as n


def test_tabela_36_valores_de_referencia():
    # Tabela 36, cobre/PVC, B1: 1,5 mm² = 17,5 A (2 carregados) / 15,5 A (3); 2,5 = 24 / 21; 6 = 41 / 36
    assert n.TABELA_36["B1"][1.5] == (17.5, 15.5)
    assert n.TABELA_36["B1"][2.5] == (24, 21)
    assert n.TABELA_36["B1"][6] == (41, 36)
    assert n.TABELA_36["C"][10] == (63, 57)
    assert n.TABELA_36["A1"][2.5] == (19.5, 18)
    for metodo, tab in n.TABELA_36.items():
        for carregados in (0, 1):
            valores = [tab[s][carregados] for s in n.SECOES]
            assert valores == sorted(valores), f"{metodo} não cresce com a seção"
        assert all(tab[s][0] >= tab[s][1] for s in n.SECOES), f"{metodo}: 3 carregados > 2"


def test_fatores_temperatura_e_agrupamento():
    assert n.fator_temperatura(30)["fator"] == 1.00
    assert n.fator_temperatura(40)["fator"] == 0.87
    # 37 °C não está na tabela: usa 40 °C (a favor da segurança)
    assert n.fator_temperatura(37)["fator"] == 0.87
    assert n.fator_temperatura(20, "solo")["fator"] == 1.00
    assert n.fator_temperatura(30, "solo")["fator"] == 0.89
    with pytest.raises(ValueError):
        n.fator_temperatura(65)
    assert [n.fator_agrupamento(k)["fator"] for k in (1, 2, 3, 4, 6, 9, 10, 12, 16, 20, 30)] == [
        1.00, 0.80, 0.70, 0.65, 0.57, 0.50, 0.50, 0.45, 0.41, 0.38, 0.38]


def test_secao_minima_e_protecao():
    assert n.secao_minima("iluminacao")["secao_mm2"] == 1.5
    assert n.secao_minima("tug")["secao_mm2"] == 2.5
    assert n.secao_minima("misto")["secao_mm2"] == 2.5
    assert "Tabela 47" in n.secao_minima("tue")["referencias"][0]
    # Tabela 58: S ≤ 16 -> S; 16 < S ≤ 35 -> 16; S > 35 -> S/2 arredondada para cima
    assert [n.secao_protecao(s)["secao_mm2"] for s in (10, 16, 25, 35, 50, 95, 120)] == [10, 16, 16, 16, 25, 50, 70]


def test_queda_tensao_monofasica_conferida_a_mao():
    # R20 (2,5 mm², classe 5) = 7,98 Ω/km; R70 = 7,98 × (1 + 0,00393 × 50) = 9,548070 Ω/km
    # ΔV = 2 × 10 A × 0,030 km × 9,548070 = 5,728842 V -> 4,5109 % de 127 V (> 4 %: erro)
    r = n.queda_tensao(10, 30, 2.5, 127, "mono", 1.0, classe=5)
    assert r["r_ohm_km"] == pytest.approx(9.5481, abs=1e-4)
    assert r["queda_v"] == pytest.approx(5.729, abs=1e-3)
    assert r["queda_pct"] == pytest.approx(4.511, abs=1e-3)
    assert r["limite_pct"] == 4.0 and r["status"] == "erro"
    assert any("6.2.7.2" in x for x in r["referencias"])
    # mesmo caso com 4 mm² (R70 = 4,95 × 1,1965 = 5,922675): ΔV = 3,553605 V = 2,798 % -> ok
    r = n.queda_tensao(10, 30, 4, 127, "mono")
    assert r["queda_pct"] == pytest.approx(2.798, abs=1e-3) and r["status"] == "ok"


def test_queda_tensao_trifasica_com_reatancia():
    # 16 mm² classe 2: R70 = 1,15 × 1,1965 = 1,375975 Ω/km; X = 0,10; cosφ 0,85; senφ = 0,526783
    # ΔV = √3 × 50 × 0,080 × (1,375975×0,85 + 0,1×0,526783) = 8,46805 V -> 2,2284 % de 380 V
    r = n.queda_tensao(50, 80, 16, 380, "tri", 0.85, classe=2)
    assert r["queda_v"] == pytest.approx(8.468, abs=1e-3)
    assert r["queda_pct"] == pytest.approx(2.228, abs=1e-3)


def test_limites_queda_por_origem():
    assert n.limite_queda("terminal")["limite_pct"] == 4.0
    assert n.limite_queda("total", "entrega_bt")["limite_pct"] == 5.0
    assert n.limite_queda("total", "transformador_proprio")["limite_pct"] == 7.0
    assert n.limite_queda("total", "gerador")["limite_pct"] == 7.0
    r = n.queda_tensao(10, 30, 2.5, 127, trecho="total", origem="transformador_proprio")
    assert r["limite_pct"] == 7.0 and r["status"] == "ok"


def test_dimensionar_tug_conferido_a_mao():
    # 2200 VA / 127 V = 17,32 A -> disjuntor 20 A; B1 2 carregados: 2,5 mm² = 24 A ≥ 20 -> 2,5 mm²
    r = n.dimensionar_condutor(2200 / 127, "tug", "B1", "mono")
    assert r["disjuntor_a"] == 20 and r["secao_mm2"] == 2.5 and r["iz_a"] == 24 and r["status"] == "ok"
    # 3 circuitos no eletroduto (0,70): 2,5 -> 16,8 A < 20; 4 mm² -> 32 × 0,7 = 22,4 A -> 4 mm²
    r = n.dimensionar_condutor(2200 / 127, "tug", "B1", "mono", circuitos_agrupados=3)
    assert r["secao_mm2"] == 4 and r["iz_a"] == pytest.approx(22.4)
    # 40 °C (0,87): 2,5 -> 24 × 0,87 = 20,88 A ≥ 20 -> continua 2,5 mm²
    r = n.dimensionar_condutor(2200 / 127, "tug", "B1", "mono", temperatura_c=40)
    assert r["secao_mm2"] == 2.5 and r["iz_a"] == pytest.approx(20.88)


def test_dimensionar_chuveiro_e_iluminacao():
    # chuveiro 5400 W / 220 V (F+F) = 24,55 A -> 25 A; 2,5 mm² = 24 A < 25 -> 4 mm² (32 A), bipolar
    r = n.dimensionar_condutor(5400 / 220, "tue", "B1", "bi")
    assert (r["disjuntor_a"], r["secao_mm2"], r["polos"]) == (25, 4, 2)
    assert r["criterio_determinante"].startswith("capacidade")
    # iluminação 3 A -> 6 A e seção mínima 1,5 mm²
    r = n.dimensionar_condutor(3, "iluminacao")
    assert (r["disjuntor_a"], r["secao_mm2"], r["criterio_determinante"]) == (6, 1.5, "seção mínima")


def test_dimensionar_por_queda_de_tensao():
    # 15 A, 127 V, 40 m: 2,5 mm² -> 9,02 %; 4 mm² -> 5,60 %; 6 mm² (R70 = 3,30 × 1,1965 = 3,94845):
    # ΔV = 2 × 15 × 0,040 × 3,94845 = 4,73814 V = 3,731 % ≤ 4 % -> 6 mm²
    r = n.dimensionar_condutor(15, "tug", "B1", "mono", comprimento_m=40, tensao_v=127)
    assert r["disjuntor_a"] == 16 and r["secao_mm2"] == 6
    assert r["criterio_determinante"] == "queda de tensão"
    assert r["queda_tensao_pct"] == pytest.approx(3.731, abs=1e-3)


def test_dimensionar_fora_da_faixa():
    assert n.dimensionar_condutor(400)["status"] == "erro"
    with pytest.raises(ValueError):
        n.dimensionar_condutor(-1)


def test_coordenacao():
    assert n.coordenacao(17.3, 20, 24)["status"] == "ok"
    r = n.coordenacao(17.3, 25, 24)
    assert r["status"] == "erro" and "In = 25 A maior que Iz" in r["detalhe"]
    assert n.coordenacao(21, 20, 24)["status"] == "erro"
    assert "5.3.4.1" in r["referencias"][0]


def test_ocupacao_eletroduto():
    # 3 × 2,5 mm² (Ø 3,7 mm): 3 × π × 3,7² / 4 = 32,256 mm²; DN 20 (di 16,1): 203,58 mm² -> 15,8 % ≤ 40 %
    r = n.ocupacao_eletroduto([{"secao_mm2": 2.5, "quantidade": 3}], dn=20)
    assert r["area_condutores_mm2"] == pytest.approx(32.3, abs=0.05)
    assert r["taxa_pct"] == pytest.approx(15.8, abs=0.05) and r["limite_pct"] == 40 and r["status"] == "ok"
    assert r["conferir"]  # diâmetros de catálogo
    # diâmetro interno 10 mm: 32,256 / 78,54 = 41,1 % > 40 % -> erro
    r = n.ocupacao_eletroduto([{"secao_mm2": 2.5, "quantidade": 3, "diametro_externo_mm": 3.7}], diametro_interno_mm=10)
    assert r["taxa_pct"] == pytest.approx(41.1, abs=0.05) and r["status"] == "erro"
    assert n.taxa_maxima_ocupacao(1)["limite_pct"] == 53
    assert n.taxa_maxima_ocupacao(2)["limite_pct"] == 31
    assert n.taxa_maxima_ocupacao(7)["limite_pct"] == 40
    # sem eletroduto: sugere o menor DN da tabela que atende
    # 3 × 6 mm² (Ø 4,8): 54,29 mm²; DN 16 (12,7) -> 42,9 % > 40; DN 20 -> 26,7 % -> DN 20
    assert n.ocupacao_eletroduto([{"secao_mm2": 6, "quantidade": 3}])["dn_minimo_sugerido"] == 20


def test_previsao_iluminacao():
    # ≤ 6 m²: 100 VA; acima: +60 VA a cada 4 m² INTEIROS
    assert n.previsao_iluminacao(5)["potencia_minima_va"] == 100
    assert n.previsao_iluminacao(6)["potencia_minima_va"] == 100
    assert n.previsao_iluminacao(9.99)["potencia_minima_va"] == 100
    assert n.previsao_iluminacao(10)["potencia_minima_va"] == 160
    assert n.previsao_iluminacao(17.5)["potencia_minima_va"] == 220
    assert n.previsao_iluminacao(18)["potencia_minima_va"] == 280


def test_previsao_tug():
    # sala: 1 por 5 m (ou fração) de perímetro: 14 m -> 3; 10 m -> 2
    assert n.previsao_tug("sala", 12, 14)["pontos_minimos"] == 3
    assert n.previsao_tug("dormitorio", 6, 10)["pontos_minimos"] == 2
    # cozinha: 1 por 3,5 m (ou fração): 12 m -> 4; 600 VA até 3 pontos e 100 VA nos demais
    r = n.previsao_tug("cozinha", 9, 12)
    assert r["pontos_minimos"] == 4 and r["potencias_va"] == [600, 600, 600, 100]
    assert n.previsao_tug("banheiro", 3)["potencias_va"] == [600]
    assert n.previsao_tug("varanda", 4)["pontos_minimos"] == 1
    assert n.previsao_tug("outro", 2)["pontos_minimos"] == 1
    assert n.previsao_tug("outro", 8, 11.5)["pontos_minimos"] == 3
    assert "erro" in n.previsao_tug("sala")


def test_corrente_projeto():
    assert n.corrente_projeto(1270, 127) == pytest.approx(10)
    assert n.corrente_projeto(2200, 220, "bi") == pytest.approx(10)
    assert n.corrente_projeto(3 * 220 * 10, 380, "tri") == pytest.approx(6600 / (math.sqrt(3) * 380))
