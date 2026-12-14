"""Extrai os pontos elétricos do desenho: categoria, circuito, potência, fases, tensão e quadro.

Função pura sobre list[Entidade]: `analisar(entidades, catalogo, ajustes, unidades, extensao)`.

Circuito de cada ponto: atributo (tags_circuito do catálogo, na ordem) e, na falta, o texto mais
próximo dentro de `raio_texto_m` (convertido para as unidades do desenho) que pareça um número de
circuito. Potência: atributo; na falta, texto próximo com unidade (VA/W); na falta, padrão da categoria.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from cad_ia.eletrica.catalogo import Catalogo, Categoria, Classificacao, ResultadoClassificacao, _casa, camada_ignorada, classificar
from cad_ia.eletrica.geometria import Grade, dentro_caixa, distancia_entidade, ponto_referencia
from cad_ia.eletrica.parametros import AjustesProjeto, Parametros
from cad_ia.eletrica.texto import (
    circuito_em_texto,
    interpretar_circuito,
    interpretar_fases,
    interpretar_potencia,
    interpretar_tensao,
    normalizar,
    potencia_em_texto,
)
from cad_ia.eletrica.unidades import resolver_unidades
from cad_ia.modelos import Caixa, Entidade


@dataclass
class Ponto:
    handle: str
    bloco: str
    camada: str
    x: float
    y: float
    categoria: Categoria
    confianca: float
    motivo: str
    atributos: dict[str, str] = field(default_factory=dict)
    tipo_carga: str | None = None
    circuito: str | None = None
    quadro: str | None = None
    origem_circuito: str | None = None  # "atributo:TAG" | "texto:<handle>"
    tag_circuito: str | None = None  # TAG do bloco que guarda o circuito (se houver)
    texto_circuito: str | None = None  # handle do texto usado
    potencia: float | None = None
    unidade_potencia: str = "VA"
    origem_potencia: str | None = None  # "atributo:TAG" | "texto:<handle>" | "catalogo" | None
    tensao_v: float | None = None
    fases: list[str] | None = None
    descricao: str | None = None

    @property
    def tem_carga(self) -> bool:
        return self.tipo_carga is not None

    def resumo(self) -> dict:
        d = {"handle": self.handle, "bloco": self.bloco, "categoria": self.categoria.id, "circuito": self.circuito}
        if self.potencia is not None:
            d["potencia"] = f"{self.potencia:g} {self.unidade_potencia}"
        return d


@dataclass
class Analise:
    unidade: str
    fator_m: float  # unidades do desenho -> metros
    params: Parametros
    avisos: list[str]
    classificacao: ResultadoClassificacao
    pontos: list[Ponto]  # todos os INSERTs classificados (exceto quadros)
    quadros: list[Ponto]
    lineares: list[Entidade]  # linhas em camadas de eletroduto
    textos: list[Entidade]

    def em_unidades(self, metros: float) -> float:
        return metros / self.fator_m

    def em_metros(self, valor: float) -> float:
        return valor * self.fator_m


def _atributo(atribs: dict[str, str], tags: list[str]) -> tuple[str, str] | None:
    """Primeiro atributo não vazio cuja TAG (normalizada) está na lista, na ordem da lista."""
    norm = {normalizar(k): (k, v) for k, v in atribs.items() if v is not None and str(v).strip()}
    for t in tags:
        kv = norm.get(normalizar(t))
        if kv:
            return kv
    return None


def _tag_existente(atribs: dict[str, str], tags: list[str]) -> str | None:
    norm = {normalizar(k): k for k in atribs}
    for t in tags:
        if normalizar(t) in norm:
            return norm[normalizar(t)]
    return None


def analisar(
    entidades: list[Entidade],
    catalogo: Catalogo,
    ajustes: AjustesProjeto | None = None,
    unidades: str | None = None,
    extensao: Caixa | None = None,
) -> Analise:
    ajustes = ajustes or AjustesProjeto()
    params = ajustes.params()
    avisos: list[str] = []
    unidade, fator, av = resolver_unidades(unidades, extensao, params.unidades)
    avisos += av

    if params.regiao is not None:
        entidades = [e for e in entidades if (p := ponto_referencia(e)) is not None and dentro_caixa(p, params.regiao)]

    classif = classificar(entidades, catalogo, ajustes)
    por_handle: dict[str, Classificacao] = classif.por_handle

    # textos (fora de camadas ignoradas) indexados por posição
    raio = params.raio_texto_m / fator
    grade = Grade(max(raio, 1e-9))
    textos: list[Entidade] = []
    for e in entidades:
        if e.tipo.upper() in ("TEXT", "MTEXT") and not camada_ignorada(e.camada, catalogo):
            p = ponto_referencia(e)
            if p and (e.geometria or {}).get("texto"):
                textos.append(e)
                grade.inserir(p[0], p[1], e)

    def textos_proximos(x: float, y: float) -> list[tuple[float, Entidade]]:
        perto = [(distancia_entidade((x, y), t), t) for t in grade.proximos(x, y, raio * 2)]
        return sorted([(d, t) for d, t in perto if d <= raio], key=lambda dt: dt[0])

    lineares = []
    cat_lineares = [c for c in catalogo.categorias if c.linear]
    for e in entidades:
        if e.tipo.upper() in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "SPLINE"):
            nc = normalizar(e.camada)
            if any(_casa(c.regex_camada, nc) for c in cat_lineares) and not camada_ignorada(e.camada, catalogo):
                lineares.append(e)

    descricoes = [c for c in catalogo.categorias if c.regex_descricao]
    pontos: list[Ponto] = []
    quadros: list[Ponto] = []
    for e in entidades:
        cl = por_handle.get(e.handle)
        if not cl or cl.categoria is None:
            continue
        p = ponto_referencia(e)
        if p is None:
            continue
        cat = cl.categoria
        at = dict(e.bloco.atributos) if e.bloco else {}
        pt = Ponto(e.handle, e.bloco.nome if e.bloco else "", e.camada, p[0], p[1], cat, cl.confianca, cl.motivo, at,
                   tipo_carga=cat.tipo_carga)
        if cat.grupo == "quadro":
            nome = _atributo(at, catalogo.tags_nome_quadro)
            pt.quadro = nome[1].strip() if nome else pt.bloco
            if cat.id == "quadro":
                quadros.append(pt)
            else:
                pontos.append(pt)
            continue

        # descrição (e refinamento de TUE genérica pela descrição: chuveiro -> 220 V etc.)
        desc = _atributo(at, catalogo.tags_descricao)
        if desc:
            pt.descricao = desc[1].strip()
            if cat.tipo_carga == "tue":
                nd = normalizar(pt.descricao)
                for c in sorted(descricoes, key=lambda c: -c.prioridade):
                    if _casa(c.regex_descricao, nd):
                        if c.tensao_v and not cat.tensao_v:
                            pt.tensao_v = c.tensao_v
                        break

        # circuito: atributo, depois texto próximo
        # TAG para gravar circuito novo: só as inequívocas (C, N... podem ser outra coisa)
        pt.tag_circuito = _tag_existente(at, [t for t in catalogo.tags_circuito if len(t) >= 3])
        for tag in catalogo.tags_circuito:
            kv = _atributo(at, [tag])
            if kv and (r := interpretar_circuito(kv[1])):
                pt.quadro, pt.circuito = r
                pt.origem_circuito = f"atributo:{kv[0]}"
                pt.tag_circuito = kv[0]
                break
        q = _atributo(at, catalogo.tags_quadro)
        if q and q[0] != pt.tag_circuito:
            pt.quadro = q[1].strip()

        proximos: list[tuple[float, Entidade]] | None = None
        if pt.circuito is None:
            proximos = textos_proximos(pt.x, pt.y)
            for _, t in proximos:
                r = circuito_em_texto(t.geometria.get("texto"))
                if r:
                    pt.quadro = pt.quadro or r[0]
                    pt.circuito = r[1]
                    pt.origem_circuito = f"texto:{t.handle}"
                    pt.texto_circuito = t.handle
                    break

        # potência (só para quem tem carga)
        if cat.tipo_carga:
            kv = _atributo(at, catalogo.tags_potencia)
            pot = interpretar_potencia(kv[1], cat.unidade_potencia) if kv else None
            if pot:
                pt.potencia, pt.unidade_potencia = pot
                pt.origem_potencia = f"atributo:{kv[0]}"
            else:
                if proximos is None:
                    proximos = textos_proximos(pt.x, pt.y)
                for _, t in proximos:
                    pot = potencia_em_texto(t.geometria.get("texto"))
                    if pot:
                        pt.potencia, pt.unidade_potencia = pot
                        pt.origem_potencia = f"texto:{t.handle}"
                        break
            if pt.potencia is None and cat.potencia_va is not None:
                pt.potencia, pt.unidade_potencia, pt.origem_potencia = cat.potencia_va, "VA", "catalogo"

        kv = _atributo(at, catalogo.tags_fase)
        if kv:
            pt.fases = interpretar_fases(kv[1])
        kv = _atributo(at, catalogo.tags_tensao)
        if kv and (v := interpretar_tensao(kv[1])):
            pt.tensao_v = v
        if pt.tensao_v is None and cat.tensao_v:
            pt.tensao_v = cat.tensao_v
        pontos.append(pt)

    # quadros com o mesmo nome (apartamentos repetidos): nomes únicos "QDC (1)", "QDC (2)"...
    # O nome original fica em `descricao`.
    nomes: dict[str, list[Ponto]] = {}
    for q in quadros:
        q.descricao = q.quadro
        nomes.setdefault(q.quadro or "QD", []).append(q)
    for nome, qs in nomes.items():
        if len(qs) > 1:
            for i, q in enumerate(sorted(qs, key=lambda q: (-round(q.y, 6), q.x)), 1):
                q.quadro = f"{nome} ({i})"
            avisos.append(f"{len(qs)} quadros com o nome '{nome}'; numerados {nome} (1)…({len(qs)}) de cima para baixo")
    if not quadros and any(p.tem_carga for p in pontos):
        avisos.append("Nenhum quadro de distribuição encontrado no desenho; comprimentos de circuito não estimados.")
    return Analise(unidade, fator, params, avisos, classif, pontos, quadros, lineares, textos)


def distancia(a: Ponto, b: Ponto) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)
