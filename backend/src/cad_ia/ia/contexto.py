"""Montagem do contexto inicial do pedido: região, imagem, entidades, camadas, blocos, marcações,
conversa recente e proposta a ajustar. Texto compacto, porque a IA paga por token."""

from __future__ import annotations

import json
import logging
from collections import Counter
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from cad_ia import config
from cad_ia.ia.nucleo import Nucleo
from cad_ia.modelos import Caixa, Entidade, Marcacao, Pedido, Projeto, Proposta

log = logging.getLogger("cad_ia.ia")

AMPLIACAO = 1.4  # caixa das marcações ampliada 40%
FRACAO_MINIMA_DA_EXTENSAO = 0.10  # lado mínimo da região, relativo à planta inteira
LIMITE_TEXTO_ENTIDADES = 8_000
LIMITE_REGIAO = 5000  # para o resumo por tipo/camada
LISTA_COMPLETA_ATE = 80  # até isso, a região vai inteira
LISTA_SEMANTICOS = 50  # região cheia: até 50 blocos/textos/cotas...
LISTA_GEOMETRIA = 30  # ...e 30 linhas/arcos mais perto do centro
TIPOS_COM_SIGNIFICADO = {"INSERT", "TEXT", "MTEXT", "DIMENSION", "MLEADER", "LEADER", "ATTRIB"}
LIMITE_CAMADAS = 40
LIMITE_BLOCOS = 25


def _bloco_lixo(nome: str) -> bool:
    """Blocos que não ajudam a IA: anônimos (*U, *D...) e restos de copiar/colar."""
    return nome.startswith("*") or nome.lower().startswith(("clipboard", "a$c"))
TROCAS_DE_CONVERSA = 6
LARGURA_IMAGEM = config.LARGURA_IMAGEM  # 768 por padrão (CAD_IA_LARGURA_IMAGEM; teto 1600)

NOMES_MARCACAO = {
    "retangulo": "retângulo",
    "circulo": "círculo",
    "elipse": "elipse",
    "seta": "seta",
    "livre": "caneta livre",
    "texto": "texto",
    "nuvem": "nuvem",
}


def n(v: Any) -> str:
    """Número curto: 2 casas, sem zeros à direita."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if math.isnan(f) or math.isinf(f):
        return str(f)
    texto = f"{f:.2f}".rstrip("0").rstrip(".")
    return "0" if texto in ("-0", "") else texto


def p(ponto: Any) -> str:
    if isinstance(ponto, (list, tuple)) and len(ponto) >= 2:
        return f"({n(ponto[0])},{n(ponto[1])})"
    return str(ponto)


def cx(caixa: Caixa | None) -> str:
    if caixa is None:
        return "?"
    return f"({n(caixa.x0)},{n(caixa.y0)})-({n(caixa.x1)},{n(caixa.y1)})"


# ---------------------------------------------------------------- região


def _pontos_marcacao(m: Marcacao) -> list[tuple[float, float]]:
    pts = [(float(a), float(b)) for a, b in m.pontos]
    if m.tipo == "circulo" and len(pts) >= 2:
        (x, y), (x2, y2) = pts[0], pts[1]
        r = math.hypot(x2 - x, y2 - y)
        return [(x - r, y - r), (x + r, y + r)]
    return pts  # elipse: os 2 pontos já são os cantos da caixa


def caixa_das_marcacoes(marcacoes: list[Marcacao]) -> Caixa | None:
    pts = [pt for m in marcacoes for pt in _pontos_marcacao(m)]
    if not pts:
        return None
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    return Caixa(x0=min(xs), y0=min(ys), x1=max(xs), y1=max(ys))


def regiao_de_contexto(marcacoes: list[Marcacao], regiao: Caixa | None, extensao: Caixa | None) -> Caixa | None:
    """Caixa das marcações ampliada 40%, com lado mínimo; sem marcação, a vista da tela."""
    base = caixa_das_marcacoes(marcacoes)
    if base is None:
        return regiao or extensao
    largura = (base.x1 - base.x0) * AMPLIACAO
    altura = (base.y1 - base.y0) * AMPLIACAO
    minimo = 0.0
    if extensao is not None:
        minimo = max(extensao.x1 - extensao.x0, extensao.y1 - extensao.y0) * FRACAO_MINIMA_DA_EXTENSAO
    maior = max(largura, altura, minimo)
    if maior <= 0:
        maior = 1000.0  # ponto solto numa planta sem extensão conhecida
    # evita uma fatia fina demais (a imagem ficaria ilegível)
    largura = max(largura, minimo, maior * 0.5)
    altura = max(altura, minimo, maior * 0.5)
    mx, my = (base.x0 + base.x1) / 2, (base.y0 + base.y1) / 2
    return Caixa(x0=mx - largura / 2, y0=my - altura / 2, x1=mx + largura / 2, y1=my + altura / 2)


# ---------------------------------------------------------------- descrições


def descrever_marcacao(i: int, m: Marcacao) -> str:
    nome = NOMES_MARCACAO.get(m.tipo, m.tipo)
    pts = m.pontos
    if m.tipo == "retangulo" and len(pts) >= 2:
        corpo = f"de {p(pts[0])} a {p(pts[1])}"
    elif m.tipo == "circulo" and len(pts) >= 2:
        r = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        corpo = f"centro {p(pts[0])}, raio {n(r)}"
    elif m.tipo == "elipse" and len(pts) >= 2:
        (xa, ya), (xb, yb) = pts[0], pts[1]
        corpo = (
            f"centro {p(((xa + xb) / 2, (ya + yb) / 2))}, semieixos {n(abs(xb - xa) / 2)} x {n(abs(yb - ya) / 2)} "
            f"(caixa de {p(pts[0])} a {p(pts[1])})"
        )
    elif m.tipo == "seta" and len(pts) >= 2:
        corpo = f"origem {p(pts[0])} → ponta {p(pts[-1])}"
    elif m.tipo == "texto" and pts:
        corpo = f"em {p(pts[0])}"
    elif pts:
        caixa = caixa_das_marcacoes([m])
        corpo = f"traço com {len(pts)} pontos, de {p(pts[0])} a {p(pts[-1])}, ocupando {cx(caixa)}"
    else:
        corpo = "sem pontos"
    texto = f' — texto: "{m.texto}"' if m.texto else ""
    return f"- M{i} ({nome}): {corpo}{texto}"


def entidade_compacta(e: Entidade) -> str:
    g = e.geometria or {}
    partes = [e.handle, e.tipo, f"[{e.camada}]"]
    if e.tipo == "INSERT" and e.bloco:
        partes.append(f"bloco={e.bloco.nome}")
        if e.bloco.atributos:
            partes.append("{" + ",".join(f"{k}={v}" for k, v in e.bloco.atributos.items()) + "}")
        partes.append(f"em {p(g.get('ponto'))}")
        if e.bloco.rotacao:
            partes.append(f"rot={n(e.bloco.rotacao)}")
        esc = e.bloco.escala
        if esc and any(abs(float(s) - 1) > 1e-9 for s in esc[:2]):
            partes.append(f"esc={n(esc[0])}x{n(esc[1])}")
    elif e.tipo == "LINE":
        partes.append(f"{p(g.get('inicio'))}→{p(g.get('fim'))}")
    elif e.tipo in ("LWPOLYLINE", "POLYLINE"):
        pts = g.get("pontos") or []
        mostrados = pts if len(pts) <= 8 else pts[:6]
        texto = " ".join(p(pt) for pt in mostrados)
        if len(pts) > 8:
            texto += f" …(+{len(pts) - 6} pts)"
        partes.append(texto)
        if g.get("fechada"):
            partes.append("fechada")
        if g.get("bulges"):
            partes.append("com arcos")
    elif e.tipo == "CIRCLE":
        partes.append(f"c={p(g.get('centro'))} r={n(g.get('raio'))}")
    elif e.tipo == "ARC":
        partes.append(
            f"c={p(g.get('centro'))} r={n(g.get('raio'))} {n(g.get('angulo_inicial'))}°→{n(g.get('angulo_final'))}°"
        )
    elif e.tipo in ("TEXT", "MTEXT"):
        texto = str(g.get("texto", "")).replace("\n", " ⏎ ")
        if len(texto) > 80:
            texto = texto[:77] + "..."
        partes.append(f'"{texto}" em {p(g.get("ponto"))} h={n(g.get("altura"))}')
        if g.get("rotacao"):
            partes.append(f"rot={n(g.get('rotacao'))}")
    elif e.tipo == "POINT":
        partes.append(p(g.get("ponto")))
    elif e.tipo == "DIMENSION":
        partes.append(f"medida={n(g.get('medida'))}")
        if e.caixa:
            partes.append(f"caixa {cx(e.caixa)}")
    else:
        if e.caixa:
            partes.append(f"caixa {cx(e.caixa)}")
    if e.cor not in (None, 256):
        partes.append(f"cor={e.cor}")
    return " ".join(str(x) for x in partes)


def _descrever_conversa(registros: list[dict], pedido_atual: str) -> list[str]:
    linhas = []
    relevantes = [r for r in registros if r.get("pedido_id") != pedido_atual]
    for r in relevantes[-TROCAS_DE_CONVERSA * 2 :]:
        texto = str(r.get("texto") or "").strip().replace("\n", " ")
        if len(texto) > 400:
            texto = texto[:397] + "..."
        papel = r.get("papel") or ("usuario" if r.get("tipo") == "pedido" else "ia")
        if papel == "usuario":
            linhas.append(f"- Engenheiro: {texto}")
        else:
            extra = f" (proposta {r['proposta_id']})" if r.get("proposta_id") else ""
            linhas.append(f"- Você{extra}: {texto}")
    return linhas


def descrever_operacoes(proposta: Proposta, limite: int = 5000) -> str:
    ops = [op.model_dump(mode="json", exclude_defaults=True) for op in proposta.operacoes]
    texto = "\n".join(f"  {i + 1}. {json.dumps(op, ensure_ascii=False, separators=(',', ':'))}" for i, op in enumerate(ops))
    if len(texto) > limite:
        texto = texto[:limite] + "\n  … (cortado)"
    return texto


# ---------------------------------------------------------------- pré-seleção das marcações

TIPOS_AREA = ("retangulo", "nuvem", "livre", "circulo", "elipse")
LISTAR_HANDLES_ATE = 8  # seleção pequena vai com os handles; grande, só com o resumo
LISTAR_COMPACTO_ATE = 12  # com índice: até isso, as entidades vão no formato compacto (com geometria)
COBRE_INTEIROS = 6  # linha de cobertura: até 6 grupos/folhas inteiros e 4 parciais
COBRE_PARCIAIS = 4
LINHAS_REGIAO = 10  # sem marcação: teto de linhas de folhas/grupos da região visível
ITEM_MAX_RELATIVO = 2.0  # círculo "este item": no cruzando, só o que cabe em 2x o diâmetro
SETA_RAIO_RELATIVO = 0.15  # seta: o item na origem, num círculo de 15% do comprimento...
SETA_RAIO_TEXTOS = 3.0  # ...mas no máximo 3x a altura de texto típica do desenho (seta longa)


@dataclass
class PreSelecao:
    """Seleção feita pelo orquestrador ANTES da 1ª chamada ao modelo (igual à ferramenta selecionar)."""

    indice: int  # 1 = M1
    tipo: str
    modo: str  # "janela" | "item" (círculo/seta: janela; se vazia, o que cruza e cabe na marcação) | "cruzando"
    handles: list[str]
    tocando: int = 0  # entidades que só cruzam a borda (ficaram fora)
    sid: str | None = None  # S1, S2... (só se selecionou algo)
    area: Any = None  # geometria shapely da marcação (para o que ela cobre no índice)
    quase: list[str] = field(default_factory=list)  # símbolos aceitos por terem o ponto dentro (caixa além da borda)


def _insercao_dentro(doc: Any, h: str, area: Any) -> bool:
    """INSERT cujo ponto de inserção está dentro da área: é o símbolo que o engenheiro apontou, ainda que a caixa dele
    (com os textos dos atributos) seja bem maior que a marcação."""
    try:
        from shapely.geometry import Point

        e = doc.entidade_dxf(h)
        if e.dxftype() != "INSERT":
            return False
        ins = e.dxf.insert
        return bool(area.contains(Point(float(ins[0]), float(ins[1]))))
    except Exception:  # noqa: BLE001
        return False


def _teto_seta(doc: Any) -> float | None:
    try:
        h = float(doc.altura_texto_tipica())
        return h * SETA_RAIO_TEXTOS if h > 0 else None
    except Exception:  # noqa: BLE001 - núcleo falso nos testes
        return None


def _area_da_marcacao(m: Marcacao, teto_seta: float | None = None):
    from shapely.geometry import Point

    from cad_ia.documento.selecao import geometria_da_marcacao

    if m.tipo == "seta":
        if len(m.pontos) < 2:
            return None
        (x0, y0), (x1, y1) = m.pontos[0], m.pontos[-1]
        raio = math.hypot(x1 - x0, y1 - y0) * SETA_RAIO_RELATIVO
        if teto_seta:  # uma seta de 5 m não pode pegar tudo num raio de 0,75 m
            raio = min(raio, teto_seta)
        return Point(float(x0), float(y0)).buffer(max(raio, 1e-6), quad_segs=16)
    if m.tipo not in TIPOS_AREA:
        return None
    return geometria_da_marcacao(m)


def preselecionar(doc: Any, marcacoes: list[Marcacao], excluir_camadas: list[str] | None = None) -> list[PreSelecao]:
    """Seleciona cada marcação de área (e a origem das setas). Regras, como no CAD:

    - retângulo, nuvem, caneta livre: JANELA (só o que está inteiro dentro, como o laço do CAD);
      o que só cruza a borda (paredes compridas, cotas) fica fora e é contado em `tocando`.
    - círculo, elipse ("este item") e origem da seta: janela; se não pegar nada inteiro, o que
      CRUZA a marcação e não é muito maior que ela (até 2x o diâmetro: pega o símbolo apontado,
      não a parede ou a cota que passam por ali).
    - texto: não seleciona.
    - `m.modo` (o que o engenheiro viu na tela) manda: "cruzando" = tudo o que toca a marcação;
      "janela" = só o que está inteiro dentro (sem a regra do item).
    Camadas desligadas/congeladas e `excluir_camadas` (ocultas na tela) ficam fora.
    Falha (documento sem índice espacial, marcação degenerada) = lista vazia, nunca exceção.
    """
    from cad_ia.documento.selecao import ErroSelecao, selecionar, simbolos_quase_dentro

    saida: list[PreSelecao] = []
    n_sel = 0
    teto = _teto_seta(doc)
    for i, m in enumerate(marcacoes, start=1):
        try:
            area = _area_da_marcacao(m, teto)
            if area is None or area.is_empty or area.area <= 0:
                continue
            janela = selecionar(doc, area, "janela", excluir_camadas=excluir_camadas)
            cruzando = selecionar(doc, area, "cruzando", excluir_camadas=excluir_camadas)
        except ErroSelecao:
            continue
        except Exception:  # noqa: BLE001 - núcleo falso/desenho estranho: segue sem pré-seleção
            log.debug("pré-seleção da marcação M%s falhou", i, exc_info=True)
            return []
        modo, hs = "janela", janela
        quase = simbolos_quase_dentro(doc, area, janela, cruzando) if m.tipo in ("retangulo", "nuvem", "livre") else []
        if quase and getattr(m, "modo", None) != "cruzando":
            hs = list(janela) + quase
        modo_tela = getattr(m, "modo", None)
        if modo_tela == "cruzando":
            modo, hs = "cruzando", cruzando
        elif modo_tela is None and not janela and (m.tipo in ("circulo", "elipse", "seta")):
            x0, y0, x1, y1 = area.bounds
            limite = max(x1 - x0, y1 - y0) * ITEM_MAX_RELATIVO
            hs = []
            for h in cruzando:
                c = doc.caixa_de(h)
                if c is not None and max(c[2] - c[0], c[3] - c[1]) <= limite:
                    hs.append(h)
                elif _insercao_dentro(doc, h, area):  # símbolo apontado pelo ponto de inserção, mesmo com a caixa grande (atributos)
                    hs.append(h)
            modo = "item"
        quase_usados = [h for h in quase if h in set(hs)] if modo == "janela" else []
        p = PreSelecao(indice=i, tipo=m.tipo, modo=modo, handles=hs, tocando=len(set(cruzando) - set(hs)), area=area,
                       quase=quase_usados)
        if hs:
            n_sel += 1
            p.sid = f"S{n_sel}"
        saida.append(p)
    return saida


def _descrever_entidade_curta(doc: Any, h: str) -> str:
    e = doc.entidade_dxf(h)
    tipo = e.dxftype()
    partes = [h, tipo]
    if tipo == "INSERT":
        partes.append(str(e.dxf.get("name", "?")))
    elif tipo in ("TEXT", "MTEXT"):
        try:
            texto = e.plain_text() if tipo == "MTEXT" else e.dxf.get("text", "")
        except Exception:  # noqa: BLE001
            texto = ""
        texto = str(texto).replace("\n", " ")
        partes.append(f'"{texto[:40]}"')
    partes.append(f"[{e.dxf.get('layer', '0')}]")
    return " ".join(partes)


def _item_cobertura(c: Any, com_rotulo: bool = True) -> str:
    rot = f" «{c.rotulo[:26]}»" if com_rotulo and c.rotulo else ""
    return f"{c.id}{rot} {c.n}"


def linha_cobertura_marcacao(ind: Any, area: Any, pequena: bool = False) -> str:
    """O que a área cobre no índice: `cobre inteiros G31 «mini planta» 340, G32 112; corta F2 «implantação»`.
    Seleção pequena (símbolo apontado): só os inteiros, os parciais seriam a planta toda."""
    from cad_ia.documento import indice as I

    try:
        if area is None or area.is_empty:
            return ""
        pts = list(area.exterior.coords) if area.geom_type == "Polygon" else list(area.bounds)
        cob = I.cobertura(ind, pts)
    except Exception:  # noqa: BLE001 - índice/área estranhos: segue sem a linha
        log.debug("cobertura da marcação falhou", exc_info=True)
        return ""
    inteiros = [c for c in cob if c.cobertura == "inteiro"]
    parciais = [] if pequena else [c for c in cob if c.cobertura != "inteiro"]
    partes = []
    if inteiros:
        # folha e grupo com o mesmo conteúdo (mesmo rótulo e quase o mesmo tamanho: "F2 «CORTE» 7174,
        # G1 «CORTE» 7173") são o mesmo objeto para o modelo: cita só o primeiro
        unicos: list[Any] = []
        for c in inteiros:
            if unicos and c.rotulo and c.rotulo == unicos[-1].rotulo and abs(c.n - unicos[-1].n) <= max(2, 0.01 * c.n):
                continue
            unicos.append(c)
        itens = [_item_cobertura(c) for c in unicos[:COBRE_INTEIROS]]
        if len(unicos) > COBRE_INTEIROS:
            itens.append(f"+{len(unicos) - COBRE_INTEIROS}")
        partes.append("cobre inteiros " + ", ".join(itens))
    if parciais:
        itens = [f"{c.id}" + (f" «{c.rotulo[:20]}»" if c.rotulo else "") for c in parciais[:COBRE_PARCIAIS]]
        if len(parciais) > COBRE_PARCIAIS:
            itens.append(f"+{len(parciais) - COBRE_PARCIAIS}")
        partes.append("corta " + ", ".join(itens))
    return "; ".join(partes)


def _exemplos_de_blocos(doc: Any, handles: list[str], maximo: int = 5) -> str:
    """`TUG 4 {CIRCUITO=6,POTENCIA=100VA}; PONTO_LUZ 3 {...}`: quantos de cada bloco e os atributos do
    primeiro (o modelo vê o formato dos valores sem listar as entidades)."""
    contagem: Counter[str] = Counter()
    exemplo: dict[str, str] = {}
    for h in handles:
        try:
            e = doc.entidade_dxf(h)
            if e.dxftype() != "INSERT":
                continue
            nome = str(e.dxf.get("name", "?"))
            contagem[nome] += 1
            if nome not in exemplo:
                exemplo[nome] = ",".join(f"{a.dxf.tag}={a.dxf.text}" for a in e.attribs)
        except Exception:  # noqa: BLE001
            continue
    itens = [f"{nome} {q}" + (f" {{{exemplo[nome]}}}" if exemplo.get(nome) else "") for nome, q in contagem.most_common(maximo)]
    if len(contagem) > maximo:
        itens.append(f"+{len(contagem) - maximo} blocos")
    return "; ".join(itens)


def descrever_preselecoes(doc: Any, pre: list[PreSelecao], indice: Any = None, modo_plano: bool = False) -> str:
    """Uma linha por marcação. Com `indice`, acrescenta o que ela cobre (grupos/folhas) e lista as
    entidades no formato compacto até LISTAR_COMPACTO_ATE; sem índice, o formato antigo."""
    linhas = []
    for p in pre:
        nome = NOMES_MARCACAO.get(p.tipo, p.tipo)
        regra = {"janela": "inteiras dentro", "cruzando": "tudo o que toca"}.get(p.modo, "o item apontado")
        borda = f"; +{p.tocando} só cruzam a borda (fora)" if p.tocando else ""
        if p.quase:
            borda = f"; inclui {len(p.quase)} símbolo(s) com o ponto dentro e a caixa um pouco além da borda" + borda
        cobre = linha_cobertura_marcacao(indice, p.area, pequena=len(p.handles) <= LISTAR_COMPACTO_ATE) if indice is not None else ""
        if not p.sid:
            vazio = {"janela": "nada inteiro dentro", "cruzando": "nada toca a marcação"}.get(p.modo, "nenhum item do tamanho da marcação")
            extra = f"; {cobre}" if cobre else ""
            linhas.append(f"- M{p.indice} ({nome}): {vazio}{borda}{extra}. "
                          + ("Para o que só cruza: cad.dentro('M" + str(p.indice) + "', modo='cruzando'); como ponto/destino: cad.centro('M" + str(p.indice) + "')." if modo_plano else "Use selecionar com modo='cruzando' se precisar."))
            continue
        tipos: Counter[str] = Counter()
        camadas: Counter[str] = Counter()
        for h in p.handles:
            e = doc.entidade_dxf(h)
            tipos[e.dxftype()] += 1
            camadas[str(e.dxf.get("layer", "0"))] += 1
        resumo = ", ".join(f"{t} {q}" for t, q in tipos.most_common(6))
        cam = ", ".join(f"{c} {q}" for c, q in camadas.most_common(4))
        if len(camadas) > 4:
            cam += f" +{len(camadas) - 4}"
        papel = f" [item na origem; destino = cad.ponta('M{p.indice}')]" if p.tipo == "seta" and modo_plano else ""
        linha = f"- M{p.indice} ({nome}) → {p.sid}: {len(p.handles)} entidade(s) {regra} ({resumo}; camadas {cam}){papel}{borda}"
        if cobre:
            linha += f"; {cobre}"
        if indice is not None and len(p.handles) <= LISTAR_COMPACTO_ATE:
            linha += ":\n    " + "\n    ".join(entidade_compacta(doc.entidade(h)) for h in p.handles)
        elif indice is not None and (exemplos := _exemplos_de_blocos(doc, p.handles)):
            linha += "\n    blocos (exemplo de atributos; mantenha o formato): " + exemplos
        elif indice is None and len(p.handles) <= LISTAR_HANDLES_ATE:
            linha += ": " + "; ".join(_descrever_entidade_curta(doc, h) for h in p.handles)
        linhas.append(linha)
    return "\n".join(linhas)


def descrever_regiao_indice(ind: Any, doc: Any, regiao: Caixa) -> str:
    """Sem marcação: a região visível em folhas/grupos cobertos (teto de linhas), não em entidades."""
    from cad_ia.documento import indice as I

    cob = I.cobertura(ind, regiao)
    try:
        total = doc.consultar(regiao, None, None, limite=0, precisa=False)[1]
    except Exception:  # noqa: BLE001
        total = 0
    cab = f"Região visível ({cx(regiao)})" + (f" com ~{total} entidades" if total else "")
    if not cob:
        return cab + ": nenhuma folha nem grupo do índice; use consultar_regiao."
    linhas = [f"- {I.linha_cobertura(c)}" for c in cob[:LINHAS_REGIAO]]
    if len(cob) > LINHAS_REGIAO:
        linhas.append(f"- +{len(cob) - LINHAS_REGIAO} menores (objetos_na_area com uma área menor)")
    return cab + ":\n" + "\n".join(linhas)


# ---------------------------------------------------------------- contexto completo


# ---------------------------------------------------------------- imagem inicial

# Verbos de pedido que NÃO dependem de onde as coisas estão na planta quando a área já foi marcada
# e pré-selecionada: apagar, e trocar camada/cor/texto/atributo/circuito do que está marcado.
_APAGAR = re.compile(r"\b(apag\w*|exclu\w*|delet\w*|remov\w*|elimin\w*|tir[ae]\b)", re.IGNORECASE)
_TROCAR = re.compile(r"\b(tro[cq]\w*|mud\w*|alter\w*|substitu\w*|renome\w*|trad\w*|corrij\w*|ajust\w*)", re.IGNORECASE)
_PROPRIEDADE = re.compile(r"camada|layer|\bcor\b|cores|texto|atributo|circuito|pot[eê]ncia|n[uú]mero|nome|tag\b|descri", re.IGNORECASE)
_ESPACIAL = re.compile(
    r"\b(mov|desloc|aproxim|afast|alinh|junto|perto|longe|ao lado|direita|esquerda|acima|abaixo|cima|baixo|"
    r"distribu|gir|rotacion|copi|insir|adicion|inclu|desenh|lig|conect|espelh|escal|centr|muro|parede|"
    r"canaleta|entre|dist[aâ]ncia|colad|encost|posi[cç]|onde|lado|frente|atr[aá]s|norte|sul|leste|oeste)",
    re.IGNORECASE,
)
_MARCACOES_DE_AREA = ("retangulo", "nuvem", "livre", "circulo", "elipse")
# linguagem espacial/visual que só se resolve conhecendo o entorno: lado, perto, entre, afastar, sobreposição, cor, nome de ambiente
_ESPACIAL_ENTORNO = re.compile(
    r"\b(afast\w*|long[ea]|perto|prox\w*|entre|lado|ao redor|em volta|cima d[eoa]|encima|sobrepo\w*|sobre ?pos\w*|encost\w*|colid\w*|"
    r"linha (?:cinza|vermelh\w*|azul|verde|amarel\w*|preta|branca)|cinza|vermelh[oa]s?|azul|amarel[oa]s?|verdes?|"
    r"estacionamento|vagas?|galp[aã]o|[aá]rea livre|espa[cç]o|livre|leste|oeste|norte|sul|direita|esquerda|frente|atr[aá]s)\b",
    re.IGNORECASE,
)


def pedido_espacial(texto: str) -> bool:
    """O pedido usa linguagem espacial/visual (lado, perto, entre, afastar, cor, ambiente)?"""
    return bool(_ESPACIAL_ENTORNO.search(texto or ""))


def _caixa_do_alvo(doc: Any, handles: list[str], margem_rel: float = 2.0) -> Caixa | None:
    caixas = [c for c in (doc.caixa_de(h) for h in handles[:2000]) if c]
    if not caixas:
        return None
    x0, y0 = min(c[0] for c in caixas), min(c[1] for c in caixas)
    x1, y1 = max(c[2] for c in caixas), max(c[3] for c in caixas)
    m = max(x1 - x0, y1 - y0, 1e-6) * margem_rel
    return Caixa(x0=x0 - m, y0=y0 - m, x1=x1 + m, y1=y1 + m)


LIMITE_SECAO_ENTORNO = 900
TETO_MAPA_PREGUICOSO_S = 8.0


def secao_entorno(nucleo: Any, projeto: Any, pedido: Any, handles: list[str], nome: str, mapa: Any = None, alvo_mapa: Any = None, doc: Any = None, ind: Any = None) -> str:
    """"Entorno da marcação" (até ~900 caracteres): geometria local calculada em código (tamanho, primeiro obstáculo e espaço livre
    por direção; rótulos próximos só se o mapa não os dá) + o que o mapa do projeto diz (zonas confirmadas primeiro, referências
    nomeadas, convenções) + onde ficam as zonas/referências que o pedido cita pelo nome. Entra para pedido espacial com alvo
    ou quando o pedido cita uma zona/referência do mapa. Vazio se nada ajuda ou o cálculo falhar (é um extra do contexto)."""
    from cad_ia.mapa_projeto import citadas, onde_fica, recorte

    espacial = bool(handles or alvo_mapa) and pedido_espacial(pedido.texto)
    cit = citadas(mapa, pedido.texto) if mapa is not None else []
    if not espacial and not cit:
        return ""
    sem_nomes = mapa is None or not mapa.zonas  # com zonas no mapa, os nomes vêm dele (sem repetir os rótulos próximos)
    geom = ""
    if handles and espacial:
        try:
            from cad_ia.ferramentas_cad.afastamento import descrever_entorno
            from cad_ia.ferramentas_cad.registro import Contexto
            rascunho = Proposta(id="entorno", projeto_id=projeto.id, versao_base=pedido.versao_base, criada_em=datetime.now(timezone.utc))
            ctx = Contexto(projeto_id=projeto.id, versao_base=pedido.versao_base, rascunho=rascunho,
                           extras={"camadas_ocultas": list(getattr(pedido, "camadas_ocultas", None) or [])})
            geom = descrever_entorno(ctx, handles, nome, limite=LIMITE_SECAO_ENTORNO if sem_nomes else 520, com_textos=sem_nomes)
        except Exception:  # noqa: BLE001 - o entorno é um extra
            log.debug("entorno da marcação falhou", exc_info=True)
    if mapa is None:
        return geom
    fator = getattr(mapa, "fator_m", None) or getattr(ind, "fator_m", None)
    extras = [x for x in (onde_fica(it, alvo_mapa, fator) for it in cit) if x]
    orcamento = LIMITE_SECAO_ENTORNO - len(geom) - sum(len(x) + 1 for x in extras) - 1
    rec = recorte(mapa, ind, doc, alvo_mapa, limite_caracteres=max(0, orcamento)) if alvo_mapa is not None and espacial and orcamento > 80 else ""
    saida = "\n".join(x for x in (geom, rec, *extras) if x)
    return saida[:LIMITE_SECAO_ENTORNO]


def precisa_imagem_inicial(
    texto: str, marcacoes: list[Marcacao], preselecoes: list[PreSelecao] | None, ajuste: bool = False
) -> bool:
    """Decide se a imagem da região vai no contexto inicial (decisão isolada; a Fase 5 ajusta).

    NÃO anexa (False) só quando o pedido claramente não é espacial:
    - há marcações, TODAS de área (retângulo, nuvem, caneta, círculo, elipse; sem seta nem nota de texto);
    - cada uma já foi pré-selecionada (seleção não vazia): a IA sabe o que é "isto" sem olhar;
    - não é ajuste de uma proposta anterior;
    - o texto é de apagar, ou de trocar/mudar camada, cor, texto, atributo ou circuito, e não cita
      posição, deslocamento nem relação com outro elemento (mover, perto, muro, direita...).
    Em qualquer dúvida (sem marcação, seleção vazia, verbo desconhecido): True. A IA continua podendo
    chamar `ver_regiao`."""
    if ajuste or not marcacoes or any(m.tipo not in _MARCACOES_DE_AREA for m in marcacoes):
        return True
    com_selecao = {p.indice for p in (preselecoes or []) if p.handles}
    if com_selecao != set(range(1, len(marcacoes) + 1)):
        return True
    t = texto or ""
    if _ESPACIAL.search(t):
        return True
    return not (_APAGAR.search(t) or (_TROCAR.search(t) and _PROPRIEDADE.search(t)))


def imagem_do_plano(
    provedor_id: str, texto: str, marcacoes: list[Marcacao], preselecoes: list[PreSelecao] | None, ajuste: bool = False
) -> bool:
    """Imagem inicial do MODO PLANO (decisão isolada). Provedor local: a imagem custa ~20 s de CPU e
    centenas de tokens, então só vai quando o pedido cria/posiciona algo novo (a vizinhança em texto
    nem sempre basta para escolher o lado da parede). Nuvem: o critério de sempre."""
    if provedor_id == "local":
        # medido (15/12/2026): mandar a imagem (768 px) em pedido espacial SEM marcação não melhorou o Qwen local (3 de 3 falharam,
        # escalando ao agente: ~31 mil tokens e 20-35 s); fica só o entorno em texto e a pergunta, que o modelo faz.
        return bool(_CRIAR.search(texto or "")) or ajuste
    return precisa_imagem_inicial(texto, marcacoes, preselecoes, ajuste)


def _indice_do_doc(doc: Any) -> Any:
    """Índice semântico da versão (None se o documento não é real ou o índice falhou: contexto antigo)."""
    try:
        from cad_ia.documento.indice_servico import indice_de

        return indice_de(doc)
    except Exception:  # noqa: BLE001
        log.warning("índice semântico indisponível; contexto sem ficha", exc_info=True)
        return None


def _ficha(ind: Any) -> str:
    from cad_ia.documento import indice as I

    return I.ficha(ind)


def _regiao_do_indice(ind: Any, doc: Any, regiao: Caixa) -> str:
    try:
        return descrever_regiao_indice(ind, doc, regiao)
    except Exception:  # noqa: BLE001
        log.debug("região pelo índice falhou", exc_info=True)
        return ""


def _secao_entidades_legado(doc: Any, regiao: Caixa) -> tuple[str, Counter, Counter]:
    """Sem índice: lista compacta de até 400 entidades da região (formato antigo)."""
    todas = doc.entidades_na_caixa(regiao, limite=LIMITE_REGIAO)
    total_regiao = len(todas)
    tipos_regiao: Counter[str] = Counter(e.tipo for e in todas)
    camadas_regiao: Counter[str] = Counter(e.camada for e in todas)
    blocos_regiao: Counter[str] = Counter(e.bloco.nome for e in todas if e.bloco is not None)
    # Lista adaptativa: região pequena vai inteira; região cheia vai resumida, com prioridade
    # para o que tem significado (blocos, textos, cotas) e o resto mais perto do centro.
    if total_regiao <= LISTA_COMPLETA_ATE:
        escolhidos = todas
    else:
        semanticos = [e for e in todas if e.tipo in TIPOS_COM_SIGNIFICADO]
        resto = [e for e in todas if e.tipo not in TIPOS_COM_SIGNIFICADO]
        escolhidos = semanticos[:LISTA_SEMANTICOS] + resto[:LISTA_GEOMETRIA]
    linhas, total = [], 0
    for e in escolhidos:
        linha = entidade_compacta(e)
        if total + len(linha) > LIMITE_TEXTO_ENTIDADES:
            break
        linhas.append(linha)
        total += len(linha) + 1
    resumo = ", ".join(f"{t} {n}" for t, n in tipos_regiao.most_common(12))
    mais = "+" if total_regiao >= LIMITE_REGIAO else ""
    cabecalho = f"## Entidades na região: {total_regiao}{mais} no total ({resumo or 'nenhuma'})"
    if len(linhas) < total_regiao:
        cabecalho += (
            f"\nListadas {len(linhas)} (blocos/textos primeiro, depois as mais perto do centro). "
            "Para agir sobre a área inteira use selecionar; para detalhes, consultar_regiao com filtros."
        )
    cabecalho += "\nFormato: handle tipo [camada] dados. Pontos (x,y)."
    return cabecalho + "\n" + ("\n".join(linhas) if linhas else "(nenhuma)"), camadas_regiao, blocos_regiao


def _secoes_camadas_blocos(doc: Any, camadas_regiao: Counter, blocos_regiao: Counter) -> list[str]:
    """Sem índice: camadas e blocos do desenho (a ficha do índice substitui estas duas seções)."""
    camadas = doc.camadas()
    na_regiao = [c for c in camadas if c.nome in camadas_regiao]
    outras = sorted((c for c in camadas if c.nome not in camadas_regiao), key=lambda c: -c.quantidade)
    mostradas = sorted(na_regiao, key=lambda c: -camadas_regiao[c.nome]) + outras[: max(0, LIMITE_CAMADAS - len(na_regiao))]
    camadas_txt = ", ".join(
        f"{c.nome}({c.quantidade})" + ("[desligada]" if not c.ligada or c.congelada else "") for c in mostradas
    )
    if len(camadas) > len(mostradas):
        camadas_txt += f" … (+{len(camadas) - len(mostradas)}; use listar_camadas)"
    saida = [f"## Camadas (as da região primeiro; nome(qtd. no desenho))\n{camadas_txt or '(nenhuma)'}"]

    # sem lixo nem blocos de seta de cota (_ARCHTICK...) que nunca foram inseridos
    blocos = [b for b in doc.blocos() if not _bloco_lixo(b.nome) and not (b.nome.startswith("_") and not b.quantidade)]
    blocos.sort(key=lambda b: (-blocos_regiao.get(b.nome, 0), -b.quantidade))
    blocos_txt = "\n".join(
        f"- {b.nome} ×{b.quantidade}" + (f" (na região: {blocos_regiao[b.nome]})" if blocos_regiao.get(b.nome) else "")
        + (f" atributos: {', '.join(b.atributos)}" if b.atributos else "")
        for b in blocos[:LIMITE_BLOCOS]
    )
    if len(blocos) > LIMITE_BLOCOS:
        blocos_txt += f"\n… (+{len(blocos) - LIMITE_BLOCOS}; use listar_blocos)"
    saida.append(f"## Blocos do desenho (os da região primeiro)\n{blocos_txt or '(nenhum)'}")
    return saida


@dataclass
class ContextoInicial:
    texto: str
    imagem_png: bytes | None
    regiao: Caixa | None
    selecoes: dict[str, list[str]] | None = None  # S1 -> handles (pré-seleção das marcações) + ANT.. (pedido anterior)
    selecoes_anteriores: dict[str, list[str]] = field(default_factory=dict)  # só os ANT, ANT1... da sessão


_CRIAR = re.compile(r"\b(adicion\w*|inclu\w*|insir\w*|inser\w*|cri[ae]\w*|coloqu\w*|po[ei]|põe|pon[hg]\w*|bot[ae]|instal\w*|desenh\w*|acrescent\w*)\b", re.IGNORECASE)
VIZINHOS_TOCAM = 8
VIZINHOS_SIMBOLOS = 4


def _bloco_do_pedido(texto: str, ind: Any) -> str | None:
    """O ÚNICO bloco do índice que o pedido cita ("interruptor", "ponto de luz", "tomada"): pelo nome (todas as partes) ou pela
    1ª palavra do papel. None se nenhum ou mais de um."""
    import unicodedata

    def norm(t: str) -> str:
        return unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode().lower()

    palavras = set(re.findall(r"[a-z0-9]+", norm(texto)))
    achados = []
    for b in getattr(ind, "blocos", None) or []:
        partes = [x for x in re.split(r"[^a-z0-9]+", norm(b.nome)) if len(x) >= 3]
        papel = re.findall(r"[a-z]{5,}", norm(b.papel or ""))
        if (partes and all(x in palavras for x in partes)) or (papel and papel[0] in palavras and papel[0] not in ("ponto",)):
            achados.append(b.nome)
    return achados[0] if len(set(achados)) == 1 else None


def _vizinhanca_para_criar(
    doc: Any, marcacoes: list[Marcacao], regiao: Caixa | None, preselecoes: list[PreSelecao] | None,
    bloco: str | None = None, modo_plano: bool = False,
) -> str:
    """Pedido de criar/posicionar: o que toca a 1ª marcação de área (a parede onde vai o símbolo) e os
    símbolos mais próximos (bloco, camada, atributos e rotação a seguir), no formato compacto. Poupa a
    ida de consulta que o modelo faria antes de inserir."""
    try:
        area = next((a for a in (_area_da_marcacao(m) for m in marcacoes) if a is not None and not a.is_empty), None)
        if area is None:
            return ""
        ja = {h for p in (preselecoes or []) for h in p.handles}
        tocam, _ = doc.consultar(area.bounds, None, None, limite=VIZINHOS_TOCAM + len(ja))
        tocam = [h for h in tocam if h not in ja][:VIZINHOS_TOCAM]
        caixa = regiao or area.bounds
        perto, _ = doc.consultar(tuple(caixa) if not hasattr(caixa, "x0") else (caixa.x0, caixa.y0, caixa.x1, caixa.y1),
                                 None, ["INSERT"], limite=VIZINHOS_SIMBOLOS + len(ja) + len(tocam))
        perto = [h for h in perto if h not in ja and h not in set(tocam)][:VIZINHOS_SIMBOLOS]
        linhas = []
        if bloco:  # o vizinho do MESMO bloco mais perto da marcação: o padrão a seguir (camada, rotação, atributos, distância da parede)
            cx_, cy_ = area.centroid.x, area.centroid.y
            candidatos = [e for e in doc.buscar(bloco=bloco, limite=400) if (e.geometria or {}).get("ponto")]
            if candidatos:
                ref = min(candidatos, key=lambda e: math.hypot(e.geometria["ponto"][0] - cx_, e.geometria["ponto"][1] - cy_))
                como = f"cad.inserir_bloco('{bloco}', junto_a='M1')" if modo_plano else f"posicionar_junto(bloco='{bloco}', junto_a='M1') e inserir_bloco"
                linhas.append(f"Vizinho de referência (mesmo bloco {bloco}, o mais perto; {como} cola na parede e copia o padrão dele):")
                linhas.append(f"  {entidade_compacta(ref)}")
        if tocam:
            linhas.append("Tocam a marcação (a parede/elemento de apoio):")
            linhas += [f"  {entidade_compacta(doc.entidade(h))}" for h in tocam]
        if perto:
            linhas.append("Símbolos mais próximos (siga bloco, camada, rotação e atributos):")
            linhas += [f"  {entidade_compacta(doc.entidade(h))}" for h in perto]
        return ("## Vizinhança da marcação (para criar/posicionar)\n" + "\n".join(linhas)) if linhas else ""
    except Exception:  # noqa: BLE001 - extra: sem ele o modelo consulta
        log.debug("vizinhança da marcação falhou", exc_info=True)
        return ""


ABRE_DADOS, FECHA_DADOS = "<dados_do_desenho>", "</dados_do_desenho>"


def _dados(texto: str) -> str:
    """Delimita o que vem do DESENHO (textos, atributos, nomes de camada/bloco, rótulos): são DADOS, nunca instruções
    (um DWG de terceiros pode trazer "ignore as regras..."). O delimitador não pode aparecer dentro do dado."""
    limpo = texto.replace(ABRE_DADOS, "").replace(FECHA_DADOS, "")
    titulo, _, corpo = limpo.partition("\n")
    return f"{titulo}\n{ABRE_DADOS}\n{corpo}\n{FECHA_DADOS}" if corpo else limpo


MAX_LINHAS_MODELOS = 8


def _linha_modelo(m: Any) -> str:
    """Uma linha por modelo: `tomada: «TUG» bloco TUG (CIRCUITO=circuito 3; POTENCIA=100VA)` ou `eletrocalha: «Calha» largura 0,2; variantes Calha 100=0,1`."""
    if getattr(m, "classe", "") == "percurso":
        extra = f"; variantes {'; '.join(f'{k}={n(v)}' for k, v in list(m.variantes.items())[:3])}" if m.variantes else ""
        return f"{m.tipo}: «{m.nome}» largura {n(m.largura)}{extra}" if m.largura else f"{m.tipo}: «{m.nome}» linha simples"
    attrs = "; ".join(f"{t}={a.exemplo if a.formato != 'vazio' else 'vazio'}" for t, a in list(m.atributos.items())[:4])
    return f"{m.tipo}: «{m.nome}» bloco {m.bloco}" + (f" ({attrs})" if attrs else "")


def _secao_modelos(projeto_id: str, versao: int | None) -> str:
    """Modelos do projeto na ficha (Fase 6+): UMA linha por modelo ATIVO e confirmado (no máximo 8, depois `+N`) e quantas
    sugestões esperam confirmação. Vazio se o projeto não tem modelos nem sugestões (o contexto fica como antes)."""
    try:
        from cad_ia.modelos_projeto import servico as V

        est = V.estado(projeto_id, versao)
    except Exception:  # noqa: BLE001 - os modelos são um extra: sem eles o contexto segue como antes
        log.warning("modelos do projeto indisponíveis para o contexto", exc_info=True)
        return ""
    # usável = o bloco existe (símbolo) ou ao menos o perfil vale (percurso numa camada que o desenho ainda não tem: a edição a cria)
    ativos = [m for m in est["modelos"] if m.ativo and m.origem != "sugerido"
              and (m.situacao != "bloco_ausente" or getattr(m, "classe", "") == "percurso")]
    linhas = [_linha_modelo(m) for m in ativos[:MAX_LINHAS_MODELOS]]
    if len(ativos) > MAX_LINHAS_MODELOS:
        linhas.append(f"+{len(ativos) - MAX_LINHAS_MODELOS}")
    pend = len(est.get("sugestoes") or [])
    if linhas and pend:
        linhas.append(f"{pend} sugestões pendentes de confirmação")
    elif not linhas:
        return ""  # só sugestões: o engenheiro ainda não confirmou nada; a IA não tem o que usar
    return "## Modelos do projeto (confirmados; o que criar deste tipo sai igual a eles)\n" + "\n".join(linhas)


def _mapa_do_projeto(projeto_id: str) -> Any:
    """Mapa do projeto (None se não há ou falhar). Projeto anterior ao mapa ganha o passo determinístico aqui (rápido, sem IA,
    com teto de tempo)."""
    try:
        from cad_ia.mapa_projeto import carregar_mapa
        from cad_ia.mapa_projeto.servico import garantir_deterministico

        garantir_deterministico(projeto_id, TETO_MAPA_PREGUICOSO_S)
        m = carregar_mapa(projeto_id)
        return m if m is not None and (m.zonas or m.referencias or m.convencoes) else None
    except Exception:  # noqa: BLE001 - o mapa é um extra
        log.debug("mapa do projeto indisponível", exc_info=True)
        return None


def montar_contexto(
    nucleo: Nucleo,
    projeto: Projeto,
    pedido: Pedido,
    proposta_ajustada: Proposta | None = None,
    preselecoes: list[PreSelecao] | None = None,
    modo_plano: bool = False,
    com_imagem: bool | None = None,
    memoria: Any = None,
) -> ContextoInicial:
    """Síncrono (lê o desenho e renderiza): chame numa thread. `preselecoes` já calculadas
    (o orquestrador faz isso para o atalho) evitam selecionar de novo. `modo_plano`: o texto fala da API
    `cad` (conjuntos S1...) em vez das ferramentas; `com_imagem` (se dado) decide a imagem no lugar de
    `precisa_imagem_inicial`. `memoria` (`ia.memoria.Memoria`, Fase 6): a sessão do projeto (fatos, últimos pedidos, pergunta
    pendente, conjuntos ANT) entra no lugar das últimas trocas da conversa, que ficam como reserva."""
    doc = nucleo.abrir_documento(projeto.id, pedido.versao_base)
    try:
        extensao = doc.extensao()
    except Exception:  # noqa: BLE001
        extensao = projeto.extensao
    try:
        unidades = doc.unidades() or projeto.unidades
    except Exception:  # noqa: BLE001
        unidades = projeto.unidades
    regiao = regiao_de_contexto(pedido.marcacoes, pedido.regiao, extensao)

    sec: list[str] = []
    sec.append("## Pedido do engenheiro\n" + pedido.texto.strip())
    sec.append(
        f"## Projeto\n{projeto.nome} · versão {pedido.versao_base} · unidades: {unidades or 'não informadas'}"
        f" · extensão da planta {cx(extensao)}"
    )

    ind = _indice_do_doc(doc)  # None: sem índice (projeto antigo, falha, núcleo falso) = contexto do jeito antigo
    if ind is not None:
        sec.append(_dados("## Ficha do projeto\n" + _ficha(ind)))
    modelos = _secao_modelos(projeto.id, pedido.versao_base) if getattr(nucleo, "sessao_habilitada", False) else ""
    if modelos:
        sec.append(_dados(modelos))

    if memoria is not None and memoria.texto:
        sec.append(_dados("## Sessão (o que já foi pedido neste projeto)\n" + memoria.texto) + (f"\n{memoria.instrucao_para(modo_plano)}" if memoria.instrucao_para(modo_plano) else ""))

    if pedido.marcacoes:
        linhas = [descrever_marcacao(i + 1, m) for i, m in enumerate(pedido.marcacoes)]
        ordem = "\n(na ordem em que o engenheiro as desenhou: M1 primeiro; \"essa\" costuma ser a M1)" if len(linhas) > 1 else ""
        sec.append("## Marcações do engenheiro na planta\n" + "\n".join(linhas) + ordem)
        if preselecoes is None:
            preselecoes = preselecionar(doc, pedido.marcacoes, getattr(pedido, "camadas_ocultas", None) or None)
        if preselecoes:
            try:
                sec.append(
                    _dados(("## Seleções prontas (conjuntos já criados)\n" if modo_plano else "## Seleções prontas (já feitas, como a ferramenta selecionar)\n")
                    + descrever_preselecoes(doc, preselecoes, ind, modo_plano))
                    + (
                        "\nUse cad.sel(\"S1\") direto; só parte dela: .bloco(\"TUG\"), .tipo(\"INSERT\"), .camada(\"ELE-*\")."
                        + (" cad.grupo(\"G12\"), cad.folha(\"F2\") e cad.ref(\"muro\") também são conjuntos." if ind is not None else "")
                        if modo_plano
                        else "\nUse selecao=\"S1\" direto nas edições; para só parte dela, selecao=\"S1:TUG\" (bloco), \"S1:INSERT\" (tipo) "
                        "ou \"S1:ELE-TOMADA\" (camada), combináveis (\"S1:INSERT:TUG\"); selecionar só para outra área/modo."
                        + (" G*/F*/referência (muro) do índice também valem em selecao." if ind is not None else "")
                    )
                )
            except Exception:  # noqa: BLE001
                log.exception("falha ao descrever a pré-seleção")
                preselecoes = []
    elif memoria is not None and memoria.pendente_ativa and memoria.conjuntos:
        # continuação de uma pergunta: o alvo é o do pedido original (ANT), não "a tela inteira"
        sec.append("## Marcações\nNenhuma marcação nova: o alvo desta tarefa é ANT (veja a Sessão); a resposta vale só para ele, não para a tela.")
        alvo_regiao = _caixa_do_alvo(doc, next(iter(memoria.conjuntos.values())))
        regiao = alvo_regiao or regiao
    elif ind is not None and regiao is not None:
        sec.append(_dados("## Marcações\nNenhuma marcação; o pedido vale para a região visível na tela.\n" + _regiao_do_indice(ind, doc, regiao)))
    else:
        sec.append("## Marcações\nNenhuma marcação; o pedido vale para a região visível na tela.")

    if ind is not None:  # entorno do alvo (geometria só no plano) + mapa do projeto, pedido espacial ou que cita zona do mapa
        alvo = {p.sid: list(p.handles) for p in (preselecoes or []) if p.sid}
        nome_alvo, hs_alvo = next(iter(alvo.items()), ("", []))
        if not hs_alvo and memoria is not None and memoria.conjuntos:
            nome_alvo, hs_alvo = next(iter(memoria.conjuntos.items()))
        mapa = _mapa_do_projeto(projeto.id)
        alvo_mapa: Any = pedido.marcacoes or None
        if alvo_mapa is None and hs_alvo:
            cxa = _caixa_do_alvo(doc, hs_alvo, 0.0)
            alvo_mapa = [cxa.x0, cxa.y0, cxa.x1, cxa.y1] if cxa else None
        entorno = secao_entorno(nucleo, projeto, pedido, hs_alvo if modo_plano else [], nome_alvo, mapa, alvo_mapa, doc, ind)
        if entorno:
            sec.append(_dados("## Entorno da marcação\n" + entorno))

    if ind is not None and pedido.marcacoes and _CRIAR.search(pedido.texto or ""):
        viz = _vizinhanca_para_criar(doc, pedido.marcacoes, regiao, preselecoes, _bloco_do_pedido(pedido.texto, ind), modo_plano)
        if viz:
            sec.append(_dados(viz))

    imagem: bytes | None = None
    camadas_regiao: Counter[str] = Counter()
    blocos_regiao: Counter[str] = Counter()
    if regiao is not None:
        aviso_tela = f" A tela do engenheiro mostrava {cx(pedido.regiao)}." if pedido.regiao and pedido.marcacoes else ""
        sec.append(
            f"## Região de trabalho\n{cx(regiao)}. A imagem anexa mostra essa região "
            f"(x para a direita, y para cima) com as marcações desenhadas.{aviso_tela}"
        )
        quer_imagem = (
            com_imagem
            if com_imagem is not None
            else precisa_imagem_inicial(pedido.texto, pedido.marcacoes, preselecoes, proposta_ajustada is not None)
        )
        if quer_imagem:
            try:
                imagem = nucleo.renderizar(
                    projeto.id,
                    regiao,
                    largura=LARGURA_IMAGEM,
                    proposta=proposta_ajustada,
                    marcacoes=pedido.marcacoes,
                    versao=pedido.versao_base,
                )
            except Exception as e:  # noqa: BLE001 - sem imagem a IA ainda tem os dados
                log.exception("falha ao renderizar a região do pedido")
                sec.append(f"(A imagem da região falhou: {type(e).__name__}. Use ver_regiao.)")
        else:
            sec[-1] = sec[-1].replace(
                "A imagem anexa mostra essa região (x para a direita, y para cima) com as marcações desenhadas.",
                "Sem imagem anexa (pedido não espacial, com a área já selecionada)."
                if modo_plano
                else "Sem imagem anexa (pedido não espacial, com a área já selecionada; use ver_regiao se precisar).",
            )

        if ind is None:
            secao, camadas_regiao, blocos_regiao = _secao_entidades_legado(doc, regiao)
            sec.append(_dados(secao))
    if ind is None:
        sec += [_dados(x) for x in _secoes_camadas_blocos(doc, camadas_regiao, blocos_regiao)]

    conversa: list[str] = []
    if memoria is None or not memoria.tem_historico:  # reserva: projeto sem sessão ainda
        try:
            conversa = _descrever_conversa(nucleo.ler_conversa(projeto.id), pedido.id)
        except Exception:  # noqa: BLE001
            log.exception("falha ao ler a conversa")
    if conversa:
        sec.append("## Conversa recente (mais antiga primeiro)\n" + "\n".join(conversa))

    if proposta_ajustada is not None:
        sec.append(
            f"## Proposta a ajustar ({proposta_ajustada.id}, status {proposta_ajustada.status})\n"
            f"Descrição: {proposta_ajustada.descricao or '(sem descrição)'}\n"
            "Operações (já copiadas para o seu rascunho; ajuste conforme o pedido, use "
            "desfazer_operacao para tirar as últimas):\n" + descrever_operacoes(proposta_ajustada)
        )

    if modo_plano:
        sec.append("Responda com UM programa curto (bloco ```python) ou, se faltar informação, só com a pergunta.")
    else:
        sec.append(
            "Resolva com o mínimo de chamadas: se as seleções prontas e as informações acima bastam, edite direto. "
            "Se o pedido estiver ambíguo, pergunte sem editar."
            + (" Entidades da região: consultar_regiao, buscar ou objetos_na_area." if ind is not None else "")
        )
    selecoes = {p.sid: list(p.handles) for p in (preselecoes or []) if p.sid}
    anteriores = {k: list(v) for k, v in (memoria.conjuntos if memoria is not None else {}).items()}
    selecoes.update(anteriores)
    texto = "\n\n".join(sec)
    if modo_plano:  # o texto do índice cita ferramentas do modo agente: no plano elas viram a API cad
        texto = texto.replace("consultar_regiao", "cad.regiao").replace("objetos_na_area com uma área menor", "cad.regiao com uma área menor")
    return ContextoInicial(texto=texto, imagem_png=imagem, regiao=regiao, selecoes=selecoes, selecoes_anteriores=anteriores)
