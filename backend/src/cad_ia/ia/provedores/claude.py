"""Provedor "claude": claude-agent-sdk usando o Claude Code logado nesta máquina (assinatura).

As ferramentas do registro viram um servidor MCP em processo (`create_sdk_mcp_server`). Nenhuma
ferramenta embutida do Claude Code fica disponível (`tools=[]`): nada de arquivo, shell ou web.
Configurações do usuário (~/.claude: MCPs, hooks, CLAUDE.md, skills) não são carregadas
(`setting_sources=[]` + `strict_mcp_config`), e a sessão não é gravada em disco.

API conferida em claude-agent-sdk 0.2.193 (backend/.venv): query(prompt=AsyncIterable[dict]),
ClaudeAgentOptions(tools, allowed_tools, mcp_servers, strict_mcp_config, setting_sources,
permission_mode, system_prompt, model, max_turns, effort, extra_args, stderr, client_app),
SdkMcpTool(name, description, input_schema, handler, annotations), create_sdk_mcp_server.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from cad_ia import config
from cad_ia.ia.execucao import schema_simples
from cad_ia.ia.nucleo import dir_dados
from cad_ia.ia.provedores.base import Disponibilidade, ErroProvedor, Geracao, Provedor, Sessao

log = logging.getLogger("cad_ia.ia.claude")

NOME_SERVIDOR_MCP = "cad"
ESFORCO = os.environ.get("CAD_IA_CLAUDE_ESFORCO") or None  # low|medium|high|xhigh|max
CACHE_DISPONIBILIDADE_S = 300


def _descricao_stub(f) -> str:
    primeira = (f.descricao or "").split(". ")[0].strip().rstrip(".")
    if len(primeira) > 90:
        primeira = primeira[:87] + "..."
    return f"(sob demanda) {primeira}. Veja os parâmetros com usar_ferramentas antes de usar."


_CHAVES_SEM_DESCRICAO = {"description", "title", "default", "examples", "example"}


def esquema_enxuto(no: Any) -> Any:
    """Esquema real da ferramenta sem as descrições dos campos: só propriedades, tipos, enums e
    `required`. Dá ao modelo a forma certa dos argumentos dos stubs sem o peso do texto."""
    if isinstance(no, list):
        return [esquema_enxuto(v) for v in no]
    if not isinstance(no, dict):
        return no
    saida: dict[str, Any] = {}
    for k, v in no.items():
        if k in _CHAVES_SEM_DESCRICAO:
            continue
        if k in ("properties", "$defs", "definitions") and isinstance(v, dict):
            # nomes de campo, não palavras-chave: um campo chamado "description" fica
            saida[k] = {nome: esquema_enxuto(sub) for nome, sub in v.items()}
        else:
            saida[k] = esquema_enxuto(v)
    return saida


def desembrulhar_argumentos(args: Any, propriedades: set[str] | None = None) -> dict[str, Any]:
    """Conserta argumentos mandados no formato errado do esquema livre antigo: o modelo punha tudo
    dentro de `additionalProperties` (objeto ou JSON em texto) e/ou `type: "object"` como chave.
    Campos reais da ferramenta com esses nomes não são tocados."""
    if not isinstance(args, dict):
        return {}
    propriedades = propriedades or set()
    if "additionalProperties" not in args and not (args.get("type") == "object" and "type" not in propriedades):
        return args
    resto = {k: v for k, v in args.items() if k not in ("type", "additionalProperties") or k in propriedades}
    interno = args.get("additionalProperties") if "additionalProperties" not in propriedades else None
    if isinstance(interno, str):
        try:
            interno = json.loads(interno)
        except ValueError:
            interno = None
    if isinstance(interno, dict):
        resto = {**interno, **resto}  # o que veio solto na raiz prevalece
    return resto


def montar_ferramentas_sdk(sessao: Sessao) -> list:
    """Ferramentas do servidor MCP em processo.

    Ativas vão com a definição completa; as sob demanda viram stubs (nome + 1 frase + esquema
    real sem descrições; o esquema livre antigo fazia o modelo mandar os argumentos dentro de
    `additionalProperties`). A lista não muda no meio da sessão (o SDK não repassa tools/list_changed), então o
    cache de prompt, que começa pelas ferramentas, fica intacto; usar_ferramentas devolve os
    parâmetros das sob demanda no próprio resultado (no fim da conversa).
    """
    from claude_agent_sdk import SdkMcpTool, ToolAnnotations

    ferramentas_sdk = []
    stubs = {f.nome for f in sessao.ferramentas_sob_demanda()}
    for f in [*sessao.ferramentas_atuais(), *sessao.ferramentas_sob_demanda()]:

        async def handler(args: dict[str, Any], _nome: str = f.nome, _props: frozenset = frozenset(f.schema().get("properties", {}))) -> dict[str, Any]:
            r = await sessao.executar_ferramenta(_nome, desembrulhar_argumentos(args, set(_props)))
            conteudo: list[dict[str, Any]] = [{"type": "text", "text": r.texto}]
            if r.imagem_png:
                conteudo.append(
                    {"type": "image", "data": base64.b64encode(r.imagem_png).decode(), "mimeType": "image/png"}
                )
            return {"content": conteudo, "is_error": r.erro}

        stub = f.nome in stubs
        ferramentas_sdk.append(
            SdkMcpTool(
                name=f.nome,
                description=_descricao_stub(f) if stub else f.descricao,
                input_schema=esquema_enxuto(schema_simples(f)) if stub else f.schema(),
                handler=handler,
                annotations=ToolAnnotations(readOnlyHint=not f.edita, maxResultSizeChars=200_000),
            )
        )
    return ferramentas_sdk


def tamanho_definicoes_sdk(ferramentas_sdk: list) -> int:
    """Caracteres (nome + descrição + esquema) das ferramentas como vão ao Claude."""
    return sum(
        len(json.dumps({"name": t.name, "description": t.description, "input_schema": t.input_schema}, ensure_ascii=False))
        for t in ferramentas_sdk
    )


def _caminho_cli() -> str | None:
    """CLI usado pelo SDK: o embutido no pacote; senão, o `claude` do PATH."""
    try:
        import claude_agent_sdk

        embutido = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
        if embutido.is_file():
            return str(embutido)
    except ImportError:
        return None
    return shutil.which("claude")


class ProvedorClaude(Provedor):
    id = "claude"
    nome = "Claude Opus (completo)"
    # O servidor MCP em processo do SDK descarta notifications/tools/list_changed (ver
    # claude_agent_sdk/_internal/sdk_mcp_bridge.py): a lista de ferramentas é fixa na sessão.
    ferramentas_dinamicas = False

    def __init__(self) -> None:
        self._cache: tuple[float, Disponibilidade] | None = None

    @property
    def modelo(self) -> str:
        return config.CLAUDE_MODELO

    async def disponibilidade(self) -> Disponibilidade:
        agora = time.monotonic()
        if self._cache and agora - self._cache[0] < CACHE_DISPONIBILIDADE_S:
            return self._cache[1]
        resultado = await self._verificar()
        self._cache = (agora, resultado)
        return resultado

    async def _verificar(self) -> Disponibilidade:
        cli = _caminho_cli()
        if not cli:
            return Disponibilidade(False, "claude-agent-sdk ou o CLI do Claude Code não está instalado.")
        try:
            proc = await asyncio.create_subprocess_exec(
                cli, "auth", "status",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            saida, _ = await asyncio.wait_for(proc.communicate(), timeout=8)
        except (OSError, asyncio.TimeoutError) as e:
            return Disponibilidade(False, f"Não consegui consultar o login do Claude Code ({type(e).__name__}).")
        try:
            status = json.loads(saida.decode() or "{}")
        except ValueError:
            status = {}
        if not status.get("loggedIn"):
            return Disponibilidade(
                False, "Claude Code não está logado nesta máquina (rode `claude` e faça /login)."
            )
        plano = status.get("subscriptionType") or status.get("authMethod") or "?"
        return Disponibilidade(True, f"Claude Code logado ({plano}), modelo {self.modelo}.")

    def tamanho_definicoes(self, sessao: Sessao) -> int:
        return tamanho_definicoes_sdk(montar_ferramentas_sdk(sessao))

    suporta_plano = True

    async def gerar(self, sistema: str, texto: str, imagem: bytes | None = None, max_tokens: int = 1500, esforco: str | None = None) -> Geracao:
        """Modo plano: UMA volta, sem ferramentas (`tools=[]`, sem servidor MCP, `max_turns=1`)."""
        try:
            from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query
        except ImportError as e:  # pragma: no cover - dependência instalada
            raise ErroProvedor(f"claude-agent-sdk indisponível: {e}") from e

        stderr_linhas: list[str] = []

        def ao_stderr(linha: str) -> None:
            stderr_linhas.append(linha)
            del stderr_linhas[:-40]

        opcoes = ClaudeAgentOptions(
            tools=[],
            max_buffer_size=64 * 1024 * 1024,
            allowed_tools=[],
            strict_mcp_config=True,
            setting_sources=[],
            permission_mode="dontAsk",
            system_prompt=sistema,
            model=self.modelo,
            max_turns=1,
            effort=(esforco or config.CLAUDE_ESFORCO_PLANO),  # type: ignore[arg-type]
            cwd=str(dir_dados()) if dir_dados().is_dir() else None,
            extra_args={"no-session-persistence": None},
            stderr=ao_stderr,
            client_app="cad-ia/0.1",
        )
        conteudo: list[dict[str, Any]] = []
        if imagem:
            conteudo.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(imagem).decode()}})
        conteudo.append({"type": "text", "text": texto})

        async def mensagens() -> AsyncIterator[dict[str, Any]]:
            yield {"type": "user", "message": {"role": "user", "content": conteudo}, "parent_tool_use_id": None, "session_id": ""}

        g = Geracao(texto="")
        blocos: list[str] = []
        fluxo = query(prompt=mensagens(), options=opcoes)
        try:
            async for msg in fluxo:
                if isinstance(msg, AssistantMessage):
                    if msg.error:
                        raise ErroProvedor(f"erro do Claude: {msg.error}")
                    blocos += [b.text for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
                elif isinstance(msg, ResultMessage):
                    u = msg.usage or {}
                    g.entrada = int(u.get("input_tokens") or 0)
                    g.saida = int(u.get("output_tokens") or 0)
                    g.cache = int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)
                    g.custo_usd = round(msg.total_cost_usd, 4) if msg.total_cost_usd else None
                    if msg.is_error and msg.subtype != "error_max_turns":
                        detalhe = "; ".join(msg.errors or []) or msg.result or msg.subtype
                        raise ErroProvedor(f"o Claude terminou com erro ({detalhe})")
                    if msg.result:
                        blocos = [msg.result]
        except ErroProvedor:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            cauda = " ".join(l.strip() for l in stderr_linhas[-3:])
            raise ErroProvedor(f"falha ao falar com o Claude Code: {type(e).__name__}: {e} {cauda}".strip()) from e
        finally:
            await fluxo.aclose()
        g.texto = "\n".join(blocos).strip()
        return g

    async def executar(self, sessao: Sessao) -> str:
        try:
            from claude_agent_sdk import (
                AssistantMessage,
                ClaudeAgentOptions,
                ResultMessage,
                SystemMessage,
                TextBlock,
                ThinkingBlock,
                ToolUseBlock,
                create_sdk_mcp_server,
                query,
            )
        except ImportError as e:  # pragma: no cover - dependência instalada
            raise ErroProvedor(f"claude-agent-sdk indisponível: {e}") from e

        ferramentas_sdk = montar_ferramentas_sdk(sessao)
        servidor = create_sdk_mcp_server(NOME_SERVIDOR_MCP, "0.1.0", ferramentas_sdk)
        permitidas = [f"mcp__{NOME_SERVIDOR_MCP}__{t.name}" for t in ferramentas_sdk]

        stderr_linhas: list[str] = []

        def ao_stderr(linha: str) -> None:
            stderr_linhas.append(linha)
            del stderr_linhas[:-40]
            log.debug("claude stderr: %s", linha.rstrip())

        opcoes = ClaudeAgentOptions(
            tools=[],  # nenhuma ferramenta embutida (arquivo/shell/web)
            # o padrão (1 MB) estoura com imagens de plantas densas (ver_regiao)
            max_buffer_size=64 * 1024 * 1024,
            allowed_tools=permitidas,
            mcp_servers={NOME_SERVIDOR_MCP: servidor},
            strict_mcp_config=True,
            setting_sources=[],
            permission_mode="dontAsk",
            system_prompt=sessao.sistema,
            model=self.modelo,
            max_turns=sessao.max_iteracoes + 10,
            effort=(sessao.extras.get("esforco") or config.CLAUDE_ESFORCO_AGENTE),  # type: ignore[arg-type]
            cwd=str(dir_dados()) if dir_dados().is_dir() else None,
            extra_args={"no-session-persistence": None},
            stderr=ao_stderr,
            client_app="cad-ia/0.1",
        )

        conteudo: list[dict[str, Any]] = []
        if sessao.imagem_inicial:
            conteudo.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(sessao.imagem_inicial).decode(),
                    },
                }
            )
        conteudo.append({"type": "text", "text": sessao.texto_inicial})

        async def mensagens() -> AsyncIterator[dict[str, Any]]:
            yield {
                "type": "user",
                "message": {"role": "user", "content": conteudo},
                "parent_tool_use_id": None,
                "session_id": "",
            }

        ultimo_texto = ""
        texto_pendente = ""
        por_ida: dict[str, dict[str, int]] = {}  # message_id -> tokens (blocos de uma mesma ida repetem o id)
        resultado_final: str | None = None
        fluxo = query(prompt=mensagens(), options=opcoes)
        try:
            async for msg in fluxo:
                if isinstance(msg, SystemMessage) and msg.subtype == "init":
                    servidores = msg.data.get("mcp_servers") or []
                    for s in servidores:
                        if s.get("name") == NOME_SERVIDOR_MCP and s.get("status") in ("failed", "error"):
                            raise ErroProvedor(f"servidor de ferramentas do CAD não conectou: {s.get('status')}")
                    sessao.emitir("status", {"texto": f"Claude ({msg.data.get('model') or self.modelo}) analisando o pedido"})
                elif isinstance(msg, AssistantMessage):
                    if msg.parent_tool_use_id:
                        continue
                    if msg.usage:
                        u_ida = msg.usage
                        por_ida[msg.message_id or f"ida{len(por_ida) + 1}"] = {
                            "entrada": int(u_ida.get("input_tokens") or 0),
                            "saida": int(u_ida.get("output_tokens") or 0),
                            "cache": int(u_ida.get("cache_read_input_tokens") or 0)
                            + int(u_ida.get("cache_creation_input_tokens") or 0),
                        }
                        sessao.extras.setdefault("uso", {})["por_ida"] = list(por_ida.values())
                    if msg.error:
                        raise ErroProvedor(f"erro do Claude: {msg.error}")
                    # Texto só vira "pensamento" quando há mais turnos depois dele; o último
                    # texto é a resposta final, que o orquestrador emite como "mensagem".
                    if texto_pendente:
                        sessao.emitir("pensamento", {"texto": texto_pendente})
                        texto_pendente = ""
                    tem_ferramenta = any(isinstance(b, ToolUseBlock) for b in msg.content)
                    for bloco in msg.content:
                        if isinstance(bloco, TextBlock) and bloco.text.strip():
                            ultimo_texto = bloco.text.strip()
                            if tem_ferramenta:
                                sessao.emitir("pensamento", {"texto": ultimo_texto})
                            else:
                                texto_pendente = ultimo_texto
                        elif isinstance(bloco, ThinkingBlock) and bloco.thinking.strip():
                            sessao.emitir("pensamento", {"texto": bloco.thinking.strip()})
                elif isinstance(msg, ResultMessage):
                    # uso/custo primeiro: um erro (inclusive error_max_turns) também gastou tokens
                    custo = msg.total_cost_usd
                    u = msg.usage or {}
                    sessao.extras.setdefault("uso", {}).update({
                        "entrada": int(u.get("input_tokens") or 0),
                        "entrada_cache": int(u.get("cache_read_input_tokens") or 0)
                        + int(u.get("cache_creation_input_tokens") or 0),
                        "saida": int(u.get("output_tokens") or 0),
                        "chamadas_modelo": msg.num_turns,
                        "custo_usd": round(custo, 4) if custo else None,
                    })
                    if msg.is_error:
                        if msg.subtype == "error_max_turns":
                            raise ErroProvedor("o Claude atingiu o limite de iterações sem terminar")
                        detalhe = "; ".join(msg.errors or []) or msg.result or msg.subtype
                        if msg.api_error_status:
                            detalhe = f"HTTP {msg.api_error_status}: {detalhe}"
                        raise ErroProvedor(f"o Claude terminou com erro ({detalhe})")
                    resultado_final = (msg.result or "").strip()
                    log.info(
                        "claude: %s turnos, %.1f s%s", msg.num_turns, msg.duration_ms / 1000,
                        f", custo equivalente US$ {custo:.3f}" if custo else "",
                    )
        except ErroProvedor:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - CLIConnectionError, ProcessError...
            cauda = " ".join(l.strip() for l in stderr_linhas[-3:])
            raise ErroProvedor(f"falha ao falar com o Claude Code: {type(e).__name__}: {e} {cauda}".strip()) from e
        finally:
            # `async for` não fecha o gerador ao ser cancelado; fechar encerra o subprocesso.
            await fluxo.aclose()

        return resultado_final if resultado_final else ultimo_texto


class ProvedorClaudeRapido(ProvedorClaude):
    """Mesmo caminho do Claude (assinatura), com o modelo rápido (Haiku)."""

    id = "claude-rapido"
    nome = "Claude Haiku (rápido)"

    @property
    def modelo(self) -> str:
        return config.CLAUDE_MODELO_RAPIDO
