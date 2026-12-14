"""Render: PNG da região em papel branco, prévia colorida e marcações."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from cad_ia.alteracoes import criar_proposta
from cad_ia.documento import abrir_documento
from cad_ia.modelos import NovaEntidade, OpAdicionar, OpRemover
from cad_ia.render import renderizar
from cad_ia.render.render import _cadcraft


def _img(png: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)


def _conta(a: np.ndarray, cor: tuple[int, int, int], tol: int = 40) -> int:
    return int((np.abs(a - np.array(cor)).max(axis=2) < tol).sum())


@pytest.fixture(params=["cadcraft", "pillow"])
def motor(request, monkeypatch):
    if request.param == "pillow":
        monkeypatch.setenv("CAD_IA_RENDER", "pillow")
    elif _cadcraft() is None:
        pytest.skip("CADCraft indisponível")
    return request.param


def test_render_basico(projeto, motor):
    png = renderizar(projeto.id, (0, 0, 8, 6), largura=800)
    a = _img(png)
    assert a.shape == (600, 800, 3)
    branco = (a.min(axis=2) > 240).mean()
    assert branco > 0.8  # fundo de papel
    assert (a.max(axis=2) < 120).sum() > 500  # tem traço escuro (paredes)


def test_render_previa_e_marcacoes(projeto, motor, achar):
    doc = abrir_documento(projeto.id)
    linha = achar(doc, "LINE")
    p = criar_proposta(
        projeto.id,
        "",
        [
            OpRemover(handle=linha),
            OpAdicionar(entidade=NovaEntidade(tipo="CIRCLE", camada="0", geometria={"centro": [6, 4.5], "raio": 1})),
        ],
    )
    marc = [{"id": "m1", "tipo": "retangulo", "pontos": [[4.5, 0.5], [7.5, 2.5]], "texto": "aqui"}]
    a = _img(renderizar(projeto.id, (0, 0, 8, 6), 800, proposta=p, marcacoes=marc))
    assert _conta(a, (0, 160, 40)) > 200  # verde: círculo novo
    assert _conta(a, (225, 0, 0)) > 100  # vermelho: linha removida + marcação
    # proposta por id e marcações em JSON também funcionam
    png = renderizar(projeto.id, (0, 0, 8, 6), 400, proposta=p.id, marcacoes='[{"id":"x","tipo":"seta","pontos":[[1,1],[2,2]]}]')
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_caixa_degenerada_e_retrato(projeto):
    a = _img(renderizar(projeto.id, (2, 2, 2, 2), 300))
    assert a.shape[1] == 300
    a = _img(renderizar(projeto.id, (0, 0, 2, 6), 300))
    assert a.shape == (900, 300, 3)
