"""Scripts Python (ezdxf) da IA num sandbox: `executar_script(origem, codigo, destino, timeout)`.

O núcleo chama `executar_script` para aplicar/pré-visualizar uma `OpScript`; a ferramenta da IA
(`cad_ia.script.ferramenta`) usa o mesmo sandbox para ensaiar o código antes de propor.
"""

from cad_ia.script.sandbox import (  # noqa: F401
    CodigoRecusado,
    ResultadoScript,
    executar_script,
    verificar_codigo,
)

__all__ = ["CodigoRecusado", "ResultadoScript", "executar_script", "verificar_codigo"]
