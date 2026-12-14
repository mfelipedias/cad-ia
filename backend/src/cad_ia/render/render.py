"""PNG de uma região da planta, em fundo branco (papel), com prévia da proposta e marcações.

Caminho principal: CADCraft CLI (`convert VERSAO.dxf saida.png --window ...`, Rust, rápido e
fiel) + pós-processamento para "papel" + sobreposição com Pillow. O CADCraft sempre gera
2400x1600 e encaixa a janela centralizada sem distorcer; por isso a janela pedida é ampliada para
3:2 e o mapeamento mundo→pixel é exato: px = (x - X0)·s, py = (Y1 - y)·s, s = 2400/(X1 - X0).

Reserva (CADCraft ausente ou com erro): desenho próprio com Pillow das entidades da região.
"""

from __future__ import annotations

import contextvars
import io
import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from ezdxf import path as ezpath
from ezdxf.colors import aci2rgb
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from cad_ia import config
from cad_ia.armazenamento import caminho_versao, dir_dados, obter_projeto, obter_proposta
from cad_ia.documento import abrir_documento
from cad_ia.documento.geometria import texto_puro
from cad_ia.modelos import Caixa, Marcacao, Proposta

log = logging.getLogger("cad_ia.render")

LARGURA_CADCRAFT, ALTURA_CADCRAFT = 2400, 1600
RAZAO = LARGURA_CADCRAFT / ALTURA_CADCRAFT

COR_ADICIONA = (0, 160, 40, 255)
COR_REMOVE = (225, 0, 0, 255)
COR_MODIFICA = (230, 160, 0, 255)
COR_ANTES = (150, 150, 150, 255)
COR_MARCACAO = (230, 0, 0, 255)

_FONTE = Path(__import__("matplotlib").get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
_FONTE_NEGRITO = _FONTE.with_name("DejaVuSans-Bold.ttf")


def _fonte(tamanho: float, negrito: bool = False) -> ImageFont.FreeTypeFont:
    tamanho = int(max(6, min(400, tamanho)))
    try:
        return ImageFont.truetype(str(_FONTE_NEGRITO if negrito else _FONTE), tamanho)
    except OSError:
        return ImageFont.load_default()


# ---------------------------------------------------------------- mapeamento


@dataclass
class Mapa:
    """Mundo → pixel da imagem final."""

    x0: float
    y1: float
    s: float  # pixels por unidade do desenho

    def px(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.x0) * self.s, (self.y1 - y) * self.s)


def _caixa_tupla(caixa: Any) -> tuple[float, float, float, float]:
    if isinstance(caixa, Caixa):
        c = (caixa.x0, caixa.y0, caixa.x1, caixa.y1)
    elif isinstance(caixa, dict):
        c = (caixa["x0"], caixa["y0"], caixa["x1"], caixa["y1"])
    else:
        c = tuple(caixa)
    x0, y0, x1, y1 = (float(v) for v in c)
    x0, x1 = min(x0, x1), max(x0, x1)
    y0, y1 = min(y0, y1), max(y0, y1)
    if x1 - x0 <= 1e-9 and y1 - y0 <= 1e-9:
        x0, x1, y0, y1 = x0 - 0.5, x1 + 0.5, y0 - 0.5, y1 + 0.5
    elif x1 - x0 <= 1e-9:
        m = (y1 - y0) / 2
        x0, x1 = x0 - m, x1 + m
    elif y1 - y0 <= 1e-9:
        m = (x1 - x0) / 2
        y0, y1 = y0 - m, y1 + m
    return x0, y0, x1, y1


def _janela_3x2(c: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = c
    w, h = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if w / h > RAZAO:
        h = w / RAZAO
    else:
        w = h * RAZAO
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


# ---------------------------------------------------------------- CADCraft


def _cadcraft() -> Path | None:
    caminho = Path(os.environ.get("CAD_IA_CADCRAFT_CLI") or config.CADCRAFT_CLI)
    if os.environ.get("CAD_IA_RENDER") == "pillow":
        return None
    return caminho if caminho.exists() and os.access(caminho, os.X_OK) else None


def _cor_fundo(img: Image.Image) -> np.ndarray:
    """Cor de fundo = cor mais frequente (numa miniatura, sem suavização)."""
    a = np.asarray(img.convert("RGB").resize((300, 200), Image.NEAREST)).reshape(-1, 3)
    cores, contagem = np.unique(a, axis=0, return_counts=True)
    return cores[int(contagem.argmax())].astype(np.float32) / 255.0


def _papel(img: Image.Image, fundo: np.ndarray | None = None) -> Image.Image:
    """Fundo escuro do CADCraft → papel branco.

    Cada pixel é tratado como mistura do fundo B com uma "tinta" F: P = B + a·(F − B). A tinta é
    o ponto mais extremo do cubo RGB na direção P − B (cores ACI são saturadas), e `a` a
    cobertura (antisserrilhado). A tinta vai para uma versão de papel (branco/cinza invertidos,
    cores claras escurecidas) e é misturada sobre o branco com a mesma cobertura.
    """
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    if fundo is None:
        fundo = _cor_fundo(img)
    saida = np.full(a.shape, 255, dtype=np.uint8)
    mascara = np.abs(a - fundo).max(axis=2) > 0.012  # só os pixels com tinta (poucos)
    if not mascara.any():
        return Image.fromarray(saida, "RGB")
    v = a[mascara] - fundo  # (n, 3)
    with np.errstate(divide="ignore", invalid="ignore"):
        t_pos = np.where(v > 1e-4, (1.0 - fundo) / v, np.inf)
        t_neg = np.where(v < -1e-4, fundo / -v, np.inf)
    t = np.minimum(t_pos, t_neg).min(axis=1)
    t = np.where(np.isfinite(t) & (t > 0), t, 1.0)
    cobertura = np.clip(1.0 / t, 0.0, 1.0)[:, None] ** 0.6  # reforça traços finos
    tinta = np.clip(fundo + v * t[:, None], 0.0, 1.0)
    mx, mn = tinta.max(axis=1), tinta.min(axis=1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
    # cinzas: inverte (branco → preto); cores: escurece até luminância <= 0,45
    lum = tinta @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    k = np.minimum(1.0, 0.45 / np.maximum(lum, 1e-6))[:, None]
    w = np.clip((sat - 0.15) / 0.25, 0.0, 1.0)[:, None]
    tinta_papel = (1.0 - tinta) * (1 - w) + tinta * k * w
    out = (1 - cobertura) + tinta_papel * cobertura
    saida[mascara] = np.clip(out * 255 + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(saida, "RGB")


class _PlantaGrande(RuntimeError):
    """Planta grande demais para o CADCraft; vai direto para o desenho próprio, sem aviso."""


# Arquivos em que o CADCraft estourou o tempo: não insiste (cada tentativa custava 60 s).
_CADCRAFT_LENTO: set[tuple[str, int]] = set()


def _cadcraft_max_bytes() -> int:
    return int(float(os.environ.get("CAD_IA_RENDER_CADCRAFT_MAX_MB", "12")) * 1024 * 1024)


def _render_cadcraft(dxf: Path, janela: tuple[float, float, float, float]) -> Image.Image:
    exe = _cadcraft()
    if exe is None:
        raise RuntimeError("CADCraft indisponível")
    st = dxf.stat()
    chave = (str(dxf), st.st_mtime_ns)
    if st.st_size > _cadcraft_max_bytes() or chave in _CADCRAFT_LENTO:
        # O CADCraft relê o arquivo inteiro a cada imagem: em plantas grandes passa de 60 s.
        raise _PlantaGrande()
    tmpdir = dir_dados() / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmpdir, prefix="render-") as d:
        saida = Path(d) / "r.png"
        janela_txt = ",".join(f"{v:.9g}" for v in janela)
        cmd = [str(exe), "convert", str(dxf), str(saida), f"--window={janela_txt}"]
        env = dict(os.environ, CADCRAFT_CONFIG_DIR="")
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=25, env=env)
        except subprocess.TimeoutExpired:
            _CADCRAFT_LENTO.add(chave)
            raise
        if proc.returncode != 0 or not saida.is_file():
            raise RuntimeError(f"CADCraft falhou ({proc.returncode}): {proc.stderr.decode(errors='replace')[:300]}")
        img = Image.open(saida)
        img.load()
    if img.size != (LARGURA_CADCRAFT, ALTURA_CADCRAFT):
        raise RuntimeError(f"CADCraft devolveu tamanho inesperado {img.size}")
    return img


# ---------------------------------------------------------------- traços de entidades (Pillow)


def _rgba(cor_aci: int | None) -> tuple[int, int, int, int]:
    if cor_aci is None or cor_aci in (0, 7, 256) or not 1 <= cor_aci <= 255:
        return (20, 20, 20, 255)
    r, g, b = aci2rgb(cor_aci)
    lum = (max(r, g, b) + min(r, g, b)) / 510
    if lum > 0.45:  # escurece para o papel
        f = 0.45 / lum
        r, g, b = int(r * f), int(g * f), int(b * f)
    return (r, g, b, 255)


@dataclass
class Texto:
    x: float
    y: float
    altura: float
    rotacao: float
    texto: str
    halign: int = 0  # 0 esquerda, 1 centro, 2 direita
    valign: int = 0  # 0 base, 1 baixo, 2 meio, 3 topo


# Teto de entidades virtuais por desenho de imagem: blocos aninhados com muitas inserções (ou um
# MINSERT enorme) num DXF de terceiro explodiriam em N^profundidade entidades no processo principal.
ORCAMENTO_VIRTUAIS = int(os.environ.get("CAD_IA_RENDER_MAX_VIRTUAIS", "3000000"))
_gasto = [0]


def _tracos(e, tol: float, profundidade: int = 0) -> tuple[list[list[tuple[float, float]]], list[Texto]]:
    """Polilinhas (mundo) e textos de uma entidade; blocos e cotas são explodidos."""
    linhas: list[list[tuple[float, float]]] = []
    textos: list[Texto] = []
    t = e.dxftype()
    if profundidade > 6 or _gasto[0] > ORCAMENTO_VIRTUAIS:
        return linhas, textos
    try:
        if t == "DIMENSION" and not e.dxf.get("geometry"):
            return _cota_sem_bloco(e)
        if t in ("INSERT", "DIMENSION", "LEADER", "MLEADER", "MULTILEADER", "ACAD_TABLE"):
            for ve in e.virtual_entities():
                _gasto[0] += 1
                if _gasto[0] > ORCAMENTO_VIRTUAIS:
                    break
                if ve.dxftype() == "ATTDEF":
                    continue
                l2, t2 = _tracos(ve, tol, profundidade + 1)
                linhas += l2
                textos += t2
            for a in ([] if e.dxf.handle in _SEM_ATRIBUTOS.get() else getattr(e, "attribs", [])):
                if not a.dxf.get("flags", 0) & 1:
                    _, t2 = _tracos(a, tol, profundidade + 1)
                    textos += t2
            return linhas, textos
        if t in ("TEXT", "ATTRIB"):
            d = e.dxf
            halign, valign = d.get("halign", 0), d.get("valign", 0)
            p = d.align_point if (halign or valign) and halign not in (3, 5) and d.hasattr("align_point") else d.insert
            if halign == 4:
                halign, valign = 1, 2
            elif halign in (3, 5):
                halign = 0
            textos.append(Texto(p[0], p[1], float(d.get("height", 1.0)), float(d.get("rotation", 0.0)), texto_puro(e), halign, valign))
            return linhas, textos
        if t == "MTEXT":
            d = e.dxf
            h = float(d.get("char_height", 1.0))
            ap = int(d.get("attachment_point", 1) or 1)
            rot = e.get_rotation()
            ins = d.insert
            linhas_txt = texto_puro(e).split("\n")
            n = len(linhas_txt)
            passo = h * 1.67
            topo = {0: 0.0, 1: n * passo / 2, 2: n * passo}[min((ap - 1) // 3, 2)]
            c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            for i, linha in enumerate(linhas_txt):
                dy = topo - h - i * passo
                textos.append(Texto(ins[0] - dy * s, ins[1] + dy * c, h, rot, linha, (ap - 1) % 3, 0))
            return linhas, textos
        if t == "POINT":
            p = e.dxf.location
            r = tol * 4
            return [[(p[0] - r, p[1]), (p[0] + r, p[1])], [(p[0], p[1] - r), (p[0], p[1] + r)]], []
        if t == "HATCH":
            for caminho in ezpath.from_hatch(e):
                pts = [(v.x, v.y) for v in caminho.flattening(tol)]
                if len(pts) > 1:
                    linhas.append(pts + [pts[0]])
            return linhas, textos
        caminho = ezpath.make_path(e)
        for sub in caminho.sub_paths() if caminho.has_sub_paths else [caminho]:
            pts = [(v.x, v.y) for v in sub.flattening(tol)]
            if len(pts) > 1:
                linhas.append(pts)
    except Exception as ex:  # entidade que não sabemos desenhar: ignora
        log.debug("não desenhei %s: %s", t, ex)
    return linhas, textos


def _cota_sem_bloco(e) -> tuple[list[list[tuple[float, float]]], list[Texto]]:
    """Cota ainda sem bloco *D (prévia): linhas de chamada, linha de cota e a medida."""
    from ezdxf.math import Vec3

    d = e.dxf
    tipo = int(d.get("dimtype", 0)) & 7
    base = Vec3(d.get("defpoint", (0, 0)))
    if tipo in (3, 4):
        p = Vec3(d.get("defpoint4", base))
        medida = (p - base).magnitude
        texto = f"{'R' if tipo == 4 else 'Ø'}{medida:.2f}"
        return [[(base.x, base.y), (p.x, p.y)]], [Texto(p.x, p.y, max(medida * 0.15, 1e-6), 0.0, texto, 0, 0)]
    p1, p2 = Vec3(d.get("defpoint2", base)), Vec3(d.get("defpoint3", base))
    direcao = Vec3.from_deg_angle(float(d.get("angle", 0.0))) if tipo == 0 else (p2 - p1).normalize()
    e1 = base + direcao * (p1 - base).dot(direcao)
    e2 = base + direcao * (p2 - base).dot(direcao)
    medida = (e2 - e1).magnitude
    meio = (e1 + e2) / 2
    linhas = [[(p1.x, p1.y), (e1.x, e1.y)], [(p2.x, p2.y), (e2.x, e2.y)], [(e1.x, e1.y), (e2.x, e2.y)]]
    altura = max(medida * 0.05, 1e-6)
    return linhas, [Texto(meio.x, meio.y + altura * 0.3, altura, direcao.angle_deg % 180, f"{medida:.2f}", 1, 0)]


def _tracejar(pts: list[tuple[float, float]], traco: float, vao: float) -> list[list[tuple[float, float]]]:
    saida: list[list[tuple[float, float]]] = []
    atual: list[tuple[float, float]] = []
    desenhando, resto = True, traco
    for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
        seg = math.hypot(xb - xa, yb - ya)
        pos = 0.0
        if desenhando and not atual:
            atual = [(xa, ya)]
        while seg - pos > resto:
            pos += resto
            f = pos / seg
            p = (xa + (xb - xa) * f, ya + (yb - ya) * f)
            if desenhando:
                atual.append(p)
                saida.append(atual)
                atual = []
            else:
                atual = [p]
            desenhando = not desenhando
            resto = traco if desenhando else vao
        resto -= seg - pos
        if desenhando:
            atual.append((xb, yb))
    if desenhando and len(atual) > 1:
        saida.append(atual)
    return saida


def _desenhar_texto(img: Image.Image, mapa: Mapa, t: Texto, cor, halo: bool = False, halo_px: int = 3) -> None:
    alt_px = t.altura * mapa.s
    if alt_px < 3 or not t.texto.strip():
        return
    fonte = _fonte(alt_px / 0.73)
    d0 = ImageDraw.Draw(img)
    l, top, r, b = d0.textbbox((0, 0), t.texto, font=fonte, anchor="ls")
    w, h = r - l, b - top
    if w <= 0 or h <= 0 or w > 8000 or h > 8000:
        return
    pad = 4 + (halo_px if halo else 0)
    camada = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    dc = ImageDraw.Draw(camada)
    base_x, base_y = pad - l, pad - top  # origem do texto (esquerda, linha de base) na camada
    if halo:
        dc.text((base_x, base_y), t.texto, font=fonte, fill=(255, 255, 255, 230), anchor="ls", stroke_width=halo_px, stroke_fill=(255, 255, 255, 230))
    dc.text((base_x, base_y), t.texto, font=fonte, fill=cor, anchor="ls")
    # âncora (pixel da camada) conforme o alinhamento
    ax = base_x + {0: 0, 1: w / 2, 2: w}.get(t.halign, 0)
    ay = base_y + {0: 0, 1: 0, 2: -alt_px / 2, 3: -alt_px}.get(t.valign, 0)
    if t.rotacao:
        cx, cy = camada.width / 2, camada.height / 2
        camada = camada.rotate(t.rotacao, expand=True, resample=Image.BICUBIC)
        ang = math.radians(t.rotacao)
        vx, vy = ax - cx, ay - cy
        ax = camada.width / 2 + vx * math.cos(ang) + vy * math.sin(ang)
        ay = camada.height / 2 - vx * math.sin(ang) + vy * math.cos(ang)
    px, py = mapa.px(t.x, t.y)
    img.alpha_composite(camada, (int(round(px - ax)), int(round(py - ay)))) if _dentro(img, px - ax, py - ay, camada) else None


def _dentro(img: Image.Image, x: float, y: float, camada: Image.Image) -> bool:
    return x < img.width and y < img.height and x + camada.width > 0 and y + camada.height > 0 and abs(x) < 20000 and abs(y) < 20000


def desenhar_entidades(
    img: Image.Image,
    mapa: Mapa,
    entidades: Iterable,
    cor=None,
    largura: float = 2,
    tracejado: bool = False,
) -> None:
    """Desenha entidades ezdxf por cima de `img` (RGBA). cor=None usa a cor ACI da entidade."""
    camada = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(camada)
    tol = 0.5 / mapa.s
    textos: list[tuple[Texto, Any]] = []
    _gasto[0] = 0
    for e in entidades:
        c = cor or _rgba(e.dxf.get("color", 256) if e.dxf.get("color", 256) not in (256, 0) else _cor_camada(e))
        linhas, txts = _tracos(e, tol)
        for pts in linhas:
            pix = [mapa.px(x, y) for x, y in pts]
            if tracejado:
                partes = _tracejar(pix, 6 * largura, 4 * largura)
            else:
                partes = [pix]
            for parte in partes:
                if len(parte) > 1:
                    draw.line(parte, fill=c, width=max(1, int(round(largura))), joint="curve")
        textos += [(t, c) for t in txts]
    for t, c in textos:
        _desenhar_texto(camada, mapa, t, c)
    img.alpha_composite(camada)


def _cor_camada(e) -> int:
    try:
        layer = e.doc.layers.get(e.dxf.layer)
        return abs(layer.dxf.color)
    except Exception:
        return 7


# ---------------------------------------------------------------- marcações


def _marcacoes(valor: Any) -> list[Marcacao]:
    if not valor:
        return []
    if isinstance(valor, (str, bytes)):
        valor = json.loads(valor)
    if isinstance(valor, dict):
        valor = [valor]
    saida = []
    for i, m in enumerate(valor):
        if isinstance(m, Marcacao):
            saida.append(m)
        else:
            m = dict(m)
            m.setdefault("id", f"m{i + 1}")
            saida.append(Marcacao.model_validate(m))
    return saida


def desenhar_marcacoes(img: Image.Image, mapa: Mapa, marcacoes: list[Marcacao]) -> None:
    camada = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(camada)
    lw = max(3, int(round(img.width / 400)))
    cor = COR_MARCACAO
    fonte = _fonte(max(14, img.width / 60), negrito=True)
    for m in marcacoes:
        pts = [mapa.px(p[0], p[1]) for p in m.pontos]
        if not pts:
            continue
        if m.tipo == "retangulo" and len(pts) >= 2:
            (xa, ya), (xb, yb) = pts[0], pts[-1]
            draw.rectangle([min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)], outline=cor, width=lw)
        elif m.tipo == "circulo" and len(pts) >= 2:
            (cx, cy), (qx, qy) = pts[0], pts[1]
            r = math.hypot(qx - cx, qy - cy)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=cor, width=lw)
        elif m.tipo == "elipse" and len(pts) >= 2:
            (xa, ya), (xb, yb) = pts[0], pts[-1]
            draw.ellipse([min(xa, xb), min(ya, yb), max(xa, xb), max(ya, yb)], outline=cor, width=lw)
        elif m.tipo == "seta" and len(pts) >= 2:
            (xa, ya), (xb, yb) = pts[0], pts[-1]
            draw.line([(xa, ya), (xb, yb)], fill=cor, width=lw)
            ang = math.atan2(yb - ya, xb - xa)
            tam = lw * 6
            for da in (2.6, -2.6):
                draw.line([(xb, yb), (xb + tam * math.cos(ang + da), yb + tam * math.sin(ang + da))], fill=cor, width=lw)
        elif m.tipo == "nuvem" and len(pts) >= 2:
            _nuvem(draw, pts, cor, lw)
        elif m.tipo == "livre" and len(pts) >= 2:
            draw.line(pts, fill=cor, width=lw, joint="curve")
        elif m.tipo != "texto" and len(pts) == 1:
            x, y = pts[0]
            draw.ellipse([x - lw * 2, y - lw * 2, x + lw * 2, y + lw * 2], outline=cor, width=lw)
        if m.texto:
            x, y = pts[0] if m.tipo != "seta" else pts[0]
            draw.text((x + lw * 2, y + lw * 2), m.texto, font=fonte, fill=cor, stroke_width=3, stroke_fill=(255, 255, 255, 255))
    img.alpha_composite(camada)


def _nuvem(draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], cor, lw: int) -> None:
    fechado = pts + [pts[0]]
    passo = max(12.0, lw * 6.0)
    for (xa, ya), (xb, yb) in zip(fechado, fechado[1:]):
        seg = math.hypot(xb - xa, yb - ya)
        if seg < 1e-6:
            continue
        n = max(1, int(seg // passo))
        for k in range(n):
            f0, f1 = k / n, (k + 1) / n
            x0, y0 = xa + (xb - xa) * f0, ya + (yb - ya) * f0
            x1, y1 = xa + (xb - xa) * f1, ya + (yb - ya) * f1
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            r = math.hypot(x1 - x0, y1 - y0) / 2
            ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
            draw.arc([cx - r, cy - r, cx + r, cy + r], ang + 180, ang + 360, fill=cor, width=lw)


# ---------------------------------------------------------------- prévia


# O valor novo de um atributo cai exatamente em cima do velho (que já está na imagem-base): sem apagar o
# velho, os dois se escreviam um por cima do outro e a prévia ficava ilegível ("99" sobre "1").
_SEM_ATRIBUTOS: contextvars.ContextVar[frozenset] = contextvars.ContextVar("sem_atributos", default=frozenset())


def _apagar_atributos_antigos(img: Image.Image, mapa: Mapa, base_ents: list) -> None:
    for e in base_ents:
        for a in getattr(e, "attribs", []):
            if a.dxf.get("flags", 0) & 1:
                continue
            _, textos = _tracos(a, 0.5 / mapa.s)
            for t in textos:
                _desenhar_texto(img, mapa, t, (255, 255, 255, 255), halo=True, halo_px=5)


def _atributos(e) -> dict[str, str]:
    try:
        return {str(a.dxf.get("tag", "")): str(a.dxf.get("text", "")) for a in getattr(e, "attribs", [])}
    except Exception:  # noqa: BLE001
        return {}


def _desenhar_previa(img: Image.Image, mapa: Mapa, proposta: Proposta, largura_px: int) -> None:
    from cad_ia.alteracoes import simular

    if not proposta.operacoes:
        return
    try:
        ap = simular(proposta)
    except Exception as e:
        log.warning("prévia não desenhada: %s", e)
        return
    lw = max(2, int(round(largura_px / 700)))
    base = ap.base
    # só o model space: o que está nas pranchas tem coordenadas de papel
    estado = {h: e for h, e in ap.estado.items() if base.tem(h)}
    removidas = [base.entidade_dxf(h) for h, e in estado.items() if e is None]
    antes = [base.entidade_dxf(h) for h, e in estado.items() if e is not None]
    depois = [e for e in estado.values() if e is not None]
    novas = [e for h, e in ap.novos.items() if e is not None and ap.layout_novos.get(h) is None]
    if antes:
        trocados = frozenset(
            h for h, e in estado.items()
            if e is not None and e.dxftype() == "INSERT" and _atributos(e) != _atributos(base.entidade_dxf(h))
        )
        if trocados:
            _apagar_atributos_antigos(img, mapa, [base.entidade_dxf(h) for h in trocados])
        token = _SEM_ATRIBUTOS.set(trocados)
        try:
            desenhar_entidades(img, mapa, antes, COR_ANTES, lw)
        finally:
            _SEM_ATRIBUTOS.reset(token)
    if removidas:
        desenhar_entidades(img, mapa, removidas, COR_REMOVE, lw, tracejado=True)
    if depois:
        desenhar_entidades(img, mapa, depois, COR_MODIFICA, lw + 1)
    if novas:
        desenhar_entidades(img, mapa, novas, COR_ADICIONA, lw + 1)


# ---------------------------------------------------------------- função pública


def renderizar(
    projeto_id: str,
    caixa: Caixa | tuple | dict,
    largura: int = 1600,
    proposta: Proposta | str | None = None,
    marcacoes: Any = None,
    versao: int | None = None,
) -> bytes:
    """PNG da `caixa` (coordenadas do desenho) com `largura` px, fundo branco.

    proposta: Proposta (ou id) cuja prévia é desenhada por cima (verde adiciona, vermelho
    tracejado remove, amarelo modifica, cinza = como era). Sem `versao`, usa a versão base da
    proposta (ou a atual). marcacoes: lista de Marcacao/dicts ou JSON (vermelho, como caneta).
    """
    if isinstance(proposta, str):
        proposta = obter_proposta(proposta) if proposta else None
    if versao is None:
        versao = proposta.versao_base if proposta is not None else obter_projeto(projeto_id).versao_atual
    c = _caixa_tupla(caixa)
    largura = int(max(64, min(4000, largura or 1600)))
    w, h = c[2] - c[0], c[3] - c[1]
    altura = int(round(largura * h / w))
    if altura > 4000:
        altura = 4000
        largura = max(64, int(round(altura * w / h)))
    altura = max(16, altura)
    s = largura / w
    mapa = Mapa(c[0], c[3], s)

    img: Image.Image | None = None
    janela = _janela_3x2(c)
    try:
        base = _render_cadcraft(caminho_versao(projeto_id, versao), janela)
        sc = LARGURA_CADCRAFT / (janela[2] - janela[0])
        recorte = (
            min(max(0.0, (c[0] - janela[0]) * sc), LARGURA_CADCRAFT),
            min(max(0.0, (janela[3] - c[3]) * sc), ALTURA_CADCRAFT),
            min(max(0.0, (c[2] - janela[0]) * sc), LARGURA_CADCRAFT),
            min(max(0.0, (janela[3] - c[1]) * sc), ALTURA_CADCRAFT),
        )
        fundo = _cor_fundo(base)
        base = base.convert("RGB")
        if largura < 0.7 * (recorte[2] - recorte[0]):
            # redução forte: engrossa os traços de 1 px antes, senão somem no papel
            base = base.filter(ImageFilter.MaxFilter(3))
        recortada = base.resize((largura, altura), Image.BOX if largura <= recorte[2] - recorte[0] else Image.BILINEAR, box=recorte)
        img = _papel(recortada, fundo).convert("RGBA")
    except Exception as e:
        if _cadcraft() is not None and not isinstance(e, _PlantaGrande):
            log.warning("CADCraft falhou, usando o desenho próprio: %s", e)
        img = Image.new("RGBA", (largura, altura), (255, 255, 255, 255))
        doc = abrir_documento(projeto_id, versao)
        margem = 2 / s
        handles, _ = doc.consultar((c[0] - margem, c[1] - margem, c[2] + margem, c[3] + margem), limite=20000, precisa=False)
        handles.sort(key=lambda hh: doc._ordem.get(hh, 0))
        desenhar_entidades(img, mapa, (doc.entidade_dxf(hh) for hh in handles), None, max(1, largura // 1200))

    if proposta is not None:
        _desenhar_previa(img, mapa, proposta, largura)
    marcs = _marcacoes(marcacoes)
    if marcs:
        desenhar_marcacoes(img, mapa, marcs)

    buf = io.BytesIO()
    # Paleta de 128 cores: desenho técnico não perde nada visível e o PNG fica 3-5x menor
    # (a imagem vai para a IA em base64; acima de ~1 MB a conexão com o Claude Code quebrava).
    img.convert("RGB").quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(
        buf, "PNG", optimize=False, compress_level=6
    )
    return buf.getvalue()


def cadcraft_disponivel() -> bool:
    return _cadcraft() is not None and shutil.which(str(_cadcraft())) is not None
