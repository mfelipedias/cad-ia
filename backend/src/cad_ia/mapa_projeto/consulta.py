"""API pública do mapa para o contexto da IA e para as ferramentas: funções puras, sem I/O de rede.

- `recorte(mapa, indice, doc, alvo, ...)`: poucas linhas dizendo onde o alvo está e o que há em volta.
- `resolver(mapa, nome)`: acha uma zona ou referência pelo nome como o usuário fala (tolerante).
- `handles_de(doc, item)` / `caixa_de(item)`: o que as ferramentas usam depois de resolver.
"""

from __future__ import annotations

import difflib
import math
from typing import Any

from shapely import LineString, box

from cad_ia.mapa_projeto import util as U
from cad_ia.mapa_projeto.esquema import MapaProjeto, ReferenciaNomeada, Zona
from cad_ia.mapa_projeto.referencias import handles_do_criterio, nome_cor

# zonas que descrevem a folha/tabela e não o lugar físico: não entram em "onde está" nem em vizinhas
NAO_ESPACIAIS = ("folha/vista", "tabela/legenda/carimbo")
SETORES = ("leste", "nordeste", "norte", "noroeste", "oeste", "sudoeste", "sul", "sudeste")


# ------------------------------------------------------------------ alvo


def caixa_do_alvo(alvo: Any) -> U.Caixa | None:
    """Caixa [x0,y0,x1,y1], ou lista de marcações (Marcacao/dict com `pontos`), ou ponto [x, y]."""
    if alvo is None:
        return None
    if isinstance(alvo, (list, tuple)) and len(alvo) == 4 and all(isinstance(v, (int, float)) for v in alvo):
        return U.caixa(alvo)
    if isinstance(alvo, (list, tuple)) and len(alvo) == 2 and all(isinstance(v, (int, float)) for v in alvo):
        return (float(alvo[0]), float(alvo[1]), float(alvo[0]), float(alvo[1]))
    pts: list[tuple[float, float]] = []
    for m in alvo if isinstance(alvo, (list, tuple)) else [alvo]:
        ps = m.get("pontos") if isinstance(m, dict) else getattr(m, "pontos", None)
        for p in ps or []:
            try:
                if isinstance(p, dict):
                    pts.append((float(p["x"]), float(p["y"])))
                elif hasattr(p, "x"):
                    pts.append((float(p.x), float(p.y)))
                else:
                    pts.append((float(p[0]), float(p[1])))
            except (KeyError, TypeError, ValueError, IndexError):
                continue
    if not pts:
        return None
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


# ------------------------------------------------------------------ formatação


def _num(v: float) -> str:
    return (f"{v:.1f}" if v < 100 else f"{v:.0f}").replace(".", ",")


def _dist(v: float, fator_m: float | None) -> str:
    if fator_m:
        m = v * fator_m
        if m < 0.05:
            return "encostada"
        return f"{_num(m)} m" if m < 1000 else f"{_num(m / 1000)} km"
    return "encostada" if v <= 1e-9 else f"{_num(v)} un"


def _setor(dx: float, dy: float) -> str:
    ang = math.degrees(math.atan2(dy, dx)) % 360
    return SETORES[int((ang + 22.5) // 45) % 8]


def _prep(setor: str) -> str:
    return f"a {setor}" if setor in ("leste", "oeste", "nordeste", "noroeste", "sudeste", "sudoeste") else f"ao {setor}"


def _vetor(alvo: U.Caixa, c: U.Caixa) -> tuple[float, float]:
    """Do centro do alvo ao ponto mais próximo da caixa c."""
    ax, ay = U.centro(alvo)
    px, py = min(max(ax, c[0]), c[2]), min(max(ay, c[1]), c[3])
    if (px, py) == (ax, ay):  # centro dentro de c: usa a direção ao centro de c
        px, py = U.centro(c)
    return px - ax, py - ay


# ------------------------------------------------------------------ distância a referências


def _distancia_geom(doc, h: str, alvo: U.Caixa) -> tuple[float, tuple[float, float]] | None:
    """(distância, vetor do centro do alvo ao ponto mais próximo) usando a geometria real de LINE/LWPOLYLINE."""
    e = doc.entidades_msp.get(h)
    c = doc.caixas_msp.get(h)
    if e is None or c is None:
        return None
    pts = None
    try:
        t = e.dxftype()
        if t == "LINE":
            pts = [tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2]]
        elif t == "LWPOLYLINE":
            pts = [(p[0], p[1]) for p in e.get_points("xy")]
            if e.closed and len(pts) > 2:
                pts.append(pts[0])
    except Exception:  # noqa: BLE001
        pts = None
    if pts and len(pts) >= 2:
        from shapely import Point

        a = box(*alvo) if U.area(alvo) > 0 else Point(alvo[0], alvo[1])
        ls = LineString(pts)
        d = ls.distance(a)
        ax, ay = U.centro(alvo)
        p = ls.interpolate(ls.project(Point(ax, ay)))  # ponto da linha mais perto do CENTRO: dá a direção (a caixa pode ser paralela)
        return d, (p.x - ax, p.y - ay)
    cc = U.caixa(c)
    return U.distancia(alvo, cc), _vetor(alvo, cc)  # type: ignore[arg-type]


def _mais_perto(doc, r: ReferenciaNomeada, alvo: U.Caixa, raio: float) -> tuple[float, tuple[float, float]] | None:
    if doc is None:
        c = U.caixa(r.caixa) if r.caixa else None
        if c is None:
            return None
        d = U.distancia(alvo, c)
        return (d, _vetor(alvo, c)) if d <= raio else None
    crit = r.criterio.model_copy(deep=True)
    janela = (alvo[0] - raio, alvo[1] - raio, alvo[2] + raio, alvo[3] + raio)
    crit.caixa = list(janela)
    melhor = None
    for h in handles_do_criterio(doc, crit, limite=3000)[:400]:
        v = _distancia_geom(doc, h, alvo)
        if v is not None and v[0] <= raio and (melhor is None or v[0] < melhor[0]):
            melhor = v
    return melhor


# ------------------------------------------------------------------ recorte


def recorte(mapa: MapaProjeto | None, indice, doc, alvo: Any, *, raio: float | None = None, limite_caracteres: int = 600) -> str:
    """Poucas linhas com o que o mapa sabe em volta do alvo (caixa, ponto ou marcações). Vazio se nada ajuda."""
    try:
        return _recorte(mapa, indice, doc, alvo, raio, limite_caracteres)
    except Exception:  # noqa: BLE001 - o contexto da IA nunca pode quebrar por causa do mapa
        return ""


def _aprox(z: Zona) -> str:
    return ", aprox." if z.aproximada and not z.confirmada else ""


def _recorte(mapa, indice, doc, alvo, raio, limite) -> str:
    if mapa is None or not (mapa.zonas or mapa.referencias or mapa.convencoes):
        return ""
    a = caixa_do_alvo(alvo)
    if a is None:
        return ""
    fator = mapa.fator_m or getattr(indice, "fator_m", None)
    zonas = [(z, U.caixa(z.caixa)) for z in mapa.zonas if z.caixa and U.caixa(z.caixa)]
    todas = [c for _z, c in zonas]
    if raio is None:
        if fator:
            raio = 40.0 / fator  # 40 m
        elif todas:
            u = todas[0]
            for c in todas[1:]:
                u = U.uniao(u, c)
            raio = 0.25 * math.hypot(u[2] - u[0], u[3] - u[1])
        else:
            raio = 10 * max(a[2] - a[0], a[3] - a[1], 1.0)
    ax, ay = U.centro(a)
    # zonas de contorno aproximado e confiança baixa (palpite) só atrapalham: ficam fora do "onde está"
    esp = [(z, c) for z, c in zonas if z.tipo not in NAO_ESPACIAIS and not (z.aproximada and z.confianca < 0.45 and not z.confirmada)]
    dentro = sorted([(z, c) for z, c in esp if U.contem(c, ax, ay)], key=lambda t: (not t[0].confirmada, t[0].aproximada, U.area(t[1])))
    linhas: list[str] = []
    ver = " (verificar)" if any(z.verificar for z, _ in dentro[:1]) else ""
    if dentro:
        z, c = dentro[0]
        txt = f"o alvo está em «{z.nome}» ({z.tipo}{', aprox.' if z.aproximada and not z.confirmada else ''}){ver}"
        if len(dentro) > 1:
            txt += f", dentro de «{dentro[1][0].nome}»"
        linhas.append(txt + ".")
    ids_dentro = {z.id for z, _ in dentro}

    # vizinhas: por setor cardeal, a mais próxima de contorno firme (recinto fechado, confirmada ou da IA) e, se houver,
    # uma de contorno aproximado ainda mais perto (palpite: vem depois)
    cand: dict[str, tuple[float, Zona]] = {}
    for z, c in esp:
        if z.id in ids_dentro:
            continue
        d = U.distancia(a, c)
        if d > raio:
            continue
        dx, dy = _vetor(a, c)
        s = _setor(dx, dy)
        card = s if s in ("norte", "sul", "leste", "oeste") else ("leste" if abs(dx) >= abs(dy) and dx > 0 else "oeste" if abs(dx) >= abs(dy) else "norte" if dy > 0 else "sul")
        firme = not (z.aproximada and not z.confirmada)
        chave_ = card if firme else card + "~"
        if chave_ not in cand or (not z.confirmada, d) < (not cand[chave_][1].confirmada, cand[chave_][0]):  # confirmada vence a mais perto
            cand[chave_] = (d, z)
    for k in [k for k in cand if k.endswith("~")]:  # o palpite só entra se estiver mais perto que o firme do mesmo lado
        firme = cand.get(k[:-1])
        if firme is not None and firme[0] <= cand[k][0]:
            del cand[k]
    cand = {k.rstrip("~") + ("*" if k.endswith("~") else ""): v for k, v in cand.items()}
    viz = sorted(((d, k.rstrip("*"), z) for k, (d, z) in cand.items()), key=lambda t: (not t[2].confirmada, t[0]))  # confirmadas primeiro
    if not dentro and len(viz) >= 2:
        # entre: as duas mais próximas em lados opostos, se houver
        opostos = {"leste": "oeste", "oeste": "leste", "norte": "sul", "sul": "norte"}
        par = next(((x, y) for x in viz for y in viz if x is not y and opostos[x[1]] == y[1]), None)
        if par is not None:
            (d1, k1, z1), (d2, k2, z2) = par
            linhas.append(f"o alvo está entre «{z1.nome}» ({_prep(k1)}, {_dist(d1, fator)}{_aprox(z1)}) e «{z2.nome}» ({_prep(k2)}, {_dist(d2, fator)}{_aprox(z2)}).")
            viz = [t for t in viz if t[2].id not in (z1.id, z2.id)]
    elif not dentro and not viz:
        linhas.append("o alvo está fora das zonas mapeadas.")
    if viz:
        linhas.append("zonas vizinhas: " + "; ".join(f"«{z.nome}» {_prep(k)} ({_dist(d, fator)}{', aprox.' if z.aproximada and not z.confirmada else ''})" for d, k, z in viz[:4]) + ".")

    # referências nomeadas próximas
    refs: list[tuple[float, str, ReferenciaNomeada]] = []
    for r in mapa.referencias:
        v = _mais_perto(doc, r, a, raio)
        if v is not None:
            d, (dx, dy) = v
            refs.append((d, _setor(dx, dy) if d > 1e-9 else "", r))
    refs.sort(key=lambda t: t[0])
    if refs:
        partes = []
        for d, s, r in refs[:3]:
            crit = r.criterio
            det = ", ".join(x for x in (f"cor {nome_cor(crit.cor)}" if crit.cor else "", ("camada " + "/".join(crit.camadas[:2])) if crit.camadas else "") if x)
            onde = "toca o alvo" if d <= 1e-9 else f"{_prep(s)}, a {_dist(d, fator)}" if _dist(d, fator) != "encostada" else f"{_prep(s)}, encostada"
            partes.append(f"«{r.nome}» {onde}" + (f" ({det})" if det else ""))
        linhas.append("referências: " + "; ".join(partes) + ".")

    # convenções relevantes: as que citam a cor ou camada de uma referência mostrada; senão as 2 primeiras
    conv = []
    if mapa.convencoes:
        chaves = set()
        for _d, _s, r in refs[:3]:
            chaves |= {x.casefold() for x in r.criterio.camadas}
            if r.criterio.cor:
                chaves.add(nome_cor(r.criterio.cor))
        rel = [c for c in mapa.convencoes if any(k and k in c.texto.casefold() for k in chaves)]
        conv = (rel or mapa.convencoes)[:2]
    if conv:
        linhas.append("convenções: " + "; ".join(c.texto for c in conv) + ".")

    if not linhas:
        return ""
    return _caber(linhas, limite)


def _caber(linhas: list[str], limite: int) -> str:
    """Junta as linhas (cada uma com maiúscula inicial) respeitando o limite: corta as de menor prioridade."""
    ls = [l[0].upper() + l[1:] for l in linhas]
    while ls and len("\n".join(ls)) > limite:
        if len(ls) > 1:
            ls.pop()  # a última (convenções, depois referências...) é a menos prioritária
        else:
            ls[0] = ls[0][: max(0, limite - 1)].rstrip() + "…"
            break
    return "\n".join(ls)


# ------------------------------------------------------------------ resolver


def buscar(mapa: MapaProjeto | None, nome: str, limite: int = 5) -> list[tuple[float, Zona | ReferenciaNomeada]]:
    if mapa is None or not str(nome or "").strip():
        return []
    q = U.chave(nome)
    bruto = str(nome).strip().upper()
    itens: list[Zona | ReferenciaNomeada] = [*mapa.zonas, *mapa.referencias]
    for it in itens:
        if it.id == bruto:
            return [(100.0, it)]
    qt = set(q.split())
    saida = []
    for it in itens:
        nomes = [it.nome, getattr(it, "nome_original", None), *getattr(it, "aliases", [])]
        k, kt = "", set()
        for n in nomes:
            if not n:
                continue
            kn = U.chave(n)
            if kn == q or (qt and qt <= set(kn.split()) and not (qt <= kt)):
                k, kt = kn, set(kn.split())
                if kn == q:
                    break
        if not kt:
            k = U.chave(it.nome)
            kt = set(k.split())
        if not kt or not qt:
            continue
        if k == q:
            s = 100.0
        elif qt <= kt:
            s = 85.0 - 3 * (len(kt) - len(qt))
        elif kt <= qt:
            s = 70.0 - 3 * (len(qt) - len(kt))
        else:
            r = difflib.SequenceMatcher(None, q, k).ratio()
            s = 60.0 * r if r >= 0.8 else 0.0
        if s >= 50:
            s += 2 if getattr(it, "confirmada", False) else 0
            s -= 5 if getattr(it, "verificar", False) else 0
            saida.append((s, it))
    saida.sort(key=lambda t: -t[0])
    return saida[:limite]


def resolver(mapa: MapaProjeto | None, nome: str) -> Zona | ReferenciaNomeada | None:
    """A melhor zona ou referência para "galpao manutencao", "vagas", "linha cinza"... (None se nada convence)."""
    r = buscar(mapa, nome, 1)
    return r[0][1] if r else None


def caixa_de(item: Zona | ReferenciaNomeada) -> list[float] | None:
    return item.caixa


def handles_de(doc, item: Zona | ReferenciaNomeada, limite: int = 2000) -> list[str]:
    """Entidades do desenho que a zona contém (as que tocam a caixa) ou que a referência seleciona."""
    if isinstance(item, ReferenciaNomeada):
        return handles_do_criterio(doc, item.criterio)[:limite]
    if not item.caixa:
        return []
    return doc.consultar(item.caixa, limite=limite, precisa=False)[0]


# ------------------------------------------------------------------ zonas/referências citadas no pedido

_GENERICAS = {"linha", "linhas", "caixa", "caixas", "area", "areas", "ambiente", "zona", "lado", "texto", "objeto", "simbolo", "camada", "cor", "desenho", "planta", "para", "entre", "essa", "esse", "mais", "perto", "longe"}


_DEMONSTRATIVOS = {"essa", "esse", "esta", "este", "dessa", "desse", "desta", "deste", "nessa", "nesse", "aquela", "aquele", "aquelas", "aqueles", "essas", "esses"}


def citadas(mapa: MapaProjeto | None, texto: str, maximo: int = 2) -> list[Zona | ReferenciaNomeada]:
    """Zonas/referências do mapa que o texto do pedido cita pelo nome (sequências de 1 a 3 palavras, as maiores primeiro).
    Palavra solta só vale se for palavra do nome (não fuzzy) e não for genérica ("linha", "caixa")."""
    if mapa is None or not (mapa.zonas or mapa.referencias):
        return []
    palavras = [p for p in U.chave(texto or "").split() if p]
    achados: list[Zona | ReferenciaNomeada] = []
    usadas: set[int] = set()
    for n in (3, 2, 1):
        for i in range(len(palavras) - n + 1):
            if any(j in usadas for j in range(i, i + n)):
                continue
            if i > 0 and palavras[i - 1] in _DEMONSTRATIVOS:  # "essa caixa de passagem": descreve o alvo, não cita uma zona
                continue
            trecho = palavras[i : i + n]
            if n == 1 and (len(trecho[0]) < 4 or trecho[0] in _GENERICAS):
                continue
            r = buscar(mapa, " ".join(trecho), 1)
            if not r or (n == 1 and r[0][0] < 70) or (n > 1 and r[0][0] < 60):
                continue
            it = r[0][1]
            if any(it is a for a in achados):
                continue
            achados.append(it)
            usadas.update(range(i, i + n))
            if len(achados) >= maximo:
                return achados
    return achados


def onde_fica(item: Zona | ReferenciaNomeada, alvo: Any = None, fator_m: float | None = None) -> str:
    """Uma frase: onde fica a zona/referência citada (caixa e, se há alvo, direção e distância dele)."""
    c = U.caixa(item.caixa) if item.caixa else None
    if c is None:
        return ""
    u = " m" if fator_m else " un"
    f = fator_m or 1.0
    larg, alt = (c[2] - c[0]) * f, (c[3] - c[1]) * f
    marca = ""
    if isinstance(item, Zona):
        marca = f"{item.tipo}{', confirmada' if item.confirmada else ''}{', aprox.' if item.aproximada and not item.confirmada else ''}"
    else:
        crit = item.criterio
        marca = "referência" + (f", cor {nome_cor(crit.cor)}" if crit.cor else "") + (f", camada {'/'.join(crit.camadas[:2])}" if crit.camadas else "")
    txt = f"«{item.nome}» ({marca}) ocupa x {_num(c[0])} a {_num(c[2])}, y {_num(c[1])} a {_num(c[3])} ({_num(larg)}×{_num(alt)}{u})"
    a = caixa_do_alvo(alvo)
    if a is not None:
        d = U.distancia(a, c)
        if d <= 1e-9:
            txt += ", junto ao alvo"
        else:
            dx, dy = _vetor(a, c)
            txt += f", {_prep(_setor(dx, dy))} do alvo, a {_dist(d, fator_m)}"
    return txt + "."
