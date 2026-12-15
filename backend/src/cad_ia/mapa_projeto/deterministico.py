"""Passo determinístico do mapa (sem IA, sempre roda): zonas candidatas, referências e convenções.

Fontes das zonas: (a) rótulos de ambiente/área (TEXT/MTEXT) associados ao recinto que os cerca (varredura de
raios contra as paredes; sem parede em alguma direção, a caixa é estimada pela vizinhança e marcada como
aproximada), (b) folhas e grupos rotulados do índice, (c) conjuntos de retângulos iguais (possíveis vagas).
Rápido (alguns segundos em ~20 mil entidades) e nunca levanta: quem chama recebe, no pior caso, um mapa vazio.
"""

from __future__ import annotations

import difflib
import logging
import math
import re
from collections import Counter, defaultdict

import numpy as np
from shapely import STRtree, box

from cad_ia.documento.documento import normalizar
from cad_ia.documento.geometria import texto_puro
from cad_ia.documento.selecao import cor_efetiva
from cad_ia.mapa_projeto import util as U
from cad_ia.mapa_projeto.esquema import MAX_NOME, Convencao, Criterio, MapaProjeto, ReferenciaNomeada, Zona
from cad_ia.mapa_projeto.referencias import nome_cor, tipo_linha_efetivo

log = logging.getLogger("cad_ia.mapa_projeto")

# Palavras (sem acento, minúsculas) que dão "cara de ambiente/área" a um texto. Extensível por código.
PALAVRAS_AMBIENTE: dict[str, str] = {
    **{p: "ambiente" for p in (
        "sala", "quarto", "cozinha", "copa", "banheiro", "wc", "sanitario", "lavabo", "suite", "hall", "varanda",
        "sacada", "terraco", "lavanderia", "escritorio", "recepcao", "deposito", "almoxarifado", "refeitorio",
        "vestiario", "dormitorio", "closet", "despensa", "garagem", "oficina", "galpao", "manutencao", "producao",
        "laboratorio", "sala tecnica", "subestacao", "casa", "abrigo", "guarita", "portaria", "reservatorio",
        "cozinha", "churrasqueira", "area de servico", "servico", "escada", "elevador", "shaft",
    )},
    **{p: "área externa" for p in (
        "patio", "rua", "calcada", "jardim", "gramado", "passeio", "avenida", "pista", "quadra", "campo", "piscina",
        "deck", "area verde", "area externa", "acesso", "entrada", "saida", "terreno", "lote", "divisa", "praca",
    )},
    **{p: "estacionamento" for p in ("vaga", "vagas", "estacionamento", "parking", "baia")},
    **{p: "circulação" for p in ("circulacao", "corredor", "passagem", "rampa", "via de acesso")},
    **{p: "edificação" for p in ("edificacao", "predio", "bloco", "pavilhao", "edificio")},
    "area": "ambiente",
}
for _p in ("galpao", "pavilhao", "guarita", "portaria", "subestacao", "abrigo", "reservatorio", "casa"):
    PALAVRAS_AMBIENTE[_p] = "edificação"
# palavras de OBJETO/anotação: o texto nomeia uma peça ou nota, não um lugar (ficam fora das zonas por rótulo)
PALAVRAS_OBJETO = {
    "muro", "canaleta", "portao", "caixa", "detalhe", "indicacao", "saida", "descida", "rede", "eletroduto", "cerca", "grade",
    "poste", "camera", "carregador", "carregadores", "compressor", "tubulacao", "tubo", "cabo", "condutor", "condutores",
    "quadro", "luminaria", "tomada", "ponto", "existente", "proposto", "proposta", "legenda", "nota", "notas", "talude",
    "hidrante", "extintor", "registro", "valvula", "bomba", "motor", "tanque",
}
_NAO_ROTULO = re.compile(
    r"^\s*a\s*=|\bcircuito\b|\bcirc\.|\btug\b|\btue\b|^\s*qd|^\s*qdc|\d+\s*(w|va|kva|mm|cm|a)\b|\bnota|\bobs\b|"
    r"legenda|quadro de|carimbo|tabela|\bescala\b|\bdata\b|\brev\b|\bfolha\b|\bprojeto\b|\bdesenh|\bresponsavel\b|\bcrea\b|\bcliente\b",
    re.I,
)
MAX_ZONAS_ROTULO = 200
MAX_SEGMENTOS = 250_000
BARREIRA = re.compile(r"parede|wall|muro|alvenaria|divisa|cerca|limite|edifica|contorno|fechamento|fachada|a-wall", re.I)
NAO_BARREIRA = re.compile(r"texto|text|cota|dim|hachura|hatch|eletr|ele-|ilumin|tomada|cabo|fiacao|legenda|carimbo|simbolo|mobil", re.I)


def _palavras(txt: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]+", " ", normalizar(txt)).split()


def _tipo_por_palavra(txt: str) -> str | None:
    n = normalizar(txt)
    pals = _palavras(txt)
    if pals and pals[0] in PALAVRAS_OBJETO:
        return None
    # frases de mais de uma palavra primeiro
    for fr, tipo in PALAVRAS_AMBIENTE.items():
        if " " in fr and re.search(rf"\b{re.escape(fr)}\b", n):
            return tipo
    for p in pals:
        if p in PALAVRAS_AMBIENTE:
            return PALAVRAS_AMBIENTE[p]
    for p in pals:  # erro de digitação ("estacinamento"): palavra longa muito parecida com uma conhecida
        if len(p) >= 7:
            achada = difflib.get_close_matches(p, [k for k in PALAVRAS_AMBIENTE if " " not in k and len(k) >= 7], n=1, cutoff=0.86)
            if achada:
                return PALAVRAS_AMBIENTE[achada[0]]
    return None


class _Rotulo:
    __slots__ = ("handles", "texto", "alt", "caixa", "tipo", "confianca", "cx", "cy")

    def __init__(self, handle: str, texto: str, alt: float, caixa, tipo: str | None, confianca: float):
        self.handles = [handle]
        self.texto, self.alt, self.caixa, self.tipo, self.confianca = texto, alt, caixa, tipo, confianca
        self.cx, self.cy = U.centro(caixa)


def _rotulos(doc, alt_tip: float) -> list[_Rotulo]:
    saida: list[_Rotulo] = []
    for h in doc.handles_msp:
        e = doc.entidades_msp[h]
        t = e.dxftype()
        if t not in ("TEXT", "MTEXT"):
            continue
        try:
            alt = float(e.dxf.get("height", 0) or 0) if t == "TEXT" else float(e.dxf.get("char_height", 0) or 0)
            bruto = texto_puro(e).strip()
        except Exception:  # noqa: BLE001
            continue
        if not bruto:
            continue
        linha = next((l.strip() for l in re.split(r"[\r\n]+|\\P", bruto) if l.strip()), "")
        linha = re.sub(r"\s+", " ", linha)
        if not (2 <= len(linha) <= 44) or _NAO_ROTULO.search(linha):
            continue
        letras = sum(c.isalpha() for c in linha)
        if letras < 2 or letras / len(linha) < 0.55:
            continue
        tipo = _tipo_por_palavra(linha)
        maiusc = linha == linha.upper()
        grande = alt >= 1.35 * alt_tip if alt_tip else False
        if tipo is not None:
            conf = 0.75 if maiusc else 0.6
        elif maiusc and grande and len(linha.split()) <= 3 and not (set(_palavras(linha)) & PALAVRAS_OBJETO):
            conf, tipo = 0.4, "ambiente"
        else:
            continue
        c = doc.caixas_msp.get(h)
        if c is None:
            continue
        saida.append(_Rotulo(h, linha, alt, U.caixa(c), tipo, conf))
    return _fundir_vizinhos(saida)


def _fundir_vizinhos(rs: list[_Rotulo]) -> list[_Rotulo]:
    """"GALPÃO" em cima de "MANUTENÇÃO" (mesma altura, alinhados, quase colados) viram um rótulo só."""
    rs.sort(key=lambda r: (-r.cy, r.cx))
    usados: set[int] = set()
    saida: list[_Rotulo] = []
    for i, a in enumerate(rs):
        if i in usados:
            continue
        for j in range(i + 1, min(len(rs), i + 40)):
            if j in usados:
                continue
            b = rs[j]
            if abs(a.alt - b.alt) > 0.12 * max(a.alt, b.alt):
                continue
            gap_v = (a.caixa[1] - b.caixa[3])
            if gap_v < -0.2 * a.alt or gap_v > 1.4 * a.alt:
                continue
            if abs(a.cx - b.cx) > 0.6 * max(a.caixa[2] - a.caixa[0], b.caixa[2] - b.caixa[0]):
                continue
            a.texto = f"{a.texto} {b.texto}"
            a.handles += b.handles
            a.caixa = U.uniao(a.caixa, b.caixa)
            a.cx, a.cy = U.centro(a.caixa)
            a.confianca = max(a.confianca, b.confianca)
            a.tipo = a.tipo or b.tipo
            usados.add(j)
        saida.append(a)
    return saida


# ------------------------------------------------------------------ paredes e raios


def _segmentos(doc, alt_tip: float, geral: bool = False) -> np.ndarray:
    """Segmentos (x0,y0,x1,y1) das linhas de parede/limite; `geral`: as linhas longas de qualquer camada que não seja
    texto/cota/hachura/elétrica (reserva para rótulos cujo recinto não é de camada de parede)."""

    def varrer(filtrar) -> list[tuple[float, float, float, float]]:
        segs: list[tuple[float, float, float, float]] = []
        for h in doc.handles_msp:
            e = doc.entidades_msp[h]
            t = e.dxftype()
            if t not in ("LINE", "LWPOLYLINE", "POLYLINE"):
                continue
            camada = str(e.dxf.get("layer", "0"))
            if not filtrar(camada, h):
                continue
            try:
                if t == "LINE":
                    s, f = e.dxf.start, e.dxf.end
                    segs.append((s[0], s[1], f[0], f[1]))
                elif t == "LWPOLYLINE":
                    p = [(q[0], q[1]) for q in e.get_points("xy")]
                    if e.closed and len(p) > 2:
                        p.append(p[0])
                    segs.extend((a[0], a[1], b[0], b[1]) for a, b in zip(p, p[1:]))
                else:
                    p = [(v.dxf.location[0], v.dxf.location[1]) for v in e.vertices]
                    if e.is_closed and len(p) > 2:
                        p.append(p[0])
                    segs.extend((a[0], a[1], b[0], b[1]) for a, b in zip(p, p[1:]))
            except Exception:  # noqa: BLE001
                continue
            if len(segs) > MAX_SEGMENTOS:
                break
        return segs

    segs = [] if geral else varrer(lambda cam, h: bool(BARREIRA.search(normalizar(cam))))
    if len(segs) < 4:
        minimo = 3 * (alt_tip or 0.0)

        def longa(cam: str, h: str) -> bool:
            if NAO_BARREIRA.search(normalizar(cam)):
                return False
            c = doc.caixas_msp.get(h)
            return c is not None and max(c[2] - c[0], c[3] - c[1]) >= minimo

        segs = varrer(longa)
    arr = np.asarray(segs, dtype=float) if segs else np.zeros((0, 4))
    if len(arr):
        arr = arr[np.isfinite(arr).all(axis=1)]
    return arr


class _Barreiras:
    def __init__(self, segs: np.ndarray) -> None:
        self.s = segs
        self.arv = None
        if len(segs):
            self.arv = STRtree(box(np.minimum(segs[:, 0], segs[:, 2]), np.minimum(segs[:, 1], segs[:, 3]),
                                   np.maximum(segs[:, 0], segs[:, 2]), np.maximum(segs[:, 1], segs[:, 3])))

    def janela(self, x: float, y: float, raio: float) -> np.ndarray:
        if self.arv is None:
            return np.zeros((0, 4))
        idx = self.arv.query(box(x - raio, y - raio, x + raio, y + raio))
        return self.s[idx] if len(idx) else np.zeros((0, 4))

    @staticmethod
    def _raio(seg: np.ndarray, px: float, py: float, eixo: int, sinal: int) -> float:
        """Distância até a primeira barreira andando de (px,py) no sentido `sinal` do eixo (0=x, 1=y); inf se nada."""
        if not len(seg):
            return math.inf
        a, b = (0, 1) if eixo == 0 else (1, 0)  # a = coordenada que varia ao longo do raio, b = a perpendicular
        pa, pb = (px, py) if eixo == 0 else (py, px)
        a0, b0, a1, b1 = seg[:, a], seg[:, b], seg[:, a + 2], seg[:, b + 2]
        db = b1 - b0
        ok = (np.minimum(b0, b1) - 1e-9 <= pb) & (pb <= np.maximum(b0, b1) + 1e-9) & (np.abs(db) > 1e-9)
        if not ok.any():
            return math.inf
        t = a0[ok] + (pb - b0[ok]) / db[ok] * (a1[ok] - a0[ok])
        d = (t - pa) * sinal
        d = d[d > 1e-9]
        return float(d.min()) if len(d) else math.inf

    def recinto(self, x: float, y: float, passo: float, raio: float) -> tuple[list[float], list[bool]]:
        """Distâncias [oeste, leste, sul, norte] (mediana de 3 raios por lado) e se cada uma achou parede."""
        seg = self.janela(x, y, raio)
        dist, achou = [], []
        for eixo, sinal in ((0, -1), (0, 1), (1, -1), (1, 1)):
            ds = []
            for k in range(-3, 4):
                off = k * 0.5 * passo
                px, py = (x, y + off) if eixo == 0 else (x + off, y)
                ds.append(self._raio(seg, px, py, eixo, sinal))
            ds.sort()
            m = ds[2]  # 3ª menor de 7 raios: ignora vãos de porta/janela
            dist.append(m)
            achou.append(math.isfinite(m) and m <= raio)
        return dist, achou


def _zonas_de_rotulos(doc, rotulos: list[_Rotulo], alt_tip: float, ext: U.Caixa) -> list[Zona]:
    if not rotulos:
        return []
    diag = math.hypot(ext[2] - ext[0], ext[3] - ext[1])
    raio = max(40 * alt_tip, 0.3 * diag) if alt_tip else 0.3 * diag
    bar = _Barreiras(_segmentos(doc, alt_tip))
    bar_geral: list[_Barreiras] = []  # criada só se algum rótulo ficar sem parede em algum lado
    cs = np.asarray([(r.cx, r.cy) for r in rotulos])
    zonas: list[Zona] = []
    for i, r in enumerate(rotulos[:MAX_ZONAS_ROTULO * 2]):
        passo = max(r.caixa[2] - r.caixa[0], 4 * r.alt, 0.01 * raio)
        dist, achou = bar.recinto(r.cx, r.cy, passo, raio)
        if not all(achou):
            if not bar_geral:
                bar_geral.append(_Barreiras(_segmentos(doc, alt_tip, geral=True)))
            d2g, a2g = bar_geral[0].recinto(r.cx, r.cy, passo, raio)
            dist = [d if a else (g if ag else d) for d, a, g, ag in zip(dist, achou, d2g, a2g)]
            achou = [a or ag for a, ag in zip(achou, a2g)]
        # rótulos vizinhos limitam o lado onde não há parede (metade da distância ao vizinho naquele sentido)
        d2 = cs - cs[i]
        lados = [
            (d2[:, 0] < -1e-9) & (np.abs(d2[:, 1]) < 0.6 * np.abs(d2[:, 0]) + 3 * r.alt),
            (d2[:, 0] > 1e-9) & (np.abs(d2[:, 1]) < 0.6 * np.abs(d2[:, 0]) + 3 * r.alt),
            (d2[:, 1] < -1e-9) & (np.abs(d2[:, 0]) < 0.6 * np.abs(d2[:, 1]) + 3 * r.alt),
            (d2[:, 1] > 1e-9) & (np.abs(d2[:, 0]) < 0.6 * np.abs(d2[:, 1]) + 3 * r.alt),
        ]
        eixos = [0, 0, 1, 1]
        medidas = []
        for k in range(4):
            if achou[k]:
                medidas.append(dist[k])
                continue
            viz = np.abs(d2[lados[k], eixos[k]])
            lim = float(viz.min()) / 2 if len(viz) else 6 * r.alt * max(2, len(r.texto) / 2)
            teto = 2.0 * max(r.caixa[2] - r.caixa[0], 8 * r.alt)  # sem parede, não presume um recinto enorme
            medidas.append(max(min(lim, teto), 2 * r.alt))
        caixa = (r.cx - medidas[0], r.cy - medidas[2], r.cx + medidas[1], r.cy + medidas[3])
        caixa = U.uniao(caixa, r.caixa)
        completo = all(achou)
        zonas.append(Zona(
            id="", nome=_nome_bonito(r.texto), tipo=r.tipo or "ambiente", caixa=U.arred(caixa),
            descricao="" if completo else "contorno estimado pela vizinhança dos rótulos",
            origem="deterministica", confianca=round(r.confianca * (1.0 if completo else 0.75), 2),
            aproximada=not completo, evidencia=r.handles,
        ))
    return zonas


def _nome_bonito(t: str) -> str:
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s*/\s*", " / ", t)
    if t.isupper() and len(t) > 3:
        t = " ".join(p if p in ("WC", "/") else p.capitalize() for p in t.split(" "))
        t = re.sub(r"\b(De|Da|Do|Das|Dos|E)\b", lambda m: m.group(1).lower(), t)
    return t[:MAX_NOME]


def _agrupar_repetidos(zonas: list[Zona], alt_tip: float) -> list[Zona]:
    """Rótulos iguais repetidos (VAGA 1..VAGA 20): uma zona só, com a união das caixas."""
    por: dict[str, list[Zona]] = defaultdict(list)
    for z in zonas:
        base = re.sub(r"[\d\s./-]+$", "", normalizar(z.nome)).strip() or normalizar(z.nome)
        por[base].append(z)
    saida: list[Zona] = []
    for base, zs in por.items():
        if len(zs) < 4:
            saida.extend(zs)
            continue
        cx = U.caixa(zs[0].caixa)
        ev: list[str] = []
        for z in zs:
            cx = U.uniao(cx, U.caixa(z.caixa))
            ev += z.evidencia
        nome = re.sub(r"[\d\s./-]+$", "", zs[0].nome).strip() or zs[0].nome
        saida.append(Zona(
            id="", nome=nome, tipo=zs[0].tipo, caixa=U.arred(cx), origem="deterministica",
            descricao=f"{len(zs)} rótulos iguais agrupados", confianca=0.5, aproximada=True, evidencia=ev[:50],
        ))
    return saida


# ------------------------------------------------------------------ índice, repetições


def _zonas_do_indice(ind) -> list[Zona]:
    if ind is None:
        return []
    zs: list[Zona] = []
    for f in ind.folhas:
        zs.append(Zona(id="", nome=(f.rotulo or f"Folha {f.id}")[:MAX_NOME], tipo="folha/vista", caixa=U.arred(f.caixa),
                       descricao=f"folha {f.id} do índice ({f.n} entidades)", origem="deterministica", confianca=0.6,
                       evidencia=f.handles_moldura[:4]))
    for g in ind.grupos:
        if g.tipo in ("tabela", "legenda", "carimbo") and g.rotulo:
            zs.append(Zona(id="", nome=g.rotulo[:MAX_NOME], tipo="tabela/legenda/carimbo", caixa=U.arred(g.caixa),
                           descricao=f"{g.tipo} do índice ({g.id})", origem="deterministica", confianca=0.6))
    return zs


def _zonas_repeticoes(doc, alt_tip: float) -> list[Zona]:
    """Conjuntos de >= 4 retângulos iguais, próximos e na mesma camada (possíveis vagas ou módulos)."""
    por: dict[tuple, list[tuple[str, tuple[float, float, float, float]]]] = defaultdict(list)
    for h in doc.handles_msp:
        e = doc.entidades_msp[h]
        if e.dxftype() != "LWPOLYLINE" or not e.closed:
            continue
        try:
            n = len(e)
        except Exception:  # noqa: BLE001
            continue
        if n != 4:
            continue
        c = doc.caixas_msp[h]
        w, hh = c[2] - c[0], c[3] - c[1]
        if w <= 0 or hh <= 0 or max(w, hh) < 2.5 * (alt_tip or 0.0):
            continue
        p = [(q[0], q[1]) for q in e.get_points("xy")]
        a = abs(sum(p[i][0] * p[(i + 1) % 4][1] - p[(i + 1) % 4][0] * p[i][1] for i in range(4))) / 2
        if abs(a - w * hh) > 0.05 * w * hh:
            continue
        k = (str(e.dxf.get("layer", "0")), round(math.log(w) / math.log(1.08)), round(math.log(hh) / math.log(1.08)))
        por[k].append((h, c))
    zs: list[Zona] = []
    for (camada, _a, _b), itens in por.items():
        if len(itens) < 4:
            continue
        arv = STRtree([box(*c) for _h, c in itens])
        pai = list(range(len(itens)))

        def achar(x: int) -> int:
            while pai[x] != x:
                pai[x] = pai[pai[x]]
                x = pai[x]
            return x

        for i, (_h, c) in enumerate(itens):
            folga = 0.6 * max(c[2] - c[0], c[3] - c[1])
            for j in arv.query(box(c[0] - folga, c[1] - folga, c[2] + folga, c[3] + folga)):
                if achar(i) != achar(int(j)):
                    pai[achar(i)] = achar(int(j))
        comps: dict[int, list[int]] = defaultdict(list)
        for i in range(len(itens)):
            comps[achar(i)].append(i)
        for ids in comps.values():
            if len(ids) < 4:
                continue
            cs = [itens[i][1] for i in ids]
            cx = (min(c[0] for c in cs), min(c[1] for c in cs), max(c[2] for c in cs), max(c[3] for c in cs))
            w, hh = cs[0][2] - cs[0][0], cs[0][3] - cs[0][1]
            zs.append(Zona(id="", nome=f"Conjunto de {len(ids)} retângulos iguais", tipo="outro", caixa=U.arred(cx),
                           descricao=f"{len(ids)} retângulos de {w:.2f} x {hh:.2f} na camada {camada} (possíveis vagas ou módulos)",
                           origem="deterministica", confianca=0.3, aproximada=True))
    zs.sort(key=lambda z: -int(re.search(r"\d+", z.nome).group()))  # type: ignore[union-attr]
    return zs[:6]


def _ancorar_em_repeticoes(doc, zonas: list[Zona]) -> None:
    """Rótulo sem parede (ex.: VAGAS) ao lado/dentro de um conjunto de retângulos iguais: a zona passa a ser o conjunto
    (mais o rótulo) e o conjunto, já absorvido, sai da lista."""
    reps = [z for z in zonas if z.nome.startswith("Conjunto de ") and z.caixa]
    absorvidos: list[Zona] = []
    for z in zonas:
        if not z.aproximada or z.caixa is None or z in reps or not z.evidencia:
            continue
        cs = [doc.caixas_msp[h] for h in z.evidencia if h in doc.caixas_msp]
        if not cs:
            continue
        lc: U.Caixa = (min(c[0] for c in cs), min(c[1] for c in cs), max(c[2] for c in cs), max(c[3] for c in cs))
        lx, ly = U.centro(lc)
        for r in reps:
            if r in absorvidos:
                continue
            rc = U.caixa(r.caixa)
            folga = 0.5 * max(rc[2] - rc[0], rc[3] - rc[1])
            if rc[0] - folga <= lx <= rc[2] + folga and rc[1] - folga <= ly <= rc[3] + folga:
                absorvidos.append(r)
                z.caixa = U.arred(U.uniao(rc, lc))
                z.descricao = r.descricao
                z.confianca = max(z.confianca, 0.55)
                break
    zonas[:] = [z for z in zonas if z not in absorvidos]


# ------------------------------------------------------------------ referências e convenções


def _referencias(doc, ind, fator_m: float | None, alt_tip: float) -> list[ReferenciaNomeada]:
    refs: list[ReferenciaNomeada] = []
    vistos: set[tuple] = set()
    if ind is not None:
        for r in ind.referencias:
            crit = Criterio(camadas=list(r.camadas), caixa=U.arred(r.caixa))
            vistos.add(tuple(sorted(r.camadas)))
            refs.append(ReferenciaNomeada(id="", nome=r.nome, criterio=crit, descricao=f"camada(s) {', '.join(r.camadas)}",
                                          n=r.n, caixa=U.arred(r.caixa), comprimento_m=r.comprimento_m))
    # linhas longas por (camada, cor efetiva, tipo de linha)
    grupos: dict[tuple, dict] = {}
    minimo = 6 * (alt_tip or 0.0)
    for h in doc.handles_msp:
        e = doc.entidades_msp[h]
        if e.dxftype() not in ("LINE", "LWPOLYLINE", "POLYLINE"):
            continue
        camada = str(e.dxf.get("layer", "0"))
        if NAO_BARREIRA.search(normalizar(camada)) and not BARREIRA.search(normalizar(camada)):
            continue
        c = doc.caixas_msp.get(h)
        if c is None:
            continue
        comp = max(c[2] - c[0], c[3] - c[1])
        if comp < minimo:
            continue
        k = (camada, cor_efetiva(doc, e), tipo_linha_efetivo(doc, e))
        g = grupos.setdefault(k, {"n": 0, "soma": 0.0, "caixa": c})
        g["n"] += 1
        g["soma"] += comp
        g["caixa"] = U.uniao(g["caixa"], c)
    ordenados = sorted(grupos.items(), key=lambda kv: -kv[1]["soma"])[:6]
    for (camada, cor, tl), g in ordenados:
        if (camada,) in vistos:
            continue
        adj = f"{nome_cor(cor)}" + (", tracejada" if tl not in ("CONTINUOUS", "BYLAYER", "") else "")
        nome = f"linha {nome_cor(cor)} ({camada})"
        refs.append(ReferenciaNomeada(
            id="", nome=nome[:MAX_NOME], criterio=Criterio(camadas=[camada], cor=cor, tipo_linha=None if tl == "CONTINUOUS" else tl),
            descricao=f"linhas longas {adj} na camada {camada}", n=g["n"], caixa=U.arred(g["caixa"]),
            comprimento_m=round(g["soma"] * fator_m, 1) if fator_m else None,
        ))
    return refs


def _convencoes(doc, ind) -> list[Convencao]:
    papeis = {c.nome: c.papel for c in (ind.camadas if ind is not None else [])}
    cont: Counter = Counter()
    por_cor: dict[int | None, Counter] = defaultdict(Counter)
    for h in doc.handles_msp:
        e = doc.entidades_msp[h]
        camada = str(e.dxf.get("layer", "0"))
        cor = cor_efetiva(doc, e)
        cont[cor] += 1
        por_cor[cor][camada] += 1
    out: list[Convencao] = []
    for cor, _n in cont.most_common(6):
        if cor is None:
            continue
        cams = [f"{c} ({papeis[c]})" if c in papeis else c for c, _ in por_cor[cor].most_common(3)]
        out.append(Convencao(id="", texto=f"cor {nome_cor(cor)} (ACI {cor}): " + ", ".join(cams)))
    if ind is not None:
        for g in ind.grupos:
            if g.tipo == "legenda":
                out.append(Convencao(id="", texto=f"o desenho tem uma legenda em {g.rotulo or g.id}: ela explica os símbolos"))
                break
    return out


# ------------------------------------------------------------------ entrada


def calcular(doc, ind, versao: int | None = None) -> MapaProjeto:
    """Mapa só com o passo determinístico (ids novos Z1.., R1.., C1..). Nunca levanta."""
    mapa = MapaProjeto(versao_origem=versao, estado="so_deterministico", motivo="leitura com IA ainda não feita")
    try:
        ext = doc.extensao()
        extb = (ext.x0, ext.y0, ext.x1, ext.y1) if ext else (0.0, 0.0, 1.0, 1.0)
        alt_tip = doc.altura_texto_tipica()
        fator_m = ind.fator_m if ind is not None else None
        mapa.unidade = (ind.unidade_efetiva if ind is not None else None) or doc.unidades()
        mapa.fator_m = fator_m
        zonas: list[Zona] = []
        for etapa, fn in (
            ("rótulos", lambda: _agrupar_repetidos(_zonas_de_rotulos(doc, _rotulos(doc, alt_tip), alt_tip, extb), alt_tip)[:MAX_ZONAS_ROTULO]),
            ("índice", lambda: _zonas_do_indice(ind)),
            ("repetições", lambda: _zonas_repeticoes(doc, alt_tip)),
        ):
            try:
                zonas += fn()
            except Exception:  # noqa: BLE001 - uma etapa ruim não derruba as outras
                log.warning("mapa do projeto: falha na etapa %s", etapa, exc_info=True)
                mapa.avisos.append(f"etapa '{etapa}' falhou")
        _ancorar_em_repeticoes(doc, zonas)
        for z in zonas:
            z.id = mapa.novo_id("Z")
            mapa.zonas.append(z)
        try:
            for r in _referencias(doc, ind, fator_m, alt_tip):
                r.id = mapa.novo_id("R")
                mapa.referencias.append(r)
            for c in _convencoes(doc, ind):
                c.id = mapa.novo_id("C")
                mapa.convencoes.append(c)
        except Exception:  # noqa: BLE001
            log.warning("mapa do projeto: falha em referências/convenções", exc_info=True)
            mapa.avisos.append("referências/convenções falharam")
    except Exception:  # noqa: BLE001
        log.warning("mapa do projeto: passo determinístico falhou", exc_info=True)
        mapa.avisos.append("o passo determinístico falhou")
    return mapa
