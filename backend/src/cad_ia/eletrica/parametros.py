"""Parâmetros elétricos e ajustes por projeto (dados/projetos/<id>/eletrica.json)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from cad_ia.modelos import Caixa

TipoCarga = Literal["iluminacao", "tug", "tue"]
TipoComodo = Literal[
    "sala", "dormitorio", "cozinha", "copa", "copa_cozinha", "area_servico", "lavanderia",
    "banheiro", "varanda", "garagem", "circulacao", "outro",
]


class Parametros(BaseModel):
    """Hipóteses de cálculo. Tudo tem padrão; o projeto sobrescreve o que quiser."""

    unidades: str | None = Field(None, description="Força a unidade do desenho (mm, cm, m) se $INSUNITS estiver errado")
    tensao_fn: float = Field(127.0, description="Tensão fase-neutro (V)")
    tensao_ff: float = Field(220.0, description="Tensão fase-fase (V)")
    fases_quadro: int | None = Field(None, ge=1, le=3, description="Fases disponíveis no quadro (1, 2 ou 3); padrão 3")
    fator_potencia: dict[str, float] = Field(
        default_factory=lambda: {"iluminacao": 1.0, "tug": 0.8, "tue": 1.0},
        description="Fator de potência por tipo de carga (hipótese usual de projeto, não é da NBR 5410)",
    )
    metodo_instalacao: Literal["A1", "A2", "B1", "B2", "C", "D"] = "B1"
    temperatura_ambiente: float = Field(30.0, description="Temperatura ambiente (°C), métodos A1 a C")
    temperatura_solo: float = Field(20.0, description="Temperatura do solo (°C), método D")
    circuitos_agrupados: int = Field(1, ge=1, description="Circuitos no trecho mais carregado (Tabela 42)")
    classe_condutor: Literal[2, 5] = Field(5, description="2 = rígido/encordoado, 5 = flexível (NBR NM 280)")
    origem_queda: Literal["entrega_bt", "transformador_proprio", "transformador_distribuidora", "gerador"] = "entrega_bt"
    limite_queda_terminal_pct: float = Field(4.0, gt=0, le=4.0, description="Limite nos circuitos terminais (≤ 4%)")
    raio_texto_m: float = Field(0.6, gt=0, description="Raio para achar o texto de circuito/potência perto do símbolo (m)")
    habitacao: bool = Field(True, description="Local de habitação (permite circuito misto iluminação+TUG, 9.5.3)")
    fator_demanda: dict[str, float] | None = Field(
        None, description="Fatores de demanda por tipo (iluminacao/tug/tue) conforme a concessionária"
    )
    folga_trajeto: float = Field(1.25, ge=1.0, description="Multiplica o trajeto estimado em planta")
    acrescimo_por_ponto_m: float = Field(1.5, ge=0, description="Descidas/subidas por ponto (m)")
    escala_desenho: float = Field(50.0, gt=0, description="Escala de plotagem (1:N), para altura de textos")
    altura_texto_mm: float = Field(2.5, gt=0, description="Altura dos textos no papel (mm)")
    camada_quadro: str = "ELE-QUADRO-CARGAS"
    camada_textos_circuito: str | None = Field(None, description="Camada dos textos de circuito novos (padrão: a do símbolo)")
    disjuntores: list[float] = Field(default_factory=lambda: [6, 10, 13, 16, 20, 25, 32, 40, 50, 63, 70, 80, 100, 125])
    limite_desequilibrio_pct: float = Field(10.0, description="Critério de projeto para alerta de desequilíbrio")
    regiao: Caixa | None = Field(None, description="Analisa só esta região (coordenadas do desenho)")


class CircuitoAjuste(BaseModel):
    descricao: str | None = None
    tipo: TipoCarga | Literal["misto"] | None = None
    quadro: str | None = None
    fases: list[str] | None = Field(None, description="Fases fixas, ex.: ['A'] ou ['A','B']")
    tensao_v: float | None = None
    comprimento_m: float | None = Field(None, description="Comprimento real até o ponto mais distante (m)")
    disjuntor_a: float | None = Field(None, description="Disjuntor de projeto (para verificar)")
    secao_mm2: float | None = Field(None, description="Seção de projeto (para verificar)")
    metodo_instalacao: Literal["A1", "A2", "B1", "B2", "C", "D"] | None = None
    circuitos_agrupados: int | None = None


class Comodo(BaseModel):
    nome: str
    tipo: TipoComodo = "outro"
    area_m2: float | None = None
    perimetro_m: float | None = None
    contorno: list[tuple[float, float]] | None = Field(None, description="Polígono em coordenadas do desenho")


class AjustesProjeto(BaseModel):
    blocos: dict[str, str | None] = Field(
        default_factory=dict, description="Nome do bloco -> id da categoria; null ou '' = não é elétrico"
    )
    parametros: dict[str, Any] = Field(default_factory=dict)
    circuitos: dict[str, CircuitoAjuste] = Field(default_factory=dict)
    comodos: list[Comodo] = Field(default_factory=list)

    def params(self) -> Parametros:
        return Parametros.model_validate(self.parametros or {})
