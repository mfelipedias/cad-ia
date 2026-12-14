"""Posicionar um símbolo novo JUNTO a uma parede/porta/marcação, em código (Fase 6 do plano-eficiencia).

O modelo não calcula posição: diz `junto_a` (a marcação M1, uma porta, um conjunto), opcionalmente `lado`
(esquerda|direita, vistos de dentro do cômodo, de frente para a parede) e `afastamento` (ao longo da parede,
a partir da borda do que está ao lado), e `como` (um símbolo vizinho do MESMO bloco). A função devolve onde pôr:

1. âncora = centro da marcação / do conjunto; parede = a mais próxima dela (referência `parede`/`muro` do índice
   ou, sem índice, as camadas com esse nome); Q = o ponto da parede mais perto da âncora;
2. o vizinho de referência (`como`, senão o símbolo do mesmo bloco mais próximo, preferindo os que estão numa
   parede paralela) dá o afastamento da parede (a distância dele à parede dele), a camada, a escala e os atributos;
3. a rotação é a do vizinho girada pela diferença entre a direção para onde cada um "olha" (da parede para o
   símbolo), então um interruptor numa parede à esquerda sai girado em relação ao da parede de baixo;
4. com `lado`, o símbolo vai para esse lado da âncora ao longo da parede (metade da largura dela + afastamento).

Tudo determinístico; a função devolve também `vizinho` e `parede` (handles) para a resposta e a conferência.
"""

from __future__ import annotations

import fnmatch
import math
import re
from typing import Any

from shapely.geometry import MultiLineString, Point, box
from shapely.ops import nearest_points

from cad_ia.documento.selecao import ErroSelecao, geometria_da_marcacao
from cad_ia.ferramentas_cad.cad import _arred, _casas, _doc
from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.geometria_alto_nivel import estado_atual, linhas_da_referencia, resolver_conjunto
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta

AFASTAMENTO_PADRAO_M = 0.10  # ao longo da parede, a partir da borda da âncora
DISTANCIA_PAREDE_PADRAO_M = 0.20  # sem vizinho de referência
_PAREDE = re.compile(r"pared|wall|muro|alven", re.IGNORECASE)
_RE_MARCACAO = re.compile(r"[mM](\d+)")


def _unit(x: float, y: float) -> tuple[float, float]:
    n = math.hypot(x, y)
    return (x / n, y / n) if n > 1e-12 else (0.0, 0.0)


def _marcacao(ctx: Contexto, rotulo: str):
    marcs = list(ctx.extras.get("marcacoes") or [])
    i = int(_RE_MARCACAO.fullmatch(rotulo.strip()).group(1))
    if not 1 <= i <= len(marcs):
        raise ErroFerramenta(f"marcação {rotulo} não existe (há {len(marcs)})")
    return marcs[i - 1]


def _ponto_de_referencia(ctx: Contexto, perto_de: Any) -> tuple[float, float] | None:
    """Onde o engenheiro apontou: o ponto dado ou o centro da 1ª marcação que não é seta."""
    if isinstance(perto_de, (list, tuple)) and len(perto_de) >= 2:
        return float(perto_de[0]), float(perto_de[1])
    for m in ctx.extras.get("marcacoes") or []:
        tipo = m.get("tipo") if isinstance(m, dict) else getattr(m, "tipo", None)
        if tipo == "seta":
            continue
        try:
            c = geometria_da_marcacao(m).centroid
            return c.x, c.y
        except ErroSelecao:
            continue
    return None


def _ancora(ctx: Contexto, doc: Any, estado: Any, junto_a: Any, perto_de: Any = None) -> tuple[Any, list[str]]:
    """(forma da âncora, handles dela). Marcação -> a área dela; conjunto/handle/camada -> a união das caixas."""
    if isinstance(junto_a, (list, tuple)) and len(junto_a) >= 2 and all(isinstance(v, (int, float)) for v in junto_a[:2]):
        return Point(float(junto_a[0]), float(junto_a[1])), []
    texto = str(junto_a).strip()
    if _RE_MARCACAO.fullmatch(texto):
        try:
            m = _marcacao(ctx, texto)
            if getattr(m, "tipo", None) == "seta" or (isinstance(m, dict) and m.get("tipo") == "seta"):
                pts = m.pontos if not isinstance(m, dict) else m["pontos"]
                return Point(float(pts[0][0]), float(pts[0][1])), []
            return geometria_da_marcacao(m), []
        except ErroSelecao as e:
            raise ErroFerramenta(str(e)) from None
    hs = [h for h in resolver_conjunto(ctx, doc, texto) if not h.startswith("novo-")]
    simbolos = [h for h in hs if estado.tipo(h) == "INSERT"]
    if simbolos:  # um conjunto misto (a porta e as paredes que cruzam a marcação): a âncora é o símbolo, não a caixa de tudo
        hs = simbolos
        ref = _ponto_de_referencia(ctx, perto_de)
        if len(hs) > 1 and ref is not None:  # várias portas no desenho: a que está mais perto de onde o engenheiro apontou
            def dist(h: str) -> float:
                c = estado.caixa(h)
                return math.hypot((c[0] + c[2]) / 2 - ref[0], (c[1] + c[3]) / 2 - ref[1]) if c else math.inf

            hs = [min(hs, key=dist)]
    caixas = [c for c in (estado.caixa(h) for h in hs) if c]
    if not caixas:
        raise ErroFerramenta(f"junto_a={texto}: sem geometria")
    return box(min(c[0] for c in caixas), min(c[1] for c in caixas), max(c[2] for c in caixas), max(c[3] for c in caixas)), hs


def _paredes(ctx: Contexto, doc: Any, estado: Any, caixa_busca: tuple[float, float, float, float]) -> tuple[MultiLineString, list[str]]:
    """Traços das paredes: referência `parede`/`muro` do índice (se houver) ou as camadas com esse nome."""
    hs: list[str] = []
    for nome in ("parede", "muro"):
        try:
            hs = list(resolver_conjunto(ctx, doc, nome))
        except ErroFerramenta:
            hs = []
        if hs:
            break
    if not hs:
        for c in doc.camadas():
            if _PAREDE.search(c.nome):
                achados, _ = doc.buscar_handles(None, c.nome, None, None, None, None)
                hs += list(achados)
    if not hs:
        raise ErroFerramenta("não achei paredes (referência 'parede'/'muro' nem camada com esse nome); dê o ponto com ponto=[x, y]")
    return linhas_da_referencia(estado, hs), hs


def _entidade_real(doc: Any, h: str) -> Any:
    """Entidade do desenho (modelo `Entidade`) ou None (handle provisório `novo-N`, inexistente)."""
    try:
        return None if str(h).startswith("novo-") else doc.entidade(h)
    except Exception:  # noqa: BLE001
        return None


def _tipo_bloco(e: Any) -> str | None:
    return e.bloco.nome if getattr(e, "bloco", None) else None


def _frente(doc: Any, estado: Any, paredes: MultiLineString, ponto: tuple[float, float]) -> tuple[tuple[float, float], float, Point]:
    """Direção da parede para o ponto (unitária), distância e o ponto Q da parede."""
    p = Point(*ponto)
    q = nearest_points(paredes, p)[0]
    d = p.distance(q)
    return _unit(p.x - q.x, p.y - q.y), d, q


def calcular_posicao(
    ctx: Contexto, bloco: str | None, junto_a: Any, lado: str | None = None, afastamento: float | None = None, como: Any = None,
    perto_de: Any = None,
) -> dict:
    doc = _doc(ctx)
    estado = estado_atual(ctx, doc)
    casas = _casas(doc)
    ancora, hs_ancora = _ancora(ctx, doc, estado, junto_a, perto_de)
    c = ancora.centroid
    paredes, _hs_p = _paredes(ctx, doc, estado, ancora.bounds)
    q = nearest_points(paredes, c)[0]
    n = _unit(c.x - q.x, c.y - q.y)
    sem_lado_da_ancora = c.distance(q) < 1e-6 or (hs_ancora and ancora.distance(q) < 1e-6)  # a âncora está na parede (porta)

    # vizinho de referência: `como`, senão o símbolo do mesmo bloco mais perto (de preferência numa parede paralela)
    viz = None
    if como is not None:
        hv = resolver_conjunto(ctx, doc, str(como)) if not isinstance(como, list) else list(como)
        viz = next((e for e in (_entidade_real(doc, h) for h in hv) if e is not None and _tipo_bloco(e)), None)
    nome_bloco = bloco or (viz and _tipo_bloco(viz))
    if viz is None and nome_bloco:
        candidatos = [e for e in doc.buscar(bloco=nome_bloco, limite=400) if e.geometria and e.geometria.get("ponto")]
        if candidatos:
            def custo(e: Any) -> float:
                pt = e.geometria["ponto"]
                n_e, d_e, _q = _frente(doc, estado, paredes, (float(pt[0]), float(pt[1])))
                paralela = abs(n_e[0] * n[1] - n_e[1] * n[0]) < 0.2  # mesma direção de parede (n paralelo ou oposto)
                return math.hypot(pt[0] - q.x, pt[1] - q.y) * (1.0 if paralela else 2.5)
            viz = min(candidatos, key=custo)
    if not nome_bloco:
        raise ErroFerramenta("informe o nome do bloco (ou como=<símbolo vizinho>)")

    # distância à parede, rotação, camada, escala e atributos do vizinho
    fator = _fator_m(ctx, doc)
    dist = DISTANCIA_PAREDE_PADRAO_M / fator
    rot, camada, escala, atributos, rotulo_viz = 0.0, None, None, {}, None
    if viz is not None:
        pv = viz.geometria["ponto"]
        n_v, d_v, _qv = _frente(doc, estado, paredes, (float(pv[0]), float(pv[1])))
        if 0 < d_v < 5 / fator:
            dist = d_v
        rot_v = float(viz.bloco.rotacao or 0.0)
        if n == (0.0, 0.0) or sem_lado_da_ancora:
            n = n_v  # âncora na parede: o lado é o do vizinho
        a_novo, a_viz = math.degrees(math.atan2(n[1], n[0])), math.degrees(math.atan2(n_v[1], n_v[0]))
        rot = (rot_v + a_novo - a_viz) % 360
        camada = viz.camada
        escala = viz.bloco.escala[0] if viz.bloco.escala else None
        atributos = dict(viz.bloco.atributos or {})
        rotulo_viz = viz.handle
    if n == (0.0, 0.0):  # sem vizinho e a âncora na parede: lado do centro do desenho
        ext = doc.extensao()
        centro = ((ext.x0 + ext.x1) / 2, (ext.y0 + ext.y1) / 2) if ext else (c.x, c.y)
        n = _unit(centro[0] - q.x, centro[1] - q.y) or (0.0, 1.0)
    # posição: o ponto da parede + a distância dela, e o deslocamento ao longo da parede se pediram `lado`
    px, py = q.x + n[0] * dist, q.y + n[1] * dist
    nota: list[str] = []
    if not lado and hs_ancora and afastamento is None:
        # "ao lado da porta" sem dizer o lado: o lado da marcação (onde o engenheiro apontou); sem marcação, a esquerda
        marcas = [m for m in (ctx.extras.get("marcacoes") or []) if (getattr(m, "tipo", None) or (m.get("tipo") if isinstance(m, dict) else None)) != "seta"]
        alvo = None
        if marcas:
            try:
                alvo = geometria_da_marcacao(marcas[0]).centroid
            except ErroSelecao:
                alvo = None
        direita_ = (-n[1], n[0])
        lado = "esquerda" if alvo is None else ("direita" if (alvo.x - c.x) * direita_[0] + (alvo.y - c.y) * direita_[1] > 0 else "esquerda")
        nota.append(f"lado {lado} escolhido (o da marcação)" if alvo is not None else "lado esquerda (padrão)")
    if lado:
        l = lado.strip().lower()
        direita = (-n[1], n[0])  # de frente para a parede (olhando -n), a direita
        if l in ("direita", "dir", "right"):
            t = direita
        elif l in ("esquerda", "esq", "left"):
            t = (-direita[0], -direita[1])
        else:
            raise ErroFerramenta("lado: 'esquerda' ou 'direita' (vistos de dentro do cômodo, de frente para a parede)")
        minx, miny, maxx, maxy = ancora.bounds
        meia = 0.5 * (abs(t[0]) * (maxx - minx) + abs(t[1]) * (maxy - miny)) if hs_ancora else 0.0
        folga = afastamento if afastamento is not None else AFASTAMENTO_PADRAO_M / fator
        px, py = px + t[0] * (meia + folga), py + t[1] * (meia + folga)
        nota.append(f"{l} da âncora, a {_arred(meia + folga, casas)} dela")
    elif afastamento:
        nota.append("afastamento ignorado (sem lado)")
    return {
        "ponto": _arred([px, py], casas), "rotacao": round(rot, 2), "bloco": nome_bloco, "camada": camada, "escala": escala,
        "atributos": atributos, "vizinho": rotulo_viz, "distancia_da_parede": _arred(float(dist), casas), "nota": "; ".join(nota),
    }


def _fator_m(ctx: Contexto, doc: Any) -> float:
    try:
        from cad_ia.ferramentas_cad.cad import _indice

        ind = _indice(ctx)
        if ind is not None and ind.fator_m:
            return float(ind.fator_m)
    except Exception:  # noqa: BLE001
        pass
    return {"m": 1.0, "cm": 0.01, "mm": 0.001}.get(str(doc.unidades() or "m"), 1.0)


class EntradaPosicionar(Entrada):
    bloco: str | None = None
    junto_a: Any  # M1 (marcação), conjunto/handle (a porta) ou [x, y]
    lado: str | None = None  # esquerda|direita da âncora, ao longo da parede
    afastamento: float | None = None  # ao longo da parede, da borda da âncora (padrão 0,10 m)
    como: Any = None  # símbolo vizinho do mesmo bloco


@ferramenta("posicionar_junto", "Posição junto à parede mais próxima de junto_a (ponto, rotação, camada, atributos do vizinho).")
def posicionar_junto(ctx: Contexto, entrada: EntradaPosicionar) -> dict:
    return calcular_posicao(ctx, entrada.bloco, entrada.junto_a, entrada.lado, entrada.afastamento, entrada.como)
