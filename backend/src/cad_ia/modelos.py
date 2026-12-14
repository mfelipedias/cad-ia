"""Modelos de dados compartilhados (contrato entre backend, IA, elétrica e frontend).

Mudanças aqui afetam todos os módulos: proponha em docs/notas-de-integracao.md antes de alterar.
Coordenadas são sempre do model space (WCS) do desenho, nas unidades do desenho.
Ângulos em graus.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

Ponto = tuple[float, float]


class Caixa(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class BlocoInfo(BaseModel):
    nome: str
    atributos: dict[str, str] = Field(default_factory=dict)  # TAG -> valor
    escala: tuple[float, float, float] = (1.0, 1.0, 1.0)
    rotacao: float = 0.0


class Entidade(BaseModel):
    """Entidade do desenho serializada. `geometria` segue o formato por tipo em docs/contrato.md."""

    handle: str
    tipo: str  # dxftype: LINE, LWPOLYLINE, CIRCLE, ARC, TEXT, MTEXT, INSERT, HATCH, DIMENSION...
    camada: str
    cor: int | None = None  # ACI; 256 = ByLayer, 0 = ByBlock
    caixa: Caixa | None = None
    geometria: dict[str, Any] = Field(default_factory=dict)
    bloco: BlocoInfo | None = None
    layout: str | None = None  # None = model space; senão, nome da prancha (paper space)


class NovaEntidade(BaseModel):
    """Entidade a criar (sem handle). Para INSERT, preencha `bloco` e geometria.ponto."""

    tipo: str
    camada: str
    cor: int | None = None
    geometria: dict[str, Any] = Field(default_factory=dict)
    bloco: BlocoInfo | None = None
    layout: str | None = None  # None = model space; senão, cria na prancha com esse nome


# ---------------------------------------------------------------- marcação do usuário

TipoMarcacao = Literal["retangulo", "circulo", "elipse", "seta", "livre", "texto", "nuvem"]


class Marcacao(BaseModel):
    id: str
    tipo: TipoMarcacao
    # retangulo: 2 cantos; circulo: [centro, ponto_no_raio]; seta: [origem, ponta];
    # livre/nuvem: traço completo; texto: [posição]
    pontos: list[Ponto]
    texto: str | None = None
    cor: str | None = None  # CSS, só para exibição
    # modo de seleção que o usuário viu na tela (retângulo da esquerda p/ direita = janela,
    # da direita p/ esquerda = cruzando, ou o escolhido no menu); None = regra padrão do backend
    modo: Literal["janela", "cruzando"] | None = None


# ---------------------------------------------------------------- operações e propostas


class OpAdicionar(BaseModel):
    op: Literal["adicionar"] = "adicionar"
    entidade: NovaEntidade


class OpRemover(BaseModel):
    op: Literal["remover"] = "remover"
    handle: str


class OpModificar(BaseModel):
    """Chaves aceitas em `alteracoes`: camada, cor, geometria (parcial, mesmas chaves do tipo),
    atributos (TAG -> valor, só INSERT), texto (TEXT/MTEXT/DIMENSION), tipo_linha (nome ou
    ByLayer/ByBlock), escala_tipo_linha, espessura (centésimos de mm; -1 camada, -2 bloco)."""

    op: Literal["modificar"] = "modificar"
    handle: str
    alteracoes: dict[str, Any]


class OpTransformar(BaseModel):
    """Move/gira/escala um conjunto. Ordem: escala e rotação em torno de `centro`, depois translação.
    Com copiar=True, cria cópias e mantém os originais."""

    op: Literal["transformar"] = "transformar"
    handles: list[str]
    dx: float = 0.0
    dy: float = 0.0
    rotacao: float = 0.0
    escala: float = 1.0
    centro: Ponto | None = None  # padrão: centro da caixa do conjunto
    copiar: bool = False
    # espelha pela reta que passa pelos dois pontos (aplicado depois de escala/rotação, antes de dx/dy)
    espelho: tuple[Ponto, Ponto] | None = None


class OpScript(BaseModel):
    """Edição livre: código Python (ezdxf) executado numa cópia isolada do desenho.
    O script recebe `doc` (ezdxf.Drawing) e `msp`; o que ele mudar vira a diferença da proposta
    (entidades por handle + `Previa.tabelas`). Na prévia e no aceite o mesmo código roda de novo
    sobre a versão (determinístico). Precisa ser a ÚNICA operação da proposta. As ferramentas de
    camadas/blocos/estilos geram OpScript com código fixo (cad_ia.alteracoes.scripts_prontos)."""

    op: Literal["script"] = "script"
    codigo: str
    descricao: str = ""


class OpImportarBiblioteca(BaseModel):
    """Traz para o desenho, se ainda não existirem, os blocos, tipos de linha e camadas de itens da biblioteca
    padrão do programa (ids 'prog:...'). Idempotente; pode vir junto de outras operações (ex.: inserir o bloco
    importado). `fator` = unidades do desenho por mm de papel (escala dos padrões de linha); `camadas` = camadas
    a criar (nome -> cor ACI); `notas` = avisos que a proposta mostra ao usuário."""

    op: Literal["importar_biblioteca"] = "importar_biblioteca"
    itens: list[str]
    fator: float = 1.0
    camadas: dict[str, int] = Field(default_factory=dict)
    notas: list[str] = Field(default_factory=list)


Operacao = Annotated[
    OpAdicionar | OpRemover | OpModificar | OpTransformar | OpScript | OpImportarBiblioteca, Field(discriminator="op")
]


class ModificacaoPrevia(BaseModel):
    antes: Entidade
    depois: Entidade


class Previa(BaseModel):
    """Resultado de simular a proposta sobre a versão base. Entidades novas têm handle 'novo-N'."""

    adicionadas: list[Entidade] = Field(default_factory=list)
    removidas: list[Entidade] = Field(default_factory=list)
    modificadas: list[ModificacaoPrevia] = Field(default_factory=list)
    caixa: Caixa | None = None  # caixa que envolve tudo o que muda (para o zoom da interface)
    # mudanças em tabelas/definições (camadas, estilos, blocos, tipos de linha, cabeçalho), uma
    # frase por item, ex.: "camada renomeada: A → B", "bloco redefinido: TOMADA (12 inserções)"
    tabelas: list[str] = Field(default_factory=list)


StatusProposta = Literal["rascunho", "pendente", "aceita", "rejeitada", "obsoleta"]


class Proposta(BaseModel):
    id: str
    projeto_id: str
    versao_base: int
    descricao: str = ""
    status: StatusProposta = "rascunho"
    criada_em: datetime
    operacoes: list[Operacao] = Field(default_factory=list)
    previa: Previa | None = None
    avisos: list[str] = Field(default_factory=list)
    pedido_id: str | None = None
    versao_resultante: int | None = None  # preenchido ao aceitar


# ---------------------------------------------------------------- projetos e versões


class Projeto(BaseModel):
    id: str
    nome: str
    criado_em: datetime
    formato_original: Literal["dwg", "dxf"]
    arquivo_original: str  # nome do arquivo enviado
    versao_atual: int = 1
    unidades: str | None = None  # "mm", "cm", "m"... (de $INSUNITS)
    extensao: Caixa | None = None
    avisos_importacao: list[str] = Field(default_factory=list)


class Versao(BaseModel):
    numero: int
    criada_em: datetime
    descricao: str
    proposta_id: str | None = None


class Camada(BaseModel):
    nome: str
    cor: int | None = None
    ligada: bool = True
    congelada: bool = False
    travada: bool = False
    quantidade: int = 0  # entidades no model space


class DefinicaoBloco(BaseModel):
    nome: str
    atributos: list[str] = Field(default_factory=list)  # TAGs dos ATTDEF
    quantidade: int = 0  # inserções no model space
    caixa: Caixa | None = None  # caixa da definição, em coordenadas do bloco


# ---------------------------------------------------------------- pedidos à IA

StatusPedido = Literal["em_andamento", "concluido", "erro", "cancelado"]


class NovoPedido(BaseModel):
    texto: str
    marcacoes: list[Marcacao] = Field(default_factory=list)
    regiao: Caixa | None = None  # vista atual da tela (contexto extra)
    provedor: str | None = None  # "claude" | "local"; None = padrão
    proposta_id: str | None = None  # para refinar uma proposta pendente ("muda só isso")
    camadas_ocultas: list[str] = Field(default_factory=list)  # ocultas na tela: fora da seleção
    modo: Literal["plano", "agente", "auto"] | None = None  # força o modo da IA neste pedido; None = o da configuração


class Pedido(BaseModel):
    id: str
    projeto_id: str
    versao_base: int
    texto: str
    marcacoes: list[Marcacao] = Field(default_factory=list)
    regiao: Caixa | None = None
    camadas_ocultas: list[str] = Field(default_factory=list)  # do NovoPedido: fora das seleções
    provedor: str
    provedor_forcado: bool = False  # o usuário escolheu o provedor neste pedido (os dois níveis usam o dele)
    status: StatusPedido = "em_andamento"
    criado_em: datetime
    proposta_id: str | None = None
    resposta: str | None = None  # texto final da IA para o usuário
    erro: str | None = None
    modo: Literal["plano", "agente", "auto"] | None = None  # modo pedido (o usado de fato está em uso.modo)
    # tokens gastos: entrada, entrada_cache, saida, chamadas_modelo, custo_usd (Claude, equivalente API)
    uso: dict[str, Any] | None = None


TipoEvento = Literal["status", "pensamento", "ferramenta", "mensagem", "proposta", "erro", "fim"]


class EventoPedido(BaseModel):
    """Evento do SSE GET /api/pedidos/{id}/eventos. `dados` por tipo em docs/contrato.md."""

    tipo: TipoEvento
    dados: dict[str, Any] = Field(default_factory=dict)
