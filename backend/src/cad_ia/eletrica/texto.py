"""Normalização de nomes e interpretação de valores escritos em plantas (pt-BR)."""

from __future__ import annotations

import math
import re
import unicodedata


def sem_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def normalizar(s: str | None) -> str:
    """Forma usada pelos regex do catálogo: maiúsculas, sem acento, separadores (_ - . / \\ espaço)
    viram um espaço só. Ex.: 'Tomada_Média-2P+T' -> 'TOMADA MEDIA 2P+T'."""
    s = sem_acentos(s or "").upper()
    s = re.sub(r"[\s_\-./\\]+", " ", s)
    return s.strip()


def numero_br(txt: str, milhar_com_ponto: bool = True) -> float | None:
    """'1,5' -> 1.5; '1.500' -> 1500 (se milhar_com_ponto); '1.500,25' -> 1500.25; '2.5' -> 2.5."""
    t = (txt or "").strip().replace(" ", "")
    if not t or not re.fullmatch(r"\d+(?:[.,]\d+)*", t):
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        t = t.replace(",", "") if t.count(",") > 1 else t.replace(",", ".")
    elif "." in t:
        partes = t.split(".")
        if len(partes) > 2 or (milhar_com_ponto and len(partes[1]) == 3):
            t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def formatar_br(valor: float | None, casas: int = 2) -> str:
    """Número com vírgula decimal, sem separador de milhar (para CSV/Excel pt-BR)."""
    if valor is None or (isinstance(valor, float) and math.isnan(valor)):
        return ""
    return f"{valor:.{casas}f}".replace(".", ",")


# ---------------------------------------------------------------- potência

_NUM = r"\d+(?:[.,]\d+)*"
_RE_POT_VALOR = re.compile(
    rf"^\s*(?:(?P<qtd>\d+)\s*[X×]\s*)?(?P<num>{_NUM})\s*(?P<un>K?VA|K?W)?\s*$", re.IGNORECASE
)
_RE_POT_TEXTO = re.compile(
    rf"(?<![\w.,])(?:(?P<qtd>\d+)\s*[X×]\s*)?(?P<num>{_NUM})\s*(?P<un>K?VA|K?W)(?![A-Z0-9])",
    re.IGNORECASE,
)


def _montar_potencia(m: re.Match, unidade_padrao: str) -> tuple[float, str] | None:
    valor = numero_br(m.group("num"))
    if valor is None:
        return None
    un = (m.group("un") or unidade_padrao).upper()
    if un.startswith("K"):
        valor *= 1000.0
        un = un[1:]
    if m.group("qtd"):
        valor *= int(m.group("qtd"))
    return valor, un


def interpretar_potencia(valor: str | None, unidade_padrao: str = "VA") -> tuple[float, str] | None:
    """Valor de atributo de potência: '100', '100VA', '5400 W', '1,5kW', '2x40W' -> (valor, 'VA'|'W')."""
    if not valor:
        return None
    m = _RE_POT_VALOR.match(sem_acentos(valor).strip())
    return _montar_potencia(m, unidade_padrao) if m else None


def potencia_em_texto(texto: str | None) -> tuple[float, str] | None:
    """Potência num texto livre; exige unidade explícita ('300VA', '1500 W')."""
    if not texto:
        return None
    m = _RE_POT_TEXTO.search(sem_acentos(texto))
    return _montar_potencia(m, "VA") if m else None


# ---------------------------------------------------------------- circuito

_RE_CIRC = re.compile(
    r"^(?:(?P<quadro>Q[A-Z0-9]*|CD[A-Z0-9]*)\s*[-./:]\s*)?"
    r"(?:C(?:IRC(?:UITO)?|KT|IR)?\.?\s*)?(?:N[O°]?\.?\s*)?[-.:#]?\s*"
    r"(?P<n>\d{1,3}[A-Z]?)$"
)


def interpretar_circuito(valor: str | None) -> tuple[str | None, str] | None:
    """'3', 'C3', 'C-3', 'CIRC. 3', 'QD1-3' -> (quadro|None, '3'). Zeros à esquerda caem ('03' -> '3')."""
    if valor is None:
        return None
    v = sem_acentos(str(valor)).upper().strip()
    if not v:
        return None
    m = _RE_CIRC.match(v)
    if not m:
        return None
    n = m.group("n")
    digitos = re.match(r"\d+", n).group(0)
    n = str(int(digitos)) + n[len(digitos):]
    return m.group("quadro"), n


# corrente, tensão, seção e comprimentos: '20 A', '220V', '2,5 mm²', '#2,5', '3,20 m' não são circuito
_RE_OUTRAS_GRANDEZAS = re.compile(r"#\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:A|V|MM2|MM²|MM|M2|M²|M|CM|KV|HZ)(?![A-Z0-9])")


def circuito_em_texto(texto: str | None) -> tuple[str | None, str] | None:
    """Circuito num texto livre perto do símbolo. Aceita '3', 'C3', '-3-', '(3)', '3 - 300VA' e
    linhas de MTEXT; ignora letras de comando soltas ('a'). Rejeita textos com dois números."""
    if not texto:
        return None
    for linha in re.split(r"[\r\n]+|\\P", texto):
        limpa = _RE_POT_TEXTO.sub(" ", sem_acentos(linha).upper())
        limpa = _RE_OUTRAS_GRANDEZAS.sub(" ", limpa)
        limpa = limpa.strip(" -–()[]{}:;,|/")
        if not limpa:
            continue
        # em texto livre o número é só dígitos ('20A' perto de tomada é corrente, não circuito)
        r = interpretar_circuito(limpa)
        if r and r[1].isdigit():
            return r
        tokens = [t.strip("-–()[]{}:;,|/") for t in limpa.split()]
        tokens = [t for t in tokens if t and not re.fullmatch(r"[A-Z]", t)]
        if len(tokens) == 1:
            r = interpretar_circuito(tokens[0])
            if r and r[1].isdigit():
                return r
    return None


# ---------------------------------------------------------------- fases e tensão

_MAPA_FASE = {"A": "A", "B": "B", "C": "C", "R": "A", "S": "B", "T": "C", "L1": "A", "L2": "B", "L3": "C"}


def interpretar_fases(valor: str | None) -> list[str] | None:
    """'A', 'R', 'A+B', 'RS', 'ABC', 'L1-L2', 'B/C' -> ['A'], ['A'], ['A','B'], ... (R/S/T = A/B/C)."""
    if not valor:
        return None
    v = sem_acentos(valor).upper().strip()
    v = re.sub(r"^(FASES?|F)\s*[:=]?\s*", "", v)
    pedacos = [p for p in re.split(r"[\s+,/;\-]+", v) if p]
    fases: list[str] = []
    for p in pedacos:
        if p in _MAPA_FASE:
            fases.append(_MAPA_FASE[p])
        elif re.fullmatch(r"(L[123])+", p):
            fases += [_MAPA_FASE[x] for x in re.findall(r"L[123]", p)]
        elif re.fullmatch(r"[ABC]{2,3}|[RST]{2,3}", p):
            fases += [_MAPA_FASE[x] for x in p]
        else:
            return None
    fases = sorted(set(fases))
    return fases or None


def interpretar_tensao(valor: str | None) -> float | None:
    """'220', '220V', '127 V' -> 220.0 / 127.0."""
    if not valor:
        return None
    m = re.fullmatch(r"\s*(\d{2,3})\s*V?\s*", sem_acentos(valor).upper())
    return float(m.group(1)) if m else None


def interpretar_secao(valor: str | None) -> float | None:
    """'2,5', '#2,5', '2.5mm²', '6,0 mm2' -> 2.5 / 6.0."""
    if not valor:
        return None
    m = re.fullmatch(r"\s*#?\s*(\d+(?:[.,]\d+)?)\s*(MM2|MM²|MM)?\s*", sem_acentos(valor).upper())
    return numero_br(m.group(1), milhar_com_ponto=False) if m else None


_RE_BITOLA = re.compile(
    r"(?:Ø|⌀|DIAM(?:ETRO)?\.?|DN)\s*(\d+(?:[.,]\d+)?)(?!\s*(?:/|\d|\"|POL\b|''))\s*(MM)?|(\d+(?:[.,]\d+)?)\s*MM\b"
    r"|(\d\s*/\s*\d|\d\s+\d\s*/\s*\d|\d)\s*(?:\"|POL\b|'')",
    re.IGNORECASE,
)


def bitola_em_texto(texto: str | None) -> str | None:
    """Bitola de eletroduto: 'Ø20' -> '20 mm'; 'Ø 3/4\"' -> '3/4\"'; 'ELETRODUTO-25' não (use a camada)."""
    if not texto:
        return None
    m = _RE_BITOLA.search(sem_acentos(texto))
    if not m:
        return None
    if m.group(1) or m.group(3):
        n = numero_br(m.group(1) or m.group(3), milhar_com_ponto=False)
        return f"{formatar_br(n, 0) if n == int(n) else formatar_br(n, 1)} mm" if n else None
    return re.sub(r"\s+", " ", m.group(4)).replace(" /", "/").replace("/ ", "/") + '"'


def bitola_na_camada(camada: str) -> str | None:
    """'ELETRODUTO-25', 'ELE_DUTO_32MM', 'ELET Ø20' -> '25 mm'... (número de 2 dígitos no fim)."""
    b = bitola_em_texto(camada)
    if b:
        return b
    m = re.search(r"(?<!\d)(16|20|25|32|40|50|60|75|85|100)(?!\d)\s*(MM)?\s*$", sem_acentos(camada).upper())
    return f"{m.group(1)} mm" if m else None
