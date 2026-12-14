"""Checagem determinística que acompanha o retorno de TODA ferramenta de edição.

É o que a IA lê no lugar da imagem: calculada em código comparando o rascunho antes e depois da
ferramenta (sem modelo, sem render). Curta: o resumo do que mudou, o deslocamento aplicado e,
em `alertas`, só o que for anormal:

- apagar em área marcada: entidades que RESTAM inteiras dentro e as que só cruzam a borda;
- pontas de eletroduto (LINE/LWPOLYLINE) que encostavam num símbolo movido e agora ficaram soltas;
- trechos ortogonais que ficaram inclinados (ponta arrastada com `levar_conexoes`);
- símbolos movidos/criados que passaram a se sobrepor a outros;
- itens que saíram da extensão do desenho.

`Estado` lê o desenho como está no rascunho (cópias virtuais da simulação) ou na versão base.
O ponto de entrada é `anexar_checagem`, chamado por `Ferramenta.chamar` (registro.py); ela nunca
derruba a ferramenta: em qualquer falha, o retorno segue sem `checagem`.
"""

from __future__ import annotations

import base64
import logging
import math
import re
from collections import Counter
from typing import Any

from cad_ia.alteracoes import ErroOperacao, contar_novos, simular
from cad_ia.alteracoes.script_op import op_script_unica
from cad_ia.documento.geometria import geometria
from cad_ia.modelos import OpAdicionar, OpModificar, OpRemover, OpScript, OpTransformar

log = logging.getLogger("cad_ia.ferramentas_cad")

LIMITE_ALERTAS = 5
TETO_CHECAGEM = 3000  # handles tocados no rascunho acima dos quais a checagem completa é pulada
MAX_SIMBOLOS_CHECADOS = 300  # sobreposição e pontas soltas: teto de símbolos analisados por chamada
SOBREPOSICAO_MINIMA = 0.05  # fração da menor caixa que precisa se sobrepor para contar
TOLERANCIA_ANGULO = math.radians(0.5)

# camadas cujas pontas NÃO contam como eletroduto solto: paredes, contornos, cotas, textos...
_NAO_CONDUTOR = re.compile(
    r"parede|muro|wall|alvenar|divis|contorno|limite|terreno|canaleta|eixo|cota|dim|hatch|hachura|"
    r"legenda|text|carimbo|viewport|defpoints|moldura|selo|folha|grid|malha|lote",
    re.IGNORECASE,
)

_MM_POR_UNIDADE = {"mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0, "dam": 1e4, "hm": 1e5, "km": 1e6,
                   "in": 25.4, "ft": 304.8, "yd": 914.4, "mi": 1_609_344.0, "mil": 0.0254}


# ---------------------------------------------------------------- estado do desenho


class Estado:
    """O desenho como está depois de aplicar `ap` (None = versão base), somente leitura."""

    def __init__(self, doc, ap=None) -> None:
        self.doc = doc
        self.ap = ap

    def entidade(self, h: str):
        """Entidade ezdxf (cópia virtual se o rascunho mexeu nela); None se não existe ou foi apagada."""
        if self.ap is not None:
            if h in self.ap.novos:
                return self.ap.novos[h]
            if h in self.ap.estado:
                return self.ap.estado[h]
        if h.startswith("novo-"):
            return None
        try:
            return self.doc.entidade_dxf(h)
        except Exception:  # noqa: BLE001
            return None

    def _virtual(self, h: str) -> bool:
        return self.ap is not None and (h in self.ap.novos or h in self.ap.estado)

    def caixa(self, h: str):
        e = self.entidade(h)
        if e is None:
            return None
        if self._virtual(h):
            return self.ap.caixa(e)
        return self.doc.caixa_de(h) or self.doc._calc.caixa(e)

    def geom(self, h: str) -> dict:
        e = self.entidade(h)
        return geometria(e) if e is not None else {}

    def tipo(self, h: str) -> str | None:
        e = self.entidade(h)
        return e.dxftype() if e is not None else None

    def camada(self, h: str) -> str:
        e = self.entidade(h)
        return str(e.dxf.get("layer", "0")) if e is not None else ""

    def handles_novos(self) -> list[str]:
        return [h for h, e in self.ap.novos.items() if e is not None] if self.ap is not None else []


def tolerancia(doc) -> float:
    """~2 mm na unidade do desenho (sem unidade: 1e-5 da extensão): tolerância de 'encostar'."""
    try:
        fator = _MM_POR_UNIDADE.get(doc.unidades() or "")
    except Exception:  # noqa: BLE001
        fator = None
    if fator:
        return 2.0 / fator
    ext = doc.extensao()
    tam = max(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 1.0
    return max(tam * 1e-5, 1e-9)


# ---------------------------------------------------------------- simulação com cache


def guardar_simulacao(ctx, ap) -> None:
    ctx.extras["_sim"] = (list(ctx.rascunho.operacoes), ap)


def simulacao(ctx, ate: int | None = None):
    """Aplicador do rascunho (ou das `ate` primeiras operações); None se não há operações.
    Reaproveita a simulação que a ferramenta acabou de fazer em `_validar_e_acrescentar`."""
    ops = list(ctx.rascunho.operacoes if ate is None else ctx.rascunho.operacoes[:ate])
    if not ops:
        return None
    cache = ctx.extras.get("_sim")
    if cache and len(cache[0]) == len(ops) and all(a is b for a, b in zip(cache[0], ops)):
        return cache[1]
    if op_script_unica(ops) is not None:
        raise ErroOperacao("o rascunho tem script")
    ap = simular(ctx.rascunho.model_copy(update={"operacoes": ops}))
    ctx.extras["_sim"] = (ops, ap)
    return ap


# ---------------------------------------------------------------- utilidades de geometria


def _centro(c) -> tuple[float, float]:
    return ((c[0] + c[2]) / 2, (c[1] + c[3]) / 2)


def _area(c) -> float:
    return max(0.0, c[2] - c[0]) * max(0.0, c[3] - c[1])


def _inter(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _expandir(c, m: float):
    return (c[0] - m, c[1] - m, c[2] + m, c[3] + m)


def _dentro(p, c, tol: float) -> bool:
    return c[0] - tol <= p[0] <= c[2] + tol and c[1] - tol <= p[1] <= c[3] + tol


def pontas(est: Estado, h: str) -> list[tuple[int, tuple[float, float]]]:
    """Pontas (índice do vértice, ponto) de uma LINE ou LWPOLYLINE aberta."""
    t = est.tipo(h)
    try:
        g = est.geom(h)
        if t == "LINE":
            return [(0, tuple(g["inicio"][:2])), (1, tuple(g["fim"][:2]))]
        if t == "LWPOLYLINE" and not g.get("fechada") and len(g.get("pontos", [])) >= 2:
            pts = g["pontos"]
            return [(0, tuple(pts[0][:2])), (len(pts) - 1, tuple(pts[-1][:2]))]
    except (KeyError, TypeError, IndexError):
        pass
    return []


def trechos(est: Estado, h: str) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Trechos retos (sem arco) de uma LINE/LWPOLYLINE."""
    t = est.tipo(h)
    try:
        g = est.geom(h)
        if t == "LINE":
            return [(tuple(g["inicio"][:2]), tuple(g["fim"][:2]))]
        if t == "LWPOLYLINE":
            pts = [tuple(p[:2]) for p in g["pontos"]]
            bul = g.get("bulges") or [0.0] * len(pts)
            n = len(pts)
            return [(pts[i], pts[(i + 1) % n]) for i in range(n if g.get("fechada") else n - 1) if not bul[i]]
    except (KeyError, TypeError, IndexError):
        pass
    return []


def _desvio_ortogonal(a, b) -> float | None:
    """Ângulo (rad) entre o trecho e o eixo X/Y mais próximo; None se tem comprimento zero."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if math.hypot(dx, dy) < 1e-12:
        return None
    ang = math.atan2(dy, dx) % (math.pi / 2)
    return min(ang, math.pi / 2 - ang)


def e_condutor(est: Estado, h: str) -> bool:
    """LINE/LWPOLYLINE aberta fora de camadas de parede, contorno, cota ou texto."""
    return est.tipo(h) in ("LINE", "LWPOLYLINE") and not _NAO_CONDUTOR.search(est.camada(h))


# ---------------------------------------------------------------- análises


def _fmt(v: float, casas: int) -> str:
    x = round(v, casas)
    return str(int(x)) if x == int(x) else str(x)


def _contagem(est: Estado, hs: list[str], max_itens: int = 3) -> str:
    por_tipo = Counter(est.tipo(h) for h in hs if est.tipo(h))
    return ", ".join(f"{n} {t}" for t, n in por_tipo.most_common(max_itens)) + ("…" if len(por_tipo) > max_itens else "")


def _camadas(est: Estado, hs: list[str], max_itens: int = 2) -> str:
    por = Counter(est.camada(h) for h in hs if est.entidade(h) is not None)
    txt = ", ".join(f"{c} {n}" for c, n in por.most_common(max_itens))
    return txt + ("…" if len(por) > max_itens else "")


def pontas_soltas(doc, antes: Estado, depois: Estado, simbolos: list[str], tol: float) -> tuple[int, float]:
    """(quantidade, maior folga) de pontas de condutor que encostavam num símbolo movido e, depois
    da edição, não encostam mais nele."""
    soltas, maior = 0, 0.0
    vistos: set[tuple[str, int]] = set()
    for s in simbolos[:MAX_SIMBOLOS_CHECADOS]:
        c0, c1 = antes.caixa(s), depois.caixa(s)
        if c0 is None or c1 is None:
            continue
        cand, _ = doc.consultar(_expandir(c0, tol * 2), None, ["LINE", "LWPOLYLINE"], limite=None, precisa=False)
        for h in cand:
            if h in simbolos or depois.entidade(h) is None or not e_condutor(antes, h):
                continue
            pa, pd = dict(pontas(antes, h)), dict(pontas(depois, h))
            for i, p in pa.items():
                if (h, i) in vistos or not _dentro(p, c0, tol) or i not in pd:
                    continue
                vistos.add((h, i))
                q = pd[i]
                if _dentro(q, c1, tol):
                    continue
                soltas += 1
                dx = max(c1[0] - q[0], 0, q[0] - c1[2])
                dy = max(c1[1] - q[1], 0, q[1] - c1[3])
                maior = max(maior, math.hypot(dx, dy))
    return soltas, maior


def trechos_inclinados(antes: Estado, depois: Estado, modificados: list[str]) -> tuple[int, float]:
    """(quantidade, maior ângulo em graus) de trechos que eram ortogonais e deixaram de ser."""
    n, maior = 0, 0.0
    for h in modificados:
        if antes.tipo(h) not in ("LINE", "LWPOLYLINE") or depois.entidade(h) is None:
            continue
        ta, td = trechos(antes, h), trechos(depois, h)
        if len(ta) != len(td):
            continue
        for a, d in zip(ta, td):
            da, dd = _desvio_ortogonal(*a), _desvio_ortogonal(*d)
            if da is not None and dd is not None and da <= TOLERANCIA_ANGULO < dd:
                n += 1
                maior = max(maior, math.degrees(dd))
    return n, maior


def novas_sobreposicoes(doc, antes: Estado, depois: Estado, simbolos: list[str]) -> list[tuple[str, str]]:
    """Pares de símbolos (INSERT) que passaram a se sobrepor (>5% da menor caixa) por causa da edição."""
    pares: set[frozenset] = set()
    saida: list[tuple[str, str]] = []
    novos = [h for h in depois.handles_novos() if depois.tipo(h) == "INSERT"]
    for s in simbolos[:MAX_SIMBOLOS_CHECADOS]:
        c1 = depois.caixa(s)
        if c1 is None or _area(c1) <= 0:
            continue
        cand, _ = doc.consultar(c1, None, ["INSERT"], limite=None, precisa=False)
        for o in dict.fromkeys(cand + novos):
            if o == s or frozenset((s, o)) in pares or depois.tipo(o) != "INSERT":
                continue
            pares.add(frozenset((s, o)))
            co1 = depois.caixa(o)
            if co1 is None or _area(co1) <= 0:
                continue
            if _inter(c1, co1) <= SOBREPOSICAO_MINIMA * min(_area(c1), _area(co1)):
                continue
            c0, co0 = antes.caixa(s), antes.caixa(o)
            if c0 is not None and co0 is not None and _inter(c0, co0) > SOBREPOSICAO_MINIMA * min(_area(c0), _area(co0)):
                continue  # já se sobrepunham
            saida.append((s, o))
    return saida


def fora_da_extensao(doc, antes: Estado, depois: Estado, hs: list[str]) -> list[str]:
    ext = doc.extensao()
    if ext is None:
        return []
    m = max(ext.x1 - ext.x0, ext.y1 - ext.y0) * 0.02
    lim = (ext.x0 - m, ext.y0 - m, ext.x1 + m, ext.y1 + m)

    def fora(c) -> bool:
        return c is not None and (c[0] < lim[0] or c[1] < lim[1] or c[2] > lim[2] or c[3] > lim[3])

    return [h for h in hs if fora(depois.caixa(h)) and not (not h.startswith("novo-") and fora(antes.caixa(h)))]


def situacao_das_areas(ctx, doc, depois: Estado, removidos: set[str]) -> tuple[list[str], list[str]]:
    """Para cada marcação de área que perdeu entidades: (resumo, alertas) com o que RESTA inteiro
    dentro e o que só cruza a borda."""
    from cad_ia.documento.selecao import ErroSelecao, geometria_da_marcacao, selecionar

    ocultas = list(ctx.extras.get("camadas_ocultas") or []) or None
    resumo: list[str] = []
    alertas: list[str] = []
    for i, m in enumerate(ctx.extras.get("marcacoes") or [], start=1):
        try:
            area = geometria_da_marcacao(m)
            cruz = selecionar(doc, area, "cruzando", excluir_camadas=ocultas)
            if not removidos.intersection(cruz):
                continue
            janela = selecionar(doc, area, "janela", excluir_camadas=ocultas)
        except (ErroSelecao, Exception):  # noqa: BLE001 - marcação de texto/seta, geometria estranha
            continue
        dentro = [h for h in janela if depois.entidade(h) is not None]
        so_borda = [h for h in set(cruz) - set(janela) if depois.entidade(h) is not None]
        if not dentro and not so_borda:
            resumo.append(f"M{i} limpa")
            continue
        partes = []
        if dentro:
            partes.append(f"restam {len(dentro)} inteiras dentro ({_camadas(depois, dentro)})")
        if so_borda:
            partes.append(f"{len(so_borda)} só cruzam a borda e ficaram")
        alertas.append(f"M{i}: " + "; ".join(partes))
    return resumo, alertas


# ---------------------------------------------------------------- ponto de entrada


def _classificar(ops) -> dict[str, list[str]]:
    c: dict[str, list[str]] = {"movidos": [], "copiados": [], "modificados": [], "removidos": [], "geometria": []}
    for op in ops:
        if isinstance(op, OpRemover):
            c["removidos"].append(op.handle)
        elif isinstance(op, OpModificar):
            c["modificados"].append(op.handle)
            if "geometria" in op.alteracoes:
                c["geometria"].append(op.handle)
        elif isinstance(op, OpTransformar):
            c["copiados" if op.copiar else "movidos"].extend(op.handles)
    for k, v in c.items():
        c[k] = list(dict.fromkeys(v))
    return c


def checar(ctx, n_antes: int, doc) -> dict | None:
    ops = ctx.rascunho.operacoes
    novas = ops[n_antes:]
    if not novas or any(isinstance(op, OpScript) for op in ops):
        return None
    ap_depois = simulacao(ctx)
    antes = Estado(doc, simulacao(ctx, n_antes) if n_antes else None)
    depois = Estado(doc, ap_depois)
    c = _classificar(novas)
    n_novos = contar_novos(ops) - contar_novos(ops[:n_antes])
    casas = _casas(doc)
    r: dict[str, Any] = {}

    # o que mudou
    partes = []
    if c["removidos"]:
        partes.append(f"apagou {_contagem(antes, c['removidos'])} ({_camadas(antes, c['removidos'])})")
    if c["movidos"]:
        partes.append(f"moveu {_contagem(depois, c['movidos'])} ({_camadas(depois, c['movidos'])})")
    so_prop = [h for h in c["modificados"] if h not in c["movidos"]]
    if so_prop:
        partes.append(f"alterou {_contagem(depois, so_prop)} ({_camadas(depois, so_prop)})")
    if c["copiados"] or n_novos:
        novos_h = depois.handles_novos()[-max(n_novos, 1):]
        partes.append(f"criou {n_novos} ({_contagem(depois, novos_h)})")
    r["mudou"] = "; ".join(partes)

    # deslocamento aplicado
    desloc = []
    for h in c["movidos"]:
        a, b = antes.caixa(h), depois.caixa(h)
        if a is not None and b is not None:
            ca, cb = _centro(a), _centro(b)
            desloc.append(math.hypot(cb[0] - ca[0], cb[1] - ca[1]))
    if desloc and max(desloc) > 0:
        lo, hi = min(desloc), max(desloc)
        r["deslocamento"] = _fmt(lo, casas) if abs(hi - lo) <= 10 ** -casas else f"{_fmt(lo, casas)} a {_fmt(hi, casas)}"

    alertas: list[str] = []
    tol = tolerancia(doc)

    if c["removidos"]:
        resumo, al = situacao_das_areas(ctx, doc, depois, set(c["removidos"]))
        if resumo:
            r["areas"] = ", ".join(resumo)
        alertas += al

    simbolos_movidos = [h for h in c["movidos"] if antes.tipo(h) == "INSERT" and depois.entidade(h) is not None]
    if simbolos_movidos:
        n, folga = pontas_soltas(doc, antes, depois, simbolos_movidos, tol)
        if n:
            alertas.append(
                f"{n} ponta(s) de eletroduto ficaram soltas (até {_fmt(folga, casas)} do símbolo), "
                "como o pedido não tratou das ligações; avise na resposta, não refaça"
            )
    if c["geometria"]:
        n, ang = trechos_inclinados(antes, depois, c["geometria"])
        if n:
            alertas.append(f"{n} trecho(s) ortogonal(is) ficaram inclinados (até {_fmt(ang, 1)}°)")

    simbolos = simbolos_movidos + [h for h in depois.handles_novos()[-max(n_novos, 0):] if depois.tipo(h) == "INSERT"]
    if simbolos:
        pares = novas_sobreposicoes(doc, antes, depois, simbolos)
        if pares:
            ex = ", ".join(f"{a}×{b}" for a, b in pares[:2])
            alertas.append(f"{len(pares)} nova(s) sobreposição(ões) entre símbolos (ex.: {ex})")

    candidatos = c["movidos"] + c["copiados"] + (depois.handles_novos()[-n_novos:] if n_novos else [])
    fora = fora_da_extensao(doc, antes, depois, candidatos)
    if fora:
        alertas.append(f"{len(fora)} item(ns) saíram da extensão do desenho")

    r["alertas"] = alertas[:LIMITE_ALERTAS] if alertas else "nenhum"
    return r


def _casas(doc) -> int:
    from cad_ia.ferramentas_cad.cad import _casas as casas

    return casas(doc)


def caixa_afetada(ctx, n_antes: int, doc) -> tuple[float, float, float, float] | None:
    """Caixa (antes e depois) do que as operações novas tocaram."""
    novas = ctx.rascunho.operacoes[n_antes:]
    if not novas:
        return None
    try:
        antes = Estado(doc, simulacao(ctx, n_antes) if n_antes else None)
        depois = Estado(doc, simulacao(ctx))
    except Exception:  # noqa: BLE001
        return None
    c = _classificar(novas)
    hs = c["movidos"] + c["copiados"] + c["modificados"] + c["removidos"] + depois.handles_novos()[-max(contar_novos(novas), 0):]
    caixas = []
    for h in dict.fromkeys(hs):
        for est in (antes, depois):
            cx = est.caixa(h) if est.entidade(h) is not None else None
            if cx is not None:
                caixas.append(cx)
    if not caixas:
        return None
    return (min(b[0] for b in caixas), min(b[1] for b in caixas), max(b[2] for b in caixas), max(b[3] for b in caixas))


def anexar_checagem(ctx, resultado: dict, n_antes: int, entrada: Any) -> None:
    """Acrescenta `checagem` (e, com `com_previa`, a imagem da região afetada) ao retorno da edição."""
    if not isinstance(resultado, dict):
        return
    extras = resultado.pop("_alertas", None) or []  # alertas da própria ferramenta (ex.: formato de atributo)
    if len(ctx.rascunho.operacoes) <= n_antes:
        return
    try:
        from cad_ia.ferramentas_cad.cad import _doc, tamanho_ops

        if tamanho_ops(ctx.rascunho.operacoes)[0] > TETO_CHECAGEM:  # rascunho grande: simular de novo custa caro
            resultado["checagem"] = {"mudou": "checagem resumida: rascunho grande", "alertas": list(extras)[:LIMITE_ALERTAS]}
            return

        doc = _doc(ctx)
        ck = checar(ctx, n_antes, doc)
        if ck is not None:
            if "alvo" in resultado:  # o resumo por tipo/camada já veio na edição
                ck.pop("mudou", None)
            if extras:
                atuais = ck.get("alertas")
                ck["alertas"] = ((atuais if isinstance(atuais, list) else []) + list(extras))[:LIMITE_ALERTAS]
            resultado["checagem"] = ck
        elif extras:
            resultado["checagem"] = {"alertas": list(extras)}
        if getattr(entrada, "com_previa", False):
            _anexar_previa(ctx, resultado, n_antes, doc)
    except Exception:  # noqa: BLE001 - a checagem é um extra: nunca derruba a ferramenta
        log.exception("falha na checagem da edição")


def _anexar_previa(ctx, resultado: dict, n_antes: int, doc) -> None:
    from cad_ia.ferramentas_cad.cad import largura_padrao
    from cad_ia.render import renderizar

    caixa = caixa_afetada(ctx, n_antes, doc)
    if caixa is None:
        resultado["previa"] = "indisponível (nada a mostrar)"
        return
    ext = doc.extensao()
    w, h = caixa[2] - caixa[0], caixa[3] - caixa[1]
    minimo = max(doc.altura_texto_tipica() * 12, ((ext.x1 - ext.x0) * 0.05) if ext else 0.0)
    m = max(w, h) * 0.25
    lado = max(w + 2 * m, h + 2 * m, minimo)
    cx, cy = (caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2
    # mantém a proporção da caixa afetada, com o lado maior igual a `lado`
    prop = (w + 2 * m) / (h + 2 * m) if (h + 2 * m) > 0 else 1.0
    lw, lh = (lado, lado / prop) if prop >= 1 else (lado * prop, lado)
    regiao = (cx - lw / 2, cy - lh / 2, cx + lw / 2, cy + lh / 2)
    png = renderizar(ctx.projeto_id, regiao, largura_padrao(), ctx.rascunho, ctx.extras.get("marcacoes"), ctx.versao_base)
    resultado["imagem_png_base64"] = base64.b64encode(png).decode("ascii")
    resultado["previa"] = {"regiao": [round(v, 3) for v in regiao]}
