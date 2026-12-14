"""Quais ferramentas vão para o modelo em cada chamada (economia de tokens).

Toda definição de ferramenta (nome + descrição + JSON Schema) viaja em TODA chamada ao modelo.
Com ~35 ferramentas eram ~25 mil caracteres por chamada, mais do que o contexto da planta. Então:

- Um conjunto NÚCLEO pequeno vai sempre (consultar, selecionar, editar o básico, conferir, script).
- As elétricas entram de saída quando o pedido fala de elétrica (`filtrar_ferramentas`).
- O resto (elétricas fora do assunto, desenho de círculo/arco, listagens, e as ferramentas gerais
  e de organização que o núcleo for criando) fica SOB DEMANDA: a meta-ferramenta
  `usar_ferramentas` lista só os nomes e, quando chamada, as definições passam a ir a partir da
  chamada seguinte (acrescentadas no FIM da lista, para não mexer no começo do prompt).
- Qualquer ferramenta do catálogo pode ser executada, mesmo inativa (o roteiro dos testes e o
  Claude, que enxerga stubs, podem chamar direto); o que muda é só o que o modelo enxerga.

Provedores com lista fixa por sessão (`Provedor.ferramentas_dinamicas = False`, o Claude via
Agent SDK) recebem as definições completas no RESULTADO de `usar_ferramentas`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, Field

from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, Ferramenta

# Ordem importa pouco (o provedor manda na ordem do registro); o que importa é o conjunto.
NUCLEO = (
    "selecionar",
    "objetos_na_area",  # índice: o que a marcação cobre em grupos/folhas (437 car.); descrever_objeto fica sob demanda
    "consultar_regiao",
    "buscar",
    "obter_entidade",
    "pontos_notaveis",
    "ver_regiao",
    "apagar",
    "mover",
    "copiar",
    "girar",
    "aproximar",  # geometria de alto nível (Fase 2): as demais (deslocar, distribuir, medir_distancia,
    "alinhar",  # grudar) ficam sob demanda para o núcleo não crescer mais de ~2,5 mil caracteres
    "alterar_propriedades",
    "alterar_texto",
    "alterar_atributos",
    "inserir_bloco",
    "desenhar_linha",
    "desenhar_polilinha",
    "escrever_texto",
    "ver_rascunho",
    "desfazer_operacao",
    "executar_script",
)

NOME_META = "usar_ferramentas"

# Só o que pede CONTA, ANÁLISE ou numeração ativa as elétricas de saída (as definições delas são
# as maiores). "tomada", "circuito", "interruptor" sozinhos não: mudar o circuito de uma tomada é
# alterar_atributos. As elétricas continuam a um usar_ferramentas de distância.
_ASSUNTO_ELETRICO = re.compile(
    r"carga|disjuntor|\bdr\b|dps|cabo|condutor|fia[çc]|bitola|se[çc][aã]o|queda de tens|tens[aã]o|"
    r"corrente|\bfases?\b|neutro|aterramento|eletroduto|nbr|5410|pot[eê]ncia|kva|\bva\b|\bkw\b|"
    r"quantitativ|lista de material|materia|s[ií]mbolo|classifi|numer|dimension|verifi|balance",
    re.IGNORECASE,
)


def assunto_eletrico(texto: str, ajustada: Any = None) -> bool:
    alvo = texto or ""
    if ajustada is not None:
        alvo += " " + (getattr(ajustada, "descricao", "") or "")
    return bool(_ASSUNTO_ELETRICO.search(alvo))


def filtrar_ferramentas(todas: dict, texto: str, ajustada: Any = None) -> dict:
    """Ferramentas do assunto: as do grupo elétrica (descrições longas) só quando o pedido fala de
    elétrica. Usado para decidir quais elétricas vão ATIVAS de saída."""
    if assunto_eletrico(texto, ajustada):
        return dict(todas)
    return {n: f for n, f in todas.items() if getattr(f, "grupo", "cad") != "eletrica"}


def separar_ferramentas(todas: dict[str, Ferramenta], texto: str, ajustada: Any = None) -> tuple[list[str], list[str]]:
    """(ativas, sob_demanda), na ordem do registro. Ativas = núcleo + elétricas se o assunto é elétrico."""
    eletrico = assunto_eletrico(texto, ajustada)
    ativas, sob_demanda = [], []
    for nome, f in todas.items():
        if nome in NUCLEO or (eletrico and getattr(f, "grupo", "cad") == "eletrica"):
            ativas.append(nome)
        else:
            sob_demanda.append(nome)
    if not any(n in NUCLEO for n in ativas):
        # registro sem nenhuma ferramenta do núcleo (testes com ferramentas falsas): tudo ativo
        return list(todas), []
    return ativas, sob_demanda


class EntradaUsarFerramentas(BaseModel):
    nomes: list[str] | None = Field(None, description="nomes das ferramentas a carregar")
    grupo: str | None = Field(None, description="ou um grupo inteiro (ex.: eletrica)")


class Catalogo:
    """Ferramentas de um pedido: todas as executáveis e as que o modelo enxerga agora."""

    def __init__(
        self,
        todas: dict[str, Ferramenta],
        ativas: Iterable[str],
        definicoes_no_resultado: bool = False,
    ) -> None:
        self.todas = dict(todas)
        self._ativas = [n for n in ativas if n in self.todas]
        self.definicoes_no_resultado = definicoes_no_resultado
        self.meta: Ferramenta | None = None
        if self.sob_demanda():
            self.meta = Ferramenta(
                NOME_META,
                self._descricao_meta(),
                EntradaUsarFerramentas,
                self._usar,
                edita=False,
                grupo="cad",
            )

    # ---------------------------------------------------------------- consulta

    def sob_demanda(self) -> list[str]:
        return [n for n in self.todas if n not in self._ativas]

    def ativas(self) -> list[Ferramenta]:
        """Ativas na ordem em que foram ativadas (núcleo primeiro, carregadas no fim) + a meta."""
        lista = [self.todas[n] for n in self._ativas]
        return lista + ([self.meta] if self.meta is not None else [])

    def inativas(self) -> list[Ferramenta]:
        return [self.todas[n] for n in self.sob_demanda()]

    def obter(self, nome: str) -> Ferramenta | None:
        if self.meta is not None and nome == NOME_META:
            return self.meta
        return self.todas.get(nome)

    def grupos(self) -> dict[str, list[str]]:
        g: dict[str, list[str]] = {}
        for n in self.sob_demanda():
            g.setdefault(getattr(self.todas[n], "grupo", "cad") or "cad", []).append(n)
        return g

    # ---------------------------------------------------------------- meta-ferramenta

    def _descricao_meta(self) -> str:
        if self.definicoes_no_resultado:
            return (
                "Mostra os parâmetros das ferramentas marcadas '(sob demanda)' antes de usá-las. "
                "Grupos: " + ", ".join(sorted(self.grupos())) + "."
            )
        partes = [f"{g}: {', '.join(ns)}" for g, ns in sorted(self.grupos().items())]
        return (
            "Carrega ferramentas extras: logo depois deste resultado elas aparecem na sua lista e "
            "você as chama direto pelo nome, na mesma tarefa (não precisa de script). "
            "Disponíveis — " + "; ".join(partes) + "."
        )

    def _usar(self, ctx: Contexto, entrada: EntradaUsarFerramentas) -> dict:
        pedidos = [n.strip() for n in (entrada.nomes or []) if n and n.strip()]
        if entrada.grupo:
            grupo = entrada.grupo.strip().lower()
            do_grupo = [n for n, f in self.todas.items() if (getattr(f, "grupo", "cad") or "cad").lower() == grupo]
            if not do_grupo:
                raise ErroFerramenta(f"grupo desconhecido: {entrada.grupo} (há {', '.join(sorted(self.grupos()))})")
            pedidos += do_grupo
        if not pedidos:
            raise ErroFerramenta("informe 'nomes' ou 'grupo'")
        carregadas, ja, desconhecidas = [], [], []
        for n in dict.fromkeys(pedidos):
            if n not in self.todas:
                desconhecidas.append(n)
            elif n in self._ativas:
                ja.append(n)
            else:
                self._ativas.append(n)  # no FIM: o começo da lista (e do prompt) não muda
                carregadas.append(n)
        if desconhecidas and not carregadas and not ja:
            raise ErroFerramenta(
                f"ferramenta(s) desconhecida(s): {', '.join(desconhecidas)}; disponíveis: {', '.join(self.sob_demanda())}"
            )
        r: dict[str, Any] = {"carregadas": carregadas}
        if ja:
            r["ja_ativas"] = ja
        if desconhecidas:
            r["desconhecidas"] = desconhecidas
        if self.definicoes_no_resultado:
            from cad_ia.ia.execucao import schema_simples

            r["definicoes"] = {
                n: {"descricao": self.todas[n].descricao, "parametros": schema_simples(self.todas[n])}
                for n in carregadas + ja
            }
        else:
            r["resumo"] = (
                "carregadas: já estão na sua lista de ferramentas; chame-as agora pelo nome"
                if carregadas
                else "já estavam carregadas: chame-as pelo nome"
            )
        return r


class CatalogoConsolidado:
    """Mesma interface do `Catalogo`, mas o modelo enxerga as ferramentas CONSOLIDADAS (`consultar`, `selecao`,
    `editar`, `geometria`, `desenhar`, `eletrica`, `script`, `ver`): não há sob demanda nem `usar_ferramentas`,
    a lista é fixa na sessão (serve ao Claude, que não aceita lista nova no meio) e cabe em ~6 mil caracteres.
    Qualquer nome antigo do registro continua executável (roteiros de teste, clientes do MCP)."""

    definicoes_no_resultado = False
    meta = None

    def __init__(self, todas: dict[str, Ferramenta], eletrico: bool = False) -> None:
        from cad_ia.ia.consolidadas import consolidar

        self.todas = dict(todas)
        self.consolidadas = consolidar(todas)
        # as elétricas (~1 mil caracteres) só vão quando o pedido é de conta/análise/numeração; seguem chamáveis
        self._ativas = [n for n in self.consolidadas if n != "eletrica" or eletrico]

    def ativas(self) -> list[Ferramenta]:
        return [self.consolidadas[n] for n in self._ativas]

    def inativas(self) -> list[Ferramenta]:
        return []

    def sob_demanda(self) -> list[str]:
        return []

    def grupos(self) -> dict[str, list[str]]:
        return {}

    def obter(self, nome: str) -> Ferramenta | None:
        return self.consolidadas.get(nome) or self.todas.get(nome)


def tamanho_definicoes(ferramentas: Iterable[Ferramenta]) -> int:
    """Caracteres das definições no formato OpenAI (para medir o custo fixo por chamada)."""
    from cad_ia.ia.execucao import schema_simples

    return sum(
        len(
            json.dumps(
                {"type": "function", "function": {"name": f.nome, "description": f.descricao, "parameters": schema_simples(f)}},
                ensure_ascii=False,
            )
        )
        for f in ferramentas
    )
