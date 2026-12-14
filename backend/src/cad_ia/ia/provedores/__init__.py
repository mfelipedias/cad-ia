"""Registro dos provedores de IA disponíveis ("claude-rapido", "claude" e "local")."""

from __future__ import annotations

from cad_ia.ia.provedores.base import Disponibilidade, ErroProvedor, Geracao, Provedor, Sessao

_PROVEDORES: dict[str, Provedor] = {}


def provedores() -> dict[str, Provedor]:
    if not _PROVEDORES:
        from cad_ia.ia.provedores.claude import ProvedorClaude, ProvedorClaudeRapido
        from cad_ia.ia.provedores.local import ProvedorLocal

        for p in (ProvedorClaudeRapido(), ProvedorClaude(), ProvedorLocal()):
            _PROVEDORES[p.id] = p
    return _PROVEDORES


__all__ = ["Disponibilidade", "ErroProvedor", "Geracao", "Provedor", "Sessao", "provedores"]
