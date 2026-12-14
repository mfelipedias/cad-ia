"""Persistência de pedidos e dos seus eventos, e o canal ao vivo para o SSE.

dados/projetos/<projeto>/pedidos/<pedido>.json           Pedido
dados/projetos/<projeto>/pedidos/<pedido>.eventos.jsonl  {"seq", "tipo", "dados", "em"} por linha
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cad_ia.ia.nucleo import dir_dados, dir_projeto
from cad_ia.modelos import Pedido

log = logging.getLogger("cad_ia.ia")


def agora() -> datetime:
    return datetime.now(timezone.utc)


def _gravar_atomico(caminho: Path, texto: str) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, prefix=".tmp-", suffix=caminho.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(texto)
        os.replace(tmp, caminho)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def caminho_pedido(projeto_id: str, pedido_id: str) -> Path:
    return dir_projeto(projeto_id) / "pedidos" / f"{pedido_id}.json"


def caminho_eventos(projeto_id: str, pedido_id: str) -> Path:
    return dir_projeto(projeto_id) / "pedidos" / f"{pedido_id}.eventos.jsonl"


def salvar_pedido(pedido: Pedido) -> None:
    _gravar_atomico(caminho_pedido(pedido.projeto_id, pedido.id), pedido.model_dump_json(indent=2))


def localizar_pedido(pedido_id: str) -> Pedido | None:
    """Procura o pedido em todos os projetos (a rota /api/pedidos/{id} não traz o projeto)."""
    if not pedido_id.isalnum():
        return None
    raiz = dir_dados() / "projetos"
    if not raiz.is_dir():
        return None
    for arquivo in raiz.glob(f"*/pedidos/{pedido_id}.json"):
        try:
            return Pedido.model_validate_json(arquivo.read_text(encoding="utf-8"))
        except ValueError:
            return None
    return None


def ler_eventos(projeto_id: str, pedido_id: str) -> list[dict[str, Any]]:
    arquivo = caminho_eventos(projeto_id, pedido_id)
    if not arquivo.is_file():
        return []
    eventos = []
    for linha in arquivo.read_text(encoding="utf-8").splitlines():
        try:
            eventos.append(json.loads(linha))
        except ValueError:
            continue
    return eventos


class Canal:
    """Eventos de um pedido: grava em jsonl e entrega aos assinantes ao vivo.

    Só é usado na thread do event loop (as ferramentas rodam em threads, mas os eventos são
    emitidos pelo orquestrador, no loop).
    """

    def __init__(self, projeto_id: str, pedido_id: str) -> None:
        self.projeto_id = projeto_id
        self.pedido_id = pedido_id
        self.arquivo = caminho_eventos(projeto_id, pedido_id)
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        self.seq = len(ler_eventos(projeto_id, pedido_id))
        self.assinantes: list[asyncio.Queue] = []
        self.fechado = False

    def emitir(self, tipo: str, dados: dict[str, Any]) -> dict[str, Any]:
        self.seq += 1
        evento = {"seq": self.seq, "tipo": tipo, "dados": dados, "em": agora().isoformat()}
        try:  # gravar o evento nunca pode derrubar o pedido
            self.arquivo.parent.mkdir(parents=True, exist_ok=True)
            with self.arquivo.open("a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
        except OSError:
            log.exception("falha ao gravar evento do pedido %s", self.pedido_id)
        for fila in list(self.assinantes):
            fila.put_nowait(evento)
        if tipo == "fim":
            self.fechado = True
        return evento

    def assinar(self) -> asyncio.Queue:
        fila: asyncio.Queue = asyncio.Queue()
        self.assinantes.append(fila)
        return fila

    def cancelar_assinatura(self, fila: asyncio.Queue) -> None:
        if fila in self.assinantes:
            self.assinantes.remove(fila)


async def acompanhar(
    projeto_id: str, pedido_id: str, canal: Canal | None, desde: int = 0
) -> AsyncIterator[dict[str, Any]]:
    """Reenvia os eventos gravados (seq > desde) e depois segue ao vivo até o "fim".

    Sem canal ativo (pedido já terminou ou o servidor reiniciou no meio), entrega só o que está
    gravado; se não houver "fim" gravado, encerra com erro + fim sintéticos.
    """
    fila = canal.assinar() if canal and not canal.fechado else None
    try:
        ultimo = desde
        for evento in ler_eventos(projeto_id, pedido_id):
            if evento.get("seq", 0) <= ultimo:
                continue
            ultimo = evento["seq"]
            yield evento
            if evento.get("tipo") == "fim":
                return
        if fila is None:
            yield {"seq": ultimo + 1, "tipo": "erro", "dados": {"texto": "O pedido foi interrompido (servidor reiniciado)."}}
            yield {"seq": ultimo + 2, "tipo": "fim", "dados": {"status": "erro"}}
            return
        while True:
            evento = await fila.get()
            if evento["seq"] <= ultimo:
                continue
            ultimo = evento["seq"]
            yield evento
            if evento["tipo"] == "fim":
                return
    finally:
        if canal and fila is not None:
            canal.cancelar_assinatura(fila)
