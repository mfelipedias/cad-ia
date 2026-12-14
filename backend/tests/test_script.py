"""Sandbox de scripts (cad_ia.script) e as ferramentas executar_script / consultar_com_script."""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf
import pytest

import cad_ia.script.sandbox as sb
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.ia.orquestrador import filtrar_ferramentas
from cad_ia.modelos import OpModificar, OpScript
from cad_ia.script import CodigoRecusado, ResultadoScript, executar_script, verificar_codigo


@pytest.fixture
def dxf(tmp_path) -> Path:
    doc = ezdxf.new("R2018")
    doc.layers.add("TEXTOS")
    msp = doc.modelspace()
    for i in range(5):
        msp.add_text(f"T{i}", height=0.2, dxfattribs={"layer": "TEXTOS", "insert": (i, 0)})
    msp.add_line((0, 0), (10, 0), dxfattribs={"layer": "0"})
    caminho = tmp_path / "origem.dxf"
    doc.saveas(caminho)
    return caminho


# ---------------------------------------------------------------- verificação estática


@pytest.mark.parametrize(
    "codigo",
    [
        "import os",
        "from subprocess import run",
        "import socket",
        "import ezdxf.addons.odafc",
        "open('/etc/passwd')",
        "eval('1')",
        "exec('x=1')",
        "__import__('os')",
        "().__class__.__base__.__subclasses__()",
        "doc.saveas('/tmp/x.dxf')",
        "ezdxf.readfile('/etc/passwd')",
        "getattr(doc, '__class__')",
        "getattr(doc, nome)",
        "from math import _x",
        "globals()['__builtins__']",
        "ezdxf.filemanagement.os.system('id')",
        "print(ezdxf.filemanagement.os.environ)",
        "getattr(ezdxf.filemanagement, 'os')",
        "print('{0.filemanagement}'.format(ezdxf))",
        "x = (",
    ],
)
def test_ast_recusa(codigo):
    with pytest.raises(CodigoRecusado):
        verificar_codigo(codigo)


def test_ast_aceita_codigo_normal():
    verificar_codigo(
        "import math, itertools\nfrom collections import Counter\nfrom ezdxf.math import Vec2\n"
        "c = Counter(e.dxftype() for e in msp)\nfor e in msp.query('TEXT'):\n"
        "    e.dxf.height = e.dxf.height * 2\nprint(f'{len(c)} tipos', math.pi)"
    )


# ---------------------------------------------------------------- execução


def test_edicao_e_diferenca(dxf, tmp_path):
    destino = tmp_path / "saida.dxf"
    r = executar_script(
        dxf,
        "for e in msp.query('TEXT'):\n    e.dxf.height = 0.5\n"
        "msp.add_circle((0, 0), 1, dxfattribs={'layer': 'NOVA'})\n"
        "msp.delete_entity(msp.query('LINE').first)\nprint('feito')",
        destino,
        timeout=30,
    )
    assert isinstance(r, ResultadoScript) and r.ok, r.erro
    assert r.saida.strip() == "feito"
    d = r.diferenca
    assert d["modificadas"] == {"TEXT": 5} and d["adicionadas"] == {"CIRCLE": 1} and d["removidas"] == {"LINE": 1}
    assert d["camadas_sem_definicao"] == ["NOVA"]
    novo = ezdxf.readfile(destino)
    assert {round(e.dxf.height, 3) for e in novo.modelspace().query("TEXT")} == {0.5}
    assert ezdxf.readfile(dxf).modelspace().query("TEXT").first.dxf.height == pytest.approx(0.2)  # origem intacta


def test_deterministico(dxf, tmp_path):
    codigo = "import random\nfor i in range(3):\n    msp.add_point((random.random(), 0))"
    a = executar_script(dxf, codigo, tmp_path / "a.dxf", timeout=30)
    b = executar_script(dxf, codigo, tmp_path / "b.dxf", timeout=30)
    pa = [tuple(e.dxf.location) for e in ezdxf.readfile(tmp_path / "a.dxf").modelspace().query("POINT")]
    pb = [tuple(e.dxf.location) for e in ezdxf.readfile(tmp_path / "b.dxf").modelspace().query("POINT")]
    assert a.ok and b.ok and pa == pb
    ha = [e.dxf.handle for e in ezdxf.readfile(tmp_path / "a.dxf").modelspace().query("POINT")]
    hb = [e.dxf.handle for e in ezdxf.readfile(tmp_path / "b.dxf").modelspace().query("POINT")]
    assert ha == hb  # handles novos iguais nas duas execuções


def test_consulta_sem_destino_e_saida_truncada(dxf):
    r = executar_script(dxf, "for i in range(5000):\n    print('linha', i)", None, timeout=30)
    assert r.ok and len(r.saida) < 4200 and "omitidos" in r.saida and r.saida.rstrip().endswith("linha 4999")


def test_erros_voltam_como_resultado(dxf, tmp_path):
    r = executar_script(dxf, "x = 1\ny = x / 0", tmp_path / "s.dxf", timeout=30)
    assert not r.ok and "ZeroDivisionError" in r.erro and "line 2" in r.erro
    r = executar_script(dxf, "import os", tmp_path / "s.dxf", timeout=30)
    assert not r.ok and "não é permitido" in r.erro
    r = executar_script(tmp_path / "nao-existe.dxf", "pass", None)
    assert not r.ok and "não encontrado" in r.erro


def test_timeout_mata_o_processo(dxf):
    r = executar_script(dxf, "while True:\n    pass", None, timeout=2)
    assert not r.ok and "tempo limite" in r.erro


def test_memoria_limitada(dxf):
    r = executar_script(dxf, "a = bytearray(8 * 1024 ** 3)", None, timeout=30)
    assert not r.ok and "MemoryError" in r.erro


def test_gancho_bloqueia_mesmo_sem_ast(dxf, tmp_path, monkeypatch):
    """2ª camada: com a verificação do AST desligada, o gancho de auditoria ainda bloqueia."""
    monkeypatch.setattr(sb, "verificar_codigo", lambda c: None)
    monkeypatch.setattr(sb, "BUILTINS_RESTRITOS", False)  # prova o gancho sozinho (sem os builtins enxutos)
    fora = tmp_path / "fora.txt"
    casos = {
        f"open({str(fora)!r}, 'w').write('x')": "escrita proibida",
        "open('/etc/hostname').read()": "leitura proibida",
        "import socket": "import proibido",
        "s = __import__('_socket').socket()": "import proibido",
        "import os\nos.system('true')": "os.system",
        "import os\nos.listdir('/')": "os.listdir",
        f"doc.saveas({str(tmp_path / 'fora.dxf')!r})": "escrita proibida",
    }
    for codigo, esperado in casos.items():
        r = sb.executar_script(dxf, codigo, None, timeout=30)
        assert not r.ok and esperado in r.erro, (codigo, r.erro)
    assert not fora.exists() and not (tmp_path / "fora.dxf").exists()
    r = sb.executar_script(dxf, "open('dentro.txt', 'w').write('x')\nprint('ok')", None, timeout=30)
    assert r.ok and r.saida.strip() == "ok"  # o tmp do próprio sandbox é permitido


# ---------------------------------------------------------------- ferramentas


def _ctx(projeto, extras=None):
    from cad_ia.armazenamento import nova_proposta

    return Contexto(projeto.id, projeto.versao_atual, nova_proposta(projeto.id), extras=extras or {})


def test_ferramenta_executar_script(projeto):
    f = carregar_ferramentas()["executar_script"]
    ctx = _ctx(projeto)
    r = f.chamar(ctx, {"codigo": "for e in msp.query('TEXT'):\n    e.dxf.height *= 2\nprint('ok')", "descricao": "dobra os textos"})
    assert r["mudou"] and r["diferenca"]["modificadas"].get("TEXT") and r["saida"].strip() == "ok"
    assert len(ctx.rascunho.operacoes) == 1 and isinstance(ctx.rascunho.operacoes[0], OpScript)
    assert ctx.rascunho.operacoes[0].descricao == "dobra os textos"
    # chamar de novo substitui
    r = f.chamar(ctx, {"codigo": "msp.add_point((0, 0))", "descricao": "ponto"})
    assert r["aviso"].startswith("substituiu") and ctx.rascunho.operacoes[0].codigo == "msp.add_point((0, 0))"
    # script que não muda nada não vira operação nova
    r = f.chamar(ctx, {"codigo": "print(len(msp))", "descricao": "nada"})
    assert r["mudou"] is False and ctx.rascunho.operacoes[0].codigo == "msp.add_point((0, 0))"
    # erro do script vira ErroFerramenta, com a saída
    with pytest.raises(ErroFerramenta, match="ZeroDivisionError"):
        f.chamar(ctx, {"codigo": "print('antes')\n1/0", "descricao": "x"})


def test_ferramenta_recusa_misturar_com_outras_operacoes(projeto):
    f = carregar_ferramentas()["executar_script"]
    ctx = _ctx(projeto)
    ctx.rascunho.operacoes.append(OpModificar(handle="1A", alteracoes={"cor": 1}))
    with pytest.raises(ErroFerramenta, match="única operação"):
        f.chamar(ctx, {"codigo": "msp.add_point((0, 0))", "descricao": "x"})


def test_ferramenta_com_selecao_e_consulta(projeto, achar):
    from cad_ia.documento import abrir_documento

    h = achar(abrir_documento(projeto.id), "INSERT", bloco="TOMADA")
    ctx = _ctx(projeto, {"selecoes": {"S1": [h]}})
    ferr = carregar_ferramentas()
    r = ferr["consultar_com_script"].chamar(ctx, {"codigo": "print([e.dxf.handle for e in selecao])", "selecao": "s1"})
    assert json.loads(r["saida"].replace("'", '"')) == [h]
    assert ctx.rascunho.operacoes == []
    r = ferr["executar_script"].chamar(ctx, {"codigo": "for e in selecao:\n    e.dxf.layer = '0'", "descricao": "x", "selecao": "S1"})
    assert r["diferenca"]["modificadas"] == {"INSERT": 1}
    assert ctx.rascunho.operacoes[0].codigo.startswith(f'selecao = entidades(["{h}"])')
    with pytest.raises(ErroFerramenta, match="S9"):
        ferr["consultar_com_script"].chamar(ctx, {"codigo": "pass", "selecao": "S9"})


def test_filtro_mantem_script_e_gerais_e_esconde_eletricas():
    todas = carregar_ferramentas()
    gerais = {n for n, f in todas.items() if f.grupo != "eletrica"}
    eletricas = {n for n, f in todas.items() if f.grupo == "eletrica"}
    assert {"executar_script", "consultar_com_script"} <= gerais and eletricas
    so_cad = filtrar_ferramentas(todas, "espelhe esta parede e faça um offset de 15 cm")
    assert set(so_cad) == gerais
    # só conta/análise/numeração ativa as elétricas de saída; o resto as carrega com usar_ferramentas
    assert set(filtrar_ferramentas(todas, "mude estas tomadas para o circuito 5")) == gerais
    assert set(filtrar_ferramentas(todas, "faça o quantitativo e a queda de tensão")) == set(todas)


def test_imports_de_bibliotecas_funcionam_dentro_do_sandbox(dxf):
    """O gancho deixa o import listar as pastas das bibliotecas (antes, submódulos ainda não
    carregados, como ezdxf.bbox -> fontTools, davam ModuleNotFoundError)."""
    r = executar_script(dxf, "from ezdxf import bbox\nprint(bbox.extents(msp).size.x > 0)", None, timeout=60)
    assert r.ok and r.saida.strip() == "True", r.erro
