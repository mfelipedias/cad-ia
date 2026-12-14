"""Modo PLANO (Fase 4): API `cad`, analisador da resposta do modelo, caminho plano do orquestrador
com provedor falso (1 ida, correção, escalada, pergunta, cancelamento, uso), resposta montada pelo
servidor e segurança do programa do plano. Sem modelo real."""

from __future__ import annotations

import asyncio
import json

import pytest

from cad_ia.armazenamento import nova_proposta, obter_proposta
from cad_ia.ferramentas_cad.registro import Contexto, carregar_ferramentas
from cad_ia.ia import plano
from cad_ia.ia.orquestrador import ErroPedido, Orquestrador
from cad_ia.ia.pedidos import ler_eventos
from cad_ia.ia.provedores import ErroProvedor, Geracao
from cad_ia.modelos import Marcacao, NovoPedido
from cad_ia.script import api_cad
from cad_ia.script.sandbox import executar_plano

from tests.test_ia import ProvedorRoteirizado

# planta do conftest (metros): cômodo 0 em (0,0)-(4,3) com TOMADA em (0.3,0.3) e (3.7,0.3)
RET_TOMADA = Marcacao(id="m1", tipo="retangulo", pontos=[(0.1, 0.1), (0.7, 0.55)])


def bloco(codigo: str) -> str:
    return f"```python\n{codigo}\n```"


# ---------------------------------------------------------------- analisador da resposta


@pytest.mark.parametrize(
    "bruto,tipo,contem",
    [
        ("```python\ncad.apagar(cad.sel('S1'))\n```", "codigo", "cad.apagar"),
        ("Claro! Aqui:\n```python\ncad.apagar(cad.sel('S1'))\n```\nPronto.", "codigo", "cad.apagar"),
        ("```\ncad.apagar(cad.sel('S1'))\n```", "codigo", "cad.apagar"),
        ("<think>vou apagar</think>\n```py\ncad.apagar(cad.sel('S1'))\n```", "codigo", "cad.apagar"),
        ("raciocínio solto sem abrir</think>\n```python\ncad.apagar(cad.sel('S1'))\n```", "codigo", "cad.apagar"),
        ("```python\ncad.apagar(cad.sel('S1'))", "codigo", "cad.apagar"),  # cortado: cerca sem fechar
        ("cad.apagar(cad.sel('S1'))", "codigo", "cad.apagar"),  # sem cerca
        ("Qual circuito devo usar: 5 ou 6?", "pergunta", "circuito"),
        ("<think>ambíguo</think>Qual tomada?", "pergunta", "Qual tomada?"),
        ("", "vazia", ""),
        ("<think>só pensei</think>", "vazia", ""),
    ],
)
def test_extrair_resposta(bruto, tipo, contem):
    r = plano.extrair_resposta(bruto)
    assert r.tipo == tipo and contem in r.texto
    if tipo == "codigo":
        assert "```" not in r.texto and "<think>" not in r.texto


def test_extrair_resposta_varios_blocos_usa_o_python():
    r = plano.extrair_resposta("```json\n{}\n```\n```python\ncad.apagar(cad.sel('S1'))\n```")
    assert r.tipo == "codigo" and r.texto.startswith("cad.apagar")


# ---------------------------------------------------------------- cola


def test_cola_sai_da_tabela_e_cabe():
    texto = api_cad.cola()
    for f in api_cad.FUNCOES:
        if f.grupo != "interna":
            assert f"cad.{f.assinatura}" in texto
        else:
            assert f.nome not in texto
    assert len(plano.sistema_plano()) <= 5500  # prompt + cola (meta: ~5 mil caracteres; medido 5 488 na Fase 6)
    # parâmetros posicionais saem da assinatura
    assert [p for p, _ in api_cad.POR_NOME["atributos"].parametros] == ["s", "tags"]
    assert api_cad.POR_NOME["atributos"].parametros[1][1] is True
    # toda função da tabela tem handler (e o sandbox cria as mesmas)
    for f in api_cad.FUNCOES:
        if f.nome != "perguntar":
            assert hasattr(api_cad.ApiCad, f"_f_{f.nome}"), f.nome
    assert set(api_cad.nomes_para_sandbox()) == {f.nome for f in api_cad.FUNCOES}


# ---------------------------------------------------------------- API cad (programa no sandbox, operações normais)


@pytest.fixture
def api(projeto):
    prop = nova_proposta(projeto.id, descricao="t")
    ctx = Contexto(projeto_id=projeto.id, versao_base=projeto.versao_atual, rascunho=prop,
                   extras={"pedido_id": "p", "selecoes": {}, "marcacoes": [RET_TOMADA]})
    return api_cad.ApiCad(ctx, carregar_ferramentas())


def rodar(api, codigo):
    r = executar_plano(codigo, api.atender, api_cad.nomes_para_sandbox(), timeout=30)
    return r


def tipos_ops(api):
    return [op.op for op in api.ctx.rascunho.operacoes]


def test_api_conjuntos_filtros_e_itens(api):
    r = rodar(api, (
        "t = cad.buscar(bloco='TOMADA')\n"
        "print(len(t), t.resumo())\n"
        "c1 = t.texto('*')\n"
        "print(len(t.camada('TOMADAS')), len(t.tipo('LINE')), len(t - t.camada('TOMADAS')), len(t & t.bloco('TOMADA')), len(t | cad.buscar(tipo='TEXT')))\n"
        "for i in t:\n"
        "    print(i.tipo, i.bloco, i.camada, i.atributos['CIRCUITO'], i.ponto, i.caixa is not None)\n"
        "    break\n"
        "print(bool(t.tipo('LINE')))\n"
    ))
    assert r.ok, r.erro
    linhas = r.saida.splitlines()
    assert linhas[0].startswith("8 S1: 8 item(ns)") and "TOMADA 8" in linhas[0]
    assert linhas[1] == "8 0 0 8 " + str(8 + len(api._doc().buscar_handles(tipo="TEXT")[0]))
    assert linhas[2].startswith("INSERT TOMADA TOMADAS 1 (") or linhas[2].startswith("INSERT TOMADA TOMADAS 1 [")
    assert linhas[3] == "False"
    assert api.ctx.rascunho.operacoes == []  # só leitura


def test_api_filtro_por_atributo_e_soma(api):
    r = rodar(api, (
        "t = cad.buscar(bloco='TOMADA')\n"
        "c1 = t.atributo('CIRCUITO', '1')\n"
        "c2 = t.atributo('circuito', '2')\n"
        "print(len(c1), len(c2), len(c1 + c2), len(t.atributo('POTENCIA', '1*')), len(t.atributo('NAO_TEM', '1')), len(t.texto('*1*')))\n"
        "cad.atributos(c1, POTENCIA='250')\n"
    ))
    assert r.ok, r.erro
    # 8 tomadas: circuitos 1,1,2,2,3,3,4,4; potências 100/200 alternadas; texto('*1*') pega também 100/ELE...
    assert r.saida.split()[:5] == ["2", "2", "4", "4", "0"] and int(r.saida.split()[5]) > 2
    assert len(api.ctx.rascunho.operacoes) == 2 and {o.alteracoes["atributos"]["POTENCIA"] for o in api.ctx.rascunho.operacoes} == {"250"}


def test_api_passar_usa_o_lado_oposto(api):
    luz = api._doc().buscar_handles(bloco="LUMINARIA")[0][0]
    rodar(api, f"cad.passar(cad.sel('{luz}'), 'y=-1', folga=0.5)\n")
    ev = [e for e in api.eventos if e["nome"] == "cad.passar"]
    assert ev and {k: v for k, v in ev[0]["argumentos"].items() if k != "s"} == {"de": "y=-1", "folga": 0.5}
    r = rodar(api, f"cad.aproximar(cad.sel('{luz}'), 'y=-1', lado='oposto')\n")
    assert not r.ok and "não tem o parâmetro 'lado'" in r.erro  # o modelo não escolhe o lado por aproximar


def test_api_apagar_com_filtro(api):
    r = rodar(api, "s = cad.regiao(-1, -1, 4.5, 3.5)\ncad.apagar(s.bloco('TOMADA'))\n")
    assert r.ok, r.erro
    assert tipos_ops(api) == ["remover"] * 4  # as 4 tomadas dos cômodos 0 e 1 que cabem na caixa; o resto fica
    assert api.resposta().startswith("Proposta: apagar 4 TOMADA")
    assert [e["nome"] for e in api.eventos] == ["cad.regiao", "cad.apagar"]


def test_api_mover_atributos_propriedades_copiar_girar(api):
    r = rodar(api, (
        "s = cad.sel('S1')\n"  # S1 vazio: erro claro
    ))
    assert not r.ok and "conjunto S1 não existe" in r.erro
    api.ctx.extras["selecoes"]["S1"] = [h for h in api._doc().buscar_handles(bloco="TOMADA")[0][:2]]
    r = rodar(api, (
        "s = cad.sel('S1')\n"
        "cad.mover(s, dx=0.5)\n"
        "cad.atributos(s, CIRCUITO='9', POTENCIA='200')\n"
        "cad.propriedades(s, camada='ILUMINACAO')\n"
        "cad.copiar(s, dy=1, vezes=2)\n"
        "cad.girar(s, 90)\n"
    ))
    assert r.ok, r.erro
    ops = api.ctx.rascunho.operacoes
    mov = [o for o in ops if o.op == "transformar"]
    assert mov[0].dx == 0.5 and mov[0].dy == 0 and len(mov[0].handles) == 2
    mods = [o for o in ops if o.op == "modificar"]
    assert any(o.alteracoes.get("atributos") == {"CIRCUITO": "9", "POTENCIA": "200"} for o in mods)
    assert any(o.alteracoes.get("camada") == "ILUMINACAO" for o in mods)
    copias = [o for o in mov if o.copiar]
    assert [c.dy for c in copias] == [1, 2]
    assert any(o.rotacao == 90 for o in mov)
    assert "mover 2 TOMADA" in api.resposta()


def test_api_texto_e_substituir_texto(api):
    r = rodar(api, (
        "t = cad.buscar(texto='SALA 1', tipo='TEXT')\n"
        "cad.substituir_texto(t, 'SALA', 'COZINHA')\n"
        "cad.substituir_texto(t, 'não existe', 'x')\n"
    ))
    assert not r.ok and "nenhum texto mudou" in r.erro  # a 2ª não casou: erro claro (e o programa para)
    api.ctx.rascunho.operacoes.clear()
    r = rodar(api, "t = cad.buscar(texto='SALA 1', tipo='TEXT')\ncad.substituir_texto(t, 'SALA', 'COZINHA')\n")
    assert r.ok, r.erro
    op = api.ctx.rascunho.operacoes[0]
    assert op.op == "modificar" and op.alteracoes == {"texto": "COZINHA 1"}
    api.ctx.rascunho.operacoes.clear()
    r = rodar(api, "cad.texto(cad.buscar(texto='SALA 2', tipo='TEXT'), 'QUARTO')\n")
    assert r.ok, r.erro
    assert api.ctx.rascunho.operacoes[0].alteracoes == {"texto": "QUARTO"}


def test_api_inserir_bloco_copiando_o_vizinho(api):
    r = rodar(api, (
        "viz = cad.buscar(bloco='TOMADA').texto('*')\n"
        "p = cad.grudar([0.31, 0.3])['ponto']\n"
        "cad.inserir_bloco('TOMADA', [p[0] + 0.5, p[1]], como=viz, atributos={'CIRCUITO': '3'})\n"
        "cad.inserir_bloco('TOMADA', cad.buscar(bloco='LUMINARIA'), como=viz)\n"
    ))
    assert r.ok, r.erro
    novos = [o.entidade for o in api.ctx.rascunho.operacoes if o.op == "adicionar"]
    assert len(novos) == 2
    assert novos[0].camada == "TOMADAS" and novos[0].bloco.nome == "TOMADA" and novos[0].bloco.atributos["CIRCUITO"] == "3"
    assert novos[0].bloco.atributos["POTENCIA"] == "100"  # veio do vizinho
    assert novos[0].geometria["ponto"] == pytest.approx([0.8, 0.3])
    assert api.resposta().startswith("Proposta: inserir 1 TOMADA em (0,8; 0,3)")


def test_api_mover_de_para_handles_e_grudar_sem_alvo(api):
    h = api._doc().buscar_handles(bloco="TOMADA")[0][0]
    r = rodar(api, (
        f"t = cad.sel('{h}')\n"  # handle visto no contexto vale como conjunto
        "print(len(t), t[0].bloco)\n"
        "g = cad.grudar([100, 100])\n"
        "print(g['encontrado'], g['ponto'])\n"
        "cad.mover(t, de=t[0].ponto, para=[t[0].ponto[0] + 1, t[0].ponto[1]])\n"
        f"cad.atributos(['{h}'], CIRCUITO='4')\n"
        f"cad.inserir_bloco(None, [2, 2], como=['{h}'])\n"
    ))
    assert r.ok, r.erro
    assert r.saida.splitlines() == ["1 TOMADA", "False [100.0, 100.0]"]
    mov = [o for o in api.ctx.rascunho.operacoes if o.op == "transformar"][0]
    assert mov.dx == pytest.approx(1.0) and mov.dy == 0
    assert api.ctx.rascunho.operacoes[-1].entidade.bloco.nome == "TOMADA"
    r = rodar(api, "cad.mover(cad.sel('S1'), de=[0, 0])")
    assert not r.ok and "'de' e 'para' juntos" in r.erro


def test_api_criacao_devolve_conjunto_e_buscar_so_com_regiao(api):
    r = rodar(api, (
        "viz = cad.buscar(bloco='TOMADA')\n"
        "n = cad.inserir_bloco('TOMADA', [1.0, 1.0], como=viz[0])\n"
        "print(n.resumo(), len(n))\n"
        "cad.aproximar(n, de='PAREDES', folga=0.1)\n"  # o recém-criado é alvo de outras funções
        "cad.mover(n, dx=0.2)\n"
        "print(len(cad.buscar(regiao=[0, 0, 1, 1])))\n"
    ))
    assert r.ok, r.erro
    assert r.saida.splitlines() == ["TOMADA novo: 1 item(ns) 1", "5"]
    assert [o.op for o in api.ctx.rascunho.operacoes] == ["adicionar", "transformar", "transformar"]
    r = rodar(api, "cad.buscar(regiao=[0, 0, 1])")
    assert not r.ok and "[x0, y0, x1, y1]" in r.erro


def test_api_desenho(api):
    r = rodar(api, (
        "cad.linha([0, 0], [1, 1], 'PAREDES')\n"
        "cad.polilinha([[0, 0], [1, 0], [1, 1]], 'PAREDES', fechada=True)\n"
        "cad.escrever([2, 2], 'OLÁ', 'TEXTOS', altura=0.2)\n"
    ))
    assert r.ok, r.erro
    assert [o.entidade.tipo for o in api.ctx.rascunho.operacoes] == ["LINE", "LWPOLYLINE", "TEXT"]


def test_api_geometria_aproximar_alinhar_deslocar_distancia(api):
    r = rodar(api, (
        "luz = cad.buscar(bloco='LUMINARIA')\n"
        "d = cad.distancia(luz, 'PAREDES')\n"
        "print(round(d['distancia'], 2) > 0)\n"
        "cad.aproximar(luz, de='y=-1', folga=0.5)\n"
        "cad.alinhar(luz, 'x', valor=1.0)\n"
        "cad.deslocar(luz, 0.2, angulo=0)\n"
    ))
    assert r.ok, r.erro
    assert r.saida.strip() == "True"
    assert len(api.ctx.rascunho.operacoes) >= 3
    assert "aproximar" in api.resposta() and "alinhar" in api.resposta()


def test_api_eletrica_so_ferramentas_eletricas(api):
    r = rodar(api, "print(cad.eletrica('quantitativo').keys())\n")
    assert r.ok, r.erro
    r = rodar(api, "cad.eletrica('apagar', selecao='S1')\n")
    assert not r.ok and "não é uma ferramenta elétrica" in r.erro


def test_api_erros_claros(api):
    api.ctx.extras["selecoes"]["S1"] = []
    for codigo, trecho in [
        ("cad.apagar(cad.sel('S1'))", "S1 está vazio"),
        ("cad.mover(cad.buscar(bloco='TOMADA'), dz=1)", "não tem o parâmetro 'dz'"),
        ("cad.voar()", "cad.voar não existe"),
        ("cad.apagar([])", "lista de itens está vazia"),
        ("cad.atributos(cad.buscar(bloco='TOMADA'))", "ao menos um atributo"),
        ("cad.aproximar(cad.buscar(bloco='TOMADA'))", "aproximar"),
    ]:
        r = rodar(api, codigo)
        assert not r.ok and trecho in r.erro, (codigo, r.erro)
    assert api.ctx.rascunho.operacoes == []


def test_iteracao_de_conjunto_grande_pede_filtro():
    r = executar_plano("for i in cad.sel('S1'):\n    print(i)\n", lambda m: {"ok": True, "conj": {"nome": "S1", "total": 600}},
                       api_cad.nomes_para_sandbox(), timeout=10)
    assert not r.ok and "600 itens; filtre antes" in r.erro


def test_inserir_fora_da_area_marcada_e_alerta_grave(api):
    # M1 = retângulo (0.1,0.1)-(0.7,0.55); folga de 25% do maior lado (0,15)
    rodar(api, "cad.inserir_bloco('TOMADA', [0.4, 0.3], como=cad.buscar(bloco='TOMADA')[0])\n")
    assert not [a for a in api.alertas if "fora da área" in a]  # (pode haver alerta de sobreposição: é outro assunto)
    api.alertas.clear()
    rodar(api, "cad.inserir_bloco('TOMADA', [3.0, 2.0], como=cad.buscar(bloco='TOMADA')[0])\n")
    assert api.alertas == ["o símbolo novo ficou fora da área marcada (M1)"] and plano._GRAVE.search(api.alertas[0])


def test_centro_da_marcacao_e_do_conjunto(api):
    r = rodar(api, (
        "print(cad.centro('M1'))\n"
        "print(cad.centro(cad.buscar(bloco='LUMINARIA')[0]) is not None)\n"
        "p = cad.grudar(cad.centro('M1'))['ponto']\n"
        "print(len(p))\n"
        "cad.centro('M7')\n"
    ))
    assert not r.ok and "marcação M7 não existe" in r.erro
    assert r.saida.splitlines()[0] == "[0.4, 0.325]"


def test_grudar_nao_aceita_conjunto(api):
    r = rodar(api, "cad.grudar(cad.buscar(bloco='TOMADA'))")
    assert not r.ok and "recebe um ponto [x, y]" in r.erro


def test_api_so_aceita_as_funcoes_da_tabela(api):
    # o canal é estreito: mesmo uma mensagem forjada só chega ao que está na tabela
    for nome in ("executar_script", "consultar_com_script", "_f_apagar", "__class__", "atender", "perguntar"):
        r = api.atender({"m": nome, "a": [], "k": {}})
        assert not r["ok"] and "não existe" in r["erro"]


def test_resposta_montada_com_alertas_e_notas(api):
    api.partes += ["mover 3 PONTO_LUZ (dx 0; dy 0,5)", "mover 3 PONTO_LUZ (dx 0; dy 0,5)"]
    api.alertas = ["2 ponta(s) de eletroduto ficaram soltas (até 0.3 do símbolo)"]
    t = api.resposta("nota do print")
    assert t == ("Proposta: mover 3 PONTO_LUZ (dx 0; dy 0,5). Atenção: 2 ponta(s) de eletroduto ficaram soltas "
                 "(até 0.3 do símbolo).\n\nnota do print")
    api.partes = [f"fazer {i}" for i in range(7)]
    assert "mais 4 alteração(ões)" in api.resposta()
    assert not any(c in api.resposta() for c in ("handle", "1A"))


# ---------------------------------------------------------------- segurança do programa do plano


def _atender_nada(msg):  # pragma: no cover - não deve ser chamado
    raise AssertionError("o programa não devia chegar ao servidor")


@pytest.mark.parametrize(
    "codigo,trecho",
    [
        ("open('/etc/hostname').read()", "não é permitido"),
        ("import os\nos.system('id')", "import de 'os'"),
        ("import socket", "import de 'socket'"),
        ("import subprocess", "import de 'subprocess'"),
        ("cad.__class__", "não é permitido"),
        ("cad._rpc('apagar', (), {})", "'_'"),
        ("x = cad.apagar; x.__globals__", "não é permitido"),
        ("getattr(cad, '_rpc')", "getattr"),
        ("eval('1')", "não é permitido"),
    ],
)
def test_programa_recusado_pelo_ast(codigo, trecho):
    r = executar_plano(codigo, _atender_nada, api_cad.nomes_para_sandbox(), timeout=10)
    assert not r.ok and trecho in (r.erro or ""), r


@pytest.mark.parametrize(
    "codigo,trecho",
    [
        ("print(open('/etc/hostname').read())", "leitura proibida"),
        ("open('/tmp/plano-escrita-proibida', 'w').write('x')", "escrita proibida"),
        ("import socket\nsocket.socket()", "import proibido"),
        ("import os\nos.system('id')", "operação proibida"),
        ("import os\nos.kill(os.getppid(), 9)", "operação proibida"),
        ("import os\nprint(os.listdir('/'))", "proibido"),
    ],
)
def test_gancho_de_auditoria_bloqueia_sozinho(monkeypatch, codigo, trecho):
    """Desliga só a camada 1 (AST): a 2ª e a 3ª (subprocesso isolado + gancho de auditoria) seguram."""
    from cad_ia.script import sandbox

    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)
    r = executar_plano(codigo, _atender_nada, api_cad.nomes_para_sandbox(), timeout=10)
    assert not r.ok, r
    assert trecho in (r.erro or "") or "No module named" in (r.erro or "") or "NameError" in (r.erro or ""), r.erro


def test_programa_nao_toca_o_processo_do_servidor(monkeypatch, tmp_path):
    """Sem o AST, um programa que tenta ler/gravar no servidor (arquivo marcador) não consegue."""
    from cad_ia.script import sandbox

    marcador = tmp_path / "marcador.txt"
    marcador.write_text("segredo")
    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)
    r = executar_plano(f"print(open({str(marcador)!r}).read())", _atender_nada, api_cad.nomes_para_sandbox(), timeout=10)
    assert not r.ok and "segredo" not in (r.saida or "") and "segredo" not in (r.erro or "")
    r = executar_plano(f"open({str(marcador)!r}, 'w').write('x')", _atender_nada, api_cad.nomes_para_sandbox(), timeout=10)
    assert not r.ok and marcador.read_text() == "segredo"


def test_laco_infinito_e_excesso_de_chamadas():
    r = executar_plano("while True:\n    pass\n", _atender_nada, api_cad.nomes_para_sandbox(), timeout=1.5)
    assert not r.ok and "tempo limite" in r.erro
    r = executar_plano("for i in range(50):\n    cad.sel('S1')\n", lambda m: {"ok": True, "conj": {"nome": "S1", "total": 1}},
                       api_cad.nomes_para_sandbox(), timeout=10, max_chamadas=10)
    assert not r.ok and "mais de 10 chamadas" in r.erro


def test_cancelamento_mata_o_programa():
    import threading
    import time

    cancelar = threading.Event()
    threading.Timer(0.5, cancelar.set).start()
    t0 = time.monotonic()
    r = executar_plano("while True:\n    pass\n", _atender_nada, api_cad.nomes_para_sandbox(), timeout=30, cancelar=cancelar)
    assert not r.ok and time.monotonic() - t0 < 10


# ---------------------------------------------------------------- orquestrador: caminho plano


class ProvedorPlano(ProvedorRoteirizado):
    """`gerar` devolve as respostas do roteiro `respostas` na ordem; `executar` segue o roteiro do agente."""

    suporta_plano = True

    def __init__(self, respostas, roteiro_agente=None, **kw):
        super().__init__(roteiro_agente or [("texto", "Resposta do agente.")], **kw)
        self.respostas = list(respostas)
        self.prompts: list[tuple[str, str, bool]] = []
        self.max_tokens: list[int] = []

    async def gerar(self, sistema, texto, imagem=None, max_tokens=1500):
        self.prompts.append((sistema, texto, imagem is not None))
        self.max_tokens.append(max_tokens)
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, float):  # espera (teste de cancelamento)
            await asyncio.sleep(r)
            return Geracao(texto="")
        return Geracao(texto=r, entrada=2400, saida=40, cache=10)


def orq_plano(prov, **kw):
    return Orquestrador(provedores_={"falso": prov}, **kw)


async def pedir(orq, projeto, texto="troque a potência destas tomadas para 200VA", marcacoes=(RET_TOMADA,), **kw):
    p = orq.iniciar(projeto.id, NovoPedido(texto=texto, marcacoes=list(marcacoes), provedor="falso", **kw))
    return await orq.aguardar(p.id, timeout=60)


async def test_plano_resolve_em_uma_ida(projeto):
    prov = ProvedorPlano([bloco("cad.atributos(cad.sel('S1').bloco('TOMADA'), POTENCIA='200')")])
    orq = orq_plano(prov)
    final = await pedir(orq, projeto)
    assert final.status == "concluido", final.erro
    assert prov.sessao is None  # agente não rodou
    assert final.resposta == "Proposta: alterar POTENCIA=200 em 1 TOMADA."
    p = obter_proposta(final.proposta_id)
    assert p.status == "pendente" and [op.op for op in p.operacoes] == ["modificar"] and p.descricao == final.resposta
    assert p.operacoes[0].alteracoes == {"atributos": {"POTENCIA": "200"}}  # operação normal, não OpScript
    u = final.uso
    assert u["modo"] == "plano" and u["escalou"] is False and u["chamadas_modelo"] == 1
    assert u["entrada"] == 2400 and u["saida"] == 40 and u["entrada_cache"] == 10 and len(u["por_ida"]) == 1
    assert u["ferramentas"] == 2 and u["tamanho_inicial"]["ferramentas"] == 0 and u["tamanho_inicial"]["sistema"] > 3000
    assert u["tentativas_plano"] == 1
    sistema, texto, com_img = prov.prompts[0]
    assert "cad.atributos(s, **tags)" in sistema and "Seleções prontas (conjuntos já criados)" in texto
    assert 'cad.sel("S1")' in texto and "selecao=" not in texto and "ver_regiao" not in texto
    assert com_img is False and prov.max_tokens == [1500]
    evs = ler_eventos(projeto.id, final.id)
    assert [e["dados"]["nome"] for e in evs if e["tipo"] == "ferramenta"] == ["cad.sel", "cad.atributos"]
    t = [e["tipo"] for e in evs]
    assert t[-3:] == ["mensagem", "proposta", "fim"] and evs[-1]["dados"]["uso"]["modo"] == "plano"
    assert not any("handle" in json.dumps(e["dados"]) and "1A" in final.resposta for e in evs)


async def test_plano_corrige_na_segunda_ida(projeto):
    prov = ProvedorPlano([
        bloco("cad.atributos(cad.sel('S1').bloco('NAO_EXISTE'), POTENCIA='200')"),  # conjunto vazio
        bloco("cad.atributos(cad.sel('S1').bloco('TOMADA'), POTENCIA='200')"),
    ])
    final = await pedir(orq_plano(prov), projeto)
    assert final.status == "concluido", final.erro
    u = final.uso
    assert u["modo"] == "plano" and u["escalou"] is False and u["chamadas_modelo"] == 2 and u["tentativas_plano"] == 2
    corr = prov.prompts[1][1]
    assert "Seu programa anterior falhou" in corr and "NAO_EXISTE" in corr and "está vazio" in corr
    assert prov.prompts[1][0] == prov.prompts[0][0]  # mesmo sistema (cache de prefixo)
    p = obter_proposta(final.proposta_id)
    assert len(p.operacoes) == 1  # a 1ª tentativa não deixou nada no rascunho


async def test_plano_falha_duas_vezes_escala_para_o_agente(projeto):
    prov = ProvedorPlano(
        ["```python\nx = (\n```", bloco("cad.apagar(cad.sel('S9'))")],
        [("ferramenta", "apagar", {"selecao": "S1"}), ("texto", "Apaguei a tomada.")],
    )
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.status == "concluido", final.erro
    assert final.resposta == "Apaguei a tomada."
    u = final.uso
    assert u["modo"] == "agente" and u["escalou"] is True and u["chamadas_modelo"] == 2  # as 2 do plano
    assert "S9" in u["motivo_escalada"] or "não existe" in u["motivo_escalada"]
    assert prov.sessao is not None and "## Seleções prontas (já feitas, como a ferramenta selecionar)" in prov.sessao.texto_inicial
    p = obter_proposta(final.proposta_id)
    assert [op.op for op in p.operacoes] == ["remover"]  # só o que o agente fez
    textos = [e["dados"]["texto"] for e in ler_eventos(projeto.id, final.id) if e["tipo"] == "status"]
    assert any("passando para o modo agente" in t for t in textos)


async def test_plano_pergunta_nao_gera_proposta(projeto):
    prov = ProvedorPlano(["Qual circuito devo usar: 5 ou 6?"])
    final = await pedir(orq_plano(prov), projeto, texto="mude o circuito")
    assert final.status == "concluido" and final.proposta_id is None
    assert final.resposta == "Qual circuito devo usar: 5 ou 6?"
    assert final.uso["modo"] == "plano" and final.uso["chamadas_modelo"] == 1 and prov.sessao is None
    # cad.perguntar dentro do programa desfaz o que já tinha feito
    prov = ProvedorPlano([bloco("cad.apagar(cad.sel('S1'))\ncad.perguntar('Apago também o eletroduto?')")])
    final = await pedir(orq_plano(prov), projeto)
    assert final.proposta_id is None and final.resposta == "Apago também o eletroduto?"


async def test_plano_consulta_devolve_o_print(projeto):
    prov = ProvedorPlano([bloco("print(len(cad.buscar(bloco='TOMADA')), 'tomadas no desenho')")])
    final = await pedir(orq_plano(prov), projeto, texto="quantas tomadas tem?", marcacoes=())
    assert final.status == "concluido" and final.proposta_id is None and final.resposta == "8 tomadas no desenho"


def test_alertas_graves_da_checagem_forcam_a_correcao():
    graves = ["3 item(ns) saíram da extensão do desenho", "2 nova(s) sobreposição(ões) entre símbolos (ex.: 1A/1B)",
              "POTENCIA=200 sem unidade, mas os valores atuais têm (ex.: 100VA); corrija com alterar_atributos"]
    assert all(plano._GRAVE.search(a) for a in graves)
    for leve in ("8 ponta(s) de eletroduto ficaram soltas (até 0.4 do símbolo)", "2 trecho(s) ortogonal(is) ficaram inclinados (até 8.2°)",
                 "M1: 1 só cruzam a borda e ficaram"):
        assert not plano._GRAVE.search(leve)


async def test_plano_programa_sem_efeito_corrige(projeto):
    prov = ProvedorPlano([bloco("x = cad.sel('S1')"), bloco("cad.apagar(cad.sel('S1'))")])
    final = await pedir(orq_plano(prov), projeto)
    assert final.status == "concluido" and final.uso["chamadas_modelo"] == 2
    assert "não propôs nenhuma alteração" in prov.prompts[1][1]


async def test_modo_forcado_e_configuracao(projeto, monkeypatch):
    from cad_ia import config

    # agente forçado: nem chama gerar
    prov = ProvedorPlano(["não deveria"], [("texto", "do agente")])
    final = await pedir(orq_plano(prov), projeto, modo="agente")
    assert final.resposta == "do agente" and final.uso["modo"] == "agente" and final.uso["escalou"] is False and prov.prompts == []
    # configuração global = agente
    monkeypatch.setattr(config, "MODO_IA", "agente")
    prov = ProvedorPlano(["não deveria"], [("texto", "do agente")])
    final = await pedir(orq_plano(prov), projeto)
    assert final.uso["modo"] == "agente" and prov.prompts == []
    # pedido força plano mesmo com a configuração em agente
    prov = ProvedorPlano([bloco("cad.apagar(cad.sel('S1'))")])
    final = await pedir(orq_plano(prov), projeto, modo="plano")
    assert final.uso["modo"] == "plano" and final.proposta_id
    monkeypatch.setattr(config, "MODO_IA", "auto")
    # plano forçado: falhou = erro, sem escalar
    prov = ProvedorPlano([bloco("cad.voar()"), bloco("cad.voar()")], [("texto", "não deveria rodar")])
    final = await pedir(orq_plano(prov), projeto, modo="plano")
    assert final.status == "erro" and "modo plano" in final.erro and prov.sessao is None
    assert final.uso["modo"] == "plano" and final.uso["chamadas_modelo"] == 2


async def test_provedor_sem_plano_vai_para_o_agente_e_modo_plano_e_recusado(projeto):
    prov = ProvedorRoteirizado([("texto", "do agente")])  # suporta_plano = False
    orq = Orquestrador(provedores_={"falso": prov})
    final = await pedir(orq, projeto)
    assert final.resposta == "do agente" and final.uso["modo"] == "agente" and final.uso["escalou"] is False
    with pytest.raises(ErroPedido, match="não suporta o modo plano"):
        orq.iniciar(projeto.id, NovoPedido(texto="x", provedor="falso", modo="plano"))


async def test_plano_erro_do_provedor_escala_em_auto(projeto):
    prov = ProvedorPlano([ErroProvedor("HTTP 400")], [("texto", "do agente")])
    final = await pedir(orq_plano(prov), projeto)
    assert final.status == "concluido" and final.resposta == "do agente" and final.uso["escalou"] is True


async def test_plano_cancelamento_e_prazo(projeto):
    prov = ProvedorPlano([30.0])
    orq = orq_plano(prov)
    p = orq.iniciar(projeto.id, NovoPedido(texto="x", marcacoes=[RET_TOMADA], provedor="falso"))
    await asyncio.sleep(0.5)
    f = await orq.cancelar(p.id)
    assert f.status == "cancelado" and f.uso["modo"] == "plano" and f.proposta_id is None
    prov = ProvedorPlano([30.0])
    orq = orq_plano(prov, prazo_s=0.5)
    f = await pedir(orq, projeto)
    assert "Tempo limite" in f.erro and f.uso["modo"] == "plano"


async def test_plano_ajuste_de_proposta_parte_das_operacoes_dela(projeto):
    prov = ProvedorPlano([bloco("cad.atributos(cad.sel('S1'), CIRCUITO='7')")])
    orq = orq_plano(prov)
    f1 = await pedir(orq, projeto)
    prov2 = ProvedorPlano([bloco("cad.mover(cad.sel('S1'), dx=0.1)")])
    orq2 = orq_plano(prov2)
    p = orq2.iniciar(projeto.id, NovoPedido(texto="e mova também", marcacoes=[RET_TOMADA], provedor="falso", proposta_id=f1.proposta_id))
    f2 = await orq2.aguardar(p.id, timeout=60)
    assert f2.status == "concluido", f2.erro
    assert [op.op for op in obter_proposta(f2.proposta_id).operacoes] == ["modificar", "transformar"]
    assert "Proposta a ajustar" in prov2.prompts[0][1]


def test_imagem_do_plano_local_so_para_criar():
    from cad_ia.ia.contexto import imagem_do_plano

    m = [RET_TOMADA]
    assert imagem_do_plano("local", "adicione uma TUG do circuito 3", m, None) is True
    assert imagem_do_plano("local", "mova esta tomada 30 cm para a direita", m, None) is False
    assert imagem_do_plano("local", "mude para o circuito 5", m, None) is False
    assert imagem_do_plano("claude", "mova esta tomada 30 cm para a direita", m, None) is True  # critério de sempre
