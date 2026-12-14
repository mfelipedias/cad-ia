"""Ferramentas "coringa" da IA: script Python (ezdxf) no sandbox.

- executar_script: ensaia o código sobre a versão base e, se mudou algo, põe uma OpScript no
  rascunho (precisa ser a ÚNICA operação da proposta; um novo executar_script substitui o anterior).
- consultar_com_script: roda só para ler/contar/medir; nada vira proposta.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from pydantic import Field

from cad_ia.ferramentas_cad.esquema import Entrada
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, ferramenta
from cad_ia.modelos import OpScript
from cad_ia.script.sandbox import executar_script

TIMEOUT_S = float(os.environ.get("CAD_IA_SCRIPT_TIMEOUT_S", "120"))

_AJUDA_CODIGO = (
    "Python sobre uma cópia do desenho. Prontos: doc, msp, ezdxf, math, Vec2, Vec3, "
    "entidades(handles), selecao. Ex.: msp.query('INSERT[name==\"TUG\"]'), e.dxf.layer, "
    "msp.add_line(a, b), msp.delete_entity(e); print() devolve dados. Use f-string (sem .format). Sem arquivos, rede nem "
    "import fora de math/re/itertools/collections/json/statistics/ezdxf."
)
_AJUDA_SELECAO = "opcional: S1, G12, F2 ou referência (chega ao script como `selecao`)"


class EntradaExecutarScript(Entrada):
    codigo: str = Field(description=_AJUDA_CODIGO)
    descricao: str = Field(description="o que muda, em português")
    selecao: str | None = Field(None, description=_AJUDA_SELECAO)


class EntradaConsultarScript(Entrada):
    codigo: str = Field(description=_AJUDA_CODIGO)
    selecao: str | None = Field(None, description=_AJUDA_SELECAO)


def _com_selecao(ctx: Contexto, codigo: str, selecao: str | None) -> str:
    """Põe a seleção como 1ª linha do código (fica gravada na OpScript: o script roda igual depois)."""
    if not selecao:
        return codigo
    from cad_ia.ferramentas_cad.cad import _conjunto

    try:
        sel = _conjunto(ctx, selecao)
    except ErroFerramenta as e:
        raise ErroFerramenta(f"seleção {selecao}: {e}") from None
    return f"selecao = entidades({json.dumps(list(sel))})  # seleção {selecao.strip().upper()}\n{codigo}"


def _origem(ctx: Contexto) -> Path:
    from cad_ia.armazenamento import caminho_versao

    return caminho_versao(ctx.projeto_id, ctx.versao_base)


def _falha(r, selecao: str | None) -> ErroFerramenta:
    texto = f"o script falhou: {r.erro}"
    if selecao:
        texto += " (a linha 1 é a seleção injetada; as do seu código começam na 2)"
    if r.saida:
        texto += f"\nsaída até o erro:\n{r.saida}"
    return ErroFerramenta(texto)


@ferramenta(
    "executar_script",
    "Último recurso: edição por script Python/ezdxf. Ensaia e devolve saída + diferença por tipo. "
    "Tem de ser a ÚNICA operação da proposta; chamar de novo substitui o script anterior.",
    edita=True,
)
def executar_script_ia(ctx: Contexto, entrada: EntradaExecutarScript) -> dict:
    outras = [op for op in ctx.rascunho.operacoes if op.op != "script"]
    if outras:
        raise ErroFerramenta(
            f"o rascunho já tem {len(outras)} operação(ões) de outras ferramentas; o script precisa ser a única "
            "operação da proposta. Faça tudo no script (desfazer_operacao tira as outras) ou termine sem script."
        )
    codigo = _com_selecao(ctx, entrada.codigo, entrada.selecao)
    with tempfile.TemporaryDirectory(prefix="cad-ia-ensaio-") as tmp:
        r = executar_script(_origem(ctx), codigo, Path(tmp) / "ensaio.dxf", timeout=TIMEOUT_S)
    if not r.ok:
        raise _falha(r, entrada.selecao)
    dif = r.diferenca or {}
    if not dif.get("total"):
        return {
            "ok": True,
            "mudou": False,
            "saida": r.saida,
            "aviso": "o script não mudou nenhuma entidade; nada foi acrescentado à proposta",
        }
    substituiu = bool(ctx.rascunho.operacoes)
    ctx.rascunho.operacoes[:] = [OpScript(codigo=codigo, descricao=entrada.descricao.strip())]
    resposta = {
        "ok": True,
        "mudou": True,
        "diferenca": dif,
        "saida": r.saida,
        "operacoes_no_rascunho": 1,
        "segundos": r.tempos.get("processo"),
    }
    if substituiu:
        resposta["aviso"] = "substituiu o script anterior do rascunho"
    if dif.get("camadas_sem_definicao"):
        resposta["aviso_camadas"] = (
            "camadas usadas sem existir na tabela: " + ", ".join(dif["camadas_sem_definicao"])
            + " (crie com doc.layers.add(nome, color=...) no próprio script, se for o caso)"
        )
    return resposta


@ferramenta(
    "consultar_com_script",
    "Script Python/ezdxf só de leitura (contas, contagens, levantamentos); devolve o print. Nada vira proposta.",
)
def consultar_com_script(ctx: Contexto, entrada: EntradaConsultarScript) -> dict:
    codigo = _com_selecao(ctx, entrada.codigo, entrada.selecao)
    r = executar_script(_origem(ctx), codigo, None, timeout=TIMEOUT_S)
    if not r.ok:
        raise _falha(r, entrada.selecao)
    resposta: dict = {"saida": r.saida or "(o script não imprimiu nada; use print())"}
    if r.diferenca and r.diferenca.get("total"):
        resposta["aviso"] = "o script alterou entidades na cópia, mas aqui nada é gravado; para propor use executar_script"
    return resposta
