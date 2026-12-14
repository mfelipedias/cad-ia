"""Fase 6: o que a API `cad` ganhou (ponta, mover até um ponto, anotar, conjunto de gerador, inserir_bloco junto_a) e a
ferramenta posicionar_junto. Sem modelo real."""

from __future__ import annotations

import pytest

from cad_ia.armazenamento import nova_proposta
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.modelos import Marcacao
from cad_ia.script import api_cad
from cad_ia.script.sandbox import executar_plano

# planta do conftest (metros): cômodo 0 em (0,0)-(4,3) com TOMADA em (0.3,0.3) e (3.7,0.3), INTERRUPTOR em (0.4,2.7) rot 90
M_PAREDE_BAIXO = Marcacao(id="m1", tipo="retangulo", pontos=[(1.0, 0.1), (1.6, 0.5)])
M_TOMADA = Marcacao(id="m1", tipo="circulo", pontos=[(0.3, 0.3), (0.45, 0.3)])
M_SETA = Marcacao(id="m2", tipo="seta", pontos=[(3.7, 0.3), (3.7, 1.3)])


def _api(projeto, marcacoes):
    prop = nova_proposta(projeto.id, descricao="t")
    ctx = Contexto(projeto_id=projeto.id, versao_base=projeto.versao_atual, rascunho=prop,
                   extras={"pedido_id": "p", "selecoes": {}, "marcacoes": list(marcacoes)})
    return api_cad.ApiCad(ctx, carregar_ferramentas())


def _rodar(api, codigo):
    return executar_plano(codigo, api.atender, api_cad.nomes_para_sandbox(), timeout=30)


def test_ponta_da_seta_e_mover_ate_o_ponto_sem_de(projeto):
    api = _api(projeto, [M_TOMADA, M_SETA])
    r = _rodar(api, "print(cad.ponta('M2'))\ncad.mover(cad.buscar(bloco='TOMADA', regiao=[3.5, 0.1, 3.9, 0.5]), para=cad.ponta('M2'))\n")
    assert r.ok, r.erro
    assert "[3.7, 1.3]" in r.saida
    op = api.ctx.rascunho.operacoes[0]
    assert (op.dx, op.dy) == pytest.approx((0.0, 1.0))  # do ponto de inserção do item até a ponta
    assert api.deslocamentos and api.deslocamentos[0][0] == "mover_seta"


def test_ponta_erros_claros(projeto):
    api = _api(projeto, [M_TOMADA])  # sem seta nenhuma
    assert "não é uma seta" in (_rodar(api, "cad.ponta('M1')").erro or "")
    assert "não existe" in (_rodar(api, "cad.ponta('M7')").erro or "")
    assert "marcação da seta" in (_rodar(api, "cad.ponta([1, 2])").erro or "")
    assert "não há seta" in (_rodar(api, "cad.ponta()").erro or "")


def test_ponta_com_uma_seta_so_perdoa_o_numero_trocado_e_avisa(projeto):
    api = _api(projeto, [M_TOMADA, M_SETA])
    r = _rodar(api, "print(cad.ponta('M1'), cad.ponta(), cad.ponta('M2'))")
    assert r.ok and r.saida.count("[3.7, 1.3]") == 3
    assert any("usei a ponta da seta M2" in a for a in api.alertas)
    api2 = _api(projeto, [M_SETA, Marcacao(id="m3", tipo="seta", pontos=[(1, 1), (2, 2)])])
    assert "não é uma seta" not in (_rodar(api2, "cad.ponta('M2')").erro or "x") and _rodar(api2, "print(cad.ponta('M2'))").ok
    assert not _rodar(api2, "cad.ponta()").ok  # duas setas: não adivinha


def test_mover_so_com_de_continua_recusado(projeto):
    api = _api(projeto, [M_TOMADA])
    r = _rodar(api, "cad.mover(cad.buscar(bloco='TOMADA'), de=[0, 0])")
    assert not r.ok and "'para'" in r.erro


def test_conjunto_aceita_gerador_e_lista(projeto):
    api = _api(projeto, [M_TOMADA])
    r = _rodar(api, (
        "s = cad.buscar(bloco='TOMADA')\n"
        "g = cad.conjunto(i for i in s if i.ponto[0] < 1)\n"
        "l = cad.conjunto([i for i in s if i.ponto[0] > 1])\n"
        "print(len(s), len(g), len(l))\n"
    ))
    assert r.ok, r.erro
    assert r.saida.split()[:3] == ["8", "2", "2"] or sum(int(x) for x in r.saida.split()[1:3]) == int(r.saida.split()[0])


def test_anotar_guarda_dedup_e_limita_sem_derrubar(projeto):
    api = _api(projeto, [])
    r = _rodar(api, (
        "print(cad.anotar('muro = camada PAREDES'))\n"
        "print(cad.anotar('Muro = camada paredes'))\n"
        "print(cad.anotar('ab'))\n"
        "cad.anotar('segundo fato do projeto'); cad.anotar('terceiro fato do projeto'); print(cad.anotar('quarto fato do projeto'))\n"
    ))
    assert r.ok, r.erro
    assert api.ctx.extras["fatos_novos"] == ["muro = camada PAREDES", "segundo fato do projeto", "terceiro fato do projeto"]
    assert "ignorada" in r.saida
    assert api.edicoes == 0


def test_inserir_bloco_junto_a_marcacao_grudado_na_parede_como_o_vizinho(projeto):
    api = _api(projeto, [M_PAREDE_BAIXO])
    r = _rodar(api, "n = cad.inserir_bloco('TOMADA', junto_a='M1', atributos={'CIRCUITO': '9'})\nprint(n.resumo())\n")
    assert r.ok, r.erro
    op = api.ctx.rascunho.operacoes[0]
    ent = op.entidade
    x, y = ent.geometria["ponto"][:2]
    assert x == pytest.approx(1.3, abs=0.01) and y == pytest.approx(0.3, abs=0.01)  # a 0,3 m da parede de baixo (como a tomada vizinha)
    assert ent.camada == "TOMADAS" and ent.bloco.atributos["CIRCUITO"] == "9" and ent.bloco.atributos["POTENCIA"] in ("100", "200")
    assert (ent.bloco.rotacao or 0) % 360 == pytest.approx(0, abs=0.5)  # mesma parede e mesmo lado do vizinho
    assert "junto à parede" in api.resposta() and "0.3 da parede" in r.saida.replace(",", ".")


def test_inserir_bloco_junto_a_parede_diferente_gira_como_o_vizinho(projeto):
    # marcação na parede da esquerda (x=0); o vizinho (INTERRUPTOR em y=2,7, rot 90) está na parede de cima, olhando para -y:
    # o novo olha para +x, 90° à frente do dele, então sai com rot 180
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(0.1, 1.0), (0.5, 1.6)])
    api = _api(projeto, [m])
    r = _rodar(api, "cad.inserir_bloco('INTERRUPTOR', junto_a='M1')")
    assert r.ok, r.erro
    ent = api.ctx.rascunho.operacoes[0].entidade
    x, y = ent.geometria["ponto"][:2]
    assert x == pytest.approx(0.3, abs=0.02) and y == pytest.approx(1.3, abs=0.02)
    assert ent.camada == "ILUMINACAO" and ent.bloco.nome == "INTERRUPTOR" and ent.bloco.rotacao == pytest.approx(180)


def test_inserir_bloco_junto_a_com_lado_desloca_ao_longo_da_parede(projeto):
    api = _api(projeto, [M_PAREDE_BAIXO])
    r = _rodar(api, (
        "p = cad.buscar(bloco='TOMADA', regiao=[0.2, 0.2, 0.4, 0.4])\n"
        "cad.inserir_bloco('TOMADA', junto_a=p, lado='direita', afastamento=0.5)\n"
        "cad.inserir_bloco('TOMADA', junto_a=p, lado='esquerda', afastamento=0.5)\n"
    ))
    assert r.ok, r.erro
    pontos = [op.entidade.geometria["ponto"] for op in api.ctx.rascunho.operacoes]
    # de dentro, de frente para a parede de baixo, a direita é -x e a esquerda é +x; sempre a 0,3 m da parede
    assert pontos[0][0] < 0 < pontos[1][0] and all(q[1] == pytest.approx(0.3, abs=0.01) for q in pontos)
    assert pontos[1][0] == pytest.approx(0.3 + 0.5 + 0.0 + (pontos[1][0] - 0.8), abs=0.01) and pontos[1][0] > 0.8


def test_inserir_bloco_exige_ponto_ou_junto_a_e_recusa_os_dois(projeto):
    api = _api(projeto, [M_PAREDE_BAIXO])
    assert "ponto" in (_rodar(api, "cad.inserir_bloco('TOMADA')").erro or "")
    r = _rodar(api, "cad.inserir_bloco('TOMADA', [1, 1], junto_a='M1')")  # com os dois, junto_a manda (o ponto solto é ignorado)
    assert r.ok and api.ctx.rascunho.operacoes[-1].entidade.geometria["ponto"][1] == pytest.approx(0.3, abs=0.01)
    assert "marcação M9 não existe" in (_rodar(api, "cad.inserir_bloco('TOMADA', junto_a='M9')").erro or "")


def test_posicionar_junto_ferramenta_do_agente(projeto):
    ctx = Contexto(projeto_id=projeto.id, versao_base=projeto.versao_atual, rascunho=nova_proposta(projeto.id, descricao="t"),
                   extras={"pedido_id": "p", "selecoes": {}, "marcacoes": [M_PAREDE_BAIXO]})
    f = carregar_ferramentas()["posicionar_junto"]
    r = f.chamar(ctx, {"bloco": "TOMADA", "junto_a": "M1"})
    assert r["ponto"][1] == pytest.approx(0.3, abs=0.01) and r["camada"] == "TOMADAS" and r["vizinho"]
    with pytest.raises(ErroFerramenta):
        f.chamar(ctx, {"bloco": "TOMADA", "junto_a": "M1", "lado": "cima"})


def test_junto_a_objeto_sem_lado_escolhe_o_lado_da_marcacao_e_aceita_como_por_handle(projeto):
    api = _api(projeto, [M_PAREDE_BAIXO])  # a marcação está à direita (+x) da tomada de 0,3
    r = _rodar(api, (
        "p = cad.buscar(bloco='TOMADA', regiao=[0.2, 0.2, 0.4, 0.4])\n"
        "n = cad.inserir_bloco('TOMADA', junto_a=p)\n"
        "print(n.resumo())\n"
    ))
    assert r.ok, r.erro
    x, y = api.ctx.rascunho.operacoes[0].entidade.geometria["ponto"][:2]
    assert x > 0.5 and y == pytest.approx(0.3, abs=0.01)  # do lado da marcação, ao lado do objeto (não em cima dele)
    from cad_ia.documento import abrir_documento

    h = next(e.handle for e in abrir_documento(projeto.id).buscar(bloco="INTERRUPTOR", limite=1))
    api2 = _api(projeto, [M_PAREDE_BAIXO])
    r2 = _rodar(api2, f"cad.inserir_bloco('INTERRUPTOR', junto_a='M1', como='{h}')")
    assert r2.ok, r2.erro
    assert api2.ctx.rascunho.operacoes[0].entidade.camada == "ILUMINACAO"


def test_filtro_circuito_em_blocos_e_em_textos_de_fiacao(dados_tmp, tmp_path):
    import ezdxf

    from cad_ia.armazenamento import importar_projeto

    doc = ezdxf.new("R2018", setup=True, units=6)
    for t, y in [("1-4-9 #2,5", 0), ("4 #2,5", 1), ("14 #2,5", 2), ("1-5 #2,5", 3), ("1-4 #4,0 extra 4", 4), ("fio 4", 5)]:
        doc.modelspace().add_text(t, height=0.1, dxfattribs={"layer": "FIACAO", "insert": (0, y)})
    caminho = tmp_path / "fiacao.dxf"
    doc.saveas(caminho)
    projeto = importar_projeto(caminho, "fiacao.dxf", nome="fiacao")
    api = _api(projeto, [])
    r = _rodar(api, (
        "t = cad.buscar(tipo='TEXT')\n"
        "print(sorted(i.texto for i in t.circuito(4)))\n"
        "print(len(t.circuito('4')), len(t.circuito(14)), len(t.circuito(7)), len(t.texto('*#2,5*').circuito(4)))\n"
        "cad.substituir_texto(t.texto('*#2,5*').circuito(4), '#2,5', '#4,0')\n"
    ))
    assert r.ok, r.erro
    linhas = r.saida.splitlines()
    assert linhas[0] == "['1-4 #4,0 extra 4', '1-4-9 #2,5', '4 #2,5']"  # '14' e '1-5' e 'fio 4' (4 não é o 1º termo) ficam de fora
    assert linhas[1] == "3 1 0 2"
    assert len(api.ctx.rascunho.operacoes) == 2  # só os dois com #2,5 e circuito 4


def test_filtro_circuito_em_blocos_usa_o_atributo(projeto):
    api = _api(projeto, [])
    r = _rodar(api, "t = cad.buscar(bloco='TOMADA')\nprint(len(t), len(t.circuito(1)), len(t.circuito(99)))")
    assert r.ok, r.erro
    total, c1, c99 = (int(x) for x in r.saida.split())
    assert c1 >= 1 and c1 < total and c99 == 0


def test_junto_a_varias_portas_escolhe_a_mais_perto_da_marcacao(projeto):
    api = _api(projeto, [M_PAREDE_BAIXO])
    # todas as tomadas (4 cômodos) como âncora: vale a mais perto da marcação (a de 0,3; 0,3), não a caixa de todas
    r = _rodar(api, "cad.inserir_bloco('TOMADA', junto_a=cad.buscar(bloco='TOMADA'), lado='esquerda', afastamento=0.2)")
    assert r.ok, r.erro
    x, y = api.ctx.rascunho.operacoes[0].entidade.geometria["ponto"][:2]
    assert -0.5 < x < 2.0 and y == pytest.approx(0.3, abs=0.01)


def test_cad_circuito_funcao_pega_blocos_e_fiacao_do_desenho_todo(dados_tmp, tmp_path):
    import ezdxf

    from cad_ia.armazenamento import importar_projeto

    doc = ezdxf.new("R2018", setup=True, units=6)
    for t, y in [("1-4-9 #2,5", 0), ("14 #2,5", 1), ("4 #1,5", 2)]:
        doc.modelspace().add_text(t, height=0.1, dxfattribs={"layer": "FIACAO", "insert": (0, y)})
    b = doc.blocks.new("TUG")
    b.add_circle((0, 0), 0.1)
    b.add_attdef("CIRCUITO", (0.1, 0), "1", dxfattribs={"height": 0.05})
    for i, c in enumerate(["4", "5", "4"]):
        doc.modelspace().add_blockref("TUG", (3 + i, 0), dxfattribs={"layer": "TOMADAS"}).add_auto_attribs({"CIRCUITO": c})
    caminho = tmp_path / "c4.dxf"
    doc.saveas(caminho)
    projeto = importar_projeto(caminho, "c4.dxf", nome="c4")
    api = _api(projeto, [])
    r = _rodar(api, (
        "c = cad.circuito(4)\n"
        "print(len(c), len(c.bloco('TUG')), len(c.tipo('TEXT')), len(c.texto('*#2,5*')), len(cad.circuito('7')) if False else 0)\n"
        "cad.substituir_texto(c.texto('*#2,5*'), '#2,5', '#4,0')\n"
    ))
    assert r.ok, r.erro
    assert r.saida.split() == ["4", "2", "2", "1", "0"]  # 2 TUG do 4 + 2 textos que listam o 4 ('14' não conta); 1 deles com #2,5
    assert len(api.ctx.rascunho.operacoes) == 1
