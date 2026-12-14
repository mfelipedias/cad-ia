"""Execução das ferramentas do registro, comum ao orquestrador e ao servidor MCP.

Converte o retorno (dict) em texto JSON + imagem opcional e transforma qualquer falha em
mensagem de erro legível para a IA, sem derrubar o pedido.
"""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, Ferramenta

log = logging.getLogger("cad_ia.ia")

# Resultado de ferramenta muito grande custa caro e confunde a IA.
LIMITE_TEXTO_RESULTADO = 4_000


@dataclass
class ResultadoFerramenta:
    texto: str  # JSON do retorno (sem a imagem) ou mensagem de erro
    imagem_png: bytes | None = None
    erro: bool = False
    resumo: str = ""  # curto, para o evento "ferramenta" da interface


def _erros_validacao(e: ValidationError) -> str:
    partes = []
    for err in e.errors()[:8]:
        local = ".".join(str(p) for p in err.get("loc", ())) or "(raiz)"
        partes.append(f"{local}: {err.get('msg')}")
    return "; ".join(partes)


def _resumir(resultado: Any) -> str:
    if isinstance(resultado, dict):
        for chave in ("resumo", "mensagem", "aviso"):
            valor = resultado.get(chave)
            if isinstance(valor, str) and valor:
                return valor[:200]
        partes = []
        for chave, valor in list(resultado.items())[:6]:
            if isinstance(valor, list):
                partes.append(f"{chave}: {len(valor)} itens")
            elif isinstance(valor, (str, int, float, bool)) or valor is None:
                partes.append(f"{chave}: {str(valor)[:60]}")
            else:
                partes.append(chave)
        return ", ".join(partes)[:200]
    return str(resultado)[:200]


def formatar_resultado(resultado: Any) -> ResultadoFerramenta:
    imagem: bytes | None = None
    if isinstance(resultado, dict) and "imagem_png_base64" in resultado:
        resultado = dict(resultado)
        b64 = resultado.pop("imagem_png_base64")
        if b64:
            try:
                imagem = base64.b64decode(b64)
            except (ValueError, TypeError):
                log.warning("imagem_png_base64 inválida no retorno de ferramenta")
        resultado.setdefault("imagem", "anexada" if imagem else "indisponível")
    texto = json.dumps(resultado, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(texto) > LIMITE_TEXTO_RESULTADO:
        texto = (
            texto[:LIMITE_TEXTO_RESULTADO]
            + f"… [resultado cortado: {len(texto)} caracteres; refine a consulta (caixa menor, filtros ou limite)]"
        )
    return ResultadoFerramenta(texto=texto, imagem_png=imagem, resumo=_resumir(resultado))


def erro(mensagem: str) -> ResultadoFerramenta:
    return ResultadoFerramenta(texto=f"ERRO: {mensagem}", erro=True, resumo=f"erro: {mensagem}"[:200])


def executar_ferramenta(ferramenta: Ferramenta, ctx: Contexto, argumentos: dict | None) -> ResultadoFerramenta:
    """Chama a ferramenta (síncrona). Nunca levanta exceção: erros viram resultado com erro=True."""
    try:
        retorno = ferramenta.chamar(ctx, argumentos or {})
    except ValidationError as e:
        return erro(f"argumentos inválidos para {ferramenta.nome}: {_erros_validacao(e)}")
    except ErroFerramenta as e:
        return erro(str(e))
    except Exception as e:  # noqa: BLE001 - qualquer falha vira mensagem para a IA
        log.exception("falha interna na ferramenta %s", ferramenta.nome)
        return erro(f"falha interna em {ferramenta.nome}: {type(e).__name__}: {e}")
    return formatar_resultado(retorno)


def _inlinar_refs(no: Any, defs: dict, profundidade: int = 0) -> Any:
    if profundidade > 12:  # referência recursiva: para aqui
        return {"type": "object"}
    if isinstance(no, dict):
        if "$ref" in no and isinstance(no["$ref"], str) and no["$ref"].startswith("#/$defs/"):
            nome = no["$ref"].split("/")[-1]
            alvo = dict(defs.get(nome, {}))
            extras = {k: v for k, v in no.items() if k != "$ref"}
            alvo.update(extras)
            return _inlinar_refs(alvo, defs, profundidade + 1)
        return {k: _inlinar_refs(v, defs, profundidade) for k, v in no.items() if k != "$defs"}
    if isinstance(no, list):
        return [_inlinar_refs(v, defs, profundidade) for v in no]
    return no


def schema_simples(ferramenta: Ferramenta) -> dict:
    """JSON Schema da entrada sem $defs/$ref (servidores OpenAI-compatíveis lidam mal com $ref)."""
    schema = ferramenta.schema()
    defs = schema.get("$defs", {})
    resultado = _inlinar_refs(schema, defs) if defs else dict(schema)
    resultado.pop("title", None)
    resultado.setdefault("type", "object")
    resultado.setdefault("properties", {})
    return resultado
