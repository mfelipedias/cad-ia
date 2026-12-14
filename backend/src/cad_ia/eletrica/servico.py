"""Cola entre a elétrica (funções puras) e o núcleo (abrir_documento / obter_projeto).

Testes podem trocar o carregador com `definir_carregador(func)` para não depender do núcleo.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from cad_ia.eletrica.catalogo import Catalogo, carregar_ajustes, carregar_catalogo
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.pontos import Analise, analisar
from cad_ia.modelos import Caixa, Entidade


@dataclass
class DadosDesenho:
    entidades: list[Entidade]
    unidades: str | None
    extensao: Caixa | None
    versao: int | None = None


Carregador = Callable[[str, int | None], DadosDesenho]
_carregador: Carregador | None = None
_cache: "OrderedDict[tuple[str, int], tuple[int, DadosDesenho]]" = OrderedDict()
_trava = threading.Lock()
MAX_CACHE = 2


def definir_carregador(func: Carregador | None) -> None:
    """Troca a fonte das entidades (None volta ao núcleo). Usado nos testes."""
    global _carregador
    _carregador = func
    with _trava:
        _cache.clear()


def _todas_entidades(documento) -> list[Entidade]:
    """Serializa o model space inteiro. Usa msp + serializar do núcleo; se não houver, a consulta
    pela extensão (CONTRATO: entidades_na_caixa)."""
    try:
        from cad_ia.documento import serializar

        msp = documento.msp
        saida = []
        for e in msp:
            h = e.dxf.handle
            try:
                saida.append(serializar(e, documento.caixa_de(h)))
            except Exception:  # entidade exótica que o núcleo não serializa: não derruba a análise
                continue
        return saida
    except (ImportError, AttributeError):
        ext = documento.extensao()
        if ext is None:
            return []
        m = max(ext.x1 - ext.x0, ext.y1 - ext.y0, 1.0)
        caixa = Caixa(x0=ext.x0 - m, y0=ext.y0 - m, x1=ext.x1 + m, y1=ext.y1 + m)
        return documento.entidades_na_caixa(caixa, limite=10**9)


def carregar_desenho(projeto_id: str, versao: int | None = None) -> DadosDesenho:
    if _carregador is not None:
        return _carregador(projeto_id, versao)
    from cad_ia.documento import abrir_documento

    documento = abrir_documento(projeto_id, versao)
    chave = (projeto_id, int(documento.versao or 0))
    with _trava:
        item = _cache.get(chave)
        if item and item[0] == id(documento):
            _cache.move_to_end(chave)
            return item[1]
    dados = DadosDesenho(_todas_entidades(documento), documento.unidades(), documento.extensao(), documento.versao)
    with _trava:
        _cache[chave] = (id(documento), dados)
        while len(_cache) > MAX_CACHE:
            _cache.popitem(last=False)
    return dados


def contexto_projeto(projeto_id: str, versao: int | None = None) -> tuple[Analise, AjustesProjeto, Catalogo, DadosDesenho]:
    """Carrega desenho, catálogo e ajustes e roda a análise."""
    dados = carregar_desenho(projeto_id, versao)
    catalogo = carregar_catalogo()
    ajustes = carregar_ajustes(projeto_id)
    analise = analisar(dados.entidades, catalogo, ajustes, dados.unidades, dados.extensao)
    return analise, ajustes, catalogo, dados
