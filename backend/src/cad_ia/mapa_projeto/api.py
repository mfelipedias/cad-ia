"""Rotas HTTP do mapa do projeto (aditivas; ver docs/mapa-projeto.md)."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from cad_ia import armazenamento as arm
from cad_ia.api_nucleo import RotaNucleo
from cad_ia.documento import abrir_documento
from cad_ia.documento.indice_servico import indice_de
from cad_ia.mapa_projeto import consulta as RC
from cad_ia.mapa_projeto import servico as S

router = APIRouter(prefix="/api", route_class=RotaNucleo, tags=["mapa do projeto"])


class PedidoGerar(BaseModel):
    so_deterministico: bool = False
    versao: int | None = None
    provedor: str | None = None  # só vale na leitura pedida pelo usuário (ex.: claude-rapido)


class NovaZona(BaseModel):
    nome: str
    caixa: list[float] | None = Field(None, min_length=4, max_length=4)  # [x0, y0, x1, y1]
    poligono: list[list[float]] | None = None
    tipo: str | None = None
    descricao: str = ""


class NovaReferencia(BaseModel):
    nome: str
    camadas: list[str] = Field(default_factory=list)
    cor: int | str | None = None
    tipo_linha: str | None = None
    tipos: list[str] = Field(default_factory=list)
    caixa: list[float] | None = Field(None, min_length=4, max_length=4)
    descricao: str = ""


class NovaConvencao(BaseModel):
    texto: str


@router.get("/projetos/{projeto_id}/mapa")
def obter(projeto_id: str) -> dict:
    """Mapa do projeto (zonas, referências, convenções, uso) e a situação da leitura."""
    S.garantir_deterministico(projeto_id)  # projeto anterior ao mapa: ganha o passo determinístico na 1ª abertura
    return S.estado(projeto_id)


@router.post("/projetos/{projeto_id}/mapa/gerar")
def gerar(projeto_id: str, corpo: PedidoGerar | None = None) -> dict:
    """Dispara a leitura (segundo plano). `so_deterministico` pula a IA. 409 se já há uma em andamento."""
    corpo = corpo or PedidoGerar()
    S.iniciar(projeto_id, corpo.so_deterministico, corpo.versao, provedor=corpo.provedor)
    return S.estado(projeto_id)


@router.post("/projetos/{projeto_id}/mapa/cancelar")
def cancelar(projeto_id: str) -> dict:
    arm.obter_projeto(projeto_id)
    return {"cancelando": S.cancelar(projeto_id)}


@router.get("/projetos/{projeto_id}/mapa/recorte")
def recorte(projeto_id: str, x0: float, y0: float, x1: float, y1: float, raio: float | None = None, limite: int = 600) -> dict:
    """O que a IA receberia como contexto do mapa para esta caixa (depuração)."""
    m = S.obter(projeto_id)
    doc = abrir_documento(projeto_id)
    texto = RC.recorte(m, indice_de(doc), doc, [x0, y0, x1, y1], raio=raio, limite_caracteres=max(100, min(4000, limite)))
    return {"texto": texto, "caracteres": len(texto)}


@router.post("/projetos/{projeto_id}/mapa/zonas")
def criar_zona(projeto_id: str, corpo: NovaZona):
    return S.criar_zona(projeto_id, corpo.nome, corpo.caixa, corpo.poligono, corpo.tipo, corpo.descricao)


@router.put("/projetos/{projeto_id}/mapa/zonas/{zid}")
def atualizar_zona(projeto_id: str, zid: str, campos: dict):
    return S.atualizar_zona(projeto_id, zid, campos)


@router.delete("/projetos/{projeto_id}/mapa/zonas/{zid}")
def excluir_zona(projeto_id: str, zid: str) -> dict:
    S.excluir_zona(projeto_id, zid)
    return {"ok": True}


@router.post("/projetos/{projeto_id}/mapa/referencias")
def criar_referencia(projeto_id: str, corpo: NovaReferencia):
    campos = corpo.model_dump(exclude={"nome", "descricao"})
    return S.criar_referencia(projeto_id, corpo.nome, campos, corpo.descricao)


@router.put("/projetos/{projeto_id}/mapa/referencias/{rid}")
def atualizar_referencia(projeto_id: str, rid: str, campos: dict):
    return S.atualizar_referencia(projeto_id, rid, campos)


@router.delete("/projetos/{projeto_id}/mapa/referencias/{rid}")
def excluir_referencia(projeto_id: str, rid: str) -> dict:
    S.excluir_referencia(projeto_id, rid)
    return {"ok": True}


@router.post("/projetos/{projeto_id}/mapa/convencoes")
def criar_convencao(projeto_id: str, corpo: NovaConvencao):
    return S.criar_convencao(projeto_id, corpo.texto)


@router.put("/projetos/{projeto_id}/mapa/convencoes/{cid}")
def atualizar_convencao(projeto_id: str, cid: str, campos: dict):
    return S.atualizar_convencao(projeto_id, cid, campos)


@router.delete("/projetos/{projeto_id}/mapa/convencoes/{cid}")
def excluir_convencao(projeto_id: str, cid: str) -> dict:
    S.excluir_convencao(projeto_id, cid)
    return {"ok": True}
