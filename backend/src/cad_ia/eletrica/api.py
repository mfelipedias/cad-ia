"""Rotas HTTP da elétrica (docs/contrato.md, seção Elétrica)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import Response

from cad_ia.eletrica.catalogo import (
    Catalogo,
    carregar_ajustes,
    carregar_catalogo,
    salvar_ajustes,
    salvar_catalogo,
)
from cad_ia.eletrica.ferramentas import (
    EntradaDimensionar,
    EntradaOcupacao,
    EntradaQueda,
    calcular_dimensionamento,
    calcular_ocupacao,
    calcular_queda,
)
from cad_ia.eletrica.parametros import AjustesProjeto, Parametros
from cad_ia.eletrica.quadro import quadro_de_cargas
from cad_ia.eletrica.quantitativo import para_csv, quadro_para_csv, quantitativo
from cad_ia.eletrica.servico import contexto_projeto
from cad_ia.eletrica.verificacoes import verificar
from cad_ia.ferramentas_cad.registro import ErroFerramenta

router = APIRouter(prefix="/api", tags=["eletrica"])


def _analise(projeto_id: str, versao: int | None):
    try:
        return contexto_projeto(projeto_id, versao)
    except (LookupError, FileNotFoundError) as e:
        raise HTTPException(404, f"projeto ou versão não encontrado: {e}") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


def _csv(texto: str, nome: str) -> Response:
    return Response(
        texto.encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


# ---------------------------------------------------------------- catálogo


@router.get("/eletrica/catalogo")
def obter_catalogo() -> dict:
    return carregar_catalogo().model_dump(mode="json")


@router.put("/eletrica/catalogo")
def gravar_catalogo(catalogo: dict[str, Any] = Body(...)) -> dict:
    try:
        return salvar_catalogo(Catalogo.model_validate(catalogo)).model_dump(mode="json")
    except ValueError as e:
        raise HTTPException(400, f"catálogo inválido: {e}") from e


@router.get("/eletrica/parametros")
def parametros_padrao() -> dict:
    """Parâmetros elétricos padrão (o que cada projeto pode sobrescrever em ajustes.parametros)."""
    return {"padrao": Parametros().model_dump(mode="json"), "schema": Parametros.model_json_schema()}


# ---------------------------------------------------------------- por projeto


def _simbolos(projeto_id: str, versao: int | None) -> dict:
    analise, ajustes, catalogo, _ = _analise(projeto_id, versao)
    cl = analise.classificacao
    return {
        "resumo": cl.resumo(),
        "classificados": cl.classificados,
        "nao_classificados": cl.nao_classificados,
        "nao_eletricos": cl.nao_eletricos,
        "categorias": [{"id": c.id, "nome": c.nome, "grupo": c.grupo} for c in catalogo.categorias],
        "ajustes": ajustes.model_dump(mode="json", exclude_none=True),
        "unidades": analise.unidade,
        "avisos": analise.avisos,
    }


@router.get("/projetos/{projeto_id}/eletrica/simbolos")
def simbolos(projeto_id: str, versao: int | None = None) -> dict:
    return _simbolos(projeto_id, versao)


@router.put("/projetos/{projeto_id}/eletrica/simbolos")
def ajustar_simbolos(projeto_id: str, ajustes: dict[str, Any] = Body(...)) -> dict:
    """Ajustes só deste projeto. Aceita AjustesProjeto parcial: as chaves enviadas (blocos, parametros,
    circuitos, comodos) substituem as gravadas; as ausentes são mantidas."""
    _analise(projeto_id, None)  # 404 se o projeto não existe
    try:
        atual = carregar_ajustes(projeto_id).model_dump(mode="json", exclude_none=True)
        desconhecidas = set(ajustes) - set(AjustesProjeto.model_fields)
        if desconhecidas:
            raise ValueError(f"chaves desconhecidas: {', '.join(sorted(desconhecidas))}")
        atual.update(ajustes)
        salvar_ajustes(projeto_id, AjustesProjeto.model_validate(atual))
    except ValueError as e:
        raise HTTPException(400, f"ajustes inválidos: {e}") from e
    return _simbolos(projeto_id, None)


@router.get("/projetos/{projeto_id}/eletrica/quantitativo")
def obter_quantitativo(
    projeto_id: str,
    formato: Literal["json", "csv"] = "json",
    fiacao: bool = Query(False, description="Inclui estimativa de fiação"),
    versao: int | None = None,
):
    analise, ajustes, *_ = _analise(projeto_id, versao)
    q = quantitativo(analise, ajustes, fiacao)
    if formato == "csv":
        return _csv(para_csv(q), f"quantitativo-{projeto_id}.csv")
    return q


@router.get("/projetos/{projeto_id}/eletrica/quadro-cargas")
def obter_quadro_cargas(
    projeto_id: str, quadro: str | None = None, formato: Literal["json", "csv"] = "json", versao: int | None = None
):
    analise, ajustes, *_ = _analise(projeto_id, versao)
    qc = quadro_de_cargas(analise, ajustes, quadro)
    if formato == "csv":
        return _csv(quadro_para_csv(qc), f"quadro-de-cargas-{projeto_id}.csv")
    return qc


@router.get("/projetos/{projeto_id}/eletrica/verificacoes")
def obter_verificacoes(projeto_id: str, versao: int | None = None) -> dict:
    analise, ajustes, *_ = _analise(projeto_id, versao)
    return verificar(analise, ajustes)


# ---------------------------------------------------------------- calculadoras


def _ou_400(func, entrada) -> dict:
    try:
        return func(entrada)
    except (ValueError, ErroFerramenta) as e:
        raise HTTPException(400, str(e)) from e


@router.post("/eletrica/calcular/queda-tensao")
def calc_queda(entrada: EntradaQueda) -> dict:
    return _ou_400(calcular_queda, entrada)


@router.post("/eletrica/calcular/secao")
def calc_secao(entrada: EntradaDimensionar) -> dict:
    return _ou_400(calcular_dimensionamento, entrada)


@router.post("/eletrica/calcular/ocupacao-eletroduto")
def calc_ocupacao(entrada: EntradaOcupacao) -> dict:
    return _ou_400(calcular_ocupacao, entrada)
