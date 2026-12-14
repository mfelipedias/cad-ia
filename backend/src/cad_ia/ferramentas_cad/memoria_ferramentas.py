"""Ferramenta do AGENTE para a memória de sessão (Fase 6): `anotar` guarda um fato do desenho para os próximos
pedidos ("circuito fica no atributo CIRCUITO", "muro = camada MUROS"). No modo plano o equivalente é `cad.anotar`.

O fato é DADO (entra no contexto entre `<dados_do_desenho>`), limitado em quantidade e tamanho e deduplicado;
a gravação em `sessao.json` acontece no fim do pedido (e só se ele concluir), não aqui."""

from __future__ import annotations

from cad_ia.armazenamento import sessao
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ferramenta

MAX_POR_PEDIDO = 3


def anotar_fato(ctx: Contexto, texto: str) -> dict:
    """Nunca derruba o programa/pedido por causa de uma anotação: o que não serve é ignorado e dito no retorno."""
    fato = sessao.normalizar_fato(texto)
    if fato is None:
        return {"anotado": None, "ignorado": "curta demais (use uma frase como 'muro = camada MUROS')"}
    fatos: list[str] = ctx.extras.setdefault("fatos_novos", [])
    if any(sessao._chave(f) == sessao._chave(fato) for f in fatos):
        return {"anotado": fato, "repetido": True}
    if len(fatos) >= MAX_POR_PEDIDO:
        return {"anotado": None, "ignorado": f"no máximo {MAX_POR_PEDIDO} anotações por pedido"}
    fatos.append(fato)
    return {"anotado": fato}


class EntradaAnotar(Entrada):
    texto: str


@ferramenta("anotar", "Guarda um fato do projeto para os próximos pedidos (curto: 'muro = camada MUROS').")
def anotar(ctx: Contexto, entrada: EntradaAnotar) -> dict:
    return anotar_fato(ctx, entrada.texto)
