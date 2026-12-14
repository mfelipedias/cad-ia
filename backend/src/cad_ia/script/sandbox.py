"""Sandbox de scripts Python (ezdxf) escritos pela IA.

Camadas de proteção (nenhuma é uma prisão perfeita; o código vem da IA, mas textos de um DWG
podem trazer prompt injection, então o objetivo é: não ler/escrever fora do tmp, sem rede, sem
processos, sem estourar a máquina):

1. Verificação do AST antes de rodar (`verificar_codigo`): imports só de uma lista branca
   (math, itertools, collections, re, ezdxf...), sem open/exec/eval/compile/__import__/globals,
   sem atributos dunder (`__class__`, `__globals__`...), sem métodos de arquivo do ezdxf
   (saveas, readfile...), sem módulos perigosos como atributo (`ezdxf.filemanagement.os`),
   getattr/setattr só com nome constante sem "_".
2. Subprocesso separado: `python -I` do venv, cwd num tmpdir vazio, ambiente mínimo (sem chaves),
   sessão própria (timeout mata o grupo inteiro).
3. Limites do kernel (setrlimit): memória virtual (RLIMIT_AS), CPU, tamanho de arquivo, sem core.
4. Gancho de auditoria (sys.addaudithook, irremovível) no filho, instalado depois de abrir o
   desenho: bloqueia socket/subprocess/ctypes/exec de processos, escrita fora do tmp e do destino,
   leitura fora do tmp e das bibliotecas do Python/ezdxf/fontes, imports de rede/processo.

Limitações conhecidas: um código malicioso esperto ainda pode gastar CPU/RAM até o limite, e
o gancho de auditoria do CPython não cobre extensões em C que façam syscalls diretas (nenhuma
alcançável sem import proibido). Por isso a camada principal é o bubblewrap (BWRAP abaixo):
namespaces sem root, sem rede, enxergando só /usr, o venv, a origem e o tmp, mais um filtro seccomp.
Sem bwrap o sandbox FALHA FECHADO ("isolamento indisponível"), salvo CAD_IA_SCRIPT_SEM_ISOLAMENTO=1
(diagnóstico). Detalhes e limitações: docs/ia.md, seção "Endurecimento".
"""

from __future__ import annotations

import ast
import contextvars
import ctypes
import hmac
import json
import logging
import os
import re
import resource
import secrets
import shutil
import signal
import site
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

EXECUTOR = Path(__file__).with_name("_executor.py")

LIMITE_MEMORIA = int(os.environ.get("CAD_IA_SCRIPT_MEMORIA_MB", "2048")) * 1024 * 1024
LIMITE_ARQUIVO = 1024 * 1024 * 1024  # 1 GB por arquivo gravado
LIMITE_CODIGO = 30_000  # caracteres

IMPORTS_PERMITIDOS = frozenset(
    {
        "math", "cmath", "statistics", "itertools", "functools", "operator", "collections",
        "re", "string", "textwrap", "json", "copy", "decimal", "fractions", "random",
        "dataclasses", "enum", "bisect", "heapq", "ezdxf",
    }
)  # `typing` saiu: get_type_hints/ForwardRef avaliam (eval) strings, o que driblaria o AST
# Modo plano: programa de 5-15 linhas, só o que ele precisa (sem operator/string/functools/copy, que
# alcançam atributos por nome montado em tempo de execução)
IMPORTS_PLANO = frozenset({"math", "re", "itertools", "collections", "statistics"})
IMPORTS_PROIBIDOS_EZDXF = ("ezdxf.addons.odafc", "ezdxf.addons.browser", "ezdxf.addons.drawing.qtviewer")
NOMES_PROIBIDOS = frozenset(
    {
        "open", "exec", "eval", "compile", "__import__", "globals", "locals", "vars", "input",
        "breakpoint", "help", "exit", "quit", "memoryview", "delattr", "__builtins__",
        "__loader__", "__spec__", "__file__", "__build_class__",
        # acesso a atributo por nome montado em tempo de execução: proibidos em QUALQUER posição
        # (carregados, atribuídos, passados como argumento, ex.: `g = getattr`)
        "getattr", "setattr", "hasattr", "type", "dir",
    }
)
# nomes que o programa também não pode importar/receber de módulos (alcançam atributo por nome)
NOMES_DE_ACESSO_DINAMICO = frozenset(
    {"attrgetter", "methodcaller", "Formatter", "vformat", "get_field", "get_value", "getattr_static",
     "mro", "get_type_hints", "ForwardRef", "resolve_name", "import_module", "__import__"}
)
ATRIBUTOS_PROIBIDOS = frozenset(
    {
        "saveas", "save", "readfile", "readzip", "recover", "read_file", "write_text",
        "write_bytes", "read_text", "read_bytes", "unlink", "rmdir", "mkdir", "chmod",
        "gi_frame", "gi_code", "cr_frame", "cr_code", "ag_frame", "f_globals", "f_locals",
        "f_back", "f_builtins", "tb_frame", "tb_next", "func_globals", "addons",
        # módulos perigosos alcançáveis como atributo de outro módulo (ezdxf.filemanagement.os...):
        # o import deles já é proibido; isto fecha o atalho pelo atributo
        "os", "sys", "subprocess", "socket", "shutil", "pathlib", "ctypes", "importlib", "builtins",
        "posix", "io", "modules", "environ", "system", "popen",
        # '{0.filemanagement.os}'.format(ezdxf) navega atributos sem passar pelo AST: use f-string
        "format", "format_map",
        "mro",
    }
    | NOMES_DE_ACESSO_DINAMICO
)


# Isolamento do kernel com bubblewrap (namespaces sem root): o filho só enxerga /usr, o venv, o
# executor, o desenho de origem (somente leitura) e o próprio tmp; sem rede (namespace de rede
# vazio), sem os outros processos e sem a home. É a camada principal; AST e gancho de auditoria
# viram defesa extra.
#
# FALHA FECHADA: sem bwrap (não está no PATH do serviço, ou CAD_IA_SCRIPT_BWRAP=0) o código NÃO roda;
# o resultado é "isolamento indisponível". Só a variável explícita de diagnóstico
# CAD_IA_SCRIPT_SEM_ISOLAMENTO=1 libera a execução sem namespace (com log.warning a cada execução).
BWRAP = shutil.which("bwrap") if os.environ.get("CAD_IA_SCRIPT_BWRAP", "1") != "0" else None
SEM_ISOLAMENTO = os.environ.get("CAD_IA_SCRIPT_SEM_ISOLAMENTO", "0") == "1"
SECCOMP_ATIVO = os.environ.get("CAD_IA_SCRIPT_SECCOMP", "1") != "0"
# Só diagnóstico/testes: com False o filho roda com os builtins completos (para provar o gancho de
# auditoria sozinho). Nunca desligar em produção.
BUILTINS_RESTRITOS = True
if BWRAP is None:
    log.warning(
        "bwrap indisponível (ou CAD_IA_SCRIPT_BWRAP=0): scripts e programas do modo plano serão RECUSADOS "
        "(isolamento indisponível)%s",
        "; CAD_IA_SCRIPT_SEM_ISOLAMENTO=1 está ativo, então rodarão SEM namespace" if SEM_ISOLAMENTO else "",
    )
# Scripts simultâneos: cada um pode usar até LIMITE_MEMORIA; o serviço tem MemoryMax=6G.
_VAGAS = threading.BoundedSemaphore(int(os.environ.get("CAD_IA_SCRIPT_SIMULTANEOS", "2")))

TMPFS_PLANO = 16 * 1024 * 1024  # o programa do plano não grava desenho: tmp pequeno, em memória
FSIZE_PLANO = 4 * 1024 * 1024  # RLIMIT_FSIZE do plano (inclui o erro.txt)
MAX_ERRO_TXT = 8192  # bytes lidos do stderr do filho
MAX_TEXTO = 2000  # saida/erro/pergunta aceitos do filho (truncados no pai)
MAX_BYTES_PLANO = 32 * 1024 * 1024  # total recebido do filho por execução
MAX_LINHA_PLANO = 1024 * 1024  # uma mensagem do canal (bytes)

ERRO_ISOLAMENTO = (
    "isolamento indisponível: o bubblewrap (bwrap) não está disponível neste servidor; por segurança o "
    "código gerado não foi executado"
)

_SECCOMP_NEGADOS = (
    "ptrace", "mount", "umount2", "pivot_root", "chroot", "swapon", "swapoff", "reboot", "kexec_load",
    "kexec_file_load", "init_module", "finit_module", "delete_module", "process_vm_readv", "process_vm_writev",
    "keyctl", "add_key", "request_key", "bpf", "userfaultfd", "io_uring_setup", "io_uring_enter",
    "io_uring_register", "perf_event_open", "setns", "unshare", "open_by_handle_at", "name_to_handle_at",
    "fanotify_init", "mknod", "mknodat", "fork", "vfork", "move_mount", "open_tree", "fsopen",
    "fsmount", "fsconfig", "fspick", "mount_setattr", "acct", "quotactl", "lookup_dcookie",
)
_FILTRO_SECCOMP: list[bytes | None] = []  # cache (uma entrada depois da primeira montagem)


def _montar_filtro_seccomp() -> bytes | None:
    """Filtro seccomp-BPF (formato do `bwrap --seccomp`) montado com a libseccomp do sistema via ctypes
    (não há pacote Python nem comando instalado para isso). None se a libseccomp não existir.

    Nega (EPERM): ptrace, mount e afins, process_vm_*, keyctl, bpf, userfaultfd, io_uring_*, setns/unshare,
    mknod, fork/vfork/clone3 e clone SEM CLONE_THREAD (nenhum processo novo; threads continuam), e socket
    fora de AF_UNIX. NÃO nega execve: o próprio bwrap precisa dele para iniciar o interpretador."""
    if _FILTRO_SECCOMP:
        return _FILTRO_SECCOMP[0]
    filtro: bytes | None = None
    try:
        lib = ctypes.CDLL("libseccomp.so.2")

        class _Cmp(ctypes.Structure):
            _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int), ("a", ctypes.c_uint64), ("b", ctypes.c_uint64)]

        lib.seccomp_init.argtypes = [ctypes.c_uint32]
        lib.seccomp_init.restype = ctypes.c_void_p
        lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
        lib.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p]
        lib.seccomp_export_bpf.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.seccomp_release.argtypes = [ctypes.c_void_p]
        negar = 0x00050000 | 1  # SCMP_ACT_ERRNO(EPERM)
        ctx = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
        if not ctx:
            raise OSError("seccomp_init falhou")
        try:
            def regra(nome: str, cmps: list[_Cmp] | None = None, acao: int = negar) -> None:
                nr = lib.seccomp_syscall_resolve_name(nome.encode())
                if nr < 0:  # syscall que esta arquitetura não tem
                    return
                arr = (_Cmp * len(cmps))(*cmps) if cmps else None
                if lib.seccomp_rule_add_array(ctx, acao, nr, len(cmps or []), arr) != 0:
                    raise OSError(f"seccomp_rule_add_array({nome}) falhou")

            for nome in _SECCOMP_NEGADOS:
                regra(nome)
            # clone3 recebe os flags numa struct (o seccomp não a inspeciona): ENOSYS faz a glibc cair para o
            # clone clássico, que é filtrado acima (com EPERM as threads deixariam de nascer)
            regra("clone3", acao=0x00050000 | 38)
            regra("socket", [_Cmp(0, 1, 1, 0)])  # arg0 != AF_UNIX
            regra("clone", [_Cmp(0, 7, 0x10000, 0)])  # (flags & CLONE_THREAD) == 0
            fd = os.memfd_create("cad-ia-seccomp")
            try:
                if lib.seccomp_export_bpf(ctx, fd) != 0:
                    raise OSError("seccomp_export_bpf falhou")
                os.lseek(fd, 0, os.SEEK_SET)
                filtro = os.read(fd, 1 << 20)
            finally:
                os.close(fd)
        finally:
            lib.seccomp_release(ctx)
    except (OSError, AttributeError) as e:
        log.warning("filtro seccomp indisponível (%s): o sandbox segue só com bwrap + gancho", e)
        filtro = None
    _FILTRO_SECCOMP.append(filtro)
    return filtro


def estado_do_isolamento() -> dict[str, Any]:
    """Estado das camadas de isolamento, para um endpoint de saúde. `pronto` = scripts/planos podem rodar."""
    seccomp = bool(BWRAP) and SECCOMP_ATIVO and _montar_filtro_seccomp() is not None
    pronto = bool(BWRAP) or SEM_ISOLAMENTO
    return {
        "pronto": pronto,
        "bwrap": BWRAP,
        "seccomp": seccomp,
        "sem_isolamento_explicito": SEM_ISOLAMENTO and not BWRAP,
        "modo": "bwrap" if BWRAP else ("diagnostico-sem-isolamento" if SEM_ISOLAMENTO else "indisponivel"),
        "aviso": None if BWRAP else (
            "executando SEM namespace (CAD_IA_SCRIPT_SEM_ISOLAMENTO=1): só para diagnóstico" if SEM_ISOLAMENTO
            else ERRO_ISOLAMENTO
        ),
    }


def _exige_isolamento() -> str | None:
    """None se pode executar; senão a mensagem de erro (falha fechada). Loga a execução sem isolamento."""
    if BWRAP:
        return None
    if SEM_ISOLAMENTO:
        log.warning("executando código do sandbox SEM isolamento (CAD_IA_SCRIPT_SEM_ISOLAMENTO=1, só diagnóstico)")
        return None
    return ERRO_ISOLAMENTO


def _comando_isolado(tmp: str, origem: Path | None, tmpfs: int | None = None, arquivos: dict[str, str] | None = None,
                     fd_seccomp: int | None = None) -> list[str]:
    """Linha do bwrap. Com `tmpfs`, o tmp do filho é um tmpfs desse tamanho (limite de disco) e
    `arquivos` ({caminho no host: caminho no filho}) entram somente leitura por cima dele."""
    venv = str(Path(sys.prefix).resolve())
    cmd = [
        BWRAP, "--unshare-all", "--unshare-user", "--disable-userns", "--cap-drop", "ALL", "--die-with-parent", "--new-session",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--ro-bind", venv, venv,
        "--ro-bind", str(EXECUTOR.parent), str(EXECUTOR.parent),
        *(["--ro-bind", str(origem), str(origem)] if origem is not None else []),
    ]
    base = str(Path(sys.base_prefix).resolve())
    if not base.startswith("/usr"):  # python fora do /usr (ex.: instalado pelo uv): só leitura
        cmd += ["--ro-bind", base, base]
    if tmpfs:
        cmd += ["--size", str(tmpfs), "--tmpfs", tmp]
        for host, dentro in (arquivos or {}).items():
            cmd += ["--ro-bind", host, dentro]
    else:
        cmd += ["--bind", tmp, tmp]
    cmd += ["--chdir", tmp]
    if fd_seccomp is not None:
        cmd += ["--seccomp", str(fd_seccomp)]
    return cmd


class CodigoRecusado(ValueError):
    """O código não passou na verificação estática do sandbox."""


@dataclass
class ResultadoScript:
    ok: bool
    saida: str = ""
    erro: str | None = None
    # extras (além do contrato): resumo da diferença calculado no filho e tempos medidos
    diferenca: dict[str, Any] | None = None
    tempos: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------- verificação estática


_MODO_PLANO: contextvars.ContextVar[bool] = contextvars.ContextVar("cad_ia_modo_plano", default=False)


def verificar_codigo(codigo: str) -> None:
    """Levanta CodigoRecusado com uma mensagem clara (em português) se o código usar algo proibido.

    No modo plano (`_MODO_PLANO`) vale a lista de imports `IMPORTS_PLANO`, bem menor."""
    permitidos = IMPORTS_PLANO if _MODO_PLANO.get() else IMPORTS_PERMITIDOS
    if len(codigo) > LIMITE_CODIGO:
        raise CodigoRecusado(f"código grande demais ({len(codigo)} caracteres; máximo {LIMITE_CODIGO})")
    try:
        arvore = ast.parse(codigo, "<script>", "exec")
    except SyntaxError as e:
        raise CodigoRecusado(f"erro de sintaxe na linha {e.lineno}: {e.msg}") from None
    if _MODO_PLANO.get() and re.search(r"\.\s*_\w", codigo):  # cad._algo: o canal interno não é para o programa
        raise CodigoRecusado("código recusado pelo sandbox: atributo que começa com '_' não é permitido")
    problemas: list[str] = []
    for no in ast.walk(arvore):
        linha = getattr(no, "lineno", "?")
        if isinstance(no, ast.Import):
            for a in no.names:
                _checar_import(a.name, linha, problemas, permitidos)
        elif isinstance(no, ast.ImportFrom):
            if no.level:
                problemas.append(f"linha {linha}: import relativo não é permitido")
            else:
                _checar_import(no.module or "", linha, problemas, permitidos)
                for a in no.names:
                    if a.name.startswith("_"):
                        problemas.append(f"linha {linha}: import de nome privado ({a.name})")
                    elif a.name in NOMES_DE_ACESSO_DINAMICO or a.name in ATRIBUTOS_PROIBIDOS or a.name in NOMES_PROIBIDOS:
                        problemas.append(f"linha {linha}: import de '{a.name}' não é permitido")
        elif isinstance(no, ast.Name):
            if no.id in NOMES_PROIBIDOS or (no.id.startswith("__") and no.id.endswith("__")):
                problemas.append(f"linha {linha}: '{no.id}' não é permitido")
        elif isinstance(no, ast.Attribute):
            if no.attr.startswith("__") or no.attr in ATRIBUTOS_PROIBIDOS or no.attr.lstrip("_") in ATRIBUTOS_PROIBIDOS:
                problemas.append(f"linha {linha}: atributo '.{no.attr}' não é permitido")
    if problemas:
        raise CodigoRecusado("código recusado pelo sandbox: " + "; ".join(dict.fromkeys(problemas[:8])))


def _checar_import(nome: str, linha: Any, problemas: list[str], permitidos: frozenset[str] = IMPORTS_PERMITIDOS) -> None:
    raiz = nome.split(".")[0]
    if raiz not in permitidos:
        problemas.append(
            f"linha {linha}: import de '{nome}' não é permitido (só {', '.join(sorted(permitidos))})"
        )
    elif any(nome == p or nome.startswith(p + ".") for p in IMPORTS_PROIBIDOS_EZDXF):
        problemas.append(f"linha {linha}: '{nome}' não é permitido")


# ---------------------------------------------------------------- execução


def _pastas_de_leitura() -> list[str]:
    """Onde o filho pode ler: bibliotecas do Python e do venv e pastas de fontes (o ezdxf mede textos)."""
    pastas = {
        sys.prefix, sys.base_prefix, sys.exec_prefix,
        sysconfig.get_paths().get("stdlib", ""), sysconfig.get_paths().get("platstdlib", ""),
        "/usr/share/fonts", "/usr/local/share/fonts",
        str(Path.home() / ".fonts"), str(Path.home() / ".local" / "share" / "fonts"),
        str(Path.home() / ".cache" / "ezdxf"), str(Path.home() / ".config" / "ezdxf"),
    }
    try:
        pastas.update(site.getsitepackages())
    except AttributeError:
        pass
    # base_prefix pode ser /usr (python do sistema): permite só a biblioteca, não /usr inteiro
    pastas.discard("/usr")
    pastas.discard("/")
    return sorted(p for p in pastas if p)


def _limites(cpu_s: int, fsize: int = LIMITE_ARQUIVO):
    # RLIMIT_NPROC de propósito NÃO é aplicado: é por uid REAL e o filho roda com o mesmo uid do
    # servidor (o limite derrubaria o próprio serviço). Contra fork: seccomp (clone sem CLONE_THREAD,
    # fork, vfork negados) e o namespace de PIDs do bwrap.
    def aplicar() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (LIMITE_MEMORIA, LIMITE_MEMORIA))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        os.nice(5)

    return aplicar


def _abrir_seccomp() -> int | None:
    """fd (memfd, herdável) com o filtro seccomp para o `bwrap --seccomp`; None sem bwrap/libseccomp."""
    if not BWRAP or not SECCOMP_ATIVO:
        return None
    filtro = _montar_filtro_seccomp()
    if filtro is None:
        return None
    fd = os.memfd_create("cad-ia-seccomp", 0)
    os.write(fd, filtro)
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _lista_de_imports(plano: bool) -> list[str]:
    return sorted(IMPORTS_PLANO if plano else IMPORTS_PERMITIDOS)


def executar_script(origem_dxf: Path, codigo: str, destino_dxf: Path | None, timeout: float = 60) -> ResultadoScript:
    """Roda `codigo` sobre uma cópia de `origem_dxf` num subprocesso isolado e grava em `destino_dxf`.

    Com `destino_dxf=None` não grava nada (consulta). Nunca levanta exceção por causa do código:
    erros (inclusive recusa do AST, timeout e estouro de memória) voltam em `ResultadoScript.erro`.
    """
    try:
        verificar_codigo(codigo)
    except CodigoRecusado as e:
        return ResultadoScript(ok=False, erro=str(e))
    indisponivel = _exige_isolamento()
    if indisponivel:
        return ResultadoScript(ok=False, erro=indisponivel)
    origem = Path(origem_dxf).resolve()
    if not origem.is_file():
        return ResultadoScript(ok=False, erro=f"desenho de origem não encontrado: {origem.name}")
    destino = Path(destino_dxf).resolve() if destino_dxf else None
    if destino is not None:
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.unlink(missing_ok=True)

    with _VAGAS, tempfile.TemporaryDirectory(prefix="cad-ia-script-") as tmp:
        # com isolamento, o filho grava no próprio tmp e o pai move para o destino depois
        destino_filho = (Path(tmp) / "saida.dxf") if (destino is not None and BWRAP) else destino
        arq_codigo = Path(tmp) / "codigo.py"
        arq_codigo.write_text(codigo, encoding="utf-8")
        arq_resultado = Path(tmp) / "resultado.json"
        parametros = {
            "origem": str(origem),
            "destino": str(destino_filho) if destino_filho else None,
            "codigo": str(arq_codigo),
            "resultado": str(arq_resultado),
            "tmp": tmp,
            "leitura": _pastas_de_leitura(),
            "imports": _lista_de_imports(False),
            "builtins_restritos": BUILTINS_RESTRITOS,
        }
        ambiente = {
            "PATH": "/usr/bin:/bin",
            "HOME": tmp if BWRAP else str(Path.home()),  # o ezdxf procura config/fontes na home
            "LANG": "C.UTF-8",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONHASHSEED": "0",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        }
        t0 = time.monotonic()
        fd_seccomp = None
        try:
            comando = [sys.executable, "-I", str(EXECUTOR), json.dumps(parametros)]
            if BWRAP:
                fd_seccomp = _abrir_seccomp()
                comando = _comando_isolado(tmp, origem, fd_seccomp=fd_seccomp) + ["--"] + comando
            # stdout/stderr vão para arquivo (nunca para pipe lido na memória do servidor); só o final do
            # stderr é lido depois
            with open(Path(tmp) / "erro.txt", "wb") as arq_erro:
                proc = subprocess.Popen(
                    comando,
                    cwd=tmp,
                    env=ambiente,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=arq_erro,
                    start_new_session=True,
                    preexec_fn=_limites(int(timeout) + 5),  # noqa: PLW1509 - só setrlimit/nice
                    pass_fds=(fd_seccomp,) if fd_seccomp is not None else (),
                )
        except OSError as e:
            log.warning("não consegui iniciar o sandbox: %s", e)
            return ResultadoScript(ok=False, erro="não consegui iniciar o sandbox")
        finally:
            if fd_seccomp is not None:
                os.close(fd_seccomp)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _matar(proc)
            return ResultadoScript(
                ok=False, erro=f"tempo limite de {timeout:.0f} s esgotado (laço infinito ou desenho grande demais?)",
                tempos={"total": round(time.monotonic() - t0, 2)},
            )
        finally:
            _matar(proc)

        dados: dict[str, Any] | None = None
        if arq_resultado.is_file() and arq_resultado.stat().st_size <= 4 * 1024 * 1024:
            try:
                dados = json.loads(arq_resultado.read_text(encoding="utf-8"))
            except ValueError:
                dados = None
            if not isinstance(dados, dict):
                dados = None
        if dados is None:
            return ResultadoScript(ok=False, erro=_motivo_da_queda(proc.returncode, _cauda(Path(tmp) / "erro.txt")))
        if destino is not None and destino_filho != destino and destino_filho.is_file() and dados.get("ok"):
            shutil.move(str(destino_filho), str(destino))
        tempos = dados.get("tempos") or {}
        tempos["processo"] = round(time.monotonic() - t0, 2)
        ok = bool(dados.get("ok")) and (destino is None or destino.is_file())
        erro = dados.get("erro")
        erro = None if erro is None else str(erro)[:4000]
        if dados.get("ok") and not ok:
            erro = "o script terminou, mas o desenho resultante não foi gravado"
        tempos.update({f"mem_{k.lower()}_mb": v for k, v in (dados.get("memoria_mb") or {}).items()})
        return ResultadoScript(ok=ok, saida=str(dados.get("saida") or "")[:8000], erro=erro, diferenca=dados.get("diferenca"), tempos=tempos)


EXECUTOR_PLANO = Path(__file__).with_name("_executor_plano.py")


@dataclass
class ResultadoPlano:
    ok: bool
    saida: str = ""  # print() do programa
    erro: str | None = None
    pergunta: str | None = None  # cad.perguntar(...)
    chamadas: int = 0
    segundos: float = 0.0
    # True: uma chamada a `atender` passou do prazo e foi ABANDONADA (a thread dela não pode ser morta e
    # pode ainda mexer no rascunho): quem chamou deve descartar/restaurar o estado e não aplicar nada
    abandonado: bool = False
    # True: o isolamento (bwrap) não existe; é falha do servidor, não do programa (o orquestrador deve
    # escalar para o agente sem script em vez de pedir correção ao modelo)
    indisponivel: bool = False


def _ler_linha(proc: subprocess.Popen, buf: bytearray, limite_s: float, cancelar=None) -> bytes | None:
    """Próxima linha do stdout do filho; None se passou `limite_s` sem receber uma ou se o filho fechou."""
    import select

    fim = time.monotonic() + limite_s
    fd = proc.stdout.fileno()  # type: ignore[union-attr]
    while True:
        i = buf.find(b"\n")
        if i >= 0:
            linha = bytes(buf[:i])
            del buf[: i + 1]
            return linha
        if len(buf) > MAX_LINHA_PLANO:
            raise ValueError("mensagem grande demais do programa")
        if cancelar is not None and cancelar.is_set():
            raise ValueError("cancelado")
        restante = fim - time.monotonic()
        if restante <= 0:
            return None
        pronto, _, _ = select.select([fd], [], [], min(restante, 1.0))
        if not pronto:
            if proc.poll() is not None and not select.select([fd], [], [], 0)[0]:
                return b""
            continue
        dados = os.read(fd, 65536)
        if not dados:
            return b""
        buf.extend(dados)


def _escrever_no_filho(proc: subprocess.Popen, dados: bytes, limite_s: float) -> bool:
    """Escreve no stdin do filho sem poder travar: se ele não lê dentro de `limite_s`, desiste."""
    import select

    fd = proc.stdin.fileno()  # type: ignore[union-attr]
    os.set_blocking(fd, False)
    fim = time.monotonic() + limite_s
    visao = memoryview(dados)
    while visao:
        restante = fim - time.monotonic()
        if restante <= 0:
            return False
        _, pronto, _ = select.select([], [fd], [], min(restante, 1.0))
        if not pronto:
            continue
        try:
            n = os.write(fd, visao[:65536])
        except BlockingIOError:
            continue
        except (BrokenPipeError, OSError):
            return False
        visao = visao[n:]
    return True


def _chamar_com_prazo(atender, msg: dict, limite_s: float, cancelar=None) -> tuple[str, Any]:
    """Roda `atender(msg)` numa thread daemon e espera no máximo `limite_s`.

    Devolve ("ok", resposta) | ("prazo", None) | ("cancelado", None). Uma thread presa NÃO pode ser
    morta: ela fica órfã (daemon) e termina sozinha; o chamador marca o resultado como abandonado."""
    caixa: dict[str, Any] = {}
    pronto = threading.Event()
    contexto = contextvars.copy_context()

    def alvo() -> None:
        try:
            caixa["resp"] = contexto.run(atender, msg)
        except Exception as e:  # noqa: BLE001 - o servidor nunca cai por causa do programa
            log.warning("falha interna ao atender chamada do plano: %s: %s", type(e).__name__, e)
            caixa["resp"] = {"ok": False, "erro": f"falha interna: {type(e).__name__}"}
        finally:
            pronto.set()

    threading.Thread(target=alvo, name="cad-ia-atender-plano", daemon=True).start()
    fim = time.monotonic() + limite_s
    while not pronto.wait(0.2):
        if cancelar is not None and cancelar.is_set():
            return "cancelado", None
        if time.monotonic() >= fim:
            return "prazo", None
    return "ok", caixa.get("resp")


def _texto_limitado(valor: Any, limite: int = MAX_TEXTO) -> str | None:
    if valor is None:
        return None
    texto = valor if isinstance(valor, str) else str(valor)
    return texto if len(texto) <= limite else texto[:limite] + "…"


def executar_plano(codigo: str, atender, funcoes: dict[str, list[str]], timeout: float = 60, max_chamadas: int = 400,
                   prazo_total: float = 300, cancelar=None) -> ResultadoPlano:
    """Roda o programa do MODO PLANO num subprocesso isolado (mesmas camadas do `executar_script`: AST,
    bwrap + seccomp, rlimits e gancho de auditoria) que NÃO tem o desenho: o objeto `cad` só serializa chamadas.

    `atender(msg) -> dict` roda aqui, no processo do servidor (numa thread daemon, com prazo), e responde cada
    chamada ({"ok": True, "v"|"conj": ...} ou {"ok": False, "erro": "..."}). O código nunca toca o
    processo do servidor: o único canal é uma linha JSON por chamada, que `atender` valida.
    `timeout` vale para o silêncio do filho; `prazo_total` vale para o relógio inteiro, INCLUINDO o tempo
    gasto em `atender` (se uma chamada o estoura, o filho é morto e o resultado volta com `abandonado=True`).

    A linha final ({"fim": true, ...}) só é aceita com o segredo aleatório desta execução, entregue ao
    filho por stdin (não por env/argv) e guardado fora do alcance do programa."""
    token = _MODO_PLANO.set(True)
    try:
        verificar_codigo(codigo)
    except CodigoRecusado as e:
        return ResultadoPlano(ok=False, erro=str(e))
    finally:
        _MODO_PLANO.reset(token)
    indisponivel = _exige_isolamento()
    if indisponivel:
        return ResultadoPlano(ok=False, erro=indisponivel, indisponivel=True)
    t0 = time.monotonic()
    segredo = secrets.token_hex(24)
    with _VAGAS, tempfile.TemporaryDirectory(prefix="cad-ia-plano-") as tmp:
        arq_codigo = Path(tmp) / "codigo.py"
        arq_codigo.write_text(codigo, encoding="utf-8")
        parametros = {
            "codigo": str(arq_codigo), "tmp": tmp, "leitura": _pastas_de_leitura(),
            "funcoes": funcoes, "max_chamadas": max_chamadas,
            "imports": _lista_de_imports(True), "builtins_restritos": BUILTINS_RESTRITOS,
        }
        ambiente = {
            "PATH": "/usr/bin:/bin", "HOME": tmp, "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8",
            "PYTHONHASHSEED": "0", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
        }
        comando = [sys.executable, "-I", str(EXECUTOR_PLANO), json.dumps(parametros)]
        fd_seccomp = None
        arq_erro_p = Path(tmp) / "erro.txt"
        try:
            if BWRAP:
                fd_seccomp = _abrir_seccomp()
                # tmp do filho = tmpfs pequeno (disco); o código entra somente leitura por cima
                comando = _comando_isolado(
                    tmp, None, tmpfs=TMPFS_PLANO, arquivos={str(arq_codigo): str(arq_codigo)}, fd_seccomp=fd_seccomp,
                ) + ["--"] + comando
            with open(arq_erro_p, "wb") as arq_erro:
                proc = subprocess.Popen(
                    comando, cwd=tmp, env=ambiente, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=arq_erro,
                    start_new_session=True, preexec_fn=_limites(int(timeout * 4) + 10, FSIZE_PLANO),  # noqa: PLW1509
                    pass_fds=(fd_seccomp,) if fd_seccomp is not None else (),
                )
        except OSError as e:
            log.warning("não consegui iniciar o sandbox do plano: %s", e)
            return ResultadoPlano(ok=False, erro="não consegui iniciar o sandbox")
        finally:
            if fd_seccomp is not None:
                os.close(fd_seccomp)
        buf = bytearray()
        chamadas = 0
        recebidos = 0
        try:
            # 1ª linha do stdin do filho: o segredo (ele o guarda em closure e fecha o canal ao programa)
            if not _escrever_no_filho(proc, (segredo + "\n").encode(), 10):
                return ResultadoPlano(ok=False, erro="o programa encerrou o canal")
            while True:
                restante = prazo_total - (time.monotonic() - t0)
                if restante <= 0:
                    return ResultadoPlano(ok=False, erro=f"tempo total de {prazo_total:.0f} s esgotado", chamadas=chamadas)
                try:
                    linha = _ler_linha(proc, buf, min(timeout, restante), cancelar)
                except ValueError as e:
                    return ResultadoPlano(ok=False, erro=str(e), chamadas=chamadas)
                if linha is None:
                    if prazo_total - (time.monotonic() - t0) <= 0:
                        return ResultadoPlano(ok=False, erro=f"tempo total de {prazo_total:.0f} s esgotado", chamadas=chamadas)
                    return ResultadoPlano(
                        ok=False, chamadas=chamadas,
                        erro=f"tempo limite de {timeout:.0f} s esgotado (laço infinito?)",
                    )
                if linha == b"":
                    detalhe = _motivo_da_queda(proc.poll(), _cauda(arq_erro_p))
                    return ResultadoPlano(ok=False, erro=detalhe, chamadas=chamadas)
                recebidos += len(linha) + 1
                if recebidos > MAX_BYTES_PLANO:
                    return ResultadoPlano(ok=False, erro="o programa enviou dados demais ao servidor", chamadas=chamadas)
                try:
                    msg = json.loads(linha)
                except ValueError:
                    return ResultadoPlano(ok=False, erro="mensagem inválida do programa", chamadas=chamadas)
                if not isinstance(msg, dict):
                    return ResultadoPlano(ok=False, erro="mensagem inválida do programa", chamadas=chamadas)
                if "fim" in msg:
                    if not (isinstance(msg.get("k"), str) and hmac.compare_digest(msg["k"].encode(), segredo.encode())):
                        log.warning("plano: mensagem de encerramento sem o segredo da execução (descartada)")
                        return ResultadoPlano(ok=False, erro="mensagem de encerramento inválida do programa", chamadas=chamadas)
                    erro = _texto_limitado(msg.get("erro"))
                    return ResultadoPlano(
                        ok=not erro, saida=_texto_limitado(msg.get("saida")) or "", erro=erro,
                        pergunta=_texto_limitado(msg.get("pergunta")), chamadas=chamadas,
                        segundos=round(time.monotonic() - t0, 2),
                    )
                chamadas += 1
                restante = prazo_total - (time.monotonic() - t0)
                estado, resp = _chamar_com_prazo(atender, msg, max(restante, 0.0), cancelar)
                if estado == "cancelado":
                    return ResultadoPlano(ok=False, erro="cancelado", chamadas=chamadas, abandonado=True)
                if estado == "prazo":
                    log.warning("plano: chamada %r passou do prazo total (%.0f s): abandonada", msg.get("m"), prazo_total)
                    return ResultadoPlano(
                        ok=False, chamadas=chamadas, abandonado=True,
                        erro=f"tempo total de {prazo_total:.0f} s esgotado (uma operação demorou demais)",
                    )
                if not isinstance(resp, dict):
                    resp = {"ok": False, "erro": "falha interna: resposta inválida"}
                dados = (json.dumps(resp, ensure_ascii=False, default=str) + "\n").encode()
                if not _escrever_no_filho(proc, dados, min(timeout, max(prazo_total - (time.monotonic() - t0), 1.0))):
                    return ResultadoPlano(ok=False, erro="o programa encerrou o canal", chamadas=chamadas)
        finally:
            _matar(proc)


def _matar(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait(timeout=10)


def _cauda(arquivo: Path, limite: int = MAX_ERRO_TXT) -> bytes:
    """Só o final (até `limite` bytes) do stderr do filho: o arquivo pode ser grande."""
    try:
        with open(arquivo, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - limite))
            return f.read(limite)
    except OSError:
        return b""


def _motivo_da_queda(codigo: int | None, stderr: bytes) -> str:
    """Mensagem genérica para o usuário/modelo; o detalhe (stderr) só vai para o log."""
    cauda = (stderr or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
    detalhe = " | ".join(cauda)[:500]
    if detalhe or codigo:
        log.warning("sandbox terminou sem resultado (código %s): %s", codigo, detalhe or "sem detalhes")
    if codigo is not None and codigo < 0:
        sinal = -codigo
        if sinal == signal.SIGXCPU:
            return "limite de CPU do sandbox esgotado"
        if sinal == signal.SIGKILL:
            return "o sandbox foi encerrado (memória ou tempo esgotado)"
        return f"o sandbox caiu com o sinal {sinal}"
    if "MemoryError" in detalhe:
        return f"memória do sandbox esgotada (limite {LIMITE_MEMORIA // (1024 * 1024)} MB)"
    return f"o sandbox terminou sem resultado (código {codigo})"
