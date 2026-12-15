"""Esquema do mapa do projeto: o SIGNIFICADO do desenho (zonas, referências, convenções).

O mapa guarda zonas (contorno + nome + tipo) e referências nomeadas (critério resolvível por código),
nunca a lista de entidades nem posições de elementos: isso é o índice (geometria), recalculado a cada versão.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VERSAO_FORMATO = 1

TIPOS_ZONA = (
    "ambiente",
    "área externa",
    "estacionamento",
    "circulação",
    "edificação",
    "folha/vista",
    "tabela/legenda/carimbo",
    "outro",
)
Origem = Literal["ia", "deterministica", "usuario"]
Estado = Literal["pendente", "gerando", "pronto", "so_deterministico", "falhou", "cancelado"]

MAX_NOME = 60
MAX_DESCRICAO = 160
MAX_CONVENCAO = 140


class Zona(BaseModel):
    id: str  # Z1, Z2... estável (nunca reaproveitado)
    nome: str
    tipo: str = "outro"
    caixa: list[float] | None = None  # [x0, y0, x1, y1] em coordenadas do desenho
    poligono: list[list[float]] | None = None  # contorno simples [[x, y], ...] (opcional)
    descricao: str = ""
    origem: Origem = "deterministica"
    confirmada: bool = False
    confianca: float = 0.5
    aproximada: bool = False  # contorno estimado (não é um recinto fechado)
    verificar: bool = False  # o conteúdo mudou na versão nova: peça uma conferência ao usuário
    evidencia: list[str] = Field(default_factory=list)  # handles dos rótulos que deram o nome
    nome_original: str | None = None  # nome sugerido antes de o usuário/IA renomear
    aliases: list[str] = Field(default_factory=list)  # outros nomes pelos quais o usuário pode chamar a zona


class Criterio(BaseModel):
    """Seleção por código: camada(s) e/ou cor efetiva e/ou tipo de linha dentro de uma caixa."""

    camadas: list[str] = Field(default_factory=list)
    cor: int | None = None  # ACI efetiva (ByLayer resolvido)
    tipo_linha: str | None = None
    tipos: list[str] = Field(default_factory=list)  # tipos DXF (LINE, LWPOLYLINE...); vazio = lineares
    caixa: list[float] | None = None


class ReferenciaNomeada(BaseModel):
    id: str  # R1, R2...
    nome: str  # como o usuário fala: "muro da divisa", "linha cinza da calçada"
    criterio: Criterio = Field(default_factory=Criterio)
    descricao: str = ""
    origem: Origem = "deterministica"
    confirmada: bool = False
    verificar: bool = False
    aliases: list[str] = Field(default_factory=list)  # ex.: o nome que a IA leu na imagem
    n: int = 0  # entidades que casam (na versão revalidada)
    caixa: list[float] | None = None  # envoltória do que casa
    comprimento_m: float | None = None


class Convencao(BaseModel):
    id: str  # C1, C2...
    texto: str
    origem: Origem = "deterministica"
    confirmada: bool = False


class Progresso(BaseModel):
    feito: int = 0
    total: int = 0


class Uso(BaseModel):
    provedor: str = ""
    idas: int = 0
    tokens_entrada: int = 0
    tokens_saida: int = 0
    segundos: float = 0.0
    imagens: int = 0
    ladrilhos_ignorados: int = 0


class Descartado(BaseModel):
    """Candidato que o usuário excluiu: a regeneração não o sugere de novo."""

    tipo: Literal["zona", "referencia", "convencao"] = "zona"
    chave: str
    caixa: list[float] | None = None


class MapaProjeto(BaseModel):
    versao_formato: int = VERSAO_FORMATO
    versao_origem: int | None = None  # versão do desenho em que o mapa foi gerado
    versao_validada: int | None = None  # última versão revalidada por código
    estado: Estado = "pendente"
    motivo: str = ""  # explica falhou / so_deterministico / cancelado
    progresso: Progresso = Field(default_factory=Progresso)
    gerado_em: str | None = None
    atualizado_em: str | None = None
    unidade: str | None = None
    fator_m: float | None = None  # metros por unidade do desenho (None = desconhecido)
    zonas: list[Zona] = Field(default_factory=list)
    referencias: list[ReferenciaNomeada] = Field(default_factory=list)
    convencoes: list[Convencao] = Field(default_factory=list)
    uso: Uso = Field(default_factory=Uso)
    proximo: dict[str, int] = Field(default_factory=lambda: {"Z": 1, "R": 1, "C": 1})
    descartados: list[Descartado] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)

    def novo_id(self, prefixo: str) -> str:
        n = self.proximo.get(prefixo, 1)
        self.proximo[prefixo] = n + 1
        return f"{prefixo}{n}"

    def zona(self, zid: str) -> Zona | None:
        return next((z for z in self.zonas if z.id == zid), None)

    def referencia(self, rid: str) -> ReferenciaNomeada | None:
        return next((r for r in self.referencias if r.id == rid), None)
