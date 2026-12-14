"""Processo filho do sandbox de scripts. NÃO importa cad_ia (roda com `python -I`, fora do pacote).

Uso: python -I _executor.py '<json de parâmetros>'
Parâmetros: origem, destino (ou null), codigo (arquivo), resultado (arquivo json), tmp, leitura (lista
de prefixos de caminho onde é permitido ler).

Passos: abre a origem com ezdxf, tira a assinatura das entidades, instala o gancho de auditoria
(sem rede, sem processos, arquivos só no tmp/destino/bibliotecas), executa o código com stdout
capturado, compara as assinaturas, salva o destino e grava o resultado em json.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import linecache
import math
import os
import random
import sys
import time
import traceback

LIMITE_SAIDA = 4000
LIMITE_BUFFER = 200_000
NOME_CODIGO = "<script>"

_ESCRITA = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

_EVENTOS_PROIBIDOS = frozenset(
    {
        "os.system", "os.fork", "os.forkpty", "os.kill", "os.killpg", "os.posix_spawn",
        "os.spawn", "os.exec", "os.startfile", "os.putenv", "os.unsetenv", "os.chdir",
        "subprocess.Popen", "pty.spawn", "ctypes.dlopen", "ctypes.dlsym", "ctypes.cdata",
        "ctypes.call_function", "ctypes.addressof", "pickle.find_class",
        "socket.__new__", "socket.connect", "socket.bind", "socket.getaddrinfo",
        "socket.gethostbyname", "socket.sendto", "urllib.Request", "webbrowser.open",
        "shutil.copyfile", "shutil.copytree", "shutil.move", "shutil.rmtree",
        "sys.addaudithook", "sys.settrace", "sys.setprofile", "_thread.start_new_thread",
    }
)
_PREFIXOS_PROIBIDOS = ("socket.", "subprocess.", "ctypes.", "os.exec", "os.spawn", "os.posix_spawn", "http.", "ftplib.", "smtplib.", "telnetlib.")
_EVENTOS_CAMINHO = frozenset(
    {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.truncate",
     "os.symlink", "os.link", "os.utime", "os.chflags"}
)
# listar pasta: o import do Python lista as pastas das bibliotecas (FileFinder), então vale a
# mesma regra da leitura
_EVENTOS_LISTAGEM = frozenset({"os.listdir", "os.scandir", "glob.glob"})
_IMPORTS_PROIBIDOS = frozenset(
    {"socket", "_socket", "subprocess", "_posixsubprocess", "ctypes", "_ctypes", "multiprocessing",
     "http", "urllib", "ftplib", "smtplib", "ssl", "_ssl", "telnetlib", "pty", "requests", "httpx",
     "webbrowser"}
)


# Módulos que dão acesso a processo, rede, memória ou sinais. Depois da inicialização eles saem do
# sys.modules e um buscador no começo do sys.meta_path recusa qualquer import deles (o evento de
# auditoria "import" NÃO dispara para importlib.import_module nem para módulo builtin, por isso o gancho
# sozinho não bastava: `importlib.import_module("_posixsubprocess").fork_exec(...)` passava).
MODULOS_NEGADOS = frozenset(
    {
        "_posixsubprocess", "subprocess", "_socket", "socket", "_ctypes", "ctypes", "_posixshmem",
        "_multiprocessing", "multiprocessing", "mmap", "resource", "signal", "importlib", "pty", "tty",
        "termios", "fcntl", "pwd", "grp", "syslog", "ssl", "_ssl", "select", "selectors", "asyncio", "concurrent",
        "http", "urllib", "ftplib", "smtplib", "telnetlib", "webbrowser", "requests", "httpx", "runpy",
        "pkgutil", "zipimport", "code", "codeop", "pdb", "bdb", "pickle", "_pickle", "marshal", "shelve",
        "ensurepip", "venv", "pip", "readline", "_posixsubprocess", "nt", "_winapi",
    }
)
# funções do os/posix sem evento de auditoria (ou que criam processo/nó de arquivo): saem dos módulos
FUNCOES_OS_REMOVIDAS = (
    "mkfifo", "mknod", "setxattr", "removexattr", "getxattr", "listxattr", "posix_spawn", "posix_spawnp",
    "fork", "forkpty", "vfork", "execv", "execve", "execl", "execle", "execlp", "execlpe", "execvp", "execvpe",
    "kill", "killpg", "setsid", "setpgid", "setpgrp", "system", "popen", "spawnl", "spawnle", "spawnlp",
    "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "startfile", "chroot", "setuid", "setgid",
    "seteuid", "setegid", "setreuid", "setregid", "setgroups", "initgroups", "fchdir", "pidfd_open",
    "register_at_fork", "plock", "nice", "sched_setaffinity",
)
# builtins que dão acesso a atributo por nome montado, a código novo ou a arquivos
BUILTINS_REMOVIDOS = frozenset(
    {
        "getattr", "setattr", "hasattr", "delattr", "type", "vars", "dir", "globals", "locals", "open", "eval",
        "exec", "compile", "input", "breakpoint", "memoryview", "help", "exit", "quit", "copyright", "credits",
        "license", "__loader__", "__spec__",
    }
)


def construir_builtins(permitidos: list[str], proibidos_prefixo: tuple[str, ...] = (), lista_branca: tuple[str, ...] | None = None) -> dict:
    """Dicionário de __builtins__ do programa do modelo: com `lista_branca`, só esses nomes; sem ela, os
    builtins comuns menos BUILTINS_REMOVIDOS. `__import__` é o restrito (só `permitidos`)."""
    import builtins

    real = builtins.__import__
    liberados = frozenset(permitidos)
    if lista_branca is None:
        base = {k: v for k, v in vars(builtins).items() if k not in BUILTINS_REMOVIDOS}
    else:
        base = {k: getattr(builtins, k) for k in lista_branca if hasattr(builtins, k)}
        base["__build_class__"] = builtins.__build_class__ if "__build_class__" in lista_branca else None
        if base["__build_class__"] is None:
            del base["__build_class__"]

    def importar(nome, globais=None, locais=None, fromlist=(), level=0):
        raiz = str(nome).split(".")[0]
        if level or raiz not in liberados or any(str(nome) == p or str(nome).startswith(p + ".") for p in proibidos_prefixo):
            raise ImportError(f"import proibido (operação proibida no sandbox): {nome}")
        return real(nome, None, None, fromlist, 0)

    base["__import__"] = importar
    return base


def travar_modulos(preCarregar: list[str]) -> None:
    """Pré-carrega o que o código legítimo precisa e fecha o resto: tira de sys.modules os módulos de
    MODULOS_NEGADOS, remove de os/posix as funções sem auditoria e põe um buscador que recusa (a) os
    módulos negados e (b) qualquer módulo builtin ou extensão C ainda NÃO carregado."""
    import importlib
    import importlib.machinery as maq
    import posix

    for nome in (
        "math", "cmath", "time", "datetime", "unicodedata", "struct", "zlib", "binascii", "array", "itertools",
        "decimal", "json", "random", "heapq", "bisect", "statistics", "fractions", "re", "string", "textwrap",
        "copy", "operator", "functools", "dataclasses", "enum", "collections", "hashlib", "codecs", "locale",
        "traceback", "linecache", "fnmatch", "glob", "_blake2", "_decimal", "_json", "_random", "_heapq",
        "_bisect", "_struct", "_statistics", "_datetime", "encodings.utf_8", "encodings.latin_1", "encodings.ascii",
        "encodings.cp1252", "encodings.cp437", "encodings.idna", "encodings.utf_16", "encodings.utf_32", *preCarregar,
    ):
        try:
            importlib.import_module(nome)
        except ImportError:
            pass
    pathfinder, extensao = maq.PathFinder, maq.ExtensionFileLoader
    builtin = maq.BuiltinImporter

    for nome in [n for n in list(sys.modules) if n.partition(".")[0] in MODULOS_NEGADOS]:
        sys.modules.pop(nome, None)
    for modulo in (os, posix):
        for f in FUNCOES_OS_REMOVIDAS:
            if hasattr(modulo, f):
                try:
                    delattr(modulo, f)
                except (AttributeError, TypeError):
                    pass

    # acesso a atributo por nome montado em tempo de execução devolvendo o OBJETO (driblam o AST):
    # saem dos módulos deste processo (as bibliotecas já importadas guardam sua própria referência)
    for modulo, nomes in (("operator", ("attrgetter", "methodcaller")), ("string", ("Formatter",))):
        mod = sys.modules.get(modulo)
        for n in nomes:
            if mod is not None and hasattr(mod, n):
                delattr(mod, n)

    class Trava:
        @staticmethod
        def find_spec(nome, caminho=None, alvo=None):
            if nome.partition(".")[0] in MODULOS_NEGADOS:
                raise ImportError(f"sandbox: import proibido ({nome})")
            if nome in sys.modules:
                return None
            if builtin.find_spec(nome) is not None:
                raise ImportError(f"sandbox: módulo builtin não carregado antes do código ({nome})")
            spec = pathfinder.find_spec(nome, caminho)
            if spec is not None and isinstance(spec.loader, extensao):
                raise ImportError(f"sandbox: extensão C não carregada antes do código ({nome})")
            return None

    sys.meta_path.insert(0, Trava)


class SaidaLimitada(io.StringIO):
    """stdout do script: guarda no máximo LIMITE_BUFFER caracteres (loop de print não estoura a RAM)."""

    def __init__(self) -> None:
        super().__init__()
        self.descartados = 0

    def write(self, s: str) -> int:  # type: ignore[override]
        livre = LIMITE_BUFFER - self.tell()
        if livre <= 0:
            self.descartados += len(s)
            return len(s)
        if len(s) > livre:
            self.descartados += len(s) - livre
            s = s[:livre]
        return super().write(s)


def _truncar(texto: str, limite: int = LIMITE_SAIDA) -> str:
    if len(texto) <= limite:
        return texto
    cabeca = texto[: limite * 3 // 4]
    cauda = texto[-(limite // 4) :]
    return f"{cabeca}\n… [{len(texto) - len(cabeca) - len(cauda)} caracteres omitidos] …\n{cauda}"


def _instalar_gancho(tmp: str, destino: str | None, leitura: list[str]) -> None:
    tmp = os.path.realpath(tmp)
    destino_real = os.path.realpath(destino) if destino else None
    prefixos_leitura = tuple(os.path.realpath(p) for p in leitura if p) + (tmp,)
    dispositivos = ("/dev/null", "/dev/urandom", "/dev/random", f"/proc/{os.getpid()}/status")

    def _dentro(caminho: str, prefixos: tuple[str, ...]) -> bool:
        return any(caminho == p or caminho.startswith(p.rstrip("/") + "/") for p in prefixos)

    def _caminho(valor) -> str | None:
        if isinstance(valor, int) or valor is None:
            return None
        try:
            return os.path.realpath(os.fsdecode(valor))
        except (TypeError, ValueError):
            return None

    def gancho(evento: str, args: tuple) -> None:
        if evento == "open":
            caminho = _caminho(args[0])
            if caminho is None:
                return
            modo, flags = (args[1] if len(args) > 1 else None), (args[2] if len(args) > 2 else 0)
            escrita = (isinstance(modo, str) and any(c in modo for c in "wax+")) or bool(
                isinstance(flags, int) and flags & _ESCRITA
            )
            if escrita:
                if caminho == destino_real or _dentro(caminho, (tmp,)):
                    return
                raise PermissionError(f"sandbox: escrita proibida fora da pasta temporária: {caminho}")
            if caminho in dispositivos or _dentro(caminho, prefixos_leitura):
                return
            raise PermissionError(f"sandbox: leitura proibida: {caminho}")
        if evento in _EVENTOS_PROIBIDOS or evento.startswith(_PREFIXOS_PROIBIDOS):
            raise PermissionError(f"sandbox: operação proibida ({evento})")
        if evento in _EVENTOS_LISTAGEM:
            caminho = _caminho(args[0] if args else ".")
            if caminho is not None and not _dentro(caminho, prefixos_leitura):
                raise PermissionError(f"sandbox: {evento} proibido fora das pastas permitidas")
            return
        if evento in _EVENTOS_CAMINHO:
            for a in args[:2]:
                caminho = _caminho(a)
                if caminho is not None and not _dentro(caminho, (tmp,)):
                    raise PermissionError(f"sandbox: {evento} proibido fora da pasta temporária")
            return
        if evento == "import":
            nome = str(args[0] or "").split(".")[0]
            if nome in _IMPORTS_PROIBIDOS:
                raise PermissionError(f"sandbox: import proibido ({args[0]})")

    sys.addaudithook(gancho)


def _assinaturas(doc) -> dict[str, tuple[str, str, str]]:
    """handle -> (tipo, hash das tags DXF, camada) das entidades do model space e das pranchas."""
    from ezdxf.lldxf.tagwriter import TagCollector

    resultado: dict[str, tuple[str, str]] = {}
    for layout in doc.layouts:
        for e in layout:
            tc = TagCollector(dxfversion=doc.dxfversion)
            try:
                e.export_dxf(tc)
                bruto = repr([(t.code, t.value) for t in tc.tags]).encode()
            except Exception:  # noqa: BLE001 - entidade que não exporta: compara só os atributos
                bruto = repr(sorted(e.dxfattribs().items(), key=lambda kv: kv[0])).encode()
            resultado[e.dxf.handle] = (e.dxftype(), hashlib.blake2b(bruto, digest_size=12).hexdigest(), e.dxf.get("layer", "0"))
    return resultado


def _contar(itens) -> dict[str, int]:
    contagem: dict[str, int] = {}
    for tipo in itens:
        contagem[tipo] = contagem.get(tipo, 0) + 1
    return dict(sorted(contagem.items(), key=lambda kv: -kv[1]))


def _diferenca(antes: dict, depois: dict, camadas_antes: set, camadas_depois: set, blocos_antes: set, blocos_depois: set) -> dict:
    adicionadas = [depois[h][0] for h in depois.keys() - antes.keys()]
    removidas = [antes[h][0] for h in antes.keys() - depois.keys()]
    modificadas = [depois[h][0] for h in antes.keys() & depois.keys() if antes[h][1] != depois[h][1]]
    return {
        "adicionadas": _contar(adicionadas),
        "removidas": _contar(removidas),
        "modificadas": _contar(modificadas),
        "total": len(adicionadas) + len(removidas) + len(modificadas),
        "camadas_novas": sorted(camadas_depois - camadas_antes),
        # camadas usadas por entidades novas/modificadas que não existem na tabela de camadas
        "camadas_sem_definicao": sorted(
            {depois[h][2] for h in depois if (h not in antes or antes[h][1] != depois[h][1])} - camadas_depois
        ),
        "blocos_novos": sorted(n for n in blocos_depois - blocos_antes if not n.startswith("*")),
    }


def _memoria() -> dict[str, int]:
    """Pico de memória do próprio processo (VmPeak = virtual, que é o que o RLIMIT_AS limita)."""
    picos: dict[str, int] = {}
    try:
        with open(f"/proc/{os.getpid()}/status", encoding="ascii") as f:
            for linha in f:
                if linha.startswith(("VmPeak:", "VmHWM:")):
                    chave, valor = linha.split(":", 1)
                    picos[chave] = int(valor.split()[0]) // 1024
    except (OSError, ValueError):
        pass
    return picos


def main() -> int:
    p = json.loads(sys.argv[1])
    resultado: dict = {"ok": False, "saida": "", "erro": None, "diferenca": None, "tempos": {}}
    t0 = time.monotonic()

    def gravar() -> None:
        with open(p["resultado"], "w", encoding="utf-8") as f:
            json.dump(resultado, f, ensure_ascii=False)

    try:
        import ezdxf
        from ezdxf.math import Vec2, Vec3

        with open(p["codigo"], encoding="utf-8") as f:
            codigo = f.read()
        try:
            doc = ezdxf.readfile(p["origem"])
        except ezdxf.DXFStructureError:
            from ezdxf import recover

            doc, _auditor = recover.readfile(p["origem"])
        msp = doc.modelspace()
        resultado["tempos"]["abrir"] = round(time.monotonic() - t0, 2)
        antes = _assinaturas(doc)
        camadas_antes = {c.dxf.name for c in doc.layers}
        blocos_antes = {b.name for b in doc.blocks}
        # pré-carrega o que a gravação usa, antes de fechar o acesso a arquivos
        import ezdxf.lldxf.tagwriter  # noqa: F401
    except Exception as e:  # noqa: BLE001
        resultado["erro"] = f"falha ao abrir o desenho: {type(e).__name__}: {e}"
        gravar()
        return 0

    def entidades(handles) -> list:
        """Entidades pelos handles (ignora os que não existem)."""
        if isinstance(handles, str):
            handles = [handles]
        achadas = []
        for h in handles:
            e = doc.entitydb.get(str(h).upper())
            if e is not None and e.is_alive:
                achadas.append(e)
        return achadas

    random.seed(0)  # o script roda de novo na prévia e no aceite: precisa dar o mesmo resultado
    linecache.cache[NOME_CODIGO] = (len(codigo), None, codigo.splitlines(True), NOME_CODIGO)
    ambiente = {
        "__name__": "__script__",
        "doc": doc,
        "msp": msp,
        "ezdxf": ezdxf,
        "math": math,
        "Vec2": Vec2,
        "Vec3": Vec3,
        "entidades": entidades,
        "selecao": [],
    }
    saida = SaidaLimitada()
    if p.get("builtins_restritos", True):
        ambiente["__builtins__"] = construir_builtins(
            p.get("imports") or [], ("ezdxf.addons.odafc", "ezdxf.addons.browser", "ezdxf.addons.drawing.qtviewer"),
        )
    travar_modulos(p.get("imports") or [])
    _instalar_gancho(p["tmp"], p.get("destino"), p.get("leitura") or [])
    t1 = time.monotonic()
    try:
        compilado = compile(codigo, NOME_CODIGO, "exec")
        with contextlib.redirect_stdout(saida):
            exec(compilado, ambiente)  # noqa: S102 - é o propósito do sandbox
    except BaseException as e:  # noqa: BLE001 - inclui SystemExit/KeyboardInterrupt do script
        pilha = traceback.extract_tb(e.__traceback__)
        do_script = [q for q in pilha if q.filename == NOME_CODIGO]
        linhas = "".join(traceback.format_list(do_script[-3:])) if do_script else ""
        resultado["erro"] = (linhas + f"{type(e).__name__}: {e}").strip()[:2000]
    resultado["tempos"]["script"] = round(time.monotonic() - t1, 2)
    texto = saida.getvalue()
    if saida.descartados:
        texto += f"\n… [+{saida.descartados} caracteres de saída descartados]"
    resultado["saida"] = _truncar(texto)

    if resultado["erro"] is None:
        try:
            resultado["diferenca"] = _diferenca(
                antes,
                _assinaturas(doc),
                camadas_antes,
                {c.dxf.name for c in doc.layers},
                blocos_antes,
                {b.name for b in doc.blocks},
            )
            if p.get("destino"):
                doc.saveas(p["destino"])
            resultado["ok"] = True
        except Exception as e:  # noqa: BLE001
            resultado["erro"] = f"o script deixou o desenho inválido para gravar: {type(e).__name__}: {e}"[:2000]
    resultado["tempos"]["total"] = round(time.monotonic() - t0, 2)
    resultado["memoria_mb"] = _memoria()
    gravar()
    return 0


if __name__ == "__main__":
    sys.exit(main())
