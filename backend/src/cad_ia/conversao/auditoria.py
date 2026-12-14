"""Auditoria de fidelidade: tira um retrato (ResumoDesenho) de cada desenho e compara os dois.

O que entra no retrato: contagem por tipo de entidade no model space, camadas (com quantas
entidades cada uma tem), inserções por bloco, valores de atributos, conteúdo de textos
(multiconjunto), extensão do model space, layouts de papel, estilos de texto/fontes, unidades e
blocos definidos. DWG é lido convertendo para DXF por uma rota (ver `leitor_referencia`).
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import tempfile
from collections import Counter, OrderedDict
from pathlib import Path

import ezdxf
from ezdxf import bbox, recover
from ezdxf.document import Drawing
from ezdxf.math import Vec2

from cad_ia.conversao.modelos import Diferenca, RelatorioFidelidade, ResumoDesenho, ROTULO_VEREDITO
from cad_ia.conversao.rotas import ROTAS, ErroConversao

log = logging.getLogger(__name__)

# Tipos cuja perda estraga uma planta elétrica (qualquer perda = grave).
ESSENCIAIS = {
    "LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "INSERT", "TEXT",
    "MTEXT", "DIMENSION", "HATCH", "LEADER", "MLEADER", "MULTILEADER", "SOLID", "POINT",
}
# Tipos equivalentes: trocar um pelo outro não é perda (vira só "info").
FAMILIAS = {"POLYLINE": "LWPOLYLINE", "MULTILEADER": "MLEADER"}
TOLERANCIA_EXTENSAO = 0.02  # fração da diagonal
MAX_EXEMPLOS = 8


# ----------------------------------------------------------------- leitura


def abrir_dxf(caminho: Path) -> tuple[Drawing, list[str], bool]:
    """Abre um DXF com o ezdxf. Se a leitura normal falhar, usa recover + audit.

    Retorna (documento, avisos, recuperado)."""
    avisos: list[str] = []
    try:
        doc = ezdxf.readfile(caminho)
        return doc, avisos, False
    except ezdxf.DXFStructureError as e:
        avisos.append(f"ezdxf não abriu direto ({e}); usado o modo de recuperação")
    except UnicodeDecodeError as e:
        avisos.append(f"codificação inválida ({e}); usado o modo de recuperação")
    try:
        doc, auditor = recover.readfile(caminho)
    except (ezdxf.DXFStructureError, ValueError, UnicodeDecodeError) as e:
        raise ErroConversao(f"DXF ilegível, nem o modo de recuperação do ezdxf abriu: {e}") from e
    if auditor.has_errors or auditor.has_fixes:
        avisos.append(
            f"recuperação do ezdxf: {len(auditor.errors)} erro(s), {len(auditor.fixes)} correção(ões)"
        )
        for err in auditor.errors[:5]:
            avisos.append(f"  erro: {err.message}")
    return doc, avisos, True


def auditar_documento(doc: Drawing) -> list[str]:
    """Roda o audit do ezdxf (corrige o que der) e devolve avisos legíveis."""
    auditor = doc.audit()
    avisos = []
    if auditor.has_errors:
        avisos.append(f"audit do ezdxf: {len(auditor.errors)} erro(s) não corrigidos")
        avisos += [f"  erro: {e.message}" for e in auditor.errors[:5]]
    if auditor.has_fixes:
        avisos.append(f"audit do ezdxf: {len(auditor.fixes)} correção(ões) aplicada(s)")
    return avisos


def _nome_bloco(nome: str) -> str:
    nome = nome.upper()
    m = re.match(r"^\*([A-Z])\d+$", nome)
    return f"*{m.group(1)}" if m else nome  # anônimos (*U12, *D3...) mudam de número na conversão


def _nome_camada(nome: str) -> str:
    return nome.upper().lstrip("*")  # *ADSK_SYSTEM_LIGHTS vira ADSK_SYSTEM_LIGHTS em alguns conversores


_UNICODE_ESC = re.compile(r"\\+[Uu]\+([0-9A-Fa-f]{4})")


def _limpa(texto: str) -> str:
    # Leitores diferentes devolvem o mesmo caractere como "ã" ou como o escape DXF "\U+00E3":
    # normaliza antes de comparar para não acusar perda falsa.
    texto = _UNICODE_ESC.sub(lambda m: chr(int(m.group(1), 16)), texto)
    return " ".join(texto.split())


def _fonte(estilo) -> str:
    fonte = (estilo.dxf.get("font") or "").strip()
    if not fonte and estilo.has_extended_font_data:
        familia = estilo.get_extended_font_data()[0]
        if familia:
            fonte = familia
    return Path(fonte.replace("\\", "/")).name.lower() if fonte else ""


def _extensao(doc: Drawing) -> tuple[float, float, float, float] | None:
    """Extensão do model space. Textos ficam de fora quando há outra geometria (a medida deles
    depende da fonte e de como cada conversor grava o MTEXT). A caixa de cada definição de
    bloco é calculada uma vez e transformada por inserção (rápido com blocos pesados)."""
    msp = doc.modelspace()
    caixas_bloco: dict[str, bbox.BoundingBox] = {}
    total = bbox.BoundingBox()
    pontos: list = []  # caminho rápido para os tipos simples (a maioria numa planta)
    textos, soltas = [], []
    try:
        for e in msp:
            t = e.dxftype()
            d = e.dxf
            if t == "LINE":
                pontos += (d.start, d.end)
            elif t == "LWPOLYLINE" and not e.has_arc:
                pontos += e.get_points("xy")
            elif t in ("CIRCLE", "ARC"):  # arco: caixa do círculo (igual dos dois lados da comparação)
                c, r = d.center, d.radius
                pontos += ((c.x - r, c.y - r), (c.x + r, c.y + r))
            elif t == "POINT":
                pontos.append(d.location)
            elif t in ("TEXT", "MTEXT"):
                textos.append(e)
            elif t == "INSERT":
                nome = d.name
                if nome not in caixas_bloco:
                    blk = doc.blocks.get(nome)
                    caixas_bloco[nome] = bbox.extents(blk, fast=True) if blk is not None else bbox.BoundingBox()
                cb = caixas_bloco[nome]
                if cb.has_data:
                    total.extend(e.matrix44().transform_vertices(cb.rect_vertices()))
            else:
                soltas.append(e)
        if pontos:
            total.extend(Vec2.list(pontos))
        total.extend(bbox.extents(soltas, fast=True))
        so_textos = bbox.extents(textos, fast=True) if not total.has_data else bbox.BoundingBox()
    except Exception as ex:  # noqa: BLE001 - extensão é informativa
        log.warning("extensão não calculada: %s", ex)
        return None
    caixa = total if total.has_data else so_textos
    if not caixa.has_data:
        return None
    return (caixa.extmin.x, caixa.extmin.y, caixa.extmax.x, caixa.extmax.y)


def _r(v: float) -> str:
    v = round(float(v), 4) + 0.0  # + 0.0 tira o -0.0
    return f"{v:.4f}"


def _p(v) -> str:
    return f"{_r(v[0])},{_r(v[1])}"


def _ang(a: float) -> str:
    return _r(float(a) % 360.0)


def _assinatura(e) -> str:
    """Resumo da geometria e das propriedades principais de uma entidade (arredondado a 1e-4)."""
    t = e.dxftype()
    d = e.dxf
    partes = [FAMILIAS.get(t, t), _nome_camada(d.get("layer", "0"))]
    try:
        if t == "LINE":
            partes += [_p(d.start), _p(d.end)]
        elif t == "LWPOLYLINE":
            partes += [f"{_p((x, y))}:{_r(b)}" for x, y, b in e.get_points("xyb")]
            partes.append(str(bool(e.closed)))
        elif t == "POLYLINE":
            if e.is_2d_polyline:
                partes += [f"{_p(v.dxf.location)}:{_r(v.dxf.get('bulge', 0.0))}" for v in e.vertices]
                partes.append(str(bool(e.is_closed)))
            else:
                partes.append(f"v{len(e.vertices)}")
        elif t == "CIRCLE":
            partes += [_p(d.center), _r(d.radius)]
        elif t == "ARC":
            partes += [_p(d.center), _r(d.radius), _ang(d.start_angle), _ang(d.end_angle)]
        elif t == "ELLIPSE":
            partes += [_p(d.center), _p(d.major_axis), _r(d.ratio)]
        elif t == "TEXT":
            alinhado = d.get("halign", 0) or d.get("valign", 0)
            ponto = d.get("align_point", d.insert) if alinhado else d.insert
            partes += [_p(ponto), _r(d.height), _ang(d.get("rotation", 0)), _limpa(d.text)]
        elif t == "MTEXT":
            partes += [_p(d.insert), _r(d.get("char_height", 0)), _limpa(e.plain_text())]
        elif t == "INSERT":
            partes += [_nome_bloco(d.name), _p(d.insert), _r(d.get("xscale", 1)),
                       _r(d.get("yscale", 1)), _ang(d.get("rotation", 0))]
        elif t == "HATCH":
            partes += [d.get("pattern_name", "").upper(), str(d.get("solid_fill", 0)), str(len(e.paths))]
        elif t == "DIMENSION":
            partes += [_p(d.get("defpoint", (0, 0))), d.get("text", "")]
        elif t == "POINT":
            partes += [_p(d.location)]
        elif t in ("SOLID", "TRACE", "3DFACE"):
            partes += [_p(d.get(f"vtx{i}", (0, 0))) for i in range(4)]
    except Exception:  # noqa: BLE001 - entidade malformada: fica só tipo e camada
        partes.append("?")
    h = hashlib.blake2b("|".join(partes).encode("utf-8", "replace"), digest_size=8).hexdigest()
    return f"{partes[0]}:{h}"


def resumir_documento(doc: Drawing, arquivo: str, lido_por: str = "ezdxf") -> ResumoDesenho:
    msp = doc.modelspace()
    tipos: Counter[str] = Counter()
    por_camada: Counter[str] = Counter()
    insercoes: Counter[str] = Counter()
    atributos: Counter[str] = Counter()
    textos: Counter[str] = Counter()
    geometria: Counter[str] = Counter()
    xdata: Counter[str] = Counter()

    def textos_e_atributos(e) -> None:
        t = e.dxftype()
        if t == "TEXT":
            textos[_limpa(e.dxf.text)] += 1
        elif t == "MTEXT":
            textos[_limpa(e.plain_text())] += 1
        elif t == "INSERT":
            nome = _nome_bloco(e.dxf.name)
            for a in e.attribs:
                atributos[f"{nome}|{a.dxf.tag.upper()}={_limpa(a.dxf.text)}"] += 1

    for e in msp:
        t = e.dxftype()
        tipos[t] += 1
        geometria[_assinatura(e)] += 1
        if e.xdata is not None:
            for appid in e.xdata.data:
                xdata[appid.upper()] += 1
        por_camada[_nome_camada(e.dxf.get("layer", "0"))] += 1
        if t == "INSERT":
            insercoes[_nome_bloco(e.dxf.name)] += 1
        textos_e_atributos(e)

    layouts: dict[str, int] = {}
    for layout in doc.layouts:
        if layout.is_modelspace:
            continue
        n = 0
        for e in layout:
            n += 1
            textos_e_atributos(e)
        layouts[layout.name] = n

    camadas = {_nome_camada(c.dxf.name): 0 for c in doc.layers}
    camadas.update(por_camada)

    blocos = sorted(
        b.name.upper()
        for b in doc.blocks
        if not b.name.startswith("*") and not b.is_any_layout
    )
    estilos = {s.dxf.name.upper(): _fonte(s) for s in doc.styles}

    extensao = _extensao(doc)

    unidades = doc.header.get("$INSUNITS")
    return ResumoDesenho(
        arquivo=arquivo,
        lido_por=lido_por,
        versao_dxf=doc.dxfversion,
        unidades=int(unidades) if unidades is not None else None,
        total_entidades=sum(tipos.values()),
        tipos=dict(sorted(tipos.items())),
        camadas=dict(sorted(camadas.items())),
        insercoes=dict(sorted(insercoes.items())),
        blocos_definidos=blocos,
        atributos=dict(atributos),
        textos=dict(textos),
        extensao=extensao,
        layouts=layouts,
        estilos_texto=dict(sorted(estilos.items())),
        geometria=dict(geometria),
        xdata=dict(sorted(xdata.items())),
    )


def leitor_referencia(evitar: str | None = None) -> str:
    """Rota usada para LER um DWG na auditoria. Prefere uma rota diferente da que se quer
    avaliar (leitura independente); na falta, usa a mesma."""
    ordem = ["oda", "libredwg", "cadcraft"]
    disponiveis = [n for n in ordem if ROTAS[n].disponivel()]
    if not disponiveis:
        raise ErroConversao("nenhuma rota DWG disponível para ler o arquivo na auditoria")
    for n in disponiveis:
        if n != evitar:
            return n
    return disponiveis[0]


_CACHE: OrderedDict[tuple, ResumoDesenho] = OrderedDict()
_CACHE_MAX = 8


def _chave_cache(caminho: Path, leitor: str | None) -> tuple | None:
    try:
        st = caminho.stat()
    except OSError:
        return None
    return (str(caminho.resolve()), st.st_mtime_ns, st.st_size, leitor)


def resumir(caminho: Path, leitor: str | None = None, doc: Drawing | None = None) -> ResumoDesenho:
    """Retrato de um DXF ou DWG. DWG é convertido para DXF temporário pela rota `leitor`.

    Guarda os últimos retratos em memória (chave: caminho, mtime e tamanho), porque ler um DXF
    grande no ezdxf leva segundos. `doc`: documento já aberto do mesmo DXF (evita reler)."""
    caminho = Path(caminho)
    chave = _chave_cache(caminho, leitor if caminho.suffix.lower() == ".dwg" else None)
    if chave is not None and chave in _CACHE:
        _CACHE.move_to_end(chave)
        return _CACHE[chave].model_copy(deep=True)
    r = _resumir_sem_cache(caminho, leitor, doc)
    if chave is not None:
        _CACHE[chave] = r.model_copy(deep=True)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return r


def _resumir_sem_cache(caminho: Path, leitor: str | None, doc: Drawing | None) -> ResumoDesenho:
    if caminho.suffix.lower() == ".dwg":
        leitor = leitor or leitor_referencia()
        with tempfile.TemporaryDirectory(prefix="cadia-aud-") as tmp:
            dxf = Path(tmp) / "lido.dxf"
            avisos_conv = ROTAS[leitor].dwg_para_dxf(caminho, dxf)
            doc, avisos, _ = abrir_dxf(dxf)
            r = resumir_documento(doc, str(caminho), f"ezdxf via {leitor}")
            r.avisos = avisos_conv + avisos
            return r
    if doc is not None:
        return resumir_documento(doc, str(caminho))
    doc, avisos, _ = abrir_dxf(caminho)
    r = resumir_documento(doc, str(caminho))
    r.avisos = avisos
    return r


# ----------------------------------------------------------------- comparação


def _exemplos(itens: list[str]) -> str:
    mostrar = [repr(i) if len(i) <= 60 else repr(i[:57] + "...") for i in itens[:MAX_EXEMPLOS]]
    resto = len(itens) - len(mostrar)
    return ", ".join(mostrar) + (f" (+{resto})" if resto > 0 else "")


def _perdas_multiconjunto(a: dict[str, int], b: dict[str, int]) -> tuple[int, list[str]]:
    faltando = Counter(a) - Counter(b)
    return sum(faltando.values()), sorted(faltando)


def comparar(a: ResumoDesenho, b: ResumoDesenho) -> RelatorioFidelidade:
    """Compara o desenho `a` (antes/referência) com `b` (depois/convertido)."""
    dif: list[Diferenca] = []
    total_a = max(a.total_entidades, 1)

    # unidades
    if (a.unidades or 0) != (b.unidades or 0):  # ausente = 0 (sem unidade)
        dif.append(Diferenca(categoria="unidades", item="$INSUNITS", antes=a.unidades,
                             depois=b.unidades, gravidade="grave",
                             detalhe="a unidade do desenho mudou; medidas podem sair erradas"))

    # entidades por tipo, agrupando famílias equivalentes
    fam_a: Counter[str] = Counter()
    fam_b: Counter[str] = Counter()
    for t, n in a.tipos.items():
        fam_a[FAMILIAS.get(t, t)] += n
    for t, n in b.tipos.items():
        fam_b[FAMILIAS.get(t, t)] += n
    for fam in sorted(set(fam_a) | set(fam_b)):
        na, nb = fam_a[fam], fam_b[fam]
        if nb < na:
            perdidos = na - nb
            grave = fam in ESSENCIAIS or perdidos / total_a > 0.01
            dif.append(Diferenca(categoria="entidades", item=fam, antes=na, depois=nb,
                                 gravidade="grave" if grave else "perda",
                                 detalhe=f"{perdidos} entidade(s) {fam} sumiram"))
        elif nb > na:
            dif.append(Diferenca(categoria="entidades", item=fam, antes=na, depois=nb,
                                 gravidade="info", detalhe=f"{nb - na} a mais"))
    trocas = [
        t for t in set(a.tipos) | set(b.tipos)
        if t in FAMILIAS and a.tipos.get(t, 0) != b.tipos.get(t, 0)
    ]
    for t in sorted(trocas):
        dif.append(Diferenca(categoria="entidades", item=t, antes=a.tipos.get(t, 0),
                             depois=b.tipos.get(t, 0), gravidade="info",
                             detalhe=f"convertido de/para {FAMILIAS[t]} (equivalente)"))

    # geometria: entidades que existem nos dois lados mas mudaram (posição, camada, texto...)
    if a.geometria and b.geometria:
        faltando = Counter(a.geometria) - Counter(b.geometria)
        por_fam: Counter[str] = Counter()
        for chave, n in faltando.items():
            por_fam[chave.split(":", 1)[0]] += n
        for fam in list(por_fam):
            sumidas = max(fam_a[fam] - fam_b[fam], 0)  # já contadas como perda de entidade
            por_fam[fam] -= sumidas
        alteradas = {f: n for f, n in por_fam.items() if n > 0}
        if alteradas:
            n = sum(alteradas.values())
            dif.append(Diferenca(
                categoria="geometria", item="entidades alteradas", antes=a.total_entidades, depois=n,
                gravidade="grave" if n / total_a > 0.01 else "perda",
                detalhe=f"{n} entidade(s) com geometria, camada ou texto diferente: "
                + ", ".join(f"{f} {k}" for f, k in sorted(alteradas.items(), key=lambda x: -x[1])),
            ))

    # camadas
    for nome in sorted(set(a.camadas) - set(b.camadas)):
        n = a.camadas[nome]
        dif.append(Diferenca(categoria="camadas", item=nome, antes=n, depois=None,
                             gravidade="grave" if n else "perda",
                             detalhe="camada sumiu" + (f" com {n} entidade(s)" if n else " (vazia)")))
    for nome in sorted(set(a.camadas) & set(b.camadas)):
        na, nb = a.camadas[nome], b.camadas[nome]
        if nb < na:
            dif.append(Diferenca(categoria="camadas", item=nome, antes=na, depois=nb,
                                 gravidade="grave", detalhe=f"{na - nb} entidade(s) a menos na camada"))
    novas = sorted(set(b.camadas) - set(a.camadas))
    if novas:
        dif.append(Diferenca(categoria="camadas", item="novas", depois=len(novas), gravidade="info",
                             detalhe=_exemplos(novas)))

    # inserções por bloco
    for nome in sorted(set(a.insercoes) | set(b.insercoes)):
        na, nb = a.insercoes.get(nome, 0), b.insercoes.get(nome, 0)
        if nb < na:
            dif.append(Diferenca(categoria="blocos", item=nome, antes=na, depois=nb,
                                 gravidade="grave", detalhe=f"{na - nb} inserção(ões) a menos"))
    faltam_def = sorted(set(a.blocos_definidos) - set(b.blocos_definidos))
    if faltam_def:
        dif.append(Diferenca(categoria="blocos", item="definições", antes=len(a.blocos_definidos),
                             depois=len(b.blocos_definidos), gravidade="perda",
                             detalhe="definições sumiram: " + _exemplos(faltam_def)))

    # atributos e textos (multiconjunto)
    n, itens = _perdas_multiconjunto(a.atributos, b.atributos)
    if n:
        dif.append(Diferenca(categoria="atributos", item="valores", antes=sum(a.atributos.values()),
                             depois=sum(b.atributos.values()), gravidade="grave",
                             detalhe=f"{n} valor(es) de atributo sumiram ou mudaram: {_exemplos(itens)}"))
    n, itens = _perdas_multiconjunto(a.textos, b.textos)
    if n:
        dif.append(Diferenca(categoria="textos", item="conteúdo", antes=sum(a.textos.values()),
                             depois=sum(b.textos.values()), gravidade="grave",
                             detalhe=f"{n} texto(s) sumiram ou mudaram: {_exemplos(itens)}"))

    # extensão
    if a.extensao and b.extensao:
        ax0, ay0, ax1, ay1 = a.extensao
        diag = max(((ax1 - ax0) ** 2 + (ay1 - ay0) ** 2) ** 0.5, 1e-9)
        desvio = max(abs(p - q) for p, q in zip(a.extensao, b.extensao)) / diag
        so_textos = set(a.tipos) <= {"TEXT", "MTEXT"}  # medida de texto depende da fonte
        if desvio > TOLERANCIA_EXTENSAO:
            dif.append(Diferenca(categoria="extensao", item="model space",
                                 antes=_fmt_caixa(a.extensao), depois=_fmt_caixa(b.extensao),
                                 gravidade="info" if so_textos else ("grave" if desvio > 0.10 else "perda"),
                                 detalhe=f"extensão mudou {desvio:.1%} da diagonal"))
    elif a.extensao and not b.extensao:
        dif.append(Diferenca(categoria="extensao", item="model space", antes=_fmt_caixa(a.extensao),
                             gravidade="grave", detalhe="desenho convertido ficou vazio"))

    # layouts
    lay_a = {k.upper(): v for k, v in a.layouts.items()}
    lay_b = {k.upper(): v for k, v in b.layouts.items()}
    for nome in sorted(lay_a):
        if nome not in lay_b:
            dif.append(Diferenca(categoria="layouts", item=nome, antes=lay_a[nome],
                                 gravidade="perda" if lay_a[nome] == 0 else "grave",
                                 detalhe="layout sumiu"))
        elif lay_b[nome] < lay_a[nome]:
            dif.append(Diferenca(categoria="layouts", item=nome, antes=lay_a[nome],
                                 depois=lay_b[nome], gravidade="perda",
                                 detalhe=f"{lay_a[nome] - lay_b[nome]} entidade(s) a menos no layout"))

    # dados estendidos (XDATA) de aplicações
    for app in sorted(a.xdata):
        na, nb = a.xdata[app], b.xdata.get(app, 0)
        if nb < na:
            # XDATA interno do AutoCAD (ACAD, ACAD_MLEADERVER, ACDBATTR...) é regenerado pelo próprio CAD;
            # ACADANNOTATIVE não: sem ele textos/cotas anotativos perdem a escala.
            interno = app.startswith(("ACAD", "ACDB")) and app != "ACADANNOTATIVE"
            dif.append(Diferenca(categoria="xdata", item=app, antes=na, depois=nb,
                                 gravidade="info" if interno else "perda",
                                 detalhe=f"{na - nb} entidade(s) perderam dados estendidos (XDATA) de {app}"))

    # estilos de texto e fontes
    for nome, fonte in a.estilos_texto.items():
        if nome not in b.estilos_texto:
            dif.append(Diferenca(categoria="estilos", item=nome, antes=fonte, gravidade="perda",
                                 detalhe="estilo de texto sumiu"))
        elif _base_fonte(fonte) != _base_fonte(b.estilos_texto[nome]):
            dif.append(Diferenca(categoria="estilos", item=nome, antes=fonte,
                                 depois=b.estilos_texto[nome], gravidade="perda",
                                 detalhe="fonte do estilo mudou"))

    if any(d.gravidade == "grave" for d in dif):
        veredito = "perdas_graves"
    elif any(d.gravidade == "perda" for d in dif):
        veredito = "perdas"
    else:
        veredito = "ok"
    rel = RelatorioFidelidade(a=a, b=b, veredito=veredito, diferencas=dif)
    rel.resumo = _resumo(rel)
    return rel


def _base_fonte(f: str) -> str:
    f = f.lower()
    return f.rsplit(".", 1)[0] if f.endswith((".shx", ".ttf", ".ttc", ".otf")) else f


def _fmt_caixa(c) -> str:
    return "({:.3f}, {:.3f})–({:.3f}, {:.3f})".format(*c)


def _resumo(rel: RelatorioFidelidade) -> str:
    a, b = rel.a, rel.b
    base = f"{a.total_entidades} → {b.total_entidades} entidades no model space"
    if rel.veredito == "ok":
        return f"Sem perdas ({base})."
    graves = [d for d in rel.diferencas if d.gravidade == "grave"]
    perdas = [d for d in rel.diferencas if d.gravidade == "perda"]
    partes = []
    if graves:
        partes.append(f"{len(graves)} perda(s) grave(s): " + "; ".join(
            f"{d.categoria} {d.item}" for d in graves[:4]) + ("…" if len(graves) > 4 else ""))
    if perdas:
        partes.append(f"{len(perdas)} perda(s) leve(s)")
    return f"{ROTULO_VEREDITO[rel.veredito].capitalize()} ({base}). " + ". ".join(partes) + "."


def relatorio_markdown(rel: RelatorioFidelidade, limite: int = 40) -> str:
    linhas = [
        f"**Veredito: {ROTULO_VEREDITO[rel.veredito]}**. {rel.resumo}",
        "",
        f"- A: `{Path(rel.a.arquivo).name}` (lido por {rel.a.lido_por}, {rel.a.versao_dxf})",
        f"- B: `{Path(rel.b.arquivo).name}` (lido por {rel.b.lido_por}, {rel.b.versao_dxf})",
    ]
    relevantes = sorted(rel.diferencas, key=lambda d: {"grave": 0, "perda": 1, "info": 2}[d.gravidade])
    if relevantes:
        linhas += ["", "| gravidade | categoria | item | antes | depois | detalhe |", "|---|---|---|---|---|---|"]
        for d in relevantes[:limite]:
            det = d.detalhe.replace("|", "\\|")
            item = str(d.item).replace("|", "\\|")
            linhas.append(
                f"| {d.gravidade} | {d.categoria} | {item} | {_cel(d.antes)} | {_cel(d.depois)} | {det} |"
            )
        if len(relevantes) > limite:
            linhas.append(f"\n… mais {len(relevantes) - limite} diferença(s).")
    avisos = rel.a.avisos + rel.b.avisos
    if avisos:
        linhas += ["", "Avisos de leitura:"] + [f"- {x}" for x in avisos[:10]]
    return "\n".join(linhas)


def _cel(v) -> str:
    return "" if v is None else str(v).replace("|", "\\|")


def auditar(a: Path, b: Path, leitor: str | None = None) -> RelatorioFidelidade:
    """Compara dois desenhos (DXF ou DWG). `leitor`: rota para ler DWG (padrão: referência)."""
    return comparar(resumir(Path(a), leitor), resumir(Path(b), leitor))
