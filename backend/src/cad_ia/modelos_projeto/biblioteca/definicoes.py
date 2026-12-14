"""Definição (em código) da biblioteca padrão de modelos do programa.

Tudo aqui foi desenhado do zero com primitivas simples: nenhuma geometria, desenho ou texto de norma
(ABNT/IEC) nem de biblioteca de terceiros foi copiado. A simbologia segue a "convenção usual de mercado"
em projetos elétricos prediais brasileiros; NÃO é certificação de conformidade com norma. Confira com o
padrão exigido pelo cliente/concessionária.

Geometria dos símbolos em unidade "1 = tamanho nominal": a maior dimensão da caixa fica perto de 1 e a
origem (0, 0) é o centro do símbolo. Inserido com escala = tamanho_mm x fator do desenho. Fica de pé com
a "parede" embaixo (y negativo): gire o bloco para encostar em outra parede.

`gerar_biblioteca.py` transforma `ITENS`/`TIPOS_LINHA` em `biblioteca.json` + `biblioteca.dxf` (determinístico).
"""

from __future__ import annotations

import math

# ---------------------------------------------------------------- primitivas (formato JSON)


def L(x0, y0, x1, y1):
    return {"t": "linha", "p": [[x0, y0], [x1, y1]]}


def C(x, y, r):
    return {"t": "circulo", "c": [x, y], "r": r}


def A(x, y, r, a0, a1):
    """Arco anti-horário de a0 a a1 (graus)."""
    return {"t": "arco", "c": [x, y], "r": r, "a0": a0, "a1": a1}


def P(pts, fechada=True):
    return {"t": "poli", "p": [list(p) for p in pts], "fechada": fechada}


def S(*pts):
    """Sólido preenchido (3 ou 4 pontos, em ordem de contorno)."""
    return {"t": "solido", "p": [list(p) for p in pts]}


def D(x, y, r):
    """Disco cheio."""
    return {"t": "disco", "c": [x, y], "r": r}


def T(texto, x, y, h):
    """Texto centrado em (x, y)."""
    return {"t": "texto", "s": texto, "p": [x, y], "h": h}


def RET(x0, y0, x1, y1):
    return P([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def RET_CHEIO(x0, y0, x1, y1):
    return S((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def _pol(cx, cy, r, ang):
    a = math.radians(ang)
    return (round(cx + r * math.cos(a), 4), round(cy + r * math.sin(a), 4))


# ---------------------------------------------------------------- atributos e portas padrão


def _at(tag, padrao, formato, pos, visivel=False, constante=False, unidade=None, prompt="", alinhar="esq"):
    return {"tag": tag, "padrao": padrao, "formato": formato, "unidade": unidade, "constante": constante,
            "pos": list(pos), "altura": 0.3, "visivel": visivel, "prompt": prompt or tag, "alinhar": alinhar}


def circuito(pos=(0.65, 0.0)):
    return _at("CIRCUITO", "", "circuito", pos, visivel=True, prompt="Circuito (ex.: 1, C1)")


def potencia(valor="100VA", unidade="VA", constante=True, pos=(0.65, -0.35)):
    return _at("POTENCIA", valor, "numero_unidade", pos, constante=constante, unidade=unidade,
               prompt="Potência (ex.: 100VA)")


def altura(valor):
    return _at("ALTURA", valor, "texto", (0.65, -0.7), constante=True, prompt="Altura de instalação")


def comando(pos=(0.65, 0.35)):
    return _at("COMANDO", "a", "letra", pos, visivel=True, prompt="Letra do comando (a, b, c...)")


def nome(valor, pos=(0.0, -0.55)):
    return _at("NOME", valor, "texto", pos, visivel=True, prompt="Identificação", alinhar="centro")


def porta(pid, x, y, direcao, descricao):
    """Ponto de ligação: onde o eletroduto encosta; `direcao` = graus, apontando para fora do símbolo."""
    return {"id": pid, "p": [x, y], "direcao": direcao, "descricao": descricao}


# ---------------------------------------------------------------- símbolos


def _simbolo(id_, tipo, nome_, descricao, bloco, mm, camada, cor, prim, atributos, portas):
    return {"id": id_, "classe": "simbolo", "tipo": tipo, "nome": nome_, "descricao": descricao,
            "bloco": f"CADIA_{bloco}", "tamanho_mm": mm, "camada": camada, "cor": cor,
            "primitivas": prim, "atributos": atributos, "portas": portas}


def _tomada(id_, nome_, desc, haste, alt, cheio=False, tipo="tomada_tug"):
    if haste == "baixa":
        v = [(-0.4, -0.3), (0.4, -0.3), (0.0, 0.393)]
        hst = L(0, -0.3, 0, -0.5)
        pt = (0.0, -0.5, 270)
    elif haste == "media":
        v = [(-0.4, -0.35), (0.4, -0.35), (0.0, 0.343)]
        hst = L(0.2, -0.0035, 0.5, -0.0035)
        pt = (0.5, -0.0035, 0)
    else:
        v = [(-0.4, -0.5), (0.4, -0.5), (0.0, 0.193)]
        hst = L(0, 0.193, 0, 0.5)
        pt = (0.0, 0.5, 90)
    prim = [S(*v) if cheio else P(v), hst]
    ats = [circuito(), potencia("600W" if cheio else "100VA", "W" if cheio else "VA", constante=not cheio)]
    ats.append(altura(alt))
    bloco = id_.upper()
    return _simbolo(id_, tipo, nome_, desc, bloco, 5.0, "ELE-TOMADAS", 3, prim, ats,
                    [porta("ligacao", pt[0], pt[1], pt[2], "ponto onde o eletroduto encosta")])


def _interruptor(id_, nome_, desc, hastes, rotulo, marcas=0):
    cx, cy = -0.1, -0.15
    prim = [D(cx, cy, 0.14)]
    for ang in hastes:
        a = math.radians(ang)
        p0 = (round(cx + 0.14 * math.cos(a), 4), round(cy + 0.14 * math.sin(a), 4))
        p1 = (round(cx + 0.55 * math.cos(a), 4), round(cy + 0.55 * math.sin(a), 4))
        prim.append(L(*p0, *p1))
        for k in range(marcas):  # marcas transversais na ponta (paralelo = 1, intermediário = 2)
            f = 0.55 - 0.13 * k
            q = (cx + f * math.cos(a), cy + f * math.sin(a))
            n = (-math.sin(a) * 0.17, math.cos(a) * 0.17)
            prim.append(L(round(q[0] - n[0], 4), round(q[1] - n[1], 4), round(q[0] + n[0], 4), round(q[1] + n[1], 4)))
    prim.append(T(rotulo, -0.32, 0.3, 0.3))
    ats = [comando((0.7, 0.3)), circuito((0.7, -0.05)), altura("1,10m")]
    return _simbolo(id_, "interruptor_" + ("simples" if id_.startswith("interruptor_s") or "duplo" in id_ or "triplo" in id_
                                           else "paralelo" if "paralelo" in id_ else "intermediario"),
                    nome_, desc, id_.upper(), 5.0, "ELE-INTERRUPTORES", 4, prim, ats,
                    [porta("ligacao", cx, cy, 270, "ponto onde o eletroduto encosta")])


def _simbolos() -> list[dict]:
    s: list[dict] = []
    s.append(_tomada("tomada_baixa", "Tomada baixa (TUG)",
                     "Tomada de uso geral a baixa altura (cerca de 0,30 m do piso): quartos, salas, circulação.",
                     "baixa", "0,30m"))
    s.append(_tomada("tomada_media", "Tomada média (TUG)",
                     "Tomada de uso geral a altura média (cerca de 1,10 m): bancadas, cozinha, lavanderia.",
                     "media", "1,10m"))
    s.append(_tomada("tomada_alta", "Tomada alta (TUG)",
                     "Tomada de uso geral alta (cerca de 2,00 m): ar-condicionado, TV no suporte, exaustor.",
                     "alta", "2,00m"))
    s.append(_tomada("tomada_tue", "Tomada de uso específico (TUE)",
                     "Tomada dedicada a um equipamento (chuveiro, forno, ar-condicionado): triângulo cheio.",
                     "baixa", "conforme equipamento", cheio=True, tipo="tomada_tue"))

    s.append(_interruptor("interruptor_simples", "Interruptor simples",
                          "Interruptor de uma seção (um ponto de luz ou grupo comandado por uma tecla).", [45], "S"))
    s.append(_interruptor("interruptor_duplo", "Interruptor duplo",
                          "Interruptor de duas seções (duas teclas, dois comandos independentes).", [25, 65], "S"))
    s.append(_interruptor("interruptor_triplo", "Interruptor triplo",
                          "Interruptor de três seções (três teclas, três comandos independentes).", [15, 50, 85], "S"))
    s.append(_interruptor("interruptor_paralelo", "Interruptor paralelo (three-way)",
                          "Interruptor paralelo: comanda o mesmo ponto de luz de dois lugares (um em cada ponta da escada ou corredor).",
                          [45], "S3", marcas=1))
    s.append(_interruptor("interruptor_intermediario", "Interruptor intermediário (four-way)",
                          "Interruptor intermediário: fica entre dois paralelos para comandar o mesmo ponto de luz de três ou mais lugares.",
                          [45], "S4", marcas=2))

    s.append(_simbolo("luz_teto", "ponto_luz_teto", "Ponto de luz no teto",
                      "Ponto de luz embutido ou aparente no teto/laje (círculo com cruz).", "LUZ_TETO", 6.0,
                      "ELE-ILUMINACAO", 30,
                      [C(0, 0, 0.45), L(-0.318, -0.318, 0.318, 0.318), L(-0.318, 0.318, 0.318, -0.318)],
                      [circuito((0.65, -0.1)), potencia("100VA", "VA"), comando((0.65, 0.3))],
                      [porta("ligacao", 0.0, 0.0, 0, "centro do ponto de luz")]))
    s.append(_simbolo("luz_parede", "ponto_luz_arandela", "Ponto de luz na parede (arandela)",
                      "Arandela ou ponto de luz fixado na parede (círculo com travessão e a linha da parede).",
                      "LUZ_PAREDE", 5.0, "ELE-ILUMINACAO", 30,
                      [C(0, 0.1, 0.3), L(-0.3, 0.1, 0.3, 0.1), L(0, -0.2, 0, -0.4), L(-0.45, -0.4, 0.45, -0.4)],
                      [circuito((0.65, 0.1)), potencia("60VA", "VA"), comando((0.65, 0.5)), altura("2,20m")],
                      [porta("ligacao", 0.0, -0.4, 270, "junto à parede")]))
    s.append(_simbolo("luminaria_fluorescente", "ponto_luz_teto", "Luminária fluorescente linear",
                      "Luminária linear com lâmpada(s) tubular(es) fluorescente(s): retângulo com o eixo da lâmpada.",
                      "LUMINARIA_FLUORESCENTE", 10.0, "ELE-ILUMINACAO", 30,
                      [RET(-0.5, -0.12, 0.5, 0.12), L(-0.42, 0, 0.42, 0)],
                      [circuito((0.0, -0.4)), potencia("40VA", "VA", pos=(0.0, -0.75)), comando((0.0, 0.4))],
                      [porta("centro", 0.0, 0.0, 0, "centro da luminária"),
                       porta("ponta_esq", -0.5, 0.0, 180, "ponta esquerda"),
                       porta("ponta_dir", 0.5, 0.0, 0, "ponta direita")]))
    s.append(_simbolo("luminaria_led", "ponto_luz_teto", "Luminária LED linear",
                      "Luminária linear de LED (retângulo com a sigla LED).", "LUMINARIA_LED", 10.0,
                      "ELE-ILUMINACAO", 30, [RET(-0.5, -0.17, 0.5, 0.17), T("LED", 0, 0, 0.2)],
                      [circuito((0.0, -0.45)), potencia("30VA", "VA", pos=(0.0, -0.8)), comando((0.0, 0.45))],
                      [porta("centro", 0.0, 0.0, 0, "centro da luminária"),
                       porta("ponta_esq", -0.5, 0.0, 180, "ponta esquerda"),
                       porta("ponta_dir", 0.5, 0.0, 0, "ponta direita")]))

    s.append(_simbolo("quadro_distribuicao", "quadro", "Quadro de distribuição",
                      "Quadro de distribuição de circuitos (retângulo cheio).", "QUADRO_DISTRIBUICAO", 8.0,
                      "ELE-QUADROS", 1, [RET_CHEIO(-0.5, -0.3, 0.5, 0.3)],
                      [nome("QD1", (0.0, -0.55))],
                      [porta("alimentacao", 0.0, 0.3, 90, "lado de cima"), porta("saida", 0.0, -0.3, 270, "lado de baixo")]))
    s.append(_simbolo("quadro_medicao", "medicao", "Quadro de medição",
                      "Caixa/quadro de medição (retângulo com a letra M).", "QUADRO_MEDICAO", 8.0,
                      "ELE-QUADROS", 1, [RET(-0.5, -0.3, 0.5, 0.3), T("M", 0, 0, 0.45)],
                      [nome("QM", (0.0, -0.55))],
                      [porta("alimentacao", 0.0, 0.3, 90, "lado de cima"), porta("saida", 0.0, -0.3, 270, "lado de baixo")]))
    s.append(_simbolo("caixa_passagem_parede", "caixa_passagem", "Caixa de passagem na parede",
                      "Caixa de passagem/derivação embutida na parede (quadrado com uma diagonal).",
                      "CAIXA_PASSAGEM_PAREDE", 5.0, "ELE-CAIXAS", 5,
                      [RET(-0.45, -0.45, 0.45, 0.45), L(-0.45, -0.45, 0.45, 0.45)],
                      [altura("0,30m")], [porta("ligacao", 0.0, 0.0, 0, "centro da caixa")]))
    s.append(_simbolo("caixa_passagem_piso", "caixa_passagem", "Caixa de passagem no piso",
                      "Caixa de passagem embutida no piso ou na laje (quadrado com as duas diagonais).",
                      "CAIXA_PASSAGEM_PISO", 5.0, "ELE-CAIXAS", 5,
                      [RET(-0.45, -0.45, 0.45, 0.45), L(-0.45, -0.45, 0.45, 0.45), L(-0.45, 0.45, 0.45, -0.45)],
                      [altura("piso")], [porta("ligacao", 0.0, 0.0, 0, "centro da caixa")]))

    s.append(_simbolo("eletroduto_sobe", "eletroduto_vertical", "Eletroduto que sobe",
                      "Eletroduto que sobe (sai do plano da planta para cima): círculo com triângulo cheio apontando para cima.",
                      "ELETRODUTO_SOBE", 4.0, "ELE-ELETRODUTOS", 6,
                      [C(0, 0, 0.45), S(*[(-0.22, -0.18), (0.22, -0.18), (0.0, 0.26)])], [],
                      [porta("ligacao", 0.0, 0.0, 0, "eixo do eletroduto")]))
    s.append(_simbolo("eletroduto_desce", "eletroduto_vertical", "Eletroduto que desce",
                      "Eletroduto que desce (sai do plano da planta para baixo): círculo com triângulo cheio apontando para baixo.",
                      "ELETRODUTO_DESCE", 4.0, "ELE-ELETRODUTOS", 6,
                      [C(0, 0, 0.45), S(*[(-0.22, 0.18), (0.22, 0.18), (0.0, -0.26)])], [],
                      [porta("ligacao", 0.0, 0.0, 0, "eixo do eletroduto")]))
    s.append(_simbolo("eletroduto_passa", "eletroduto_vertical", "Eletroduto que passa",
                      "Eletroduto que atravessa o plano (sobe e desce no mesmo ponto): círculo com disco no centro.",
                      "ELETRODUTO_PASSA", 4.0, "ELE-ELETRODUTOS", 6, [C(0, 0, 0.45), D(0, 0, 0.17)], [],
                      [porta("ligacao", 0.0, 0.0, 0, "eixo do eletroduto")]))

    s.append(_simbolo("campainha", "campainha", "Campainha",
                      "Campainha ou cigarra (círculo com um sino).", "CAMPAINHA", 5.0, "ELE-CAMPAINHA", 40,
                      [C(0, 0, 0.45), A(0, -0.08, 0.22, 0, 180), L(-0.22, -0.08, 0.22, -0.08), D(0, -0.18, 0.05)],
                      [circuito((0.65, 0.0)), altura("2,20m")],
                      [porta("ligacao", 0.0, -0.45, 270, "junto à parede")]))
    s.append(_simbolo("botao_campainha", "campainha", "Botão de campainha",
                      "Botão (pulsador) de campainha: círculo com a letra B.", "BOTAO_CAMPAINHA", 4.0,
                      "ELE-CAMPAINHA", 40, [C(0, 0, 0.4), T("B", 0, 0, 0.45)],
                      [altura("1,10m")], [porta("ligacao", 0.0, -0.4, 270, "junto à parede")]))

    def losango(id_, nome_, desc, rot, bloco, tipo, camada):
        return _simbolo(id_, tipo, nome_, desc, bloco, 5.0, camada, 140,
                        [P([(0, 0.5), (0.5, 0), (0, -0.5), (-0.5, 0)]),
                         T(rot, 0, 0, 0.3 if len(rot) > 1 else 0.38)],
                        [altura("0,30m")], [porta("ligacao", 0.0, -0.5, 270, "ponta de baixo")])

    s.append(losango("telefone", "Ponto de telefone", "Ponto de telefone (losango com T).", "T",
                     "TELEFONE", "telefone_dados", "ELE-TELECOM"))
    s.append(losango("dados", "Ponto de dados (rede)", "Ponto de dados/rede lógica (losango com D).", "D",
                     "DADOS", "telefone_dados", "ELE-TELECOM"))
    s.append(losango("tv", "Ponto de TV", "Ponto de TV/antena (losango com TV).", "TV", "TV", "tv_antena", "ELE-TELECOM"))

    ang = [-35, 35]
    s.append(_simbolo("sensor_presenca", "sensor", "Sensor de presença",
                      "Sensor de presença (círculo com ondas de detecção).", "SENSOR_PRESENCA", 5.0,
                      "ELE-SENSOR", 50,
                      [C(-0.15, 0, 0.28), D(-0.15, 0, 0.07), A(-0.15, 0, 0.42, *ang), A(-0.15, 0, 0.56, *ang)],
                      [circuito((0.0, -0.55))],
                      [porta("ligacao", -0.43, 0.0, 180, "lado oposto às ondas")]))
    s.append(_simbolo("motor", "equipamento", "Motor",
                      "Motor elétrico (círculo com a letra M).", "MOTOR", 8.0, "ELE-FORCA", 1,
                      [C(0, 0, 0.5), T("M", 0, 0, 0.55)],
                      [circuito((0.7, 0.0)), potencia("1CV", "CV", constante=False, pos=(0.7, -0.35))],
                      [porta("ligacao", 0.0, -0.5, 270, "borda de baixo")]))
    s.append(_simbolo("aterramento", "outro", "Aterramento",
                      "Ponto de aterramento (haste e três traços decrescentes).", "ATERRAMENTO", 5.0,
                      "ELE-ATERRAMENTO", 3,
                      [L(0, 0.5, 0, 0.15), L(-0.4, 0.15, 0.4, 0.15), L(-0.27, 0, 0.27, 0), L(-0.13, -0.15, 0.13, -0.15)],
                      [], [porta("ligacao", 0.0, 0.5, 90, "topo da haste")]))
    return s


# ---------------------------------------------------------------- tipos de linha e percursos

# padrão em mm de papel (multiplica pelo fator do desenho): positivo = traço, negativo = vão, 0 = ponto
TIPOS_LINHA = {
    "Continuous": {"descricao": "Contínua", "padrao_mm": []},
    "CADIA_TRACEJADA": {"descricao": "Tracejada", "padrao_mm": [3.0, -1.5]},
    "CADIA_TRACO_PONTO": {"descricao": "Traço e ponto", "padrao_mm": [4.0, -1.0, 0.0, -1.0]},
}


def _linha_perfil(fator, camada, cor, tipo_linha="Continuous"):
    return {"fator": fator, "camada": camada, "cor": cor, "tipo_linha": tipo_linha}


def _variantes(prefixo, larguras):
    return {f"{prefixo} {w}": float(w) for w in larguras}


def _percurso(id_, tipo, nome_, descricao, perfil, largura_mm, variantes, tampa, anotacao):
    return {"id": id_, "classe": "percurso", "tipo": tipo, "nome": nome_, "descricao": descricao,
            "perfil": perfil, "largura_mm": largura_mm, "variantes_mm": variantes, "tampa": tampa,
            "cantos": "vivo", "anotacao": anotacao}


def _percursos() -> list[dict]:
    ap = {"formato": "bitola", "exemplo": "Ø20", "posicao": "meio"}
    return [
        _percurso("eletroduto_laje", "eletroduto", "Eletroduto embutido na laje/teto",
                  "Eletroduto embutido na laje ou no forro (linha contínua). Use para os circuitos que correm pelo teto.",
                  [_linha_perfil(0.0, "ELE-ELETRODUTO-TETO", 6)], 0.0, {}, "aberta", ap),
        _percurso("eletroduto_parede", "eletroduto", "Eletroduto embutido na parede",
                  "Eletroduto embutido na parede ou aparente em parede (linha traço e ponto).",
                  [_linha_perfil(0.0, "ELE-ELETRODUTO-PAREDE", 6, "CADIA_TRACO_PONTO")], 0.0, {}, "aberta", ap),
        _percurso("eletroduto_piso", "eletroduto", "Eletroduto embutido no piso",
                  "Eletroduto embutido no piso ou contrapiso (linha tracejada).",
                  [_linha_perfil(0.0, "ELE-ELETRODUTO-PISO", 6, "CADIA_TRACEJADA")], 0.0, {}, "aberta", ap),
        _percurso("eletrocalha", "eletrocalha", "Eletrocalha",
                  "Eletrocalha lisa fechada com tampa: duas bordas contínuas e tampa reta nas pontas. Escolha a largura pela variante.",
                  [_linha_perfil(1.0, "ELE-ELETROCALHA", 4), _linha_perfil(-1.0, "ELE-ELETROCALHA", 4)],
                  100.0, _variantes("Eletrocalha", (50, 100, 150, 200, 300)), "reta",
                  {"formato": "texto", "exemplo": "100x50", "posicao": "meio"}),
        _percurso("perfilado", "perfilado", "Perfilado",
                  "Perfilado (canal perfurado) aberto: duas bordas tracejadas. Escolha a largura pela variante.",
                  [_linha_perfil(1.0, "ELE-PERFILADO", 4, "CADIA_TRACEJADA"),
                   _linha_perfil(-1.0, "ELE-PERFILADO", 4, "CADIA_TRACEJADA")],
                  50.0, _variantes("Perfilado", (50, 100, 150)), "aberta",
                  {"formato": "texto", "exemplo": "38x38", "posicao": "meio"}),
        _percurso("leito", "leito", "Leito para cabos",
                  "Leito (escada) para cabos: duas bordas contínuas e o eixo tracejado. Escolha a largura pela variante.",
                  [_linha_perfil(1.0, "ELE-LEITO", 4), _linha_perfil(-1.0, "ELE-LEITO", 4),
                   _linha_perfil(0.0, "ELE-LEITO", 4, "CADIA_TRACEJADA")],
                  200.0, _variantes("Leito", (50, 100, 150, 200, 300)), "aberta",
                  {"formato": "texto", "exemplo": "300x100", "posicao": "meio"}),
        _percurso("fiacao", "fiacao", "Fiação (condutores)",
                  "Trecho de fiação/condutores, com a anotação da seção (por exemplo #2,5).",
                  [_linha_perfil(0.0, "ELE-FIACAO", 3)], 0.0, {}, "aberta",
                  {"formato": "secao", "exemplo": "#2,5", "posicao": "meio"}),
    ]


def itens() -> list[dict]:
    return [*_simbolos(), *_percursos()]
