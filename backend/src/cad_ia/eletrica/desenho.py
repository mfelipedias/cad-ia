"""Operações de proposta geradas pela elétrica (nunca gravam: só devolvem OpModificar/OpAdicionar)."""

from __future__ import annotations

import re

from cad_ia.eletrica.pontos import Analise, Ponto
from cad_ia.eletrica.texto import _RE_POT_TEXTO, formatar_br, sem_acentos
from cad_ia.modelos import Caixa, Entidade, NovaEntidade, OpAdicionar, OpModificar


def altura_texto(analise: Analise) -> float:
    """Altura dos textos novos nas unidades do desenho: altura no papel (mm) × escala."""
    p = analise.params
    return analise.em_unidades(p.altura_texto_mm / 1000.0 * p.escala_desenho)


def _texto(camada: str, x: float, y: float, texto: str, altura: float) -> OpAdicionar:
    return OpAdicionar(entidade=NovaEntidade(
        tipo="TEXT", camada=camada,
        geometria={"ponto": [x, y], "texto": texto, "altura": altura, "rotacao": 0.0},
    ))


def _linha(camada: str, a: tuple[float, float], b: tuple[float, float]) -> OpAdicionar:
    return OpAdicionar(entidade=NovaEntidade(tipo="LINE", camada=camada, geometria={"inicio": list(a), "fim": list(b)}))


def _trocar_circuito_no_texto(texto: str, antigo: str, novo: str) -> str | None:
    """Troca o número do circuito num texto como '3', 'C3', '3 - 300VA' preservando o resto."""
    potencias = [m.span() for m in _RE_POT_TEXTO.finditer(sem_acentos(texto))]
    for m in re.finditer(rf"(?<![\d.,]){re.escape(antigo)}(?![\d.,]|\s*(?:K?VA|K?W)\b)", texto, re.IGNORECASE):
        if any(a <= m.start() < b for a, b in potencias):
            continue
        return texto[: m.start()] + novo + texto[m.end():]
    return None


def numerar_circuitos(
    analise: Analise,
    textos: dict[str, Entidade],
    atribuicoes: list[tuple[list[str], str]] | None = None,
    renumerar: dict[str, str] | None = None,
    gravar_em_atributos: bool = False,
    tag: str | None = None,
    criar_texto_se_sem_atributo: bool = True,
) -> dict:
    """Monta as operações para:
    - atribuicoes: [(handles, circuito)] — define o circuito desses símbolos;
    - renumerar: {antigo: novo} — troca o número em todos os símbolos (atributo ou texto de origem);
    - gravar_em_atributos: copia para o atributo de circuito o número achado em texto próximo.
    Símbolo sem atributo de circuito ganha um TEXT ao lado (se criar_texto_se_sem_atributo)."""
    por_handle = {p.handle: p for p in analise.pontos}
    ops: list = []
    avisos: list[str] = []
    alterados: list[dict] = []
    h = altura_texto(analise)
    camada_txt = analise.params.camada_textos_circuito
    textos_modificados: dict[str, str] = {}

    def definir(p: Ponto, valor: str, motivo: str) -> None:
        t = tag or p.tag_circuito
        if t and (t in p.atributos or tag is None):
            ops.append(OpModificar(handle=p.handle, alteracoes={"atributos": {t: valor}}))
            alterados.append({"handle": p.handle, "circuito": valor, "como": f"atributo {t}", "motivo": motivo})
        elif p.texto_circuito and p.texto_circuito in textos and p.circuito:
            th = p.texto_circuito
            atual = textos_modificados.get(th, textos[th].geometria.get("texto", ""))
            novo = _trocar_circuito_no_texto(atual, p.circuito, valor)
            if novo is None:
                avisos.append(f"{p.handle}: não achei o número {p.circuito} no texto {th}")
                return
            textos_modificados[th] = novo
            alterados.append({"handle": p.handle, "circuito": valor, "como": f"texto {th}", "motivo": motivo})
        elif criar_texto_se_sem_atributo:
            ops.append(_texto(camada_txt or p.camada, p.x + h, p.y + h, valor, h))
            alterados.append({"handle": p.handle, "circuito": valor, "como": "texto novo", "motivo": motivo})
        else:
            avisos.append(f"{p.handle}: bloco sem atributo de circuito (use criar_texto_se_sem_atributo)")

    for handles, circ in atribuicoes or []:
        for hd in handles:
            p = por_handle.get(hd)
            if p is None:
                avisos.append(f"{hd}: não é um símbolo elétrico classificado")
                continue
            if p.circuito == circ and (p.origem_circuito or "").startswith("atributo"):
                continue
            definir(p, circ, "atribuição")
    mapa = {str(k).strip(): str(v).strip() for k, v in (renumerar or {}).items()}
    if mapa:
        for p in analise.pontos:
            if p.circuito in mapa and not any(a["handle"] == p.handle for a in alterados):
                definir(p, mapa[p.circuito], f"renumeração {p.circuito}→{mapa[p.circuito]}")
    if gravar_em_atributos:
        for p in analise.pontos:
            if (p.origem_circuito or "").startswith("texto") and p.tag_circuito and p.tag_circuito in p.atributos \
                    and not any(a["handle"] == p.handle for a in alterados):
                ops.append(OpModificar(handle=p.handle, alteracoes={"atributos": {p.tag_circuito: p.circuito}}))
                alterados.append({"handle": p.handle, "circuito": p.circuito, "como": f"atributo {p.tag_circuito}",
                                  "motivo": "copiado do texto próximo"})
    for th, novo in textos_modificados.items():
        ops.append(OpModificar(handle=th, alteracoes={"texto": novo}))
    return {"operacoes": ops, "alterados": alterados, "avisos": avisos}


def tabela_quadro(qc_quadro: dict) -> tuple[list[str], list[list[str]]]:
    """Cabeçalho e linhas (texto) do quadro de cargas de um quadro."""
    fases = qc_quadro["fases_disponiveis"]
    cab = ["CIRC.", "DESCRIÇÃO", "PTS", "POT. (VA)", "POT. (W)", "TENSÃO (V)", "FASES", "Ib (A)", "DISJ. (A)",
           "SEÇÃO (mm²)"] + [f"{f} (VA)" for f in fases]
    linhas = []
    for c in qc_quadro["circuitos"]:
        n = len(c["fases"]) or 1
        linhas.append([
            c["circuito"], c["descricao"][:40], str(c["pontos"]), formatar_br(c["potencia_va"], 0),
            formatar_br(c["potencia_w"], 0), formatar_br(c["tensao_v"], 0), "+".join(c["fases"]),
            formatar_br(c["corrente_a"], 1), formatar_br(c["disjuntor_a"], 0) if c["disjuntor_a"] else "-",
            formatar_br(c["secao_mm2"], 1) if c["secao_mm2"] else "-",
        ] + [formatar_br(c["potencia_va"] / n, 0) if f in c["fases"] else "" for f in fases])
    t = qc_quadro["totais"]
    linhas.append(["", "TOTAL", "", formatar_br(t["potencia_instalada_va"], 0), formatar_br(t["potencia_instalada_w"], 0),
                   "", "", "", "", ""] + [formatar_br(t["por_fase_va"][f], 0) for f in fases])
    linhas.append(["", f"DESEQUILÍBRIO {formatar_br(t['desequilibrio_pct'], 1)}%", "", "", "", "", "", "", "", ""]
                  + ["" for _ in fases])
    return cab, linhas


def desenhar_quadro(
    analise: Analise, qc_quadro: dict, ponto: tuple[float, float], camada: str | None = None, altura: float | None = None
) -> dict:
    """Tabela com LINEs e TEXTs, canto superior esquerdo em `ponto`, na escala das unidades do desenho."""
    h = altura or altura_texto(analise)
    camada = camada or analise.params.camada_quadro
    cab, linhas = tabela_quadro(qc_quadro)
    todas = [cab] + linhas
    larg_char = 0.85 * h  # largura média de caractere (folgada para fontes SHX comuns)
    colunas = [max(len(r[i]) for r in todas) * larg_char + 2 * h for i in range(len(cab))]
    alt_linha = 2.0 * h
    x0, y0 = ponto
    largura = sum(colunas)
    n = len(todas)
    ops: list = [_texto(camada, x0, y0 + 0.8 * h, f"QUADRO DE CARGAS - {qc_quadro['quadro']}", 1.4 * h)]
    for i in range(n + 1):
        ops.append(_linha(camada, (x0, y0 - i * alt_linha), (x0 + largura, y0 - i * alt_linha)))
    x = x0
    for w in colunas + [0.0]:
        ops.append(_linha(camada, (x, y0), (x, y0 - n * alt_linha)))
        x += w
    for i, linha in enumerate(todas):
        x = x0
        yb = y0 - (i + 1) * alt_linha + 0.5 * h
        for w, valor in zip(colunas, linha):
            if valor:
                ops.append(_texto(camada, x + h, yb, valor, h))
            x += w
    caixa = Caixa(x0=x0, y0=y0 - n * alt_linha, x1=x0 + largura, y1=y0 + 2.4 * h)
    return {"operacoes": ops, "caixa": caixa, "linhas": n, "colunas": len(cab), "altura_texto": h}
