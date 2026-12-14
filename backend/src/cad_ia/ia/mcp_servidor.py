"""Servidor MCP stdio do CAD-IA (`cad-ia mcp [--projeto ID]`).

Expõe o mesmo registro de ferramentas que a IA interna usa, mais:
- listar_projetos, abrir_projeto(projeto_id): escolhem o projeto da sessão;
- finalizar_proposta(descricao): transforma o rascunho em proposta "pendente" (com prévia), que
  aparece na interface para o engenheiro aceitar ou rejeitar;
- descartar_rascunho: joga fora as operações acumuladas.

As ferramentas de edição nunca gravam no desenho: acumulam operações num rascunho em memória.
Escrito contra mcp 2.x (lowlevel Server com on_list_tools/on_call_tool).
"""

from __future__ import annotations

import base64
import logging
import uuid
from typing import Any

import anyio
import mcp.types as mt
from mcp.server import Server
from mcp.server.stdio import stdio_server

from cad_ia import config
from cad_ia.ferramentas_cad.registro import Contexto, Ferramenta, carregar_ferramentas
from cad_ia.ia import execucao
from cad_ia.ia.nucleo import Nucleo
from cad_ia.ia.pedidos import agora
from cad_ia.modelos import Proposta

log = logging.getLogger("cad_ia.mcp")

INSTRUCOES = """\
Ferramentas do CAD-IA para editar plantas elétricas DWG/DXF de um engenheiro eletricista.
As ferramentas do desenho são poucas e recebem `operacao` + `dados` (a descrição de cada uma lista as
operações e seus campos; `*` = obrigatório): consultar, selecao, editar, geometria, desenhar, eletrica,
script, ver.
Fluxo: listar_projetos → abrir_projeto → consultar (operacoes consultar_regiao, buscar, pontos_notaveis;
ver) → editar/desenhar/geometria (inserir_bloco, mover, alterar_atributos, aproximar...) → conferir
(consultar/ver_rascunho, ver/ver_regiao) → finalizar_proposta(descricao). Edições NUNCA vão direto para o desenho: viram uma
proposta que o engenheiro aceita ou rejeita na interface web do CAD-IA.
Regras: consulte antes de editar; posicione grudando em pontos existentes (pontos_notaveis), nunca
em coordenadas inventadas; use os blocos e camadas que já existem no desenho; contas de
engenharia (queda de tensão, seção, ocupação, quadro de cargas) só pelas ferramentas elétricas.
abrir_projeto devolve a `ficha` do desenho (folhas, camadas e blocos com papel, referências). Os ids
dela (G12 = grupo, F2 = folha, muro/parede = referência) valem em `selecao` de qualquer ferramenta,
como S1; descrever_objeto e objetos_na_area dizem o que cada id é.
"""

EXTRAS: dict[str, tuple[str, dict]] = {
    "listar_projetos": (
        "Lista os projetos do CAD-IA (id, nome, versão atual, unidades).",
        {"type": "object", "properties": {}},
    ),
    "abrir_projeto": (
        "Abre um projeto para as próximas ferramentas. Descarta o rascunho de outro projeto, se houver.",
        {
            "type": "object",
            "properties": {"projeto_id": {"type": "string", "description": "id do projeto (de listar_projetos)"}},
            "required": ["projeto_id"],
        },
    ),
    "finalizar_proposta": (
        "Envia as operações do rascunho como proposta pendente (com prévia) para o engenheiro aceitar "
        "ou rejeitar na interface. Depois disso começa um rascunho novo.",
        {
            "type": "object",
            "properties": {
                "descricao": {"type": "string", "description": "Resumo curto do que a proposta muda, em português."}
            },
            "required": ["descricao"],
        },
    ),
    "descartar_rascunho": (
        "Descarta todas as operações do rascunho atual (nada é enviado ao engenheiro).",
        {"type": "object", "properties": {}},
    ),
}


class ErroMCP(Exception):
    pass


class SessaoMCP:
    """Estado de uma conexão MCP: projeto aberto e rascunho da proposta."""

    def __init__(
        self,
        projeto_id: str | None = None,
        nucleo: Nucleo | None = None,
        ferramentas: dict[str, Ferramenta] | None = None,
    ) -> None:
        self.nucleo = nucleo or Nucleo()
        self.ferramentas = ferramentas if ferramentas is not None else carregar_ferramentas()
        from cad_ia.ia.consolidadas import consolidar

        self.consolidadas = consolidar(self.ferramentas)  # apresentação das ferramentas (nomes antigos seguem chamáveis)
        self.projeto_id: str | None = None
        self.rascunho: Proposta | None = None
        self.extras: dict[str, Any] = {"origem": "mcp"}
        if projeto_id:
            self.abrir(projeto_id)

    def _novo_rascunho(self, projeto_id: str) -> Proposta:
        projeto = self.nucleo.obter_projeto(projeto_id)
        return Proposta(
            id=uuid.uuid4().hex[:12],
            projeto_id=projeto_id,
            versao_base=projeto.versao_atual,
            criada_em=agora(),
            status="rascunho",
        )

    def abrir(self, projeto_id: str) -> dict:
        try:
            projeto = self.nucleo.obter_projeto(projeto_id)
        except Exception as e:  # noqa: BLE001
            raise ErroMCP(f"projeto não encontrado: {projeto_id}") from e
        descartadas = 0
        if self.rascunho is not None and self.rascunho.projeto_id != projeto_id:
            descartadas = len(self.rascunho.operacoes)
        if self.rascunho is None or self.rascunho.projeto_id != projeto_id:
            self.rascunho = self._novo_rascunho(projeto_id)
            self.extras.pop("selecoes", None)  # conjuntos (S1...) valem só para o projeto em que nasceram
        self.projeto_id = projeto_id
        retorno = {
            "projeto_id": projeto.id,
            "nome": projeto.nome,
            "versao_atual": projeto.versao_atual,
            "unidades": projeto.unidades,
            "extensao": projeto.extensao.model_dump() if projeto.extensao else None,
            "operacoes_no_rascunho": len(self.rascunho.operacoes),
        }
        ficha = self._ficha(projeto)
        if ficha:
            retorno["ficha"] = ficha
        if descartadas:
            retorno["aviso"] = f"rascunho do projeto anterior com {descartadas} operação(ões) descartado"
        return retorno

    def _ficha(self, projeto: Any) -> str | None:
        """Ficha do projeto (índice semântico da versão atual); None se o índice não está disponível."""
        try:
            from cad_ia.documento import indice as I
            from cad_ia.documento.indice_servico import indice_de

            ind = indice_de(self.nucleo.abrir_documento(projeto.id, projeto.versao_atual))
            return I.ficha(ind) if ind is not None else None
        except Exception:  # noqa: BLE001 - a ficha é uma ajuda: abrir o projeto não pode falhar por ela
            log.warning("ficha do projeto indisponível", exc_info=True)
            return None

    def contexto(self) -> Contexto:
        if not self.projeto_id or self.rascunho is None:
            raise ErroMCP("nenhum projeto aberto: chame listar_projetos e abrir_projeto primeiro")
        if not self.rascunho.operacoes:
            # rascunho vazio acompanha a versão atual (o engenheiro pode ter aceitado algo na interface)
            atual = self.nucleo.obter_projeto(self.projeto_id).versao_atual
            self.rascunho.versao_base = atual
        return Contexto(
            projeto_id=self.projeto_id,
            versao_base=self.rascunho.versao_base,
            rascunho=self.rascunho,
            extras=self.extras,
        )

    def finalizar(self, descricao: str) -> dict:
        ctx = self.contexto()
        proposta = ctx.rascunho
        if not proposta.operacoes:
            raise ErroMCP("o rascunho não tem operações; nada a propor")
        proposta.descricao = descricao.strip() or f"Proposta com {len(proposta.operacoes)} operação(ões)."
        try:
            self.nucleo.preparar_previa(proposta)
        except Exception as e:  # noqa: BLE001
            log.exception("prévia falhou")
            proposta.avisos.append(f"A prévia não pôde ser calculada: {type(e).__name__}: {e}")
        proposta.status = "pendente"
        self.nucleo.salvar_proposta(proposta)
        try:
            self.nucleo.anexar_conversa(
                proposta.projeto_id,
                {
                    "tipo": "resposta",
                    "papel": "ia",
                    "origem": "mcp",
                    "pedido_id": None,
                    "texto": proposta.descricao,
                    "proposta_id": proposta.id,
                    "status": "concluido",
                    "provedor": "mcp",
                    "em": agora().isoformat(),
                },
            )
        except Exception:  # noqa: BLE001
            log.exception("falha ao anexar à conversa")
        previa = proposta.previa
        self.rascunho = self._novo_rascunho(proposta.projeto_id)
        return {
            "proposta_id": proposta.id,
            "status": "pendente",
            "operacoes": len(proposta.operacoes),
            "previa": {
                "adicionadas": len(previa.adicionadas),
                "removidas": len(previa.removidas),
                "modificadas": len(previa.modificadas),
            }
            if previa
            else None,
            "avisos": proposta.avisos,
            "mensagem": "Proposta enviada; o engenheiro aceita ou rejeita na interface do CAD-IA.",
        }

    def descartar(self) -> dict:
        ctx = self.contexto()
        n = len(ctx.rascunho.operacoes)
        self.rascunho = self._novo_rascunho(ctx.projeto_id)
        return {"descartadas": n}

    def listar(self) -> dict:
        return {
            "projetos": [
                {
                    "id": p.id,
                    "nome": p.nome,
                    "versao_atual": p.versao_atual,
                    "unidades": p.unidades,
                    "arquivo_original": p.arquivo_original,
                }
                for p in self.nucleo.listar_projetos()
            ],
            "aberto": self.projeto_id,
        }

    def chamar(self, nome: str, argumentos: dict) -> execucao.ResultadoFerramenta:
        """Síncrono. Nunca levanta exceção."""
        try:
            if nome == "listar_projetos":
                return execucao.formatar_resultado(self.listar())
            if nome == "abrir_projeto":
                return execucao.formatar_resultado(self.abrir(str(argumentos.get("projeto_id", ""))))
            if nome == "finalizar_proposta":
                return execucao.formatar_resultado(self.finalizar(str(argumentos.get("descricao", ""))))
            if nome == "descartar_rascunho":
                return execucao.formatar_resultado(self.descartar())
            f = self.consolidadas.get(nome) or self.ferramentas.get(nome)
            if f is None:
                return execucao.erro(f"ferramenta desconhecida: {nome}")
            return execucao.executar_ferramenta(f, self.contexto(), argumentos)
        except ErroMCP as e:
            return execucao.erro(str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("falha em %s", nome)
            return execucao.erro(f"falha interna em {nome}: {type(e).__name__}: {e}")

    def lista_de_ferramentas(self) -> list[mt.Tool]:
        tools = [
            mt.Tool.model_validate({"name": nome, "description": desc, "inputSchema": schema})
            for nome, (desc, schema) in EXTRAS.items()
        ]
        modo = config.MCP_FERRAMENTAS
        listadas = []
        if modo in ("consolidadas", "ambas"):
            listadas += list(self.consolidadas.values())
        if modo in ("todas", "ambas"):
            listadas += list(self.ferramentas.values())
        for f in listadas:
            tools.append(
                mt.Tool.model_validate(
                    {
                        "name": f.nome,
                        "description": f.descricao + (" (edição: entra no rascunho da proposta)" if f.edita else ""),
                        "inputSchema": f.schema(),
                        "annotations": {"readOnlyHint": not f.edita, "destructiveHint": False},
                    }
                )
            )
        return tools


def para_resultado_mcp(r: execucao.ResultadoFerramenta) -> mt.CallToolResult:
    conteudo: list[dict[str, Any]] = [{"type": "text", "text": r.texto}]
    if r.imagem_png:
        conteudo.append({"type": "image", "data": base64.b64encode(r.imagem_png).decode(), "mimeType": "image/png"})
    return mt.CallToolResult.model_validate({"content": conteudo, "isError": r.erro})


def criar_servidor(sessao: SessaoMCP) -> Server:
    ferramentas = sessao.lista_de_ferramentas()
    trava = anyio.Lock()

    async def on_list_tools(ctx: Any, params: Any) -> mt.ListToolsResult:
        return mt.ListToolsResult(tools=ferramentas)

    async def on_call_tool(ctx: Any, params: Any) -> mt.CallToolResult:
        async with trava:
            r = await anyio.to_thread.run_sync(sessao.chamar, params.name, dict(params.arguments or {}))
        return para_resultado_mcp(r)

    return Server(
        "cad-ia",
        version="0.1.0",
        instructions=INSTRUCOES,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def servir(projeto_id: str | None = None) -> None:
    sessao = SessaoMCP(projeto_id)
    servidor = criar_servidor(sessao)
    async with stdio_server() as (leitura, escrita):
        await servidor.run(leitura, escrita, servidor.create_initialization_options())


def main(projeto_id: str | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")  # stderr
    anyio.run(servir, projeto_id)
