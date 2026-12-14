"""Interface comum dos provedores de IA.

O orquestrador monta uma `Sessao` (prompt de sistema, mensagem inicial com imagem, ferramentas e
a função que executa ferramentas) e o provedor roda o loop do jeito dele, devolvendo o texto
final para o engenheiro. Ferramentas sempre passam por `sessao.executar_ferramenta`, que conta
as chamadas, emite eventos e nunca levanta exceção.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from cad_ia.ferramentas_cad.registro import Ferramenta
from cad_ia.ia.execucao import ResultadoFerramenta


class ErroProvedor(Exception):
    """Falha do provedor com mensagem para o usuário (em português)."""


@dataclass
class Sessao:
    sistema: str
    texto_inicial: str
    imagem_inicial: bytes | None
    ferramentas: list[Ferramenta]
    executar_ferramenta: Callable[[str, dict], Awaitable[ResultadoFerramenta]]
    emitir: Callable[[str, dict], None]  # (tipo do evento, dados)
    max_iteracoes: int = 40
    extras: dict[str, Any] = field(default_factory=dict)
    # Catálogo do pedido (cad_ia.ia.catalogo.Catalogo): o que o modelo enxerga muda quando ele
    # chama usar_ferramentas. Sem catálogo, `ferramentas` vale a sessão inteira.
    catalogo: Any = None

    def ferramentas_atuais(self) -> list[Ferramenta]:
        """Ferramentas a mandar na PRÓXIMA chamada ao modelo (as carregadas entram no fim)."""
        return self.catalogo.ativas() if self.catalogo is not None else self.ferramentas

    def ferramentas_sob_demanda(self) -> list[Ferramenta]:
        return self.catalogo.inativas() if self.catalogo is not None else []


@dataclass
class Geracao:
    """Resultado de uma geração simples (sem ferramentas) do modo plano: texto + uso da ida."""

    texto: str
    entrada: int = 0
    saida: int = 0
    cache: int = 0
    custo_usd: float | None = None
    pensamento: str = ""  # raciocínio do modelo, se veio separado (só para o evento `pensamento`)


@dataclass
class Disponibilidade:
    disponivel: bool
    detalhe: str


class Provedor(ABC):
    id: str = ""
    nome: str = ""
    # True: o provedor manda a lista de ferramentas a cada chamada e pode trocá-la (local).
    # False: a lista é fixa na sessão (Claude Agent SDK): as sob demanda viram stubs e as
    # definições chegam no resultado de usar_ferramentas.
    ferramentas_dinamicas: bool = True
    # True: implementa `gerar` (modo plano: UMA chamada sem ferramentas). Provedores de teste ficam em False
    # e o orquestrador os atende só pelo modo agente.
    suporta_plano: bool = False

    @abstractmethod
    async def disponibilidade(self) -> Disponibilidade:
        """Rápida e com cache. Nunca trava nem levanta exceção."""

    def tamanho_definicoes(self, sessao: Sessao) -> int:
        """Caracteres das definições de ferramenta que irão ao modelo (medição, `uso.tamanho_inicial`)."""
        from cad_ia.ia.catalogo import tamanho_definicoes

        return tamanho_definicoes(sessao.ferramentas_atuais())

    @abstractmethod
    async def executar(self, sessao: Sessao) -> str:
        """Roda o loop de ferramentas e devolve a resposta final ao engenheiro."""

    async def gerar(self, sistema: str, texto: str, imagem: bytes | None = None, max_tokens: int = 1500, esforco: str | None = None) -> Geracao:
        """Geração simples, sem ferramentas: prompt de sistema + texto (+ imagem) -> texto e uso.
        Usada pelo modo plano. O padrão recusa; quem suporta define `suporta_plano = True` e implementa."""
        raise ErroProvedor(f"o provedor {self.id or '?'} não suporta o modo plano")
