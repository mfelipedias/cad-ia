"""Registro único das ferramentas que a IA pode chamar.

Cada módulo registra as suas com o decorador `@ferramenta`. O orquestrador da IA (cad_ia.ia) e o
servidor MCP leem `REGISTRO` e expõem tudo, com o JSON Schema gerado do modelo de entrada.

    from pydantic import BaseModel, Field
    from cad_ia.ferramentas_cad.registro import ferramenta, Contexto

    class EntradaApagar(BaseModel):
        handles: list[str] = Field(description="Handles das entidades a apagar")

    @ferramenta("apagar", "Apaga entidades (entra na proposta, não aplica).", edita=True)
    def apagar(ctx: Contexto, entrada: EntradaApagar) -> dict:
        ...

Regras:
- Ferramentas com edita=True NUNCA gravam no desenho: acrescentam operações em `ctx.rascunho`.
- O retorno é um dict serializável em JSON, curto (a IA paga por token). Erros de uso viram
  `raise ErroFerramenta("mensagem clara em português")`.
- O retorno de toda edição ganha `checagem` (o que mudou e só o que for anormal), calculada em
  código por `Ferramenta.chamar`; com `com_previa=True` ganha também a imagem da região afetada.
- Ferramentas que devolvem imagem retornam {"imagem_png_base64": ..., ...}.
"""

from __future__ import annotations

import importlib
import math
import typing
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel

from cad_ia.modelos import Proposta


class ErroFerramenta(Exception):
    """Erro de uso da ferramenta, mostrado à IA para ela corrigir a chamada."""


@dataclass
class Contexto:
    projeto_id: str
    versao_base: int
    rascunho: Proposta  # proposta em construção (status "rascunho")
    extras: dict[str, Any] = field(default_factory=dict)  # ex.: marcações do pedido


@dataclass
class Ferramenta:
    nome: str
    descricao: str
    modelo_entrada: type[BaseModel]
    funcao: Callable[[Contexto, Any], dict]
    edita: bool = False
    grupo: str = "cad"  # "cad" | "eletrica" | ...

    def schema(self) -> dict:
        return self.modelo_entrada.model_json_schema()

    def chamar(self, ctx: Contexto, argumentos: dict) -> dict:
        entrada = self.modelo_entrada.model_validate(argumentos or {})
        ruim = _nao_finito(entrada.model_dump())
        if ruim is not None:
            raise ErroFerramenta(f"'{ruim}' tem número inválido (infinito ou NaN); use coordenadas e valores finitos")
        n_antes = len(ctx.rascunho.operacoes)
        resultado = self.funcao(ctx, entrada)
        if self.edita:
            # checagem determinística (e prévia opcional) no retorno de TODA edição: ver checagem.py
            from cad_ia.ferramentas_cad.checagem import anexar_checagem

            anexar_checagem(ctx, resultado, n_antes, entrada)
        return resultado


def _nao_finito(v: Any, caminho: str = "") -> str | None:
    """Caminho do 1º número infinito/NaN nos argumentos já validados (None se todos finitos)."""
    if isinstance(v, float):
        return None if math.isfinite(v) else (caminho or "valor")
    if isinstance(v, dict):
        for k, x in v.items():
            r = _nao_finito(x, f"{caminho}.{k}" if caminho else str(k))
            if r is not None:
                return r
    elif isinstance(v, (list, tuple)):
        for i, x in enumerate(v):
            r = _nao_finito(x, f"{caminho}[{i}]")
            if r is not None:
                return r
    return None


REGISTRO: dict[str, Ferramenta] = {}


def ferramenta(nome: str, descricao: str, *, edita: bool = False, grupo: str = "cad"):
    def decorar(funcao: Callable[[Contexto, Any], dict]):
        modelo = typing.get_type_hints(funcao).get("entrada")
        if not (isinstance(modelo, type) and issubclass(modelo, BaseModel)):
            raise TypeError(f"{nome}: o parâmetro 'entrada' precisa ser anotado com um BaseModel")
        if nome in REGISTRO:
            raise ValueError(f"ferramenta duplicada: {nome}")
        REGISTRO[nome] = Ferramenta(nome, descricao, modelo, funcao, edita, grupo)
        return funcao

    return decorar


# Módulos que registram ferramentas. Ausentes ainda (em desenvolvimento) são ignorados.
MODULOS_DE_FERRAMENTAS = [
    "cad_ia.ferramentas_cad.cad",
    "cad_ia.ferramentas_cad.gerais",
    "cad_ia.ferramentas_cad.organizacao",
    "cad_ia.ferramentas_cad.geometria_alto_nivel",
    "cad_ia.ferramentas_cad.afastamento",
    "cad_ia.ferramentas_cad.indice_ferramentas",
    "cad_ia.ferramentas_cad.posicionamento",
    "cad_ia.ferramentas_cad.memoria_ferramentas",
    "cad_ia.eletrica.ferramentas",
    "cad_ia.modelos_projeto.ferramentas",
    "cad_ia.script.ferramenta",
]


def carregar_ferramentas() -> dict[str, Ferramenta]:
    for modulo in MODULOS_DE_FERRAMENTAS:
        try:
            importlib.import_module(modulo)
        except ModuleNotFoundError as e:
            if e.name != modulo:
                raise
    return REGISTRO
