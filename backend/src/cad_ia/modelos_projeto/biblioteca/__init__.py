"""Biblioteca padrão de modelos do programa (símbolos e percursos embutidos).

Fonte: `definicoes.py` -> `gerar_biblioteca.py` -> `biblioteca.json` (lido aqui) e `biblioteca.dxf` (para abrir
em qualquer CAD). A simbologia é "convenção usual de mercado", NÃO certificação de conformidade com norma:
confira com o padrão exigido pelo cliente/concessionária.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from ezdxf.enums import TextEntityAlignment

PASTA = Path(__file__).resolve().parent
ARQUIVO_JSON = PASTA / "biblioteca.json"
ARQUIVO_DXF = PASTA / "biblioteca.dxf"
PREFIXO_BLOCO = "CADIA_"
PREFIXO_ID = "prog:"
AVISO_NORMA = ("Simbologia na convenção usual de mercado, derivada da prática de projetos elétricos prediais "
               "brasileiros; não é certificação de conformidade com norma. Confira com o padrão exigido pelo "
               "cliente ou pela concessionária.")


@lru_cache(maxsize=1)
def carregar() -> dict:
    return json.loads(ARQUIVO_JSON.read_text(encoding="utf-8"))


def itens() -> list[dict]:
    return carregar()["itens"]


def item(item_id: str) -> dict | None:
    i = str(item_id or "")
    if i.startswith(PREFIXO_ID):
        i = i[len(PREFIXO_ID):]
    return next((x for x in itens() if x["id"] == i), None)


def eh_do_programa(mid: str | None) -> bool:
    return bool(mid) and str(mid).startswith(PREFIXO_ID)


def tipos_linha() -> dict:
    return carregar()["tipos_linha"]


# ---------------------------------------------------------------- caixa e desenho no bloco


def caixa_primitivas(prims: list[dict]) -> list[float]:
    """[x0, y0, x1, y1] da geometria (texto estimado: largura 0,6 x altura por letra)."""
    xs: list[float] = []
    ys: list[float] = []
    for p in prims:
        t = p["t"]
        if t in ("linha", "poli", "solido"):
            xs += [q[0] for q in p["p"]]
            ys += [q[1] for q in p["p"]]
        elif t in ("circulo", "disco"):
            xs += [p["c"][0] - p["r"], p["c"][0] + p["r"]]
            ys += [p["c"][1] - p["r"], p["c"][1] + p["r"]]
        elif t == "arco":
            a0, a1 = p["a0"], p["a1"]
            if a1 < a0:
                a1 += 360
            angs = [a0, a1] + [k for k in (0, 90, 180, 270, 360, 450) if a0 < k < a1]
            for a in angs:
                xs.append(p["c"][0] + p["r"] * math.cos(math.radians(a)))
                ys.append(p["c"][1] + p["r"] * math.sin(math.radians(a)))
        elif t == "texto":
            w = 0.6 * p["h"] * len(p["s"])
            xs += [p["p"][0] - w / 2, p["p"][0] + w / 2]
            ys += [p["p"][1] - p["h"] / 2, p["p"][1] + p["h"] / 2]
    return [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]


def desenhar_bloco(blk, it: dict) -> None:
    """Desenha o símbolo `it` no bloco ezdxf `blk` (camada 0, cor da camada do INSERT) + ATTDEFs."""
    for p in it["primitivas"]:
        t = p["t"]
        if t == "linha":
            blk.add_line(p["p"][0], p["p"][1])
        elif t == "poli":
            blk.add_lwpolyline(p["p"], close=p["fechada"])
        elif t == "circulo":
            blk.add_circle(p["c"], p["r"])
        elif t == "arco":
            blk.add_arc(p["c"], p["r"], p["a0"], p["a1"])
        elif t == "solido":
            blk.add_solid(_ordem_solido(p["p"]))
        elif t == "disco":
            n = 12
            c, r = p["c"], p["r"]
            pts = [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
            for k in range(n):
                blk.add_solid([tuple(c), pts[k], pts[(k + 1) % n]])
        elif t == "texto":
            blk.add_text(p["s"], height=p["h"]).set_placement(p["p"], align=TextEntityAlignment.MIDDLE_CENTER)
    for a in it.get("atributos", []):
        att = blk.add_attdef(a["tag"], insert=a["pos"], text=a["padrao"], height=a["altura"],
                             dxfattribs={"prompt": a.get("prompt") or a["tag"], "flags": 0 if a["visivel"] else 1})
        att.dxf.layer = "0"
        att.set_placement(a["pos"], align=TextEntityAlignment.MIDDLE_CENTER if a.get("alinhar") == "centro"
                          else TextEntityAlignment.MIDDLE_LEFT)


def _ordem_solido(pts: list) -> list:
    """SOLID liga os vértices em ordem 0,1,3,2: reordena o contorno de 4 pontos."""
    if len(pts) == 4:
        return [pts[0], pts[1], pts[3], pts[2]]
    return pts


def _cor_camada(doc, nome: str, cor: int | None) -> None:
    if nome not in doc.layers:
        doc.layers.add(nome, color=cor or 7)


def criar_tipo_linha(doc, nome: str, fator: float) -> bool:
    """Cria o tipo de linha `nome` (padrão em mm de papel x `fator`) se o desenho não tiver. True se criou."""
    if nome.casefold() in {lt.dxf.name.casefold() for lt in doc.linetypes}:
        return False
    d = tipos_linha().get(nome)
    if d is None or not d["padrao_mm"]:
        return False
    elementos = [round(v * fator, 6) for v in d["padrao_mm"]]
    doc.linetypes.add(nome, pattern=[round(sum(abs(v) for v in elementos), 6), *elementos], description=d["descricao"])
    return True


def importar_no_desenho(doc, ids: list[str], fator: float, camadas: dict[str, int] | None = None) -> tuple[list[str], list[str]]:
    """Traz para `doc` (ezdxf.Drawing privado) os blocos, tipos de linha e camadas dos itens. Idempotente: o que
    já existe não é refeito. Devolve (resumo do que criou, nomes dos blocos criados ou já presentes)."""
    resumo: list[str] = []
    for mid in ids:
        it = item(mid)
        if it is None:
            raise ValueError(f"item da biblioteca inexistente: {mid}")
        if it["classe"] == "simbolo":
            if it["bloco"] not in doc.blocks:
                blk = doc.blocks.new(it["bloco"])
                desenhar_bloco(blk, it)
                resumo.append(f"bloco {it['bloco']} criado ({it['nome']})")
        else:
            for tl in dict.fromkeys(p["tipo_linha"] for p in it["perfil"]):
                if criar_tipo_linha(doc, tl, fator):
                    resumo.append(f"tipo de linha {tl} criado")
    for nome, cor in (camadas or {}).items():
        if nome not in doc.layers:
            doc.layers.add(nome, color=cor or 7)
            resumo.append(f"camada {nome} criada")
    return resumo, [i for i in ids]


# ---------------------------------------------------------------- miniatura (SVG, sem depender do desenho)


def _hex_aci(cor: int | None) -> str:
    from ezdxf import colors

    if not cor or cor in (7, 256):
        return "#1f2937"
    r, g, b = colors.aci2rgb(cor)
    return f"#{r:02x}{g:02x}{b:02x}"


def svg_miniatura(it: dict, lado: int = 96) -> str:
    """SVG do item (símbolo ou perfil do percurso), fundo transparente, traço escuro."""
    traco = "#1f2937"
    f = 'fill="none" stroke="{}" stroke-width="{}" stroke-linecap="round" stroke-linejoin="round"'
    corpo: list[str] = []
    if it["classe"] == "simbolo":
        x0, y0, x1, y1 = caixa_primitivas(it["primitivas"])
        m = 0.12 * max(x1 - x0, y1 - y0)
        vx, vy, vw, vh = x0 - m, -y1 - m, (x1 - x0) + 2 * m, (y1 - y0) + 2 * m
        sw = 0.045 * max(vw, vh) / 1.1
        fino = f.format(traco, f"{sw:.4f}")
        cheio = f'fill="{traco}" stroke="{traco}" stroke-width="{sw / 2:.4f}" stroke-linejoin="round"'
        for p in it["primitivas"]:
            t = p["t"]
            if t == "linha":
                (a, b), (c, d) = p["p"]
                corpo.append(f'<line x1="{a}" y1="{-b}" x2="{c}" y2="{-d}" {fino}/>')
            elif t == "poli":
                pts = " ".join(f"{q[0]},{-q[1]}" for q in p["p"])
                corpo.append(f'<{"polygon" if p["fechada"] else "polyline"} points="{pts}" {fino}/>')
            elif t == "circulo":
                corpo.append(f'<circle cx="{p["c"][0]}" cy="{-p["c"][1]}" r="{p["r"]}" {fino}/>')
            elif t == "arco":
                cx, cy, r = p["c"][0], p["c"][1], p["r"]
                a0, a1 = math.radians(p["a0"]), math.radians(p["a1"])
                if a1 < a0:
                    a1 += 2 * math.pi
                largo = 1 if (a1 - a0) > math.pi else 0
                xa, ya = cx + r * math.cos(a0), -(cy + r * math.sin(a0))
                xb, yb = cx + r * math.cos(a1), -(cy + r * math.sin(a1))
                corpo.append(f'<path d="M{xa:.4f},{ya:.4f} A{r},{r} 0 {largo} 0 {xb:.4f},{yb:.4f}" {fino}/>')
            elif t == "solido":
                pts = " ".join(f"{q[0]},{-q[1]}" for q in p["p"])
                corpo.append(f'<polygon points="{pts}" {cheio}/>')
            elif t == "disco":
                corpo.append(f'<circle cx="{p["c"][0]}" cy="{-p["c"][1]}" r="{p["r"]}" fill="{traco}"/>')
            elif t == "texto":
                corpo.append(f'<text x="{p["p"][0]}" y="{-p["p"][1]}" font-size="{p["h"] * 1.25}" text-anchor="middle" '
                             f'dominant-baseline="central" font-family="sans-serif" fill="{traco}">{p["s"]}</text>')
    else:
        vx, vy, vw, vh = 0, 0, 120, 40
        esp = 10 if it["largura_mm"] else 0
        for ln in it["perfil"]:
            y = 20 - ln["fator"] * esp
            tl = ln["tipo_linha"]
            pad = tipos_linha().get(tl, {"padrao_mm": []})["padrao_mm"]
            dash = ""
            if pad:
                dash = ' stroke-dasharray="' + " ".join(str(max(abs(v), 0.01) * 2.4 if v != 0 else 0.01) for v in pad) + '"'
            corpo.append(f'<line x1="6" y1="{y}" x2="114" y2="{y}" stroke="{_hex_aci(ln["cor"])}" stroke-width="2.2"{dash}/>')
        if it.get("tampa") == "reta" and esp:
            corpo.append(f'<line x1="6" y1="{20 - esp}" x2="6" y2="{20 + esp}" stroke="{_hex_aci(it["perfil"][0]["cor"])}" stroke-width="2.2"/>')
            corpo.append(f'<line x1="114" y1="{20 - esp}" x2="114" y2="{20 + esp}" stroke="{_hex_aci(it["perfil"][0]["cor"])}" stroke-width="2.2"/>')
    ancora = f'viewBox="{vx:.4f} {vy:.4f} {vw:.4f} {vh:.4f}"'
    largura = lado if it["classe"] == "simbolo" else lado * 1.25
    return (f'<svg xmlns="http://www.w3.org/2000/svg" {ancora} width="{largura:g}" height="{lado if it["classe"] == "simbolo" else lado * 0.4167:g}">'
            + "".join(corpo) + "</svg>")
