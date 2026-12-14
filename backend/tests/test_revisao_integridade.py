"""Regressões da revisão de integridade de dados (aceite de script sobre versão nova, purge,
prévia de script, gravação/leitura com queda de energia, cache em memória, ajuste pela IA,
exportação com perda grave)."""

from __future__ import annotations

import contextlib
import io
import json
import os
from dataclasses import dataclass
from pathlib import Path

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import (
    aceitar_proposta,
    criar_proposta,
    limpar_cache_scripts,
    scripts_prontos as sp,
)
from cad_ia.armazenamento import Conflito, caminho_versao, obter_projeto
from cad_ia.documento import ArquivoTruncado, abrir_documento, ler_dxf, limpar_cache
from cad_ia.modelos import NovoPedido, OpModificar, OpScript

from tests.test_ia import dados, nucleo, orquestrador  # noqa: F401 - fixtures/auxiliares da IA


@dataclass
class _Resultado:
    ok: bool
    saida: str = ""
    erro: str | None = None


@pytest.fixture
def executor_falso(monkeypatch):
    """Roda o script no próprio processo (mesma interface de cad_ia.script.executar_script)."""
    import cad_ia.script as modulo

    def executar(origem, codigo, destino, timeout=60):
        doc = ezdxf.readfile(origem)
        saida = io.StringIO()
        try:
            with contextlib.redirect_stdout(saida):
                exec(compile(codigo, "<script>", "exec"), {"doc": doc, "msp": doc.modelspace(), "ezdxf": ezdxf})
        except Exception as e:  # noqa: BLE001
            return _Resultado(ok=False, saida=saida.getvalue(), erro=f"{type(e).__name__}: {e}")
        if destino is not None:
            doc.saveas(destino)
        return _Resultado(ok=True, saida=saida.getvalue())

    monkeypatch.setattr(modulo, "executar_script", executar)
    limpar_cache_scripts()
    yield
    limpar_cache_scripts()


def _por_texto(doc, texto):
    return next(e.dxf.handle for e in doc.msp if e.dxftype() in ("TEXT", "MTEXT") and texto in str(e.dxf.get("text", "")))


# ---------------------------------------------------------------- 1. script aceito sobre versão nova


def test_script_aceito_depois_de_outra_versao_que_muda_o_resultado_da_409(projeto, executor_falso):
    cod = "for e in list(msp.query('*[layer==\"TEXTOS\"]')):\n    msp.delete_entity(e)\n"
    pa = criar_proposta(projeto.id, "apagar textos", [OpScript(codigo=cod)])
    n_previa = len(pa.previa.removidas)
    pb = criar_proposta(projeto.id, "nota", [{"op": "adicionar", "entidade": {
        "tipo": "TEXT", "camada": "TEXTOS", "geometria": {"ponto": [50, 50], "texto": "NOTA IMPORTANTE"}}}])
    aceitar_proposta(pb.id)
    with pytest.raises(Conflito, match="o desenho mudou desde a prévia"):
        aceitar_proposta(pa.id)
    doc = abrir_documento(projeto.id)
    assert doc.versao == 2 and _por_texto(doc, "NOTA IMPORTANTE")
    assert n_previa > 0


def test_purge_aceito_depois_de_tirar_o_ultimo_uso_da_409(projeto, executor_falso):
    pp = criar_proposta(projeto.id, "purge", [OpScript(codigo=sp.limpar_nao_usados(["blocos"]))])
    assert not any("QDL" in t for t in pp.previa.tabelas)
    doc = abrir_documento(projeto.id)
    qdl = [e.dxf.handle for e in doc.msp if e.dxftype() == "INSERT" and e.dxf.name == "QDL"]
    aceitar_proposta(criar_proposta(projeto.id, "x", [{"op": "remover", "handle": h} for h in qdl]).id)
    with pytest.raises(Conflito, match="tabela"):
        aceitar_proposta(pp.id)
    assert "QDL" in abrir_documento(projeto.id).doc.blocks


def test_script_sobre_versao_nova_sem_mudar_o_resultado_ainda_aceita(projeto, executor_falso):
    pa = criar_proposta(projeto.id, "cor", [OpScript(codigo="doc.layers.get('TOMADAS').color = 5\n")])
    doc = abrir_documento(projeto.id)
    linha = next(e.dxf.handle for e in doc.msp if e.dxftype() == "LINE")
    aceitar_proposta(criar_proposta(projeto.id, "x", [{"op": "modificar", "handle": linha, "alteracoes": {"cor": 2}}]).id)
    _, v = aceitar_proposta(pa.id)
    assert v.numero == 3


# ---------------------------------------------------------------- 2. purge conservador


def _ler_de_novo(doc, tmp_path, nome="x.dxf"):
    caminho = tmp_path / nome
    doc.saveas(caminho)
    return ezdxf.readfile(caminho)


def test_purge_nao_apaga_seta_de_dimstyle_lida_do_arquivo(tmp_path):
    doc = ezdxf.new("R2018", setup=True)
    doc.blocks.new("SETA").add_solid([(0, 0), (-1, 0.2), (-1, -0.2)])
    doc.dimstyles.new("COTA_ELE").dxf.dimblk = "SETA"
    doc.blocks.new("SOBRA").add_line((0, 0), (1, 0))
    d2 = _ler_de_novo(doc, tmp_path)
    blocos = sp.listar_nao_usados(d2, ["blocos"])["blocos"]
    assert "SETA" not in blocos and "SOBRA" in blocos


def test_purge_nao_apaga_conteudo_nem_estilo_de_mleader(tmp_path):
    from ezdxf.math import Vec2
    from ezdxf.render import mleader as M

    doc = ezdxf.new("R2018", setup=True)
    doc.styles.new("TXT_ML", dxfattribs={"font": "arial.ttf"})
    bal = doc.blocks.new("BALAO")
    bal.add_circle((0, 0), 1)
    bal.add_attdef("N", (0, 0), "1")
    msp = doc.modelspace()
    ml = msp.add_multileader_block(style="Standard")
    ml.set_content(name="BALAO")
    ml.add_leader_line(M.ConnectionSide.left, [Vec2(10, 10)])
    ml.build(insert=Vec2(5, 5))
    mt = msp.add_multileader_mtext("Standard")
    mt.set_content("QD-01", style="TXT_ML")
    mt.add_leader_line(M.ConnectionSide.left, [Vec2(-5, 0)])
    mt.build(insert=Vec2(0, 0))
    d2 = _ler_de_novo(doc, tmp_path)
    r = sp.listar_nao_usados(d2, ["blocos", "estilos"])
    assert "BALAO" not in r["blocos"] and "TXT_ML" not in r["estilos"]


def test_purge_nao_apaga_bloco_dinamico_citado_por_handle(tmp_path):
    doc = ezdxf.new("R2018")
    din = doc.blocks.new("PORTA_DIN")
    din.add_line((0, 0), (1, 0))
    rep = doc.blocks.new_anonymous_block("U")
    rep.add_line((0, 0), (1, 0))
    doc.appids.new("AcDbBlockRepBTag")
    rep.block_record.set_xdata("AcDbBlockRepBTag", [(1070, 1), (1005, din.block_record.dxf.handle)])
    doc.modelspace().add_blockref(rep.name, (0, 0))
    d2 = _ler_de_novo(doc, tmp_path)
    assert "PORTA_DIN" not in sp.listar_nao_usados(d2, ["blocos"])["blocos"]


# ---------------------------------------------------------------- 3. prévia do script mostra tudo


def test_previa_de_script_mostra_grupos_cabecalho_e_bloco_anonimo(tmp_path, dados_tmp, executor_falso):
    from cad_ia.armazenamento import importar_projeto

    doc = ezdxf.new("R2018", setup=True)
    msp = doc.modelspace()
    l1, l2 = msp.add_line((0, 0), (5, 0)), msp.add_line((0, 1), (5, 1))
    doc.groups.new("GRUPO1").extend([l1, l2])
    msp.add_linear_dim(base=(0, -1), p1=(0, 0), p2=(5, 0)).render()
    doc.saveas(tmp_path / "g.dxf")
    pid = importar_projeto(tmp_path / "g.dxf", "g.dxf").id
    cod = (
        "for g in list(doc.groups):\n    doc.groups.delete(g[0])\n"
        "doc.header['$ANGDIR'] = 1\n"
        "for b in doc.blocks:\n    if b.name.startswith('*D'):\n        for e in list(b):\n            b.delete_entity(e)\n"
    )
    pr = criar_proposta(pid, "s", [OpScript(codigo=cod)])
    texto = "\n".join(pr.previa.tabelas)
    assert "grupo(s) removido(s): GRUPO1" in texto and "$ANGDIR" in texto
    assert [m.depois.tipo for m in pr.previa.modificadas] == ["DIMENSION"]  # dona do *D esvaziado
    assert not any("não mudou nada" in a for a in pr.avisos)


def test_previa_de_script_sem_ruido_de_dimstyle_no_documento_do_cache(projeto, executor_falso):
    doc = abrir_documento(projeto.id)
    linha = next(e.dxf.handle for e in doc.msp if e.dxftype() == "LINE")
    _, v = aceitar_proposta(criar_proposta(projeto.id, "x", [{"op": "modificar", "handle": linha, "alteracoes": {"cor": 2}}]).id)
    # a versão 2 está no cache vinda da memória (gravada pelo aceite); o script lê do arquivo
    pr = criar_proposta(projeto.id, "nada", [OpScript(codigo="pass")])
    assert pr.versao_base == v.numero
    assert pr.previa.tabelas == [] and not pr.previa.modificadas
    assert any("não mudou nada" in a for a in pr.avisos)


# ---------------------------------------------------------------- 4. arquivos truncados / fsync


def test_ler_dxf_truncado_da_erro_claro(planta_dxf, tmp_path):
    cortado = tmp_path / "cortado.dxf"
    dados_ = planta_dxf.read_bytes()
    cortado.write_bytes(dados_[: len(dados_) // 2])
    with pytest.raises(ArquivoTruncado, match="incompleto"):
        ler_dxf(cortado)
    assert len(ler_dxf(planta_dxf).modelspace()) > 0


def test_registrar_versao_recusa_dxf_truncado(projeto, planta_dxf):
    tmp = arm.arquivo_temporario(projeto.id)
    dados_ = planta_dxf.read_bytes()
    tmp.write_bytes(dados_[: len(dados_) // 3])
    with pytest.raises(Conflito, match="incompleto"):
        arm.registrar_versao(projeto.id, tmp, "x")
    assert obter_projeto(projeto.id).versao_atual == 1


def test_versao_truncada_no_disco_nao_vira_desenho_vazio(projeto):
    limpar_cache()
    arq = caminho_versao(projeto.id, 1)
    arq.write_bytes(arq.read_bytes()[:5000])
    with pytest.raises(ArquivoTruncado):
        abrir_documento(projeto.id, 1)


def test_cache_modelo_truncado_e_refeito(projeto):
    from cad_ia.api_nucleo import _so_model_space

    origem = caminho_versao(projeto.id, 1)
    cache = _so_model_space(origem)
    completo = cache.read_bytes()
    cache.write_bytes(completo[:200])
    os.utime(cache, ns=(origem.stat().st_mtime_ns + 10, origem.stat().st_mtime_ns + 10))
    assert _so_model_space(origem).read_bytes() == completo


def test_cache_de_prancha_truncado_e_invalido(tmp_path):
    from cad_ia.render.prancha import _atual, _gravar

    origem = tmp_path / "0001.dxf"
    origem.write_text("x")
    svg = tmp_path / ".0001.prancha-x.svg"
    _gravar(svg, b"<svg>...</svg>")
    assert _atual(svg, origem)
    svg.write_bytes(b"<svg>...")
    assert not _atual(svg, origem)


# ---------------------------------------------------------------- 8. aceite não mexe no cache


def test_aceite_nao_muta_o_documento_da_versao_antiga(projeto):
    d1 = abrir_documento(projeto.id, 1)
    h = next(e.dxf.handle for e in d1.msp if e.dxftype() == "CIRCLE")
    antes = d1.entidade(h).geometria
    aceitar_proposta(criar_proposta(projeto.id, "mover", [{"op": "transformar", "handles": [h], "dx": 50, "dy": 0}]).id)
    assert d1.entidade(h).geometria == antes  # quem ainda segura a versão 1 continua vendo a versão 1
    assert abrir_documento(projeto.id, 1).entidade(h).geometria == antes
    assert abrir_documento(projeto.id, 2).entidade(h).geometria["centro"][0] == pytest.approx(antes["centro"][0] + 50)


# ---------------------------------------------------------------- 11. queda no meio do aceite / camada renomeada


def test_projeto_json_atrasado_e_reconciliado_pelo_indice(projeto):
    d = abrir_documento(projeto.id)
    h = next(e.dxf.handle for e in d.msp if e.dxftype() == "LINE")
    p = criar_proposta(projeto.id, "x", [{"op": "modificar", "handle": h, "alteracoes": {"cor": 3}}])
    aceitar_proposta(p.id)
    # simula a queda: projeto.json e a proposta voltam ao estado de antes do aceite
    arq_proj = arm.dir_projeto(projeto.id) / "projeto.json"
    dados_proj = json.loads(arq_proj.read_text())
    dados_proj["versao_atual"] = 1
    arq_proj.write_text(json.dumps(dados_proj))
    p.status = "pendente"
    arm.gravar_json(arm.dir_projeto(projeto.id) / "propostas" / f"{p.id}.json", p)
    assert obter_projeto(projeto.id).versao_atual == 2
    relida = arm.obter_proposta(p.id)
    assert relida.status == "aceita" and relida.versao_resultante == 2
    with pytest.raises(Conflito, match="aceita"):
        aceitar_proposta(p.id)  # não aplica de novo


def test_camada_renomeada_depois_da_proposta_da_409(projeto, executor_falso):
    d = abrir_documento(projeto.id)
    h = next(e.dxf.handle for e in d.msp if e.dxftype() == "LINE")
    p = criar_proposta(projeto.id, "x", [OpModificar(handle=h, alteracoes={"camada": "TOMADAS"})])
    aceitar_proposta(criar_proposta(projeto.id, "ren", [OpScript(codigo=sp.renomear_camada("TOMADAS", "ELE-TOMADAS"))]).id)
    with pytest.raises(Conflito, match="TOMADAS foi renomeada ou apagada"):
        aceitar_proposta(p.id)


# ---------------------------------------------------------------- 9. ajuste pela IA


async def test_ajuste_mantem_versao_base_e_recusa_proposta_ja_aceita(dados, nucleo):  # noqa: F811
    from cad_ia.ia.orquestrador import ErroPedido

    antiga = nucleo.nova_proposta("proj1", "antiga")
    antiga.operacoes.append(OpModificar(handle="1A", alteracoes={"atributos": {"CIRCUITO": "4"}}))
    antiga.status = "pendente"
    nucleo.salvar_proposta(antiga)
    nucleo.projeto.versao_atual = 3  # outra proposta foi aceita depois
    orq, _ = orquestrador(
        nucleo,
        [("esperar", 0.3), ("ferramenta", "alterar_atributos", {"handle": "1A", "atributos": {"CIRCUITO": "5"}}),
         ("texto", "Ajustado.")],
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="circuito 5", proposta_id=antiga.id, provedor="falso"))
    assert pedido.versao_base == 1
    # o engenheiro aceita a proposta antiga enquanto a IA trabalha
    aceita = nucleo.propostas[antiga.id]
    aceita.status, aceita.versao_resultante = "aceita", 4
    final = await orq.aguardar(pedido.id, timeout=5)
    assert final.status == "erro" and "foi aceita enquanto a IA trabalhava" in final.erro
    assert final.proposta_id is None and nucleo.propostas[antiga.id].status == "aceita"
    with pytest.raises(ErroPedido) as e:
        orq.iniciar("proj1", NovoPedido(texto="de novo", proposta_id=antiga.id, provedor="falso"))
    assert e.value.codigo == 409


async def test_ajuste_publicado_tem_a_base_da_proposta_ajustada(dados, nucleo):  # noqa: F811
    antiga = nucleo.nova_proposta("proj1", "antiga")
    antiga.operacoes.append(OpModificar(handle="1A", alteracoes={"atributos": {"CIRCUITO": "4"}}))
    antiga.status = "pendente"
    nucleo.salvar_proposta(antiga)
    nucleo.projeto.versao_atual = 2
    orq, _ = orquestrador(
        nucleo, [("ferramenta", "alterar_atributos", {"handle": "1A", "atributos": {"CIRCUITO": "5"}}), ("texto", "ok")]
    )
    pedido = orq.iniciar("proj1", NovoPedido(texto="circuito 5", proposta_id=antiga.id, provedor="falso"))
    final = await orq.aguardar(pedido.id, timeout=5)
    nova = nucleo.propostas[final.proposta_id]
    assert nova.versao_base == 1 and nucleo.propostas[antiga.id].status == "obsoleta"


# ---------------------------------------------------------------- 10. exportação com perda grave


def test_exportacao_com_perda_grave_da_409_e_forcar_baixa(projeto, monkeypatch):
    from fastapi.testclient import TestClient

    from cad_ia import conversao
    from cad_ia.app import app

    def falso(origem, destino, formato, rotas=None, doc=None):
        Path(destino).write_bytes(b"AC1032 falso")
        return ["DWG gerado pela rota cadcraft (fallback)"], None, "cadcraft"

    monkeypatch.setattr(conversao, "exportar_com_relatorio", falso)
    cliente = TestClient(app)
    r = cliente.get(f"/api/projetos/{projeto.id}/exportar", params={"formato": "dwg"})
    assert r.status_code == 409 and "rota de reserva cadcraft" in r.json()["detail"] and "forcar=true" in r.json()["detail"]
    r = cliente.get(f"/api/projetos/{projeto.id}/exportar", params={"formato": "dwg", "forcar": "true"})
    assert r.status_code == 200 and r.content == b"AC1032 falso"
