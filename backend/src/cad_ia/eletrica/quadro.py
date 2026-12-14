"""Quadro de cargas: agrupa os pontos por quadro e circuito, calcula corrente, sugere disjuntor e
seção (via nbr5410) e distribui os circuitos entre as fases (heurística gulosa)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from cad_ia.eletrica import nbr5410
from cad_ia.eletrica.geometria import cadeia_mais_proxima
from cad_ia.eletrica.parametros import AjustesProjeto, CircuitoAjuste
from cad_ia.eletrica.pontos import Analise, Ponto
from cad_ia.eletrica.texto import sem_acentos

FASES = ("A", "B", "C")


def _chave_circuito(c: str) -> tuple:
    digitos = "".join(ch for ch in c if ch.isdigit())
    return (0, int(digitos), c) if digitos else (1, 0, c)


@dataclass
class Circuito:
    quadro: str
    numero: str
    pontos: list[Ponto] = field(default_factory=list)  # com carga
    outros: list[Ponto] = field(default_factory=list)  # interruptores, sensores... do mesmo circuito
    ajuste: CircuitoAjuste = field(default_factory=CircuitoAjuste)
    tipo: str = ""
    potencia_va: float = 0.0
    potencia_w: float = 0.0
    tensao_v: float = 0.0
    esquema: str = "mono"
    fases: list[str] = field(default_factory=list)
    fases_fixas: bool = False
    corrente_a: float = 0.0
    comprimento_m: float | None = None
    comprimento_estimado: bool = True
    dimensionamento: dict = field(default_factory=dict)
    mensagens: list[str] = field(default_factory=list)

    @property
    def n_fases(self) -> int:
        return {"mono": 1, "bi": 2, "tri": 3}[self.esquema]


def _quadro_do_ponto(p: Ponto, analise: Analise, ajustes: AjustesProjeto) -> tuple[str, bool]:
    """(nome do quadro, atribuído por proximidade?). Nome explícito (atributo/ajuste) que corresponde a
    vários quadros de mesmo nome escolhe o mais próximo deles."""
    nome = p.quadro
    if not nome and p.circuito and p.circuito in ajustes.circuitos:
        nome = ajustes.circuitos[p.circuito].quadro
    candidatos = analise.quadros
    if nome:
        candidatos = [q for q in analise.quadros if nome in (q.quadro, q.descricao)]
        if not candidatos:
            return nome, False
    if len(candidatos) == 1:
        return candidatos[0].quadro or "QD", False
    if candidatos:
        q = min(candidatos, key=lambda qd: math.hypot(qd.x - p.x, qd.y - p.y))
        return q.quadro or "QD", True
    return "QD", False


def _tensao_e_esquema(c: Circuito, params) -> None:
    fn, ff = params.tensao_fn, params.tensao_ff
    tensoes = {p.tensao_v for p in c.pontos if p.tensao_v}
    sem_tensao = [p for p in c.pontos if p.tipo_carga == "tue" and not p.tensao_v]
    if sem_tensao and not c.ajuste.tensao_v and not tensoes:
        c.mensagens.append(f"TUE sem tensão informada (atributo TENSAO ou ajuste do circuito); considerado {fn:g} V")
    v = c.ajuste.tensao_v or (max(tensoes) if tensoes else fn)
    if len(tensoes) > 1 and not c.ajuste.tensao_v:
        c.mensagens.append(f"pontos com tensões diferentes ({', '.join(f'{t:g}' for t in sorted(tensoes))} V); usado {v:g} V")
    fases_pts = [tuple(p.fases) for p in c.pontos + c.outros if p.fases]
    fases = c.ajuste.fases or (list(fases_pts[0]) if fases_pts and len(set(fases_pts)) == 1 else None)
    if fases_pts and len(set(fases_pts)) > 1 and not c.ajuste.fases:
        c.mensagens.append("pontos do circuito indicam fases diferentes; fases redistribuídas")
    if fases and len(fases) == 3:
        c.esquema, v = "tri", ff
    elif fases and len(fases) == 2:
        c.esquema, v = "bi", ff
    elif fases and len(fases) == 1:
        c.esquema, v = "mono", fn
    elif abs(v - fn) < 1:
        c.esquema = "mono"
    elif abs(v - ff) < 1:
        c.esquema = "bi"
    else:
        c.mensagens.append(f"tensão {v:g} V não é {fn:g} nem {ff:g} V; considerado F+N em {fn:g} V")
        c.esquema, v = "mono", fn
    c.tensao_v = v
    if fases:
        c.fases, c.fases_fixas = sorted(fases), True


def montar_circuitos(analise: Analise, ajustes: AjustesProjeto | None = None) -> tuple[dict[str, list[Circuito]], list[Ponto], list[str]]:
    """Agrupa pontos em circuitos por quadro. Devolve ({quadro: [Circuito]}, pontos de carga sem circuito, mensagens)."""
    ajustes = ajustes or AjustesProjeto()
    params = analise.params
    msgs: list[str] = []
    circuitos: dict[tuple[str, str], Circuito] = {}
    sem_circuito: list[Ponto] = []
    por_proximidade = 0
    for p in analise.pontos:
        if p.categoria.grupo in ("quadro", "eletroduto", "fiacao", "passagem", "telecom"):
            continue
        if p.circuito is None:
            if p.tem_carga:
                sem_circuito.append(p)
            continue
        quadro, prox = _quadro_do_ponto(p, analise, ajustes)
        por_proximidade += prox
        c = circuitos.get((quadro, p.circuito))
        if c is None:
            c = circuitos[(quadro, p.circuito)] = Circuito(quadro, p.circuito, ajuste=ajustes.circuitos.get(p.circuito, CircuitoAjuste()))
        (c.pontos if p.tem_carga else c.outros).append(p)
    if por_proximidade:
        msgs.append(f"{por_proximidade} ponto(s) atribuído(s) ao quadro mais próximo (vários quadros e circuito sem quadro)")

    pos_quadro = {q.quadro: q for q in analise.quadros}
    for c in circuitos.values():
        fp_tipo = params.fator_potencia
        tipos = set()
        for p in c.pontos:
            tipos.add(p.tipo_carga)
            fp = fp_tipo.get(p.tipo_carga or "", 1.0)
            if p.potencia is None:
                c.mensagens.append(f"ponto {p.handle} ({p.categoria.nome}) sem potência; considerado 0")
                continue
            if p.unidade_potencia == "W":
                c.potencia_w += p.potencia
                c.potencia_va += p.potencia / fp
            else:
                c.potencia_va += p.potencia
                c.potencia_w += p.potencia * fp
        c.tipo = c.ajuste.tipo or (tipos.pop() if len(tipos) == 1 else "misto" if tipos else "sem_carga")
        if not c.pontos:
            c.mensagens.append("circuito só com comandos/sensores, sem ponto de carga")
        _tensao_e_esquema(c, params)
        if c.potencia_va > 0:
            c.corrente_a = nbr5410.corrente_projeto(c.potencia_va, c.tensao_v, c.esquema)  # type: ignore[arg-type]
        # comprimento: informado ou estimado em planta a partir do quadro
        if c.ajuste.comprimento_m:
            c.comprimento_m, c.comprimento_estimado = c.ajuste.comprimento_m, False
        elif c.quadro in pos_quadro and (c.pontos or c.outros):
            q = pos_quadro[c.quadro]
            pts = [(p.x, p.y) for p in c.pontos + c.outros]
            planta = analise.em_metros(cadeia_mais_proxima((q.x, q.y), pts))
            c.comprimento_m = round(planta * params.folga_trajeto + params.acrescimo_por_ponto_m * len(pts), 1)
        if c.corrente_a > 0:
            metodo = c.ajuste.metodo_instalacao or params.metodo_instalacao
            try:
                c.dimensionamento = nbr5410.dimensionar_condutor(
                    c.corrente_a, c.tipo if c.tipo != "sem_carga" else "tug", metodo, c.esquema,  # type: ignore[arg-type]
                    temperatura_c=params.temperatura_solo if metodo == "D" else params.temperatura_ambiente,
                    circuitos_agrupados=c.ajuste.circuitos_agrupados or params.circuitos_agrupados,
                    comprimento_m=c.comprimento_m, tensao_v=c.tensao_v,
                    fator_potencia=min(1.0, c.potencia_w / c.potencia_va) if c.potencia_va else 1.0,
                    classe=params.classe_condutor, limite_queda_pct=params.limite_queda_terminal_pct,
                    disjuntores=params.disjuntores,
                )
            except ValueError as e:
                c.dimensionamento = {"status": "erro", "detalhe": str(e)}
    por_quadro: dict[str, list[Circuito]] = {}
    for (q, _), c in sorted(circuitos.items(), key=lambda kv: (kv[0][0], _chave_circuito(kv[0][1]))):
        por_quadro.setdefault(q, []).append(c)
    if sem_circuito:
        msgs.append(f"{len(sem_circuito)} ponto(s) de carga sem circuito identificado (fora do quadro de cargas)")
    return por_quadro, sem_circuito, msgs


def balancear(circuitos: list[Circuito], fases_quadro: int = 3) -> dict:
    """Distribui circuitos nas fases: fixos primeiro, depois os maiores na(s) fase(s) menos carregada(s).
    Carga por fase em VA: mono = S; bi = S/2 em cada fase; tri = S/3 em cada fase."""
    fases = list(FASES[:fases_quadro])
    carga = {f: 0.0 for f in fases}
    corrente = {f: 0.0 for f in fases}
    msgs: list[str] = []

    def somar(c: Circuito) -> None:
        for f in c.fases:
            if f in carga:
                carga[f] += c.potencia_va / len(c.fases)
                corrente[f] += c.corrente_a

    livres = []
    for c in circuitos:
        if c.n_fases > fases_quadro:
            msgs.append(f"circuito {c.numero} precisa de {c.n_fases} fases e o quadro tem {fases_quadro}")
            c.fases = fases[:]
            somar(c)
            continue
        if c.fases_fixas and all(f in carga for f in c.fases) and len(c.fases) == c.n_fases:
            somar(c)
        else:
            if c.fases_fixas:
                msgs.append(f"circuito {c.numero}: fases {'+'.join(c.fases)} incompatíveis; redistribuído")
                c.fases_fixas = False
            livres.append(c)
    for c in sorted(livres, key=lambda c: (-c.potencia_va, _chave_circuito(c.numero))):
        ordem = sorted(fases, key=lambda f: (carga[f], f))
        c.fases = sorted(ordem[: c.n_fases])
        somar(c)
    vals = list(carga.values())
    mx, mn = (max(vals), min(vals)) if vals else (0.0, 0.0)
    deseq = 100.0 * (mx - mn) / mx if mx > 0 and len(vals) > 1 else 0.0
    return {"por_fase_va": {f: round(v, 1) for f, v in carga.items()}, "desequilibrio_pct": round(deseq, 1),
            "corrente_por_fase_a": {f: round(v, 2) for f, v in corrente.items()}, "mensagens": msgs}


def fases_do_quadro(analise: Analise, nome: str) -> tuple[int, str]:
    """(nº de fases, origem): parâmetro fases_quadro > atributo de alimentação do bloco do quadro
    ('2F+N+T', '3F+N', 'F+N', 'MONOFASICO'...) > 3 (padrão)."""
    if analise.params.fases_quadro:
        return analise.params.fases_quadro, "parametro"
    for q in analise.quadros:
        if q.quadro != nome:
            continue
        for tag, valor in q.atributos.items():
            if not any(t in tag.upper() for t in ("ALIM", "ENTRADA", "FASES", "SISTEMA")):
                continue
            v = sem_acentos(str(valor)).upper()
            m = re.search(r"(?<![\d#,.])([123])\s*F\b", v)
            if m:
                return int(m.group(1)), f"atributo {tag}"
            if re.search(r"(?<![\dA-Z])F\s*\+\s*N\b|MONOFASIC", v):
                return 1, f"atributo {tag}"
            if "BIFASIC" in v:
                return 2, f"atributo {tag}"
            if "TRIFASIC" in v:
                return 3, f"atributo {tag}"
    return 3, "padrao"


def quadro_de_cargas(analise: Analise, ajustes: AjustesProjeto | None = None, quadro: str | None = None) -> dict:
    """Quadro de cargas completo (JSON) por quadro e circuito, com totais, fases e mensagens."""
    ajustes = ajustes or AjustesProjeto()
    params = analise.params
    por_quadro, sem_circuito, msgs = montar_circuitos(analise, ajustes)
    msgs = list(analise.avisos) + msgs
    quadros_out = []
    for nome, circs in por_quadro.items():
        if quadro and nome != quadro:
            continue
        nf, origem_nf = fases_do_quadro(analise, nome)
        if origem_nf == "padrao":
            msgs.append(f"fases do quadro {nome} não informadas; considerado trifásico (A, B, C)")
        bal = balancear(circs, nf)
        linhas = []
        tot_va = tot_w = 0.0
        por_tipo_w: dict[str, float] = {}
        for c in circs:
            d = c.dimensionamento
            tot_va += c.potencia_va
            tot_w += c.potencia_w
            por_tipo_w[c.tipo] = por_tipo_w.get(c.tipo, 0.0) + c.potencia_w
            contagem: dict[str, int] = {}
            for p in c.pontos:
                contagem[p.categoria.id] = contagem.get(p.categoria.id, 0) + 1
            linha = {
                "circuito": c.numero,
                "descricao": c.ajuste.descricao or _descricao(c),
                "tipo": c.tipo,
                "pontos": len(c.pontos),
                "por_categoria": contagem,
                "potencia_va": round(c.potencia_va, 1),
                "potencia_w": round(c.potencia_w, 1),
                "tensao_v": c.tensao_v,
                "esquema": {"mono": "F+N", "bi": "F+F", "tri": "3F"}[c.esquema],
                "fases": c.fases,
                "corrente_a": round(c.corrente_a, 2),
                "disjuntor_a": d.get("disjuntor_a"),
                "polos": d.get("polos"),
                "secao_mm2": d.get("secao_mm2"),
                "iz_a": d.get("iz_a"),
                "comprimento_m": c.comprimento_m,
                "comprimento_estimado": c.comprimento_estimado if c.comprimento_m else None,
                "queda_tensao_pct": d.get("queda_tensao_pct"),
                "criterio": d.get("criterio_determinante"),
                "handles": [p.handle for p in c.pontos + c.outros],
                "mensagens": c.mensagens + ([d["detalhe"]] if d.get("status") == "erro" and d.get("detalhe") else []),
            }
            if c.ajuste.disjuntor_a or c.ajuste.secao_mm2:
                linha["projeto"] = {"disjuntor_a": c.ajuste.disjuntor_a, "secao_mm2": c.ajuste.secao_mm2}
            linhas.append(linha)
        totais = {
            "potencia_instalada_va": round(tot_va, 1),
            "potencia_instalada_w": round(tot_w, 1),
            "por_fase_va": bal["por_fase_va"],
            "corrente_por_fase_a": bal["corrente_por_fase_a"],
            "corrente_por_fase_definicao": "soma aritmética das correntes dos circuitos na fase (conservadora)",
            "desequilibrio_pct": bal["desequilibrio_pct"],
            "desequilibrio_definicao": "(maior − menor) / maior carga de fase",
        }
        if params.fator_demanda:
            dem = sum(w * params.fator_demanda.get(t, 1.0) for t, w in por_tipo_w.items())
            totais["demanda_w"] = round(dem, 1)
            totais["demanda_fatores"] = params.fator_demanda
        quadros_out.append({
            "quadro": nome,
            "fases_disponiveis": list(FASES[:nf]),
            "fases_origem": origem_nf,
            "circuitos": linhas,
            "totais": totais,
            "mensagens": bal["mensagens"],
        })
    if not params.fator_demanda:
        msgs.append("demanda não calculada: informe 'fator_demanda' por tipo conforme a norma da concessionária")
    if not quadros_out:
        msgs.append("nenhum circuito identificado nos símbolos (atributo CIRCUITO ou texto próximo)")
    return {
        "unidades": analise.unidade,
        "parametros": {
            "tensao_fn": params.tensao_fn, "tensao_ff": params.tensao_ff, "metodo_instalacao": params.metodo_instalacao,
            "temperatura_ambiente": params.temperatura_ambiente, "temperatura_solo": params.temperatura_solo,
            "circuitos_agrupados": params.circuitos_agrupados,
            "fator_potencia": params.fator_potencia, "classe_condutor": params.classe_condutor,
        },
        "quadros": quadros_out,
        "sem_circuito": {"quantidade": len(sem_circuito), "pontos": [p.resumo() for p in sem_circuito[:30]]},
        "mensagens": msgs,
        "referencias": ["ABNT NBR 5410:2004: Tabelas 36, 40, 42, 46, 47, 58; itens 5.3.4.1 e 6.2.7"],
    }


_NOMES_TIPO = {"iluminacao": "Iluminação", "tug": "TUG", "tue": "TUE", "misto": "Iluminação + TUG", "sem_carga": "Comandos"}


def _descricao(c: Circuito) -> str:
    base = _NOMES_TIPO.get(c.tipo, c.tipo)
    if c.tipo == "tue":
        descs = sorted({p.descricao for p in c.pontos if p.descricao})
        if descs:
            return f"TUE {', '.join(descs)}"[:60]
    return base


def fiacao_estimada(analise: Analise, ajustes: AjustesProjeto | None = None) -> dict:
    """Estimativa GROSSEIRA de cabos por seção: comprimento estimado do circuito × condutores
    (F+N+PE no mono, F+F+PE no bi, 3F+N+PE no tri). Retornos de interruptor não entram."""
    por_quadro, _, _ = montar_circuitos(analise, ajustes)
    por_secao: dict[float, float] = {}
    linhas = []
    for nome, circs in por_quadro.items():
        for c in circs:
            s = c.dimensionamento.get("secao_mm2")
            if not s or not c.comprimento_m:
                continue
            n = {"mono": 3, "bi": 3, "tri": 5}[c.esquema]
            m = c.comprimento_m * n
            por_secao[s] = por_secao.get(s, 0.0) + m
            linhas.append({"quadro": nome, "circuito": c.numero, "secao_mm2": s, "condutores": n,
                           "comprimento_circuito_m": c.comprimento_m, "cabo_m": round(m, 1)})
    return {
        "por_circuito": linhas,
        "por_secao_m": {f"{s:g}": round(v, 1) for s, v in sorted(por_secao.items())},
        "hipoteses": ["trajeto = caminho guloso em planta a partir do quadro × folga + descidas por ponto",
                      "retornos de interruptor e condutores de comando não incluídos"],
    }
