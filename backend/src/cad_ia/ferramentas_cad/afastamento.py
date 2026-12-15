"""`afastar`: reposicionamento livre de colisão ("afaste essa caixa das vagas, põe mais pro lado").

A IA diz o que quer (direção, distância, do quê, livre de quê) e o CÓDIGO acha o lugar: desloca o conjunto,
como um bloco só (símbolo + rótulo + o que foi marcado junto), o MÍNIMO necessário para não sobrepor nem
encostar em nada do que importa (padrão: outros símbolos, textos e linhas, exceto as ligações do próprio
objeto). Com `distancia`, usa a distância dada e só confere o que fica por cima.

Também calcula o "Entorno da marcação" (`descrever_entorno`) que o contexto do plano mostra ao modelo: o que
há em cada direção (textos, linha limitante com camada e cor) e até onde dá para mover sem sobrepor.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import shapely
import shapely.affinity
from pydantic import Field
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from shapely.strtree import STRtree

from cad_ia.documento.selecao import cor_efetiva, forma_real
from cad_ia.ferramentas_cad.cad import _arred, _casas, _doc
from cad_ia.ferramentas_cad.checagem import Estado, e_condutor, pontas, tolerancia, _dentro, _expandir
from cad_ia.ferramentas_cad.geometria_alto_nivel import (
    TIPOS_TEXTO,
    EntradaGeometria,
    Objeto,
    _aplicar,
    _faixa,
    _preparar,
    estado_atual,
    pegada,
    resolver_conjunto,
)
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta

TIPOS_LINHA = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE")
TIPOS_OBSTACULO = ("INSERT", "TEXT", "MTEXT") + TIPOS_LINHA
MAX_CANDIDATOS = 6000
FATOR_ALCANCE = 12.0  # alcance máximo da busca = isto × maior lado do objeto
PASSOS_MINIMOS = 2.0  # sem distância, o afastamento mínimo (objeto livre) é isto × o maior lado do símbolo

# direção em palavras -> (ux, uy, nome)
_CARDEAIS = {
    "leste": (1.0, 0.0, "leste"), "oeste": (-1.0, 0.0, "oeste"), "norte": (0.0, 1.0, "norte"), "sul": (0.0, -1.0, "sul"),
    "nordeste": (0.7071, 0.7071, "nordeste"), "noroeste": (-0.7071, 0.7071, "noroeste"),
    "sudeste": (0.7071, -0.7071, "sudeste"), "sudoeste": (-0.7071, -0.7071, "sudoeste"),
}
_SINONIMOS = {
    "direita": "leste", "esquerda": "oeste", "cima": "norte", "acima": "norte", "topo": "norte", "sobe": "norte", "subir": "norte",
    "suba": "norte", "baixo": "sul", "abaixo": "sul", "desce": "sul", "descer": "sul", "des": "sul", "dir": "leste", "esq": "oeste",
    "l": "leste", "o": "oeste", "n": "norte", "s": "sul", "ne": "nordeste", "no": "noroeste", "se": "sudeste", "so": "sudoeste",
}
QUATRO = ("leste", "oeste", "norte", "sul")


def _ascii(t: str) -> str:
    return unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode().lower().strip()


def interpretar_direcao(valor: Any) -> tuple[float, float, str] | None:
    """`leste`/`direita`/`para cima`/45 -> (ux, uy, nome). None = sem direção dada. Texto desconhecido = ErroFerramenta."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        raise ErroFerramenta("direcao inválida")
    if isinstance(valor, (int, float)) or re.fullmatch(r"-?\d+(?:[.,]\d+)?", str(valor).strip()):
        a = float(str(valor).replace(",", "."))
        r = math.radians(a)
        return (math.cos(r), math.sin(r), f"{a:g}°")
    t = re.sub(r"\b(para|pra|a|o|ao|do|da|de|pro|pela|pelo|lado|sentido)\b", " ", _ascii(valor))
    for palavra in t.split():
        palavra = palavra.strip(".,;")
        palavra = _SINONIMOS.get(palavra, palavra)
        if palavra in _CARDEAIS:
            return _CARDEAIS[palavra]
    raise ErroFerramenta(
        f"direcao '{valor}' desconhecida: use leste/oeste/norte/sul (ou direita/esquerda/cima/baixo) ou um ângulo em graus (0 = leste, 90 = norte)"
    )


def _nome_dir(ux: float, uy: float) -> str:
    """Nome em português do vetor (o mais próximo dos 8 pontos)."""
    ang = math.degrees(math.atan2(uy, ux)) % 360
    nomes = ["leste", "nordeste", "norte", "noroeste", "oeste", "sudoeste", "sul", "sudeste"]
    return nomes[int(((ang + 22.5) % 360) // 45)]


# ---------------------------------------------------------------- obstáculos


@dataclass
class Obstaculo:
    handle: str
    forma: BaseGeometry
    descricao: str


def _unidade(doc) -> str:
    return doc.unidades() or "un"


def _num(v: float, casas: int = 2) -> str:
    return f"{round(v, casas):g}".replace(".", ",")


def _descrever(estado: Estado, doc, h: str) -> str:
    e = estado.entidade(h)
    if e is None:
        return h
    t = e.dxftype()
    cor = cor_efetiva(doc, e)
    camada = str(e.dxf.get("layer", "0"))
    if t in ("TEXT", "MTEXT"):
        from cad_ia.documento.documento import texto_puro

        return f"texto «{re.sub(chr(10), ' ', texto_puro(e))[:28]}» (camada {camada})"
    if t == "INSERT":
        return f"símbolo {e.dxf.get('name', '')} (camada {camada})"
    return f"{'linha' if t in ('LINE', 'LWPOLYLINE', 'POLYLINE') else t.lower()}{_nome_cor(cor)} (camada {camada})"


_NOME_COR = {1: "vermelha", 2: "amarela", 3: "verde", 4: "ciano", 5: "azul", 6: "magenta", 7: "branca/preta"}


def _nome_cor(cor: int | None) -> str:
    if cor is None:
        return ""
    if cor in (8, 9) or 250 <= cor <= 254:
        return f" cinza (cor {cor})"
    return f" {_NOME_COR[cor]} (cor {cor})" if cor in _NOME_COR else f" de cor {cor}"


def _camadas_invisiveis(ctx: Contexto, doc) -> set[str]:
    ocultas = {str(c).casefold() for c in (ctx.extras.get("camadas_ocultas") or [])}
    try:
        ocultas |= {c.nome.casefold() for c in doc.camadas() if not c.ligada or c.congelada}
    except Exception:  # noqa: BLE001
        pass
    return ocultas


def _forma_obstaculo(estado: Estado, h: str) -> BaseGeometry | None:
    e = estado.entidade(h)
    if e is None:
        return None
    t = e.dxftype()
    try:
        if t == "INSERT":
            return pegada(estado, h)
        c = estado.caixa(h)
        if t in TIPOS_TEXTO:
            return box(*c) if c else None
        f = forma_real(e)
        if f is not None and not f.is_empty:
            return f
        return box(*c) if c else None
    except Exception:  # noqa: BLE001 - entidade estranha: ignora
        return None


def ligacoes_do_objeto(doc, estado: Estado, handles: list[str], tol: float) -> set[str]:
    """Condutores (linha/polilinha aberta fora de parede etc.) com a ponta encostada num dos símbolos: são as
    ligações do objeto, não obstáculos."""
    saida: set[str] = set()
    for s in handles:
        if estado.tipo(s) != "INSERT":
            continue
        c = estado.caixa(s)
        if c is None:
            continue
        cand, _ = doc.consultar(_expandir(c, tol * 2), None, ["LINE", "LWPOLYLINE"], limite=None, precisa=False)
        for h in cand:
            if h in saida or estado.entidade(h) is None or not e_condutor(estado, h):
                continue
            if any(_dentro(p, c, tol) for _i, p in pontas(estado, h)):
                saida.add(h)
    return saida


class Cenario:
    """O objeto a mover (forma única) e o que ele não pode tocar; calcula até onde dá para ir em cada direção."""

    def __init__(self, ctx: Contexto, doc, estado: Estado, objetos: list[Objeto], livre_de: list[str] | str | None,
                 folga: float | None = None, excluir: set[str] | None = None) -> None:
        self.ctx, self.doc, self.estado, self.objetos = ctx, doc, estado, objetos
        self.proprios = {h for o in objetos for h in o.handles}
        formas = [o.forma for o in objetos]
        for o in objetos:  # rótulos que andam junto
            for h in o.handles:
                if h not in o.principais and estado.caixa(h) is not None:
                    formas.append(box(*estado.caixa(h)))
        self.forma = unary_union(formas)
        x0, y0, x1, y1 = self.forma.bounds
        self.largura, self.altura = x1 - x0, y1 - y0
        self.lado = max(self.largura, self.altura, tolerancia(doc) * 10)
        self.tol = tolerancia(doc)
        # tamanho de referência: o do(s) símbolo(s) (a "caixa"), não o da marcação inteira com linhas e rótulos soltos
        simbolos = [o.forma.bounds for o in objetos if estado.tipo(o.principais[0]) == "INSERT"]
        self.lado_base = max((max(b[2] - b[0], b[3] - b[1]) for b in simbolos), default=self.lado)
        self.lado_base = max(self.lado_base, self.tol * 10)
        self.folga = float(folga) if folga is not None else max(doc.altura_texto_tipica() * 0.5, self.tol * 5)
        self.livre_de = livre_de
        self.excluir = set(excluir or set()) | self.proprios
        self.excluir |= ligacoes_do_objeto(doc, estado, sorted(self.proprios), self.tol)
        self.invisiveis = _camadas_invisiveis(ctx, doc)
        self.alcance = FATOR_ALCANCE * self.lado_base + 20 * self.folga
        self._formas: dict[str, BaseGeometry | None] = {}
        self._extras: set[str] | None = None

    # candidatos --------------------------------------------------

    def _handles_livre_de(self) -> set[str] | None:
        """Handles explícitos de `livre_de` (conjuntos/camadas); None = padrão/tudo."""
        if self._extras is None:
            self._extras = set()
            if isinstance(self.livre_de, list):
                for spec in self.livre_de:
                    self._extras |= set(resolver_conjunto(self.ctx, self.doc, str(spec)))
        return self._extras if isinstance(self.livre_de, list) else None

    def obstaculos_no_corredor(self, ux: float, uy: float, alcance: float) -> list[Obstaculo]:
        x0, y0, x1, y1 = self.forma.bounds
        # corredor varrido: caixa do objeto estendida até o alcance na direção
        ex, ey = ux * alcance, uy * alcance
        janela = (min(x0, x0 + ex), min(y0, y0 + ey), max(x1, x1 + ex), max(y1, y1 + ey))
        janela = _expandir(janela, self.folga)
        explicitos = self._handles_livre_de()
        if explicitos is not None:
            cand = [h for h in explicitos if h not in self.excluir and not h.startswith("novo-")]
        else:
            cand, _ = self.doc.consultar(janela, None, list(TIPOS_OBSTACULO), limite=None, precisa=False)
        saida: list[Obstaculo] = []
        if len(cand) > MAX_CANDIDATOS:
            raise ErroFerramenta(
                f"{len(cand)} itens na área de busca; indique `livre_de` (um conjunto, camadas ou cor) para limitar o que não pode ser tocado"
            )
        for h in cand:
            if h in self.excluir:
                continue
            e = self.estado.entidade(h)
            if e is None or str(e.dxf.get("layer", "0")).casefold() in self.invisiveis:
                continue
            c = self.estado.caixa(h)
            if c is None or c[2] < janela[0] or c[0] > janela[2] or c[3] < janela[1] or c[1] > janela[3]:
                continue
            if h not in self._formas:
                self._formas[h] = _forma_obstaculo(self.estado, h)
            f = self._formas[h]
            if f is not None and not f.is_empty:
                saida.append(Obstaculo(h, f, ""))
        if self.livre_de is None:  # padrão: linha que já cruza o objeto faz parte do lugar onde ele está (não é obstáculo)
            parte = self._corpo_inicial()
            saida = [o for o in saida if not (self._eh_linha(o.handle) and o.forma.intersects(parte))]
        return saida

    def _corpo_inicial(self) -> BaseGeometry:
        if getattr(self, "_corpo0", None) is None:
            self._corpo0 = self.forma.buffer(self.folga) if self.folga > 0 else self.forma
        return self._corpo0

    def _eh_linha(self, h: str) -> bool:
        return (self.estado.tipo(h) or "") in TIPOS_LINHA

    # varredura ---------------------------------------------------

    def _extensao(self, ux: float, uy: float) -> float:
        """Comprimento do objeto na direção do movimento (o passo da varredura não pode ser maior que ele)."""
        coords = shapely.get_coordinates(self.forma)
        proj = coords[:, 0] * ux + coords[:, 1] * uy
        return float(proj.max() - proj.min()) if len(proj) else self.lado

    def _conflitos(self, corpo: BaseGeometry, arvore: STRtree | None, obst: list[Obstaculo]) -> list[Obstaculo]:
        if arvore is None:
            return []
        idx = arvore.query(corpo, predicate="intersects")
        return [obst[int(i)] for i in idx]

    def varrer(self, ux: float, uy: float, t_min: float = 0.0, alcance: float | None = None,
               t_fixo: float | None = None) -> dict:
        """Procura em linha reta (direção unitária ux, uy) a menor distância t >= t_min em que o objeto (com `folga`)
        não toca nada. `t_fixo`: só confere essa distância. Devolve {t, livre, limitou, conflitos}."""
        alcance = alcance or self.alcance
        corpo0 = self.forma.buffer(self.folga) if self.folga > 0 else self.forma
        obst = self.obstaculos_no_corredor(ux, uy, t_fixo if t_fixo is not None else alcance)
        arvore = STRtree([o.forma for o in obst]) if obst else None

        def em(t: float) -> BaseGeometry:
            return shapely.affinity.translate(corpo0, ux * t, uy * t)

        if t_fixo is not None:
            c = self._conflitos(em(t_fixo), arvore, obst)
            return {"t": t_fixo, "livre": not c, "limitou": c[0] if c else None, "conflitos": c}
        passo = max(self._extensao(ux, uy) / 2.0, self.tol * 5)
        passo = min(passo, max(alcance / 4, self.tol))
        t = max(t_min, 0.0)
        ultimo_bloqueado: tuple[float, list[Obstaculo]] | None = None
        while t <= alcance + 1e-9:
            c = self._conflitos(em(t), arvore, obst)
            if not c:
                if ultimo_bloqueado is not None and t - ultimo_bloqueado[0] > self.tol * 2:  # refina entre o bloqueado e o livre
                    lo, hi = ultimo_bloqueado[0], t
                    for _ in range(14):
                        meio = (lo + hi) / 2
                        if self._conflitos(em(meio), arvore, obst):
                            lo = meio
                        else:
                            hi = meio
                    t = hi
                return {"t": t, "livre": True, "limitou": ultimo_bloqueado[1][0] if ultimo_bloqueado else None,
                        "conflitos": ultimo_bloqueado[1] if ultimo_bloqueado else []}
            ultimo_bloqueado = (t, c)
            t += passo
        return {"t": None, "livre": False, "limitou": ultimo_bloqueado[1][0] if ultimo_bloqueado else None,
                "conflitos": ultimo_bloqueado[1] if ultimo_bloqueado else []}

    def descrever(self, o: Obstaculo | None) -> str:
        return _descrever(self.estado, self.doc, o.handle) if o is not None else ""

    def avancar(self, ux: float, uy: float, alcance: float) -> tuple[float | None, Obstaculo | None]:
        """Quanto o objeto anda na direção antes de tocar algo: (distância, o obstáculo); (None, None) = livre até `alcance`;
        (0, obst) = já está tocando."""
        corpo0 = self.forma.buffer(self.folga) if self.folga > 0 else self.forma
        obst = self.obstaculos_no_corredor(ux, uy, alcance)
        if not obst:
            return None, None
        arvore = STRtree([o.forma for o in obst])

        def em(t: float) -> BaseGeometry:
            return shapely.affinity.translate(corpo0, ux * t, uy * t)

        passo = min(max(self._extensao(ux, uy) / 2.0, self.tol * 5), max(alcance / 4, self.tol))
        t, anterior = 0.0, 0.0
        while t <= alcance + 1e-9:
            c = self._conflitos(em(t), arvore, obst)
            if c:
                lo, hi = anterior, t
                if t > 0:
                    for _ in range(14):
                        meio = (lo + hi) / 2
                        if self._conflitos(em(meio), arvore, obst):
                            hi = meio
                        else:
                            lo = meio
                    return lo, self._conflitos(em(hi), arvore, obst)[0]
                return 0.0, c[0]
            anterior = t
            t += passo
        return None, None

    def sobreposto_agora(self) -> bool:
        """O objeto já toca um SÍMBOLO ou TEXTO (sem folga)? Então afastar = sair de cima, o mínimo; senão (livre, ou só
        sobre linhas), afastar = andar pelo menos o próprio tamanho, para não parar num vão entre duas linhas."""
        f0 = self.folga
        self.folga = 0.0
        try:
            r = self.varrer(1.0, 0.0, 0.0, t_fixo=0.0)
        finally:
            self.folga = f0
        return any(not self._eh_linha(c.handle) for c in r["conflitos"])


# ---------------------------------------------------------------- ferramenta


class EntradaAfastar(EntradaGeometria):
    de: str | None = Field(None, description="afasta DISTO (conjunto, handle, camada): sem direcao, vai para longe dele")
    direcao: str | float | None = Field(None, description="leste|oeste|norte|sul (direita|esquerda|cima|baixo) ou ângulo em graus (0 = leste)")
    distancia: float | None = Field(None, gt=0, description="usa esta distância e só confere o que fica por cima")
    livre_de: list[str] | str | None = Field(None, description="o que não pode tocar: conjuntos/camadas, ou 'tudo'; padrão: símbolos, textos e linhas")
    folga: float | None = Field(None, ge=0, description="espaço livre em volta, nas unidades do desenho")


def _vetor_para_longe(ref: BaseGeometry, forma: BaseGeometry) -> tuple[float, float]:
    from shapely.ops import nearest_points

    p, q = nearest_points(forma, ref)
    vx, vy = p.x - q.x, p.y - q.y
    if math.hypot(vx, vy) < 1e-9:
        c = forma.centroid
        vx, vy = c.x - q.x, c.y - q.y
    n = math.hypot(vx, vy)
    if n < 1e-9:
        raise ErroFerramenta("o objeto está exatamente sobre a referência: diga a direção (leste/oeste/norte/sul)")
    return vx / n, vy / n


def _so_simbolos(doc, estado: Estado, objetos: list[Objeto]) -> tuple[list[Objeto], int]:
    """Marcação com símbolo(s) e linhas/textos soltos ("essa caixa" cercada de arquitetura): afastar move o(s) SÍMBOLO(S) com os rótulos
    (os textos até ~2,5 alturas de distância) e deixa o resto da marcação no lugar. Sem símbolo, move tudo. Devolve (objetos, deixados)."""
    simbolos = [o for o in objetos if estado.tipo(o.principais[0]) == "INSERT"]
    if not simbolos or len(simbolos) == len(objetos):
        return objetos, 0
    caixa_simbolos = unary_union([o.forma for o in simbolos])
    h_texto = max(doc.altura_texto_tipica(), 1e-9)
    lado = max(max(o.forma.bounds[2] - o.forma.bounds[0], o.forma.bounds[3] - o.forma.bounds[1]) for o in simbolos)
    mantidos = list(simbolos)
    for o in objetos:
        if o in simbolos or estado.tipo(o.principais[0]) not in TIPOS_TEXTO:
            continue
        if o.forma.distance(caixa_simbolos) <= max(2.5 * h_texto, 0.75 * lado):
            mantidos.append(o)
    return mantidos, len(objetos) - len(mantidos)


def _levar_rotulos(doc, estado: Estado, objetos: list[Objeto]) -> None:
    """O rótulo do símbolo (texto do mesmo grupo-símbolo do índice) vai junto mesmo que não tenha sido selecionado."""
    try:
        from cad_ia.documento.indice_servico import indice_de

        ind = indice_de(doc)
        if ind is None:
            return
        mapa = {h: g for g in ind.grupos if g.tipo == "simbolo" for h in g.handles}
        presentes = {h for o in objetos for h in o.handles}
        for o in objetos:
            g = mapa.get(o.principais[0]) if estado.tipo(o.principais[0]) == "INSERT" else None
            if g is None:
                continue
            for h in g.handles:
                if h not in presentes and estado.tipo(h) in TIPOS_TEXTO and estado.caixa(h) is not None:
                    o.handles.append(h)
                    presentes.add(h)
    except Exception:  # noqa: BLE001 - o rótulo junto é um extra
        pass


def planejar(cen: Cenario, direcao: tuple[float, float, str] | None, distancia: float | None, ref: BaseGeometry | None) -> dict:
    """Escolhe a direção e a distância. Devolve {ux, uy, nome, t, assumiu: [str], limitou, alcancou}."""
    unid = _unidade(cen.doc)
    assumiu: list[str] = []
    sobre = cen.sobreposto_agora()
    t_min = 0.0 if sobre else PASSOS_MINIMOS * cen.lado_base  # sem distância: um afastamento visível (2x o tamanho), salvo se só precisa sair de cima
    if direcao is not None:
        candidatas = [direcao]
    elif ref is not None:
        ux, uy = _vetor_para_longe(ref, cen.forma)
        candidatas = [(ux, uy, _nome_dir(ux, uy))]
        assumiu.append(f"afastei para {candidatas[0][2]} (para longe da referência)")
    else:
        candidatas = [_CARDEAIS[n] for n in QUATRO]
    achados = []
    for ux, uy, nome in candidatas:
        r = cen.varrer(ux, uy, t_min=t_min, t_fixo=distancia)
        achados.append((ux, uy, nome, r))
    if distancia is not None:  # distância dada: prefere a direção em que ela cai livre
        achados.sort(key=lambda a: (not a[3]["livre"], len(a[3]["conflitos"])))
    else:
        achados.sort(key=lambda a: (a[3]["t"] is None, a[3]["t"] if a[3]["t"] is not None else 0.0))
    ux, uy, nome, r = achados[0]
    if direcao is None and ref is None:
        assumiu.append(f"escolhi {nome} (a direção com o menor deslocamento livre)")
    if distancia is None:
        if r["t"] is None:
            alvos = ", ".join(a[2] for a in achados)
            lim = cen.descrever(r["limitou"]) or "outros itens"
            raise ErroFerramenta(
                f"sem espaço livre para {nome if len(achados) == 1 else alvos} até {_num(cen.alcance)} {unid}: sempre sobra {lim}; "
                "tente outra direção, diga `livre_de` (só o que importa) ou informe a distância"
            )
        t = r["t"]
        so_o_minimo = (not sobre) and t <= t_min + cen.tol * 3
        base = f"{_num(PASSOS_MINIMOS, 0)}x o tamanho do símbolo, sem sobrepor" if so_o_minimo else f"a mínima sem sobrepor, com folga {_num(cen.folga)}"
        assumiu.append(f"distância {_num(t)} {unid}: {base}")
    else:
        t = distancia
    return {"ux": ux, "uy": uy, "nome": nome, "t": t, "assumiu": assumiu, "limitou": r["limitou"], "conflitos": r["conflitos"],
            "livre": r["livre"]}


@ferramenta(
    "afastar",
    "Afasta objetos (símbolo+rótulo, como um bloco) na direção dada ou para longe de `de`, o MÍNIMO para não sobrepor nem "
    "encostar em nada de `livre_de` (padrão: símbolos, textos e linhas); com `distancia`, usa-a e só confere.",
    edita=True,
)
def afastar(ctx: Contexto, entrada: EntradaAfastar) -> dict:
    direcao = interpretar_direcao(entrada.direcao)
    doc, estado, objetos, ref, ref_hs, ligacoes = _preparar(ctx, entrada, entrada.de)
    deixados = 0
    if entrada.agrupar:
        objetos, deixados = _so_simbolos(doc, estado, objetos)
        _levar_rotulos(doc, estado, objetos)
    livre = entrada.livre_de
    if isinstance(livre, str):
        livre = "tudo" if _ascii(livre) in ("tudo", "todos", "tudo!") else [livre]
    cen = Cenario(ctx, doc, estado, objetos, livre, entrada.folga, excluir=set())
    plano = planejar(cen, direcao, entrada.distancia, ref)
    ux, uy, t = plano["ux"], plano["uy"], plano["t"]
    dx, dy = ux * t, uy * t
    unid = _unidade(doc)
    casas = _casas(doc)
    feito = f"{len(objetos)} objeto(s) afastado(s) {_num(t)} {unid} para {plano['nome']}"
    r = _aplicar(ctx, doc, estado, [(o.handles, dx, dy) for o in objetos], entrada.levar_conexoes, feito, ref_hs)
    r["distancia_final"] = _arred(t, casas)
    r["direcao"] = plano["nome"]
    r["vetor"] = [dx, dy]
    if plano["assumiu"]:
        r["assumiu"] = "; ".join(plano["assumiu"])
    if plano["limitou"] is not None and entrada.distancia is None:
        r["limitou"] = cen.descrever(plano["limitou"])
    if deixados:
        r["deixou"] = f"{deixados} item(ns) da seleção (linhas, textos soltos) ficaram no lugar: afastar move o símbolo e o rótulo"
        plano["assumiu"].append(f"movi só o símbolo e o rótulo; {deixados} linha(s)/texto(s) da marcação ficaram no lugar")
    if entrada.distancia is not None and not plano["livre"]:
        quem = "; ".join(dict.fromkeys(_descrever(estado, doc, c.handle) for c in plano["conflitos"][:3]))
        alerta = f"{len(plano['conflitos'])} nova(s) sobreposição(ões) com {quem} a {_num(t)} {unid} para {plano['nome']}; sem a distância, afastar acha o lugar livre"
        r.setdefault("_alertas", []).append(alerta)
    if ligacoes:
        r["ligacoes_ignoradas"] = ligacoes
    r["frase"] = frase_resposta(r, len(objetos), t, unid, plano)
    return r


def frase_resposta(r: dict, n: int, t: float, unid: str, plano: dict) -> str:
    texto = f"afastar {n} objeto(s) {_num(t)} {unid} para {plano['nome']}"
    if plano["assumiu"] and plano["limitou"] is None:
        texto += f" ({'; '.join(plano['assumiu'])})"
    elif plano["assumiu"]:
        texto += f" ({'; '.join(plano['assumiu'])}; parou antes de {r.get('limitou', 'outro item')})"
    elif r.get("limitou"):
        texto += f" (parou além de {r['limitou']})"
    return texto


# ---------------------------------------------------------------- entorno (contexto do plano)

LIMITE_ENTORNO = 700
_ABREV = {"leste": "L", "oeste": "O", "norte": "N", "sul": "S"}


def _lado_do_ponto(cx: float, cy: float, px: float, py: float) -> str:
    dx, dy = px - cx, py - cy
    return ("leste" if dx > 0 else "oeste") if abs(dx) >= abs(dy) else ("norte" if dy > 0 else "sul")


def descrever_entorno(ctx: Contexto, handles: list[str], nome: str = "S1", limite: int = LIMITE_ENTORNO, com_textos: bool = True) -> str:
    """Texto curto (até `limite` caracteres) do que há ao redor do conjunto, calculado em código: textos próximos
    (nomes de ambientes), o primeiro obstáculo (com camada e cor) e o espaço livre em cada direção cardeal.
    Vazio se o conjunto não tem forma ou nada foi achado."""
    doc = _doc(ctx)
    estado = estado_atual(ctx, doc)
    from cad_ia.ferramentas_cad.geometria_alto_nivel import objetos_do_conjunto

    vivos = [h for h in dict.fromkeys(handles) if estado.entidade(h) is not None and estado.caixa(h) is not None]
    simbolos = [h for h in vivos if estado.tipo(h) == "INSERT"]
    if simbolos and len(simbolos) <= 5:  # "essa caixa" = o símbolo: o entorno é o dele, não o da marcação inteira (linhas e rótulos soltos)
        vivos = simbolos
    if not vivos or len(vivos) > 400:
        return ""
    objetos = objetos_do_conjunto(estado, vivos, True)
    if not objetos:
        return ""
    _levar_rotulos(doc, estado, objetos)
    cen = Cenario(ctx, doc, estado, objetos, None)
    cx, cy = cen.forma.centroid.x, cen.forma.centroid.y
    unid = _unidade(doc)
    casas = 1
    partes = [f"{nome}: {_num(cen.largura, casas)}×{_num(cen.altura, casas)} {unid}, centro ({_num(cx, 1)}; {_num(cy, 1)})."]
    # textos próximos (nomes de ambientes, rótulos), por direção
    raio = max(cen.alcance, 30 * cen.folga)
    from cad_ia.documento.documento import texto_puro

    cand, _ = doc.consultar(_expandir(cen.forma.bounds, raio), None, ["TEXT", "MTEXT"], limite=None, precisa=False)
    h_tipica = max(doc.altura_texto_tipica(), 1e-9)
    achados = []
    for h in cand:
        e = estado.entidade(h)
        c = estado.caixa(h)
        if e is None or c is None or h in cen.excluir or str(e.dxf.get("layer", "0")).casefold() in cen.invisiveis:
            continue
        txt = re.sub(r"\s+", " ", texto_puro(e)).strip()
        letras = sum(ch.isalpha() for ch in txt)
        if len(txt) < 5 or letras < 0.5 * len(txt):  # só nomes (de ambientes, de lugares), não números nem siglas curtas
            continue
        d = box(*c).distance(cen.forma)
        if d <= raio:
            altura = float(getattr(e.dxf, "char_height", 0) or getattr(e.dxf, "height", 0) or h_tipica)  # MTEXT: char_height; TEXT: height
            achados.append((d / max(altura, h_tipica), d, txt, _lado_do_ponto(cx, cy, (c[0] + c[2]) / 2, (c[1] + c[3]) / 2)))
    vistos: set[str] = set()
    textos = []
    for _peso, d, txt, lado in sorted(achados):  # nomes grandes contam mais que rótulos pequenos
        chave = txt.casefold()
        if chave in vistos:
            continue
        vistos.add(chave)
        textos.append(f"«{txt[:26]}» a {_num(d, 0)} {unid} a {lado}")
        if len(textos) >= 4:
            break
    if textos and com_textos:  # sem textos quando o mapa do projeto já dá os nomes (seção unificada)
        partes.append("Textos: " + "; ".join(textos) + ".")
    # espaço livre e o que limita, em cada direção
    livres = []
    teto = min(cen.alcance, 8 * cen.lado_base)
    for nome_dir in QUATRO:
        ux, uy, _n = _CARDEAIS[nome_dir]
        try:
            t, o = cen.avancar(ux, uy, teto)
        except ErroFerramenta:
            continue
        if o is None:
            livres.append(f"{nome_dir} livre por mais de {_num(teto, 0)} {unid}")
        elif t <= cen.tol:
            livres.append(f"{nome_dir} sem folga ({cen.descrever(o)})")
        else:
            livres.append(f"{nome_dir} livre por {_num(t)} {unid} até {cen.descrever(o)}")
    if livres:
        partes.append("Espaço para mover sem sobrepor: " + "; ".join(livres) + ".")
    texto = " ".join(partes)
    if len(texto) > limite:
        texto = texto[: limite - 1].rstrip() + "…"
    return texto


# ---------------------------------------------------------------- rótulo -> região

from cad_ia.ferramentas_cad.cad import _novo_conjunto  # noqa: E402
from cad_ia.ferramentas_cad.esquema import Entrada  # noqa: E402


class EntradaRotulo(Entrada):
    texto: str = Field(description="texto do desenho a achar (sem acento/caixa; * e ?)")


def _contorno_do_texto(doc, estado: Estado, h: str) -> str | None:
    """Menor polilinha FECHADA que cerca o texto (a sala/região que ele nomeia) ou None."""
    c = estado.caixa(h)
    if c is None:
        return None
    ponto = shapely.geometry.Point((c[0] + c[2]) / 2, (c[1] + c[3]) / 2)
    area_texto = max((c[2] - c[0]) * (c[3] - c[1]), 1e-12)
    janela = _expandir(c, max(doc.altura_texto_tipica() * 200, (c[2] - c[0]) * 20))
    cand, _ = doc.consultar(janela, None, ["LWPOLYLINE"], limite=2000, precisa=False)
    melhor: tuple[float, str] | None = None
    for ch in cand:
        e = estado.entidade(ch)
        if e is None or not e.closed:
            continue
        try:
            poligono = shapely.geometry.Polygon([(p[0], p[1]) for p in e.get_points("xy")])
        except Exception:  # noqa: BLE001
            continue
        if poligono.is_valid and poligono.contains(ponto) and poligono.area >= 4 * area_texto:
            if melhor is None or poligono.area < melhor[0]:
                melhor = (poligono.area, ch)
    return melhor[1] if melhor else None


@ferramenta(
    "achar_rotulo",
    "Conjunto com o texto do desenho que casa (ex.: nome de ambiente) e o menor contorno fechado que o cerca; serve de referência (`de`, `livre_de`).",
)
def achar_rotulo(ctx: Contexto, entrada: EntradaRotulo) -> dict:
    doc = _doc(ctx)
    estado = estado_atual(ctx, doc)
    padrao = entrada.texto.strip()
    if not padrao:
        raise ErroFerramenta("informe o texto do rótulo (ex.: 'GALPÃO')")
    textos, _ = doc.buscar_handles(padrao, None, None, None, None, None)
    textos = [h for h in textos if estado.tipo(h) in TIPOS_TEXTO][:30]
    if not textos:
        raise ErroFerramenta(f"nenhum texto do desenho casa com '{padrao}' (use os nomes da seção Entorno ou cad.buscar(texto=...))")
    hs = list(textos)
    contornos = 0
    for t in textos[:10]:
        ch = _contorno_do_texto(doc, estado, t)
        if ch and ch not in hs:
            hs.append(ch)
            contornos += 1
    r = {"conjunto": _novo_conjunto(ctx, hs), "total": len(hs), "rotulo": f"rótulo «{padrao[:20]}»: {len(textos)} texto(s), {contornos} contorno(s)"}
    return r
