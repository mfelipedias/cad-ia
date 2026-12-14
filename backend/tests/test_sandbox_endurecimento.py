"""Endurecimento do sandbox (PoCs da revisão de segurança viram testes de recusa).

Convenção: "gancho sozinho" = AST desligado (`verificar_codigo` trocado), builtins completos
(`BUILTINS_RESTRITOS=False`) e isolamento em modo diagnóstico (sem bwrap); só o gancho de auditoria e a
trava de módulos do filho seguram. Canários ficam em `tmp_path`; nada de rede, de ~/.ssh ou ~/.claude.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import time

import ezdxf
import pytest

from cad_ia.script import api_cad, sandbox
from cad_ia.script.sandbox import CodigoRecusado, executar_plano, executar_script, verificar_codigo

FUNCOES = api_cad.nomes_para_sandbox()


def _atender_nada(msg):  # pragma: no cover
    raise AssertionError("o programa não devia chegar ao servidor")


def _plano(codigo, atender=_atender_nada, **kw):
    kw.setdefault("timeout", 20)
    kw.setdefault("prazo_total", 40)
    return executar_plano(codigo, atender, FUNCOES, **kw)


@pytest.fixture
def gancho_sozinho(monkeypatch):
    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)
    monkeypatch.setattr(sandbox, "BUILTINS_RESTRITOS", False)
    monkeypatch.setattr(sandbox, "BWRAP", None)
    monkeypatch.setattr(sandbox, "SEM_ISOLAMENTO", True)


@pytest.fixture
def so_builtins(monkeypatch):
    """AST desligado, builtins enxutos ligados (bwrap normal)."""
    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)


@pytest.fixture
def dxf(tmp_path):
    doc = ezdxf.new("R2018")
    doc.modelspace().add_line((0, 0), (1, 1))
    caminho = tmp_path / "origem.dxf"
    doc.saveas(caminho)
    return caminho


# ------------------------------------------------------------ 1. AST: nada de acesso dinâmico a atributo

ACESSO_DINAMICO = [
    "g = getattr\nU = '_' * 2\nG = g(g(cad.perguntar, U + 'func' + U), U + 'globals' + U)",  # PoC da revisão
    "g = getattr",
    "f = setattr",
    "f = type",
    "f = vars",
    "f = dir",
    "f = hasattr",
    "f = delattr",
    "list(map(getattr, [cad], ['x']))",
    "def f(a=getattr):\n    return a",
    "x = [getattr][0]",
    "import operator",
    "import string",
    "import functools",
    "import copy",
    "import importlib",
    "from operator import attrgetter",
    "print(type(cad))",
    "print(cad.__class__)",
    "print(cad.perguntar.__func__.__globals__)",
]


@pytest.mark.parametrize("codigo", ACESSO_DINAMICO)
def test_plano_recusa_acesso_dinamico_a_atributo(codigo):
    r = _plano(codigo)
    assert not r.ok and "recusado" in (r.erro or ""), (codigo, r.erro)


@pytest.mark.parametrize(
    "codigo",
    [
        "g = getattr",
        "f = type",
        "xs = [vars, dir]",
        "import operator\nf = operator.attrgetter('a')",
        "from operator import attrgetter, methodcaller",
        "from operator import methodcaller as m",
        "import string\nstring.Formatter().vformat('{0.__class__}', (doc,), {})",
        "from string import Formatter",
        "import functools\nfunctools.reduce(getattr, ['a'], doc)",
        "import typing\ntyping.get_type_hints(print)",
        "x = collections._sys",
        "'{0.a}'.format(doc)",
        "str.mro()",
    ],
)
def test_script_antigo_recusa_acesso_dinamico_a_atributo(codigo):
    with pytest.raises(CodigoRecusado):
        verificar_codigo(codigo)


def test_script_antigo_continua_aceitando_o_uso_legitimo():
    verificar_codigo("import math, itertools, collections\nfrom string import ascii_letters\nprint(math.pi, ascii_letters)")


def test_plano_runtime_sem_getattr_nem_type_nem_import_livre(so_builtins):
    """Sem o AST, os builtins enxutos do plano seguram: getattr/type/open/__import__ nem existem."""
    for codigo in ("print(getattr(cad, 'x'))", "print(type(cad))", "print(open('/etc/hostname'))", "print(vars())",
                   "print(globals())", "print(object)", "print(eval('1'))"):
        r = _plano(codigo)
        assert not r.ok and "NameError" in (r.erro or ""), (codigo, r.erro)
    for modulo in ("os", "sys", "operator", "string", "functools", "copy", "importlib", "subprocess", "socket"):
        r = _plano(f"import {modulo}")
        assert not r.ok and "import proibido" in (r.erro or ""), (modulo, r.erro)
    r = _plano("import math\nimport re\nprint(round(math.pi, 2), re.sub('a', 'b', 'aa'))")
    assert r.ok and r.saida.strip() == "3.14 bb", r


def test_script_antigo_runtime_sem_getattr_e_com_import_restrito(dxf, so_builtins):
    r = executar_script(dxf, "print(getattr(doc, 'dxfversion'))", None, timeout=30)
    assert not r.ok and "NameError" in (r.erro or ""), r
    r = executar_script(dxf, "import os\nprint(os.getpid())", None, timeout=30)
    assert not r.ok and "import proibido" in (r.erro or ""), r
    r = executar_script(dxf, "import math\nprint(math.pi > 3, len(list(msp)))", None, timeout=30)
    assert r.ok and r.saida.strip() == "True 1", r


def test_script_antigo_attrgetter_e_formatter_nao_existem_no_filho(dxf, monkeypatch):
    """Mesmo sem o AST (e sem builtins enxutos), `operator.attrgetter` e `string.Formatter` foram retirados
    dos módulos do processo filho: não há como alcançar `__globals__` por nome montado em execução."""
    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)
    monkeypatch.setattr(sandbox, "BUILTINS_RESTRITOS", False)
    for codigo in (
        "import operator\nf = operator.attrgetter('__class__')",
        "import operator\nf = operator.methodcaller('x')",
        "import string\nstring.Formatter().vformat('{0.__class__}', (doc,), {})",
    ):
        r = executar_script(dxf, codigo, None, timeout=30)
        assert not r.ok and "AttributeError" in (r.erro or ""), (codigo, r.erro)


# ------------------------------------------------------------ 1b. o programa não alcança o canal nem os/sys


def test_globais_do_cad_e_dos_itens_nao_tem_os_sys_nem_o_canal(so_builtins):
    """Sem o AST (que já recusa `__globals__`), o `__globals__` de qualquer coisa entregue ao programa é um
    dicionário que só tem `__builtins__` enxuto (e dunders): nada de os/sys/executor-base/descritores."""
    codigo = textwrap.dedent(
        """
        perigosos = ['getattr', 'setattr', 'open', 'eval', 'exec', 'compile', '__import__', 'type', 'vars',
                     'globals', 'object', 'super', 'input', 'breakpoint', 'memoryview']
        conj = cad.sel('S1')
        for f in (cad.perguntar.__func__, cad.apagar.__func__, conj.itens.__func__, conj.tipo.__func__):
            print(sorted(k for k in f.__globals__ if not k.startswith('__')))
            print([n for n in perigosos if n in f.__globals__['__builtins__']])
            print([n for n in perigosos if n in f.__builtins__])
        """
    )
    r = _plano(codigo, lambda m: {"ok": True, "conj": {"nome": "S1", "total": 1}})
    assert r.ok, r.erro
    assert r.saida.strip().splitlines() == ["[]"] * 12, r.saida


def test_programa_nao_alcanca_o_executor_pelos_itens_devolvidos(so_builtins):
    """Itens leves e conjuntos devolvidos pelo servidor também têm globais limpos."""
    codigo = "i = cad.sel('S1').itens()[0]\nprint(sorted(k for k in i.__init__.__globals__ if not k.startswith('__')))"
    r = _plano(codigo, lambda m: {"ok": True, "conj": {"nome": "S1", "total": 1}} if m["m"] == "sel" else {"ok": True, "v": [{"handle": "A1"}]})
    assert r.ok and r.saida.strip() == "[]", r


# ------------------------------------------------------------ 1c. mensagem final autenticada


def _executor_falso(tmp_path, corpo: str):
    arq = tmp_path / "executor_falso.py"
    arq.write_text(textwrap.dedent(corpo))
    return arq


@pytest.fixture
def diagnostico(monkeypatch):
    monkeypatch.setattr(sandbox, "BWRAP", None)
    monkeypatch.setattr(sandbox, "SEM_ISOLAMENTO", True)


def test_linha_fim_forjada_sem_o_segredo_e_ignorada(tmp_path, monkeypatch, diagnostico):
    falso = _executor_falso(tmp_path, """
        import sys
        sys.stdin.readline()
        sys.stdout.write('{"fim": true, "saida": "FORJADO", "erro": null}\\n'); sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    r = _plano("print(1)")
    assert not r.ok and "FORJADO" not in r.saida and "inválida" in (r.erro or ""), r


def test_linha_fim_com_segredo_errado_e_recusada(tmp_path, monkeypatch, diagnostico):
    falso = _executor_falso(tmp_path, """
        import sys
        sys.stdin.readline()
        sys.stdout.write('{"fim": true, "k": "chute", "saida": "FORJADO", "erro": null}\\n'); sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    r = _plano("print(1)")
    assert not r.ok and r.saida == ""


def test_linha_fim_com_o_segredo_certo_passa_e_e_truncada(tmp_path, monkeypatch, diagnostico):
    falso = _executor_falso(tmp_path, """
        import json, sys
        k = sys.stdin.readline().strip()
        msg = {"fim": True, "k": k, "saida": "s" * 50000, "erro": None, "pergunta": "p" * 50000}
        sys.stdout.write(json.dumps(msg) + "\\n"); sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    r = _plano("print(1)")
    assert r.ok and len(r.saida) <= sandbox.MAX_TEXTO + 1 and len(r.pergunta) <= sandbox.MAX_TEXTO + 1


def test_erro_do_filho_tambem_e_truncado(tmp_path, monkeypatch, diagnostico):
    falso = _executor_falso(tmp_path, """
        import json, sys
        k = sys.stdin.readline().strip()
        sys.stdout.write(json.dumps({"fim": True, "k": k, "saida": "", "erro": "e" * 90000}) + "\\n"); sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    r = _plano("print(1)")
    assert not r.ok and len(r.erro) <= sandbox.MAX_TEXTO + 1


def test_segredo_nao_vai_por_env_nem_argv(tmp_path, monkeypatch, diagnostico):
    """O segredo chega pela 1ª linha do stdin: não aparece no ambiente nem na linha de comando do filho."""
    falso = _executor_falso(tmp_path, """
        import json, os, sys
        k = sys.stdin.readline().strip()
        vazou = k in " ".join(sys.argv) or any(k in v for v in os.environ.values()) or k in open("/proc/self/cmdline").read()
        sys.stdout.write(json.dumps({"fim": True, "k": k, "saida": "vazou" if vazou else "limpo", "erro": None}) + "\\n")
        sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    r = _plano("print(1)")
    assert r.ok and r.saida == "limpo", r


def test_chamadas_forjadas_continuam_validadas_pelo_servidor(tmp_path, monkeypatch, diagnostico):
    """Uma chamada cad.* forjada não ganha poder: quem decide é `atender` (aqui recusa tudo)."""
    falso = _executor_falso(tmp_path, """
        import json, sys
        k = sys.stdin.readline().strip()
        sys.stdout.write(json.dumps({"m": "os.system", "a": ["id"], "k": {}}) + "\\n"); sys.stdout.flush()
        resp = json.loads(sys.stdin.readline())
        sys.stdout.write(json.dumps({"fim": True, "k": k, "saida": str(resp), "erro": None}) + "\\n"); sys.stdout.flush()
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    vistas = []
    r = _plano("print(1)", lambda m: vistas.append(m) or {"ok": False, "erro": "não existe"})
    assert vistas and vistas[0]["m"] == "os.system" and "não existe" in r.saida


# ------------------------------------------------------------ 2. gancho de auditoria sozinho

def _canarios(tmp_path):
    return {n: tmp_path / f"canario-{n}" for n in ("fork_exec", "fifo", "nod", "xattr")}


def test_gancho_sozinho_fork_exec_via_importlib(gancho_sozinho, tmp_path):
    alvo = tmp_path / "canario-fork_exec"
    codigo = textwrap.dedent(
        f"""
        ps = __import__("importlib").import_module("_posixsubprocess")
        ps.fork_exec(["/usr/bin/touch", {str(alvo)!r}], [b"/usr/bin/touch", {str(alvo).encode()!r}], True, (), None, None,
                     -1, -1, -1, -1, -1, -1, -1, -1, False, False, -1, None, None, None, -1, None, False)
        """
    )
    r = _plano(codigo)
    assert not r.ok and not alvo.exists(), r
    assert "proibido" in (r.erro or "") or "ImportError" in (r.erro or "") or "No module" in (r.erro or ""), r.erro


@pytest.mark.parametrize("modulo", ["_posixsubprocess", "_socket", "_ctypes", "_posixshmem", "_multiprocessing",
                                    "mmap", "resource", "signal", "importlib", "subprocess", "ctypes"])
def test_gancho_sozinho_modulos_de_processo_rede_memoria_nao_importam(gancho_sozinho, modulo):
    for via in (f"__import__({modulo!r})",
                f"__import__('importlib').import_module({modulo!r})" if modulo != "importlib" else "__import__('importlib')"):
        r = _plano(f"x = {via}\nprint('importou')")
        assert not r.ok and "importou" not in r.saida, (modulo, via, r.erro)


@pytest.mark.parametrize("nome,codigo", [
    ("fifo", "import os\nos.mkfifo({alvo!r})"),
    ("nod", "import os\nos.mknod({alvo!r})"),
    ("xattr", "import os\nopen({alvo!r}, 'w').close()\nos.setxattr({alvo!r}, 'user.x', b'1')"),
])
def test_gancho_sozinho_funcoes_do_os_sem_evento_foram_retiradas(gancho_sozinho, tmp_path, nome, codigo):
    alvo = tmp_path / f"canario-{nome}"
    r = _plano(codigo.format(alvo=str(alvo)))
    assert not r.ok and not alvo.exists(), r
    assert "has no attribute" in (r.erro or "") or "proibida" in (r.erro or ""), r.erro


def test_gancho_sozinho_posix_tambem_sem_as_funcoes(gancho_sozinho, tmp_path):
    alvo = tmp_path / "canario-posix"
    r = _plano(f"import posix\nposix.mkfifo({str(alvo)!r})")
    assert not r.ok and not alvo.exists(), r


@pytest.mark.parametrize("funcao", ["fork", "kill", "setsid", "posix_spawn", "execv", "system", "popen", "removexattr"])
def test_gancho_sozinho_funcoes_perigosas_do_os_nao_existem(gancho_sozinho, funcao):
    r = _plano(f"import os\nprint(hasattr(os, {funcao!r}))")
    assert r.ok and r.saida.strip() == "False", r


def test_gancho_sozinho_script_antigo_mkfifo_e_fork_exec(dxf, tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "verificar_codigo", lambda c: None)
    monkeypatch.setattr(sandbox, "BUILTINS_RESTRITOS", False)
    monkeypatch.setattr(sandbox, "BWRAP", None)
    monkeypatch.setattr(sandbox, "SEM_ISOLAMENTO", True)
    alvo = tmp_path / "canario-antigo"
    r = executar_script(dxf, f"import os\nos.mkfifo({str(alvo)!r})", None, timeout=30)
    assert not r.ok and not alvo.exists(), r
    r = executar_script(dxf, "__import__('importlib').import_module('_posixsubprocess')\nprint('importou')", None, timeout=30)
    assert not r.ok and "importou" not in r.saida, r


def test_gancho_sozinho_leitura_e_escrita_fora_do_tmp_seguem_barradas(gancho_sozinho, tmp_path):
    alvo = tmp_path / "canario-escrita"
    r = _plano(f"open({str(alvo)!r}, 'w').write('x')")
    assert not r.ok and "escrita proibida" in (r.erro or "") and not alvo.exists()
    leitura = tmp_path / "canario-leitura"
    leitura.write_text("segredo-do-canario")
    r = _plano(f"print(open({str(leitura)!r}).read())")
    assert not r.ok and "segredo-do-canario" not in r.saida and "leitura proibida" in (r.erro or "")


# ------------------------------------------------------------ 2b. seccomp (com bwrap)


def _rodar_no_bwrap(codigo: str, tmp_path):
    fd = sandbox._abrir_seccomp()
    if fd is None:
        pytest.skip("filtro seccomp indisponível (libseccomp.so.2)")
    try:
        cmd = sandbox._comando_isolado(str(tmp_path), None, fd_seccomp=fd) + ["--", sys.executable, "-I", "-c", codigo]
        return subprocess.run(cmd, pass_fds=(fd,), capture_output=True, text=True, timeout=60)
    finally:
        os.close(fd)


@pytest.mark.skipif(not sandbox.BWRAP, reason="sem bwrap")
def test_seccomp_nega_processo_novo_socket_inet_e_mknod_mas_permite_thread_e_unix(tmp_path):
    negados = {
        "fork": "import os\nos.fork()",
        "socket inet": "import socket\nsocket.socket(socket.AF_INET)",
        "mknod": f"import os\nos.mknod({str(tmp_path / 'n')!r})",
        "subprocess": "import subprocess\nsubprocess.run(['/usr/bin/id'])",
    }
    for nome, codigo in negados.items():
        r = _rodar_no_bwrap(codigo, tmp_path)
        assert r.returncode != 0 and "Operation not permitted" in r.stderr, (nome, r.stderr[-200:])
    r = _rodar_no_bwrap("import socket, threading\nsocket.socket(socket.AF_UNIX).close()\n"
                        "t = threading.Thread(target=print, args=('thr',)); t.start(); t.join()", tmp_path)
    assert r.returncode == 0 and "thr" in r.stdout, r.stderr


@pytest.mark.skipif(not sandbox.BWRAP, reason="sem bwrap")
def test_plano_roda_normalmente_com_bwrap_e_seccomp():
    r = _plano("print(sum(range(5)))")
    assert r.ok and r.saida.strip() == "10", r
    assert sandbox.estado_do_isolamento()["modo"] == "bwrap"


# ------------------------------------------------------------ 3. falha fechada sem bwrap


@pytest.fixture
def sem_bwrap(monkeypatch):
    monkeypatch.setattr(sandbox, "BWRAP", None)
    monkeypatch.setattr(sandbox, "SEM_ISOLAMENTO", False)

    def nao_deve_iniciar(*a, **k):
        raise AssertionError("não devia iniciar nenhum processo sem isolamento")

    monkeypatch.setattr(sandbox.subprocess, "Popen", nao_deve_iniciar)


def test_plano_falha_fechado_sem_bwrap(sem_bwrap):
    r = _plano("print(1)")
    assert not r.ok and "isolamento indisponível" in r.erro and r.indisponivel and r.chamadas == 0


def test_script_antigo_falha_fechado_sem_bwrap(sem_bwrap, dxf):
    r = executar_script(dxf, "print(1)", None, timeout=10)
    assert not r.ok and "isolamento indisponível" in r.erro


def test_estado_do_isolamento_sem_bwrap(sem_bwrap):
    e = sandbox.estado_do_isolamento()
    assert e["pronto"] is False and e["modo"] == "indisponivel" and e["bwrap"] is None and e["aviso"]


def test_diagnostico_explicito_roda_e_registra_aviso(monkeypatch, caplog, dxf):
    monkeypatch.setattr(sandbox, "BWRAP", None)
    monkeypatch.setattr(sandbox, "SEM_ISOLAMENTO", True)
    with caplog.at_level("WARNING", logger=sandbox.log.name):
        r = _plano("print(2)")
        r2 = executar_script(dxf, "print(3)", None, timeout=30)
    assert r.ok and r.saida.strip() == "2" and r2.ok and r2.saida.strip() == "3"
    avisos = [x for x in caplog.records if "SEM isolamento" in x.getMessage()]
    assert len(avisos) >= 2
    e = sandbox.estado_do_isolamento()
    assert e["pronto"] is True and e["modo"] == "diagnostico-sem-isolamento" and e["sem_isolamento_explicito"]


def test_variavel_bwrap_zero_sem_diagnostico_falha_fechado():
    """CAD_IA_SCRIPT_BWRAP=0 sozinho não liga o modo diagnóstico (avaliado num interpretador novo)."""
    codigo = (
        "import os; os.environ['CAD_IA_SCRIPT_BWRAP']='0'; os.environ.pop('CAD_IA_SCRIPT_SEM_ISOLAMENTO', None)\n"
        "from cad_ia.script import sandbox\n"
        "r = sandbox.executar_plano('print(1)', lambda m: {}, {}, timeout=5)\n"
        "print(sandbox.BWRAP, r.ok, r.indisponivel, sandbox.estado_do_isolamento()['modo'])"
    )
    saida = subprocess.run([sys.executable, "-c", codigo], capture_output=True, text=True, timeout=60)
    assert saida.stdout.split()[-4:] == ["None", "False", "True", "indisponivel"], saida.stderr[-500:]


# ------------------------------------------------------------ 4. prazo e volume no lado do pai


def test_chamada_lenta_no_pai_estoura_o_prazo_e_abandona(monkeypatch):
    def lenta(msg):
        time.sleep(6)
        return {"ok": True, "v": None}

    t0 = time.monotonic()
    r = _plano("cad.sel('S1')", lenta, prazo_total=1.5, timeout=30)
    assert not r.ok and r.abandonado and "tempo total" in r.erro
    assert time.monotonic() - t0 < 5


def test_tempo_gasto_no_pai_conta_para_o_prazo_total():
    def media(msg):
        time.sleep(0.4)
        return {"ok": True, "v": None}

    t0 = time.monotonic()
    r = _plano("for i in range(50):\n    cad.sel('S1')\n", media, prazo_total=2.0, timeout=30)
    assert not r.ok and "tempo total" in r.erro and r.chamadas < 50
    assert time.monotonic() - t0 < 6


def test_cancelamento_durante_chamada_no_pai():
    import threading

    cancelar = threading.Event()
    threading.Timer(0.5, cancelar.set).start()

    def lenta(msg):
        time.sleep(6)
        return {"ok": True, "v": None}

    t0 = time.monotonic()
    r = _plano("cad.sel('S1')", lenta, cancelar=cancelar, timeout=30)
    assert not r.ok and r.abandonado and time.monotonic() - t0 < 5


def test_total_de_bytes_recebidos_do_filho_e_limitado(monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_BYTES_PLANO", 20_000)
    r = _plano("for i in range(300):\n    cad.sel('x' * 2000)\n", lambda m: {"ok": True, "v": None}, max_chamadas=1000)
    assert not r.ok and "dados demais" in r.erro


def test_resposta_gigante_nao_trava_o_pai_se_o_filho_nao_le(tmp_path, monkeypatch, diagnostico):
    falso = _executor_falso(tmp_path, """
        import sys, time
        sys.stdin.readline()
        sys.stdout.write('{"m": "x", "a": [], "k": {}}\\n'); sys.stdout.flush()
        time.sleep(30)
    """)
    monkeypatch.setattr(sandbox, "EXECUTOR_PLANO", falso)
    t0 = time.monotonic()
    r = _plano("print(1)", lambda m: {"ok": True, "v": "x" * 5_000_000}, timeout=2, prazo_total=10)
    assert not r.ok and time.monotonic() - t0 < 12


# ------------------------------------------------------------ 5. disco


@pytest.mark.skipif(not sandbox.BWRAP, reason="sem bwrap")
def test_tmp_do_plano_e_limitado(so_builtins, monkeypatch):
    monkeypatch.setattr(sandbox, "BUILTINS_RESTRITOS", False)
    r = _plano("f = open('grande.bin', 'wb')\nf.write(b'x' * (64 * 1024 * 1024))\nf.close()\nprint('gravou')")
    assert not r.ok and "gravou" not in r.saida, r


def test_stderr_lido_e_so_a_cauda(tmp_path):
    arq = tmp_path / "erro.txt"
    arq.write_bytes(b"a" * 100_000 + b"FIM")
    cauda = sandbox._cauda(arq)
    assert len(cauda) == sandbox.MAX_ERRO_TXT and cauda.endswith(b"FIM")


# ------------------------------------------------------------ 6. mensagens genéricas


def test_motivo_da_queda_nao_vaza_o_stderr_para_o_modelo(caplog):
    with caplog.at_level("WARNING", logger=sandbox.log.name):
        msg = sandbox._motivo_da_queda(1, b"Traceback\n  File '/home/usuario/segredo.py'\nValueError: /etc/passwd")
    assert "segredo" not in msg and "passwd" not in msg and "Traceback" not in msg
    assert any("segredo.py" in r.getMessage() for r in caplog.records)
    assert "limite de CPU" in sandbox._motivo_da_queda(-24, b"")
