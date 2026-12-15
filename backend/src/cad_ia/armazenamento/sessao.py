"""Memória de SESSÃO por projeto (Fase 6 do plano-eficiencia): `sessao.json` ao lado do `projeto.json`.

Um resumo curto e estruturado do que a conversa já descobriu e decidiu, mantido pelo SERVIDOR (nenhuma
chamada extra ao modelo) e com teto de tamanho em tudo:

- `fatos`: o que o desenho revelou ("circuito = atributo CIRCUITO"), vindos do índice ou registrados pelo
  modelo com `cad.anotar`; deduplicados, no máximo MAX_FATOS de MAX_FATO caracteres; entram no contexto como DADO;
- `pedidos`: os últimos MAX_PEDIDOS (texto, o que foi proposto em uma linha gerada das operações, destino da
  proposta e versão);
- `anteriores`: os conjuntos (handles) do ÚLTIMO pedido, nomeados ANT (o que ele tocou/achou) e ANT1.. (uma
  marcação cada), válidos enquanto a versão do desenho for a mesma (ou a que a própria proposta gerou);
- `pendente`: a pergunta que a IA deixou aberta, as opções que citou, as marcações e os conjuntos daquele pedido,
  quantas perguntas a tarefa já teve (`n_perguntas`) e o pedido original dela (`texto_tarefa`).

Este módulo só guarda e valida dados (sem depender da camada de IA); a leitura para o contexto e a regra de
quando uma pergunta foi respondida ficam em `cad_ia.ia.memoria`. A escrita é atômica (`gravar_json`) e sob a
trava do projeto. Arquivo ilegível ou de formato novo = sessão vazia (nunca derruba o pedido).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from cad_ia.armazenamento import base

log = logging.getLogger("cad_ia.sessao")

ARQUIVO = "sessao.json"
FORMATO = 1
MAX_FATOS = 6
MAX_FATO = 90
MAX_PEDIDOS = 3
MAX_TEXTO = 110
MAX_RESUMO = 170
MAX_PERGUNTA = 240
MAX_OPCOES = 5
MAX_OPCAO = 40
MAX_HANDLES = 5000  # por conjunto guardado
MAX_CONJUNTOS = 4  # ANT, ANT1, ANT2, ANT3
MAX_MARCACOES = 4


def caminho(projeto_id: str):
    return base.dir_projeto(projeto_id) / ARQUIVO


def vazia() -> dict:
    return {"formato": FORMATO, "fatos": [], "pedidos": [], "anteriores": None, "pendente": None}


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _chave(texto: str) -> str:
    """Forma de comparar fatos: sem acento, caixa, pontuação e espaços repetidos."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _cortar(texto: Any, limite: int) -> str:
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    return t if len(t) <= limite else t[: limite - 1].rstrip() + "…"


def _saneada(s: Any) -> dict:
    """Garante o formato (tipos e tetos); o que não serve é descartado."""
    if not isinstance(s, dict) or s.get("formato") != FORMATO:
        return vazia()
    saida = vazia()
    for f in s.get("fatos") or []:
        if isinstance(f, dict) and isinstance(f.get("t"), str) and f["t"].strip():
            saida["fatos"].append({"t": _cortar(f["t"], MAX_FATO), "origem": "indice" if f.get("origem") == "indice" else "modelo"})
    saida["fatos"] = saida["fatos"][-MAX_FATOS:]
    for p in (s.get("pedidos") or [])[-MAX_PEDIDOS:]:
        if isinstance(p, dict) and p.get("id"):
            saida["pedidos"].append(p)
    for chave in ("anteriores", "pendente"):
        v = s.get(chave)
        if isinstance(v, dict) and isinstance(v.get("conjuntos", {}), dict):
            saida[chave] = v
    return saida


def ler(projeto_id: str) -> dict:
    arq = caminho(projeto_id)
    if not arq.is_file():
        return vazia()
    try:
        return _saneada(base.ler_json(arq))
    except (OSError, ValueError):
        log.warning("sessao.json ilegível em %s; começando uma sessão nova", projeto_id)
        return vazia()


def salvar(projeto_id: str, s: dict) -> None:
    base.gravar_json(caminho(projeto_id), _saneada(s))


def atualizar(projeto_id: str, mudar: Callable[[dict], None]) -> dict:
    """Lê, aplica `mudar(s)` e grava de forma atômica, tudo sob a trava do projeto."""
    with base.trava_projeto(projeto_id):
        s = ler(projeto_id)
        mudar(s)
        salvar(projeto_id, s)
        return s


def apagar(projeto_id: str) -> None:
    caminho(projeto_id).unlink(missing_ok=True)


# ---------------------------------------------------------------- fatos


def normalizar_fato(texto: Any) -> str | None:
    """Fato dado por `cad.anotar`: uma linha curta, sem crases nem delimitadores de dado (`<`, `>`); None se curto demais."""
    t = re.sub(r"[`<>]", "", re.sub(r"\s+", " ", str(texto or ""))).strip()
    return _cortar(t, MAX_FATO) if len(t) >= 4 else None


def adicionar_fato(s: dict, texto: str, origem: str = "modelo") -> bool:
    """Acrescenta um fato (deduplicado sem acento/caixa; o mais novo substitui o igual). Devolve se entrou."""
    t = _cortar(texto, MAX_FATO)
    if len(_chave(t)) < 4:
        return False
    k = _chave(t)
    s["fatos"] = [f for f in s["fatos"] if _chave(f["t"]) != k]
    s["fatos"].append({"t": t, "origem": "indice" if origem == "indice" else "modelo"})
    # os do modelo são os que o engenheiro vê crescer; os do índice cedem lugar primeiro
    while len(s["fatos"]) > MAX_FATOS:
        i = next((j for j, f in enumerate(s["fatos"]) if f["origem"] == "indice"), 0)
        del s["fatos"][i]
    return True


# ---------------------------------------------------------------- pedidos


def conjuntos_para_gravar(conjuntos: dict[str, list[str]]) -> dict[str, list[str]]:
    """Só handles reais (não os provisórios `novo-N`), sem repetição, com teto de tamanho e de quantidade."""
    saida: dict[str, list[str]] = {}
    for nome, hs in conjuntos.items():
        limpos = list(dict.fromkeys(str(h).upper() for h in hs if not str(h).startswith("novo-")))
        if limpos and len(saida) < MAX_CONJUNTOS:
            saida[str(nome)] = limpos[:MAX_HANDLES]
    return saida


def registrar_pedido(
    projeto_id: str,
    *,
    pedido_id: str,
    texto: str,
    resumo: str,
    proposta_id: str | None,
    versao_base: int,
    conjuntos: dict[str, list[str]],
    rotulos: dict[str, str],
    marcacoes: list[dict],
    pergunta: str | None,
    opcoes: list[str],
    fatos: list[str] | None = None,
    fatos_indice: list[str] | None = None,
    limpar_pendente: bool = True,
    perguntas: int = 1,
    texto_tarefa: str | None = None,
) -> dict:
    """Fim de um pedido concluído: entra nos últimos pedidos, vira o `anteriores` e abre ou fecha a pergunta pendente."""
    conj = conjuntos_para_gravar(conjuntos)
    marcs = [m for m in marcacoes][:MAX_MARCACOES]

    def mudar(s: dict) -> None:
        for f in fatos_indice or []:
            if not any(x["origem"] == "modelo" and _chave(x["t"]) == _chave(f) for x in s["fatos"]):
                adicionar_fato(s, f, "indice")
        for f in fatos or []:
            adicionar_fato(s, f, "modelo")
        s["pedidos"].append({
            "id": pedido_id, "texto": _cortar(texto, MAX_TEXTO), "resumo": _cortar(resumo, MAX_RESUMO),
            "proposta_id": proposta_id, "versao_base": versao_base, "destino": "pendente" if proposta_id else "sem_proposta",
            "versao_resultante": None, "em": _agora(),
        })
        s["pedidos"] = s["pedidos"][-MAX_PEDIDOS:]
        s["anteriores"] = {"pedido_id": pedido_id, "versao": versao_base, "versao_resultante": None, "conjuntos": conj,
                           "rotulos": {k: _cortar(v, 60) for k, v in rotulos.items() if k in conj}, "marcacoes": marcs,
                           "proposta_id": proposta_id} if conj else None
        if pergunta:
            s["pendente"] = {
                "pedido_id": pedido_id, "texto": _cortar(texto, MAX_TEXTO), "pergunta": _cortar(pergunta, MAX_PERGUNTA),
                "opcoes": [_cortar(o, MAX_OPCAO) for o in opcoes[:MAX_OPCOES]], "marcacoes": marcs, "conjuntos": conj,
                "rotulos": {k: _cortar(v, 60) for k, v in rotulos.items() if k in conj}, "versao": versao_base, "em": _agora(),
                # a tarefa em andamento: quantas perguntas a IA já fez e o pedido original (a continuação mantém o alvo dele)
                "n_perguntas": max(1, int(perguntas)), "texto_tarefa": _cortar(texto_tarefa or texto, MAX_TEXTO),
            }
        elif limpar_pendente:
            s["pendente"] = None

    return atualizar(projeto_id, mudar)


def limpar_pendente(projeto_id: str) -> None:
    def mudar(s: dict) -> None:
        s["pendente"] = None

    if caminho(projeto_id).is_file():
        atualizar(projeto_id, mudar)


# ---------------------------------------------------------------- destino da proposta (aceite, rejeição, restauração)


def ao_aceitar(projeto_id: str, proposta_id: str, versao_resultante: int) -> None:
    """A proposta virou a versão `versao_resultante`: os conjuntos do pedido valem também nela."""
    if not caminho(projeto_id).is_file():
        return

    def mudar(s: dict) -> None:
        for p in s["pedidos"]:
            if p.get("proposta_id") == proposta_id:
                p["destino"], p["versao_resultante"] = "aceita", versao_resultante
        for chave in ("anteriores", "pendente"):
            v = s.get(chave)
            if v and v.get("proposta_id") == proposta_id:
                v["versao_resultante"] = versao_resultante

    atualizar(projeto_id, mudar)


def ao_rejeitar(projeto_id: str, proposta_id: str) -> None:
    """Proposta rejeitada: o desenho não mudou, então os conjuntos continuam valendo (dá para pedir outra coisa sobre
    os mesmos itens); só o destino muda."""
    if not caminho(projeto_id).is_file():
        return

    def mudar(s: dict) -> None:
        for p in s["pedidos"]:
            if p.get("proposta_id") == proposta_id:
                p["destino"] = "rejeitada"

    atualizar(projeto_id, mudar)


def ao_restaurar(projeto_id: str, de: int, nova: int) -> None:
    """Versão `de` restaurada como `nova`: o que foi aceito DEPOIS de `de` está desfeito e os conjuntos guardados
    (de uma versão que já não é a atual) deixam de valer (a checagem de versão no uso os descarta)."""
    if not caminho(projeto_id).is_file():
        return

    def mudar(s: dict) -> None:
        for p in s["pedidos"]:
            if p.get("destino") == "aceita" and int(p.get("versao_resultante") or 0) > de:
                p["destino"] = "desfeita"
        s["anteriores"] = None
        if s.get("pendente"):
            s["pendente"]["conjuntos"], s["pendente"]["rotulos"] = {}, {}

    atualizar(projeto_id, mudar)


def conjuntos_validos(entrada: dict | None, versao_atual: int, existe: Callable[[str], bool]) -> tuple[dict[str, list[str]], str]:
    """Conjuntos de `anteriores`/`pendente` ainda utilizáveis na versão atual: mesma versão em que foram gravados (ou a
    que a própria proposta gerou) e só com handles que ainda existem. Devolve (conjuntos, nota do que foi descartado)."""
    if not entrada or not entrada.get("conjuntos"):
        return {}, ""
    versao = entrada.get("versao")
    if versao_atual not in (versao, entrada.get("versao_resultante")):
        return {}, "o desenho mudou desde então (conjuntos antigos descartados)"
    saida, perdidos = {}, 0
    for nome, hs in entrada["conjuntos"].items():
        vivos = [h for h in hs if existe(h)]
        perdidos += len(hs) - len(vivos)
        if vivos:
            saida[nome] = vivos
    return saida, (f"{perdidos} item(ns) já não existem" if perdidos else "")
