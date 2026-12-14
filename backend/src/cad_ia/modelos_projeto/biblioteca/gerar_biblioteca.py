"""Gera `biblioteca.json` e `biblioteca.dxf` a partir de `definicoes.py` (determinístico).

    uv run python -m cad_ia.modelos_projeto.biblioteca.gerar_biblioteca

O DXF serve para abrir a biblioteca em qualquer CAD (blocos, camadas, tipos de linha e uma prancha de
conferência no model space, em mm de papel). O programa lê só o JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf

from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto.biblioteca import definicoes as D

VERSAO = 1


def montar() -> dict:
    lista = []
    for it in D.itens():
        it = json.loads(json.dumps(it))  # cópia profunda
        if it["classe"] == "simbolo":
            it["caixa"] = B.caixa_primitivas(it["primitivas"])
            x0, y0, x1, y1 = it["caixa"]
            for p in it["portas"]:
                px, py = p["p"]
                if not (x0 - 1e-9 <= px <= x1 + 1e-9 and y0 - 1e-9 <= py <= y1 + 1e-9):
                    raise ValueError(f"{it['id']}: porta {p['id']} fora da caixa")
        lista.append(it)
    return {
        "versao": VERSAO,
        "aviso": B.AVISO_NORMA,
        "origem": "Desenhada do zero para este programa com linhas, arcos, círculos e sólidos; sem cópia de normas "
                  "(ABNT/IEC) nem de bibliotecas de terceiros.",
        "unidade_simbolo": "1 = tamanho nominal do símbolo (tamanho_mm de papel); origem no centro",
        "regra_escala": "tamanho no desenho = tamanho_mm x fator (unidades do desenho por mm de papel)",
        "tipos_linha": D.TIPOS_LINHA,
        "itens": lista,
    }


def _dxf(dados: dict) -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2018", setup=True, units=4)  # mm de papel
    for nome, d in D.TIPOS_LINHA.items():
        if d["padrao_mm"]:
            B.criar_tipo_linha(doc, nome, 1.0)
    msp = doc.modelspace()
    simbolos = [i for i in dados["itens"] if i["classe"] == "simbolo"]
    percursos = [i for i in dados["itens"] if i["classe"] == "percurso"]
    passo = 22.0
    for n, it in enumerate(simbolos):
        B._cor_camada(doc, it["camada"], it["cor"])
        blk = doc.blocks.new(it["bloco"])
        B.desenhar_bloco(blk, it)
        x, y = (n % 8) * passo, -(n // 8) * passo
        ins = msp.add_blockref(it["bloco"], (x, y), dxfattribs={"layer": it["camada"], "xscale": it["tamanho_mm"],
                                                                  "yscale": it["tamanho_mm"], "zscale": it["tamanho_mm"]})
        ins.add_auto_attribs({a["tag"]: a["padrao"] for a in it["atributos"]})
        msp.add_text(it["nome"], height=1.4, dxfattribs={"layer": "0"}).set_placement((x, y - 9), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    y0 = -(len(simbolos) // 8 + 2) * passo
    for k, it in enumerate(percursos):
        w = it["largura_mm"] / 10 or 0  # só para a prancha: largura exibida em mm de papel
        yc = y0 - k * 18
        for p in it["perfil"]:
            B._cor_camada(doc, p["camada"], p["cor"])
            msp.add_line((0, yc + p["fator"] * w / 2), (60, yc + p["fator"] * w / 2),
                         dxfattribs={"layer": p["camada"], "linetype": p["tipo_linha"]})
        msp.add_text(it["nome"], height=1.4, dxfattribs={"layer": "0"}).set_placement((70, yc), align=ezdxf.enums.TextEntityAlignment.LEFT)
    return doc


def escrever(pasta: Path = B.PASTA) -> None:
    dados = montar()
    (pasta / "biblioteca.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    doc = _dxf(dados)
    antes = ezdxf.options.write_fixed_meta_data_for_testing
    ezdxf.options.write_fixed_meta_data_for_testing = True
    try:
        doc.saveas(pasta / "biblioteca.dxf")
    finally:
        ezdxf.options.write_fixed_meta_data_for_testing = antes
    B.carregar.cache_clear()


if __name__ == "__main__":
    escrever()
    print("biblioteca gerada em", B.PASTA)
