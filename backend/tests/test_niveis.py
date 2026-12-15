"""Fase 5: roteamento por nível, teto de custo da escalada, resumo do plano para o agente, conferência de intenção,
limites contra DoS (copiar em massa) e `girar` no próprio ponto. Sem modelo real."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from cad_ia import armazenamento as arm
from cad_ia import config
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia import plano
from cad_ia.ia.orquestrador import Orquestrador, Roteamento, nome_curto, rotear
from cad_ia.ia.pedidos import ler_eventos
from cad_ia.modelos import Marcacao, NovoPedido
from cad_ia.script import api_cad

from tests.test_conjuntos import GRANDE, ctx_grande  # noqa: F401 - fixture
from tests.test_plano import RET_TOMADA, ProvedorPlano, bloco, orq_plano, pedir

SUP = {"local": True, "claude-rapido": True, "claude": True}
LIVRES = {"local": True, "claude-rapido": True, "claude": True}


# ---------------------------------------------------------------- roteamento (função pura)


def test_rotear_padrao_usa_o_provedor_do_pedido():
    r = rotear("local", False, "auto", None, None, SUP, LIVRES)
    assert r == Roteamento("auto", "local", "local", "")


def test_rotear_configuracao_por_nivel():
    r = rotear("claude", False, "auto", "local", "claude", SUP, LIVRES)
    assert (r.provedor_plano, r.provedor_agente, r.queda) == ("local", "claude", "")


def test_rotear_usuario_forca_o_provedor_nos_dois_niveis():
    r = rotear("claude", True, "auto", "local", "claude-rapido", SUP, LIVRES)
    assert (r.provedor_plano, r.provedor_agente) == ("claude", "claude")


def test_rotear_queda_quando_o_barato_esta_indisponivel():
    r = rotear("claude", False, "auto", "local", "claude", SUP, {**LIVRES, "local": False})
    assert (r.provedor_plano, r.provedor_agente) == ("claude", "claude") and "indisponível" in r.queda


def test_rotear_provedor_sem_plano_cai_ou_vai_direto_ao_agente():
    sup = {**SUP, "falso": False}
    assert rotear("falso", False, "auto", None, None, sup, {**LIVRES, "falso": True}).provedor_plano is None
    assert rotear("claude", False, "auto", "falso", None, sup, {**LIVRES, "falso": True}).provedor_plano == "claude"


def test_rotear_modo_agente_nao_tem_plano_e_provedor_desconhecido_na_config_e_ignorado():
    assert rotear("local", False, "agente", "local", None, SUP, LIVRES).provedor_plano is None
    r = rotear("local", False, "auto", "nao-existe", "tambem-nao", SUP, LIVRES)
    assert (r.provedor_plano, r.provedor_agente) == ("local", "local")


def test_nomes_curtos():
    assert nome_curto("local") == "Qwen local" and nome_curto("claude") == "Claude Opus" and nome_curto("x") == "x"


async def test_status_e_nivel_do_plano(projeto):
    prov = ProvedorPlano([bloco("cad.atributos(cad.sel('S1').bloco('TOMADA'), POTENCIA='200')")], id_="falso")
    final = await pedir(orq_plano(prov), projeto)
    assert final.uso["nivel"] == 1 and final.uso["modo"] == "plano"
    textos = [e["dados"]["texto"] for e in ler_eventos(projeto.id, final.id) if e["tipo"] == "status"]
    assert "Plano rápido (falso)" in textos
    assert final.uso["etapas"]["plano"]["idas"] == 1


# ---------------------------------------------------------------- teto da escalada


class ProvedorGuloso(ProvedorPlano):
    """Agente que gasta 10 mil tokens por ida e só pede ferramentas (nunca responde): o teto tem de cortá-lo."""

    def __init__(self, respostas, passos, **kw):
        super().__init__(respostas, **kw)
        self.passos = passos
        self.executadas = 0

    async def executar(self, sessao):
        self.sessao = sessao
        uso = sessao.extras["uso"]
        for passo in self.passos:
            uso["chamadas_modelo"] = uso.get("chamadas_modelo", 0) + 1
            uso["entrada"] = uso.get("entrada", 0) + 10_000
            uso.setdefault("por_ida", []).append({"entrada": 10_000, "saida": 10, "cache": 0})
            await sessao.executar_ferramenta(*passo)
            self.executadas += 1
        return "terminei"


FALHAS = ["```python\nx = (\n```", bloco("cad.apagar(cad.sel('S9'))")]


async def test_escalada_estoura_o_teto_sem_proposta_parcial(projeto):
    # nenhuma edição passou: ao bater no teto (40 mil tokens) a resposta é honesta e NÃO há proposta
    passos = [("selecionar", {"marcacao": "M1"})] * 10
    prov = ProvedorGuloso(FALHAS, passos, id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.status == "concluido", final.erro
    assert final.resposta.startswith("Não consegui resolver com segurança")
    # diz o que tentou e por que falhou, em uma frase, com UMA sugestão; sem o erro interno do programa
    assert "tentei apagar, mas não achei o que o pedido cita" in final.resposta and "Sugestão: marque" in final.resposta
    assert "Não deixei nenhuma proposta" in final.resposta and "S9" not in final.resposta and "ErroCad" not in final.resposta
    assert final.proposta_id is None
    assert prov.executadas == 3  # a 4ª ida já somava 40 mil tokens: a ferramenta pedida nela foi cortada
    assert final.uso["orcamento_esgotado"] is True and final.uso["nivel"] == 2 and final.uso["escalou"] is True
    assert final.uso["etapas"]["agente"]["idas"] == 4 and final.uso["etapas"]["agente"]["entrada"] == 40_000


async def test_escalada_estoura_por_idas(projeto):
    orq = orq_plano(ProvedorGuloso(FALHAS, [("selecionar", {"marcacao": "M1"})] * 10, id_="falso"))
    orq.escalada_max_tokens = 10**9
    orq.escalada_max_idas = 3
    prov = orq._provedores["falso"]
    final = await pedir(orq, projeto, texto="apague só a tomada")
    assert prov.executadas == 2 and final.uso["orcamento_esgotado"] is True and final.proposta_id is None


async def test_escalada_mantem_o_rascunho_que_passou_na_checagem(projeto):
    passos = [("apagar", {"selecao": "S1"})] + [("selecionar", {"marcacao": "M1"})] * 9
    prov = ProvedorGuloso(FALHAS, passos, id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.status == "concluido" and final.proposta_id is not None
    assert final.resposta.startswith("Parei no limite de análise") and "passou na checagem" in final.resposta
    assert final.uso["orcamento_esgotado"] is True


async def test_agente_direto_nao_tem_o_teto_da_escalada(projeto):
    prov = ProvedorGuloso([], [("selecionar", {"marcacao": "M1"})] * 8, id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada", modo="agente")
    assert final.resposta == "terminei" and prov.executadas == 8 and not final.uso.get("orcamento_esgotado")


async def test_agente_escalado_recebe_o_resumo_do_que_o_plano_tentou(projeto):
    prov = ProvedorPlano(FALHAS, [("texto", "Pronto, sem mudanças.")], id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.uso["escalou"] is True
    texto = prov.sessao.texto_inicial
    assert "## O plano rápido já tentou e falhou" in texto and "tentativa 1" in texto and "tentativa 2" in texto
    assert "cad.apagar(cad.sel('S9'))" in texto and len(texto.split("## O plano rápido já tentou")[1]) < 1200


def test_resumo_para_agente_e_curto():
    r = plano.resumo_para_agente(["x = (\n" * 50, "cad.apagar(cad.sel('S9'))"], ["erro " * 200, "S9 não existe"])
    assert len(r) <= 900 and "tentativa 1" in r


# ---------------------------------------------------------------- Nível 0 pelo orquestrador


async def test_nivel_0_mover_por_medida_sem_ia(projeto):
    from cad_ia.armazenamento import obter_proposta

    prov = ProvedorPlano([], disponivel=False, id_="falso")  # qualquer ida ao modelo falharia
    final = await pedir(orq_plano(prov), projeto, texto="mova isso 30 cm para a direita")
    assert final.status == "concluido", final.erro
    assert final.uso["nivel"] == 0 and final.uso["atalho"] == "mover" and final.uso["chamadas_modelo"] == 0
    p = obter_proposta(final.proposta_id)
    assert [op.op for op in p.operacoes] == ["transformar"] and abs(p.operacoes[0].dx - 0.3) < 1e-9 and p.operacoes[0].dy == 0
    assert final.resposta.startswith("Proposta: mover")


async def test_nivel_0_nao_dispara_com_qualificador(projeto):
    prov = ProvedorPlano([bloco("cad.mover(cad.sel('S1'), dx=0.3, dy=0)")], id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="mova só a tomada 30 cm para a direita")
    assert final.uso["nivel"] == 1 and final.uso["chamadas_modelo"] == 1


# ---------------------------------------------------------------- conferência de intenção


class _Api:
    def __init__(self, afetados=(), deslocamentos=(), doc=None):
        self.afetados, self.deslocamentos, self._d = set(afetados), list(deslocamentos), doc

    def _doc(self):
        return self._d


class _Doc:
    def __init__(self, ents):
        self.ents = ents

    def entidade(self, h):
        t, b = self.ents[h]
        return SimpleNamespace(tipo=t, bloco=SimpleNamespace(nome=b) if b else None, camada="X")


DOC = _Doc({"a": ("INSERT", "TUG"), "b": ("INSERT", "PONTO_LUZ"), "c": ("TEXT", None)})


def test_intencao_tipo_citado_sem_filtro():
    it = plano.Intencao("apague as tomadas")
    assert "tomada" in plano.checar_intencao(it, _Api({"a", "b"}, doc=DOC))
    assert plano.checar_intencao(it, _Api({"a"}, doc=DOC)) is None
    # negação, dois tipos citados ou nenhum tipo: sem conferência
    assert plano.checar_intencao(plano.Intencao("apague tudo menos as tomadas"), _Api({"b"}, doc=DOC)) is None
    assert plano.checar_intencao(plano.Intencao("aproxime as tomadas dos pontos de luz"), _Api({"a", "b"}, doc=DOC)) is None
    assert plano.checar_intencao(plano.Intencao("apague isso"), _Api({"a", "b"}, doc=DOC)) is None


def test_intencao_itens_fora_da_selecao():
    it = plano.Intencao("apague isso", selecionados={"a"}, com_area=True)
    assert "FORA da seleção" in plano.checar_intencao(it, _Api({"a", "b"}, doc=DOC))
    assert plano.checar_intencao(it, _Api({"a"}, doc=DOC)) is None
    assert plano.checar_intencao(plano.Intencao("apague todos os textos", selecionados={"a"}, com_area=True), _Api({"c"}, doc=DOC)) is None


def test_intencao_distancia_e_sentido():
    it = plano.Intencao("mova isso 30 cm para a direita", fator_m=1.0)
    assert plano.checar_intencao(it, _Api(deslocamentos=[("mover", 0.3, 0)])) is None
    assert "30 cm" in plano.checar_intencao(it, _Api(deslocamentos=[("mover", 3.0, 0)]))
    assert "direita" in plano.checar_intencao(it, _Api(deslocamentos=[("mover", -0.3, 0)]))
    assert "direita" in plano.checar_intencao(it, _Api(deslocamentos=[("mover", 0, 0.3)]))
    # desenho em mm: 30 cm = 300 unidades
    assert plano.checar_intencao(plano.Intencao("mova isso 30 cm para a direita", fator_m=0.001), _Api(deslocamentos=[("mover", 300, 0)])) is None
    # seta, aproximar e duas medidas: sem conferência
    assert plano.checar_intencao(it, _Api(deslocamentos=[("mover_seta", 5, 0)])) is None
    assert plano.checar_intencao(plano.Intencao("mova 30 cm e depois 10 cm", fator_m=1.0), _Api(deslocamentos=[("mover", 3, 0)])) is None
    assert plano.checar_intencao(plano.Intencao("sobe 20 cm", fator_m=1.0), _Api(deslocamentos=[("mover", 0, -0.2)])) is not None


async def test_plano_volta_ao_modelo_quando_o_deslocamento_nao_bate(projeto):
    prov = ProvedorPlano([bloco("cad.mover(cad.sel('S1'), dx=3, dy=0)"), bloco("cad.mover(cad.sel('S1'), dx=0.3, dy=0)")], id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="mova os itens aqui, 30 cm para a direita, só isso")
    assert final.status == "concluido", final.erro
    assert final.uso["chamadas_modelo"] == 2 and "deslocou 3" in prov.prompts[1][1]


# ---------------------------------------------------------------- DoS: copiar em massa


def test_copiar_em_massa_e_recusado_rapido(ctx_grande):  # noqa: F811
    F = carregar_ferramentas()
    sel = F["buscar"].chamar(ctx_grande, {"camada": "*", "limite": 1})
    api = api_cad.ApiCad(ctx_grande, F)
    t0 = time.monotonic()
    for i in range(5):
        r = api.atender({"m": "copiar", "a": [{"$c": sel["conjunto"]}], "k": {"dx": 0.001 * (i + 1), "vezes": 50}})
        assert r["ok"] is False and "limite" in r["erro"]
    assert time.monotonic() - t0 < 5
    assert not ctx_grande.rascunho.operacoes


def test_tetos_de_criadas_e_tocadas(projeto, monkeypatch):
    from cad_ia.ferramentas_cad import cad

    F = carregar_ferramentas()
    ctx = Contexto(projeto.id, 1, arm.nova_proposta(projeto.id, "t"), extras={})
    r = F["buscar"].chamar(ctx, {"tipo": "INSERT", "limite": 1})
    F["copiar"].chamar(ctx, {"selecao": r["conjunto"], "dx": 1.0, "vezes": 2})  # pequeno: passa
    monkeypatch.setattr(cad, "MAX_CRIADAS", 3)
    with pytest.raises(ErroFerramenta, match="limite"):
        F["copiar"].chamar(ctx, {"selecao": r["conjunto"], "dx": 5.0, "vezes": 50})
    monkeypatch.setattr(cad, "MAX_CRIADAS", 10**6)
    monkeypatch.setattr(cad, "MAX_TOCADAS", 2)
    with pytest.raises(ErroFerramenta, match="tocadas"):
        F["apagar"].chamar(ctx, {"selecao": r["conjunto"]})


def test_erro_interno_nao_vaza_detalhe(projeto, monkeypatch):
    ctx = Contexto(projeto.id, 1, arm.nova_proposta(projeto.id, "t"), extras={})
    api = api_cad.ApiCad(ctx, carregar_ferramentas())

    def quebra(**_k):
        raise RuntimeError("segredo /etc/passwd")

    monkeypatch.setattr(api, "_f_sel", quebra)
    r = api.atender({"m": "sel", "a": ["S1"], "k": {}})
    assert r["ok"] is False and "segredo" not in r["erro"] and "RuntimeError" not in r["erro"] and "falha interna" in r["erro"]


# ---------------------------------------------------------------- girar no próprio ponto


def test_girar_simbolo_gira_no_proprio_ponto(projeto):
    from cad_ia.documento import abrir_documento

    ctx = Contexto(projeto.id, 1, arm.nova_proposta(projeto.id, "t"), extras={"marcacoes": [RET_TOMADA]})
    api = api_cad.ApiCad(ctx, carregar_ferramentas())
    s = api.atender({"m": "buscar", "a": [], "k": {"bloco": "TOMADA", "regiao": [0.1, 0.1, 0.7, 0.55]}})["conj"]["nome"]
    antes = abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=5)
    r = api.atender({"m": "girar", "a": [{"$c": s}, 90], "k": {}})
    assert r["ok"], r
    from cad_ia.alteracoes import calcular_previa

    previa = calcular_previa(ctx.rascunho)
    m = previa.modificadas[0]
    assert m.depois.bloco.rotacao != m.antes.bloco.rotacao
    assert m.depois.geometria["ponto"][:2] == pytest.approx(m.antes.geometria["ponto"][:2], abs=1e-6)
    assert antes


# ---------------------------------------------------------------- isolamento indisponível / programa abandonado


def _falso_rodar(**campos):
    def f(codigo, ctx, ferramentas, cancelar):
        api = api_cad.ApiCad(ctx, ferramentas)
        return api, SimpleNamespace(ok=False, erro="isolamento indisponível", pergunta=None, saida="", **campos)

    return f


async def test_isolamento_indisponivel_escala_sem_pedir_correcao(projeto, monkeypatch):
    monkeypatch.setattr(plano, "_rodar_programa", _falso_rodar(indisponivel=True, abandonado=False))
    prov = ProvedorPlano([bloco("cad.apagar(cad.sel('S1'))")], [("texto", "Resposta do agente.")], id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.status == "concluido" and final.uso["escalou"] is True
    assert final.uso["chamadas_modelo"] == 1  # nenhuma ida de correção


async def test_programa_abandonado_encerra_com_erro(projeto, monkeypatch):
    monkeypatch.setattr(plano, "_rodar_programa", _falso_rodar(indisponivel=False, abandonado=True))
    prov = ProvedorPlano([bloco("cad.apagar(cad.sel('S1'))")], id_="falso")
    final = await pedir(orq_plano(prov), projeto, texto="apague só a tomada")
    assert final.status == "erro" and "abandonado" in final.erro and prov.sessao is None


def test_saude_expoe_o_isolamento():
    from fastapi.testclient import TestClient

    from cad_ia.app import app

    r = TestClient(app).get("/api/saude").json()
    assert r["ok"] is True and "pronto" in r["isolamento"] and "modo" in r["isolamento"]


def test_api_abandonada_nao_edita_mais(projeto):
    ctx = Contexto(projeto.id, 1, arm.nova_proposta(projeto.id, "t"), extras={"selecoes": {"S1": ["1A"]}})
    api = api_cad.ApiCad(ctx, carregar_ferramentas())
    api.abandonado = True
    r = api.atender({"m": "apagar", "a": ["S1"], "k": {}})
    assert r["ok"] is False and "abandonado" in r["erro"] and not ctx.rascunho.operacoes
