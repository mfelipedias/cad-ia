"""mapa.json por projeto: escrita atômica, independente de versão do desenho."""

from __future__ import annotations

import json

from cad_ia.armazenamento import base as arm
from cad_ia.mapa_projeto.esquema import MapaProjeto


def caminho(projeto_id: str):
    return arm.dir_projeto(projeto_id) / "mapa.json"


def carregar(projeto_id: str) -> MapaProjeto | None:
    """None = o projeto ainda não tem mapa. Arquivo ilegível levanta Conflito (não sobrescreve o que o usuário editou)."""
    arq = caminho(projeto_id)
    if not arq.is_file():
        return None
    try:
        return MapaProjeto.model_validate(json.loads(arq.read_text(encoding="utf-8")))
    except (ValueError, OSError) as e:
        raise arm.Conflito(f"mapa.json do projeto está ilegível ({e}); não vou sobrescrever") from None


def salvar(projeto_id: str, mapa: MapaProjeto) -> None:
    arm.gravar_atomico(caminho(projeto_id), mapa.model_dump_json(indent=2))
