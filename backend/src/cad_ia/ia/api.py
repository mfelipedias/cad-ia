"""Rotas HTTP da IA (docs/contrato.md → API HTTP → IA)."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from sse_starlette.sse import EventSourceResponse

from cad_ia import config
from cad_ia.ia.orquestrador import ORQUESTRADOR, ErroPedido
from cad_ia.ia.pedidos import acompanhar
from cad_ia.modelos import NovoPedido, Pedido

router = APIRouter(prefix="/api", tags=["ia"])


def _pedido_ou_404(pedido_id: str) -> Pedido:
    pedido = ORQUESTRADOR.obter_pedido(pedido_id)
    if pedido is None:
        raise HTTPException(404, f"Pedido não encontrado: {pedido_id}")
    return pedido


@router.post("/projetos/{projeto_id}/pedidos", response_model=Pedido)
async def criar_pedido(projeto_id: str, novo: NovoPedido) -> Pedido:
    try:
        return ORQUESTRADOR.iniciar(projeto_id, novo)
    except ErroPedido as e:
        raise HTTPException(e.codigo, str(e)) from e


@router.get("/pedidos/{pedido_id}", response_model=Pedido)
async def obter_pedido(pedido_id: str) -> Pedido:
    return _pedido_ou_404(pedido_id)


@router.get("/pedidos/{pedido_id}/eventos")
async def eventos_pedido(pedido_id: str, request: Request) -> EventSourceResponse:
    """SSE: reenvia os eventos já gravados e segue ao vivo até o "fim".

    Cada evento leva `id: <seq>`; ao reconectar, o navegador manda Last-Event-ID e só recebe o
    que faltou (também aceita ?desde=N).
    """
    pedido = _pedido_ou_404(pedido_id)
    desde = 0
    bruto = request.headers.get("last-event-id") or request.query_params.get("desde")
    if bruto and bruto.isdigit():
        desde = int(bruto)

    async def gerar():
        async for evento in acompanhar(pedido.projeto_id, pedido.id, ORQUESTRADOR.canal(pedido.id), desde):
            if await request.is_disconnected():
                return
            yield {
                "id": str(evento["seq"]),
                "event": evento["tipo"],
                "data": json.dumps(evento.get("dados", {}), ensure_ascii=False, default=str),
            }

    return EventSourceResponse(gerar(), ping=15)


@router.post("/pedidos/{pedido_id}/cancelar", response_model=Pedido)
async def cancelar_pedido(pedido_id: str) -> Pedido:
    _pedido_ou_404(pedido_id)
    pedido = await ORQUESTRADOR.cancelar(pedido_id)
    if pedido is None:
        raise HTTPException(404, f"Pedido não encontrado: {pedido_id}")
    return pedido


@router.get("/ia/provedores")
async def listar_provedores() -> list[dict]:
    provs = list(ORQUESTRADOR.provedores().values())
    resultados = await asyncio.gather(*(p.disponibilidade() for p in provs), return_exceptions=True)
    saida = []
    for p, r in zip(provs, resultados):
        if isinstance(r, BaseException):
            saida.append({"id": p.id, "nome": p.nome, "disponivel": False, "detalhe": f"falha ao verificar: {r}"})
        else:
            saida.append({"id": p.id, "nome": p.nome, "disponivel": r.disponivel, "detalhe": r.detalhe, "padrao": p.id == config.PROVEDOR_PADRAO})
    return saida
