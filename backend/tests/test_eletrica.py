"""Elétrica: texto, unidades, classificação, quantitativo, quadro de cargas, verificações, desenho,
ferramentas da IA e API. Tudo sobre list[Entidade] montada à mão (sem depender do núcleo), mais
testes de integração com o núcleo e com amostras/sintetica/planta-eletrica.dxf quando existirem."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cad_ia import config
from cad_ia.eletrica import servico
from cad_ia.eletrica.catalogo import (
    carregar_ajustes,
    carregar_catalogo,
    catalogo_padrao,
    classificar,
    classificar_bloco,
    salvar_ajustes,
)
from cad_ia.eletrica.desenho import desenhar_quadro, numerar_circuitos
from cad_ia.eletrica.geometria import comprimento
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.pontos import analisar
from cad_ia.eletrica.quadro import balancear, Circuito, quadro_de_cargas
from cad_ia.eletrica.quantitativo import para_csv, quadro_para_csv, quantitativo
from cad_ia.eletrica.texto import interpretar_potencia, numero_br
from cad_ia.eletrica.unidades import resolver_unidades
from cad_ia.eletrica.verificacoes import verificar
from cad_ia.modelos import BlocoInfo, Caixa, Entidade, OpAdicionar, OpModificar, Proposta

AMOSTRA = config.AMOSTRAS / "sintetica" / "planta-eletrica.dxf"

# ---------------------------------------------------------------- fábrica de entidades

_n = [0]


def _h() -> str:
    _n[0] += 1
    return f"{_n[0]:X}"


def ins(nome, x, y, camada="0", **atributos) -> Entidade:
    return Entidade(handle=_h(), tipo="INSERT", camada=camada, geometria={"ponto": [x, y]},
                    caixa=Caixa(x0=x - 0.1, y0=y - 0.1, x1=x + 0.1, y1=y + 0.1),
                    bloco=BlocoInfo(nome=nome, atributos={k: str(v) for k, v in atributos.items()}))


def txt(texto, x, y, camada="TEXTOS", tipo="TEXT") -> Entidade:
    return Entidade(handle=_h(), tipo=tipo, camada=camada, geometria={"ponto": [x, y], "texto": texto, "altura": 0.1})


def linha(a, b, camada="ELETRODUTO") -> Entidade:
    return Entidade(handle=_h(), tipo="LINE", camada=camada, geometria={"inicio": list(a), "fim": list(b)})


def planta_mao(escala: float = 1.0) -> list[Entidade]:
    """Planta pequena em metros (escala=100 -> cm): quadro, 2 circuitos de TUG, 1 de luz e um chuveiro."""
    s = escala
    return [
        ins("QDL", 0, 0, "ELE-QUADRO", NOME="QD1", ALIMENTACAO="2F+N+T"),
        ins("TOMADA_BAIXA", 2 * s, 0, "ELE-TOMADAS", CIRCUITO="3", POTENCIA="100VA"),
        ins("TOMADA_BAIXA", 4 * s, 0, "ELE-TOMADAS", CIRCUITO="3", POTENCIA="100"),
        ins("TOMADA_MEDIA", 0, 3 * s, "ELE-TOMADAS", CIRCUITO="4", POTENCIA="600VA"),
        ins("TOMADA_MEDIA", 1 * s, 3 * s, "ELE-TOMADAS", CIRCUITO="4", POTENCIA="600VA"),
        ins("LUMINARIA", 2 * s, 2 * s, "ELE-ILUMINACAO", CIRCUITO="1", POTENCIA="100"),
        ins("INT_SIMPLES", 2.5 * s, 1 * s, "ELE-ILUMINACAO", CIRCUITO="1"),
        ins("TUE", 5 * s, 5 * s, "ELE-TUE", CIRCUITO="7", POTENCIA="5400W", DESCRICAO="CHUVEIRO"),
        # sem atributo de circuito: circuito e potência pelo texto próximo
        ins("TUG", 6 * s, 0, "ELE-TOMADAS"),
        txt("3", 6.2 * s, 0.1 * s),
        txt("300VA", 6.2 * s, -0.15 * s),
        ins("PORTA", 1 * s, 1 * s, "ARQ"),
        ins("TOMADA_BAIXA", 20 * s, 20 * s, "LEGENDA", CIRCUITO="9"),  # legenda: ignorada
        linha((0, 0), (5 * s, 0), "ELETRODUTO-25"),
        linha((0, 0), (0, 3 * s), "ELE-ELETRODUTO"),
        txt("Ø20", 0.1 * s, 1.5 * s, "ELE-FIACAO"),
    ]


# ---------------------------------------------------------------- texto e unidades


def test_numeros_e_potencias_pt_br():
    assert numero_br("1,5") == 1.5 and numero_br("1.500") == 1500 and numero_br("1.500,25") == 1500.25
    assert numero_br("2.5") == 2.5 and numero_br("abc") is None
    assert interpretar_potencia("1,5kW") == (1500.0, "W")
    assert interpretar_potencia("2x40W") == (80.0, "W")
    assert interpretar_potencia("100") == (100.0, "VA")
    assert interpretar_potencia("5400", "W") == (5400.0, "W")


def test_unidades():
    assert resolver_unidades("m", Caixa(x0=0, y0=0, x1=15, y1=10))[:2] == ("m", 1.0)
    u, f, av = resolver_unidades("mm", Caixa(x0=0, y0=0, x1=1500, y1=900))  # 1,5 m de lado: suspeito
    assert u == "mm" and av and "cm" in av[0]
    u, f, av = resolver_unidades(None, Caixa(x0=0, y0=0, x1=1500, y1=900))
    assert (u, f) == ("cm", 0.01) and av
    assert resolver_unidades("mm", None, forcada="cm")[:2] == ("cm", 0.01)
    assert resolver_unidades(6, None)[0] == "m"


def test_comprimentos():
    lw = Entidade(handle="1", tipo="LWPOLYLINE", camada="E",
                  geometria={"pontos": [[0, 0], [2, 0]], "fechada": False, "bulges": [1.0, 0]})
    assert comprimento(lw)[0] == pytest.approx(math.pi)  # semicírculo de raio 1
    arco = Entidade(handle="2", tipo="ARC", camada="E",
                    geometria={"centro": [0, 0], "raio": 2, "angulo_inicial": 350, "angulo_final": 80})
    assert comprimento(arco)[0] == pytest.approx(2 * math.radians(90))
    assert comprimento(linha((0, 0), (3, 4)))[0] == pytest.approx(5)


# ---------------------------------------------------------------- classificação


def test_classificar_blocos_comuns():
    cat = catalogo_padrao()

    def c(nome, camada="0", tags=()):
        cl = classificar_bloco(nome, camada, list(tags), cat)
        return cl.categoria.id if cl.categoria else None

    assert c("TOMADA_BAIXA") == "tomada_tug"
    assert c("Tomada Média 2P+T") == "tomada_tug"
    assert c("TUE") == "tomada_tue"
    assert c("Interruptor Paralelo") == "interruptor_paralelo"
    assert c("INT_INTERMEDIARIO") == "interruptor_intermediario"
    assert c("INT 2 SECOES") == "interruptor_simples"
    assert c("Ponto de Luz") == "ponto_luz_teto"
    assert c("ARANDELA") == "ponto_luz_arandela"
    assert c("LUM-01") == "ponto_luz_teto"
    assert c("QDL") == "quadro" and c("QGBT") == "quadro"
    assert c("CHUVEIRO") == "chuveiro"
    assert c("TOMADA TELEFONE") == "telefone_dados"
    assert c("RJ45") == "telefone_dados"
    assert c("SENSOR PRESENCA") == "sensor"
    assert c("CAIXA DE PASSAGEM") == "caixa_passagem"
    assert c("CAMPAINHA") == "campainha"
    assert c("Socket-Outlet") == "tomada_tug"
    assert c("Light Fixture") == "ponto_luz_teto"
    assert c("PORTA") is None and c("SOFA") is None
    # só pela camada: confiança baixa
    cl = classificar_bloco("BLK123", "ELE-TOMADAS", [], cat)
    assert cl.categoria.id == "tomada_tug" and cl.confianca == 0.5
    # bloco dinâmico anônimo
    assert "anônimo" in classificar_bloco("*U12", "0", [], cat).motivo
    # ajuste do projeto manda
    assert classificar_bloco("BLK123", "ELE-TOMADAS", [], cat, {"BLK123": None}).categoria is None
    assert classificar_bloco("SOFA", "0", [], cat, {"SOFA": "tomada_tue"}).categoria.id == "tomada_tue"


def test_classificar_agrupa_e_ignora_legenda():
    r = classificar(planta_mao(), catalogo_padrao())
    assert r.ignorados == 1
    blocos = {g["bloco"]: g for g in r.classificados}
    assert blocos["TOMADA_BAIXA"]["quantidade"] == 2
    assert blocos["TOMADA_BAIXA"]["confianca"] >= 0.9
    assert [g["bloco"] for g in r.nao_classificados] == ["PORTA"]
    assert r.resumo()["por_categoria"]["tomada_tug"] == 5


def test_catalogo_global_e_ajustes(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    cat = carregar_catalogo()
    assert (tmp_path / "eletrica" / "catalogo.json").exists() and cat.categorias
    salvar_ajustes("abc123def456", {"blocos": {"X": "tomada_tug"}, "parametros": {"tensao_fn": 220, "tensao_ff": 380}})
    a = carregar_ajustes("abc123def456")
    assert a.blocos == {"X": "tomada_tug"} and a.params().tensao_fn == 220
    assert (tmp_path / "projetos" / "abc123def456" / "eletrica.json").exists()
    with pytest.raises(ValueError):
        salvar_ajustes("abc123def456", {"parametros": {"metodo_instalacao": "Z9"}})


# ---------------------------------------------------------------- análise dos pontos


@pytest.mark.parametrize("escala,unidade", [(1.0, "m"), (100.0, "cm")])
def test_analise_circuito_por_atributo_e_por_texto(escala, unidade):
    a = analisar(planta_mao(escala), catalogo_padrao(), None, unidade)
    assert a.unidade == unidade
    por_bloco = {}
    for p in a.pontos:
        por_bloco.setdefault(p.bloco, []).append(p)
    tug_texto = por_bloco["TUG"][0]
    assert tug_texto.circuito == "3" and tug_texto.origem_circuito.startswith("texto:")
    assert (tug_texto.potencia, tug_texto.unidade_potencia) == (300.0, "VA")
    chuv = por_bloco["TUE"][0]
    assert chuv.tensao_v == 220 and chuv.potencia == 5400 and chuv.unidade_potencia == "W"
    assert [q.quadro for q in a.quadros] == ["QD1"]


def test_texto_fora_do_raio_nao_vale():
    ents = [ins("TUG", 0, 0, "ELE-TOMADAS"), txt("5", 2.0, 0)]
    a = analisar(ents, catalogo_padrao(), None, "m")
    assert a.pontos[0].circuito is None
    aj = AjustesProjeto(parametros={"raio_texto_m": 2.5})
    assert analisar(ents, catalogo_padrao(), aj, "m").pontos[0].circuito == "5"


# ---------------------------------------------------------------- quantitativo


def test_quantitativo_e_csv():
    a = analisar(planta_mao(100), catalogo_padrao(), None, "cm")
    q = quantitativo(a, incluir_fiacao=True)
    cats = {c["categoria"]: c["quantidade"] for c in q["por_categoria"]}
    assert cats["tomada_tug"] == 5 and cats["quadro"] == 1 and cats["tomada_tue"] == 1
    dutos = {(d["camada"], d["bitola"]): d["comprimento_m"] for d in q["eletrodutos"]}
    assert dutos[("ELETRODUTO-25", "25 mm")] == pytest.approx(5.0)  # 500 cm
    assert dutos[("ELE-ELETRODUTO", "20 mm")] == pytest.approx(3.0)  # bitola pelo texto Ø20
    assert q["eletroduto_total_m"] == pytest.approx(8.0)
    assert q["fiacao_estimada"]["por_secao_m"]
    csv = para_csv(q)
    assert "Eletrodutos" in csv and "ELETRODUTO-25;25 mm;5,00;1" in csv and "\r\n" in csv


# ---------------------------------------------------------------- quadro de cargas


def test_quadro_de_cargas_planta_mao():
    a = analisar(planta_mao(), catalogo_padrao(), None, "m")
    qc = quadro_de_cargas(a)
    assert len(qc["quadros"]) == 1
    q = qc["quadros"][0]
    assert q["quadro"] == "QD1" and q["fases_disponiveis"] == ["A", "B"]  # 2F+N+T do atributo
    c = {x["circuito"]: x for x in q["circuitos"]}
    assert list(c) == ["1", "3", "4", "7"]
    # circuito 3: 100 + 100 + 300 VA (texto) = 500 VA; W = 500 × 0,8
    assert c["3"]["potencia_va"] == 500 and c["3"]["potencia_w"] == 400 and c["3"]["pontos"] == 3
    assert c["3"]["corrente_a"] == pytest.approx(500 / 127, abs=0.01)
    assert c["3"]["secao_mm2"] == 2.5 and c["3"]["disjuntor_a"] == 6
    # iluminação: 1,5 mm²; o interruptor conta no trajeto mas não como ponto de carga
    assert c["1"]["tipo"] == "iluminacao" and c["1"]["pontos"] == 1 and c["1"]["secao_mm2"] == 1.5
    # chuveiro 220 V entre fases (A+B), 24,55 A -> 25 A, 4 mm²
    assert c["7"]["tensao_v"] == 220 and c["7"]["fases"] == ["A", "B"] and c["7"]["esquema"] == "F+F"
    assert (c["7"]["disjuntor_a"], c["7"]["secao_mm2"]) == (25, 4)
    t = q["totais"]
    assert t["potencia_instalada_va"] == pytest.approx(500 + 1200 + 100 + 5400)
    assert sum(t["por_fase_va"].values()) == pytest.approx(t["potencia_instalada_va"])
    csv = quadro_para_csv(qc)
    assert "QUADRO DE CARGAS - QD1" in csv and ";5400;" in csv


def test_balanceamento_guloso():
    def circ(n, va, esquema="mono"):
        c = Circuito("QD", n)
        c.potencia_va, c.esquema = va, esquema
        return c

    cs = [circ("1", 1000), circ("2", 800), circ("3", 600), circ("4", 2000, "bi")]
    r = balancear(cs, 3)
    # bi 2000 -> A+B (1000 cada); 1000 -> C; 800 -> A; 600 -> B
    assert r["por_fase_va"] == {"A": 1800, "B": 1600, "C": 1000}
    assert r["desequilibrio_pct"] == pytest.approx(100 * 800 / 1800, abs=0.1)
    fixo = circ("5", 500)
    fixo.fases, fixo.fases_fixas = ["C"], True
    r = balancear([fixo, circ("6", 500)], 3)
    assert fixo.fases == ["C"] and r["por_fase_va"]["C"] == 500
    r = balancear([circ("7", 100, "tri")], 2)
    assert r["mensagens"]


def test_parametros_por_projeto_mudam_o_quadro():
    aj = AjustesProjeto(
        parametros={"tensao_fn": 220, "tensao_ff": 380, "fases_quadro": 3, "fator_demanda": {"tug": 0.5}},
        circuitos={"4": {"comprimento_m": 60, "descricao": "TUG cozinha"}},
    )
    a = analisar(planta_mao(), catalogo_padrao(), aj, "m")
    q = quadro_de_cargas(a, aj)["quadros"][0]
    c = {x["circuito"]: x for x in q["circuitos"]}
    assert c["7"]["tensao_v"] == 220 and c["7"]["esquema"] == "F+N"  # chuveiro 220 V é F-N em 220/380
    assert c["4"]["descricao"] == "TUG cozinha" and c["4"]["comprimento_m"] == 60
    assert c["4"]["comprimento_estimado"] is False
    assert "demanda_w" in q["totais"]


# ---------------------------------------------------------------- verificações


def test_verificacoes_basicas():
    ents = planta_mao() + [
        # circuito 8 com iluminação e TUG somando > 16 A: erro (4.2.5.5 / 9.5.3)
        ins("LUMINARIA", 8, 8, "ELE-ILUMINACAO", CIRCUITO="8", POTENCIA="100"),
        ins("TOMADA", 8, 9, "ELE-TOMADAS", CIRCUITO="8", POTENCIA="2200VA"),
        # TUE de 1500 W em 127 V (11,8 A) dividindo circuito: erro (9.5.3.1)
        ins("TUE", 9, 9, "ELE-TUE", CIRCUITO="9", POTENCIA="1500W"),
        ins("TOMADA", 9, 8, "ELE-TOMADAS", CIRCUITO="9", POTENCIA="100VA"),
        ins("TOMADA", 9, 7, "ELE-TOMADAS"),  # sem circuito
    ]
    aj = AjustesProjeto(circuitos={"3": {"secao_mm2": 1.5, "disjuntor_a": 20}})
    a = analisar(ents, catalogo_padrao(), aj, "m")
    v = verificar(a, aj)
    por_id = {i["id"]: i for i in v["itens"]}
    assert por_id["separacao-QD1-8"]["status"] == "erro"
    assert any(i["id"].startswith("independente-") and i["status"] == "erro" for i in v["itens"])
    assert por_id["secmin-QD1-3"]["status"] == "erro"  # 1,5 mm² em TUG
    assert por_id["coord-QD1-3"]["status"] == "erro"  # 20 A em 1,5 mm² (17,5 A)
    assert por_id["sem_circuito"]["status"] == "alerta"
    assert por_id["previsao"]["status"] == "alerta"  # sem cômodos
    assert all(i.get("norma") is None or "NBR 5410" in i["norma"] for i in v["itens"])
    assert v["resumo"]["erro"] >= 4


def test_verificacao_por_comodo_com_contorno():
    ents = [
        ins("QDL", -1, 0, "ELE-QUADRO"),
        ins("LUMINARIA", 2, 1.5, "ELE-ILUMINACAO", CIRCUITO="1", POTENCIA="100"),
        ins("TOMADA", 0.2, 0.2, "ELE-TOMADAS", CIRCUITO="2", POTENCIA="600VA"),
        ins("TOMADA", 3.8, 0.2, "ELE-TOMADAS", CIRCUITO="2", POTENCIA="600VA"),
        ins("TOMADA", 6, 1, "ELE-TOMADAS", CIRCUITO="2", POTENCIA="100VA"),  # fora da cozinha, mesmo circuito
    ]
    cozinha = {"nome": "Cozinha", "tipo": "cozinha", "contorno": [[0, 0], [4, 0], [4, 3], [0, 3]]}
    aj = AjustesProjeto(comodos=[cozinha])
    a = analisar(ents, catalogo_padrao(), aj, "m")
    v = {i["id"]: i for i in verificar(a, aj)["itens"]}
    # 12 m² -> 100 + 60×1 = 160 VA; só 100 VA de luz -> erro
    assert v["ilum-Cozinha"]["status"] == "erro"
    # perímetro 14 m -> 4 pontos mínimos; há 2 -> erro
    assert v["tug-Cozinha"]["status"] == "erro" and "mínimo 4" in v["tug-Cozinha"]["detalhe"]
    assert v["cozinha-QDL-2"]["status"] == "erro"  # 9.5.3.2


# ---------------------------------------------------------------- desenho (operações)


def test_numerar_circuitos_gera_operacoes():
    ents = planta_mao()
    a = analisar(ents, catalogo_padrao(), None, "m")
    textos = {t.handle: t for t in a.textos}
    tom = next(p for p in a.pontos if p.bloco == "TOMADA_BAIXA")
    sem_tag = next(p for p in a.pontos if p.bloco == "TUG")
    r = numerar_circuitos(a, textos, atribuicoes=[([tom.handle], "5")], renumerar={"3": "6"})
    mods = [o for o in r["operacoes"] if isinstance(o, OpModificar)]
    assert any(o.handle == tom.handle and o.alteracoes == {"atributos": {"CIRCUITO": "5"}} for o in mods)
    # o TUG tirou o circuito do texto '3': a renumeração altera o texto
    assert any(o.handle == sem_tag.texto_circuito and o.alteracoes == {"texto": "6"} for o in mods)
    # interruptor (sem atributo CIRCUITO) -> texto novo ao lado
    inter = next(p for p in a.pontos if p.bloco == "INT_SIMPLES")
    r = numerar_circuitos(a, textos, atribuicoes=[([inter.handle], "2")])
    assert r["alterados"][0]["como"] in ("atributo CIRCUITO", "texto novo")
    assert all(isinstance(o, (OpAdicionar, OpModificar)) for o in r["operacoes"])


def test_desenhar_quadro_na_escala():
    for escala, unidade, h in ((1.0, "m", 0.125), (100.0, "cm", 12.5)):
        a = analisar(planta_mao(escala), catalogo_padrao(), None, unidade)
        q = quadro_de_cargas(a)["quadros"][0]
        r = desenhar_quadro(a, q, (10 * escala, 10 * escala))
        assert r["altura_texto"] == pytest.approx(h)
        ops = r["operacoes"]
        assert all(isinstance(o, OpAdicionar) for o in ops)
        tipos = {o.entidade.tipo for o in ops}
        assert tipos == {"LINE", "TEXT"}
        n_linhas = len(q["circuitos"]) + 3  # cabeçalho + circuitos + total + desequilíbrio
        assert sum(1 for o in ops if o.entidade.tipo == "LINE") == (n_linhas + 1) + (12 + 1)
        assert r["caixa"].y1 > 10 * escala > r["caixa"].y0
        assert all(o.entidade.camada == "ELE-QUADRO-CARGAS" for o in ops)


# ---------------------------------------------------------------- ferramentas da IA


@pytest.fixture
def carregador_mao():
    servico.definir_carregador(lambda pid, versao: servico.DadosDesenho(planta_mao(), "m", None, 1))
    yield
    servico.definir_carregador(None)


def _ctx():
    from cad_ia.ferramentas_cad.registro import Contexto

    rasc = Proposta(id="p1", projeto_id="abc123def456", versao_base=1, criada_em=datetime.now(timezone.utc))
    return Contexto(projeto_id="abc123def456", versao_base=1, rascunho=rasc)


def test_ferramentas_registradas(carregador_mao, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    from cad_ia.eletrica import ferramentas  # noqa: F401
    from cad_ia.ferramentas_cad.registro import REGISTRO, ErroFerramenta

    nomes = {"classificar_simbolos", "quantitativo", "quadro_de_cargas", "verificar_nbr5410",
             "calcular_queda_tensao", "dimensionar_condutor", "ocupacao_eletroduto", "numerar_circuitos",
             "inserir_quadro_de_cargas"}
    assert nomes <= set(REGISTRO)
    assert all(REGISTRO[n].grupo == "eletrica" for n in nomes)
    assert REGISTRO["numerar_circuitos"].edita and REGISTRO["inserir_quadro_de_cargas"].edita
    for n in nomes:
        REGISTRO[n].schema()

    ctx = _ctx()
    r = REGISTRO["classificar_simbolos"].chamar(ctx, {})
    assert r["resumo"]["por_categoria"]["tomada_tug"] == 5
    r = REGISTRO["quadro_de_cargas"].chamar(ctx, {})
    assert r["quadros"][0]["circuitos"][0][0] == "1"
    r = REGISTRO["verificar_nbr5410"].chamar(ctx, {})
    assert "resumo" in r
    r = REGISTRO["calcular_queda_tensao"].chamar(ctx, {"corrente_a": 10, "tensao_v": 127, "comprimento_m": 30, "secao_mm2": 2.5})
    assert r["queda_pct"] == pytest.approx(4.511, abs=1e-3)
    r = REGISTRO["dimensionar_condutor"].chamar(ctx, {"potencia_va": 2200, "tensao_v": 127})
    assert (r["disjuntor_a"], r["secao_mm2"]) == (20, 2.5)
    with pytest.raises(ErroFerramenta):
        REGISTRO["calcular_queda_tensao"].chamar(ctx, {"corrente_a": 10, "tensao_v": 127, "comprimento_m": 30, "secao_mm2": 3})
    r = REGISTRO["ocupacao_eletroduto"].chamar(ctx, {"condutores": [{"secao_mm2": 2.5, "quantidade": 3}], "dn": 20})
    assert r["status"] == "ok"

    assert ctx.rascunho.operacoes == []
    r = REGISTRO["numerar_circuitos"].chamar(ctx, {"renumerar": {"4": "10"}})
    assert r["operacoes_adicionadas"] == 2 and len(ctx.rascunho.operacoes) == 2
    r = REGISTRO["inserir_quadro_de_cargas"].chamar(ctx, {"ponto": [30, 30]})
    assert len(ctx.rascunho.operacoes) == 2 + r["operacoes_adicionadas"]
    assert r["altura_texto"] == pytest.approx(0.125)
    with pytest.raises(ErroFerramenta):
        REGISTRO["numerar_circuitos"].chamar(ctx, {})


# ---------------------------------------------------------------- API


@pytest.fixture
def cliente(carregador_mao, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from cad_ia.eletrica.api import router

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_api_eletrica(cliente):
    pid = "abc123def456"
    r = cliente.get("/api/eletrica/catalogo")
    assert r.status_code == 200 and r.json()["categorias"]
    cat = r.json()
    assert cliente.put("/api/eletrica/catalogo", json=cat).status_code == 200
    ruim = dict(cat, categorias=[dict(cat["categorias"][0], regex_bloco=["(abc"])])
    assert cliente.put("/api/eletrica/catalogo", json=ruim).status_code == 400

    r = cliente.get(f"/api/projetos/{pid}/eletrica/simbolos")
    assert r.status_code == 200 and r.json()["nao_classificados"][0]["bloco"] == "PORTA"
    r = cliente.put(f"/api/projetos/{pid}/eletrica/simbolos", json={"blocos": {"PORTA": None}})
    assert r.status_code == 200 and r.json()["nao_classificados"] == []
    assert r.json()["nao_eletricos"][0]["bloco"] == "PORTA"
    assert cliente.put(f"/api/projetos/{pid}/eletrica/simbolos", json={"xpto": 1}).status_code == 400

    r = cliente.get(f"/api/projetos/{pid}/eletrica/quantitativo")
    assert r.status_code == 200 and r.json()["eletroduto_total_m"] == pytest.approx(8.0)
    r = cliente.get(f"/api/projetos/{pid}/eletrica/quantitativo?formato=csv&fiacao=true")
    assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf") and "text/csv" in r.headers["content-type"]
    r = cliente.get(f"/api/projetos/{pid}/eletrica/quadro-cargas")
    assert r.status_code == 200 and r.json()["quadros"][0]["quadro"] == "QD1"
    assert cliente.get(f"/api/projetos/{pid}/eletrica/quadro-cargas?formato=csv").status_code == 200
    r = cliente.get(f"/api/projetos/{pid}/eletrica/verificacoes")
    assert r.status_code == 200 and set(r.json()["resumo"]) == {"ok", "alerta", "erro"}

    r = cliente.post("/api/eletrica/calcular/queda-tensao",
                     json={"corrente_a": 10, "tensao_v": 127, "comprimento_m": 30, "secao_mm2": 2.5})
    assert r.status_code == 200 and r.json()["queda_pct"] == pytest.approx(4.511, abs=1e-3)
    r = cliente.post("/api/eletrica/calcular/secao", json={"corrente_a": 17.32, "tipo_circuito": "tug"})
    assert r.status_code == 200 and r.json()["secao_mm2"] == 2.5
    r = cliente.post("/api/eletrica/calcular/ocupacao-eletroduto", json={"condutores": [{"secao_mm2": 2.5, "quantidade": 3}]})
    assert r.status_code == 200 and r.json()["dn_minimo_sugerido"]
    assert cliente.post("/api/eletrica/calcular/secao", json={"corrente_a": 10, "metodo": "Z"}).status_code == 422
    assert cliente.post("/api/eletrica/calcular/queda-tensao",
                        json={"corrente_a": 10, "tensao_v": 127, "comprimento_m": 3, "secao_mm2": 7}).status_code == 400


def test_api_projeto_inexistente(tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from cad_ia.eletrica.api import router

    servico.definir_carregador(None)
    app = FastAPI()
    app.include_router(router)
    r = TestClient(app).get("/api/projetos/000000000000/eletrica/quadro-cargas")
    assert r.status_code == 404


# ---------------------------------------------------------------- integração com o núcleo e a amostra


def _entidades_do_dxf(caminho: Path):
    documento = pytest.importorskip("cad_ia.documento")
    d = documento.Documento(documento.ler_dxf(caminho))
    return servico._todas_entidades(d), d.unidades(), d.extensao()


@pytest.mark.skipif(not AMOSTRA.exists(), reason="amostra sintética ainda não gerada")
def test_amostra_sintetica():
    ents, unidades, ext = _entidades_do_dxf(AMOSTRA)
    a = analisar(ents, catalogo_padrao(), None, unidades, ext)
    assert a.unidade == "m" and not a.avisos
    res = a.classificacao.resumo()["por_categoria"]
    assert res["tomada_tug"] == 18 and res["ponto_luz_teto"] == 8 and res["interruptor_simples"] == 7
    assert res["tomada_tue"] == 3 and res["quadro"] == 1
    assert a.classificacao.ignorados == 5  # legenda
    qc = quadro_de_cargas(a)
    q = qc["quadros"][0]
    assert q["quadro"] == "QDC" and q["fases_disponiveis"] == ["A", "B"]
    c = {x["circuito"]: x for x in q["circuitos"]}
    assert list(c) == [str(i) for i in range(1, 10)]
    assert (c["7"]["tensao_v"], c["7"]["disjuntor_a"], c["7"]["secao_mm2"]) == (220, 25, 4)
    assert c["4"]["potencia_va"] == 1900 and c["1"]["secao_mm2"] == 1.5
    assert qc["sem_circuito"]["quantidade"] == 0
    qt = quantitativo(a)
    bitolas = {d["bitola"] for d in qt["eletrodutos"]}
    assert {"20 mm", "25 mm"} <= bitolas and qt["eletroduto_total_m"] > 30
    v = verificar(a)
    assert v["resumo"]["erro"] == 0


def test_integracao_com_o_nucleo(projeto):
    """Projeto importado pelo núcleo (fixture do conftest): análise pelo caminho real."""
    servico.definir_carregador(None)
    analise, ajustes, catalogo, dados = servico.contexto_projeto(projeto.id)
    assert dados.entidades and analise.unidade == "m"
    res = analise.classificacao.resumo()["por_categoria"]
    assert res["tomada_tug"] == 8 and res["ponto_luz_teto"] == 4 and res["quadro"] == 1
    qc = quadro_de_cargas(analise, ajustes)
    assert qc["quadros"] and qc["quadros"][0]["quadro"] == "QDL-01"
