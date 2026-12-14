"""Conferência e geração da legenda a partir dos modelos do projeto."""

from __future__ import annotations

import re

from cad_ia.eletrica.catalogo import camada_ignorada
from cad_ia.eletrica.texto import normalizar
from cad_ia.modelos import BlocoInfo, NovaEntidade, OpAdicionar, OpModificar
from cad_ia.modelos_projeto import sugestao as S
from cad_ia.modelos_projeto.esquema import ModeloPercurso, ModeloSimbolo

_RE_LEGENDA = re.compile(r"\bLEGENDA|\bLEGEND\b|\bSIMBOLOGIA|\bCONVENC")


def localizar_legenda(doc, indice) -> dict:
    """{existe, handles:set, caixa:[...]|None, camadas:[...]}: grupo 'legenda' do índice e/ou camadas de legenda."""
    handles: set[str] = set()
    caixa = None
    camadas: set[str] = set()
    if indice is not None:
        for g in indice.grupos:
            if g.tipo == "legenda":
                handles |= set(g.handles)
                caixa = _unir(caixa, g.caixa)
    por_camada: set[str] = set()
    for h, e in doc.entidades_msp.items():
        c = e.dxf.get("layer", "0")
        if _RE_LEGENDA.search(normalizar(c)):
            por_camada.add(h)
            camadas.add(c)
    handles |= por_camada
    if caixa is None and por_camada:
        cx = [doc.caixa_de(h) for h in por_camada if doc.caixa_de(h)]
        if cx:
            cand = [min(c[0] for c in cx), min(c[1] for c in cx), max(c[2] for c in cx), max(c[3] for c in cx)]
            ext = doc.extensao()
            if ext and (cand[2] - cand[0]) * (cand[3] - cand[1]) <= 0.3 * (ext.x1 - ext.x0) * (ext.y1 - ext.y0):
                caixa = cand
    if caixa is not None:
        dentro, _ = doc.consultar(caixa, limite=None, precisa=False)
        for h in dentro:
            c = doc.caixa_de(h)
            if c and c[0] >= caixa[0] - 1e-9 and c[1] >= caixa[1] - 1e-9 and c[2] <= caixa[2] + 1e-9 and c[3] <= caixa[3] + 1e-9:
                handles.add(h)
    return {"existe": bool(handles), "handles": handles, "caixa": caixa, "camadas": sorted(camadas)}


def _unir(a, b):
    b = list(b)
    if a is None:
        return b
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def conferir(doc, modelos: list, indice, catalogo, ajustes=None) -> dict:
    """Legenda x desenho x modelos. `modelos` = os confirmados/manuais."""
    leg = localizar_legenda(doc, indice)
    excl = leg["handles"]
    usados = S.blocos_usados(doc, catalogo, ajustes, excl)
    simbolos = [m for m in modelos if isinstance(m, ModeloSimbolo)]
    percursos = [m for m in modelos if isinstance(m, ModeloPercurso)]
    cobertos = {m.bloco.casefold() for m in simbolos}
    sem_modelo = [{"bloco": u["nome"], "tipo": u["categoria"].nome, "quantidade": len(u["grupo"])}
                  for k, u in usados.items() if k not in cobertos]
    papeis = {c.nome.casefold(): c.papel for c in (indice.camadas if indice else [])}
    camadas_pc = {p.camada.casefold() for m in percursos for p in m.perfil}
    cont_linhas: dict[str, int] = {}
    for t in S.varrer(doc).tracos:
        if t.handle in excl or camada_ignorada(t.camada, catalogo):
            continue
        if S.tipo_percurso_da_camada(t.camada, papeis.get(t.camada.casefold(), "")):
            cont_linhas[t.camada] = cont_linhas.get(t.camada, 0) + 1
    sem_modelo += [{"camada": c, "tipo": "percurso", "quantidade": n}
                   for c, n in cont_linhas.items() if c.casefold() not in camadas_pc]
    sem_ocorrencia = [{"id": m.id, "nome": m.nome} for m in modelos
                      if not S.ocorrencias(doc, m, catalogo, excl)]
    r: dict = {"legenda": {"existe": leg["existe"], "caixa": leg["caixa"], "camadas": leg["camadas"]},
               "usados_sem_modelo": sem_modelo, "modelos_sem_ocorrencia": sem_ocorrencia,
               "na_legenda_nao_usados": [], "usados_fora_da_legenda": []}
    msgs: list[str] = []
    if sem_modelo:
        msgs.append("Estes itens aparecem no desenho mas ainda não têm modelo confirmado: "
                    + "; ".join(x.get("bloco") or x["camada"] for x in sem_modelo) + ".")
    if sem_ocorrencia:
        msgs.append("Estes modelos não aparecem em lugar nenhum do desenho: " + "; ".join(x["nome"] for x in sem_ocorrencia) + ".")
    if leg["existe"]:
        na_leg_blocos = {i.nome.casefold(): i.nome for i in S.varrer(doc).insercoes if i.handle in excl}
        na_leg_camadas = {t.camada.casefold() for t in S.varrer(doc).tracos if t.handle in excl}
        na_leg_camadas |= {t.camada.casefold() for t in S.varrer(doc).tracos if t.handle in excl}
        for k, nome in na_leg_blocos.items():
            usado_aqui = any(i.nome.casefold() == k and i.handle not in excl and not camada_ignorada(i.camada, catalogo)
                             for i in S.varrer(doc).insercoes)
            if not usado_aqui:
                r["na_legenda_nao_usados"].append({"bloco": nome})
        for k, u in usados.items():
            if k not in na_leg_blocos:
                r["usados_fora_da_legenda"].append({"bloco": u["nome"], "tipo": u["categoria"].nome, "quantidade": len(u["grupo"])})
        for c in cont_linhas:
            if c.casefold() not in na_leg_camadas:
                r["usados_fora_da_legenda"].append({"camada": c, "tipo": "percurso", "quantidade": cont_linhas[c]})
        if r["na_legenda_nao_usados"]:
            msgs.append("A legenda mostra itens que o desenho não usa: " + "; ".join(x["bloco"] for x in r["na_legenda_nao_usados"]) + ".")
        if r["usados_fora_da_legenda"]:
            msgs.append("O desenho usa itens que a legenda não mostra: "
                        + "; ".join(x.get("bloco") or x["camada"] for x in r["usados_fora_da_legenda"]) + ".")
        if not (sem_modelo or sem_ocorrencia or r["na_legenda_nao_usados"] or r["usados_fora_da_legenda"]):
            msgs.append("A legenda confere com o desenho e com os modelos.")
    else:
        msgs.append("O desenho ainda não tem legenda. Use 'Gerar legenda' para propor uma.")
    r["mensagens"] = msgs
    return r


def gerar(doc, modelos: list, ponto, indice, primeiro_novo: int = 0, titulo: str = "LEGENDA",
          caixas_extra: dict | None = None) -> tuple[list, list[str]]:
    """Operações da legenda com o canto superior esquerdo em `ponto`. Itens na camada de legenda do desenho
    (ou 'LEGENDA'), com a altura de texto típica do desenho."""
    if not modelos:
        raise ValueError("não há modelos confirmados para montar a legenda")
    leg = localizar_legenda(doc, indice)
    avisos = []
    camada = leg["camadas"][0] if leg["camadas"] else "LEGENDA"
    if leg["existe"]:
        avisos.append("o desenho já tem uma legenda; a nova será acrescentada ao lado: apague a antiga se não servir")
    alt = (indice.altura_texto if indice and indice.altura_texto else 0) or doc.altura_texto_tipica()
    caixas = {**(caixas_extra or {}), **{b.nome: b.caixa for b in doc.blocos()}}
    x0, y0 = float(ponto[0]), float(ponto[1])
    marg = alt
    ops: list = []
    n = primeiro_novo

    def add(ent):
        nonlocal n
        ops.append(OpAdicionar(entidade=ent))
        n += 1

    larg_simb = 4 * alt
    for m in modelos:
        if isinstance(m, ModeloSimbolo) and caixas.get(m.bloco):
            c = caixas[m.bloco]
            larg_simb = max(larg_simb, (c.x1 - c.x0) * abs(m.escala[0]))
    col_texto = x0 + marg + larg_simb + alt
    y = y0 - marg - 1.5 * alt
    add(NovaEntidade(tipo="TEXT", camada=camada, geometria={"ponto": [x0 + marg, y], "texto": titulo, "altura": 1.5 * alt}))
    y -= 1.5 * alt
    maior = len(titulo) * 1.5 * alt * 0.9
    for m in modelos:
        c = caixas.get(m.bloco) if isinstance(m, ModeloSimbolo) else None
        alt_simb = (c.y1 - c.y0) * abs(m.escala[1]) if c else 0
        passo = max(2.5 * alt, 1.3 * alt_simb)
        yc = y - passo / 2
        if isinstance(m, ModeloSimbolo):
            px, py = x0 + marg + larg_simb / 2, yc
            if c:
                px -= (c.x0 + c.x1) / 2 * m.escala[0]
                py -= (c.y0 + c.y1) / 2 * m.escala[1]
            vals = {t: a.exemplo for t, a in m.atributos.items()}
            add(NovaEntidade(tipo="INSERT", camada=camada, geometria={"ponto": [px, py]},
                             bloco=BlocoInfo(nome=m.bloco, atributos=vals, escala=m.escala, rotacao=0.0)))
        else:
            p = m.perfil[0]
            L = m.largura if m.largura else 0.0
            x_a, x_b = x0 + marg, x0 + marg + larg_simb
            for pf in m.perfil:
                yy = yc + pf.fator * L / 2
                add(NovaEntidade(tipo="LINE", camada=pf.camada, cor=pf.cor,
                                 geometria={"inicio": [x_a, yy], "fim": [x_b, yy]}))
                alt_m = {}
                if not pf.tipo_linha_da_camada:
                    alt_m["tipo_linha"] = pf.tipo_linha
                if pf.espessura is not None:
                    alt_m["espessura"] = pf.espessura
                if alt_m:
                    ops.append(OpModificar(handle=f"novo-{n}", alteracoes=alt_m))
        texto = m.nome + (f" - {m.descricao}" if m.descricao else "")
        maior = max(maior, len(texto) * alt * 0.9)
        add(NovaEntidade(tipo="TEXT", camada=camada, geometria={"ponto": [col_texto, yc - alt / 2], "texto": texto, "altura": alt}))
        y -= passo
    x1 = col_texto + maior + marg
    y1 = y - marg
    add(NovaEntidade(tipo="LWPOLYLINE", camada=camada,
                     geometria={"pontos": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "fechada": True}))
    return ops, avisos
