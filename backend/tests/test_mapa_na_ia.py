"""Mapa do projeto ligado à IA: seção unificada "Entorno da marcação" (geometria + mapa), cad.zona/cad.ref, leitura
automática só com o modelo local e passo determinístico preguiçoso em projeto anterior ao mapa. Sem modelo real."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.documento.indice_servico import indice_de
from cad_ia.ferramentas_cad.registro import Contexto, carregar_ferramentas
from cad_ia.ia import contexto as C
from cad_ia.mapa_projeto import carregar_mapa, citadas, onde_fica
from cad_ia.mapa_projeto import servico as S
from cad_ia.mapa_projeto import util as U
from cad_ia.script import api_cad
from cad_ia.script.sandbox import executar_plano

from tests.test_mapa_projeto import SINTETICA, Falso, gerar_implantacao, prov, render_rapido  # noqa: F401


@pytest.fixture
def impl(dados_tmp, tmp_path):
    return arm.importar_projeto(gerar_implantacao(tmp_path / "impl.dxf"), "impl.dxf", nome="Implantação")


@pytest.fixture
def com_mapa(impl):
    S.iniciar(impl.id, so_deterministico=True)
    gal = next(z.id for z in S.obter(impl.id).zonas if "galpao" in U.chave(z.nome))
    S.atualizar_zona(impl.id, gal, {"nome": "Galpão manutenção", "tipo": "edificação"})  # confirmada pelo usuário
    return impl


def _ctx(proj):
    return Contexto(proj.id, 1, arm.nova_proposta(proj.id, "teste"), extras={})


def _pedido(texto):
    return SimpleNamespace(texto=texto, versao_base=1, camadas_ocultas=[])


def _caixa_handles(proj):
    doc = abrir_documento(proj.id)
    return [h for h, e in doc.entidades_msp.items() if e.dxftype() == "INSERT"]


def _entorno(proj, texto, marcar=True):
    doc = abrir_documento(proj.id)
    hs = _caixa_handles(proj) if marcar else []
    alvo = [59.5, 19.5, 60.5, 20.5] if marcar else None
    return C.secao_entorno(None, proj, _pedido(texto), hs, "S1", carregar_mapa(proj.id), alvo, doc, indice_de(doc))


# ---------------------------------------------------------------- seção unificada


def test_secao_unificada_cabe_no_teto_cita_confirmada_primeiro_e_nao_repete_textos(com_mapa):
    t = _entorno(com_mapa, "afasta essa caixa das vagas, mais pro lado")
    assert 0 < len(t) <= C.LIMITE_SECAO_ENTORNO
    assert "Textos:" not in t  # os nomes vêm do mapa
    assert "Espaço para mover sem sobrepor" in t  # a geometria local continua
    assert "«Galpão manutenção»" in t and "«Vagas»" in t and "linha cinza" in t
    assert t.index("Galpão manutenção") < t.index("Vagas")  # a zona confirmada pelo usuário vem primeiro
    assert "aprox." in t or "confirmada" in t


def test_secao_sem_mapa_mantem_o_entorno_de_antes(impl):
    doc = abrir_documento(impl.id)
    t = C.secao_entorno(None, impl, _pedido("afasta essa caixa para o lado"), _caixa_handles(impl), "S1", None, [59, 19, 61, 21], doc, indice_de(doc))
    assert t and "Espaço para mover" in t and "Textos:" in t  # sem mapa: os rótulos próximos vêm da geometria


def test_pedido_nao_espacial_sem_citar_zona_nao_gera_secao(com_mapa):
    assert _entorno(com_mapa, "troque a potência destas tomadas para 200VA") == ""


def test_pedido_que_cita_zona_sem_marcacao_diz_onde_ela_fica(com_mapa):
    t = _entorno(com_mapa, "põe uma caixa na galpão manutenção", marcar=False)
    assert "Galpão manutenção" in t and "ocupa x 20 a 50" in t.replace(",0", "") or "ocupa x" in t
    assert len(t) <= C.LIMITE_SECAO_ENTORNO
    # citada com marcação: diz a direção e a distância em relação ao alvo
    t2 = _entorno(com_mapa, "põe a caixa no galpão manutenção")
    assert "oeste do alvo" in t2


def test_citadas_ignora_palavras_genericas_e_acha_referencia(com_mapa):
    mapa = carregar_mapa(com_mapa.id)
    assert citadas(mapa, "afasta a linha dessa caixa") == []
    assert [i.nome for i in citadas(mapa, "sem passar da linha cinza")][0].lower().startswith("linha cinza")
    z = citadas(mapa, "o galpão manutenção")[0]
    assert "oeste" in onde_fica(z, [59, 19, 61, 21], mapa.fator_m)


# ---------------------------------------------------------------- cad.zona / cad.ref


async def _rodar(proj, codigo):
    ctx = _ctx(proj)
    api = api_cad.ApiCad(ctx, carregar_ferramentas())
    r = await asyncio.to_thread(executar_plano, codigo, api.atender, api_cad.nomes_para_sandbox(), timeout=60)
    return r, api


async def test_cad_zona_e_ref_resolvem_pelo_mapa_e_servem_em_afastar(com_mapa):
    r, api = await _rodar(com_mapa, (
        "v = cad.zona('vagas')\nprint(len(v) > 0, [round(c) for c in v.caixa])\n"
        "g = cad.zona('galpao manutencao')\nprint(len(g) > 0)\n"
        "lc = cad.ref('linha cinza')\nprint(len(lc) >= 1, len(lc.caixa))\n"
        "cad.afastar(cad.buscar(bloco='CAIXA'), de=v, livre_de=lc)\n"
    ))
    assert r.ok, r.erro
    assert "True [70, 10," in r.saida and "True 4" in r.saida
    assert api.deslocamentos and api.deslocamentos[0][0] == "afastar"


async def test_cad_ref_do_indice_continua_e_erro_lista_os_nomes(com_mapa):
    r, _ = await _rodar(com_mapa, "cad.zona('cozinha')\n")
    assert not r.ok and "Vagas" in r.erro and "linha cinza" in r.erro.lower()
    r, _ = await _rodar(com_mapa, "cad.ref('helicoptero')\n")
    assert not r.ok and "não existe" in r.erro and "referências do mapa" in r.erro


# ---------------------------------------------------------------- provedor da leitura


def test_leitura_automatica_so_usa_o_local_e_sem_ele_fica_deterministica(impl, prov, monkeypatch):  # noqa: F811
    caro = Falso(lambda t, n: "{}")
    off = Falso(lambda t, n: "{}", disponivel=False)
    monkeypatch.setattr(S, "obter_provedores", lambda: {"local": off, "claude-rapido": caro})
    monkeypatch.setenv("CAD_IA_MAPA_AUTO", "1")
    doc = SimpleNamespace(projeto_id=impl.id)
    S.agendar_na_importacao(doc)
    m = S.obter(impl.id)
    assert m.estado == "so_deterministico" and "local" in m.motivo and m.zonas
    assert caro.chamadas == [] and off.chamadas == []  # o Claude não foi chamado


def test_leitura_pedida_pelo_usuario_pode_usar_claude(impl, monkeypatch):
    caro = Falso(lambda t, n: json.dumps({}))
    off = Falso(lambda t, n: "{}", disponivel=False)
    monkeypatch.setattr(S, "obter_provedores", lambda: {"local": off, "claude-rapido": caro})
    assert asyncio.run(S.escolher_provedor(automatico=True)) is None
    assert asyncio.run(S.escolher_provedor()) is caro  # cai para o claude-rapido só quando o usuário pede
    assert asyncio.run(S.escolher_provedor(provedor="claude-rapido")) is caro
    monkeypatch.setattr(S, "obter_provedores", lambda: {"local": Falso(lambda t, n: "{}"), "claude-rapido": caro})
    assert asyncio.run(S.escolher_provedor(automatico=True)).id == "falso"


# ---------------------------------------------------------------- projeto anterior ao mapa


def test_projeto_antigo_ganha_o_passo_deterministico_na_primeira_vez(impl, monkeypatch):
    assert carregar_mapa(impl.id) is None
    monkeypatch.setenv("CAD_IA_MAPA_AUTO", "0")
    assert S.garantir_deterministico(impl.id) is False and carregar_mapa(impl.id) is None  # desligado: respeita
    monkeypatch.setenv("CAD_IA_MAPA_AUTO", "1")
    assert S.garantir_deterministico(impl.id) is True
    m = carregar_mapa(impl.id)
    assert m.estado == "so_deterministico" and len(m.zonas) >= 2
    antes = m.model_dump_json()
    assert S.garantir_deterministico(impl.id) is True and carregar_mapa(impl.id).model_dump_json() == antes  # 2ª vez: nada a fazer


def test_preguicoso_nunca_levanta_nem_trava(impl, monkeypatch):
    monkeypatch.setenv("CAD_IA_MAPA_AUTO", "1")
    monkeypatch.setattr(S, "iniciar", lambda *a, **k: 1 / 0)
    assert S.garantir_deterministico(impl.id) is False


def test_abrir_a_gaveta_cria_o_mapa_de_projeto_antigo(impl, monkeypatch):
    from fastapi.testclient import TestClient

    from cad_ia.app import app

    monkeypatch.setenv("CAD_IA_MAPA_AUTO", "1")
    r = TestClient(app).get(f"/api/projetos/{impl.id}/mapa")
    assert r.status_code == 200 and r.json()["mapa"]["estado"] == "so_deterministico" and r.json()["mapa"]["zonas"]
