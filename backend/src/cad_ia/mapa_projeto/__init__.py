"""Mapa do projeto: o significado do desenho (zonas, referências nomeadas, convenções). Ver docs/mapa-projeto.md.

API para o contexto da IA e ferramentas: `recorte`, `resolver`, `handles_de`, `caixa_de`, `carregar_mapa`.
"""

from cad_ia.mapa_projeto.esquema import Convencao, MapaProjeto, ReferenciaNomeada, Zona  # noqa: F401
from cad_ia.mapa_projeto.consulta import caixa_de, caixa_do_alvo, citadas, handles_de, onde_fica, recorte, resolver  # noqa: F401
from cad_ia.mapa_projeto.repositorio import carregar as carregar_mapa  # noqa: F401
