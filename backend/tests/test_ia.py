"""Testes unitários da camada de IA com provedor falso (roteirizado) e núcleo falso."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel, Field

from cad_ia import config
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, Ferramenta
from cad_ia.ia import api as ia_api
from cad_ia.ia import contexto as ctxmod
from cad_ia.ia.execucao import schema_simples
from cad_ia.ia.mcp_servidor import SessaoMCP, criar_servidor
from cad_ia.ia.orquestrador import ErroPedido, Orquestrador
from cad_ia.ia.pedidos import ler_eventos, localizar_pedido
from cad_ia.ia.provedores import Disponibilidade, ErroProvedor, Provedor, Sessao
from cad_ia.modelos import (
    BlocoInfo,
    Caixa,
    Camada,
    DefinicaoBloco,
    Entidade,
    Marcacao,
    NovaEntidade,
    NovoPedido,
    OpAdicionar,
    OpModificar,
    Previa,
    Projeto,
    Proposta,
)

PNG_FALSO = b"\x89PNG\r\n\x1a\nfalso"


# ---------------------------------------------------------------- núcleo falso


class DocFalso:
    def __init__(self) -> None:
        self.ents = [
            Entidade(
                handle="1A",
                tipo="INSERT",
                camada="TOMADAS",
                bloco=BlocoInfo(nome="TUG", atributos={"CIRCUITO": "3", "POT": "100"}, rotacao=90),
                geometria={"ponto": [100.0, 200.0]},
                caixa=Caixa(x0=95, y0=195, x1=105, y1=205),
            ),
            Entidade(
                handle="2B",
                tipo="LINE",
                camada="PAREDES",
                geometria={"inicio": [0.0, 0.0], "fim": [500.0, 0.0]},
                caixa=Caixa(x0=0, y0=0, x1=500, y1=0),
            ),
            Entidade(
                handle="3C",
                tipo="TEXT",
                camada="TEXTOS",
                geometria={"ponto": [110.0, 210.0], "texto": "C3", "altura": 2.5, "rotacao": 0},
            ),
        ]

    def extensao(self) -> Caixa:
        return Caixa(x0=0, y0=0, x1=1000, y1=800)

    def unidades(self) -> str:
        return "cm"

    def entidades_na_caixa(self, caixa, camadas=None, tipos=None, limite=500):
        return self.ents[:limite]

    def camadas(self):
        return [Camada(nome="TOMADAS", quantidade=10), Camada(nome="PAREDES", quantidade=50)]

    def blocos(self):
        return [DefinicaoBloco(nome="TUG", atributos=["CIRCUITO", "POT"], quantidade=10)]


class NucleoFalso:
    def __init__(self) -> None:
        self.projeto = Projeto(
            id="proj1",
            nome="Casa teste",
            criado_em=datetime.now(timezone.utc),
            formato_original="dxf",
            arquivo_original="casa.dxf",
            versao_atual=1,
            unidades="cm",
        )
        self.propostas: dict[str, Proposta] = {}
        self.descartadas: list[str] = []
        self.conversa: list[dict] = []
        self.renders: list[dict] = []
        self.previa_falha = False

    def obter_projeto(self, projeto_id):
        if projeto_id != self.projeto.id:
            raise FileNotFoundError(projeto_id)
        return self.projeto

    def listar_projetos(self):
        return [self.projeto]

    def nova_proposta(self, projeto_id, descricao="", pedido_id=None):
        p = Proposta(
            id=uuid.uuid4().hex[:12],
            projeto_id=projeto_id,
            versao_base=self.projeto.versao_atual,
            descricao=descricao,
            criada_em=datetime.now(timezone.utc),
            pedido_id=pedido_id,
        )
        self.propostas[p.id] = p.model_copy(deep=True)
        return p

    def salvar_proposta(self, proposta):
        self.propostas[proposta.id] = proposta.model_copy(deep=True)

    def obter_proposta(self, pid):
        return self.propostas[pid].model_copy(deep=True)

    def descartar_proposta(self, proposta):
        self.descartadas.append(proposta.id)
        self.propostas.pop(proposta.id, None)

    def anexar_conversa(self, projeto_id, registro):
        self.conversa.append(registro)

    def ler_conversa(self, projeto_id):
        return list(self.conversa)

    def abrir_documento(self, projeto_id, versao=None):
        return DocFalso()

    def calcular_previa(self, proposta):
        if self.previa_falha:
            raise RuntimeError("sem prévia")
        return Previa(adicionadas=[], caixa=Caixa(x0=0, y0=0, x1=1, y1=1))

    def preparar_previa(self, proposta):
        proposta.previa = self.calcular_previa(proposta)

    def renderizar(self, projeto_id, caixa, largura=1600, proposta=None, marcacoes=None, versao=None):
        self.renders.append({"caixa": caixa, "marcacoes": marcacoes, "proposta": proposta})
        return PNG_FALSO


# ---------------------------------------------------------------- ferramentas falsas


class EntradaVazia(BaseModel):
    pass


class EntradaInserir(BaseModel):
    bloco: str = Field(description="nome do bloco")
    x: float
    y: float
    circuito: str | None = None


class EntradaAtributos(BaseModel):
    handle: str
    atributos: dict[str, str]


def _consultar(ctx: Contexto, entrada: EntradaVazia) -> dict:
    return {"entidades": [{"handle": "1A", "tipo": "INSERT"}], "total": 1}


def _ver_regiao(ctx: Contexto, entrada: EntradaVazia) -> dict:
    return {"imagem_png_base64": base64.b64encode(PNG_FALSO).decode(), "caixa": [0, 0, 1, 1]}


def _inserir(ctx: Contexto, entrada: EntradaInserir) -> dict:
    if entrada.bloco != "TUG":
        raise ErroFerramenta(f"bloco inexistente: {entrada.bloco}")
    atrib = {"CIRCUITO": entrada.circuito} if entrada.circuito else {}
    ctx.rascunho.operacoes.append(
        OpAdicionar(
            entidade=NovaEntidade(
                tipo="INSERT",
                camada="TOMADAS",
                geometria={"ponto": [entrada.x, entrada.y]},
                bloco=BlocoInfo(nome=entrada.bloco, atributos=atrib),
            )
        )
    )
    return {"resumo": f"TUG inserida em ({entrada.x}, {entrada.y})", "operacoes": len(ctx.rascunho.operacoes)}


def _atributos(ctx: Contexto, entrada: EntradaAtributos) -> dict:
    ctx.rascunho.operacoes.append(OpModificar(handle=entrada.handle, alteracoes={"atributos": entrada.atributos}))
    return {"resumo": "atributos alterados"}


def _explode(ctx: Contexto, entrada: EntradaVazia) -> dict:
    raise ZeroDivisionError("bug")


FERRAMENTAS = {
    f.nome: f
    for f in [
        Ferramenta("consultar_regiao", "consulta", EntradaVazia, _consultar),
        Ferramenta("ver_regiao", "imagem", EntradaVazia, _ver_regiao),
        Ferramenta("inserir_bloco", "insere bloco", EntradaInserir, _inserir, edita=True),
        Ferramenta("alterar_atributos", "altera atributos", EntradaAtributos, _atributos, edita=True),
        Ferramenta("explode", "bug", EntradaVazia, _explode),
    ]
}


# ---------------------------------------------------------------- provedor falso


class ProvedorRoteirizado(Provedor):
    """Executa um roteiro: ("ferramenta", nome, args) | ("esperar", s) | ("erro", msg) | ("texto", final)."""

    def __init__(self, roteiro: list[tuple], disponivel: bool = True, id_: str = "falso") -> None:
        self.id = id_
        self.nome = "Falso"
        self.roteiro = roteiro
        self.disp = disponivel
        self.sessao: Sessao | None = None
        self.resultados: list[Any] = []

    async def disponibilidade(self) -> Disponibilidade:
        return Disponibilidade(self.disp, "ok" if self.disp else "desligado para teste")

    async def executar(self, sessao: Sessao) -> str:
        self.sessao = sessao
        for passo in self.roteiro:
            if passo[0] == "ferramenta":
                self.resultados.append(await sessao.executar_ferramenta(passo[1], passo[2]))
            elif passo[0] == "esperar":
                await asyncio.sleep(passo[1])
            elif passo[0] == "erro":
                raise ErroProvedor(passo[1])
            elif passo[0] == "pensar":
                sessao.emitir("pensamento", {"texto": passo[1]})
            elif passo[0] == "texto":
                return passo[1]
        return ""


@pytest.fixture
def dados(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DADOS", tmp_path)
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    return tmp_path


@pytest.fixture
def nucleo():
    return NucleoFalso()


def orquestrador(nucleo, roteiro, **kw) -> tuple[Orquestrador, ProvedorRoteirizado]:
    prov = ProvedorRoteirizado(roteiro, **kw)
    return Orquestrador(nucleo=nucleo, provedores_={"falso": prov}, ferramentas=FERRAMENTAS), prov


RET = Marcacao(id="m1", tipo="retangulo", pontos=[(90, 190), (130, 220)])
TXT = Marcacao(id="m2", tipo="texto", pontos=[(120, 230)], texto="aqui")


def tipos(eventos):
    return [e["tipo"] for e in eventos]


# ---------------------------------------------------------------- orquestrador


async def test_fluxo_completo_gera_proposta_pendente(dados, nucleo):
    orq, prov = orquestrador(
        nucleo,
        [
            ("pensar", "vou olhar a região"),
            ("ferramenta", "consultar_regiao", {}),
            ("ferramenta", "inserir_bloco", {"bloco": "TUG", "x": 120, "y": 200, "circuito": "3"}),
            ("ferramenta", "ver_regiao", {}),
            ("texto", "Propus 1 TUG do circuito 3 na parede marcada.\n\nConfira a altura."),
        ],
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="adicione uma TUG do circuito 3", marcacoes=[RET, TXT], provedor="falso"))
    assert pedido.status == "em_andamento"
    final = await orq.aguardar(pedido.id, timeout=5)

    assert final.status == "concluido"
    assert final.resposta.startswith("Propus 1 TUG")
    assert final.proposta_id
    prop = nucleo.propostas[final.proposta_id]
    assert prop.status == "pendente"
    assert prop.previa is not None
    assert len(prop.operacoes) == 1
    assert prop.descricao == "Propus 1 TUG do circuito 3 na parede marcada."
    assert prop.pedido_id == pedido.id

    evs = ler_eventos("proj1", pedido.id)
    t = tipos(evs)
    assert t[0] == "status" and t[-1] == "fim"
    assert t.count("ferramenta") == 3
    assert "pensamento" in t
    assert t[-3:] == ["mensagem", "proposta", "fim"]
    assert evs[-1]["dados"]["status"] == "concluido" and "uso" in evs[-1]["dados"]
    assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))
    ev_ins = [e for e in evs if e["tipo"] == "ferramenta"][1]["dados"]
    assert ev_ins["nome"] == "inserir_bloco" and ev_ins["argumentos"]["circuito"] == "3"
    assert "TUG inserida" in ev_ins["resumo"]

    # contexto entregue ao provedor
    s = prov.sessao
    assert s.imagem_inicial == PNG_FALSO
    assert "M1 (retângulo)" in s.texto_inicial and 'texto: "aqui"' in s.texto_inicial
    assert "1A INSERT [TOMADAS] bloco=TUG {CIRCUITO=3,POT=100} em (100,200) rot=90" in s.texto_inicial
    assert "TUG ×10" in s.texto_inicial
    assert "atributos: CIRCUITO, POT" in s.texto_inicial
    assert "unidades: cm" in s.texto_inicial
    assert nucleo.renders[0]["marcacoes"] == [RET, TXT]
    # imagem de ferramenta chega como bytes
    assert prov.resultados[2].imagem_png == PNG_FALSO and '"imagem":"anexada"' in prov.resultados[2].texto

    # pedido persistido e conversa
    assert localizar_pedido(pedido.id).status == "concluido"
    assert [r["papel"] for r in nucleo.conversa] == ["usuario", "ia"]
    assert nucleo.conversa[1]["proposta_id"] == final.proposta_id


async def test_sem_operacoes_descarta_rascunho(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("ferramenta", "consultar_regiao", {}), ("texto", "Qual circuito? Achei 3 e 5.")])
    pedido = orq.iniciar("proj1", NovoPedido(texto="mude isso", marcacoes=[RET], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "concluido"
    assert final.proposta_id is None
    assert final.resposta == "Qual circuito? Achei 3 e 5."
    assert len(nucleo.descartadas) == 1
    assert "proposta" not in tipos(ler_eventos("proj1", pedido.id))


async def test_cancelamento(dados, nucleo):
    orq, _ = orquestrador(
        nucleo,
        [("ferramenta", "inserir_bloco", {"bloco": "TUG", "x": 1, "y": 2}), ("esperar", 30), ("texto", "nunca")],
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    await asyncio.sleep(0.2)
    assert orq.em_execucao(pedido.id)
    final = await orq.cancelar(pedido.id)
    assert final.status == "cancelado"
    assert final.proposta_id is None
    assert nucleo.descartadas  # operações parciais não viram proposta
    evs = ler_eventos("proj1", pedido.id)
    assert evs[-1]["tipo"] == "fim" and evs[-1]["dados"]["status"] == "cancelado"
    assert nucleo.conversa[-1]["status"] == "cancelado"


async def test_erro_do_provedor(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("ferramenta", "inserir_bloco", {"bloco": "TUG", "x": 1, "y": 2}), ("erro", "caiu a conexão")])
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "erro"
    assert final.erro == "Caiu a conexão"
    evs = ler_eventos("proj1", pedido.id)
    assert tipos(evs)[-2:] == ["erro", "fim"]
    assert evs[-2]["dados"]["texto"] == "Caiu a conexão"
    assert nucleo.descartadas


async def test_provedor_indisponivel(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("texto", "não chega aqui")], disponivel=False)
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "erro" and "Desligado para teste" in final.erro


async def test_erros_de_ferramenta_viram_mensagem(dados, nucleo):
    orq, prov = orquestrador(
        nucleo,
        [
            ("ferramenta", "inserir_bloco", {"bloco": "XYZ", "x": 1, "y": 2}),
            ("ferramenta", "inserir_bloco", {"bloco": "TUG"}),
            ("ferramenta", "explode", {}),
            ("ferramenta", "nao_existe", {}),
            ("texto", "fim"),
        ],
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "concluido"
    r = prov.resultados
    assert all(x.erro for x in r)
    assert "bloco inexistente: XYZ" in r[0].texto
    assert "argumentos inválidos" in r[1].texto and "x:" in r[1].texto
    assert "ZeroDivisionError" in r[2].texto
    assert "desconhecida" in r[3].texto


async def test_limite_de_ferramentas(dados, nucleo):
    orq, prov = orquestrador(nucleo, [("ferramenta", "consultar_regiao", {})] * 4 + [("texto", "ok")])
    orq.max_ferramentas = 2
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    await orq.aguardar(pedido.id, timeout=5)
    assert [x.erro for x in prov.resultados] == [False, False, True, True]
    assert "limite de 2" in prov.resultados[2].texto


async def test_prazo_esgotado(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("esperar", 5)])
    orq.prazo_s = 0.3
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "erro" and "Tempo limite" in final.erro


async def test_ajuste_de_proposta_marca_antiga_obsoleta(dados, nucleo):
    antiga = nucleo.nova_proposta("proj1", "antiga")
    antiga.operacoes.append(OpModificar(handle="1A", alteracoes={"atributos": {"CIRCUITO": "4"}}))
    antiga.status = "pendente"
    nucleo.salvar_proposta(antiga)

    orq, prov = orquestrador(
        nucleo,
        [("ferramenta", "alterar_atributos", {"handle": "1A", "atributos": {"CIRCUITO": "5"}}), ("texto", "Ajustado.")],
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="na verdade circuito 5", proposta_id=antiga.id, provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert "Proposta a ajustar" in prov.sessao.texto_inicial
    nova = nucleo.propostas[final.proposta_id]
    assert len(nova.operacoes) == 2  # copiadas + ajuste
    assert nucleo.propostas[antiga.id].status == "obsoleta"
    assert nucleo.renders[0]["proposta"].id == antiga.id


async def test_ajuste_sem_mudanca_mantem_antiga(dados, nucleo):
    antiga = nucleo.nova_proposta("proj1", "antiga")
    antiga.operacoes.append(OpModificar(handle="1A", alteracoes={"atributos": {"CIRCUITO": "4"}}))
    antiga.status = "pendente"
    nucleo.salvar_proposta(antiga)
    orq, _ = orquestrador(nucleo, [("texto", "Para qual circuito?")])
    pedido = orq.iniciar("proj1", NovoPedido(texto="muda", proposta_id=antiga.id, provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.proposta_id is None
    assert nucleo.propostas[antiga.id].status == "pendente"


async def test_previa_falha_vira_aviso(dados, nucleo):
    nucleo.previa_falha = True
    orq, _ = orquestrador(nucleo, [("ferramenta", "inserir_bloco", {"bloco": "TUG", "x": 1, "y": 2}), ("texto", "ok")])
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    prop = nucleo.propostas[final.proposta_id]
    assert prop.status == "pendente" and prop.previa is None and "prévia" in prop.avisos[0]


async def test_validacoes_de_inicio(dados, nucleo):
    orq, _ = orquestrador(nucleo, [])
    with pytest.raises(ErroPedido) as e:
        orq.iniciar("nao-existe", NovoPedido(texto="x", provedor="falso"))
    assert e.value.codigo == 404
    with pytest.raises(ErroPedido):
        orq.iniciar("proj1", NovoPedido(texto="x", provedor="inexistente"))
    with pytest.raises(ErroPedido):
        orq.iniciar("proj1", NovoPedido(texto="  ", provedor="falso"))


async def test_pedido_orfao_vira_erro(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("esperar", 30)])
    pedido = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    await asyncio.sleep(0.05)
    orq.tarefas[pedido.id].cancel()  # simula o processo morrendo sem finalizar
    orq.tarefas.clear()
    novo = Orquestrador(nucleo=nucleo, provedores_={}, ferramentas={})  # "servidor reiniciado"
    lido = novo.obter_pedido(pedido.id)
    assert lido.status in ("erro", "cancelado")


# ---------------------------------------------------------------- API + SSE


async def test_api_pedido_e_sse(dados, nucleo, monkeypatch):
    orq, _ = orquestrador(
        nucleo,
        [
            ("ferramenta", "inserir_bloco", {"bloco": "TUG", "x": 1, "y": 2}),
            ("esperar", 0.2),
            ("texto", "Feito."),
        ],
    )
    monkeypatch.setattr(ia_api, "ORQUESTRADOR", orq)
    app = FastAPI()
    app.include_router(ia_api.router)
    transporte = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://t") as c:
        r = await c.post("/api/projetos/proj1/pedidos", json={"texto": "x", "provedor": "falso", "marcacoes": [RET.model_dump()]})
        assert r.status_code == 200, r.text
        pid = r.json()["id"]
        r = await c.get(f"/api/pedidos/{pid}/eventos")
        assert r.status_code == 200
        blocos = [b for b in r.text.replace("\r\n", "\n").split("\n\n") if "event:" in b]
        eventos = []
        for b in blocos:
            linhas = dict(l.split(": ", 1) for l in b.split("\n") if ": " in l)
            eventos.append((linhas["event"], json.loads(linhas["data"]), int(linhas["id"])))
        assert eventos[-1][0] == "fim" and eventos[-1][1]["status"] == "concluido"
        assert "proposta" in [e[0] for e in eventos]
        assert [e[2] for e in eventos] == list(range(1, len(eventos) + 1))

        # reconexão: só o que falta depois do Last-Event-ID
        r = await c.get(f"/api/pedidos/{pid}/eventos", headers={"Last-Event-ID": str(len(eventos) - 1)})
        assert r.text.count("event:") == 1 and "event: fim" in r.text

        r = await c.get(f"/api/pedidos/{pid}")
        assert r.json()["status"] == "concluido"
        assert (await c.get("/api/pedidos/naoexiste")).status_code == 404
        assert (await c.post("/api/projetos/xx/pedidos", json={"texto": "x", "provedor": "falso"})).status_code == 404

        r = await c.get("/api/ia/provedores")
        assert r.json()[0]["id"] == "falso" and r.json()[0]["disponivel"] is True


async def test_api_cancelar(dados, nucleo, monkeypatch):
    orq, _ = orquestrador(nucleo, [("esperar", 30)])
    monkeypatch.setattr(ia_api, "ORQUESTRADOR", orq)
    app = FastAPI()
    app.include_router(ia_api.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        pid = (await c.post("/api/projetos/proj1/pedidos", json={"texto": "x", "provedor": "falso"})).json()["id"]
        await asyncio.sleep(0.1)
        r = await c.post(f"/api/pedidos/{pid}/cancelar")
        assert r.json()["status"] == "cancelado"


# ---------------------------------------------------------------- contexto


def test_regiao_amplia_40_por_cento_com_minimo():
    ext = Caixa(x0=0, y0=0, x1=1000, y1=1000)
    r = ctxmod.regiao_de_contexto([Marcacao(id="a", tipo="retangulo", pontos=[(100, 100), (300, 200)])], None, ext)
    assert r.x1 - r.x0 == pytest.approx(280)
    assert r.y1 - r.y0 == pytest.approx(140)
    assert (r.x0 + r.x1) / 2 == pytest.approx(200)
    # ponto solto (texto) ganha lado mínimo
    r = ctxmod.regiao_de_contexto([TXT], None, ext)
    assert r.x1 - r.x0 == pytest.approx(100)
    # círculo considera o raio
    r = ctxmod.regiao_de_contexto([Marcacao(id="c", tipo="circulo", pontos=[(500, 500), (600, 500)])], None, ext)
    assert r.x1 - r.x0 == pytest.approx(280)
    # sem marcação: vista da tela
    tela = Caixa(x0=1, y0=2, x1=3, y1=4)
    assert ctxmod.regiao_de_contexto([], tela, ext) == tela


def test_descricoes():
    seta = Marcacao(id="s", tipo="seta", pontos=[(0, 0), (10.456, 5)])
    assert ctxmod.descrever_marcacao(2, seta) == "- M2 (seta): origem (0,0) → ponta (10.46,5)"
    nuvem = Marcacao(id="n", tipo="nuvem", pontos=[(0, 0), (5, 5), (10, 0)], texto="trocar")
    assert "M1 (nuvem): traço com 3 pontos" in ctxmod.descrever_marcacao(1, nuvem)
    linha = ctxmod.entidade_compacta(DocFalso().ents[1])
    assert linha == "2B LINE [PAREDES] (0,0)→(500,0)"
    assert ctxmod.entidade_compacta(DocFalso().ents[2]) == '3C TEXT [TEXTOS] "C3" em (110,210) h=2.5'


def test_schema_simples_sem_refs():
    class Sub(BaseModel):
        a: int

    class Ent(BaseModel):
        itens: list[Sub]

    f = Ferramenta("t", "t", Ent, lambda c, e: {})
    s = schema_simples(f)
    assert "$defs" not in json.dumps(s) and "$ref" not in json.dumps(s)
    assert s["properties"]["itens"]["items"]["properties"]["a"]["type"] == "integer"


# ---------------------------------------------------------------- MCP


async def test_mcp_sessao_fluxo(dados, nucleo):
    sessao = SessaoMCP(nucleo=nucleo, ferramentas=FERRAMENTAS)
    r = sessao.chamar("consultar_regiao", {})
    assert r.erro and "abrir_projeto" in r.texto
    assert json.loads(sessao.chamar("listar_projetos", {}).texto)["projetos"][0]["id"] == "proj1"
    assert not sessao.chamar("abrir_projeto", {"projeto_id": "proj1"}).erro
    assert sessao.chamar("finalizar_proposta", {"descricao": "x"}).erro  # rascunho vazio
    assert not sessao.chamar("inserir_bloco", {"bloco": "TUG", "x": 1, "y": 2}).erro
    r = sessao.chamar("finalizar_proposta", {"descricao": "1 TUG nova"})
    assert not r.erro, r.texto
    dados_r = json.loads(r.texto)
    prop = nucleo.propostas[dados_r["proposta_id"]]
    assert prop.status == "pendente" and prop.descricao == "1 TUG nova" and prop.previa is not None
    assert nucleo.conversa[-1]["origem"] == "mcp"
    assert sessao.rascunho.operacoes == []  # rascunho novo

    servidor = criar_servidor(sessao)
    assert servidor.name == "cad-ia"
    nomes = {t.name for t in sessao.lista_de_ferramentas()}
    # padrão: ferramentas consolidadas (operacao + dados); os nomes antigos seguem chamáveis
    assert {"listar_projetos", "abrir_projeto", "finalizar_proposta", "desenhar", "ver", "consultar"} <= nomes
    assert "inserir_bloco" not in nomes and "ver_regiao" not in nomes
    r = sessao.chamar("ver_regiao", {})
    assert r.imagem_png == PNG_FALSO
    r = sessao.chamar("ver", {"operacao": "ver_regiao", "dados": {}})
    assert r.imagem_png == PNG_FALSO
    assert not sessao.chamar("desenhar", {"operacao": "inserir_bloco", "dados": {"bloco": "TUG", "x": 1, "y": 2}}).erro
    from cad_ia import config as cfg

    antigo = cfg.MCP_FERRAMENTAS
    cfg.MCP_FERRAMENTAS = "ambas"
    try:
        assert {"inserir_bloco", "ver_regiao", "desenhar"} <= {t.name for t in sessao.lista_de_ferramentas()}
    finally:
        cfg.MCP_FERRAMENTAS = antigo
