"""Medição do consumo da IA (Fase 0): `uso` sempre gravado, eventos com tamanho do resultado,
stubs do Claude com esquema real e desembrulho de `additionalProperties`. Sem modelo real."""

from __future__ import annotations

import asyncio
import json

from cad_ia.ferramentas_cad.registro import carregar_ferramentas
from cad_ia.ia.catalogo import Catalogo, separar_ferramentas
from cad_ia.ia.orquestrador import Orquestrador, completar_uso, uso_vazio
from cad_ia.ia.pedidos import ler_eventos
from cad_ia.ia.provedores import Sessao
from cad_ia.ia.provedores.claude import (
    desembrulhar_argumentos,
    esquema_enxuto,
    montar_ferramentas_sdk,
    tamanho_definicoes_sdk,
)
from cad_ia.modelos import NovoPedido

from tests.test_ia import ProvedorRoteirizado, dados, nucleo, orquestrador  # noqa: F401 - fixtures

CAMPOS = {"entrada", "entrada_cache", "saida", "chamadas_modelo", "por_ida", "ferramentas",
          "caracteres_resultados", "imagens", "segundos", "tamanho_inicial"}


class ProvedorComTokens(ProvedorRoteirizado):
    """Como o roteirizado, mas informa tokens por ida como os provedores reais."""

    async def executar(self, sessao):
        uso = sessao.extras["uso"]
        uso.setdefault("por_ida", []).append({"entrada": 100, "saida": 10, "cache": 40})
        try:
            return await super().executar(sessao)
        finally:
            uso["por_ida"].append({"entrada": 150, "saida": 20, "cache": 90})


async def test_uso_completo_em_pedido_concluido(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("ferramenta", "consultar_regiao", {}), ("texto", "ok")])
    orq._provedores = {"falso": ProvedorComTokens([("ferramenta", "consultar_regiao", {}), ("texto", "ok")])}
    pedido = orq.iniciar("proj1", NovoPedido(texto="olhe", provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    uso = final.uso
    assert CAMPOS <= set(uso)
    assert uso["ferramentas"] == 1 and uso["caracteres_resultados"] > 0
    assert uso["entrada"] == 250 and uso["saida"] == 30 and uso["entrada_cache"] == 130 and uso["chamadas_modelo"] == 2
    assert len(uso["por_ida"]) == 2
    ti = uso["tamanho_inicial"]
    assert ti["sistema"] > 0 and ti["ferramentas"] > 0 and ti["texto"] > 0
    assert uso["segundos"] >= 0
    ev = [e for e in ler_eventos("proj1", pedido.id) if e["tipo"] == "ferramenta"][0]["dados"]
    assert ev["caracteres"] == uso["caracteres_resultados"] and ev["imagem"] is False
    assert nucleo.conversa[-1]["uso"] == uso  # linha {tipo: "resposta"} da conversa


async def test_uso_gravado_em_erro_cancelamento_e_prazo(dados, nucleo):
    orq, _ = orquestrador(nucleo, [("ferramenta", "consultar_regiao", {}), ("erro", "caiu")])
    p = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    f = await orq.aguardar(p.id, timeout=5)
    assert f.status == "erro" and CAMPOS <= set(f.uso) and f.uso["ferramentas"] == 1

    orq, _ = orquestrador(nucleo, [("ferramenta", "consultar_regiao", {}), ("esperar", 30)])
    p = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    await asyncio.sleep(0.3)
    f = await orq.cancelar(p.id)
    assert f.status == "cancelado" and CAMPOS <= set(f.uso) and f.uso["ferramentas"] == 1 and f.uso["segundos"] > 0

    orq, _ = orquestrador(nucleo, [("esperar", 5)])
    orq.prazo_s = 0.3
    p = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    f = await orq.aguardar(p.id, timeout=5)
    assert "Tempo limite" in f.erro and CAMPOS <= set(f.uso) and f.uso["segundos"] >= 0.3

    orq, _ = orquestrador(nucleo, [("texto", "x")], disponivel=False)
    p = orq.iniciar("proj1", NovoPedido(texto="x", provedor="falso"))
    f = await orq.aguardar(p.id, timeout=5)
    assert f.status == "erro" and CAMPOS <= set(f.uso)


def test_completar_uso_soma_por_ida():
    uso = {"por_ida": [{"entrada": 5, "saida": 2, "cache": 1}, {"entrada": 7, "saida": 3, "cache": 4}]}
    completar_uso(uso, 1.234)
    assert (uso["entrada"], uso["saida"], uso["entrada_cache"], uso["chamadas_modelo"]) == (12, 5, 5, 2)
    assert uso["segundos"] == 1.23 and CAMPOS <= set(uso)
    assert CAMPOS <= set(uso_vazio())


def _sessao_claude(texto="mova isso"):
    todas = carregar_ferramentas()
    cat = Catalogo(todas, separar_ferramentas(todas, texto)[0], definicoes_no_resultado=True)
    return Sessao("s", "t", None, cat.ativas(), None, lambda *a: None, catalogo=cat), cat  # type: ignore[arg-type]


def test_stub_do_claude_tem_esquema_real_sem_descricoes():
    sessao, cat = _sessao_claude()
    ferr = {t.name: t for t in montar_ferramentas_sdk(sessao)}
    for f in cat.inativas():
        esq = ferr[f.nome].input_schema
        assert esq != {"type": "object", "additionalProperties": True}
        assert esq["type"] == "object" and set(esq["properties"]) == set(f.schema()["properties"])
        assert '"description"' not in json.dumps({k: v for k, v in esq.items() if k != "properties"})
        assert ferr[f.nome].description.startswith("(sob demanda)")
    assert tamanho_definicoes_sdk(list(ferr.values())) > 0


def test_esquema_enxuto_mantem_campo_chamado_description():
    esq = {"type": "object", "title": "X", "properties": {"description": {"type": "string", "description": "texto longo"}},
           "required": ["description"]}
    assert esquema_enxuto(esq) == {"type": "object", "properties": {"description": {"type": "string"}}, "required": ["description"]}


def test_desembrulha_additional_properties():
    props = {"codigo", "nomes"}
    assert desembrulhar_argumentos({"type": "object", "additionalProperties": '{"codigo": "x = 1"}'}, props) == {"codigo": "x = 1"}
    assert desembrulhar_argumentos({"type": "object", "additionalProperties": {"nomes": ["a"]}}, props) == {"nomes": ["a"]}
    assert desembrulhar_argumentos({"additionalProperties": "texto solto"}, props) == {}
    assert desembrulhar_argumentos({"type": "object"}, props) == {}
    normal = {"codigo": "x"}
    assert desembrulhar_argumentos(normal, props) is normal
    # campo real chamado "type" não é tocado
    assert desembrulhar_argumentos({"type": "object"}, {"type"}) == {"type": "object"}
