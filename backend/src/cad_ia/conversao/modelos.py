"""Modelos da conversão DWG⇄DXF e da auditoria de fidelidade."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Gravidade = Literal["info", "perda", "grave"]
Veredito = Literal["ok", "perdas", "perdas_graves"]

ROTULO_VEREDITO = {"ok": "ok", "perdas": "perdas", "perdas_graves": "perdas graves"}


class ResumoDesenho(BaseModel):
    """Retrato de um desenho, usado para comparar antes e depois de uma conversão."""

    arquivo: str
    lido_por: str = "ezdxf"  # "ezdxf" (DXF direto) ou "ezdxf via <rota>" (DWG convertido)
    versao_dxf: str | None = None  # AC1032...
    unidades: int | None = None  # $INSUNITS
    total_entidades: int = 0  # model space
    tipos: dict[str, int] = Field(default_factory=dict)  # model space: dxftype -> quantidade
    camadas: dict[str, int] = Field(default_factory=dict)  # tabela de camadas: nome -> entidades no MS
    insercoes: dict[str, int] = Field(default_factory=dict)  # bloco -> INSERTs no MS
    blocos_definidos: list[str] = Field(default_factory=list)  # não anônimos, sem *Model/*Paper
    atributos: dict[str, int] = Field(default_factory=dict)  # "BLOCO|TAG=valor" -> quantidade
    textos: dict[str, int] = Field(default_factory=dict)  # conteúdo (TEXT/MTEXT puro) -> quantidade
    extensao: tuple[float, float, float, float] | None = None  # x0, y0, x1, y1 do model space
    layouts: dict[str, int] = Field(default_factory=dict)  # layout de papel -> entidades
    estilos_texto: dict[str, str] = Field(default_factory=dict)  # estilo -> fonte
    xdata: dict[str, int] = Field(default_factory=dict)  # aplicação (APPID) -> entidades do MS com XDATA
    # assinatura geométrica por entidade do MS ("TIPO:hash" -> quantidade); só em memória
    geometria: dict[str, int] = Field(default_factory=dict, exclude=True)
    avisos: list[str] = Field(default_factory=list)  # avisos da leitura (recover/audit)


class Diferenca(BaseModel):
    categoria: str  # entidades, camadas, blocos, atributos, textos, extensao, layouts, estilos, unidades
    item: str
    antes: str | int | float | None = None
    depois: str | int | float | None = None
    gravidade: Gravidade = "perda"
    detalhe: str = ""


class RelatorioFidelidade(BaseModel):
    a: ResumoDesenho
    b: ResumoDesenho
    veredito: Veredito
    diferencas: list[Diferenca] = Field(default_factory=list)
    resumo: str = ""  # uma linha em português

    def contagem(self, gravidade: Gravidade) -> int:
        return sum(1 for d in self.diferencas if d.gravidade == gravidade)

    def markdown(self, limite: int = 40) -> str:
        from cad_ia.conversao.auditoria import relatorio_markdown

        return relatorio_markdown(self, limite)


class TentativaRota(BaseModel):
    rota: str
    ok: bool
    segundos: float = 0.0
    erro: str | None = None


class RelatorioImportacao(BaseModel):
    origem: str
    destino: str
    formato_origem: Literal["dwg", "dxf"]
    rota: str  # rota usada: "ezdxf" (DXF), "oda", "libredwg", "cadcraft"
    tentativas: list[TentativaRota] = Field(default_factory=list)
    recuperado: bool = False  # o ezdxf precisou de recover/audit para abrir
    avisos: list[str] = Field(default_factory=list)
    auditoria: RelatorioFidelidade | None = None
    segundos: float = 0.0
