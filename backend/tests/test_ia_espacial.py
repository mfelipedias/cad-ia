"""Pedidos espaciais e limite de perguntas: `cad.afastar` (reposicionamento sem sobrepor), cor efetiva e rótulo como
referência, entorno da marcação, alvo preservado na continuação de uma pergunta, no máximo UMA pergunta por tarefa e
mensagem final de falha. Sem modelo real (provedor roteirizado) e com planta sintética."""

from __future__ import annotations

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.documento.selecao import cores_aci, cor_efetiva
from cad_ia.ferramentas_cad import afastamento as AF
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia import orquestrador, plano
from cad_ia.armazenamento import obter_proposta, sessao

from tests.test_plano import RET_TOMADA, ProvedorPlano, bloco, orq_plano, pedir


# ---------------------------------------------------------------- planta sintética (m)
#
#   caixa CX (quadrado 1x1 em (0,0), rótulo "CX1"); PTO (círculo r=0,2) em (2,0) e (-2,0);
#   linha de camada REF (cor da camada = 8, cinza) em x=6; texto "VAGA 01" em (0,-4);
#   linha vermelha de camada ELE (cor da camada 1) em x=-6.


def _desenho(caminho, *, pente: bool = False, linha_cinza_x: float = 6.0, pto_leste: bool = True, extras: bool = False):
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("CX", color=7)
    doc.layers.add("PTO", color=7)
    doc.layers.add("REF", color=8)
    doc.layers.add("ELE", color=1)
    doc.layers.add("TXT", color=7)
    b = doc.blocks.new("CX")
    b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
    p = doc.blocks.new("PTO")
    p.add_circle((0, 0), 0.2)
    msp = doc.modelspace()
    msp.add_blockref("CX", (0, 0), dxfattribs={"layer": "CX"})
    msp.add_text("CX1", height=0.15, dxfattribs={"layer": "TXT", "insert": (0.6, 0.6)})
    if pto_leste:
        msp.add_blockref("PTO", (2, 0), dxfattribs={"layer": "PTO"})
    msp.add_blockref("PTO", (-2, 0), dxfattribs={"layer": "PTO"})
    msp.add_line((linha_cinza_x, -5), (linha_cinza_x, 5), dxfattribs={"layer": "REF"})  # ByLayer: cor efetiva 8
    msp.add_line((-6, -5), (-6, 5), dxfattribs={"layer": "ELE"})  # ByLayer: cor efetiva 1
    msp.add_line((-7, -5), (-7, 5), dxfattribs={"layer": "REF", "color": 1})  # cor própria (1) sobre camada cinza
    msp.add_text("VAGA 01", height=0.15, dxfattribs={"layer": "TXT", "insert": (0, -4)})
    if extras:  # mais dois símbolos em (±4,2; 0): leste e oeste exigem andar bem além de 3x o tamanho
        msp.add_blockref("PTO", (4.2, 0), dxfattribs={"layer": "PTO"})
        msp.add_blockref("PTO", (-4.2, 0), dxfattribs={"layer": "PTO"})
    if pente:  # fileira de símbolos de 0,9 em 0,9 ao longo de y=0: o objeto não passa em lugar nenhum a leste
        for k in range(0, 34):
            msp.add_blockref("PTO", (0.9 * k + 1.0, 0), dxfattribs={"layer": "PTO"})
    doc.saveas(caminho)
    return caminho


@pytest.fixture
def proj(dados_tmp, tmp_path):
    return arm.importar_projeto(_desenho(tmp_path / "e.dxf"), "e.dxf", nome="Espacial")


@pytest.fixture
def F():
    reg = carregar_ferramentas()
    return lambda ctx, nome, **a: reg[nome].chamar(ctx, a)


def _ctx(proj, **extras):
    return Contexto(proj.id, 1, arm.nova_proposta(proj.id, "teste"), extras=dict(extras))


def _caixa_cx(ctx, F) -> str:
    """Conjunto com a caixa CX e o rótulo CX1 (o que o engenheiro marcou)."""
    cx = F(ctx, "buscar", bloco="CX")["conjunto"]
    rot = F(ctx, "buscar", texto="CX1", tipo="TEXT")["conjunto"]
    return F(ctx, "combinar_selecao", base=cx, uniao=[rot])["conjunto"]


def _delta(ctx):
    from cad_ia.modelos import OpTransformar

    ops = [op for op in ctx.rascunho.operacoes if isinstance(op, OpTransformar)]
    assert ops, "nenhum movimento no rascunho"
    return ops[0].dx, ops[0].dy, set(ops[0].handles)


# ---------------------------------------------------------------- direção em palavras


@pytest.mark.parametrize("texto,esperado", [
    ("leste", (1, 0)), ("Direita", (1, 0)), ("para a esquerda", (-1, 0)), ("pra cima", (0, 1)), ("baixo", (0, -1)),
    ("norte", (0, 1)), ("SUL", (0, -1)), (90, (0, 1)), ("180", (-1, 0)),
])
def test_direcao_em_portugues_e_sinonimos(texto, esperado):
    ux, uy, _nome = AF.interpretar_direcao(texto)
    assert (round(ux), round(uy)) == esperado


def test_direcao_desconhecida_diz_as_opcoes_e_vazia_e_none():
    assert AF.interpretar_direcao(None) is None and AF.interpretar_direcao("") is None
    with pytest.raises(ErroFerramenta, match="leste/oeste/norte/sul"):
        AF.interpretar_direcao("pro lado de lá")


# ---------------------------------------------------------------- afastar


def test_afastar_direcao_dada_para_no_minimo_sem_sobrepor(proj, F):
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    r = F(ctx, "afastar", selecao=s, direcao="leste")
    dx, dy, hs = _delta(ctx)
    assert dy == 0 and dx > 0 and r["direcao"] == "leste"
    # sem distância, um afastamento visível (2x o tamanho da caixa, 1 m): ela deixa o PTO (x=2) para trás... e a linha cinza (x=6) não
    # é tocada
    assert 2.2 + 0.07 < -0.5 + dx and 1.0 + dx < 6.0 - 0.07
    assert dx < 3.1  # e não anda mais que o necessário (borda esquerda logo depois do PTO)
    assert len(hs) == 2  # a caixa e o rótulo CX1 andam juntos
    assert "a mínima sem sobrepor" in r["assumiu"] and "folga" in r["assumiu"]


def test_afastar_sem_direcao_escolhe_a_de_menor_deslocamento_e_diz_o_que_assumiu(dados_tmp, tmp_path, F):
    proj = arm.importar_projeto(_desenho(tmp_path / "x.dxf", extras=True), "x.dxf", nome="Extras")
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    r = F(ctx, "afastar", selecao=s)
    dx, dy, _ = _delta(ctx)
    assert r["direcao"] in ("norte", "sul") and dx == 0  # leste/oeste têm um PTO no caminho: norte/sul andam o próprio tamanho
    assert "escolhi" in r["assumiu"] and "menor deslocamento" in r["assumiu"]
    assert 1.9 <= abs(dy) <= 2.3  # anda 2x o tamanho da caixa
    assert "afastar" in r["frase"] and "escolhi" in r["frase"]  # a resposta ao engenheiro traz o que foi assumido


def test_afastar_de_uma_referencia_vai_para_longe_dela(proj, F):
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    vaga = F(ctx, "buscar", texto="VAGA 01", tipo="TEXT")["conjunto"]  # a vaga está ao sul
    r = F(ctx, "afastar", selecao=s, de=vaga)
    dx, dy, _ = _delta(ctx)
    assert dy > 0 and abs(dx) < 1e-6 and r["direcao"] == "norte"
    assert "para longe da referência" in r["assumiu"]


def test_afastar_com_distancia_usa_a_distancia_e_so_confere(proj, F):
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    r = F(ctx, "afastar", selecao=s, direcao="norte", distancia=2)
    dx, dy, _ = _delta(ctx)
    assert (dx, dy) == (0.0, 2.0) and r["distancia_final"] == 2
    assert not any("sobreposi" in a for a in (r["checagem"]["alertas"] if isinstance(r["checagem"]["alertas"], list) else []))
    # numa distância que cai em cima do PTO (2,0): o programa recebe o alerta de sobreposição (é "grave" para o plano)
    ctx2 = _ctx(proj)
    r2 = F(ctx2, "afastar", selecao=_caixa_cx(ctx2, F), direcao="leste", distancia=2.5)
    assert any("nova(s) sobreposi" in a and "PTO" in a for a in r2["checagem"]["alertas"])


def test_afastar_sem_espaco_livre_da_erro_claro(dados_tmp, tmp_path, F):
    proj = arm.importar_projeto(_desenho(tmp_path / "p.dxf", pente=True), "p.dxf", nome="Pente")
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    with pytest.raises(ErroFerramenta, match="sem espaço livre") as e:
        F(ctx, "afastar", selecao=s, direcao="leste")
    assert "tente outra direção" in str(e.value) and "símbolo PTO" in str(e.value)
    assert not ctx.rascunho.operacoes  # nada pela metade


def test_afastar_livre_de_cor_ignora_o_resto_e_para_depois_da_linha_cinza(dados_tmp, tmp_path, F):
    proj = arm.importar_projeto(_desenho(tmp_path / "c.dxf", linha_cinza_x=2.2, pto_leste=False), "c.dxf", nome="Cinza")
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    cinza = F(ctx, "combinar_selecao", base=F(ctx, "buscar", tipo="LINE")["conjunto"], cor="cinza")["conjunto"]
    r = F(ctx, "afastar", selecao=s, direcao="leste", livre_de=[cinza])
    dx, _dy, _ = _delta(ctx)
    assert -0.5 + dx > 2.2  # a borda esquerda da caixa passou da linha cinza (x=2,2), sem ficar sobre ela
    assert "cinza" in r["limitou"] and "cor 8" in r["limitou"]


def test_afastar_alvo_nao_entra_nos_proprios_obstaculos_e_ligacao_nao_trava(dados_tmp, tmp_path, F):
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("CX", color=7)
    doc.layers.add("ELE", color=1)
    b = doc.blocks.new("CX")
    b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
    msp = doc.modelspace()
    msp.add_blockref("CX", (0, 0), dxfattribs={"layer": "CX"})
    msp.add_line((0.5, 0), (4, 0), dxfattribs={"layer": "ELE"})  # eletroduto que sai da caixa: é a ligação dela
    doc.saveas(tmp_path / "l.dxf")
    proj = arm.importar_projeto(tmp_path / "l.dxf", "l.dxf", nome="Ligacao")
    ctx = _ctx(proj)
    s = F(ctx, "buscar", bloco="CX")["conjunto"]
    r = F(ctx, "afastar", selecao=s, direcao="norte")  # a ligação não é obstáculo
    _dx, dy, _ = _delta(ctx)
    assert dy == pytest.approx(2.0, abs=0.1) and "limitou" not in r  # 2x o tamanho da caixa (1 m)


# ---------------------------------------------------------------- cor efetiva e rótulo


def test_filtro_por_cor_usa_a_cor_efetiva_bylayer(proj, F):
    ctx = _ctx(proj)
    linhas = F(ctx, "buscar", tipo="LINE")["conjunto"]
    doc = abrir_documento(proj.id)
    cores = {e.handle: cor_efetiva(doc, doc.entidade_dxf(e.handle)) for e in doc.buscar(tipo="LINE")}
    assert sorted(cores.values()) == [1, 1, 8]  # ELE ByLayer (1), REF com cor própria 1, REF ByLayer (8)
    cinza = F(ctx, "combinar_selecao", base=linhas, cor="cinza")
    assert cinza["total"] == 1
    vermelho = F(ctx, "combinar_selecao", base=linhas, cor="vermelho")
    assert vermelho["total"] == 2  # a ByLayer da camada vermelha e a de cor própria (que vence a camada cinza)
    assert F(ctx, "combinar_selecao", base=linhas, cor=[8, 1])["total"] == 3
    assert F(ctx, "combinar_selecao", base=linhas, cor=8)["total"] == 1
    with pytest.raises(ErroFerramenta, match="cor 'roxo' desconhecida"):
        F(ctx, "combinar_selecao", base=linhas, cor="roxo")
    assert cores_aci("cinza") >= {8, 9, 252}


def test_rotulo_devolve_o_texto_e_o_contorno_que_o_cerca(dados_tmp, tmp_path, F):
    doc = ezdxf.new("R2018", setup=True, units=6)
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (20, 0), (20, 10), (0, 10)], close=True, dxfattribs={"layer": "SALA"})
    msp.add_lwpolyline([(30, 0), (50, 0), (50, 10), (30, 10)], close=True, dxfattribs={"layer": "SALA"})
    msp.add_text("GALPÃO MANUTENÇÃO", height=0.3, dxfattribs={"insert": (5, 5)})
    doc.saveas(tmp_path / "r.dxf")
    proj = arm.importar_projeto(tmp_path / "r.dxf", "r.dxf", nome="Rotulo")
    ctx = _ctx(proj)
    r = F(ctx, "achar_rotulo", texto="galpao")
    assert r["total"] == 2 and "1 texto" in r["rotulo"] and "1 contorno" in r["rotulo"]
    d = abrir_documento(proj.id)
    tipos = sorted(d.entidade(h).tipo for h in ctx.extras["selecoes"][r["conjunto"]])
    assert tipos == ["LWPOLYLINE", "TEXT"]
    with pytest.raises(ErroFerramenta, match="nenhum texto"):
        F(ctx, "achar_rotulo", texto="subestação")


# ---------------------------------------------------------------- entorno da marcação


def test_entorno_cabe_no_teto_e_diz_textos_espaco_e_o_que_limita(proj, F):
    ctx = _ctx(proj)
    s = _caixa_cx(ctx, F)
    hs = ctx.extras["selecoes"][s]
    texto = AF.descrever_entorno(ctx, hs, "S1")
    assert 0 < len(texto) <= AF.LIMITE_ENTORNO
    assert "«VAGA 01»" in texto and "a sul" in texto
    assert "leste livre por" in texto and "símbolo PTO" in texto
    assert "norte livre por mais de" in texto or "norte livre por" in texto


def test_entorno_so_para_pedido_espacial():
    from cad_ia.ia.contexto import pedido_espacial

    for t in ("afaste essa caixa dos locais de estacionamento", "põe mais pro lado", "leste, numa distância que não passe da linha cinza",
              "tira a caixa de cima do texto", "move para entre o galpão e as vagas"):
        assert pedido_espacial(t), t
    for t in ("troque a potência destas tomadas para 200VA", "apaga isso", "muda para o circuito 5"):
        assert not pedido_espacial(t), t


# ---------------------------------------------------------------- a API `cad` no sandbox


async def test_api_cad_afastar_cor_e_rotulo_no_programa(proj):
    import asyncio
    from cad_ia.script import api_cad
    from cad_ia.script.sandbox import executar_plano

    ctx = _ctx(proj)
    api = api_cad.ApiCad(ctx, carregar_ferramentas())
    codigo = (
        "cx = cad.buscar(bloco='CX')\n"
        "cinza = cad.buscar(tipo='LINE').cor('cinza')\n"
        "print(len(cinza), [i.cor for i in cinza])\n"
        "cad.afastar(cx, direcao='direita', livre_de=cinza)\n"
    )
    r = await asyncio.to_thread(executar_plano, codigo, api.atender, api_cad.nomes_para_sandbox(), timeout=60)
    assert r.ok, r.erro
    assert "1 [8]" in r.saida
    assert api.deslocamentos and api.deslocamentos[0][0] == "afastar" and api.deslocamentos[0][1] > 0
    assert any("afastar 1 objeto(s)" in p for p in api.partes)


# ---------------------------------------------------------------- erro de operação em outra ferramenta (G)


def test_operacao_de_outra_ferramenta_diz_onde_ela_fica():
    from cad_ia.ia.consolidadas import consolidar

    cons = consolidar(carregar_ferramentas())
    with pytest.raises(ErroFerramenta, match="fica em `script`") as e:
        cons["consultar"].chamar(_ctx_falso(), {"operacao": "consultar_com_script", "dados": {"codigo": "print(1)"}})
    assert "operacao='consultar_com_script'" in str(e.value)
    with pytest.raises(ErroFerramenta) as e2:  # operação que não existe em lugar nenhum: sem dica de lugar
        cons["consultar"].chamar(_ctx_falso(), {"operacao": "inexistente", "dados": {}})
    assert "fica em" not in str(e2.value) and "desconhecida em consultar" in str(e2.value)
    assert "AQUI" in cons["script"].descricao and "não em consultar" in cons["script"].descricao


def _ctx_falso():
    return Contexto("x", 1, None, extras={})  # type: ignore[arg-type]


# ---------------------------------------------------------------- no máximo UMA pergunta por tarefa


def _p(prov, **kw):
    return orq_plano(prov, **kw)


async def test_tarefa_com_pergunta_respondida_nao_pergunta_de_novo_e_propoe(projeto):
    prov = ProvedorPlano([
        "Para qual circuito devo passar: 5 ou 6?",  # a única pergunta da tarefa
        "Qual valor exatamente?",  # o modelo insiste: não vale
        bloco("cad.atributos(cad.sel('ANT'), CIRCUITO='5')\nprint('Assumi: circuito 5')"),
    ])
    orq = _p(prov)
    p1 = await pedir(orq, projeto, texto="troca o circuito dessa tomada")
    assert p1.proposta_id is None and "?" in p1.resposta
    assert sessao.ler(projeto.id)["pendente"]["n_perguntas"] == 1
    p2 = await pedir(orq, projeto, texto="sim", marcacoes=())
    assert p2.status == "concluido", p2.erro
    assert p2.proposta_id and "?" not in p2.resposta and "Assumi: circuito 5" in p2.resposta
    # 2ª ida: o modelo foi lembrado de que a pergunta não vale mais
    assert "Sua pergunta não vale" in prov.prompts[2][1] and "UMA" in prov.prompts[2][1]
    # o 1º contexto da resposta já dizia que a pergunta é proibida
    assert "NÃO pergunte de novo" in prov.prompts[1][1]
    assert p2.uso["tentativas_plano"] == 2 and not p2.uso["escalou"]


async def test_duas_perguntas_seguidas_em_continuacao_nunca_chegam_ao_usuario(projeto):
    # o plano pergunta de novo nas duas tentativas -> escala; o agente também pergunta -> resposta de falha, nunca a pergunta
    prov = ProvedorPlano(
        ["Qual circuito: 5 ou 6?", "Qual circuito?", "Ainda não sei o circuito?"],
        roteiro_agente=[("texto", "Qual circuito você quer, 5 ou 6?")],
    )
    orq = _p(prov)
    await pedir(orq, projeto, texto="troca o circuito dessa tomada")
    p2 = await pedir(orq, projeto, texto="sim", marcacoes=())
    assert p2.status == "concluido" and p2.proposta_id is None
    assert "?" not in p2.resposta and p2.resposta.startswith("Não consegui resolver com segurança")
    assert "Sugestão:" in p2.resposta and p2.uso.get("pergunta_recusada")


async def test_pedido_novo_com_marcacao_pode_perguntar_de_novo(projeto):
    prov = ProvedorPlano(["Qual circuito: 5 ou 6?", "Qual potência: 100 ou 200?"])
    orq = _p(prov)
    await pedir(orq, projeto, texto="troca o circuito dessa tomada")
    p2 = await pedir(orq, projeto, texto="agora ajusta a potência desta outra tomada aqui")  # marcação nova + 4 palavras = tarefa nova
    assert "?" in p2.resposta and sessao.ler(projeto.id)["pendente"]["n_perguntas"] == 1


async def test_rodar_plano_sem_pergunta_so_conta_o_que_o_modelo_escreve(projeto):
    from cad_ia.armazenamento import nova_proposta
    from cad_ia.ia.provedores import Geracao

    reg = carregar_ferramentas()
    ctx = Contexto(projeto.id, 1, nova_proposta(projeto.id, "t"), extras={})
    prov = ProvedorPlano(["Qual?", "Ainda perguntando?"])
    r = await plano.rodar_plano(prov, "pedido", None, ctx, reg, lambda *a: None, lambda g: None, sem_pergunta=True)
    assert r.tipo == "escalar" and r.tentativas == 2 and "perguntou de novo" in r.erros[0]
    prov2 = ProvedorPlano(["Qual?", "Ainda?"])
    r2 = await plano.rodar_plano(prov2, "pedido", None, ctx, reg, lambda *a: None, lambda g: None, sem_pergunta=False)
    assert r2.tipo == "pergunta" and r2.tentativas == 1  # sem a regra, a pergunta é a resposta


# ---------------------------------------------------------------- a continuação mantém o alvo original


async def test_continuacao_executa_so_no_alvo_original_e_rejeita_o_resto(projeto):
    from cad_ia.documento import abrir_documento as abrir

    tomadas = {e.handle for e in abrir(projeto.id).buscar(bloco="TOMADA", limite=100)}
    assert len(tomadas) > 3
    prov = ProvedorPlano([
        "Para qual lado e quantos metros?",
        bloco("cad.mover(cad.buscar(bloco='TOMADA'), dx=0.2)"),  # a tela inteira: 13 em vez de 1
        bloco("cad.mover(cad.sel('ANT'), dx=0.2)"),
    ])
    orq = _p(prov)
    p1 = await pedir(orq, projeto, texto="afaste essa tomada dali, mais pro lado")
    assert p1.proposta_id is None
    ant = sessao.ler(projeto.id)["pendente"]["conjuntos"]["ANT"]
    assert len(ant) == 1
    p2 = await pedir(orq, projeto, texto="20cm", marcacoes=())
    assert p2.status == "concluido", p2.erro
    ctx_resposta = prov.prompts[1][1]
    assert "ALVO DESTA TAREFA: ANT = 1 TOMADA" in ctx_resposta and "SÓ a ele" in ctx_resposta
    assert "Nenhuma marcação nova: o alvo desta tarefa é ANT" in ctx_resposta and "região visível na tela" not in ctx_resposta
    assert "FORA do alvo da tarefa" in prov.prompts[2][1]  # a conferência de intenção rejeitou o 1º programa
    prop = obter_proposta(p2.proposta_id)
    movidos = {h for op in prop.operacoes for h in getattr(op, "handles", [])}
    assert movidos == set(ant) and p2.uso["tentativas_plano"] == 2


async def test_pergunta_em_continuacao_nao_perde_o_alvo_na_sessao(projeto):
    # 2ª "pergunta" (o servidor não a deixa passar, mas a sessão do pedido que falhou/escalou) preserva o alvo e a contagem
    prov = ProvedorPlano(["Qual lado?"])
    orq = _p(prov)
    await pedir(orq, projeto, texto="afaste essa tomada dali")
    s1 = sessao.ler(projeto.id)
    ant = s1["pendente"]["conjuntos"]["ANT"]
    from cad_ia.ia import memoria

    class Ped:
        id, texto, versao_base, marcacoes = "x2", "sim", 1, []

    mem = memoria.abrir(orq.nucleo, orq.nucleo.obter_projeto(projeto.id), Ped())
    assert mem.pendente_ativa and mem.conjuntos["ANT"] == ant and mem.perguntas_feitas == 1
    assert mem.texto_tarefa == "afaste essa tomada dali"
    memoria.concluir(orq.nucleo, projeto.id, Ped(), "E agora, qual a distância?", None, {}, {}, [], mem)
    s2 = sessao.ler(projeto.id)
    assert s2["pendente"]["conjuntos"]["ANT"] == ant and s2["pendente"]["n_perguntas"] == 2
    assert s2["pendente"]["texto_tarefa"] == "afaste essa tomada dali" and s2["anteriores"]["conjuntos"]["ANT"] == ant


# ---------------------------------------------------------------- conferência de intenção na continuação


def test_intencao_continuacao_rejeita_itens_fora_do_alvo_original():
    class Api:
        afetados = {"A", "B", "C"}
        deslocamentos: list = []

    it = plano.Intencao(texto="2m", selecionados={"A"}, continuacao=True)
    assert "FORA do alvo da tarefa" in plano.checar_intencao(it, Api())
    it_ok = plano.Intencao(texto="2m", selecionados={"A", "B", "C"}, continuacao=True)
    assert plano.checar_intencao(it_ok, Api()) is None
    # o engenheiro pediu mais itens na resposta: vale
    assert plano.checar_intencao(plano.Intencao(texto="leste, e as outras caixas também", selecionados={"A"}, continuacao=True), Api()) is None
    assert plano.checar_intencao(plano.Intencao(texto="leste, todas", selecionados={"A"}, continuacao=True), Api()) is None
    # fora da continuação, sem marcação de área, a conferência continua não valendo
    assert plano.checar_intencao(plano.Intencao(texto="2m", selecionados={"A"}), Api()) is None


def test_intencao_afastar_confere_a_distancia_do_pedido():
    class Api:
        afetados: set = set()
        deslocamentos = [("afastar", 4.1, 0.0)]

    it = plano.Intencao(texto="leste, 2m", fator_m=1.0)
    assert "2 m" in plano.checar_intencao(it, Api()) and "deslocou 4.1" in plano.checar_intencao(it, Api())
    Api.deslocamentos = [("afastar", 2.0, 0.0)]
    assert plano.checar_intencao(it, Api()) is None
    Api.deslocamentos = [("afastar", -2.0, 0.0)]  # leste = +x
    assert "leste" in plano.checar_intencao(it, Api())


# ---------------------------------------------------------------- mensagem final de falha (H)


def test_mensagem_de_falha_e_curta_util_e_sem_erro_interno():
    interno = ("a checagem acusou: 2 nova(s) sobreposição(ões) entre símbolos (ex.: 26A4×DC3A, 26A4×DC2C). "
               "Corrija o programa para evitar isso.")
    m = orquestrador.mensagem_falha(interno, ["cx = cad.buscar(bloco='CX*')\ncad.mover(cx, dx=2)"])
    assert m.startswith("Não consegui resolver com segurança: tentei mover, mas o resultado ficaria sobre outros itens do desenho.")
    assert "Sugestão: marque a caixa e a linha" in m and "Não deixei nenhuma proposta" in m
    assert "26A4" not in m and "Corrija o programa" not in m and "checagem acusou" not in m
    assert len(m) < 330
    m2 = orquestrador.mensagem_falha("o programa alterou 13 item(ns) FORA do alvo da tarefa", ["cad.apagar(x)"])
    assert "tentei apagar" in m2 and "que você não marcou" in m2 and "marque só o que deve mudar" in m2
    m3 = orquestrador.mensagem_falha("", [])
    assert "tentei fazer a alteração" in m3 and "Sugestão:" in m3


def test_afastar_leva_o_rotulo_do_simbolo_mesmo_sem_te_lo_selecionado(proj, F):
    ctx = _ctx(proj)
    so_caixa = F(ctx, "buscar", bloco="CX")["conjunto"]
    F(ctx, "afastar", selecao=so_caixa, direcao="norte")
    _dx, dy, hs = _delta(ctx)
    tipos = sorted(abrir_documento(proj.id).entidade(h).tipo for h in hs)
    assert tipos == ["INSERT", "TEXT"] and dy > 0  # o CX1 (grupo-símbolo do índice) foi junto


def test_afastar_tira_o_simbolo_de_cima_do_texto_com_o_deslocamento_minimo(dados_tmp, tmp_path, F):
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("CX", color=7)
    doc.layers.add("TXT", color=7)
    b = doc.blocks.new("CX")
    b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
    msp = doc.modelspace()
    msp.add_blockref("CX", (0, 0), dxfattribs={"layer": "CX"})
    msp.add_text("ÁREA DE MANOBRA E ESTACIONAMENTO", height=0.2, dxfattribs={"layer": "TXT", "insert": (-0.4, 0.0)})
    doc.saveas(tmp_path / "t.dxf")
    proj = arm.importar_projeto(tmp_path / "t.dxf", "t.dxf", nome="SobTexto")
    ctx = _ctx(proj)
    r = F(ctx, "afastar", selecao=F(ctx, "buscar", bloco="CX")["conjunto"], direcao="norte", livre_de=[F(ctx, "buscar", tipo="TEXT")["conjunto"]])
    _dx, dy, hs = _delta(ctx)
    assert 0.1 < dy < 0.9  # só sai de cima do texto (menos que o próprio tamanho da caixa)
    assert "limitou" in r and "ÁREA DE MANOBRA" in r["limitou"] and len(hs) == 1


def test_afastar_marcacao_com_simbolo_e_linhas_move_so_o_simbolo_e_o_rotulo(dados_tmp, tmp_path, F):
    doc = ezdxf.new("R2018", setup=True, units=6)
    doc.layers.add("CX", color=7)
    doc.layers.add("ARQ", color=8)
    b = doc.blocks.new("CX")
    b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
    msp = doc.modelspace()
    msp.add_blockref("CX", (0, 0), dxfattribs={"layer": "CX"})
    msp.add_text("CX-9", height=0.2, dxfattribs={"layer": "CX", "insert": (0.6, 0.6)})  # rótulo: fica ao lado do símbolo
    msp.add_line((-4, -3), (4, 3), dxfattribs={"layer": "ARQ"})  # arquitetura que a marcação pegou junto
    msp.add_line((-4, -2.5), (4, 3.5), dxfattribs={"layer": "ARQ"})
    msp.add_text("NOME QUALQUER DA PLANTA LONGE", height=0.2, dxfattribs={"layer": "ARQ", "insert": (-3.5, 2.5)})
    doc.saveas(tmp_path / "m.dxf")
    proj = arm.importar_projeto(tmp_path / "m.dxf", "m.dxf", nome="Marcacao")
    ctx = _ctx(proj)
    todos = F(ctx, "consultar_regiao", x0=-5, y0=-4, x1=5, y1=4, limite=1)["conjunto"]
    assert len(ctx.extras["selecoes"][todos]) == 5
    r = F(ctx, "afastar", selecao=todos, direcao="norte", livre_de="tudo", folga=0.05)
    _dx, dy, hs = _delta(ctx)
    d = abrir_documento(proj.id)
    assert sorted(d.entidade(h).tipo for h in hs) == ["INSERT", "TEXT"] and "CX-9" in str([d.entidade(h).geometria for h in hs if d.entidade(h).tipo == "TEXT"])
    assert "3 item(ns)" in r["deixou"] and "ficaram no lugar" in r["deixou"] and "3 linha(s)/texto(s)" in r["frase"]
    assert dy > 0


async def test_falha_mantem_o_alvo_para_o_pedido_seguinte(projeto):
    prov = ProvedorPlano(["```python\nx = (\n```", bloco("cad.apagar(cad.sel('S9'))")], roteiro_agente=[("texto", "nada")])
    orq = _p(prov)
    p1 = await pedir(orq, projeto, texto="apague só a tomada")
    assert p1.resposta.startswith("Não consegui resolver") or p1.proposta_id is None
    s = sessao.ler(projeto.id)
    if p1.resposta.startswith("Não consegui resolver"):
        assert s["pendente"] and len(s["pendente"]["conjuntos"]["ANT"]) == 1
