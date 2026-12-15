"""Processo filho do MODO PLANO: roda o programa curto que o modelo escreveu contra o objeto `cad`.

NÃO importa cad_ia (roda com `python -I`, fora do pacote) e NÃO abre o desenho: o programa não tem
acesso a documento, arquivo nem rede. Tudo o que ele faz com o desenho passa por um canal estreito:
o objeto `cad` só serializa a chamada (nome + argumentos em JSON, uma linha no stdout) e espera a
resposta do servidor (uma linha no stdin). Quem executa de verdade (as ferramentas do registro,
que acrescentam operações normais ao rascunho) é o servidor, que valida nome e argumentos.

Uso: python -I _executor_plano.py '<json de parâmetros>'
Parâmetros: codigo (arquivo), tmp, leitura (prefixos de leitura), funcoes ({nome: [parâmetros]}),
max_chamadas.
O `print()` do programa vira nota (stdout do programa é capturado e NÃO é o canal).
"""

from __future__ import annotations

import json
import math

# ATENÇÃO (segurança): o que o programa do modelo recebe (`cad`, conjuntos, itens, exceções) é criado por
# `_api`, recompilada em `main` com globais próprios (só `__builtins__` enxuto), e NÃO pelas funções
# deste módulo: o `__globals__` do que o programa alcança nunca é este dicionário (que tem acesso a
# os/sys/executor-base por `main`). O canal com o servidor e o segredo ficam em closures/locais de `main`.

NOME_CODIGO = "<plano>"
LIMITE_TEXTO = 2000  # saida/erro/pergunta enviados ao servidor
IMPORTS_PLANO = ("math", "re", "itertools", "collections", "statistics")

# lista branca de builtins do programa do plano (sem getattr/setattr/hasattr/delattr/type/vars/dir/
# globals/locals/__import__ livre/open/eval/exec/compile/object/super/classmethod/staticmethod/
# property/memoryview/breakpoint/input)
BUILTINS_PLANO = (
    "len", "range", "enumerate", "zip", "sorted", "min", "max", "sum", "abs", "round", "int", "float", "str",
    "bool", "list", "dict", "set", "tuple", "frozenset", "print", "isinstance", "any", "all", "map", "filter",
    "reversed", "repr", "format", "chr", "ord", "divmod", "pow", "iter", "next", "slice", "callable", "bin",
    "hex", "oct", "ascii", "NotImplemented", "Ellipsis",
    "Exception", "ArithmeticError", "LookupError", "ValueError", "KeyError", "IndexError", "TypeError",
    "ZeroDivisionError", "OverflowError", "RuntimeError", "AssertionError", "StopIteration", "NotImplementedError",
    "UnicodeError", "NameError", "AttributeError",
)
# o que o corpo de `_api` usa além da lista do programa (class/herança de exceção; nomes do `cad`)
BUILTINS_API = BUILTINS_PLANO + ("BaseException", "__build_class__")
NOMES_RE = (
    "compile", "search", "match", "fullmatch", "sub", "subn", "findall", "finditer", "split", "escape", "error",
    "IGNORECASE", "I", "MULTILINE", "M", "DOTALL", "S", "VERBOSE", "X", "UNICODE", "U", "ASCII", "A",
)


def _api(entrada, saida, estado, json, math):
    """Fábrica das classes entregues ao programa do modelo (`cad`, `Conjunto`, `Item`, `ErroCad`).

    SEGURANÇA: este corpo NÃO roda com os globais deste módulo. `main` o recompila com
    `types.FunctionType(_api.__code__, {"__builtins__": <lista branca>})`: o `__globals__` de toda função
    criada aqui é esse dicionário (só com os builtins enxutos), e o canal (`entrada`/`saida`, descritores
    altos e não herdáveis), o contador e o `json` vivem em closures. Assim nada entregue ao programa leva
    a os, sys, ao executor-base nem ao segredo da execução. Não use nomes globais do módulo aqui dentro."""
    LIMITE_ITENS = 500  # iterar um conjunto maior que isto é erro (filtre antes ou use operação em lote)

    class ErroCad(Exception):
        """Erro devolvido pelo servidor a uma chamada `cad.*` (mensagem em português)."""


    class _Encerrar(BaseException):
        """`cad.perguntar(...)` encerra o programa (não é capturável por `except Exception`)."""


    def _codificar(v):
        if isinstance(v, Conjunto):
            return {"$c": v.nome}
        if isinstance(v, Item):
            return {"$i": v.handle}
        if isinstance(v, (list, tuple, set, frozenset)) or v.__class__.__name__ in ("generator", "map", "filter", "zip", "reversed", "enumerate"):
            return [_codificar(x) for x in v]  # gerador/map/filter: o modelo escreve cad.conjunto(i for i in s if ...)
        if isinstance(v, dict):
            return {str(k): _codificar(x) for k, x in v.items()}
        if v is None or isinstance(v, (bool, int, float, str)):
            if isinstance(v, float) and not math.isfinite(v):
                raise ErroCad("número inválido (infinito ou NaN)")
            return v
        raise ErroCad(f"argumento de tipo não permitido: {v.__class__.__name__}")


    def _rpc(nome: str, args: tuple, kwargs: dict):
        estado["chamadas"] += 1
        if estado["chamadas"] > estado["max"]:
            raise ErroCad(f"mais de {estado['max']} chamadas cad.* no programa; use operações em lote (conjuntos)")
        msg = {"m": nome, "a": _codificar(list(args)), "k": _codificar(dict(kwargs))}
        saida.write(json.dumps(msg, ensure_ascii=False) + "\n")
        saida.flush()
        linha = entrada.readline()
        if not linha:
            raise ErroCad("o servidor encerrou o canal")
        resp = json.loads(linha)
        if not resp.get("ok"):
            raise ErroCad(resp.get("erro") or "erro desconhecido")
        if "conj" in resp:
            return Conjunto(resp["conj"])
        return resp.get("v")


    class Item:
        """Entidade leve: handle, tipo, camada, bloco, atributos, texto, ponto, caixa."""

        def __init__(self, d: dict) -> None:
            self.handle = d.get("handle")
            self.tipo = d.get("tipo")
            self.camada = d.get("camada") or ""
            self.bloco = d.get("bloco") or ""  # texto vazio (não None): `"X" in item.bloco` não quebra em item sem bloco
            self.atributos = d.get("atributos") or {}
            self.texto = d.get("texto") or ""  # idem: item sem texto (bloco) tem "" e não None
            self.cor = d.get("cor")  # ACI efetiva (ByLayer = a da camada); None = sem cor
            self.ponto = tuple(d["ponto"]) if d.get("ponto") else None
            self.caixa = tuple(d["caixa"]) if d.get("caixa") else None

        def __repr__(self) -> str:
            partes = [str(self.tipo), str(self.camada)]
            if self.bloco:
                partes.append(f"bloco={self.bloco}")
            if self.atributos:
                partes.append(str(self.atributos))
            if self.texto:
                partes.append(repr(self.texto[:40]))
            return "<Item " + " ".join(partes) + ">"


    class Conjunto:
        """Conjunto de entidades que mora no servidor (nome S1, G12...). Só o nome e o total vêm para cá."""

        def __init__(self, d: dict) -> None:
            self.nome = d["nome"]
            self.total = int(d.get("total", 0))
            self._txt = d.get("txt") or f"{self.nome}: {self.total} entidade(s)"
            self.caixa = d.get("caixa")  # [x0, y0, x1, y1] (zonas/referências do mapa)

        def __len__(self) -> int:
            return self.total

        def __bool__(self) -> bool:
            return self.total > 0

        def resumo(self) -> str:
            return self._txt

        def __repr__(self) -> str:
            return f"<Conjunto {self._txt}>"

        def itens(self, limite: int = LIMITE_ITENS) -> list:
            if self.total > min(limite, LIMITE_ITENS):
                raise ErroCad(
                    f"{self.nome} tem {self.total} itens; filtre antes (.tipo/.camada/.bloco/.texto) "
                    "ou use as operações em lote (cad.apagar(s), cad.mover(s, ...))"
                )
            if not self.total:
                return []
            return [Item(d) for d in _rpc("_itens", (self,), {})]

        def __iter__(self):
            return iter(self.itens())

        def __getitem__(self, i):
            return self.itens()[i]

        def _combinar(self, **k) -> "Conjunto":
            return _rpc("_combinar", (self,), k)

        def __or__(self, o):
            return self._combinar(uniao=[_como_conjunto(o)])

        def __and__(self, o):
            return self._combinar(intersecao=[_como_conjunto(o)])

        __add__ = __or__

        def __sub__(self, o):
            return self._combinar(menos=[_como_conjunto(o)])

        def tipo(self, *tipos: str) -> "Conjunto":
            return self._combinar(tipos=list(tipos))

        def camada(self, *camadas: str) -> "Conjunto":
            return self._combinar(camadas=list(camadas))

        def bloco(self, nome: str) -> "Conjunto":
            return self._combinar(bloco=nome)

        def texto(self, padrao: str) -> "Conjunto":
            return self._combinar(texto=padrao)

        def atributo(self, tag: str, valor: str) -> "Conjunto":
            return self._combinar(atributo=[tag, valor])

        def circuito(self, numero) -> "Conjunto":
            return self._combinar(circuito=str(numero))

        def cor(self, *cores) -> "Conjunto":
            return self._combinar(cor=list(cores))

        def sem_tipo(self, *tipos: str) -> "Conjunto":
            return self._combinar(excluir_tipos=list(tipos))

        def sem_camada(self, *camadas: str) -> "Conjunto":
            return self._combinar(excluir_camadas=list(camadas))


    def _como_conjunto(o) -> Conjunto:
        if isinstance(o, Conjunto):
            return o
        if isinstance(o, str):
            return _rpc("sel", (o,), {})
        if isinstance(o, (Item, list, tuple)):
            return _rpc("conjunto", (o,), {})
        raise ErroCad(f"esperava um conjunto, recebi {o.__class__.__name__}")


    class Cad:
        """O objeto `cad` do programa: cada função listada em `funcoes` vira uma chamada ao servidor."""

        def __getattr__(self, nome: str):
            if nome.startswith("_"):
                raise AttributeError(nome)
            raise ErroCad(f"cad.{nome} não existe; use as funções da lista da API")

        def perguntar(self, texto: str) -> None:
            """Encerra o programa com uma pergunta ao engenheiro (nada é proposto)."""
            estado["pergunta"] = str(texto)
            raise _Encerrar()


    def _fazer_metodo(nome):
        def metodo(self, *a, **k):
            return _rpc(nome, a, k)

        metodo.__name__ = nome
        return metodo

    return Cad, _fazer_metodo, ErroCad, _Encerrar


def _preparar():
    """Imports do executor (locais: não ficam no `__globals__` das funções do programa)."""
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _executor as base

    return os, sys, base


def _canal(os, sys):
    """Move stdin/stdout (o canal com o servidor) para descritores altos e não herdáveis, aponta 0 e 1
    para /dev/null e devolve (entrada, saida) como arquivos de texto."""
    import fcntl

    fd_in = fcntl.fcntl(0, fcntl.F_DUPFD_CLOEXEC, 100)
    fd_out = fcntl.fcntl(1, fcntl.F_DUPFD_CLOEXEC, 100)
    nulo = os.open("/dev/null", os.O_RDWR)
    os.dup2(nulo, 0)
    os.dup2(nulo, 1)
    os.close(nulo)
    entrada = os.fdopen(fd_in, "r", encoding="utf-8", newline="\n")
    saida = os.fdopen(fd_out, "w", encoding="utf-8", newline="\n")
    return entrada, saida


def main() -> int:
    import contextlib
    import types

    os, sys, base = _preparar()
    p = json.loads(sys.argv[1])
    entrada, saida_canal = _canal(os, sys)
    # 1ª linha: o segredo desta execução. Fica só neste local; o programa não o alcança.
    segredo = entrada.readline().strip()
    estado = {"pergunta": None, "chamadas": 0, "max": int(p.get("max_chamadas") or 400)}
    resultado: dict = {"fim": True, "k": segredo, "saida": "", "erro": None, "pergunta": None}
    with open(p["codigo"], encoding="utf-8") as f:
        codigo = f.read()
    import builtins
    import linecache
    import re

    # globais do código entregue ao programa: só os builtins enxutos (nada de os/sys/segredo/canal)
    globais_api = {"__builtins__": {n: getattr(builtins, n) for n in BUILTINS_API if hasattr(builtins, n)},
                   "__name__": "plano_api"}
    Cad, fazer_metodo, ErroCad, Encerrar = types.FunctionType(_api.__code__, globais_api)(
        entrada, saida_canal, estado, json, math,
    )
    for nome in p["funcoes"]:
        if nome != "perguntar":
            setattr(Cad, nome, fazer_metodo(nome))
    cad = Cad()
    linecache.cache[NOME_CODIGO] = (len(codigo), None, codigo.splitlines(True), NOME_CODIGO)
    # `math`/`re` entregues como espaço de nomes só com o que o programa usa (o módulo `re` alcança
    # enum/functools/sys por atributo)
    ns_re = types.SimpleNamespace(**{n: getattr(re, n) for n in NOMES_RE})
    ns_math = types.SimpleNamespace(**{n: getattr(math, n) for n in dir(math) if not n.startswith("_")})
    imports = [n for n in (p.get("imports") or IMPORTS_PLANO) if n in IMPORTS_PLANO]
    if p.get("builtins_restritos", True):
        embutidos = base.construir_builtins(imports, (), BUILTINS_PLANO)
        permitido_import = embutidos["__import__"]

        def importar(nome, globais=None, locais=None, fromlist=(), level=0):
            if level == 0 and nome == "math":
                return ns_math
            if level == 0 and nome == "re":
                return ns_re
            return permitido_import(nome, globais, locais, fromlist, level)

        embutidos["__import__"] = importar
        ambiente = {"__builtins__": embutidos, "__name__": "__plano__", "cad": cad, "math": ns_math, "re": ns_re}
    else:  # só diagnóstico: o gancho de auditoria sozinho
        ambiente = {"__name__": "__plano__", "cad": cad, "math": math, "re": re}
    saida = base.SaidaLimitada()
    base.travar_modulos(imports)
    base._instalar_gancho(p["tmp"], None, p.get("leitura") or [])
    try:
        compilado = compile(codigo, NOME_CODIGO, "exec")
        with contextlib.redirect_stdout(saida):
            exec(compilado, ambiente)  # noqa: S102 - é o propósito do sandbox
    except Encerrar:
        pass
    except BaseException as e:  # noqa: BLE001 - inclui SystemExit do programa
        import traceback

        pilha = traceback.extract_tb(e.__traceback__)
        do_script = [q for q in pilha if q.filename == NOME_CODIGO]
        linhas = "".join(traceback.format_list(do_script[-3:])) if do_script else ""
        resultado["erro"] = (linhas + f"{type(e).__name__}: {e}").strip()[:1500]
    texto = saida.getvalue()
    if saida.descartados:
        texto += f"\n… [+{saida.descartados} caracteres de saída descartados]"
    resultado["saida"] = base._truncar(texto, 1500)[:LIMITE_TEXTO]
    resultado["pergunta"] = estado["pergunta"] if estado["pergunta"] is None else str(estado["pergunta"])[:LIMITE_TEXTO]
    saida_canal.write(json.dumps(resultado, ensure_ascii=False) + "\n")
    saida_canal.flush()
    return 0


if __name__ == "__main__":
    import sys as _sys

    _sys.exit(main())
