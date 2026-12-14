"""Modelos do programa: itens da biblioteca padrão vistos como ModeloSimbolo/ModeloPercurso de um desenho.

Nada daqui é gravado em modelos.json (só a escolha de ativos e o fator de escala por projeto).
Escala: tamanho no desenho = tamanho nominal (mm de papel) x fator (unidades do desenho por mm de papel).
O fator vem, em ordem: do ajuste do usuário no projeto, dos símbolos dos modelos do projeto do mesmo tipo
(mediana de tamanho existente / tamanho nominal), do texto típico do desenho (texto = 2,5 mm de papel).
Larguras de percurso (eletrocalha 100 mm...) são medidas reais, convertidas pela unidade do desenho.
"""

from __future__ import annotations

import statistics
from collections import Counter

from cad_ia.modelos import OpImportarBiblioteca
from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto import sugestao as S
from cad_ia.modelos_projeto.esquema import (
    Anotacao,
    ArquivoModelos,
    AtributoModelo,
    LinhaPerfil,
    Modelo,
    ModeloPercurso,
    ModeloSimbolo,
)

TEXTO_PAPEL_MM = 2.5  # altura de texto usual em papel, para estimar o fator
_MM_POR_UNIDADE = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "dm": 100.0, "in": 25.4, "ft": 304.8}


def unidade_mm(doc) -> tuple[float, str | None]:
    """(unidades do desenho por mm real, aviso). Unidade não declarada: chuta pelo tamanho da planta."""
    u = doc.unidades()
    if u in _MM_POR_UNIDADE:
        return 1.0 / _MM_POR_UNIDADE[u], None
    ext = doc.extensao()
    tam = max(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 0.0
    if tam > 5000:
        un, mm = "mm", 1.0
    elif tam > 300:
        un, mm = "cm", 10.0
    else:
        un, mm = "m", 1000.0
    return 1.0 / mm, f"o desenho não declara a unidade; assumi {un} pelo tamanho da planta (confira as larguras)"


def estimar_fator(doc, simbolos: list[ModeloSimbolo]) -> tuple[float, str]:
    """(fator, fonte) sem ajuste do usuário."""
    razoes = []
    for m in simbolos:
        it = next((i for i in B.itens() if i["classe"] == "simbolo" and i["tipo"] == m.tipo), None)
        cx = doc._calc.caixa_bloco(m.bloco) if it and doc.bloco_existe(m.bloco) else None
        if not cx:
            continue
        dim = max(cx[2] - cx[0], cx[3] - cx[1]) * max(abs(m.escala[0]), abs(m.escala[1]))
        nom = max(it["caixa"][2] - it["caixa"][0], it["caixa"][3] - it["caixa"][1]) * it["tamanho_mm"]
        if dim > 0 and nom > 0:
            razoes.append(dim / nom)
    if razoes:
        return statistics.median(razoes), "modelos do projeto"
    h = doc.altura_texto_tipica()
    if h and h > 0:
        return h / TEXTO_PAPEL_MM, "texto típico do desenho"
    return 1.0, "padrão (1 unidade por mm de papel)"


def fator_info(doc, arquivo: ArquivoModelos) -> dict:
    est, fonte = estimar_fator(doc, arquivo.simbolos)
    usado = arquivo.fator_programa if arquivo.fator_programa and arquivo.fator_programa > 0 else est
    return {"estimado": round(est, 6), "fonte": fonte, "ajustado": arquivo.fator_programa, "usado": usado,
            "unidade": doc.unidades()}


def _camada_do_tipo(arquivo: ArquivoModelos, tipo: str, padrao: str) -> str:
    do_tipo = [m for m in arquivo.simbolos if m.tipo == tipo]
    ativo = next((m for m in do_tipo if arquivo.ativos.get(tipo) == m.id), None) or (do_tipo[0] if do_tipo else None)
    return ativo.camada if ativo else padrao


def construir(doc, arquivo: ArquivoModelos) -> tuple[list[Modelo], dict]:
    """Todos os itens da biblioteca como modelos do desenho `doc`. Devolve (modelos, info do fator)."""
    info = fator_info(doc, arquivo)
    fator = info["usado"]
    mm, aviso_un = unidade_mm(doc)
    info["aviso_unidade"] = aviso_un
    usos = Counter(e.dxf.get("name", "").casefold() for e in doc.entidades_msp.values() if e.dxftype() == "INSERT")
    saida: list[Modelo] = []
    for it in B.itens():
        mid = B.PREFIXO_ID + it["id"]
        base = dict(id=mid, tipo=it["tipo"], nome=it["nome"], descricao=it["descricao"], origem="confirmado",
                    origem_modelo="programa", biblioteca_id=mid, miniatura=f"/api/biblioteca/{it['id']}/miniatura.svg")
        if it["classe"] == "simbolo":
            s = it["tamanho_mm"] * fator
            m = ModeloSimbolo(
                bloco=it["bloco"], camada=_camada_do_tipo(arquivo, it["tipo"], it["camada"]), escala=(s, s, s),
                altura_texto=0.3 * s,
                atributos={a["tag"]: AtributoModelo(exemplo=a["padrao"], formato=a["formato"],
                                                    unidade=a.get("unidade"), constante=a["constante"],
                                                    comum=a["padrao"] if a["constante"] else None)
                           for a in it["atributos"]},
                ocorrencias=usos.get(it["bloco"].casefold(), 0),
                no_desenho=doc.bloco_existe(it["bloco"]) is not None,
                categoria=it["tipo"], caixa_origem=None, **base)
            if not m.no_desenho:
                m.avisos.append("o bloco será trazido da biblioteca do programa na primeira inserção")
        else:
            perfil = [LinhaPerfil(fator=p["fator"], camada=p["camada"], tipo_linha=p["tipo_linha"],
                                  tipo_linha_da_camada=False, cor=p["cor"]) for p in it["perfil"]]
            an = it.get("anotacao")
            m = ModeloPercurso(
                perfil=perfil, largura=it["largura_mm"] * mm,
                variantes={k: v * mm for k, v in it["variantes_mm"].items()}, tampa=it["tampa"], cantos=it["cantos"],
                anotacao=Anotacao(formato=an["formato"], exemplo=an["exemplo"], camada=perfil[0].camada,
                                  posicao=an["posicao"]) if an else None,
                **base)
            m.no_desenho = all(p.camada.casefold() in doc.nomes_camadas() for p in perfil)
            m.ocorrencias = len(S.ocorrencias_percurso(doc, m))
            if aviso_un and it["largura_mm"]:
                m.avisos.append(aviso_un)
        saida.append(m)
    return saida, info


def op_importar(doc, modelos: list[Modelo], fator: float) -> OpImportarBiblioteca | None:
    """Operação que traz o que falta dos modelos do programa (bloco, tipo de linha, camada); None se nada falta."""
    ids: list[str] = []
    camadas: dict[str, int] = {}
    existentes = doc.nomes_camadas()
    tls = {lt.dxf.name.casefold() for lt in doc.doc.linetypes}
    for m in modelos:
        if m.origem_modelo != "programa" or not m.biblioteca_id:
            continue
        it = B.item(m.biblioteca_id)
        falta = False
        if isinstance(m, ModeloSimbolo):
            falta = doc.bloco_existe(m.bloco) is None
            nomes = [(m.camada, it["cor"])]
        else:
            falta = any(p["tipo_linha"].casefold() not in tls and B.tipos_linha()[p["tipo_linha"]]["padrao_mm"]
                        for p in it["perfil"])
            nomes = [(p["camada"], p["cor"]) for p in it["perfil"]]
        for n, cor in nomes:
            if n.casefold() not in existentes and n not in camadas:
                camadas[n] = cor
                falta = True
        if falta and it["id"] not in [B.item(i)["id"] for i in ids]:
            ids.append(m.biblioteca_id)
    if not ids:
        return None
    return OpImportarBiblioteca(itens=ids, fator=fator, camadas=camadas)


def sem_repetir(ops: list, rascunho_ops: list) -> list:
    """Tira a importação que o rascunho já faz (o bloco entra uma vez só na proposta)."""
    ja = {i for op in rascunho_ops if isinstance(op, OpImportarBiblioteca) for i in op.itens}
    ja_cam = {c for op in rascunho_ops if isinstance(op, OpImportarBiblioteca) for c in op.camadas}
    saida = []
    for op in ops:
        if isinstance(op, OpImportarBiblioteca):
            itens = [i for i in op.itens if i not in ja]
            cams = {k: v for k, v in op.camadas.items() if k not in ja_cam}
            if not itens and not cams:
                continue
            op = op.model_copy(update={"itens": itens, "camadas": cams})
        saida.append(op)
    return saida
