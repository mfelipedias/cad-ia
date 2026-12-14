"""modelos.json por projeto: escrita atômica, independente de versão do desenho."""

from __future__ import annotations

import json

from cad_ia.armazenamento import base as arm
from cad_ia.modelos_projeto.esquema import ArquivoModelos


def caminho(projeto_id: str):
    return arm.dir_projeto(projeto_id) / "modelos.json"


def carregar(projeto_id: str) -> ArquivoModelos:
    arq = caminho(projeto_id)
    if not arq.is_file():
        return ArquivoModelos()
    try:
        return ArquivoModelos.model_validate(json.loads(arq.read_text(encoding="utf-8")))
    except (ValueError, OSError) as e:
        raise arm.Conflito(f"modelos.json do projeto está ilegível ({e}); não vou sobrescrever") from None


def salvar(projeto_id: str, dados: ArquivoModelos) -> None:
    arm.gravar_atomico(caminho(projeto_id), dados.model_dump_json(indent=2))
