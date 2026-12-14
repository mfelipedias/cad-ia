"""Nível 0 (sem IA): uma gramática pequena e CONSERVADORA de comandos de edição sobre a seleção.

Regra de ouro (a mesma do antigo atalho de apagar): a frase INTEIRA tem de ser reconhecida. Qualquer palavra que a
gramática não preveja (um qualificador como "só", "menos", "depois", um tipo que a seleção não confirma, uma unidade
que falta, uma camada que não existe...) devolve `None` e o pedido segue para a IA (Nível 1). Pergunta (`?`) nunca
é comando.

Comandos reconhecidos (cada um vira um programa curto contra a API `cad`, executado pelo MESMO executor do plano,
com a mesma checagem e a mesma resposta; ver `plano.rodar_comando`):

- apagar:            "apague", "apaga isso", "exclua tudo aqui", "tire isso aqui"...
- mover por medida:  "mova isso 30 cm para a direita", "move pra cima 50cm", "empurra esses 15 cm pra esq",
                     "sobe 20 cm", "desce isso 1 m" (mm, cm e m, convertidos pela unidade do desenho)
- copiar por medida: "copie esta tomada 1 metro para a esquerda"
- mover/copiar com seta (exatamente uma marcação, de seta, e o texto é só o verbo): "mova", "mova isso pra cá",
                     "mova esta tomada até onde a seta aponta", "copie pra cá"
- girar:             "gira 90", "gire isso 45 graus", "gira 90 graus no sentido horário" (sem sentido = anti-horário,
                     a convenção do CAD)
- camada:            "passe isso para a camada ELE-TUE" (a camada TEM de existir no desenho)
- circuito:          "muda pro circuito 5" (só se o atributo do circuito é conhecido pelo índice e TODOS os itens
                     selecionados são símbolos com esse atributo)
- legenda:           "gera a legenda aqui" (UMA marcação de área, vazia: a legenda nasce no canto dela) e "confere a
                     legenda" (só responde, sem proposta); ver `reconhecer_legenda`

Objetos aceitos: "isso", "aqui", "tudo", "esses itens", "o que está marcado"... e, com conferência, "esta tomada",
"os interruptores", "esses pontos de luz", "os textos": o nome do tipo só vale se TODOS os itens selecionados forem
daquele tipo (senão há filtro implícito e quem decide é a IA).

Tolerante a: maiúsculas, falta de acento, "por favor/pf/pfv", "pode", abreviações (cm, mm, m, mt, dir, esq, pra,
pro, p/), vírgula decimal.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

ATALHO_TIPOS = ("retangulo", "nuvem", "livre", "circulo", "elipse")
MAX_ITENS_CONFERIDOS = 3000


def _ascii(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento, vírgula decimal vira ponto, pontuação vira espaço, espaços colapsados."""
    t = _ascii(texto)
    t = re.sub(r"(?<=\d),(?=\d)", ".", t)
    t = re.sub(r"[^a-z0-9. ]+", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------- peças da gramática

_PRE = r"(?:(?:por favor|pf|pfv|favor|pode|poderia|vc pode|voce pode|ei|oi) )*"
_POS = r"(?: (?:por favor|pf|pfv|valeu|vlw|obrigado|obrigada|obg|ok))*"

_GEN = (
    r"(?:isso|isto|disso|disto|daqui|aqui|tudo|isso aqui|isto aqui|isso ai|tudo aqui|tudo isso|tudo isto|tudo ai|tudo daqui|tudo dentro|"
    r"tudo que esta aqui|o que esta aqui|o que esta marcado|o que marquei|this|it|all|everything)"
)
_ART = r"(?:o|a|os|as|esse|essa|esses|essas|este|esta|estes|estas|aquele|aquela|aqueles|aquelas)"
_SUB = (
    r"(?:item|itens|objeto|objetos|elemento|elementos|parte|trecho|area|selecao|selecionado|selecionados|"
    r"marcado|marcados|marcada|marcadas)"
)
_TIPO = (
    r"(?P<tipo>tomadas?|tugs?|tues?|interruptor|interruptores|pontos? de luz|luminarias?|lampadas?|textos?)"
)
_LOC = r"(?: (?:d|n)(?:est[ae]|ess[ae]|[ao]) (?:area|marcacao|selecao|retangulo|circulo))?"
_OBJ = rf"(?:{_GEN}|(?:{_ART} )?(?:{_SUB}|{_TIPO})(?: marcad[oa]s?)?{_LOC})"

_NUM = r"(?P<n>\d+(?:\.\d+)?)"
_UNID = r"(?P<u>mm|milimetros?|cm|centimetros?|m|mts?|metros?)"
_DIST = rf"(?:em )?{_NUM} ?{_UNID}"
_DIR = r"(?:(?:para|pra|pro|p|a|pelo) )?(?:a |o )?(?:lado )?(?P<dir>direita|dir|esquerda|esq|cima|alto|baixo)"


def _renomear(padrao: str) -> str:
    """Segunda ocorrência da mesma peça no padrão: grupos com sufixo 2 (o `re` não aceita nomes repetidos)."""
    return re.sub(r"\(\?P<(\w+)>", lambda m: f"(?P<{m[1]}2>", padrao)


_MEDIDA = rf"(?:{_DIST} {_DIR}|{_renomear(_DIR)} {_renomear(_DIST)})"

_V_APAGAR = (
    r"(?:apague|apaga|apagar|exclua|exclui|excluir|delete|deleta|deletar|remova|remove|remover|tire|tira|tirar|"
    r"elimine|elimina|eliminar|del)"
)
_V_MOVER = (
    r"(?:mova|move|mover|desloque|desloca|deslocar|empurre|empurra|empurrar|puxe|puxa|puxar|arraste|arrasta|arrastar|"
    r"leve|leva|levar|ande|anda|manda|mande|joga|jogue|jogar|transfira|transfere)"
)
_V_SOBE = r"(?:sobe|suba|subir|levanta|levante|eleva|eleve)"
_V_DESCE = r"(?:desce|desca|descer|abaixa|abaixe|rebaixa|rebaixe)"
_V_COPIAR = r"(?:copie|copia|copiar|duplique|duplica|duplicar|clone|clona|clonar)"
_V_GIRAR = r"(?:gire|gira|girar|rotacione|rotaciona|rotacionar|roda|rode|rodar)"
_V_TROCAR = (
    r"(?:troque|troca|trocar|mude|muda|mudar|passe|passa|passar|coloque|coloca|colocar|bote|bota|botar|ponha|poe|"
    r"mande|manda|mandar|jogue|joga|jogar|altere|altera|alterar)"
)

_DESTINO_SETA = (
    r"(?: (?:ate (?:aqui|la|ali|onde a seta aponta|onde aponta a seta|a seta|a ponta da seta|onde a seta mostra)|"
    r"(?:para|pra|pro|p) (?:ca|ca aqui|ai|ali|la|aqui|onde a seta aponta|onde aponta a seta|a seta|a ponta da seta)|"
    r"aqui|ali|la))?"
)


def _ancorar(corpo: str) -> re.Pattern[str]:
    return re.compile(rf"^{_PRE}{corpo}{_POS}$")


# apagar: o objeto é só genérico ou "o/esse/... item/itens/objeto/area/selecao/marcado" (SEM nome de tipo, como
# sempre foi: "apague as tomadas" tem filtro implícito e vai para a IA)
_OBJ_APAGAR = (
    r"(?:isso|isto|aqui|tudo|isso aqui|isto aqui|isso ai|tudo aqui|tudo isso|tudo isto|tudo ai|tudo daqui|tudo dentro|"
    r"tudo que esta aqui|o que esta aqui|o que esta marcado|o que marquei|"
    r"(?:o|os|esse|este|esses|estes|a|as|essa|esta|essas|estas) (?:item|itens|objeto|objetos|elemento|elementos|"
    r"parte|area|trecho|selecao|selecionado|selecionados|marcado|marcados|marcada|marcadas)(?: marcad[oa]s?)?|"
    r"this|it|all|everything)"
)
_RE_APAGAR = _ancorar(rf"{_V_APAGAR}(?: {_OBJ_APAGAR})?")
_RE_MOVER = _ancorar(rf"{_V_MOVER}(?: {_OBJ})? {_MEDIDA}")
_RE_COPIAR = _ancorar(rf"{_V_COPIAR}(?: {_OBJ})? {_MEDIDA}")
_RE_VERTICAL = _ancorar(rf"(?:(?P<sobe>{_V_SOBE})|(?P<desce>{_V_DESCE}))(?: {_OBJ})? {_DIST}")
_RE_GIRAR = _ancorar(
    rf"{_V_GIRAR}(?: {_OBJ})? (?:em )?(?P<a>\d+(?:\.\d+)?)(?: ?(?:graus?|deg))?"
    r"(?: (?:no sentido )?(?P<sent>anti horario|antihorario|anti horaria|horario|horaria))?"
)
_RE_MOVER_SETA = _ancorar(rf"{_V_MOVER}(?: {_OBJ})?{_DESTINO_SETA}")
_RE_COPIAR_SETA = _ancorar(rf"{_V_COPIAR}(?: {_OBJ})?{_DESTINO_SETA}")
_RE_CAMADA = _ancorar(
    rf"{_V_TROCAR}(?: {_OBJ})? (?:(?:para|pra|pro|na|em) )?(?:a )?camada (?:(?:para|pra|na|em|de nome|chamada) )?(?P<nome>[a-z0-9._ ]+?)"
)
_RE_CAMADA_B = _ancorar(
    rf"{_V_TROCAR} a camada(?: {_OBJ})? (?:para|pra|pro|na|em) (?:a camada )?(?P<nome>[a-z0-9._ ]+?)"
)
_VAL_CIRC = r"(?P<v>\d{1,3}[a-z]?)"
_RE_CIRCUITO = _ancorar(
    rf"{_V_TROCAR}(?: {_OBJ})? (?:para|pra|pro|no|na|ao) (?:o |a )?circuito (?:(?:n|no|numero|num|n o) )?{_VAL_CIRC}"
)
_RE_CIRCUITO_B = _ancorar(
    rf"{_V_TROCAR} (?:o |a )?circuito(?: {_OBJ})? (?:para|pra|pro) (?:o |a |circuito )?(?:(?:n|no|numero|num) )?{_VAL_CIRC}"
)


# ---------------------------------------------------------------- entradas e saída


@dataclass
class Descricao:
    """O que a conferência de tipo/atributo precisa saber de uma entidade."""

    tipo: str  # TEXT, INSERT...
    bloco: str | None = None
    camada: str = ""
    atributos: dict[str, str] = field(default_factory=dict)


@dataclass
class Ambiente:
    """O que o desenho informa (calculado só quando um comando precisa)."""

    fator_m: float | None = None  # metros por unidade do desenho
    camadas: list[str] = field(default_factory=list)
    tag_circuito: str | None = None
    descrever: Callable[[str], Descricao | None] | None = None


@dataclass
class Comando:
    nome: str  # "apagar" | "mover" | "copiar" | "mover_seta" | "copiar_seta" | "girar" | "camada" | "circuito"
    programa: str
    sids: list[str]
    marcas: list[int]  # índices das marcações (M1, M2...) que entraram


def e_comando_apagar(texto: str) -> bool:
    """True só para um comando puro de apagar ("apague", "apagar isso", "delete", "exclua tudo aqui"...).
    Qualquer qualificador ("só os textos", "menos a parede", "a marcação") = False. Pergunta ("apague isso?",
    "pode apagar?") também = False: vai para a IA responder."""
    if "?" in (texto or ""):
        return False
    return bool(_RE_APAGAR.match(normalizar(texto)))


# ---------------------------------------------------------------- conferências

_TIPOS_NOME: list[tuple[re.Pattern[str], Callable[[Descricao], bool]]] = [
    (re.compile(r"^(?:tomadas?|tugs?|tues?)$"), lambda d: bool(d.bloco) and bool(re.search(r"tug|tue|tomada", _ascii(d.bloco or "")))),
    (re.compile(r"^(?:interruptor|interruptores)$"), lambda d: bool(d.bloco) and bool(re.search(r"interrup|switch", _ascii(d.bloco or "")))),
    (re.compile(r"^(?:pontos? de luz|luminarias?|lampadas?)$"), lambda d: bool(d.bloco) and bool(re.search(r"luz|lumin|lamp", _ascii(d.bloco or "")))),
    (re.compile(r"^textos?$"), lambda d: d.tipo in ("TEXT", "MTEXT")),
]


def _tipo_confere(tipo: str, handles: list[str], amb: Ambiente) -> bool:
    if amb.descrever is None or len(handles) > MAX_ITENS_CONFERIDOS:
        return False
    for rx, pred in _TIPOS_NOME:
        if rx.match(tipo):
            return all((d := amb.descrever(h)) is not None and pred(d) for h in handles)
    return False


def _distancia_em_unidades(n: str, u: str, fator_m: float | None) -> float | None:
    if not fator_m or fator_m <= 0:
        return None
    valor = float(n)
    if valor <= 0 or valor > 10_000:
        return None
    por_unidade = 0.001 if u.startswith(("mm", "mili")) else 0.01 if u.startswith(("cm", "centi")) else 1.0
    return round(valor * por_unidade / fator_m, 6)


def _num(v: float) -> str:
    return repr(round(float(v), 6))


def _seletor(sids: list[str]) -> str:
    return " | ".join(f'cad.sel("{s}")' for s in sids)


def _areas_validas(marcacoes: list, pre: list) -> list | None:
    """Toda marcação é de área, sem texto, e selecionou algo: devolve as pré-seleções (senão None)."""
    if not pre or len(pre) != len(marcacoes):
        return None
    if any(m.tipo not in ATALHO_TIPOS or getattr(m, "texto", None) for m in marcacoes):
        return None
    if any(not p.sid or not p.handles for p in pre):
        return None
    return pre


def _handles(pre: list) -> list[str]:
    return list(dict.fromkeys(h for p in pre for h in p.handles))


def _tipo_ok(m: re.Match[str], pre: list, amb: Ambiente) -> bool:
    tipo = m.groupdict().get("tipo")
    return tipo is None or _tipo_confere(tipo, _handles(pre), amb)


def reconhecer(texto: str, marcacoes: list, pre: list | None, amb: Ambiente | Callable[[], Ambiente], ajuste: bool = False) -> Comando | None:
    """`Comando` quando a frase inteira é um comando da gramática e a seleção confirma o que ela diz; senão None.
    `pre` = pré-seleções das marcações (`contexto.preselecionar`); `amb` pode ser uma função (o ambiente só é
    calculado se algum comando precisar dele)."""
    if ajuste or not texto or "?" in texto or not marcacoes or not pre:
        return None
    t = normalizar(texto)
    if not t:
        return None
    cache: dict[str, Ambiente] = {}

    def ambiente() -> Ambiente:
        if "a" not in cache:
            cache["a"] = amb() if callable(amb) else amb
        return cache["a"]

    # ---- com seta: exatamente uma marcação, de seta, e o texto é só o verbo
    if len(marcacoes) == 1 and marcacoes[0].tipo == "seta":
        m_seta, p = marcacoes[0], pre[0]
        if len(p.handles) == 0 or not p.sid or getattr(m_seta, "texto", None) or len(m_seta.pontos) < 2:
            return None
        for rx, nome in ((_RE_MOVER_SETA, "mover_seta"), (_RE_COPIAR_SETA, "copiar_seta")):
            m = rx.match(t)
            if m is None:
                continue
            if not _tipo_ok(m, [p], ambiente()):
                return None
            (x0, y0), (x1, y1) = m_seta.pontos[0], m_seta.pontos[1]
            if abs(x1 - x0) < 1e-9 and abs(y1 - y0) < 1e-9:
                return None
            s = f'cad.sel("{p.sid}")'
            if nome == "mover_seta":
                prog = f"cad.mover({s}, de=[{_num(x0)}, {_num(y0)}], para=[{_num(x1)}, {_num(y1)}])\n"
            else:
                prog = f"cad.copiar({s}, dx={_num(x1 - x0)}, dy={_num(y1 - y0)})\n"
            return Comando(nome, prog, [p.sid], [p.indice])
        return None

    areas = _areas_validas(marcacoes, pre)
    if areas is None:
        return None
    sids = [p.sid for p in areas]
    marcas = [p.indice for p in areas]
    s = _seletor(sids)

    def feito(nome: str, programa: str) -> Comando:
        return Comando(nome, programa, sids, marcas)

    if _RE_APAGAR.match(t):
        return feito("apagar", f"cad.apagar({s})\n")

    for rx, nome in ((_RE_MOVER, "mover"), (_RE_COPIAR, "copiar")):
        m = rx.match(t)
        if m:
            d = _distancia_em_unidades(m["n"] or m["n2"], m["u"] or m["u2"], ambiente().fator_m)
            if d is None or not _tipo_ok(m, areas, ambiente()):
                return None
            dx, dy = {"direita": (d, 0), "dir": (d, 0), "esquerda": (-d, 0), "esq": (-d, 0),
                      "cima": (0, d), "alto": (0, d), "baixo": (0, -d)}[m["dir"] or m["dir2"]]
            func = "mover" if nome == "mover" else "copiar"
            return feito(nome, f"cad.{func}({s}, dx={_num(dx)}, dy={_num(dy)})\n")

    m = _RE_VERTICAL.match(t)
    if m:
        d = _distancia_em_unidades(m["n"], m["u"], ambiente().fator_m)
        if d is None:
            return None
        return feito("mover", f"cad.mover({s}, dx=0.0, dy={_num(d if m['sobe'] else -d)})\n")

    m = _RE_GIRAR.match(t)
    if m:
        ang = float(m["a"])
        if not 0 < ang <= 360 or not _tipo_ok(m, areas, ambiente()):
            return None
        if (m["sent"] or "").endswith(("horario", "horaria")) and not (m["sent"] or "").startswith("anti"):
            ang = -ang
        return feito("girar", f"cad.girar({s}, {_num(ang)})\n")

    for rx in (_RE_CAMADA, _RE_CAMADA_B):
        m = rx.match(t)
        if m:
            achadas = [c for c in ambiente().camadas if normalizar(c) == m["nome"].strip()]
            if len(achadas) != 1 or not _tipo_ok(m, areas, ambiente()):
                continue
            return feito("camada", f"cad.propriedades({s}, camada={achadas[0]!r})\n")

    m = _RE_CIRCUITO.match(t) or _RE_CIRCUITO_B.match(t)
    if m:  # (as duas formas não se sobrepõem: a segunda exige "circuito" antes do objeto)
        amb_ = ambiente()
        tag = amb_.tag_circuito
        if not tag or not tag.isidentifier() or amb_.descrever is None or not _tipo_ok(m, areas, amb_):
            return None
        hs = _handles(areas)
        if len(hs) > MAX_ITENS_CONFERIDOS:
            return None
        for h in hs:
            d = amb_.descrever(h)
            if d is None or d.tipo != "INSERT" or tag not in d.atributos:
                return None
        return feito("circuito", f"cad.atributos({s}, {tag}={m['v'].upper()!r})\n")
    return None


# ---------------------------------------------------------------- legenda (modelos do projeto)

_V_LEG_GERAR = r"(?:gere|gera|gerar|crie|cria|criar|monte|monta|montar|faca|faz|fazer|insira|insere|inserir|coloque|coloca|colocar)"
_V_LEG_CONFERIR = r"(?:confere|confira|conferir|verifica|verifique|verificar|revisa|revise|revisar|checa|cheque|checar)"
_LOC_LEG = r"(?: (?:aqui|ai|ali|aqui dentro|neste lugar|nesse lugar|(?:nest[ae]|ness[ae]) (?:area|marcacao|retangulo|espaco)))?"
_RE_LEG_GERAR = _ancorar(rf"{_V_LEG_GERAR} (?:a |uma |essa |esta |a nova |uma nova )?legenda{_LOC_LEG}")
_RE_LEG_CONFERIR = _ancorar(rf"{_V_LEG_CONFERIR}(?: se)? (?:a |toda a )?legenda(?: (?:esta )?(?:ok|certa|correta|completa))?")


def reconhecer_legenda(texto: str, marcacoes: list, pre: list | None, ajuste: bool = False) -> Comando | None:
    """Comandos de legenda dos modelos do projeto, também conservadores (frase inteira; `?` nunca):
    - "confere a legenda" -> `print(cad.conferir_legenda())`: só responde, sem proposta;
    - "gera a legenda aqui" -> `cad.gerar_legenda('M1')`, só com UMA marcação de área (retângulo, nuvem ou caneta
      fechada) SEM texto e SEM nada dentro (se há desenho na área, a decisão é da IA).
    Qualquer outra frase ("falta legenda, cria uma aqui", "gera a legenda e confere") vai para a IA."""
    if ajuste or not texto or "?" in texto:
        return None
    t = normalizar(texto)
    if not t:
        return None
    if _RE_LEG_CONFERIR.match(t):
        return Comando("legenda_conferir", "print(cad.conferir_legenda())\n", [], [])
    if _RE_LEG_GERAR.match(t):
        if len(marcacoes) != 1 or marcacoes[0].tipo not in ("retangulo", "nuvem", "livre") or getattr(marcacoes[0], "texto", None):
            return None
        if any(p.handles for p in (pre or [])):
            return None
        return Comando("legenda_gerar", 'cad.gerar_legenda("M1")\n', [], [1])
    return None
