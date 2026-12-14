"""Consulta do índice semântico pela IA, com pouquíssimo texto: uma linha por objeto.

- `descrever_objeto(id)`: o que é G12 / F2 / `muro` (rótulo, contagem, caixa, onde está).
- `objetos_na_area(marcacao | caixa)`: folhas e grupos que a área cobre (inteiros e parciais), até 15 linhas.

Os ids valem como `selecao` em qualquer ferramenta (ver `ferramentas_cad.cad._conjunto`).
"""

from __future__ import annotations

from pydantic import Field

from cad_ia.documento import indice as I
from cad_ia.ferramentas_cad.cad import _ids_validos, _indice
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta

MAX_LINHAS = 15


def _indice_ou_erro(ctx: Contexto):
    ind = _indice(ctx)
    if ind is None:
        raise ErroFerramenta("o índice do desenho não está disponível; use consultar_regiao/selecionar")
    return ind


class EntradaDescrever(Entrada):
    id: str = Field(description="G12, F2 ou referência (muro, parede...)")


@ferramenta(
    "descrever_objeto",
    "Descreve um grupo (G12), folha (F2) ou referência (muro) do índice: uma linha. Vale como selecao.",
)
def descrever_objeto(ctx: Contexto, entrada: EntradaDescrever) -> dict:
    ind = _indice_ou_erro(ctx)
    try:
        r = {"descricao": I.descrever(ind, entrada.id), "n": len(I.handles_de(ind, entrada.id))}
    except KeyError:
        raise ErroFerramenta(f"{entrada.id} não existe no índice; há {_ids_validos(ind)}") from None
    r["use"] = f"selecao='{entrada.id.strip()}'"
    return r


class EntradaObjetosNaArea(Entrada):
    marcacao: str | None = Field(None, description="M1... (ou a caixa x0..y1)")
    x0: float | None = None
    y0: float | None = None
    x1: float | None = None
    y1: float | None = None
    simbolos: bool = False


@ferramenta(
    "objetos_na_area",
    "Folhas/grupos (F*, G*) que a área cobre; os ids valem em selecao. simbolos=true inclui blocos.",
)
def objetos_na_area(ctx: Contexto, entrada: EntradaObjetosNaArea) -> dict:
    from cad_ia.documento.selecao import ErroSelecao, geometria_da_area

    ind = _indice_ou_erro(ctx)
    marc = None
    if entrada.marcacao:
        rotulo = entrada.marcacao.strip().upper().lstrip("M")
        marcs = list(ctx.extras.get("marcacoes") or [])
        if not rotulo.isdigit() or not (1 <= int(rotulo) <= len(marcs)):
            raise ErroFerramenta(f"marcação {entrada.marcacao} não existe (há {len(marcs)})")
        marc = marcs[int(rotulo) - 1]
    elif None in (entrada.x0, entrada.y0, entrada.x1, entrada.y1):
        raise ErroFerramenta("informe 'marcacao' (ex.: M1) ou a caixa x0,y0,x1,y1")
    try:
        area = geometria_da_area(marcacao=marc, caixa=None if marc else (entrada.x0, entrada.y0, entrada.x1, entrada.y1))
    except ErroSelecao as e:
        raise ErroFerramenta(str(e)) from None
    cob = I.cobertura(ind, list(area.exterior.coords) if area.geom_type == "Polygon" else area.bounds,
                      incluir_simbolos=entrada.simbolos)
    linhas = [I.linha_cobertura(c) for c in cob[:MAX_LINHAS]]
    r: dict = {"total": len(cob), "objetos": linhas}
    if len(cob) > MAX_LINHAS:
        r["dica"] = f"+{len(cob) - MAX_LINHAS} menores; use descrever_objeto ou uma área menor"
    if not cob:
        r["aviso"] = "nenhuma folha ou grupo nesta área"
    return r

