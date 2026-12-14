"""Rotas HTTP dos modelos do projeto (aditivas; ver docs/notas-de-integracao.md)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import criar_proposta
from cad_ia.api_nucleo import RotaNucleo
from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto import servico as V
from cad_ia.modelos_projeto import troca as TR

router = APIRouter(prefix="/api", route_class=RotaNucleo, tags=["modelos do projeto"])


class NovoModelo(BaseModel):
    handles: list[str] = Field(min_length=1)
    tipo: str | None = None
    nome: str
    descricao: str = ""
    versao: int | None = None


class Ativo(BaseModel):
    tipo: str
    modelo: str | None = None  # None remove a escolha


class PedidoSugerir(BaseModel):
    restaurar_descartados: bool = False
    versao: int | None = None


class PedidoLegenda(BaseModel):
    ponto: list[float] = Field(min_length=2, max_length=3)
    titulo: str = "LEGENDA"
    ids: list[str] | None = None
    incluir_sugeridos: bool = False


class Fator(BaseModel):
    fator: float | None = None  # None volta à estimativa


class PedidoTroca(BaseModel):
    programa: str  # id 'prog:...' do modelo do programa
    camada: str = "manter"  # manter (a do cliente) | sugerida (a do modelo do programa)
    handles: list[str] | None = None  # só estas ocorrências
    area: list[float] | None = Field(None, min_length=4, max_length=4)  # [x0, y0, x1, y1]


@router.get("/biblioteca")
def biblioteca() -> dict:
    """Biblioteca padrão do programa (metadados e geometria), independente de qualquer projeto."""
    d = B.carregar()
    return {"aviso": d["aviso"], "origem": d["origem"], "regra_escala": d["regra_escala"], "itens": d["itens"]}


@router.get("/biblioteca/{item_id}/miniatura.svg")
def miniatura(item_id: str) -> Response:
    it = B.item(item_id)
    if it is None:
        raise HTTPException(404, f"item da biblioteca não encontrado: {item_id}")
    return Response(B.svg_miniatura(it), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/projetos/{projeto_id}/modelos")
def listar(projeto_id: str, versao: int | None = None) -> dict:
    """Modelos do projeto + sugestões pendentes, com ocorrências e situação na versão pedida."""
    return V.estado(projeto_id, versao)


@router.post("/projetos/{projeto_id}/modelos")
def criar(projeto_id: str, corpo: NovoModelo):
    """Cria/atualiza um modelo a partir de entidades selecionadas (1 bloco ou linhas de percurso)."""
    return V.criar_de_selecao(projeto_id, corpo.handles, corpo.tipo, corpo.nome, corpo.descricao, corpo.versao)


@router.post("/projetos/{projeto_id}/modelos/sugerir")
def sugerir(projeto_id: str, corpo: PedidoSugerir | None = None) -> dict:
    corpo = corpo or PedidoSugerir()
    return {"sugestoes": V.sugerir(projeto_id, corpo.restaurar_descartados, corpo.versao)}


@router.put("/projetos/{projeto_id}/modelos/ativos")
def ativo(projeto_id: str, corpo: Ativo) -> dict:
    """Escolhe o modelo ativo de um tipo (o que a IA usa quando só se diz o tipo)."""
    return {"ativos": V.definir_ativo(projeto_id, corpo.tipo, corpo.modelo)}


@router.put("/projetos/{projeto_id}/modelos/programa/fator")
def fator_programa(projeto_id: str, corpo: Fator) -> dict:
    """Ajusta (ou limpa) o fator de escala dos modelos do programa neste projeto."""
    V.definir_fator(projeto_id, corpo.fator)
    return V.estado(projeto_id)["fator_programa"]


@router.get("/projetos/{projeto_id}/modelos/legenda/conferir")
def legenda_conferir(projeto_id: str, versao: int | None = None) -> dict:
    return V.conferir_legenda(projeto_id, versao)


@router.post("/projetos/{projeto_id}/modelos/legenda/gerar")
def legenda_gerar(projeto_id: str, corpo: PedidoLegenda) -> dict:
    """Cria uma PROPOSTA pendente (com prévia) com a legenda no ponto dado (canto superior esquerdo)."""
    c = V.Ctx(projeto_id)
    ops, avisos = V.operacoes_legenda(c, corpo.ponto, corpo.ids, corpo.incluir_sugeridos, corpo.titulo)
    proposta = criar_proposta(projeto_id, "Gerar legenda a partir dos modelos do projeto", ops)
    arm.anexar_conversa(projeto_id, {"tipo": "acao", "papel": "usuario", "texto": proposta.descricao,
                                     "proposta_id": proposta.id, "em": arm.agora().isoformat()})
    return {"proposta": proposta, "avisos": avisos}


@router.put("/projetos/{projeto_id}/modelos/{mid}")
def atualizar(projeto_id: str, mid: str, campos: dict[str, Any]):
    return V.atualizar(projeto_id, mid, campos)


@router.delete("/projetos/{projeto_id}/modelos/{mid}")
def excluir(projeto_id: str, mid: str) -> dict:
    V.excluir(projeto_id, mid)
    return {"ok": True}


@router.post("/projetos/{projeto_id}/modelos/{mid}/confirmar")
def confirmar(projeto_id: str, mid: str):
    return V.confirmar(projeto_id, mid)


@router.get("/projetos/{projeto_id}/modelos/{mid}/ocorrencias")
def ocorrencias(projeto_id: str, mid: str, versao: int | None = None) -> dict:
    return V.ocorrencias_de(projeto_id, mid, versao)


@router.post("/projetos/{projeto_id}/modelos/{mid}/trocar")
def trocar(projeto_id: str, mid: str, corpo: PedidoTroca) -> dict:
    """Cria uma PROPOSTA pendente (com prévia) trocando as ocorrências do modelo do projeto `mid` pelo modelo do
    programa `programa` (todas, ou só `handles`/`area`). Nunca altera o desenho direto."""
    c = V.Ctx(projeto_id)
    ops, avisos = TR.operacoes_troca(c, mid, corpo.programa, corpo.handles, corpo.area, corpo.camada)
    proposta = criar_proposta(projeto_id, "Trocar modelo do desenho pelo modelo do programa", ops)
    arm.anexar_conversa(projeto_id, {"tipo": "acao", "papel": "usuario", "texto": proposta.descricao,
                                     "proposta_id": proposta.id, "em": arm.agora().isoformat()})
    return {"proposta": proposta, "avisos": avisos}
