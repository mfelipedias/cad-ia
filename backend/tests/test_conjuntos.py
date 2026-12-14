"""Conjuntos nomeados no servidor: consultas devolvem resumo + conjunto, operações de conjunto,
edição por `selecao`, teto de handles e corte de resultado. Sem modelo de IA."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia.execucao import LIMITE_TEXTO_RESULTADO, formatar_resultado
from cad_ia.ia.orquestrador import Orquestrador
from cad_ia.modelos import Marcacao, NovoPedido

from tests.test_ia import ProvedorRoteirizado

GRANDE = Path(__file__).resolve().parents[2] / "amostras" / "sintetica" / "planta-grande.dxf"


@pytest.fixture
def ctx(projeto):
    return Contexto(projeto.id, 1, arm.nova_proposta(projeto.id, "teste"), extras={})


@pytest.fixture
def F():
    reg = carregar_ferramentas()
    return lambda ctx, nome, **a: reg[nome].chamar(ctx, a)


@pytest.fixture
def ctx_grande(dados_tmp):
    if not GRANDE.exists():
        pytest.skip("amostras/sintetica/planta-grande.dxf ausente (rode gerar.py)")
    p = arm.importar_projeto(GRANDE, GRANDE.name, nome="Grande")
    return Contexto(p.id, 1, arm.nova_proposta(p.id, "teste"), extras={})


def test_consulta_registra_conjunto_completo_acima_de_500(ctx_grande, F):
    ext = abrir_documento(ctx_grande.projeto_id).extensao()
    r = F(ctx_grande, "consultar_regiao", x0=ext.x0, y0=ext.y0, x1=ext.x1, y1=ext.y1)
    assert r["total"] > 500 and r["conjunto"] == "S1"
    assert len(r["entidades"]) == r["mostrando"] == 20
    assert len(ctx_grande.extras["selecoes"]["S1"]) == r["total"]  # sem teto
    assert sum(r["por_tipo"].values()) <= r["total"] and r["caixa"] and r["por_camada"]
    r2 = F(ctx_grande, "buscar", tipo="LINE", limite=5)
    assert r2["conjunto"] == "S2" and len(r2["entidades"]) == 5 and r2["total"] > 500
    assert len(ctx_grande.extras["selecoes"]["S2"]) == r2["total"]
    # o resultado cabe no limite de texto, mesmo com milhares de entidades
    assert len(formatar_resultado(r).texto) < LIMITE_TEXTO_RESULTADO


def test_apagar_por_selecao_em_uma_chamada(ctx_grande, F):
    ext = abrir_documento(ctx_grande.projeto_id).extensao()
    r = F(ctx_grande, "consultar_regiao", x0=ext.x0, y0=ext.y0, x1=ext.x1 / 4, y1=ext.y1 / 4)
    n = r["total"]
    a = F(ctx_grande, "apagar", selecao=r["conjunto"])
    assert a["alvo"]["total"] == n and "handles" not in json.dumps(a) and len(ctx_grande.rascunho.operacoes) == n
    assert len(formatar_resultado(a).texto) < LIMITE_TEXTO_RESULTADO
    assert len(F(ctx_grande, "ver_rascunho")["operacoes"]) <= 26


def test_uniao_diferenca_intersecao_e_filtro(ctx, F):
    tudo = F(ctx, "consultar_regiao", x0=-1, y0=-1, x1=20, y1=20)
    camadas = list(tudo["por_camada"])
    assert len(camadas) >= 2
    c0 = F(ctx, "buscar", camada=camadas[0])["conjunto"]
    resto = F(ctx, "combinar_selecao", base=tudo["conjunto"], menos=[c0])
    assert resto["total"] == tudo["total"] - tudo["por_camada"][camadas[0]]
    assert camadas[0] not in resto["por_camada"]
    inter = F(ctx, "combinar_selecao", base=tudo["conjunto"], intersecao=[c0])
    assert inter["total"] == tudo["por_camada"][camadas[0]]
    uni = F(ctx, "combinar_selecao", base=c0, uniao=[resto["conjunto"]])
    assert uni["total"] == tudo["total"]
    filtro = F(ctx, "combinar_selecao", base=tudo["conjunto"], tipos=["insert"], excluir_camadas=[camadas[0]])
    assert set(filtro["por_tipo"]) <= {"INSERT"} and camadas[0] not in filtro["por_camada"]
    nome_bloco = next(iter(filtro["por_bloco"]))
    por_bloco = F(ctx, "combinar_selecao", base=tudo["conjunto"], bloco=nome_bloco[:2] + "*")
    assert nome_bloco in por_bloco["por_bloco"]
    vazio = F(ctx, "combinar_selecao", base=tudo["conjunto"], texto="zzz-inexistente")
    assert vazio["total"] == 0 and "aviso" in vazio
    with pytest.raises(ErroFerramenta, match="não existe"):
        F(ctx, "combinar_selecao", base="S99")


def test_teto_de_handles_manda_usar_selecao(ctx, F):
    hs = [f"{i:X}" for i in range(1, 80)]
    ctx.extras["origem"] = "mcp"  # pedido da IA (a interface web não tem teto)
    with pytest.raises(ErroFerramenta, match="selecao='S1'"):
        F(ctx, "apagar", handles=hs)
    ctx.extras.pop("origem")
    with pytest.raises(ErroFerramenta):  # sem teto, falha por outro motivo (handles inexistentes)
        F(ctx, "apagar", handles=hs)
    with pytest.raises(ErroFerramenta, match="não existe"):
        F(ctx, "mover", selecao="S7", dx=1)


def test_edicoes_aceitam_selecao(ctx, F):
    c = F(ctx, "buscar", bloco="TOMADA")["conjunto"]
    n = len(ctx.extras["selecoes"][c])
    assert n >= 2
    m = F(ctx, "mover", selecao=c, dx=0.1)
    assert m["alvo"]["total"] == n and m["alvo"]["por_tipo"] == {"INSERT": n}
    F(ctx, "copiar", selecao=c, dx=1)
    F(ctx, "girar", selecao=c, angulo=90)
    F(ctx, "alterar_propriedades", selecao=c, cor=3)
    F(ctx, "escalar", selecao=c, fator=1.0 + 1e-3)
    F(ctx, "apagar", selecao=c)


def test_corte_de_resultado_grande():
    r = formatar_resultado({"lista": ["x" * 50] * 500})
    assert len(r.texto) < LIMITE_TEXTO_RESULTADO + 200 and "resultado cortado" in r.texto
    assert LIMITE_TEXTO_RESULTADO <= 5_000


async def test_roteiro_apagar_dentro_do_retangulo_menos_uma_camada(projeto):
    """"apague tudo dentro do retângulo menos X": 2 chamadas, sem handles pelo modelo."""
    doc = abrir_documento(projeto.id)
    ret = Marcacao(id="m1", tipo="retangulo", pontos=[(-0.5, -0.5), (4.5, 3.5)])
    from cad_ia.documento.selecao import geometria_da_marcacao, resumo_selecao, selecionar

    hs = selecionar(doc, geometria_da_marcacao(ret), "janela")
    por_camada = resumo_selecao(doc, hs)["por_camada"]
    assert len(por_camada) >= 2
    poupada = next(iter(por_camada))
    prov = ProvedorRoteirizado([
        ("ferramenta", "combinar_selecao", {"base": "S1", "excluir_camadas": [poupada]}),
        ("ferramenta", "apagar", {"selecao": "S2"}),
        ("texto", "Apaguei tudo da área, menos a camada " + poupada),
    ])
    orq = Orquestrador(provedores_={"falso": prov})
    pedido = orq.iniciar(projeto.id, NovoPedido(texto="apague tudo da área menos " + poupada, marcacoes=[ret], provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=60)
    assert final.status == "concluido", final.erro
    assert [r.erro for r in prov.resultados] == [False, False]
    p = arm.obter_proposta(final.proposta_id)
    assert len(p.operacoes) == len(hs) - por_camada[poupada]
    assert all(len(r.texto) < LIMITE_TEXTO_RESULTADO for r in prov.resultados)
