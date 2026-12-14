"""Índice semântico por versão: onde fica guardado, cache em memória e cálculo preguiçoso.

O índice (`documento/indice.py`) é calculado uma vez por versão e guardado ao lado dela, num arquivo
oculto e derivado como os `.NNNN.modelo.dxf` e as pranchas em cache: `versoes/.NNNN.indice-semantico.json`.
Versões são as listadas em `versoes/indice.json`, então o arquivo oculto nunca vira versão, e a
exportação lê só o `NNNN.dxf`.

Regras:
- `indice_de(doc)` devolve o índice (memória, depois disco, depois calcula e grava) ou None se o
  cálculo falhar; falha do índice NUNCA derruba importação, aceite ou pedido (log de aviso e segue).
- `agendar(doc)` calcula em segundo plano (thread) para a importação/aceite não esperarem 3–4 s;
  quem pedir o índice enquanto isso espera a mesma conta (uma trava por versão).
- Versões são imutáveis; o cache em memória é conferido pelo nº de entidades do documento.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from pathlib import Path

from cad_ia.documento import indice as I
from cad_ia.documento.documento import Documento

log = logging.getLogger("cad_ia.indice")

MAX_CACHE = 6

_cache: "OrderedDict[tuple[str, int], I.Indice]" = OrderedDict()
_falhas: set[tuple[str, int]] = set()  # falhou neste processo: não tenta de novo a cada chamada
_travas: dict[tuple[str, int], threading.Lock] = {}
_trava_geral = threading.Lock()


def caminho_indice(projeto_id: str, versao: int) -> Path:
    from cad_ia.armazenamento.base import dir_versoes

    return dir_versoes(projeto_id) / f".{int(versao):04d}.indice-semantico.json"


def _chave(doc) -> tuple[str, int] | None:
    pid, ver = getattr(doc, "projeto_id", None), getattr(doc, "versao", None)
    return (str(pid), int(ver)) if pid is not None and ver is not None else None


def _guardar(chave: tuple[str, int], ind: I.Indice) -> None:
    with _trava_geral:
        _cache[chave] = ind
        _cache.move_to_end(chave)
        while len(_cache) > MAX_CACHE:
            _cache.popitem(last=False)


def indice_de(doc, calcular: bool = True) -> I.Indice | None:
    """Índice da versão que `doc` representa. `calcular=False` só olha memória e disco.

    Documento sem projeto/versão (testes, scripts) calcula e guarda no próprio objeto, sem disco.
    Devolve None (nunca levanta) se não for um Documento ou se o cálculo falhar."""
    if not isinstance(doc, Documento):
        return None
    chave = _chave(doc)
    if chave is None:
        ind = getattr(doc, "_indice_local", None)
        if ind is None and calcular:
            try:
                ind = doc._indice_local = I.calcular(doc)
            except Exception:  # noqa: BLE001
                log.warning("índice semântico: falha ao calcular", exc_info=True)
        return ind
    with _trava_geral:
        ind = _cache.get(chave)
        if ind is not None:
            _cache.move_to_end(chave)
        falhou = chave in _falhas
        trava = _travas.setdefault(chave, threading.Lock())
    if ind is not None and ind.total_entidades == doc.quantidade:
        return ind
    if falhou:
        return None
    with trava:  # quem chega durante o cálculo em segundo plano espera por ele
        with _trava_geral:
            ind = _cache.get(chave)
        if ind is not None and ind.total_entidades == doc.quantidade:
            return ind
        try:
            arq = caminho_indice(*chave)
            ind = I.carregar(arq)
            if ind is not None and ind.total_entidades != doc.quantidade:
                ind = None  # arquivo de outro desenho (projeto recriado): recalcula
            if ind is None and calcular:
                ind = I.calcular(doc)
                ind.projeto_id, ind.versao_desenho = chave[0], chave[1]
                try:
                    I.salvar(ind, arq)
                except OSError:
                    log.warning("índice semântico de %s v%s: não consegui gravar o arquivo", *chave)
        except Exception:  # noqa: BLE001 - o índice é uma ajuda: nunca derruba quem o pediu
            log.warning("índice semântico de %s v%s: falha ao calcular; seguindo sem índice", *chave, exc_info=True)
            with _trava_geral:
                _falhas.add(chave)
            return None
        if ind is not None:
            _guardar(chave, ind)
        return ind


def agendar(doc) -> threading.Thread | None:
    """Calcula (e grava) o índice da versão em segundo plano; devolve a thread (None se calculou na hora
    ou se `doc` não é um Documento). Nunca levanta."""
    if not isinstance(doc, Documento) or _chave(doc) is None:
        return None
    if os.environ.get("CAD_IA_INDICE_SEGUNDO_PLANO", "1") == "0":  # lido na hora: os testes trocam
        indice_de(doc)
        return None
    t = threading.Thread(target=indice_de, args=(doc,), name="indice-semantico", daemon=True)
    t.start()
    return t


def limpar_cache(projeto_id: str | None = None) -> None:
    """Esquece o índice em memória (projeto apagado, testes). Não apaga arquivos."""
    with _trava_geral:
        for k in [k for k in _cache if projeto_id is None or k[0] == projeto_id]:
            del _cache[k]
        for k in [k for k in _falhas if projeto_id is None or k[0] == projeto_id]:
            _falhas.discard(k)


MAX_GRUPOS_RESUMO = 500


def resumo(ind: I.Indice | None, versao: int | None = None) -> dict:
    """Resumo para a API web: folhas, grupos que não são símbolo (até 500, maiores primeiro) e referências."""
    if ind is None:
        return {"disponivel": False, "versao": versao, "folhas": [], "grupos": [], "referencias": []}
    grupos = [g for g in ind.grupos if g.tipo != "simbolo"]
    return {
        "disponivel": True,
        "versao": versao if versao is not None else ind.versao_desenho,
        "total_entidades": ind.total_entidades,
        "unidade": ind.unidade_efetiva,
        "folhas": [{"id": f.id, "rotulo": f.rotulo, "caixa": f.caixa, "n": f.n, "pai": f.pai} for f in ind.folhas],
        "grupos": [
            {"id": g.id, "tipo": g.tipo, "rotulo": g.rotulo, "caixa": g.caixa, "n": g.n, "folha": g.folha}
            for g in grupos[:MAX_GRUPOS_RESUMO]
        ],
        "grupos_total": len(grupos),
        "simbolos": sum(1 for g in ind.grupos if g.tipo == "simbolo"),
        "referencias": [
            {"nome": r.nome, "camadas": r.camadas, "caixa": r.caixa, "n": r.n, "comprimento_m": r.comprimento_m}
            for r in ind.referencias
        ],
    }
