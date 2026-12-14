"""Verificações da NBR 5410 sobre o projeto (lista de itens ok/alerta/erro com a referência da norma)."""

from __future__ import annotations

from cad_ia.eletrica import nbr5410
from cad_ia.eletrica.geometria import area_perimetro, ponto_no_poligono
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.pontos import Analise
from cad_ia.eletrica.quadro import balancear, fases_do_quadro, montar_circuitos

N = nbr5410.NORMA


def _item(id_: str, titulo: str, status: str, detalhe: str, norma: str | None, **extra) -> dict:
    d = {"id": id_, "titulo": titulo, "status": status, "detalhe": detalhe, "norma": norma}
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def verificar(analise: Analise, ajustes: AjustesProjeto | None = None) -> dict:
    ajustes = ajustes or AjustesProjeto()
    params = analise.params
    itens: list[dict] = []

    for a in analise.avisos:
        if "nidade" in a:
            itens.append(_item("unidades", "Unidades do desenho", "alerta", a, None))

    por_quadro, sem_circuito, _ = montar_circuitos(analise, ajustes)
    if sem_circuito:
        itens.append(_item("sem_circuito", "Pontos sem circuito", "alerta",
                           f"{len(sem_circuito)} ponto(s) de carga sem circuito identificado; ficam fora do quadro de cargas",
                           None, handles=[p.handle for p in sem_circuito[:50]]))
    if not por_quadro:
        itens.append(_item("sem_circuitos", "Circuitos", "alerta", "nenhum circuito identificado no desenho", None))

    for quadro, circs in por_quadro.items():
        for c in circs:
            rot = f"{quadro} C{c.numero}"
            hs = [p.handle for p in c.pontos + c.outros][:50]
            d = c.dimensionamento
            if not c.pontos:
                continue
            if d.get("status") == "erro" and "disjuntor_a" not in d:
                itens.append(_item(f"dim-{quadro}-{c.numero}", f"Dimensionamento {rot}", "erro", d.get("detalhe", ""),
                                   f"{N}, 5.3.4.1 / Tabela 36", circuito=c.numero, quadro=quadro, handles=hs))
                continue

            # 4.2.5.5 / 9.5.3.3: circuitos distintos para iluminação e tomadas
            tipos = {p.tipo_carga for p in c.pontos}
            if "iluminacao" in tipos and tipos & {"tug", "tue"}:
                if "tue" in tipos:
                    st, det = "erro", "iluminação e TUE no mesmo circuito"
                elif params.habitacao and c.corrente_a <= 16:
                    st, det = "alerta", (f"iluminação e TUG juntos (Ib = {c.corrente_a:.1f} A ≤ 16 A): admitido em habitação "
                                         "se nem toda a iluminação nem todas as TUG estiverem num só circuito comum")
                elif params.habitacao:
                    st, det = "erro", f"circuito comum iluminação + TUG com Ib = {c.corrente_a:.1f} A > 16 A"
                else:
                    st, det = "erro", "iluminação e tomadas no mesmo circuito (local não habitacional)"
                itens.append(_item(f"separacao-{quadro}-{c.numero}", f"Separação iluminação/tomadas {rot}", st, det,
                                   f"{N}, 4.2.5.5 e 9.5.3 (exceção para habitação)", circuito=c.numero, quadro=quadro,
                                   handles=hs, conferir="numeração do subitem da exceção (9.5.3.3) conferida de memória"))

            # 9.5.3.1: equipamento > 10 A em circuito independente
            if len(c.pontos) > 1:
                for p in c.pontos:
                    if p.tipo_carga != "tue" or not p.potencia:
                        continue
                    fp = params.fator_potencia.get("tue", 1.0)
                    va = p.potencia / fp if p.unidade_potencia == "W" else p.potencia
                    i = nbr5410.corrente_projeto(va, c.tensao_v, c.esquema)  # type: ignore[arg-type]
                    if i > 10:
                        itens.append(_item(f"independente-{p.handle}", f"Circuito independente {rot}", "erro",
                                           f"equipamento de {i:.1f} A (> 10 A) divide o circuito com outros pontos",
                                           f"{N}, 9.5.3.1", circuito=c.numero, quadro=quadro, handles=[p.handle]))

            # dimensionamento sugerido (sempre coerente) e projeto declarado
            if d.get("disjuntor_a"):
                itens.append(_item(f"coord-sug-{quadro}-{c.numero}", f"Proteção sugerida {rot}", "ok",
                                   f"Ib {c.corrente_a:.2f} A → disjuntor {d['disjuntor_a']:g} A, {d['secao_mm2']:g} mm² "
                                   f"(Iz {d['iz_a']:.1f} A; {d['criterio_determinante']})",
                                   f"{N}, 5.3.4.1, Tabelas 36/40/42/47", circuito=c.numero, quadro=quadro))
            secao_proj, disj_proj = c.ajuste.secao_mm2, c.ajuste.disjuntor_a
            tipo_smin = c.tipo if c.tipo in ("iluminacao", "tug", "tue", "misto") else "tug"
            if secao_proj:
                smin = nbr5410.secao_minima(tipo_smin)
                ok = secao_proj >= smin["secao_mm2"]
                itens.append(_item(f"secmin-{quadro}-{c.numero}", f"Seção mínima {rot}", "ok" if ok else "erro",
                                   f"{secao_proj:g} mm² {'≥' if ok else '<'} {smin['secao_mm2']:g} mm² ({smin['criterio']})",
                                   f"{N}, 6.2.6.1.1, Tabela 47", circuito=c.numero, quadro=quadro))
            if secao_proj or disj_proj:
                try:
                    in_a = disj_proj or d.get("disjuntor_a")
                    s = secao_proj or d.get("secao_mm2")
                    metodo = c.ajuste.metodo_instalacao or params.metodo_instalacao
                    cap = nbr5410.capacidade_conducao(
                        s, metodo, nbr5410.condutores_carregados(c.esquema),  # type: ignore[arg-type]
                        params.temperatura_solo if metodo == "D" else params.temperatura_ambiente,
                        c.ajuste.circuitos_agrupados or params.circuitos_agrupados)
                    co = nbr5410.coordenacao(c.corrente_a, in_a, cap["iz_a"])
                    itens.append(_item(f"coord-{quadro}-{c.numero}", f"Coordenação disjuntor × condutor {rot}",
                                       co["status"], co["detalhe"] + ("" if disj_proj and secao_proj else
                                                                      " (parte do projeto, parte sugerida)"),
                                       f"{N}, 5.3.4.1", circuito=c.numero, quadro=quadro))
                except ValueError as e:
                    itens.append(_item(f"coord-{quadro}-{c.numero}", f"Coordenação {rot}", "erro", str(e),
                                       f"{N}, 5.3.4.1", circuito=c.numero, quadro=quadro))

            # queda de tensão no circuito terminal
            s_q = secao_proj or d.get("secao_mm2")
            if c.comprimento_m and s_q and c.corrente_a > 0:
                try:
                    q = nbr5410.queda_tensao(c.corrente_a, c.comprimento_m, s_q, c.tensao_v, c.esquema,  # type: ignore[arg-type]
                                             min(1.0, c.potencia_w / c.potencia_va) if c.potencia_va else 1.0,
                                             params.classe_condutor, limite_pct=params.limite_queda_terminal_pct)
                    est = c.comprimento_estimado
                    st = q["status"] if not (est and q["status"] == "erro") else "alerta"
                    itens.append(_item(f"queda-{quadro}-{c.numero}", f"Queda de tensão {rot}", st,
                                       f"{q['queda_pct']:.2f}% (limite {q['limite_pct']:g}%) com {s_q:g} mm² e "
                                       f"{c.comprimento_m:g} m{' estimados em planta' if est else ''}",
                                       f"{N}, 6.2.7.2", circuito=c.numero, quadro=quadro))
                except ValueError as e:
                    itens.append(_item(f"queda-{quadro}-{c.numero}", f"Queda de tensão {rot}", "erro", str(e),
                                       f"{N}, 6.2.7", circuito=c.numero, quadro=quadro))

        nf, _ = fases_do_quadro(analise, quadro)
        bal = balancear(circs, nf)
        if nf > 1:
            st = "ok" if bal["desequilibrio_pct"] <= params.limite_desequilibrio_pct else "alerta"
            itens.append(_item(f"fases-{quadro}", f"Equilíbrio de fases {quadro}", st,
                               f"desequilíbrio {bal['desequilibrio_pct']:.1f}% "
                               f"({', '.join(f'{f}: {v:.0f} VA' for f, v in bal['por_fase_va'].items())}); "
                               f"critério de projeto {params.limite_desequilibrio_pct:g}%",
                               None, quadro=quadro, conferir="limite não é da NBR 5410 (boa prática / concessionária)"))

    itens += verificar_comodos(analise, ajustes, por_quadro)

    resumo = {s: sum(1 for i in itens if i["status"] == s) for s in ("ok", "alerta", "erro")}
    return {"resumo": resumo, "itens": itens, "norma": N}


def verificar_comodos(analise: Analise, ajustes: AjustesProjeto, por_quadro: dict | None = None) -> list[dict]:
    """Previsão mínima de cargas (9.5.2) e circuitos exclusivos de cozinha/serviço (9.5.3.2)."""
    itens: list[dict] = []
    if not ajustes.comodos:
        return [_item("previsao", "Previsão mínima de cargas", "alerta",
                      "não verificada: cadastre os cômodos (tipo, área, perímetro e, se possível, contorno) nos ajustes",
                      f"{N}, 9.5.2")]
    f = analise.fator_m
    tomadas_cozinha: set[str] = set()  # handles de TUG/TUE em cozinha, copa, área de serviço, lavanderia
    for cm in ajustes.comodos:
        area, per = cm.area_m2, cm.perimetro_m
        if cm.contorno and (area is None or per is None):
            a_u, p_u = area_perimetro(cm.contorno)
            area = area if area is not None else a_u * f * f
            per = per if per is not None else p_u * f
        pts = [p for p in analise.pontos if cm.contorno and ponto_no_poligono((p.x, p.y), cm.contorno)]
        luz = [p for p in pts if p.tipo_carga == "iluminacao"]
        tugs = [p for p in pts if p.tipo_carga == "tug"]
        if cm.tipo in nbr5410.COMODOS_COZINHA:
            tomadas_cozinha |= {p.handle for p in pts if p.tipo_carga in ("tug", "tue")}

        if area is not None:
            pi = nbr5410.previsao_iluminacao(area)
            if cm.contorno:
                va = sum((p.potencia or 0) for p in luz)
                ok = len(luz) >= 1 and va >= pi["potencia_minima_va"]
                det = f"{len(luz)} ponto(s), {va:.0f} VA; mínimo 1 ponto e {pi['potencia_minima_va']:.0f} VA ({area:.2f} m²)"
                st = "ok" if ok else "erro"
            else:
                det = f"mínimo 1 ponto no teto e {pi['potencia_minima_va']:.0f} VA ({area:.2f} m²); sem contorno, não conferido"
                st = "alerta"
            itens.append(_item(f"ilum-{cm.nome}", f"Iluminação mínima: {cm.nome}", st, det,
                               f"{N}, 9.5.2.1.1 e 9.5.2.1.2", handles=[p.handle for p in luz] or None))
        pt = nbr5410.previsao_tug(cm.tipo, area, per)
        if "erro" in pt:
            itens.append(_item(f"tug-{cm.nome}", f"TUG mínimas: {cm.nome}", "alerta", pt["erro"], f"{N}, 9.5.2.2.1"))
            continue
        if cm.contorno:
            ok_n = len(tugs) >= pt["pontos_minimos"]
            pots = sorted((p.potencia or 0 for p in tugs), reverse=True)
            ok_p = all(a >= b - 1e-9 for a, b in zip(pots, pt["potencias_va"]))
            st = "ok" if ok_n and ok_p else "erro"
            det = (f"{len(tugs)} ponto(s) (mínimo {pt['pontos_minimos']}); potências {', '.join(f'{x:.0f}' for x in pots) or '-'} VA "
                   f"(mínimo {', '.join(f'{x:.0f}' for x in pt['potencias_va'])} VA)")
        else:
            st = "alerta"
            det = (f"mínimo {pt['pontos_minimos']} ponto(s): {', '.join(f'{x:.0f}' for x in pt['potencias_va'])} VA; "
                   "sem contorno, não conferido")
        itens.append(_item(f"tug-{cm.nome}", f"TUG mínimas: {cm.nome}", st, det,
                           f"{N}, 9.5.2.2.1 e 9.5.2.2.2", observacoes=pt["observacoes"] or None,
                           handles=[p.handle for p in tugs] or None))
    for quadro, circs in (por_quadro or {}).items():
        for c in circs:
            hs = {p.handle for p in c.pontos}
            if hs & tomadas_cozinha and hs - tomadas_cozinha:
                itens.append(_item(f"cozinha-{quadro}-{c.numero}", f"Circuito exclusivo de cozinha/serviço {quadro} C{c.numero}",
                                   "erro", "o circuito atende tomadas de cozinha/copa/área de serviço/lavanderia e também "
                                   "outros pontos (de outros cômodos ou de iluminação)", f"{N}, 9.5.3.2",
                                   circuito=c.numero, quadro=quadro, handles=sorted(hs - tomadas_cozinha)[:50]))
    return itens
