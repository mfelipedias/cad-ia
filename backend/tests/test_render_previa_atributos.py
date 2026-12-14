"""Prévia renderizada: atributo alterado não pode escrever o valor novo por cima do velho (defeito achado na
Fase 4: um modelo "via" só 1 de 4 tomadas com o valor novo porque os dois textos se sobrepunham)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

from cad_ia.armazenamento import nova_proposta
from cad_ia.documento import abrir_documento
from cad_ia.modelos import OpModificar
from cad_ia.render import renderizar


def _vermelhos(png: bytes) -> int:
    a = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(int)
    return int(((a[..., 0] > 200) & (a[..., 1] < 90) & (a[..., 2] < 90)).sum())  # cor da camada TOMADAS (ACI 1)


def test_previa_apaga_o_valor_antigo_do_atributo(projeto):
    caixa = (-0.5, -0.5, 4.5, 1.2)
    base = renderizar(projeto.id, caixa, 900)
    hs = abrir_documento(projeto.id).buscar_handles(bloco="TOMADA")[0]
    prop = nova_proposta(projeto.id, descricao="t")
    prop.operacoes = [OpModificar(handle=h, alteracoes={"atributos": {"CIRCUITO": "99", "POTENCIA": "250VA"}}) for h in hs]
    com = renderizar(projeto.id, caixa, 900, proposta=prop)
    assert _vermelhos(base) > 200
    # o texto vermelho antigo (circuito/potência das 2 tomadas visíveis) some; o novo é laranja (modificada)
    assert _vermelhos(com) < _vermelhos(base) * 0.6
    # sem mudar atributo (só mover), nada é apagado
    prop2 = nova_proposta(projeto.id, descricao="t")
    prop2.operacoes = [OpModificar(handle=hs[0], alteracoes={"camada": "ILUMINACAO"})]
    assert _vermelhos(renderizar(projeto.id, caixa, 900, proposta=prop2)) >= _vermelhos(base) * 0.7
