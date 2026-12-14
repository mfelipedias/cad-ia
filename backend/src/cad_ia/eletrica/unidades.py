"""Unidades do desenho ($INSUNITS) -> metros, com checagem de plausibilidade.

Plantas brasileiras costumam ter $INSUNITS errado (modelo acadiso em mm, desenho em cm ou m).
Por isso, além de converter, avisamos quando o tamanho do desenho fica implausível.
"""

from __future__ import annotations

from cad_ia.eletrica.texto import sem_acentos
from cad_ia.modelos import Caixa

FATORES_M = {
    "um": 1e-6,
    "mm": 0.001,
    "cm": 0.01,
    "dm": 0.1,
    "m": 1.0,
    "km": 1000.0,
    "in": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
    "mi": 1609.344,
}

# Códigos de $INSUNITS (0 = sem unidade)
INSUNITS = {1: "in", 2: "ft", 3: "mi", 4: "mm", 5: "cm", 6: "m", 7: "km", 10: "yd", 13: "um", 14: "dm"}

_SINONIMOS = {
    "milimetro": "mm", "milimetros": "mm", "millimeter": "mm", "millimeters": "mm",
    "centimetro": "cm", "centimetros": "cm", "centimeter": "cm", "centimeters": "cm",
    "decimetro": "dm", "decimetros": "dm", "decimeters": "dm",
    "metro": "m", "metros": "m", "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "quilometro": "km", "quilometros": "km", "kilometer": "km", "kilometers": "km",
    "polegada": "in", "polegadas": "in", "pol": "in", "inch": "in", "inches": "in", '"': "in",
    "pe": "ft", "pes": "ft", "foot": "ft", "feet": "ft",
    "micron": "um", "microns": "um", "micrometro": "um", "µm": "um",
}

# Tamanho plausível (maior lado da extensão, em metros) de uma planta de edificação.
PLAUSIVEL_M = (3.0, 500.0)
PREFERENCIA = ("m", "cm", "mm")  # ordem para adivinhar quando não há unidade declarada


def normalizar_unidade(u: str | int | None) -> str | None:
    if u is None:
        return None
    if isinstance(u, int) or (isinstance(u, str) and u.strip().isdigit()):
        return INSUNITS.get(int(u))
    chave = sem_acentos(str(u)).strip().lower()
    if chave in FATORES_M:
        return chave
    return _SINONIMOS.get(chave)


def fator_para_metros(u: str | int | None) -> float | None:
    n = normalizar_unidade(u)
    return FATORES_M.get(n) if n else None


def _maior_lado(extensao: Caixa | None) -> float | None:
    if extensao is None:
        return None
    d = max(abs(extensao.x1 - extensao.x0), abs(extensao.y1 - extensao.y0))
    return d if d > 0 else None


def resolver_unidades(
    declarada: str | int | None, extensao: Caixa | None = None, forcada: str | None = None
) -> tuple[str, float, list[str]]:
    """Devolve (unidade, fator para metros, avisos). Prioridade: forcada (parâmetro do projeto) >
    declarada ($INSUNITS) > palpite pela extensão do desenho (sempre com aviso)."""
    avisos: list[str] = []
    d = _maior_lado(extensao)

    u = normalizar_unidade(forcada) if forcada else None
    if forcada and not u:
        avisos.append(f"Unidade '{forcada}' dos parâmetros não reconhecida; ignorada.")
    if u:
        return u, FATORES_M[u], avisos

    u = normalizar_unidade(declarada)
    if u:
        if d is not None:
            tamanho = d * FATORES_M[u]
            if not (PLAUSIVEL_M[0] <= tamanho <= PLAUSIVEL_M[1] * 4):
                alternativas = [
                    c for c in PREFERENCIA if c != u and PLAUSIVEL_M[0] <= d * FATORES_M[c] <= PLAUSIVEL_M[1]
                ]
                dica = f" Parece estar em {' ou '.join(alternativas)}." if alternativas else ""
                avisos.append(
                    f"Unidade declarada '{u}' dá um desenho de {tamanho:.3g} m de lado, o que não parece "
                    f"uma planta.{dica} Se estiver errada, informe 'unidades' nos parâmetros elétricos."
                )
        return u, FATORES_M[u], avisos

    if d is not None:
        for c in PREFERENCIA:
            if PLAUSIVEL_M[0] <= d * FATORES_M[c] <= PLAUSIVEL_M[1]:
                avisos.append(
                    f"Desenho sem unidade declarada; supondo '{c}' pelo tamanho ({d:.4g} unidades). "
                    "Confirme em 'unidades' nos parâmetros elétricos."
                )
                return c, FATORES_M[c], avisos
    avisos.append(
        "Desenho sem unidade declarada e sem tamanho reconhecível; supondo metros. "
        "Informe 'unidades' nos parâmetros elétricos."
    )
    return "m", 1.0, avisos
