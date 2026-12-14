"""Nível 0 (sem IA): gramática de comandos de `ia/comandos.py`. Muitos casos NEGATIVOS: frase parecida que
NÃO pode disparar (qualificador, tipo que a seleção não confirma, unidade ausente, camada inexistente...)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cad_ia.ia.comandos import Ambiente, Descricao, e_comando_apagar, normalizar, reconhecer
from cad_ia.modelos import Marcacao

RET = Marcacao(id="m1", tipo="retangulo", pontos=[(0, 0), (1, 1)])
CIRC = Marcacao(id="m2", tipo="circulo", pontos=[(2, 2), (2.2, 2)])
SETA = Marcacao(id="m3", tipo="seta", pontos=[(1.0, 2.0), (4.0, 3.5)])


def pre(*marcas, n=2):
    return [SimpleNamespace(indice=i, sid=f"S{i}", handles=[f"H{i}{k}" for k in range(n)], tipo=m.tipo)
            for i, m in enumerate(marcas, 1)]


DESC = {
    "H10": Descricao("INSERT", "TUG", "ELE-TOMADA", {"CIRCUITO": "3", "POTENCIA": "100VA"}),
    "H11": Descricao("INSERT", "TUE", "ELE-TUE", {"CIRCUITO": "7"}),
    "H20": Descricao("INSERT", "PONTO_LUZ", "ELE-ILUM", {"CIRCUITO": "1"}),
    "H21": Descricao("TEXT", None, "ARQ-TEXTO", {}),
    "H30": Descricao("INSERT", "TUG", "ELE-TOMADA", {"CIRCUITO": "3"}),
    "H31": Descricao("INSERT", "TUG", "ELE-TOMADA", {}),
}


def ambiente(fator=1.0, tag="CIRCUITO", camadas=("ELE-TUE", "ELE-TOMADA", "ARQ-PAREDE")):
    return Ambiente(fator_m=fator, camadas=list(camadas), tag_circuito=tag, descrever=DESC.get)


def cmd(texto, marcas=(RET,), amb=None, n=2, **kw):
    return reconhecer(texto, list(marcas), pre(*marcas, n=n), amb or ambiente(), **kw)


# ---------------------------------------------------------------- apagar (compatível com o atalho antigo)


@pytest.mark.parametrize("texto", ["apague", "Apague isso!", "apagar isso", "delete", "exclua tudo aqui", "remova isto",
                                   "por favor, apague tudo", "apaga esses itens", "Excluir o que está marcado",
                                   "tire isso aqui", "delete this", "pode apagar isso por favor", "APAGA AQUI"])
def test_apagar_reconhece(texto):
    assert e_comando_apagar(texto)
    c = cmd(texto)
    assert c and c.nome == "apagar" and c.programa == 'cad.apagar(cad.sel("S1"))\n'


@pytest.mark.parametrize("texto", ["apague só os textos", "apague tudo menos a parede", "apague a marcação",
                                   "apague e redesenhe", "apague as tomadas", "apague isso e mova aquilo",
                                   "não apague isso", "apague isso?? não, mova", "", "apague a parede", "apague isso?",
                                   "pode apagar?", "apague tudo exceto as tomadas", "apague isso depois", "nao apaga isso",
                                   "apague isso e tambem aquilo", "apaga so isso", "apague 3 itens"])
def test_apagar_rejeita(texto):
    assert not e_comando_apagar(texto)
    assert cmd(texto) is None


def test_apagar_une_varias_marcacoes():
    c = cmd("apague isso", marcas=(RET, CIRC))
    assert c.programa == 'cad.apagar(cad.sel("S1") | cad.sel("S2"))\n' and c.marcas == [1, 2]


# ---------------------------------------------------------------- mover por medida


@pytest.mark.parametrize(
    "texto,dx,dy",
    [
        ("mova isso 30 cm para a direita", 0.3, 0),
        ("Mova 30cm pra direita", 0.3, 0),
        ("move isso 50 cm pra cima", 0, 0.5),
        ("mova isso para a esquerda 1 metro", -1.0, 0),
        ("mova pra baixo 20 cm", 0, -0.2),
        ("empurra esses itens 15cm pra esq", -0.15, 0),
        ("mova isso 1,5 m para a direita por favor", 1.5, 0),
        ("mova tudo 250 mm para cima", 0, 0.25),
        ("desloque o que esta marcado 10 cm pra dir", 0.1, 0),
        ("sobe 20 cm", 0, 0.2),
        ("sobe esses itens 20cm", 0, 0.2),
        ("suba isso 0,5 m", 0, 0.5),
        ("desce isso 10 cm", 0, -0.1),
        ("desca tudo 1m", 0, -1.0),
        ("pf mova isso 3 cm pro alto", 0, 0.03),
        ("mova isso em 30 cm para a direita", 0.3, 0),
    ],
)
def test_mover_por_medida(texto, dx, dy):
    c = cmd(texto)
    assert c is not None and c.nome == "mover", texto
    assert c.programa == f'cad.mover(cad.sel("S1"), dx={float(dx)!r}, dy={float(dy)!r})\n', c.programa


def test_mover_converte_pela_unidade_do_desenho():
    c = cmd("mova isso 30 cm para a direita", amb=ambiente(fator=0.001))  # desenho em mm
    assert c.programa == 'cad.mover(cad.sel("S1"), dx=300.0, dy=0.0)\n'
    c = cmd("mova isso 30 cm para a direita", amb=ambiente(fator=0.01))  # desenho em cm
    assert c.programa == 'cad.mover(cad.sel("S1"), dx=30.0, dy=0.0)\n'
    assert cmd("mova isso 30 cm para a direita", amb=ambiente(fator=None)) is None  # unidade desconhecida


@pytest.mark.parametrize(
    "texto",
    [
        "mova isso 30 para a direita",  # sem unidade
        "mova isso um pouco para a direita",
        "mova isso para a direita",
        "mova isso 30 cm",  # sem direção
        "mova só as tomadas 30 cm para a direita",
        "mova tudo menos a parede 30 cm para a direita",
        "mova isso 30 cm para a direita e gire 90",
        "mova isso 30 cm para a direita e 10 para cima",
        "mova isso 30 cm para a direita ou para a esquerda",
        "mova isso 30 cm para a direita?",
        "não mova isso 30 cm para a direita",
        "mova a parede 30 cm para a direita",
        "mova isso 30 cm para a direita da parede",
        "mova isso 30 cm para a direita depois de apagar",
        "mova isso 0 cm para a direita",
        "mova isso 30 cm na diagonal",
        "mova isso 30 cm para o norte",
        "mova metade 30 cm para a direita",
        "mova isso 30 cm pra direita e cima",
        "sobe",
        "sobe isso",
        "sobe isso um pouco",
        "sobe só os textos 20 cm",
        "desce isso 20 cm para a direita",  # direção que contradiz o verbo
        "mova isso 30 centimos para a direita",
        "mova a tomada mais perto 30 cm para a direita",
        "mova isso 30 cm para a direita ate a parede",
        "mova",  # sem seta e sem medida
    ],
)
def test_mover_rejeita(texto):
    assert cmd(texto) is None, texto


def test_tipo_nomeado_precisa_ser_confirmado_pela_selecao():
    # H10, H11 = TUG, TUE: "tomadas" confere; H20, H21 = luz e texto: não confere
    assert cmd("mova estas tomadas 30 cm para a direita") is not None
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H10", "H21"], tipo="retangulo")]
    assert reconhecer("mova estas tomadas 30 cm para a direita", [RET], p, ambiente()) is None
    assert reconhecer("mova isso 30 cm para a direita", [RET], p, ambiente()) is not None  # "isso" não filtra
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H20", "H20"], tipo="retangulo")]
    assert reconhecer("mova os pontos de luz 30 cm pra cima", [RET], p, ambiente()) is not None
    assert reconhecer("mova os interruptores 30 cm pra cima", [RET], p, ambiente()) is None
    assert reconhecer("mova os textos 30 cm pra cima", [RET], p, ambiente()) is None
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H21"], tipo="retangulo")]
    assert reconhecer("mova o texto 30 cm pra cima", [RET], p, ambiente()) is not None


# ---------------------------------------------------------------- copiar por medida, girar


def test_copiar_por_medida():
    assert cmd("copie este ponto de luz 1 metro para a esquerda", marcas=(CIRC,), n=1) is None  # H10 é TUG
    c = cmd("copie esta tomada 1 metro para a esquerda", marcas=(CIRC,), n=1)
    assert c and c.nome == "copiar" and c.programa == 'cad.copiar(cad.sel("S1"), dx=-1.0, dy=0.0)\n'
    assert cmd("copia isso 50 cm pra cima").programa == 'cad.copiar(cad.sel("S1"), dx=0.0, dy=0.5)\n'
    for ruim in ("copie isso", "copie isso 3 vezes", "copie isso 1 metro", "copie isso 2 vezes 1 m para a direita",
                 "copie só isso 1 m para a direita"):
        assert cmd(ruim) is None, ruim


@pytest.mark.parametrize(
    "texto,ang",
    [("gira 90", 90.0), ("gira 90 graus", 90.0), ("Gire isso 45 graus", 45.0), ("rotacione tudo 180", 180.0),
     ("gira isso 90 graus no sentido horário", -90.0), ("gira 30 graus anti-horário", 30.0),
     ("gira isso em 15,5 graus", 15.5), ("roda isso 90 por favor", 90.0)],
)
def test_girar(texto, ang):
    c = cmd(texto)
    assert c and c.nome == "girar" and c.programa == f'cad.girar(cad.sel("S1"), {ang!r})\n', texto


@pytest.mark.parametrize("texto", ["gira", "gira isso", "gira 90 graus em torno da porta", "gira 0", "gira 400",
                                   "gira so os textos 90", "gira 90 graus e move 1 m para a direita", "gira isso 90 vezes",
                                   "gira a parede 90", "gira ate ficar na vertical", "gira 90 graus?"])
def test_girar_rejeita(texto):
    assert cmd(texto) is None, texto


# ---------------------------------------------------------------- seta


def test_mover_e_copiar_com_seta():
    c = cmd("mova", marcas=(SETA,), n=1)
    assert c and c.nome == "mover_seta"
    assert c.programa == 'cad.mover(cad.sel("S1"), de=[1.0, 2.0], para=[4.0, 3.5])\n'
    for t in ("mova isso para cá", "move isso pra ca", "leve ate onde a seta aponta", "arraste isso até aqui", "Mova!"):
        assert cmd(t, marcas=(SETA,), n=1).nome == "mover_seta", t
    c = cmd("copie isso pra cá", marcas=(SETA,), n=1)
    assert c.nome == "copiar_seta" and c.programa == 'cad.copiar(cad.sel("S1"), dx=3.0, dy=1.5)\n'


@pytest.mark.parametrize("texto", ["mova isso 30 cm para a direita", "mova só a tomada pra cá", "mova isso para cá e gire",
                                   "mova isso pra cá?", "apague isso", "mova isso pra perto da parede", "mova depois do muro",
                                   "mova isso duas vezes", "gira 90"])
def test_seta_rejeita(texto):
    assert cmd(texto, marcas=(SETA,), n=1) is None, texto


def test_seta_com_outra_marcacao_ou_seta_vazia_vai_para_a_ia():
    assert cmd("mova isso pra cá", marcas=(SETA, RET), n=1) is None
    p = [SimpleNamespace(indice=1, sid=None, handles=[], tipo="seta")]
    assert reconhecer("mova", [SETA], p, ambiente()) is None
    zero = Marcacao(id="m", tipo="seta", pontos=[(1, 1), (1, 1)])
    assert reconhecer("mova", [zero], pre(zero), ambiente()) is None
    assert cmd("mova", marcas=(RET,)) is None  # "mova" sozinho sem seta: IA


# ---------------------------------------------------------------- camada


def test_camada():
    c = cmd("passe isso para a camada ELE-TUE")
    assert c and c.nome == "camada" and c.programa == 'cad.propriedades(cad.sel("S1"), camada=\'ELE-TUE\')\n'
    assert cmd("troca pra camada ele-tue pf").nome == "camada"
    assert cmd("muda a camada disso para ARQ-PAREDE").nome == "camada"
    assert cmd("coloca isso na camada arq parede").nome == "camada"


@pytest.mark.parametrize("texto", ["passe isso para a camada INEXISTENTE", "passe isso para a camada", "passe para a camada ELE",
                                   "passe isso pra camada ELE-TUE e apague o resto", "passe so os textos pra camada ELE-TUE",
                                   "passe isso para a camada nova", "passe isso para outra camada", "passe isso para a camada ELE-TUE?",
                                   "crie a camada ELE-TUE", "passe tudo menos a parede para a camada ELE-TUE"])
def test_camada_rejeita(texto):
    assert cmd(texto) is None, texto


def test_camada_ambigua_vai_para_a_ia():
    amb = ambiente(camadas=("ELE-TUE", "ELE_TUE"))
    assert cmd("passe isso para a camada ele tue", amb=amb) is None


# ---------------------------------------------------------------- circuito


def test_circuito():
    c = cmd("muda pro circuito 5", marcas=(RET, ), n=1)  # H10 = TUG com CIRCUITO
    assert c and c.nome == "circuito" and c.programa == 'cad.atributos(cad.sel("S1"), CIRCUITO=\'5\')\n'
    assert cmd("passa essas pro circuito 12", marcas=(RET,), n=1) is None  # "essas" sozinho não é objeto previsto
    assert cmd("passa isso pro circuito 12", marcas=(RET,), n=1).programa.endswith("CIRCUITO='12')\n")
    assert cmd("troca o circuito disso pra 8", marcas=(RET,), n=1).nome == "circuito"
    assert cmd("Troque estas tomadas para o circuito 5", marcas=(RET,), n=1).nome == "circuito"


@pytest.mark.parametrize("texto", ["muda o circuito 5 pro 6", "troca o circuito 5", "muda pro circuito", "muda pro circuito cinco",
                                   "muda so as tomadas pro circuito 5", "muda pro circuito 5 e potencia 200", "muda pro circuito 5?",
                                   "muda pro circuito 5 menos as de baixo", "muda a potencia pra 200VA"])
def test_circuito_rejeita(texto):
    assert cmd(texto, marcas=(RET,), n=1) is None, texto


def test_circuito_exige_atributo_conhecido_e_todos_simbolos_com_ele():
    # sem tag no índice: IA
    assert cmd("muda pro circuito 5", marcas=(RET,), n=1, amb=ambiente(tag=None)) is None
    # H20/H21: texto no meio da seleção: IA
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H20", "H21"], tipo="retangulo")]
    assert reconhecer("muda pro circuito 5", [RET], p, ambiente()) is None
    # H31 é TUG sem o atributo: IA
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H30", "H31"], tipo="retangulo")]
    assert reconhecer("muda pro circuito 5", [RET], p, ambiente()) is None
    # tomadas = TUG+TUE
    p = [SimpleNamespace(indice=1, sid="S1", handles=["H10", "H11"], tipo="retangulo")]
    assert reconhecer("muda estas tomadas pro circuito 5", [RET], p, ambiente()) is not None
    # tag que não é identificador: IA
    assert cmd("muda pro circuito 5", marcas=(RET,), n=1, amb=ambiente(tag="N CIRC")) is None


# ---------------------------------------------------------------- condições gerais


def test_so_marcacoes_de_area_com_selecao():
    texto = Marcacao(id="t", tipo="texto", pontos=[(1, 1)], texto="aqui")
    assert reconhecer("apague isso", [RET, texto], pre(RET, texto), ambiente()) is None
    assert reconhecer("apague isso", [RET], [], ambiente()) is None
    assert reconhecer("apague isso", [], [], ambiente()) is None
    vazia = [SimpleNamespace(indice=1, sid=None, handles=[], tipo="retangulo")]
    assert reconhecer("apague isso", [RET], vazia, ambiente()) is None
    assert cmd("apague isso", ajuste=True) is None  # ajuste de proposta: sempre IA
    assert reconhecer("apague isso", [SETA], pre(SETA), ambiente()) is None  # apagar com seta: IA
    com_texto = Marcacao(id="m", tipo="retangulo", pontos=[(0, 0), (1, 1)], texto="so isto")
    assert reconhecer("apague isso", [com_texto], pre(com_texto), ambiente()) is None


def test_ambiente_so_e_calculado_quando_precisa():
    chamadas = []

    def fabrica():
        chamadas.append(1)
        return ambiente()

    assert reconhecer("apague isso", [RET], pre(RET), fabrica).nome == "apagar"
    assert chamadas == []
    assert reconhecer("mova isso 30 cm para a direita", [RET], pre(RET), fabrica) is not None
    assert chamadas == [1]


def test_normalizar():
    assert normalizar("  Mova ISSO, 1,5 m  p/ a DIREITA!! ") == "mova isso 1.5 m p a direita"
    assert normalizar("Até aqui.") == "ate aqui"
