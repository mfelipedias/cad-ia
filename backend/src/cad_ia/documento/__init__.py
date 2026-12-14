"""Leitura de DXF: Documento com índice espacial, consultas e serialização (docs/contrato.md)."""

from cad_ia.documento.documento import (  # noqa: F401
    ArquivoTruncado,
    Documento,
    dxf_completo,
    abrir_documento,
    invalidar,
    ler_dxf,
    limpar_cache,
    normalizar,
    registrar_documento,
)
from cad_ia.documento.geometria import CalculadoraCaixas, serializar  # noqa: F401
