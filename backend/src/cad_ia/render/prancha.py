"""Pranchas (paper space) como imagem: SVG e PNG com o conteúdo das viewports.

Desenha com `ezdxf.addons.drawing` (que recorta o model space em cada viewport) gravando num
`Recorder`; o mesmo registro vira SVG (backend do ezdxf) e PNG (rasterizado aqui com Pillow).
O primeiro desenho de uma prancha cheia pode levar um minuto numa planta grande, então os dois
arquivos ficam em cache em disco, ao lado da versão (versões não mudam depois de gravadas).

A imagem cobre a caixa do conteúdo desenhado, em unidades de papel; a caixa vai em `meta`
(e no cabeçalho X-Caixa-Papel da API) para a interface sobrepor entidades do paper space.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import os
import threading
from pathlib import Path

from cad_ia.armazenamento import ErroEntrada, NaoEncontrado, caminho_versao, obter_projeto
from cad_ia.documento import abrir_documento

log = logging.getLogger("cad_ia.render.prancha")

LARGURA_PNG = 4000
_travas: dict[str, threading.Lock] = {}
_travas_trava = threading.Lock()


def _arquivos(origem: Path, nome: str, largura: int) -> tuple[Path, Path, Path]:
    chave = hashlib.sha1(nome.encode("utf-8")).hexdigest()[:12]
    base = f".{origem.stem}.prancha-{chave}"
    return (
        origem.with_name(base + ".svg"),
        origem.with_name(base + f"-{largura}.png"),
        origem.with_name(base + ".json"),
    )


def _trava(chave: str) -> threading.Lock:
    with _travas_trava:
        return _travas.setdefault(chave, threading.Lock())


def _gravar(caminho: Path, dados: bytes) -> None:
    from cad_ia.armazenamento import gravar_atomico

    gravar_atomico(caminho, dados)  # tmp + fsync + rename (queda de energia não deixa meio arquivo)


def _inteiro(caminho: Path) -> bool:
    """O cache em disco terminou de ser gravado? (SVG fecha a tag, PNG tem IEND, JSON é válido)."""
    try:
        if caminho.suffix == ".json":
            json.loads(caminho.read_text(encoding="utf-8"))
            return True
        with open(caminho, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 64))
            fim = f.read().rstrip()
        if caminho.suffix == ".svg":
            return fim.endswith(b"</svg>")
        if caminho.suffix == ".png":
            return fim.endswith(b"IEND\xaeB`\x82")
        return True
    except (OSError, ValueError):
        return False


def _atual(caminho: Path, origem: Path) -> bool:
    return caminho.is_file() and caminho.stat().st_mtime_ns >= origem.stat().st_mtime_ns and _inteiro(caminho)


def renderizar_prancha(
    projeto_id: str, nome: str, versao: int | None = None, formato: str = "svg", largura: int = LARGURA_PNG
) -> tuple[bytes, dict]:
    """(bytes, meta) da prancha. meta: {caixa: [x0, y0, x1, y1] em unidades de papel, segundos}."""
    formato = formato.lower()
    if formato not in ("svg", "png"):
        raise ErroEntrada("formato da prancha: svg ou png")
    if versao is None:
        versao = obter_projeto(projeto_id).versao_atual
    documento = abrir_documento(projeto_id, versao)
    exato = documento.layout_existe(nome)
    if exato is None:
        raise ErroEntrada("o model space não é prancha: use /render.png")
    origem = caminho_versao(projeto_id, versao)
    arq_svg, arq_png, arq_meta = _arquivos(origem, exato, largura)
    alvo = arq_svg if formato == "svg" else arq_png
    with _trava(str(alvo)):
        if _atual(alvo, origem) and _atual(arq_meta, origem):
            return alvo.read_bytes(), json.loads(arq_meta.read_text(encoding="utf-8"))
        svg, png, meta = _desenhar(documento.doc, exato, largura, precisa_svg=not _atual(arq_svg, origem))
        if svg is not None:
            _gravar(arq_svg, svg)
        _gravar(arq_png, png)
        _gravar(arq_meta, json.dumps(meta).encode("utf-8"))
        return (arq_svg.read_bytes() if formato == "svg" else png), meta


def _desenhar(doc, nome: str, largura: int, precisa_svg: bool = True) -> tuple[bytes | None, bytes, dict]:
    import time

    from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, svg

    t0 = time.perf_counter()
    lay = doc.layouts.get(nome)
    if lay is None:
        raise NaoEncontrado(f"prancha inexistente: {nome}")
    ctx = RenderContext(doc)
    ctx.set_current_layout(lay)
    backend = svg.SVGBackend()
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE,
        color_policy=config.ColorPolicy.COLOR,
    )
    Frontend(ctx, backend, config=cfg).draw_layout(lay, finalize=True)
    t1 = time.perf_counter()
    player = backend.player()
    bbox = player.bbox()
    if not bbox.has_data:
        raise ErroEntrada(f"a prancha {nome} está vazia")
    caixa = [bbox.extmin.x, bbox.extmin.y, bbox.extmax.x, bbox.extmax.y]
    png = _rasterizar(player, caixa, largura)  # antes do SVG: a paginação do SVG transforma o registro
    texto_svg = None
    if precisa_svg:
        pagina = layout.Page(0, 0, layout.Units.mm, margins=layout.Margins.all(0))
        texto_svg = backend.get_string(pagina).encode("utf-8")
    meta = {
        "caixa": [round(v, 6) for v in caixa],
        "segundos_desenho": round(t1 - t0, 2),
        "segundos_total": round(time.perf_counter() - t0, 2),
    }
    log.info("prancha %s: %.1f s", nome, meta["segundos_total"])
    return texto_svg, png, meta


def _cor(c: str) -> tuple[int, int, int, int]:
    c = (c or "#000000").lstrip("#")
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        a = int(c[6:8], 16) if len(c) >= 8 else 255
    except ValueError:
        return (0, 0, 0, 255)
    return (r, g, b, a)


def _rasterizar(player, caixa: list[float], largura: int) -> bytes:
    """Rasteriza o registro do desenho (linhas, caminhos, preenchimentos) num PNG branco."""
    from ezdxf.addons.drawing import recorder as rec
    from PIL import Image, ImageDraw

    x0, y0, x1, y1 = caixa
    w = max(x1 - x0, 1e-9)
    h = max(y1 - y0, 1e-9)
    largura = max(200, min(int(largura), 10000))
    escala = largura / w
    altura = max(1, int(math.ceil(h * escala)))
    if altura > 10000:
        escala = 10000 / h
        altura = 10000
        largura = max(1, int(math.ceil(w * escala)))
    img = Image.new("RGB", (largura, altura), (255, 255, 255))
    dr = ImageDraw.Draw(img, "RGBA")
    tol = 0.5 / escala  # meio pixel

    def px(pts) -> list[tuple[float, float]]:
        return [((p.x - x0) * escala, (y1 - p.y) * escala) for p in pts]

    def espessura(props) -> int:
        mm = float(getattr(props, "lineweight", 0.25) or 0.25)
        return max(1, int(round(mm * escala)))

    for registro, props in player.recordings():
        cor = _cor(getattr(props, "color", "#000000"))
        if isinstance(registro, rec.SolidLinesRecord):
            pts = px(registro.lines.vertices())
            larg = espessura(props)
            for i in range(0, len(pts) - 1, 2):
                dr.line([pts[i], pts[i + 1]], fill=cor, width=larg)
        elif isinstance(registro, rec.PathRecord):
            pts = px(registro.path.flattening(tol))
            if len(pts) > 1:
                dr.line(pts, fill=cor, width=espessura(props))
        elif isinstance(registro, rec.FilledPathsRecord):
            for caminho in registro.paths:
                pts = px(caminho.flattening(tol))
                if len(pts) > 2:
                    dr.polygon(pts, fill=cor)
        elif isinstance(registro, rec.PointsRecord):
            pts = px(registro.points.vertices())
            if len(pts) == 1:
                x, y = pts[0]
                dr.point((x, y), fill=cor)
            elif len(pts) == 2:
                dr.line(pts, fill=cor, width=espessura(props))
            elif len(pts) > 2:
                dr.polygon(pts, fill=cor)
    saida = io.BytesIO()
    img.save(saida, format="PNG", optimize=False, compress_level=6)
    return saida.getvalue()
