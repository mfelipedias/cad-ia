"""JSON Schema enxuto para as entradas das ferramentas (cada definição vai em toda chamada da IA).

Tira `title`, os `default` óbvios (null, 0, false, vazio) e o `anyOf [X, null]` dos campos
opcionais (o campo continua opcional e aceitando null na validação; só o esquema mostrado fica
menor).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


def _obvio(v: Any) -> bool:
    """Padrões que não precisam ir na definição: null, 0, false, "", [] e {}."""
    if v is None:
        return True
    if isinstance(v, bool):
        return v is False
    if isinstance(v, (int, float)):
        return v == 0
    return isinstance(v, (str, list, dict)) and not v


def enxugar(no: Any, _em_properties: bool = False) -> Any:
    if isinstance(no, list):
        return [enxugar(v) for v in no]
    if not isinstance(no, dict):
        return no
    if _em_properties:  # chaves aqui são nomes de campos: não mexer nelas
        return {k: enxugar(v) for k, v in no.items()}
    saida: dict[str, Any] = {}
    for k, v in no.items():
        if k == "title":
            continue
        if k == "default" and _obvio(v):
            continue
        saida[k] = enxugar(v, _em_properties=k in ("properties", "$defs"))
    opcoes = saida.get("anyOf")
    if isinstance(opcoes, list):
        sem_null = [o for o in opcoes if o != {"type": "null"}]
        if len(sem_null) == 1 and len(sem_null) < len(opcoes):
            del saida["anyOf"]
            for k, v in sem_null[0].items():
                saida.setdefault(k, v)
        elif len(sem_null) < len(opcoes):
            saida["anyOf"] = sem_null
    return saida


def esquema_enxuto(modelo: type[BaseModel]) -> dict:
    return enxugar(modelo.model_json_schema())


class Entrada(BaseModel):
    """Base das entradas de ferramentas: `model_json_schema()` já sai enxuto."""

    @classmethod
    def model_json_schema(cls, *args, **kwargs) -> dict:  # type: ignore[override]
        return enxugar(super().model_json_schema(*args, **kwargs))
