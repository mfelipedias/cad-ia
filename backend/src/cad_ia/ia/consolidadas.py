"""Ferramentas CONSOLIDADAS: a apresentação das ferramentas do registro para a IA (modo agente) e o MCP.

As ~59 ferramentas do registro custavam 12 a 28 mil caracteres de definição por ida ao modelo. Aqui
elas viram poucas ferramentas (`consultar`, `selecao`, `editar`, `geometria`, `desenhar`, `eletrica`,
`script`, `ver`) com `operacao` + `dados`; a descrição tem UMA linha por operação (nome + campos, `*` =
obrigatório), no formato do autocad-mcp (MIT), mas a validação de `dados` continua sendo a dos modelos
pydantic do registro: em erro, a resposta traz os campos esperados.

É só uma camada de apresentação: o registro, os nomes antigos (a interface web chama
`POST /api/.../ferramentas/{nome}`) e o roteiro dos testes seguem iguais. `Catalogo.obter(nome)` aceita
os dois tipos de nome.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, Ferramenta

# operação (= nome da ferramenta do registro) -> ferramenta consolidada
GRUPOS: dict[str, tuple[str, ...]] = {
    "consultar": (
        "consultar_regiao", "buscar", "obter_entidade", "objetos_na_area", "descrever_objeto", "listar_camadas",
        "listar_blocos", "listar_estilos", "pontos_notaveis", "contar", "contar_semelhantes", "medir", "ver_rascunho", "anotar",
        "listar_modelos", "conferir_legenda", "achar_rotulo",
    ),
    "selecao": ("selecionar", "combinar_selecao"),
    "editar": (
        "apagar", "mover", "copiar", "girar", "alterar_propriedades", "alterar_atributos", "alterar_texto", "espelhar",
        "escalar", "matriz_retangular", "matriz_polar", "offset", "aparar", "estender", "concordar", "editar_vertices",
        "combinar_propriedades", "padronizar_textos", "substituir_bloco", "desfazer_operacao", "renomear_camada",
        "mesclar_camadas", "propriedades_camada", "apagar_camada", "renomear_bloco", "limpar_nao_usados",
        "alterar_estilo_texto", "cotar", "hachurar",
    ),
    "geometria": ("aproximar", "afastar", "alinhar", "deslocar", "distribuir", "medir_distancia", "grudar"),
    "desenhar": ("inserir_bloco", "posicionar_junto", "desenhar_linha", "desenhar_polilinha", "desenhar_circulo", "desenhar_arco", "escrever_texto",
                 "inserir_modelo", "desenhar_percurso", "gerar_legenda"),
    "script": ("executar_script", "consultar_com_script"),
    "ver": ("ver_regiao",),
}
ONDE_FICA: dict[str, str] = {op: g for g, ops in GRUPOS.items() for op in ops}  # operação -> ferramenta que a contém
INTRODUCAO = {
    "consultar": "Lê o desenho (versão base). Consultas por área/busca criam um conjunto (S1...) e devolvem resumo + amostra.",
    "selecao": "Cria/combina conjuntos sem handles: S1, G12 (grupo), F2 (folha), muro (referência). Valem em `selecao`.",
    "editar": "Edita (entra no rascunho; nada é gravado). Alvo: dados.selecao='S1' (ou handles, até 50; omitidos nas linhas). Retorna `checagem`; com_previa=true junta a imagem.",
    "geometria": "Conta de geometria em código. Alvo: selecao/handles (omitidos); agrupar=false desliga o rótulo junto; levar_conexoes só se pedido (leva pontas de eletroduto); referência: conjunto, handle, camada ou 'y=9'.",
    "desenhar": "Cria entidades (siga o padrão do vizinho: bloco, camada, rotação). Pontos [x, y]. Modelo do tipo na ficha: inserir_modelo/desenhar_percurso, não inserir_bloco/polilinha.",
    "eletrica": "Projeto elétrico (NBR 5410): contas, quadro, verificações, numeração de circuitos.",
    "script": "Python/ezdxf em sandbox: consultar_com_script (ler/contar; fica AQUI, não em consultar) e, em último recurso, executar_script (única operação da proposta).",
    "ver": "Imagem da região com o rascunho por cima (só se a checagem acusar algo ou a posição for nova).",
}
# dica de 1 linha só onde o nome + campos não bastam
DICAS = {
    "mover": "dx,dy ou de→para", "copiar": "dx,dy ou de→para", "aproximar": "folga; lado=atual|oposto; modo=cada_um|rigido",
    "afastar": "o mínimo sem sobrepor; direcao leste|oeste|norte|sul|graus", "alinhar": "eixo x|y|paralelo", "deslocar": "direcao perpendicular|ao_longo|afastando|aproximando",
    "alterar_atributos": "atributos {TAG: valor}", "combinar_selecao": "(base+uniao)∩intersecao−menos, depois filtros",
    "selecionar": "marcacao M1 ou x0..y1; modo janela|cruzando",
    "buscar": "* e ? nos nomes; texto inclui atributos",
}
_OCULTOS = {"com_previa", "agrupar", "levar_conexoes"}  # em toda edição: dito uma vez na introdução
_ALVO = {"handles", "selecao"}  # alvo de quase toda edição: dito uma vez na introdução (a linha só traz o resto)


class EntradaConsolidada(BaseModel):
    operacao: str = Field(description="nome da operação (lista na descrição)")
    dados: dict[str, Any] = Field(default_factory=dict, description="campos da operação")


def _campos(f: Ferramenta) -> str:
    esquema = f.schema()
    obrig = set(esquema.get("required", []))
    props = esquema.get("properties", {})
    # só omite o alvo quando a operação aceita `selecao` (o resto, ex. `aparar`, mostra o que tem)
    ocultos = _OCULTOS | (_ALVO if "selecao" in props and "handles" in props else set())
    return ",".join(f"{k}{'*' if k in obrig else ''}" for k in props if k not in ocultos)


def _linha(f: Ferramenta) -> str:
    dica = DICAS.get(f.nome)
    return f"{f.nome}({_campos(f)})" + (f": {dica}" if dica else "")


def _campos_detalhados(f: Ferramenta) -> str:
    """Campos esperados com tipo, para a mensagem de erro de validação."""
    esquema = f.schema()
    obrig = set(esquema.get("required", []))
    partes = []
    for k, v in esquema.get("properties", {}).items():
        if k in _OCULTOS:
            continue
        tipo = v.get("type") or "|".join(x.get("type", "?") for x in v.get("anyOf", []) if x.get("type") != "null") or "?"
        if v.get("enum"):
            tipo = "|".join(map(str, v["enum"]))
        partes.append(f"{k}{'*' if k in obrig else ''}: {tipo}")
    return "; ".join(partes)


class FerramentaConsolidada(Ferramenta):
    """Ferramenta do modelo (`operacao` + `dados`) que delega para a do registro, validando `dados` com o
    modelo pydantic dela. O retorno é o da ferramenta original (com `checagem` e imagem, se houver)."""

    def __init__(self, nome: str, operacoes: dict[str, Ferramenta]) -> None:
        self.operacoes = operacoes
        enum = list(operacoes)
        linhas = "\n".join(_linha(f) for f in operacoes.values())
        super().__init__(
            nome=nome,
            descricao=f"{INTRODUCAO.get(nome, '')}\n{linhas}",
            modelo_entrada=EntradaConsolidada,
            funcao=self._executar,
            edita=any(f.edita for f in operacoes.values()),
            grupo=next(iter(operacoes.values())).grupo,
        )
        self._enum = enum

    def schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "operacao": {"type": "string"},  # os nomes estão na descrição (um enum repetiria ~1,5 mil caracteres)
                "dados": {"type": "object"},
            },
            "required": ["operacao"],
        }

    def chamar(self, ctx: Contexto, argumentos: dict) -> dict:
        args = dict(argumentos or {})
        op = args.pop("operacao", None) or args.pop("op", None)
        if "dados" in args and isinstance(args["dados"], dict):
            dados = args.pop("dados")
            dados = {**args, **dados}  # campos soltos na raiz também valem
        elif isinstance(args.get("dados"), str):  # o modelo mandou o JSON em texto
            try:
                dados = json.loads(args.pop("dados"))
            except ValueError:
                raise ErroFerramenta("'dados' precisa ser um objeto JSON com os campos da operação") from None
            dados = {**args, **dados}
        else:
            args.pop("dados", None)
            dados = args  # sem 'dados': o resto dos campos soltos é a operação
        if not op:
            raise ErroFerramenta(f"informe 'operacao': {', '.join(self.operacoes)}")
        f = self.operacoes.get(str(op))
        if f is None:
            onde = ONDE_FICA.get(str(op))
            dica = f"; '{op}' fica em `{onde}` (chame a ferramenta {onde} com operacao='{op}')" if onde and onde != self.nome else ""
            raise ErroFerramenta(f"operação '{op}' desconhecida em {self.nome}{dica}; use: {', '.join(self.operacoes)}")
        try:
            return f.chamar(ctx, dados)
        except ValidationError as e:
            erros = "; ".join(
                f"{'.'.join(str(p) for p in err.get('loc', ())) or '(raiz)'}: {err.get('msg')}" for err in e.errors()[:6]
            )
            raise ErroFerramenta(f"dados inválidos para {f.nome}: {erros}. Campos: {_campos_detalhados(f)}") from None

    def _executar(self, ctx: Contexto, entrada: Any) -> dict:  # pragma: no cover - `chamar` já delega
        return self.chamar(ctx, entrada.model_dump())


def consolidar(todas: dict[str, Ferramenta]) -> dict[str, Ferramenta]:
    """Ferramentas consolidadas a partir do registro. Ferramenta sem grupo definido: elétrica -> `eletrica`;
    edita -> `editar`; senão `consultar` (ferramenta nova nunca fica de fora)."""
    mapa: dict[str, str] = {op: g for g, ops in GRUPOS.items() for op in ops}
    grupos: dict[str, dict[str, Ferramenta]] = {g: {} for g in (*GRUPOS, "eletrica")}
    for nome, f in todas.items():
        g = mapa.get(nome)
        if g is None:
            g = "eletrica" if getattr(f, "grupo", "cad") == "eletrica" else ("editar" if f.edita else "consultar")
        grupos[g][nome] = f
    # a ordem das operações dentro do grupo segue GRUPOS (depois as novas)
    saida: dict[str, Ferramenta] = {}
    for g, ops in grupos.items():
        if not ops:
            continue
        ordem = [o for o in GRUPOS.get(g, ()) if o in ops] + [o for o in ops if o not in GRUPOS.get(g, ())]
        saida[g] = FerramentaConsolidada(g, {o: ops[o] for o in ordem})
    return saida


def tamanho(consolidadas: dict[str, Ferramenta]) -> int:
    """Caracteres das definições (nome + descrição + esquema), na mesma medida de `catalogo.tamanho_definicoes`."""
    return sum(
        len(json.dumps({"type": "function", "function": {"name": f.nome, "description": f.descricao, "parameters": f.schema()}}, ensure_ascii=False))
        for f in consolidadas.values()
    )


