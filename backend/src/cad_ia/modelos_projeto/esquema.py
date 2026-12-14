"""Modelos do projeto: esquemas (pydantic), tipos e formatos de atributo.

Não confundir com `cad_ia/modelos.py` (contrato da API). Aqui ficam os "modelos" no sentido de
padrão do projeto: um símbolo (bloco) ou um percurso (eletroduto, eletrocalha...) que o usuário
confirmou e que a IA e as ferramentas usam para criar elementos iguais, contar e fazer a legenda.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from cad_ia.eletrica.texto import interpretar_circuito

VERSAO_FORMATO = 1
Origem = Literal["sugerido", "confirmado", "manual"]
OrigemModelo = Literal["projeto", "programa"]  # programa = biblioteca padrão embutida (biblioteca/)

TIPOS_PERCURSO = {
    "eletroduto": "Eletroduto",
    "eletrocalha": "Eletrocalha",
    "perfilado": "Perfilado",
    "leito": "Leito para cabos",
    "fiacao": "Fiação",
    "outro": "Outro percurso",
}


@lru_cache(maxsize=1)
def tipos_simbolo() -> dict[str, str]:
    """id -> nome: as categorias de bloco do catálogo elétrico padrão + 'outro'."""
    padrao = Path(__file__).resolve().parent.parent / "eletrica" / "catalogo_padrao.json"
    dados = json.loads(padrao.read_text(encoding="utf-8"))
    tipos = {c["id"]: c["nome"] for c in dados["categorias"] if not c.get("linear")}
    tipos["outro"] = "Outro símbolo"
    return tipos


class AtributoModelo(BaseModel):
    exemplo: str = ""
    formato: str = "texto"  # vazio | numero_unidade | inteiro | decimal | circuito | letra | texto
    unidade: str | None = None
    espaco: bool = False  # espaço entre número e unidade
    constante: bool = False  # igual em todas as ocorrências
    comum: str | None = None  # valor mais comum


class ModeloSimbolo(BaseModel):
    classe: Literal["simbolo"] = "simbolo"
    id: str
    tipo: str
    nome: str
    descricao: str = ""
    bloco: str
    camada: str
    escala: tuple[float, float, float] = (1.0, 1.0, 1.0)
    rotacao: float = 0.0
    estilo_texto: str | None = None
    altura_texto: float | None = None
    atributos: dict[str, AtributoModelo] = Field(default_factory=dict)
    handle_origem: str | None = None
    ocorrencias: int = 0
    origem: Origem = "manual"
    origem_modelo: OrigemModelo = "projeto"
    versao_definicao: int | None = None
    categoria: str | None = None
    situacao: str = "ok"  # ok | exemplar_ausente | bloco_ausente (calculado na versão pedida)
    ativo: bool = False  # modelo ativo do tipo (calculado)
    caixa_origem: list[float] | None = None  # caixa do exemplar na versão pedida (miniatura)
    biblioteca_id: str | None = None  # item da biblioteca do programa (origem_modelo == "programa")
    miniatura: str | None = None  # URL do SVG da miniatura (só programa)
    no_desenho: bool | None = None  # o bloco/linetype do modelo do programa já existe no desenho
    avisos: list[str] = Field(default_factory=list)


class LinhaPerfil(BaseModel):
    """Uma linha do perfil transversal. Deslocamento = fator * largura / 2 (0 = eixo, ±1 = bordas)."""

    fator: float = 0.0
    camada: str
    tipo_linha: str = "ByLayer"  # nome efetivo
    tipo_linha_da_camada: bool = True
    cor: int | None = None  # ACI; None/256 = da camada
    espessura: int | None = None  # centésimos de mm; None/-1 = da camada


class Anotacao(BaseModel):
    formato: str = "texto"  # secao | bitola | circuito | texto
    exemplo: str = ""
    camada: str | None = None
    altura: float | None = None
    estilo: str | None = None
    posicao: Literal["meio", "inicio", "fim"] = "meio"


class ModeloPercurso(BaseModel):
    classe: Literal["percurso"] = "percurso"
    id: str
    tipo: str
    nome: str
    descricao: str = ""
    perfil: list[LinhaPerfil]
    largura: float = 0.0  # padrão; 0 = percurso simples (uma linha no eixo)
    variantes: dict[str, float] = Field(default_factory=dict)  # "eletrocalha 200" -> largura
    tampa: Literal["aberta", "reta"] = "aberta"
    cantos: Literal["vivo", "chanfrado", "arco"] = "vivo"
    anotacao: Anotacao | None = None
    handles_origem: list[str] = Field(default_factory=list)
    ocorrencias: int = 0
    origem: Origem = "manual"
    origem_modelo: OrigemModelo = "projeto"
    versao_definicao: int | None = None
    situacao: str = "ok"
    ativo: bool = False
    caixa_origem: list[float] | None = None
    biblioteca_id: str | None = None  # item da biblioteca do programa (origem_modelo == "programa")
    miniatura: str | None = None  # URL do SVG da miniatura (só programa)
    no_desenho: bool | None = None  # o bloco/linetype do modelo do programa já existe no desenho
    avisos: list[str] = Field(default_factory=list)

    @property
    def camada(self) -> str:
        return self.perfil[0].camada if self.perfil else ""


Modelo = ModeloSimbolo | ModeloPercurso


class ArquivoModelos(BaseModel):
    versao_formato: int = VERSAO_FORMATO
    simbolos: list[ModeloSimbolo] = Field(default_factory=list)
    percursos: list[ModeloPercurso] = Field(default_factory=list)
    descartados: list[str] = Field(default_factory=list)  # ids de sugestões descartadas
    ativos: dict[str, str] = Field(default_factory=dict)  # tipo -> id do modelo ativo (do projeto ou 'prog:...')
    fator_programa: float | None = None  # ajuste do usuário: unidades do desenho por mm de papel (modelos do programa)

    def todos(self) -> list[Modelo]:
        return [*self.simbolos, *self.percursos]

    def achar(self, mid: str) -> Modelo | None:
        return next((m for m in self.todos() if m.id == mid), None)


# ---------------------------------------------------------------- formato dos atributos

_RE_NUM_UN = re.compile(r"^\s*(\d+(?:[.,]\d+)?)(\s*)([A-Za-zºΩ%²/]+)\s*$")


def detectar_formato(valor: str | None) -> tuple[str, str | None, bool]:
    """(formato, unidade, espaco) de um valor de atributo."""
    v = (valor or "").strip()
    if not v:
        return "vazio", None, False
    m = _RE_NUM_UN.match(v)
    if m:
        return "numero_unidade", m.group(3), bool(m.group(2))
    if re.fullmatch(r"\d+", v):
        return "inteiro", None, False
    if re.fullmatch(r"\d+[.,]\d+", v):
        return "decimal", None, False
    if len(v) == 1 and v.isalpha():
        return "letra", None, False
    if interpretar_circuito(v) is not None and re.search(r"\d", v) and len(v) <= 8:
        return "circuito", None, False
    return "texto", None, False


def ajustar_valor(a: AtributoModelo, valor: str) -> tuple[str, str | None]:
    """Põe `valor` no formato do modelo. Devolve (valor, aviso)."""
    v = str(valor).strip()
    if a.formato == "numero_unidade" and a.unidade:
        if re.fullmatch(r"\d+(?:[.,]\d+)?", v):
            return f"{v}{' ' if a.espaco else ''}{a.unidade}", f"unidade '{a.unidade}' acrescentada ao valor {v}"
        m = _RE_NUM_UN.match(v)
        if not m:
            return v, f"o modelo usa número com unidade (ex.: {a.exemplo!r}); recebi {v!r}"
        if m.group(3).casefold() != a.unidade.casefold():
            return v, f"o modelo usa a unidade '{a.unidade}'; recebi '{m.group(3)}'"
    elif a.formato == "inteiro" and not re.fullmatch(r"\d+", v):
        return v, f"o modelo usa número inteiro (ex.: {a.exemplo!r}); recebi {v!r}"
    elif a.formato == "letra" and not (len(v) == 1 and v.isalpha()):
        return v, f"o modelo usa uma letra (ex.: {a.exemplo!r}); recebi {v!r}"
    return v, None
