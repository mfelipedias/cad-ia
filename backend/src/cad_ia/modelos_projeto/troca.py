"""Trocar as ocorrências de um modelo do projeto pelo modelo equivalente da biblioteca do programa.

Sempre vira PROPOSTA com prévia (nunca automático: em planta de cliente, trocar a simbologia muda o padrão
do cliente). Símbolos: cada INSERT antigo é removido e um novo é criado no mesmo lugar (centro da caixa da
geometria), com a mesma rotação, escala que dá o mesmo tamanho (pela caixa) e atributos mapeados por TAG.
Percursos SIMPLES (uma linha): só propriedades (tipo de linha, cor e, se pedido, camada). Eletrocalha,
perfilado e leito (regeneração de geometria) ficam de fora.
"""

from __future__ import annotations

from ezdxf import bbox
from ezdxf.math import Vec3

from cad_ia import armazenamento as arm
from cad_ia.modelos import BlocoInfo, NovaEntidade, OpAdicionar, OpImportarBiblioteca, OpModificar, OpRemover
from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto import programa as PG
from cad_ia.modelos_projeto import sugestao as S
from cad_ia.modelos_projeto.esquema import ModeloPercurso, ModeloSimbolo, ajustar_valor

EQUIVALENTES = [
    {"CIRC", "CIRCUITO", "CKT", "CIRCUIT"},
    {"POT", "POTENCIA", "POTÊNCIA", "CARGA", "WATTS"},
    {"ALT", "ALTURA", "H"},
    {"COMANDO", "CMD"},
    {"NOME", "QUADRO", "ID"},
]
MAX_AVISOS = 25


def tag_equivalente(tag_velho: str, tags_novos: list[str]) -> str | None:
    t = tag_velho.upper()
    for n in tags_novos:
        if n.upper() == t:
            return n
    for grupo in EQUIVALENTES:
        if t in grupo:
            for n in tags_novos:
                if n.upper() in grupo:
                    return n
    return None


def _filtrar(c, handles: list[str], escopo: list[str] | None, area: list[float] | None) -> list[str]:
    if escopo:
        so = set(escopo)
        handles = [h for h in handles if h in so]
    if area:
        x0, y0, x1, y1 = min(area[0], area[2]), min(area[1], area[3]), max(area[0], area[2]), max(area[1], area[3])
        dentro = []
        for h in handles:
            cx = c.doc.caixa_de(h)
            if cx and x0 <= (cx[0] + cx[2]) / 2 <= x1 and y0 <= (cx[1] + cx[3]) / 2 <= y1:
                dentro.append(h)
        handles = dentro
    return handles


def _caixa_geometria(doc, bloco: str):
    blk = doc.doc.blocks.get(bloco)
    ents = [e for e in blk if e.dxftype() != "ATTDEF"]
    try:
        ext = bbox.extents(ents, fast=True)
    except Exception:  # noqa: BLE001
        return None
    return ext if ext.has_data else None


def operacoes_troca(c, mid_projeto: str, mid_programa: str, handles: list[str] | None = None,
                    area: list[float] | None = None, camada: str = "manter") -> tuple[list, list[str]]:
    """(operações, avisos) da troca. `c` = servico.Ctx. Erros de uso: arm.ErroEntrada / NaoEncontrado."""
    if camada not in ("manter", "sugerida"):
        raise arm.ErroEntrada("camada deve ser 'manter' (a do cliente) ou 'sugerida' (a do modelo do programa)")
    velho = c.arquivo.achar(mid_projeto)
    if velho is None:
        raise arm.NaoEncontrado(f"modelo do projeto não encontrado: {mid_projeto}")
    novo = next((m for m in c.programa()[0] if m.id == mid_programa), None)
    if novo is None:
        raise arm.NaoEncontrado(f"modelo do programa não encontrado: {mid_programa}")
    if type(velho) is not type(novo) or velho.tipo != novo.tipo:
        raise arm.ErroEntrada("a troca precisa de dois modelos do mesmo tipo (símbolo por símbolo, percurso por percurso)")
    hs = _filtrar(c, S.ocorrencias(c.doc, velho, c.catalogo, c.excluir), handles, area)
    if not hs:
        raise arm.ErroEntrada("não há ocorrências do modelo na seleção/área: nada a trocar")
    if isinstance(velho, ModeloSimbolo):
        ops, notas = _trocar_simbolos(c, velho, novo, hs, camada)
    else:
        ops, notas = _trocar_percursos(c, velho, novo, hs, camada)
    from cad_ia.ferramentas_cad.cad import MAX_CRIADAS, MAX_TOCADAS, tamanho_ops

    tocadas, criadas = tamanho_ops(ops)
    if criadas > MAX_CRIADAS or tocadas > MAX_TOCADAS:
        raise arm.ErroEntrada(f"são {len(hs)} ocorrências: acima do limite de uma proposta ({MAX_CRIADAS} criadas / "
                              f"{MAX_TOCADAS} tocadas). Troque por área ou seleção, em partes")
    imp = PG.op_importar(c.doc, [novo], c.fator)
    cabeca = OpImportarBiblioteca(
        itens=imp.itens if imp else [], fator=c.fator, camadas=dict(imp.camadas) if imp else {},
        notas=[f"Troca de {len(hs)} ocorrência(s) de '{velho.nome}' pelo modelo do programa '{novo.nome}': "
               "isto MUDA o padrão de simbologia do desenho; confira a prévia antes de aceitar.", *notas])
    return [cabeca, *ops], list(cabeca.notas)


def _trocar_simbolos(c, velho: ModeloSimbolo, novo: ModeloSimbolo, hs: list[str], camada: str):
    doc = c.doc
    if doc.bloco_existe(velho.bloco) is None:
        raise arm.ErroEntrada(f"o bloco {velho.bloco} do modelo '{velho.nome}' não existe neste desenho")
    nome_velho = doc.bloco_existe(velho.bloco)
    cb = _caixa_geometria(doc, nome_velho)
    it = B.item(novo.biblioteca_id)
    x0, y0, x1, y1 = it["caixa"]
    dim_novo = max(x1 - x0, y1 - y0)
    c_novo = Vec3((x0 + x1) / 2, (y0 + y1) / 2, 0)
    tags_novos = list(novo.atributos)
    sem_par: dict[tuple[str, str], list[str]] = {}
    sem_valor: set[str] = set()
    ops: list = []
    camada_nova = novo.camada if camada == "sugerida" else None
    for h in hs:
        e = doc.entidade_dxf(h)
        sx, sy = abs(e.dxf.get("xscale", 1.0)), abs(e.dxf.get("yscale", 1.0))
        rot = float(e.dxf.get("rotation", 0.0))
        m_ins = e.matrix44()
        if cb is not None:
            centro_velho = m_ins.transform(Vec3((cb.extmin.x + cb.extmax.x) / 2, (cb.extmin.y + cb.extmax.y) / 2, 0))
            tam = max((cb.extmax.x - cb.extmin.x) * sx, (cb.extmax.y - cb.extmin.y) * sy)
        else:
            centro_velho = Vec3(e.dxf.insert.x, e.dxf.insert.y, 0)
            tam = 0.0
        s = tam / dim_novo if tam > 0 else novo.escala[0]
        # origem do bloco novo de modo que o CENTRO da caixa dele caia no centro do antigo (mesma rotação)
        desloc = (c_novo * s).rotate_deg(rot)
        ponto = [round(centro_velho.x - desloc.x, 6), round(centro_velho.y - desloc.y, 6)]
        valores: dict[str, str] = {}
        for a in e.attribs:
            tag, val = a.dxf.tag, a.dxf.text or ""
            alvo = tag_equivalente(tag, tags_novos)
            if alvo is None:
                if val.strip():
                    sem_par.setdefault((tag, val), []).append(h)
                continue
            if val.strip():
                valores[alvo], _ = ajustar_valor(novo.atributos[alvo], val)
        sem_valor.update(t for t in tags_novos if t not in valores and not novo.atributos[t].constante)
        ops.append(OpAdicionar(entidade=NovaEntidade(
            tipo="INSERT", camada=camada_nova or e.dxf.layer, geometria={"ponto": ponto},
            bloco=BlocoInfo(nome=novo.bloco, atributos=valores, escala=(s, s, s), rotacao=rot))))
        ops.append(OpRemover(handle=h))
    notas = []
    if sem_par:
        itens = [f"{t}='{v}' ({', '.join(hh[:3])}{'…' if len(hh) > 3 else ''}; {len(hh)}x)" for (t, v), hh in sem_par.items()]
        notas.append("Atributos do desenho SEM correspondência no símbolo do programa (valores que NÃO serão levados; "
                     "anote antes de aceitar): " + "; ".join(itens[:MAX_AVISOS]) + (" …" if len(itens) > MAX_AVISOS else ""))
    if sem_valor:
        notas.append("Atributos do símbolo novo que ficam vazios (sem equivalente no antigo): " + ", ".join(sorted(sem_valor)))
    notas.append("Os símbolos novos são entidades novas (handles diferentes), no lugar dos antigos, com a mesma rotação e "
                 "tamanho equivalente pela caixa; camada " + ("sugerida do modelo do programa." if camada_nova else "mantida."))
    return ops, notas


def _trocar_percursos(c, velho: ModeloPercurso, novo: ModeloPercurso, hs: list[str], camada: str):
    if velho.tipo in ("eletrocalha", "perfilado", "leito") or velho.largura or len(velho.perfil) != 1 \
            or novo.largura or len(novo.perfil) != 1:
        raise arm.ErroEntrada(
            "só troco percursos simples (uma linha: eletroduto, fiação). Eletrocalha, perfilado e leito exigem "
            "regenerar a geometria (bordas, tampa) e ficam de fora: redesenhe pelo modelo do programa com desenhar_percurso")
    p = novo.perfil[0]
    alt = {"tipo_linha": p.tipo_linha}
    if p.cor is not None:
        alt["cor"] = p.cor
    if camada == "sugerida":
        alt["camada"] = p.camada
    ops = [OpModificar(handle=h, alteracoes=dict(alt)) for h in hs]
    return ops, [f"Só tipo de linha{' e cor' if p.cor is not None else ''}"
                 f"{' e camada' if camada == 'sugerida' else ''} mudam; a geometria dos {len(hs)} trecho(s) não muda."]
