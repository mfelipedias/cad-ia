"""Provedor "local": API OpenAI-compatível (por exemplo llama.cpp; modelo padrão qwen4-35b, configurável).

Tool calling padrão (`tools` + `tool_calls`), imagem como data URL. Imagens devolvidas por
ferramentas (ver_regiao, ver_rascunho) vão numa mensagem de usuário logo após os resultados,
porque mensagens `tool` só aceitam texto.

O modelo local depende do modo do servidor e pode estar desligado: a disponibilidade é
verificada com timeout curto e cache, e a falha vira mensagem clara, nunca trava.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from typing import Any

import httpx

from cad_ia import config
from cad_ia.ia.execucao import schema_simples
from cad_ia.ia.provedores.base import Disponibilidade, ErroProvedor, Geracao, Provedor, Sessao

log = logging.getLogger("cad_ia.ia.local")

CACHE_DISPONIBILIDADE_S = 20
TIMEOUT_RESPOSTA_S = float(os.environ.get("CAD_IA_LOCAL_TIMEOUT_S", "300"))
MAX_TOKENS = int(os.environ.get("CAD_IA_LOCAL_MAX_TOKENS", "8192"))
# modo plano: raciocínio do Qwen desligado por parâmetro da requisição (chat_template_kwargs.enable_thinking;
# medido no llama.cpp do servidor: some o reasoning_content e a resposta cai de ~100 para ~45 tokens).
# CAD_IA_PLANO_RACIOCINIO=1 liga de novo.
PLANO_RACIOCINIO = os.environ.get("CAD_IA_PLANO_RACIOCINIO") == "1"
_PENSAMENTO = re.compile(r"<think>(.*?)</think>", re.S)


# O codificador de imagem do modelo local roda na CPU (mtmd "using CPU backend"):
# 1600 px levava ~75 s e ocupava todos os núcleos de uma CPU de servidor; 1024 px ~21 s. Reduz antes de mandar.
IMAGEM_MAX_PX = int(os.environ.get("CAD_IA_LOCAL_IMAGEM_MAX", "1024"))


def _reduzir(png: bytes) -> bytes:
    import io

    from PIL import Image

    try:
        img = Image.open(io.BytesIO(png))
        if max(img.size) <= IMAGEM_MAX_PX:
            return png
        img.thumbnail((IMAGEM_MAX_PX, IMAGEM_MAX_PX), Image.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG", optimize=False, compress_level=6)
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - imagem estranha: manda como veio
        return png


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(_reduzir(png)).decode()


def _sem_pensamento(texto: str | None) -> tuple[str, str]:
    """Separa <think>…</think> (se o servidor não separou) do texto visível."""
    if not texto:
        return "", ""
    pensamentos = " ".join(m.strip() for m in _PENSAMENTO.findall(texto))
    visivel = _PENSAMENTO.sub("", texto)
    if "</think>" in visivel:  # <think> aberto no template, só o fechamento veio
        antes, _, visivel = visivel.partition("</think>")
        pensamentos = (pensamentos + " " + antes.strip()).strip()
    return visivel.strip(), pensamentos


class ProvedorLocal(Provedor):
    id = "local"
    nome = "Qwen4 local (servidor)"

    def __init__(self) -> None:
        self._cache: tuple[float, Disponibilidade, str | None] | None = None

    async def _consultar(self) -> tuple[Disponibilidade, str | None]:
        url = config.LOCAL_URL.rstrip("/") + "/models"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(3.0, connect=1.5)) as cliente:
                r = await cliente.get(url)
            r.raise_for_status()
            ids = [m.get("id") for m in r.json().get("data", []) if m.get("id")]
        except (httpx.HTTPError, ValueError) as e:
            return (
                Disponibilidade(
                    False,
                    f"O modelo local não responde em {config.LOCAL_URL} ({type(e).__name__}). "
                    "Ele só fica no ar no modo programação do servidor.",
                ),
                None,
            )
        if not ids:
            return Disponibilidade(False, "O servidor local respondeu, mas sem nenhum modelo carregado."), None
        if config.LOCAL_MODELO in ids:
            return Disponibilidade(True, f"{config.LOCAL_MODELO} no ar em {config.LOCAL_URL}."), config.LOCAL_MODELO
        return (
            Disponibilidade(
                True,
                f"{config.LOCAL_MODELO} não está carregado; usando '{ids[0]}' (pode não ter visão).",
            ),
            ids[0],
        )

    async def _estado(self, forcar: bool = False) -> tuple[Disponibilidade, str | None]:
        agora = time.monotonic()
        if not forcar and self._cache and agora - self._cache[0] < CACHE_DISPONIBILIDADE_S:
            return self._cache[1], self._cache[2]
        disp, modelo = await self._consultar()
        self._cache = (agora, disp, modelo)
        return disp, modelo

    async def disponibilidade(self) -> Disponibilidade:
        return (await self._estado())[0]

    suporta_plano = True

    async def gerar(self, sistema: str, texto: str, imagem: bytes | None = None, max_tokens: int = 1500, esforco: str | None = None) -> Geracao:
        from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

        disp, modelo = await self._estado()
        if not disp.disponivel or not modelo:
            raise ErroProvedor(disp.detalhe)
        conteudo: list[dict[str, Any]] = [{"type": "text", "text": texto}]
        if imagem:
            conteudo.append({"type": "image_url", "image_url": {"url": _data_url(imagem)}})
        cliente = AsyncOpenAI(
            base_url=config.LOCAL_URL, api_key=os.environ.get("CAD_IA_LOCAL_CHAVE", "local"),
            timeout=TIMEOUT_RESPOSTA_S, max_retries=0,
        )
        try:
            resp = await cliente.chat.completions.create(
                model=modelo,
                messages=[{"role": "system", "content": sistema}, {"role": "user", "content": conteudo}],  # type: ignore[arg-type]
                max_tokens=max_tokens,
                extra_body=None if PLANO_RACIOCINIO else {"chat_template_kwargs": {"enable_thinking": False}},
            )
        except (APIConnectionError, APITimeoutError) as e:
            self._cache = None
            raise ErroProvedor(f"o modelo local parou de responder ({type(e).__name__}); o modo do servidor pode ter mudado") from e
        except APIStatusError as e:
            raise ErroProvedor(f"o modelo local recusou a requisição (HTTP {e.status_code}): {e.message}") from e
        finally:
            await cliente.close()
        if not resp.choices:
            raise ErroProvedor("o modelo local devolveu resposta vazia")
        msg = resp.choices[0].message
        extras = msg.model_extra or {}
        visivel, pensado = _sem_pensamento(msg.content)
        g = Geracao(texto=visivel, pensamento=(str(extras.get("reasoning_content") or extras.get("reasoning") or "") + " " + pensado).strip())
        if resp.usage is not None:
            g.entrada, g.saida = int(resp.usage.prompt_tokens or 0), int(resp.usage.completion_tokens or 0)
            tempos = (resp.model_extra or {}).get("timings") or {}
            if isinstance(tempos, dict) and tempos.get("cache_n") is not None:
                g.cache = int(tempos.get("cache_n") or 0)
        if resp.choices[0].finish_reason == "length" and not visivel:
            raise ErroProvedor("o modelo local estourou o limite de tokens do plano sem responder")
        return g

    async def executar(self, sessao: Sessao) -> str:
        from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

        disp, modelo = await self._estado(forcar=True)
        if not disp.disponivel or not modelo:
            raise ErroProvedor(disp.detalhe)
        sessao.emitir("status", {"texto": f"{modelo} (local) analisando o pedido"})

        definicoes: dict[str, dict] = {}

        def ferramentas_da_chamada() -> list[dict]:
            # Lista de novo a cada chamada: usar_ferramentas acrescenta no FIM. No llama.cpp as
            # definições ficam no bloco de sistema, então o cache de prompt vale até a última
            # ferramenta antiga; o resto (mensagem inicial com a imagem e conversa) é reprocessado
            # uma vez, na chamada seguinte à carga.
            lista = []
            for f in sessao.ferramentas_atuais():
                if f.nome not in definicoes:
                    definicoes[f.nome] = {
                        "type": "function",
                        "function": {"name": f.nome, "description": f.descricao, "parameters": schema_simples(f)},
                    }
                lista.append(definicoes[f.nome])
            return lista
        conteudo: list[dict[str, Any]] = [{"type": "text", "text": sessao.texto_inicial}]
        if sessao.imagem_inicial:
            conteudo.append({"type": "image_url", "image_url": {"url": _data_url(sessao.imagem_inicial)}})
        mensagens: list[dict[str, Any]] = [
            {"role": "system", "content": sessao.sistema},
            {"role": "user", "content": conteudo},
        ]

        cliente = AsyncOpenAI(
            base_url=config.LOCAL_URL,
            api_key=os.environ.get("CAD_IA_LOCAL_CHAVE", "local"),
            timeout=TIMEOUT_RESPOSTA_S,
            max_retries=0,
        )
        chamadas = 0
        ultimo_texto = ""
        try:
            for _rodada in range(sessao.max_iteracoes + 5):
                encerrar = chamadas >= sessao.max_iteracoes
                try:
                    resp = await cliente.chat.completions.create(
                        model=modelo,
                        messages=mensagens,  # type: ignore[arg-type]
                        tools=ferramentas_da_chamada(),  # type: ignore[arg-type]
                        tool_choice="none" if encerrar else "auto",
                        max_tokens=MAX_TOKENS,
                    )
                except (APIConnectionError, APITimeoutError) as e:
                    self._cache = None
                    raise ErroProvedor(
                        f"o modelo local parou de responder ({type(e).__name__}); "
                        "o modo do servidor pode ter mudado"
                    ) from e
                except APIStatusError as e:
                    raise ErroProvedor(f"o modelo local recusou a requisição (HTTP {e.status_code}): {e.message}") from e

                if resp.usage is not None:
                    uso = sessao.extras.setdefault("uso", {})
                    uso["entrada"] = uso.get("entrada", 0) + int(resp.usage.prompt_tokens or 0)
                    uso["saida"] = uso.get("saida", 0) + int(resp.usage.completion_tokens or 0)
                    uso["chamadas_modelo"] = uso.get("chamadas_modelo", 0) + 1
                    ida = {"entrada": int(resp.usage.prompt_tokens or 0), "saida": int(resp.usage.completion_tokens or 0), "cache": 0}
                    tempos = (resp.model_extra or {}).get("timings") or {}
                    if isinstance(tempos, dict) and tempos.get("cache_n") is not None:
                        # llama.cpp: tokens do prompt reaproveitados do cache (não reprocessados)
                        ida["cache"] = int(tempos.get("cache_n") or 0)
                        uso["entrada_cache"] = uso.get("entrada_cache", 0) + ida["cache"]
                    uso.setdefault("por_ida", []).append(ida)
                if not resp.choices:
                    raise ErroProvedor("o modelo local devolveu resposta vazia")
                escolha = resp.choices[0]
                msg = escolha.message
                extras = msg.model_extra or {}
                raciocinio = extras.get("reasoning_content") or extras.get("reasoning") or ""
                visivel, pensado = _sem_pensamento(msg.content)
                raciocinio = (str(raciocinio) + " " + pensado).strip()
                if raciocinio:
                    sessao.emitir("pensamento", {"texto": raciocinio[-2000:]})

                if msg.tool_calls and not encerrar:
                    if visivel:
                        ultimo_texto = visivel
                        sessao.emitir("pensamento", {"texto": visivel})
                    mensagens.append(
                        {
                            "role": "assistant",
                            "content": visivel or None,
                            "tool_calls": [
                                {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                                }
                                for tc in msg.tool_calls
                            ],
                        }
                    )
                    imagens: list[tuple[str, bytes]] = []
                    for tc in msg.tool_calls:
                        chamadas += 1
                        try:
                            argumentos = json.loads(tc.function.arguments or "{}")
                            if not isinstance(argumentos, dict):
                                raise ValueError("argumentos não são um objeto JSON")
                        except ValueError as e:
                            texto = f"ERRO: argumentos JSON inválidos ({e}). Refaça a chamada com um objeto JSON válido."
                        else:
                            r = await sessao.executar_ferramenta(tc.function.name, argumentos)
                            texto = r.texto
                            if r.imagem_png:
                                imagens.append((tc.function.name, r.imagem_png))
                        mensagens.append({"role": "tool", "tool_call_id": tc.id, "content": texto})
                    if imagens:
                        partes: list[dict[str, Any]] = [
                            {"type": "text", "text": "Imagens devolvidas pelas ferramentas: " + ", ".join(n for n, _ in imagens)}
                        ]
                        partes += [{"type": "image_url", "image_url": {"url": _data_url(png)}} for _, png in imagens]
                        mensagens.append({"role": "user", "content": partes})
                    continue

                if escolha.finish_reason == "length" and not visivel:
                    raise ErroProvedor("o modelo local estourou o limite de tokens sem responder")
                return visivel or ultimo_texto
            raise ErroProvedor("o modelo local atingiu o limite de iterações sem terminar")
        finally:
            await cliente.close()
