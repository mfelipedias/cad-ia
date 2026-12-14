"""Índice semântico do desenho (sem IA): folhas, grupos, referências, elétrica, papéis e ficha.

Calculado uma vez por versão (`calcular(doc)`), serializável em JSON (`salvar`/`carregar`) e
consultável (`cobertura`, `descrever`, `handles_de`). A IA passa a falar de objetos ("G12", "F2",
"muro") em vez de centenas de handles. Heurísticas e limites: docs/indice.md.

Somente leitura: nunca altera o `Documento`.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from pydantic import BaseModel, Field
from shapely import STRtree, box as _box
from shapely.geometry import Polygon

from cad_ia.documento.documento import Documento, normalizar
from cad_ia.documento.geometria import serializar, texto_puro

VERSAO_FORMATO = 1  # mudou o formato ou uma heurística relevante: subir para invalidar os caches

CaixaT = tuple[float, float, float, float]

# limites de segurança
MAX_FOLHAS = 60
MAX_SIMBOLOS = 6000
MAX_ELETRODUTOS = 5000
MIN_ENTIDADES_FOLHA = 30
TITULOS = re.compile(
    r"planta|detalhe|corte|fachada|implanta|eleva|diagrama|quadro|legenda|secao|esquema|unifilar|"
    r"locacao|cobertura|situacao|vista|layout|projeto|prancha|folha",
)


# ================================================================== modelos


class Folha(BaseModel):
    id: str
    caixa: list[float]  # [x0, y0, x1, y1]
    rotulo: str = ""
    n: int = 0  # entidades dentro (inclui as de folhas internas)
    pai: str | None = None  # id da folha que a contém
    handles_moldura: list[str] = Field(default_factory=list)
    handles: list[str] = Field(default_factory=list)


class Grupo(BaseModel):
    id: str
    tipo: str  # desenho | simbolo | tabela | texto | carimbo | legenda
    caixa: list[float]
    rotulo: str = ""
    n: int = 0
    por_tipo: dict[str, int] = Field(default_factory=dict)
    por_camada: dict[str, int] = Field(default_factory=dict)  # as 5 maiores
    bloco: str | None = None  # símbolos: nome do bloco
    folha: str | None = None  # folha (a mais interna) que contém o grupo
    pai: str | None = None  # símbolos: grupo de desenho que os contém
    handles: list[str] = Field(default_factory=list)


class Referencia(BaseModel):
    nome: str  # muro, parede, canaleta, eixo, guia...
    camadas: list[str]
    handles: list[str]
    caixa: list[float]
    comprimento: float  # soma, nas unidades do desenho
    comprimento_m: float | None = None
    n: int = 0


class QuadroEletrico(BaseModel):
    nome: str
    handle: str
    bloco: str
    grupo: str | None = None
    circuitos: int = 0


class CircuitoEletrico(BaseModel):
    quadro: str
    numero: str
    tipo: str = ""
    pontos: list[str] = Field(default_factory=list)  # handles com carga
    outros: list[str] = Field(default_factory=list)  # interruptores, sensores...
    identificacao: str = ""  # "atributo:CIRCUITO" | "texto" | "misto"
    tag: str | None = None  # TAG do atributo que guarda o circuito
    textos: list[str] = Field(default_factory=list)  # handles de textos usados como identificação


class Eletroduto(BaseModel):
    handle: str
    camada: str
    comprimento_m: float | None = None
    pontas: list[list[str]] = Field(default_factory=list)  # [[handles na ponta inicial], [final]]


class Eletrica(BaseModel):
    quadros: list[QuadroEletrico] = Field(default_factory=list)
    circuitos: list[CircuitoEletrico] = Field(default_factory=list)
    eletrodutos: list[Eletroduto] = Field(default_factory=list)
    padrao_circuito: str = ""  # ex.: "atributo CIRCUITO (46 de 50 pontos)"
    pontos_sem_circuito: int = 0
    pontos: int = 0
    avisos: list[str] = Field(default_factory=list)


class CamadaPapel(BaseModel):
    nome: str
    papel: str
    n: int


class BlocoPapel(BaseModel):
    nome: str
    papel: str
    n: int
    tags: list[str] = Field(default_factory=list)


class Indice(BaseModel):
    versao_formato: int = VERSAO_FORMATO
    projeto_id: str | None = None
    versao_desenho: int | None = None
    unidades: str | None = None  # declarada no DXF
    unidade_efetiva: str | None = None
    fator_m: float | None = None
    extensao: list[float] | None = None
    total_entidades: int = 0
    altura_texto: float = 0.0
    folhas: list[Folha] = Field(default_factory=list)
    grupos: list[Grupo] = Field(default_factory=list)
    soltas: int = 0  # entidades isoladas que não formaram grupo
    referencias: list[Referencia] = Field(default_factory=list)
    eletrica: Eletrica = Field(default_factory=Eletrica)
    camadas: list[CamadaPapel] = Field(default_factory=list)
    blocos: list[BlocoPapel] = Field(default_factory=list)
    avisos: list[str] = Field(default_factory=list)
    tempo_s: float = 0.0


class Cobertura(BaseModel):
    id: str
    tipo: str
    rotulo: str
    cobertura: str  # "inteiro" | "parcial"
    fracao: float  # parte da caixa do grupo/folha coberta pela área (0–1)
    n: int


# ================================================================== utilidades


def _caixa_lista(c: Iterable[float]) -> list[float]:
    return [round(float(v), 4) for v in c]


def _tipo_ent(e) -> str:
    return e.dxftype()


def _altura_e_texto(e) -> tuple[float, str]:
    t = _tipo_ent(e)
    try:
        if t == "TEXT":
            return float(e.dxf.get("height", 0) or 0), texto_puro(e).strip()
        return float(e.dxf.get("char_height", 0) or 0), texto_puro(e).strip()
    except Exception:
        return 0.0, ""


def _dist_caixas(a: CaixaT, b: CaixaT) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


class _UF:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def achar(self, x: int) -> int:
        p = self.p
        while p[x] != x:
            p[x] = p[p[x]]
            x = p[x]
        return x

    def unir(self, a: int, b: int) -> None:
        ra, rb = self.achar(a), self.achar(b)
        if ra != rb:
            if ra < rb:
                self.p[rb] = ra
            else:
                self.p[ra] = rb


def _curto(texto: str, n: int = 40) -> str:
    t = " ".join(texto.split())
    return t if len(t) <= n else t[: n - 1] + "…"


# ================================================================== folhas


def _retangulos_polilinha(doc: Documento, h_alvo: list[str], tol: float) -> list[tuple[CaixaT, list[str]]]:
    achados = []
    for h in h_alvo:
        e = doc.entidades_msp[h]
        if _tipo_ent(e) != "LWPOLYLINE":
            continue
        try:
            n = len(e)
            if n not in (4, 5) or (n == 4 and not e.closed) or e.has_arc:
                continue
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if n == 5:
                if abs(pts[0][0] - pts[4][0]) > tol or abs(pts[0][1] - pts[4][1]) > tol:
                    continue
                pts = pts[:4]
            ok = True
            for i in range(4):
                a, b = pts[i], pts[(i + 1) % 4]
                if abs(a[0] - b[0]) > tol and abs(a[1] - b[1]) > tol:
                    ok = False
                    break
            if not ok:
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            achados.append(((min(xs), min(ys), max(xs), max(ys)), [h]))
        except Exception:
            continue
    return achados


def _retangulos_4_linhas(doc: Documento, h_alvo: list[str], tol: float, comp_min: float) -> list[tuple[CaixaT, list[str]]]:
    hor: dict[tuple[int, int], list[tuple[int, str]]] = {}
    ver: dict[tuple[int, int, int], str] = {}
    q = lambda v: int(round(v / tol))  # noqa: E731
    for h in h_alvo:
        e = doc.entidades_msp[h]
        if _tipo_ent(e) != "LINE":
            continue
        a, b = e.dxf.start, e.dxf.end
        dx, dy = abs(b.x - a.x), abs(b.y - a.y)
        if max(dx, dy) < comp_min:
            continue
        if dy <= tol and dx > tol:
            x0, x1 = sorted((a.x, b.x))
            hor.setdefault((q(x0), q(x1)), []).append((q(a.y), h))
        elif dx <= tol and dy > tol:
            y0, y1 = sorted((a.y, b.y))
            ver[(q(a.x), q(y0), q(y1))] = h
    achados = []
    for (qx0, qx1), lst in hor.items():
        if len(lst) < 2 or len(lst) > 30:
            continue
        lst = sorted(lst)
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                (ya, ha), (yb, hb) = lst[i], lst[j]
                if (yb - ya) * tol < comp_min:
                    continue
                v0, v1 = ver.get((qx0, ya, yb)), ver.get((qx1, ya, yb))
                if v0 and v1:
                    achados.append(((qx0 * tol, ya * tol, qx1 * tol, yb * tol), [ha, hb, v0, v1]))
    return achados


def _parece_tabela(tipos: Counter, n_ortogonais: int) -> bool:
    n = sum(tipos.values())
    textos = tipos.get("TEXT", 0) + tipos.get("MTEXT", 0)
    if n < 8 or textos < 4:
        return False
    return (textos + n_ortogonais) / n >= 0.85 and n_ortogonais >= 4 and textos >= 0.25 * n


def _folhas(doc: Documento, ids: list[str], B: np.ndarray, L: float, ordem: dict[str, int]) -> tuple[list[Folha], np.ndarray, dict[str, np.ndarray]]:
    """Devolve (folhas, escopo[i] = índice da folha mais interna ou -1, máscara por id de folha)."""
    n = len(ids)
    tol = max(L * 1e-5, 1e-9)
    tipos = np.array([_tipo_ent(doc.entidades_msp[h]) for h in ids])
    cand_pl = [h for h, t in zip(ids, tipos) if t == "LWPOLYLINE"]
    cand_ln = [h for h, t in zip(ids, tipos) if t == "LINE"]
    achados = _retangulos_polilinha(doc, cand_pl, tol) + _retangulos_4_linhas(doc, cand_ln, tol * 5, 0.03 * L)
    cx = (B[:, 0] + B[:, 2]) / 2
    cy = (B[:, 1] + B[:, 3]) / 2
    eh_ortog = np.zeros(n, dtype=bool)
    indice_de = {h: i for i, h in enumerate(ids)}
    for i, h in enumerate(ids):
        if tipos[i] == "LINE":
            c = B[i]
            eh_ortog[i] = (c[2] - c[0]) <= tol * 5 or (c[3] - c[1]) <= tol * 5
    cand = []
    for caixa, hs in achados:
        w, hh = caixa[2] - caixa[0], caixa[3] - caixa[1]
        if min(w, hh) < 0.03 * L or max(w, hh) < 0.06 * L:
            continue
        m = (cx >= caixa[0] - tol) & (cx <= caixa[2] + tol) & (cy >= caixa[1] - tol) & (cy <= caixa[3] + tol)
        for h in hs:
            m[indice_de[h]] = False
        cont = int(m.sum())
        if cont < MIN_ENTIDADES_FOLHA:
            continue
        cnt = Counter(tipos[m].tolist())
        if _parece_tabela(cnt, int((m & eh_ortog).sum()) + int(((tipos == "LWPOLYLINE") & m).sum())):
            continue
        cand.append((caixa, hs, cont))
    # remove quase duplicatas (moldura dupla): fica a maior
    cand.sort(key=lambda c: (-(c[0][2] - c[0][0]) * (c[0][3] - c[0][1]), c[0][0], c[0][1]))
    aceitas: list[tuple[CaixaT, list[str], int]] = []
    for caixa, hs, cont in cand:
        dup = False
        for c2, h2, _ in aceitas:
            ix = max(0.0, min(caixa[2], c2[2]) - max(caixa[0], c2[0]))
            iy = max(0.0, min(caixa[3], c2[3]) - max(caixa[1], c2[1]))
            a1 = (caixa[2] - caixa[0]) * (caixa[3] - caixa[1])
            a2 = (c2[2] - c2[0]) * (c2[3] - c2[1])
            if a2 > 0 and ix * iy / a2 > 0.85 and a1 / a2 > 0.85:
                h2.extend(h for h in hs if h not in h2)  # moldura dupla: guarda as duas
                dup = True
                break
        if not dup:
            aceitas.append((caixa, list(hs), cont))
        if len(aceitas) >= MAX_FOLHAS * 3:
            break
    aceitas = sorted(aceitas, key=lambda c: -c[2])[:MAX_FOLHAS]
    aceitas.sort(key=lambda c: (-(c[0][2] - c[0][0]) * (c[0][3] - c[0][1]), c[0][0], -c[0][3]))

    escopo = np.full(n, -1, dtype=int)
    folhas: list[Folha] = []
    mascaras: dict[str, np.ndarray] = {}
    for k, (caixa, hs, _c) in enumerate(aceitas):
        m = (cx >= caixa[0] - tol) & (cx <= caixa[2] + tol) & (cy >= caixa[1] - tol) & (cy <= caixa[3] + tol)
        fid = f"F{k + 1}"
        pai = None
        # pai: a menor folha anterior (maior área) que contém esta
        for j in range(k - 1, -1, -1):
            c2 = aceitas[j][0]
            if c2[0] - tol <= caixa[0] and c2[1] - tol <= caixa[1] and c2[2] + tol >= caixa[2] and c2[3] + tol >= caixa[3]:
                pai = f"F{j + 1}"
                break
        escopo[m] = k
        mascaras[fid] = m
        sel = np.nonzero(m)[0]
        handles = sorted((ids[i] for i in sel), key=lambda h: ordem[h])
        folhas.append(Folha(id=fid, caixa=_caixa_lista(caixa), n=int(m.sum()) - sum(1 for h in hs if m[indice_de[h]]),
                            pai=pai, handles_moldura=hs, handles=handles))
    # rótulos
    textos = _textos(doc, ids)
    for k, f in enumerate(folhas):
        f.rotulo = _rotulo_por_textos(textos, f.caixa, escopo_idx=k, escopo=escopo, indice_de=indice_de)
    return folhas, escopo, mascaras


def _textos(doc: Documento, ids: list[str]) -> list[tuple[str, str, float, float, float]]:
    """(handle, texto, altura, cx, cy) dos TEXT/MTEXT do model space."""
    out = []
    for h in ids:
        e = doc.entidades_msp[h]
        if _tipo_ent(e) in ("TEXT", "MTEXT"):
            alt, tx = _altura_e_texto(e)
            if tx:
                c = doc.caixas_msp[h]
                out.append((h, tx, alt, (c[0] + c[2]) / 2, (c[1] + c[3]) / 2))
    return out


def _escolher_titulo(cands: list[tuple[str, str, float, float, float]], estrito: bool = False) -> str:
    """Texto mais provável de ser o título: palavra-chave primeiro; sem ela, o de maior altura
    (só se `estrito` for falso ou houver poucos textos: num desenho cheio de textos o maior é aleatório)."""
    if not cands:
        return ""
    com_chave = [t for t in cands if TITULOS.search(normalizar(t[1])) and len(t[1]) <= 80]
    if not com_chave and (estrito or len(cands) > 3):
        return ""
    pool = com_chave or [t for t in cands if len(t[1]) >= 3]
    if not pool:
        return ""
    pool.sort(key=lambda t: (-round(t[2], 3), -len(t[1]), t[0]))
    return _curto(pool[0][1].replace("\n", " "))


def _rotulo_por_textos(textos, caixa, escopo_idx: int, escopo: np.ndarray, indice_de: dict[str, int]) -> str:
    x0, y0, x1, y1 = caixa
    cands = [t for t in textos if x0 <= t[3] <= x1 and y0 <= t[4] <= y1 and escopo[indice_de[t[0]]] == escopo_idx]
    if not cands:  # folha só com subfolhas: usa todos os textos dentro
        cands = [t for t in textos if x0 <= t[3] <= x1 and y0 <= t[4] <= y1]
    return _escolher_titulo(cands)


# ================================================================== grupos


def _pares(B: np.ndarray, ativos: np.ndarray, gap: float) -> tuple[np.ndarray, np.ndarray]:
    """Pares (i, j), i<j, de caixas ativas a menos de `gap` uma da outra."""
    idx = np.nonzero(ativos)[0]
    if len(idx) == 0:
        return np.empty(0, dtype=int), np.empty(0, dtype=int)
    arvore = STRtree(_box(B[idx, 0], B[idx, 1], B[idx, 2], B[idx, 3]))
    saidas_i, saidas_j = [], []
    passo = 4000
    for ini in range(0, len(idx), passo):
        sub = idx[ini : ini + passo]
        q = _box(B[sub, 0] - gap, B[sub, 1] - gap, B[sub, 2] + gap, B[sub, 3] + gap)
        a, b = arvore.query(q, predicate="intersects")
        ia, ib = sub[a], idx[b]
        m = ia < ib
        saidas_i.append(ia[m])
        saidas_j.append(ib[m])
    return np.concatenate(saidas_i), np.concatenate(saidas_j)


def _tipo_e_rotulo_cluster(doc, ids, membros: list[int], B, L: float, textos_por_handle, caixa: CaixaT, todos_textos, alt: float):
    ents = [doc.entidades_msp[ids[i]] for i in membros]
    tipos = Counter(_tipo_ent(e) for e in ents)
    camadas = Counter(e.dxf.get("layer", "0") for e in ents)
    blocos = Counter(e.dxf.get("name", "") for e in ents if _tipo_ent(e) == "INSERT")
    n = len(ents)
    n_txt = tipos.get("TEXT", 0) + tipos.get("MTEXT", 0)
    n_ort = 0
    for i, e in zip(membros, ents):
        t = _tipo_ent(e)
        if t == "LINE" or t == "LWPOLYLINE":
            c = B[i]
            tolo = max((caixa[2] - caixa[0]), (caixa[3] - caixa[1]), 1e-9) * 1e-4
            if (c[2] - c[0]) <= tolo or (c[3] - c[1]) <= tolo or t == "LWPOLYLINE" and _eh_retangulo_simples(e):
                n_ort += 1
    # só as camadas/blocos dominantes (um bloco de legenda perdido não faz o cluster ser legenda)
    nomes_norm = " ".join(normalizar(x) for x in [k for k, _ in camadas.most_common(2)] + [k for k, _ in blocos.most_common(2)])
    textos_dentro = [textos_por_handle[ids[i]] for i in membros if ids[i] in textos_por_handle]

    def titulo_proximo() -> str:
        """Título dentro do grupo ou logo acima/abaixo dele (até ~3x a altura de texto + 3% da folha)."""
        m = max(alt * 4, L * 0.01)
        x0, y0, x1, y1 = caixa
        perto = [t for t in todos_textos if x0 - m <= t[3] <= x1 + m and y0 - m <= t[4] <= y1 + m and TITULOS.search(normalizar(t[1]))]
        return _escolher_titulo(textos_dentro + perto, estrito=bool(perto) or len(textos_dentro) > 3) if (textos_dentro or perto) else ""

    if n == 1 and tipos.get("INSERT"):
        return "simbolo", _curto(next(iter(blocos))), camadas, tipos
    if _parece_tabela(tipos, n_ort):
        t = titulo_proximo()
        if not t and textos_dentro:
            t = _curto(max(textos_dentro, key=lambda x: (x[4], -x[3]))[1])  # texto mais ao alto
        return "tabela", t or f"camada {_camada_dom(camadas)}", camadas, tipos
    if n <= 300 and re.search(r"carimbo|selo|title|rodape|moldura", nomes_norm):
        return "carimbo", titulo_proximo() or f"camada {_camada_dom(camadas)}", camadas, tipos
    if n <= 300 and re.search(r"legenda|legend", nomes_norm):
        return "legenda", titulo_proximo() or f"camada {_camada_dom(camadas)}", camadas, tipos
    if n_txt == n:
        t = _escolher_titulo(textos_dentro) or _curto(textos_dentro[0][1] if textos_dentro else "")
        return "texto", t, camadas, tipos
    t = titulo_proximo()
    if not t:
        if blocos and sum(blocos.values()) >= 0.5 * n:
            t = f"blocos {blocos.most_common(1)[0][0]}"
        else:
            t = "camadas " + ", ".join(k for k, _ in camadas.most_common(2))
    return "desenho", t, camadas, tipos


def _camada_dom(camadas: Counter) -> str:
    return camadas.most_common(1)[0][0] if camadas else "?"


def _eh_retangulo_simples(e) -> bool:
    try:
        return len(e) == 4 and e.closed and not e.has_arc
    except Exception:
        return False


def _fundir_tabulares(comp: dict[int, list[int]], uf: _UF, tipos: list[str], B: np.ndarray, escopo: np.ndarray,
                      alt: float, L: float) -> None:
    """Segunda passada: tabelas têm colunas/células separadas por vãos maiores que o `gap` normal.
    Junta clusters "tabulares" (quase só texto e traços ortogonais, sem blocos) a menos de ~4 alturas de texto."""
    tab = []
    for raiz, ms in comp.items():
        if len(ms) > 400:
            continue
        ruins = 0
        for i in ms:
            t = tipos[i]
            if t in ("TEXT", "MTEXT"):
                continue
            c = B[i]
            if t in ("LINE", "LWPOLYLINE") and ((c[2] - c[0]) <= 1e-6 * L or (c[3] - c[1]) <= 1e-6 * L or t == "LWPOLYLINE"):
                continue
            ruins += 1
        if ruins <= 0.15 * len(ms):
            tab.append((raiz, ms))
    if len(tab) < 2:
        return
    caixas = np.array([[B[ms, 0].min(), B[ms, 1].min(), B[ms, 2].max(), B[ms, 3].max()] for _r, ms in tab])
    arv = STRtree(_box(caixas[:, 0], caixas[:, 1], caixas[:, 2], caixas[:, 3]))
    g2 = max(alt * 4.0, L * 0.001)
    q = _box(caixas[:, 0] - g2, caixas[:, 1] - g2, caixas[:, 2] + g2, caixas[:, 3] + g2)
    a, b = arv.query(q, predicate="intersects")
    for x, y in zip(a.tolist(), b.tolist()):
        if x < y and escopo[tab[x][1][0]] == escopo[tab[y][1][0]]:
            uf.unir(tab[x][0], tab[y][0])


def _grupos(doc: Documento, ids: list[str], B: np.ndarray, L: float, alt: float, escopo: np.ndarray, folhas: list[Folha],
            ordem: dict[str, int]) -> tuple[list[Grupo], int]:
    n = len(ids)
    ents = [doc.entidades_msp[h] for h in ids]
    tipos = [_tipo_ent(e) for e in ents]
    moldura = {h for f in folhas for h in f.handles_moldura}
    gap = max(alt * 0.75, L * 0.0008)
    larg, altu = B[:, 2] - B[:, 0], B[:, 3] - B[:, 1]
    grande = (larg > 0.3 * L) | (altu > 0.3 * L)
    ativos = np.array([(h not in moldura) for h in ids]) & ~grande
    ia, ib = _pares(B, ativos, gap)
    mesmo = escopo[ia] == escopo[ib] if len(ia) else np.empty(0, dtype=bool)
    ia, ib = ia[mesmo], ib[mesmo]
    uf = _UF(n)
    for a, b in zip(ia.tolist(), ib.tolist()):
        uf.unir(a, b)
    comp: dict[int, list[int]] = {}
    for i in range(n):
        if ativos[i] or (grande[i] and ids[i] not in moldura):
            comp.setdefault(uf.achar(i), []).append(i)
    _fundir_tabulares(comp, uf, tipos, B, escopo, alt, L)
    comp = {}
    for i in range(n):
        if ativos[i] or (grande[i] and ids[i] not in moldura):
            comp.setdefault(uf.achar(i), []).append(i)

    todos_textos = _textos(doc, ids)
    textos_por_handle = {t[0]: t for t in todos_textos}
    resultado: list[Grupo] = []
    soltas = 0
    # ---- clusters (desenho, tabela, texto, carimbo, legenda, símbolo isolado)
    for membros in comp.values():
        if len(membros) < 2 and not (tipos[membros[0]] == "INSERT" or grande[membros[0]]):
            soltas += 1
            continue
        if len(membros) == 1 and tipos[membros[0]] != "INSERT":
            soltas += 1  # entidade grande isolada: não é um "objeto"
            continue
        caixa = (float(B[membros, 0].min()), float(B[membros, 1].min()), float(B[membros, 2].max()), float(B[membros, 3].max()))
        tipo, rotulo, camadas, por_tipo = _tipo_e_rotulo_cluster(doc, ids, membros, B, L, textos_por_handle, caixa, todos_textos, alt)
        hs = sorted((ids[i] for i in membros), key=lambda h: ordem[h])
        fi = int(escopo[membros[0]])
        resultado.append(Grupo(
            id="", tipo=tipo, caixa=_caixa_lista(caixa), rotulo=rotulo, n=len(hs),
            por_tipo=dict(por_tipo.most_common()), por_camada=dict(camadas.most_common(5)),
            folha=(folhas[fi].id if fi >= 0 else None), handles=hs,
        ))
    resultado.sort(key=lambda g: (-g.n, g.caixa[0], g.caixa[1], g.handles[0]))
    # só `desenho`, `tabela`... recebem os primeiros ids; símbolos vêm depois
    cluster_de = {}
    for k, g in enumerate(resultado, 1):
        g.id = f"G{k}"
    for g in resultado:
        for h in g.handles:
            cluster_de[h] = g.id

    # ---- símbolos: INSERT + textos curtos ao lado (cada texto vai para o INSERT mais próximo)
    ins = [i for i in range(n) if tipos[i] == "INSERT"]
    simbolos: list[Grupo] = []
    if ins and len(ins) <= MAX_SIMBOLOS:
        arv = STRtree(_box(B[ins, 0], B[ins, 1], B[ins, 2], B[ins, 3]))
        raio = max(alt * 2.0, L * 0.0005)
        anexos: dict[int, list[tuple[float, str]]] = {i: [] for i in ins}
        idx_h = {h: i for i, h in enumerate(ids)}
        for h, tx, _a, _cx, _cy in todos_textos:
            if len(tx) > 24 or "\n" in tx or h in moldura:
                continue
            ti = idx_h[h]
            q = _box(B[ti, 0] - raio, B[ti, 1] - raio, B[ti, 2] + raio, B[ti, 3] + raio)
            melhor = None
            for k in arv.query(q):
                ii = ins[int(k)]
                if escopo[ii] != escopo[ti]:
                    continue
                d = _dist_caixas(tuple(B[ti]), tuple(B[ii]))
                if d <= raio and (melhor is None or (d, ii) < melhor):
                    melhor = (d, ii)
            if melhor:
                anexos[melhor[1]].append((melhor[0], h))
        for i in ins:
            hs_txt = [h for _d, h in sorted(anexos[i])]
            membros = [i] + [idx_h[h] for h in hs_txt]
            caixa = (float(B[membros, 0].min()), float(B[membros, 1].min()), float(B[membros, 2].max()), float(B[membros, 3].max()))
            e = ents[i]
            nome = e.dxf.get("name", "")
            atribs = []
            try:
                atribs = [a.dxf.text for a in e.attribs if a.dxf.get("text")]
            except Exception:
                pass
            textos_prox = [textos_por_handle[h][1] for h in hs_txt]
            rot = nome
            extra = [x for x in (atribs[:2] + textos_prox[:2]) if x]
            if extra:
                rot = f"{nome} {_curto(' / '.join(extra), 30)}"
            camadas = Counter(ents[j].dxf.get("layer", "0") for j in membros)
            por_tipo = Counter(tipos[j] for j in membros)
            hs = sorted((ids[j] for j in membros), key=lambda h: ordem[h])
            fi = int(escopo[i])
            simbolos.append(Grupo(
                id="", tipo="simbolo", caixa=_caixa_lista(caixa), rotulo=_curto(rot, 60), n=len(hs),
                por_tipo=dict(por_tipo.most_common()), por_camada=dict(camadas.most_common(5)), bloco=nome,
                folha=(folhas[fi].id if fi >= 0 else None), pai=cluster_de.get(ids[i]), handles=hs,
            ))
    simbolos.sort(key=lambda g: (-round(g.caixa[3], 3), g.caixa[0], g.handles[0]))
    # clusters que são só um símbolo isolado já são do tipo "simbolo": evita duplicar
    resultado = [g for g in resultado if not (g.tipo == "simbolo")]
    resultado.sort(key=lambda g: (-g.n, g.caixa[0], g.caixa[1], g.handles[0]))
    for k, g in enumerate(resultado, 1):
        g.id = f"G{k}"
    mapa_cluster = {}
    for g in resultado:
        for h in g.handles:
            mapa_cluster[h] = g.id
    base = len(resultado)
    for k, g in enumerate(simbolos, 1):
        g.id = f"G{base + k}"
        g.pai = mapa_cluster.get(g.handles[0]) if g.pai else None
        # o primeiro handle pode ser o texto; usa qualquer um do grupo que esteja num cluster
        if g.pai is None:
            for h in g.handles:
                if h in mapa_cluster:
                    g.pai = mapa_cluster[h]
                    break
    return resultado + simbolos, soltas


# ================================================================== referências lineares

REFERENCIAS = [
    ("muro", r"muro|fechamento|cerca|alambrado|gradil|wall-fnce|fnce"),
    ("canaleta", r"canaleta|calha|valeta|sarjeta"),
    ("guia", r"guia|meio.?fio|curb"),
    ("eixo", r"eixo|axis|\bcl\b|centerline"),
    ("parede", r"parede|alvenaria|a-wall|wall|^par[-_ ]|pared"),
]
TIPOS_LINEARES = {"LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE", "CIRCLE", "ELLIPSE"}


def _referencias(doc: Documento, ids: list[str], fator_m: float | None) -> list[Referencia]:
    from cad_ia.eletrica.geometria import comprimento

    por_ref: dict[str, dict[str, Any]] = {}
    cache_camada: dict[str, str | None] = {}
    for h in ids:
        e = doc.entidades_msp[h]
        if _tipo_ent(e) not in TIPOS_LINEARES:
            continue
        camada = e.dxf.get("layer", "0")
        if camada not in cache_camada:
            nc = normalizar(camada)
            if re.search(r"eletr|conduit|duto|fiacao|tomada|ilumin|cabo", nc):
                cache_camada[camada] = None  # camada elétrica que cita "parede" (ex.: eletroduto embutido na parede)
            else:
                cache_camada[camada] = next((nome for nome, rx in REFERENCIAS if re.search(rx, nc)), None)
        nome = cache_camada[camada]
        if nome is None:
            continue
        d = por_ref.setdefault(nome, {"handles": [], "camadas": set(), "comp": 0.0})
        d["handles"].append(h)
        d["camadas"].add(camada)
        try:
            ent = serializar(e, doc.caixas_msp.get(h))
            c, _ap = comprimento(ent)
            d["comp"] += c or 0.0
        except Exception:
            pass
    saida = []
    for nome, _rx in REFERENCIAS:
        d = por_ref.get(nome)
        if not d or len(d["handles"]) == 0:
            continue
        cs = [doc.caixas_msp[h] for h in d["handles"]]
        caixa = (min(c[0] for c in cs), min(c[1] for c in cs), max(c[2] for c in cs), max(c[3] for c in cs))
        saida.append(Referencia(
            nome=nome, camadas=sorted(d["camadas"]), handles=d["handles"], caixa=_caixa_lista(caixa),
            comprimento=round(d["comp"], 3), comprimento_m=round(d["comp"] * fator_m, 3) if fator_m else None,
            n=len(d["handles"]),
        ))
    return saida


# ================================================================== elétrica


def _eletrica(doc: Documento, ids: list[str], grupos: list[Grupo], catalogo, ajustes, fator_m: float | None, unidade: str | None, extensao):
    """Reaproveita eletrica.pontos.analisar e eletrica.quadro.montar_circuitos (sem duplicar lógica)."""
    from cad_ia.eletrica.catalogo import _casa, camada_ignorada, carregar_ajustes, carregar_catalogo
    from cad_ia.eletrica.geometria import comprimento
    from cad_ia.eletrica.parametros import AjustesProjeto
    from cad_ia.eletrica.pontos import analisar
    from cad_ia.eletrica.texto import normalizar as norm_ele

    if catalogo is None:
        catalogo = carregar_catalogo()
    if ajustes is None:
        try:
            ajustes = carregar_ajustes(doc.projeto_id) if doc.projeto_id else AjustesProjeto()
        except Exception:
            ajustes = AjustesProjeto()
    cat_lin = [c for c in catalogo.categorias if c.linear]
    tipos_ok = {"INSERT", "TEXT", "MTEXT"} | TIPOS_LINEARES
    ents = []
    cache_lin: dict[str, bool] = {}
    for h in ids:
        e = doc.entidades_msp[h]
        t = _tipo_ent(e)
        if t not in tipos_ok:
            continue
        if t in TIPOS_LINEARES:  # só serializa linhas das camadas de eletroduto
            camada = e.dxf.get("layer", "0")
            if camada not in cache_lin:
                nc = norm_ele(camada)
                cache_lin[camada] = any(_casa(c.regex_camada, nc) for c in cat_lin)
            if not cache_lin[camada]:
                continue
        try:
            ents.append(serializar(e, doc.caixas_msp.get(h)))
        except Exception:
            continue
    analise = analisar(ents, catalogo, ajustes, unidade, extensao)
    out = Eletrica(avisos=list(analise.avisos), pontos=len(analise.pontos))
    cluster_simb: dict[str, str] = {}
    for g in grupos:
        if g.tipo == "simbolo":
            cluster_simb[g.handles[0]] = g.id
            for h in g.handles:
                cluster_simb.setdefault(h, g.id)

    # circuitos
    try:
        from cad_ia.eletrica.quadro import montar_circuitos

        por_quadro, sem, msgs = montar_circuitos(analise, ajustes)
        lista = [(q, c.numero, c.tipo, c.pontos, c.outros) for q, cs in por_quadro.items() for c in cs]
        out.pontos_sem_circuito = len(sem)
        out.avisos += list(msgs)
    except Exception as ex:  # a análise não depende do quadro completo
        out.avisos.append(f"circuitos: montagem simples ({ex.__class__.__name__})")
        mapa: dict[tuple[str, str], tuple[list, list]] = {}
        sem_n = 0
        for p in analise.pontos:
            if p.circuito is None:
                sem_n += 1 if p.tem_carga else 0
                continue
            mapa.setdefault((p.quadro or "", p.circuito), ([], []))[0 if p.tem_carga else 1].append(p)
        lista = [(q, num, "", a, b) for (q, num), (a, b) in mapa.items()]
        out.pontos_sem_circuito = sem_n
    n_attr, n_txt = Counter(), 0
    for q, num, tipo, pts, outros in lista:
        todos = list(pts) + list(outros)
        origens = {p.origem_circuito.split(":")[0] for p in todos if p.origem_circuito}
        tags = Counter(p.tag_circuito for p in todos if p.origem_circuito and p.origem_circuito.startswith("atributo") and p.tag_circuito)
        for t, k in tags.items():
            n_attr[t] += k
        n_txt += sum(1 for p in todos if p.origem_circuito and p.origem_circuito.startswith("texto"))
        out.circuitos.append(CircuitoEletrico(
            quadro=q, numero=num, tipo=tipo or "", pontos=[p.handle for p in pts], outros=[p.handle for p in outros],
            identificacao=_identificacao(origens, tags),
            tag=(tags.most_common(1)[0][0] if tags else None),
            textos=[p.texto_circuito for p in todos if p.texto_circuito],
        ))
    out.circuitos.sort(key=lambda c: (c.quadro, _num_chave(c.numero)))
    n_com = sum(n_attr.values()) + n_txt
    if n_com:
        if n_attr and sum(n_attr.values()) >= n_txt:
            tag, k = n_attr.most_common(1)[0]
            out.padrao_circuito = f"atributo {tag} ({k} de {n_com} pontos)"
        else:
            out.padrao_circuito = f"texto ao lado do símbolo ({n_txt} de {n_com} pontos)"

    # quadros
    ncirc = Counter(c.quadro for c in out.circuitos)
    for q in analise.quadros:
        out.quadros.append(QuadroEletrico(nome=q.quadro or q.bloco, handle=q.handle, bloco=q.bloco,
                                          grupo=cluster_simb.get(q.handle), circuitos=ncirc.get(q.quadro or "", 0)))

    # eletrodutos: a que símbolos as pontas encostam
    simbolos = list(analise.pontos) + list(analise.quadros)
    tol = (0.10 / fator_m) if fator_m else 0.1
    caixas_s = [doc.caixas_msp.get(p.handle) for p in simbolos]
    validos = [(p, c) for p, c in zip(simbolos, caixas_s) if c]
    arv = STRtree([_box(c[0] - tol, c[1] - tol, c[2] + tol, c[3] + tol) for _p, c in validos]) if validos else None
    for ent in analise.lineares[:MAX_ELETRODUTOS]:
        g = ent.geometria or {}
        pts = None
        if ent.tipo == "LINE":
            pts = [g.get("inicio"), g.get("fim")]
        elif g.get("pontos") and not g.get("fechada"):
            pts = [g["pontos"][0], g["pontos"][-1]]
        pontas: list[list[str]] = [[], []]
        if pts and arv is not None:
            from shapely.geometry import Point

            for k, pt in enumerate(pts):
                if not pt:
                    continue
                cand = []
                for j in arv.query(Point(pt[0], pt[1])):
                    p, c = validos[int(j)]
                    d = _dist_caixas((pt[0], pt[1], pt[0], pt[1]), c)
                    if d <= tol:
                        cand.append((d, p.handle))
                pontas[k] = [h for _d, h in sorted(cand)[:4]]
        c, _ap = comprimento(ent)
        out.eletrodutos.append(Eletroduto(handle=ent.handle, camada=ent.camada,
                                          comprimento_m=round(c * fator_m, 3) if (c and fator_m) else None, pontas=pontas))
    return out, analise


def _identificacao(origens: set[str], tags: Counter) -> str:
    partes = []
    if "atributo" in origens:
        partes.append(f"atributo:{tags.most_common(1)[0][0]}" if tags else "atributo")
    if "texto" in origens:
        partes.append("texto")
    return "+".join(partes)


def _num_chave(s: str):
    m = re.match(r"(\d+)", s or "")
    return (0, int(m.group(1)), s) if m else (1, 0, s or "")


# ================================================================== papéis

PAPEL_CAMADA = [
    (r"^pdf.*(alvenaria|parede)", "parede (PDF importado)"),
    (r"^pdf.*(text|txt)", "texto de PDF importado"),
    (r"^pdf", "lixo de PDF importado (traços soltos)"),
    (r"defpoints", "auxiliar (não plota)"),
    (r"remov|demol", "elementos a remover"),
    (r"muro|fechamento|cerca|alambrado|gradil", "muro"),
    (r"canaleta|calha|valeta|sarjeta", "canaleta"),
    (r"guia|meio.?fio|curb", "guia"),
    (r"eixo|axis|centerline", "eixo"),
    (r"eletroduto|conduit|eletrod|duto", "eletroduto"),
    (r"fiacao|\bfio\b|-fio|cabo|cable", "fiação"),
    (r"tomada|\btug\b|\btue\b|tom[-_ ]", "tomada"),
    (r"interruptor|switch", "interruptor"),
    (r"ilumin|luminaria|\blum\b|ponto.?de.?luz|light", "iluminação"),
    (r"quadro|\bqd|painel", "quadro"),
    (r"legenda|legend", "legenda"),
    (r"carimbo|selo|prancha|moldura|folha|title", "carimbo/moldura"),
    (r"porta|door", "porta"),
    (r"janela|esquadria|window|loucas?|basculante", "janela/esquadria"),
    (r"parede|alvenaria|wall|^par[-_ ]|pared", "parede"),
    (r"viga|pilar|laje|estrut|fundacao|sapata|struc", "estrutura"),
    (r"cota|dim|nivel", "cota"),
    (r"hach|hatch|htc|pattern", "hachura"),
    (r"texto|text|txt|anota|annot|nota", "texto"),
    (r"mobil|movel|furn|equip", "mobiliário/equipamento"),
    (r"veget|arvore|paisag|jardim|tree|landscape", "vegetação/paisagismo"),
    (r"topograf|curva.?de.?nivel|survey|terreno|contour", "topografia"),
    (r"viario|asfalto|calcada|pavimento|onibus", "sistema viário"),
    (r"hidr|esgoto|agua|pluvial|dren|sanit", "hidrossanitário"),
    (r"^ele|^e-|eletr", "elétrica (genérica)"),
    (r"^arq|^a-", "arquitetura (genérica)"),
]
PAPEL_BLOCO = [
    (r"carimbo|selo|title", "carimbo"),
    (r"norte|north", "seta de norte"),
    (r"seta|arrow|tick|oblique|dot|open|closed|small", "marca de cota/seta"),
    (r"porta|door", "porta"),
    (r"janela|window", "janela"),
    (r"vaso|sanit|lavat|pia|chuveiro|bacia|box|tanque", "louça/peça sanitária"),
    (r"poste|refletor|projetor", "poste/iluminação externa"),
    (r"nivel|cota", "cota de nível"),
    (r"arvore|tree", "vegetação"),
    (r"clipboard|^a\$c|^\*", "bloco sem nome (colado/anônimo)"),
]


def _papeis(doc: Documento, ids: list[str], analise) -> tuple[list[CamadaPapel], list[BlocoPapel]]:
    por_camada: dict[str, Counter] = {}
    cat_ins_camada: dict[str, Counter] = {}
    cat_por_bloco: dict[str, str] = {}
    if analise is not None:
        for c in analise.classificacao.classificados:
            cat_por_bloco[c["bloco"]] = c.get("nome_categoria") or c.get("categoria") or ""
        for h, cl in analise.classificacao.por_handle.items():
            if cl.categoria is not None:
                e = doc.entidades_msp.get(h)
                if e is not None:
                    cat_ins_camada.setdefault(e.dxf.get("layer", "0"), Counter())[cl.categoria.nome] += 1
    for h in ids:
        e = doc.entidades_msp[h]
        por_camada.setdefault(e.dxf.get("layer", "0"), Counter())[_tipo_ent(e)] += 1
    camadas = []
    for nome, cnt in por_camada.items():
        n = sum(cnt.values())
        nn = normalizar(nome)
        papel = next((p for rx, p in PAPEL_CAMADA if re.search(rx, nn)), None)
        if papel is None and nome == "0":
            papel = "camada padrão (mistura)"
        if papel is None:
            if cnt.get("DIMENSION", 0) >= 0.5 * n:
                papel = "cota"
            elif cnt.get("HATCH", 0) >= 0.5 * n:
                papel = "hachura"
            elif cnt.get("TEXT", 0) + cnt.get("MTEXT", 0) >= 0.7 * n:
                papel = "texto"
            elif cnt.get("INSERT", 0) >= 0.6 * n:
                cats = cat_ins_camada.get(nome)
                papel = f"símbolos ({cats.most_common(1)[0][0]})" if cats else "símbolos (blocos)"
            else:
                papel = "desenho (sem papel claro)"
        camadas.append(CamadaPapel(nome=nome, papel=papel, n=n))
    camadas.sort(key=lambda c: (-c.n, c.nome))
    blocos = []
    cont_ins = Counter(e.dxf.get("name", "") for e in (doc.entidades_msp[h] for h in ids) if _tipo_ent(e) == "INSERT")
    for b in doc.blocos():
        if b.quantidade == 0:
            continue
        papel = cat_por_bloco.get(b.nome)
        if not papel:
            nn = normalizar(b.nome)
            papel = next((p for rx, p in PAPEL_BLOCO if re.search(rx, nn)), "sem papel claro")
        blocos.append(BlocoPapel(nome=b.nome, papel=papel, n=cont_ins.get(b.nome, b.quantidade), tags=list(b.atributos)))
    blocos.sort(key=lambda b: (-b.n, b.nome))
    return camadas, blocos


# ================================================================== API principal


def calcular(doc: Documento, catalogo=None, ajustes=None, com_eletrica: bool = True) -> Indice:
    """Calcula o índice semântico de um `Documento` (model space). Determinístico e sem IA.

    `catalogo`/`ajustes` opcionais (padrão: catálogo global e ajustes do projeto). Meta: < 5 s com 20 mil entidades.
    """
    t0 = time.perf_counter()
    from cad_ia.eletrica.unidades import resolver_unidades

    ids = doc.handles_msp  # entidades do model space com caixa, na ordem do desenho
    ordem = doc.ordem_msp
    ext = doc.extensao()
    ind = Indice(projeto_id=doc.projeto_id, versao_desenho=doc.versao, unidades=doc.unidades(),
                 total_entidades=doc.quantidade)
    if not ids or ext is None:
        ind.tempo_s = round(time.perf_counter() - t0, 3)
        return ind
    ind.extensao = _caixa_lista((ext.x0, ext.y0, ext.x1, ext.y1))
    unidade, fator, av = resolver_unidades(doc.unidades(), ext)
    ind.unidade_efetiva, ind.fator_m = unidade, fator
    ind.avisos += av
    L = max(ext.x1 - ext.x0, ext.y1 - ext.y0, 1e-9)
    alt = doc.altura_texto_tipica()
    ind.altura_texto = round(alt, 4)
    B = np.array([doc.caixas_msp[h] for h in ids], dtype=float)

    folhas, escopo, _m = _folhas(doc, ids, B, L, ordem)
    ind.folhas = folhas
    grupos, soltas = _grupos(doc, ids, B, L, alt, escopo, folhas, ordem)
    ind.grupos, ind.soltas = grupos, soltas
    ind.referencias = _referencias(doc, ids, fator)
    analise = None
    if com_eletrica:
        try:
            ind.eletrica, analise = _eletrica(doc, ids, grupos, catalogo, ajustes, fator, doc.unidades(), ext)
        except Exception as ex:  # o índice geral não depende da elétrica
            ind.avisos.append(f"estrutura elétrica indisponível: {ex.__class__.__name__}: {ex}")
    ind.camadas, ind.blocos = _papeis(doc, ids, analise)
    ind.tempo_s = round(time.perf_counter() - t0, 3)
    return ind


# ================================================================== persistência


def salvar(indice: Indice, caminho: str | Path) -> None:
    """Grava o índice em JSON compacto (atômico: arquivo temporário + rename)."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_name(caminho.name + ".tmp")
    tmp.write_text(indice.model_dump_json(exclude_defaults=False), encoding="utf-8")
    os.replace(tmp, caminho)


def carregar(caminho: str | Path) -> Indice | None:
    """Lê o índice. Devolve None se o arquivo não existe, está corrompido ou tem outra `versao_formato`
    (o chamador recalcula)."""
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
        if not isinstance(dados, dict) or dados.get("versao_formato") != VERSAO_FORMATO:
            return None
        return Indice.model_validate(dados)
    except (OSError, ValueError):
        return None


# ================================================================== consulta


def _nome_ref(s: str) -> str:
    return normalizar(s).strip()


def _achar(indice: Indice, ident: str) -> tuple[str, Any]:
    ident = ident.strip()
    up = ident.upper()
    if re.fullmatch(r"F\d+", up):
        for f in indice.folhas:
            if f.id == up:
                return "folha", f
    if re.fullmatch(r"G\d+", up):
        for g in indice.grupos:
            if g.id == up:
                return "grupo", g
    n = _nome_ref(ident)
    for r in indice.referencias:
        if r.nome == n:
            return "referencia", r
    raise KeyError(f"'{ident}' não existe no índice (folhas F*, grupos G*, referências: "
                   f"{', '.join(r.nome for r in indice.referencias) or 'nenhuma'})")


def handles_de(indice: Indice, ident: str) -> list[str]:
    """Handles de uma folha (`F2`), grupo (`G12`) ou referência (`muro`). KeyError se não existe."""
    return list(_achar(indice, ident)[1].handles)


def descrever(indice: Indice, ident: str) -> str:
    """Uma linha em português para a IA/interface: `G12: desenho «implantação», 466 entidades (...)`."""
    tipo, o = _achar(indice, ident)
    if tipo == "referencia":
        c = f"{o.comprimento_m:g} m" if o.comprimento_m is not None else f"{o.comprimento:g}"
        return f"{o.nome}: {o.n} entidades nas camadas {', '.join(o.camadas[:4])}, comprimento total {c}"
    por_tipo = ", ".join(f"{t} {k}" for t, k in list(o.por_tipo.items())[:3]) if tipo == "grupo" else ""
    if tipo == "folha":
        r = f"«{o.rotulo}»" if o.rotulo else "sem título"
        pai = f", dentro de {o.pai}" if o.pai else ""
        return f"{o.id}: folha {r}, {o.n} entidades{pai}"
    camadas = ", ".join(list(o.por_camada)[:2])
    onde = f", em {o.folha}" if o.folha else ""
    centro = f", centro ({(o.caixa[0] + o.caixa[2]) / 2:.4g}, {(o.caixa[1] + o.caixa[3]) / 2:.4g})"
    return f"{o.id}: {o.tipo} «{o.rotulo}», {o.n} entidades ({por_tipo}; camadas {camadas}){onde}{centro}"


def _poligono(area) -> Polygon:
    if hasattr(area, "x0"):
        return _box_poly((area.x0, area.y0, area.x1, area.y1))
    a = list(area)
    if len(a) == 4 and all(isinstance(v, (int, float)) for v in a):
        return _box_poly(tuple(a))
    pts = [(float(p.x), float(p.y)) if hasattr(p, "x") else (float(p[0]), float(p[1])) for p in a]
    return Polygon(pts).buffer(0)


def _box_poly(c) -> Polygon:
    x0, y0, x1, y1 = min(c[0], c[2]), min(c[1], c[3]), max(c[0], c[2]), max(c[1], c[3])
    return Polygon([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def cobertura(indice: Indice, area, incluir_simbolos: bool = False, incluir_folhas: bool = True,
              tol: float = 1e-6) -> list[Cobertura]:
    """Folhas/grupos que uma caixa (Caixa, [x0,y0,x1,y1]) ou polígono (lista de pontos) cobre, inteiros ou em parte.

    `cobertura="inteiro"` quando a caixa do grupo cabe toda na área; `fracao` é a parte da caixa do grupo coberta.
    Ordem: inteiros antes de parciais; dentro de cada um, por número de entidades decrescente. Para decidir o que
    uma marcação "pegou", use os inteiros; os parciais merecem pergunta ao usuário.
    """
    poly = _poligono(area)
    if poly.is_empty:
        return []
    saida: list[Cobertura] = []
    itens: list[tuple[str, str, str, list[float], int]] = []
    if incluir_folhas:
        itens += [(f.id, "folha", f.rotulo, f.caixa, f.n) for f in indice.folhas]
    itens += [(g.id, g.tipo, g.rotulo, g.caixa, g.n) for g in indice.grupos if incluir_simbolos or g.tipo != "simbolo"]
    for ident, tipo, rot, c, n in itens:
        b = _box_poly(c)
        if not b.intersects(poly):
            continue
        inter = b.intersection(poly).area
        area_b = b.area
        if area_b <= 0:  # grupo de largura/altura zero (linha): considera pela caixa degenerada
            inteiro = poly.buffer(tol).contains(b)
            frac = 1.0 if inteiro else 0.5
        else:
            frac = inter / area_b
            inteiro = frac >= 1 - 1e-6
        saida.append(Cobertura(id=ident, tipo=tipo, rotulo=rot, cobertura="inteiro" if inteiro else "parcial",
                               fracao=round(min(frac, 1.0), 3), n=n))
    saida.sort(key=lambda c: (c.cobertura != "inteiro", -c.n, c.id))
    return saida


def linha_cobertura(c: Cobertura) -> str:
    """`G31 desenho «mini planta», 340 ent., inteiro` (uma linha por objeto, para a IA)."""
    rot = f" «{c.rotulo[:30]}»" if c.rotulo else ""
    frac = "" if c.cobertura == "inteiro" else f" {round(c.fracao * 100)}%"
    return f"{c.id} {c.tipo}{rot}, {c.n} ent., {c.cobertura}{frac}"


# ================================================================== ficha


def _cortar(itens: list[str], limite: int, sep: str = "; ") -> str:
    if len(itens) <= limite:
        return sep.join(itens)
    return sep.join(itens[:limite]) + f"{sep}+{len(itens) - limite}"


def _fmt_n(v: float) -> str:
    return f"{v:.4g}" if abs(v) < 1000 else f"{v:.0f}"


def ficha(indice: Indice) -> str:
    """Texto compacto (alvo ≤ 1 200 caracteres; ≤ 2 000 no pior caso) para o contexto da IA."""
    for lim in ((10, 8, 6, 5, 6), (7, 6, 4, 4, 4), (4, 4, 3, 3, 3), (2, 2, 2, 2, 2)):
        t = _ficha(indice, *lim)
        if len(t) <= 1200 or lim == (2, 2, 2, 2, 2):
            break
    return t if len(t) <= 2000 else t[:1990].rsplit(" ", 1)[0] + " …"


def _ficha(ind: Indice, n_cam: int, n_blo: int, n_fol: int, n_gru: int, n_ref: int) -> str:
    l: list[str] = []
    u = ind.unidade_efetiva or ind.unidades or "?"
    cab = f"Desenho em {u}"
    if ind.unidades and ind.unidade_efetiva and ind.unidades != ind.unidade_efetiva:
        cab += f" (declarado {ind.unidades})"
    if ind.extensao:
        x0, y0, x1, y1 = ind.extensao
        cab += f", {_fmt_n(x1 - x0)}×{_fmt_n(y1 - y0)}"
    if any(a.startswith("Unidade declarada") for a in ind.avisos):
        cab += " [unidade declarada duvidosa]"
    cab += f", {ind.total_entidades} entidades, texto típico {ind.altura_texto:g}."
    l.append(cab)
    if ind.folhas:
        itens = [f"{f.id} {('«' + f.rotulo + '»') if f.rotulo else ''} {f.n}".replace("  ", " ") for f in ind.folhas]
        l.append(f"Folhas ({len(ind.folhas)}): " + _cortar(itens, n_fol))
    if ind.camadas:
        itens = [f"{c.nome} {c.papel} {c.n}" for c in ind.camadas]
        l.append("Camadas: " + _cortar(itens, n_cam))
    if ind.blocos:
        itens = []
        for b in ind.blocos:
            tg = f" [{','.join(b.tags[:3])}]" if b.tags else ""
            itens.append(f"{b.nome} {b.papel} {b.n}{tg}")
        l.append("Blocos: " + _cortar(itens, n_blo))
    e = ind.eletrica
    if e.quadros or e.circuitos:
        partes = []
        if e.quadros:
            partes.append("quadros " + ", ".join(f"{q.nome} ({q.circuitos} circ.)" for q in e.quadros[:3]) + (f" +{len(e.quadros) - 3}" if len(e.quadros) > 3 else ""))
        partes.append(f"{len(e.circuitos)} circuitos")
        if e.padrao_circuito:
            partes.append(f"circuito em {e.padrao_circuito}")
        if e.pontos_sem_circuito:
            partes.append(f"{e.pontos_sem_circuito} pontos sem circuito")
        l.append("Elétrica: " + "; ".join(partes) + ".")
    if ind.referencias:
        itens = []
        for r in ind.referencias:
            c = f"{r.comprimento:.0f} {u}"
            itens.append(f"{r.nome} ({r.n} ent., {c})")
        l.append("Referências: " + _cortar(itens, n_ref))
    if ind.grupos:
        nao_simb = [g for g in ind.grupos if g.tipo != "simbolo"]
        nsimb = len(ind.grupos) - len(nao_simb)
        itens = [f"{g.id} {g.tipo} «{g.rotulo}» {g.n}" for g in nao_simb]
        l.append(f"Grupos: {len(nao_simb)} de desenho/tabela/texto + {nsimb} símbolos; maiores: " + _cortar(itens, n_gru))
    return "\n".join(l)
