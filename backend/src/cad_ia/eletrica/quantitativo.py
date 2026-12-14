"""Quantitativo: contagem de símbolos e metragem de eletroduto, em JSON e CSV (pt-BR, ';' e vírgula)."""

from __future__ import annotations

import csv
import io

from cad_ia.eletrica.geometria import Grade, comprimento, distancia_entidade, pontos_amostra, ponto_referencia
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.pontos import Analise
from cad_ia.eletrica.quadro import fiacao_estimada
from cad_ia.eletrica.texto import bitola_em_texto, bitola_na_camada, formatar_br


def _bitolas_por_texto(analise: Analise) -> tuple[Grade, float]:
    raio = analise.em_unidades(analise.params.raio_texto_m)
    g = Grade(max(raio, 1e-9))
    for t in analise.textos:
        b = bitola_em_texto(t.geometria.get("texto"))
        p = ponto_referencia(t)
        if b and p:
            g.inserir(p[0], p[1], (t, b))
    return g, raio


def quantitativo(analise: Analise, ajustes: AjustesProjeto | None = None, incluir_fiacao: bool = False) -> dict:
    cats = {}
    blocos: dict[tuple[str, str], int] = {}
    camadas: dict[str, int] = {}
    for p in analise.pontos + analise.quadros:
        c = cats.setdefault(p.categoria.id, {"categoria": p.categoria.id, "nome": p.categoria.nome,
                                             "grupo": p.categoria.grupo, "quantidade": 0})
        c["quantidade"] += 1
        blocos[(p.bloco, p.categoria.id)] = blocos.get((p.bloco, p.categoria.id), 0) + 1
        camadas[p.camada] = camadas.get(p.camada, 0) + 1

    # eletrodutos: bitola pela camada; senão pelo texto 'Ø..' mais próximo do meio da linha
    grade, raio = _bitolas_por_texto(analise)
    dutos: dict[tuple[str, str], dict] = {}
    aproximados = 0
    for e in analise.lineares:
        comp, aprox = comprimento(e)
        if comp is None:
            continue
        aproximados += aprox
        bitola = bitola_na_camada(e.camada)
        if not bitola:
            perto = [
                (distancia_entidade(p, t), b)
                for p in pontos_amostra(e)
                for t, b in grade.proximos(p[0], p[1], raio * 2)
            ]
            perto = [x for x in perto if x[0] <= raio]
            if perto:
                bitola = min(perto, key=lambda x: x[0])[1]
        k = (e.camada, bitola or "não informada")
        d = dutos.setdefault(k, {"camada": k[0], "bitola": k[1], "comprimento_m": 0.0, "segmentos": 0})
        d["comprimento_m"] += analise.em_metros(comp)
        d["segmentos"] += 1
    lista_dutos = sorted(dutos.values(), key=lambda d: (d["camada"], d["bitola"]))
    for d in lista_dutos:
        d["comprimento_m"] = round(d["comprimento_m"], 2)
    avisos = list(analise.avisos)
    if aproximados:
        avisos.append(f"{aproximados} eletroduto(s) em SPLINE/ELIPSE medidos de forma aproximada")
    if not analise.lineares:
        avisos.append("nenhuma linha em camada de eletroduto (regex da categoria 'eletroduto' do catálogo)")
    nao_class = sum(g["quantidade"] for g in analise.classificacao.nao_classificados)
    r = {
        "unidades": analise.unidade,
        "fator_para_metros": analise.fator_m,
        "por_categoria": sorted(cats.values(), key=lambda c: (-c["quantidade"], c["categoria"])),
        "por_bloco": [{"bloco": b, "categoria": c, "quantidade": n}
                      for (b, c), n in sorted(blocos.items(), key=lambda kv: (-kv[1], kv[0]))],
        "por_camada": [{"camada": c, "quantidade": n} for c, n in sorted(camadas.items(), key=lambda kv: (-kv[1], kv[0]))],
        "eletrodutos": lista_dutos,
        "eletroduto_total_m": round(sum(d["comprimento_m"] for d in lista_dutos), 2),
        "blocos_nao_classificados": nao_class,
        "insercoes_ignoradas": analise.classificacao.ignorados,
        "avisos": avisos,
    }
    if incluir_fiacao:
        r["fiacao_estimada"] = fiacao_estimada(analise, ajustes)
    return r


def para_csv(q: dict) -> str:
    """CSV para Excel pt-BR: ';' como separador, vírgula decimal. Devolve texto (grave com BOM utf-8-sig)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(["QUANTITATIVO ELÉTRICO"])
    w.writerow(["Unidades do desenho", q.get("unidades", "")])
    w.writerow([])
    w.writerow(["Símbolos por categoria"])
    w.writerow(["Categoria", "Descrição", "Quantidade"])
    for c in q["por_categoria"]:
        w.writerow([c["categoria"], c["nome"], c["quantidade"]])
    w.writerow([])
    w.writerow(["Símbolos por bloco"])
    w.writerow(["Bloco", "Categoria", "Quantidade"])
    for b in q["por_bloco"]:
        w.writerow([b["bloco"], b["categoria"], b["quantidade"]])
    w.writerow([])
    w.writerow(["Símbolos por camada"])
    w.writerow(["Camada", "Quantidade"])
    for c in q["por_camada"]:
        w.writerow([c["camada"], c["quantidade"]])
    w.writerow([])
    w.writerow(["Eletrodutos"])
    w.writerow(["Camada", "Bitola", "Comprimento (m)", "Segmentos"])
    for d in q["eletrodutos"]:
        w.writerow([d["camada"], d["bitola"], formatar_br(d["comprimento_m"]), d["segmentos"]])
    w.writerow(["Total", "", formatar_br(q["eletroduto_total_m"]), ""])
    fi = q.get("fiacao_estimada")
    if fi:
        w.writerow([])
        w.writerow(["Fiação estimada (grosseira)"])
        w.writerow(["Seção (mm²)", "Cabo (m)"])
        for s, m in fi["por_secao_m"].items():
            w.writerow([s.replace(".", ","), formatar_br(m, 1)])
    if q.get("avisos"):
        w.writerow([])
        w.writerow(["Avisos"])
        for a in q["avisos"]:
            w.writerow([a])
    return buf.getvalue()


def quadro_para_csv(qc: dict) -> str:
    """Quadro de cargas em CSV pt-BR (uma tabela por quadro)."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for qd in qc["quadros"]:
        fases = qd["fases_disponiveis"]
        w.writerow([f"QUADRO DE CARGAS - {qd['quadro']}"])
        w.writerow(["Circuito", "Descrição", "Pontos", "Potência (VA)", "Potência (W)", "Tensão (V)", "Fases",
                    "Corrente (A)", "Disjuntor (A)", "Seção (mm²)", *[f"Fase {f} (VA)" for f in fases]])
        for c in qd["circuitos"]:
            por_fase = [formatar_br(c["potencia_va"] / len(c["fases"]), 0) if f in c["fases"] else "" for f in fases]
            w.writerow([c["circuito"], c["descricao"], c["pontos"], formatar_br(c["potencia_va"], 0),
                        formatar_br(c["potencia_w"], 0), formatar_br(c["tensao_v"], 0), "+".join(c["fases"]),
                        formatar_br(c["corrente_a"]), formatar_br(c["disjuntor_a"], 0) if c["disjuntor_a"] else "",
                        formatar_br(c["secao_mm2"], 1) if c["secao_mm2"] else "", *por_fase])
        t = qd["totais"]
        w.writerow(["Total", "", "", formatar_br(t["potencia_instalada_va"], 0), formatar_br(t["potencia_instalada_w"], 0),
                    "", "", "", "", "", *[formatar_br(t["por_fase_va"][f], 0) for f in fases]])
        w.writerow(["Desequilíbrio (%)", formatar_br(t["desequilibrio_pct"], 1)])
        w.writerow([])
    return buf.getvalue()
