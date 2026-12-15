"""Orquestrador dos pedidos à IA.

Fluxo: NovoPedido → Pedido + proposta rascunho → contexto (imagem + dados) → loop de ferramentas no
provedor → proposta "pendente" com prévia (se tiver operações) ou descartada → resposta gravada,
anexada à conversa e emitida como evento. Cada pedido roda numa tarefa asyncio; eventos vão para
o jsonl do pedido e para o SSE ao vivo.
"""

from __future__ import annotations

import asyncio
import re
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from typing import Any

from cad_ia import config
from cad_ia.ferramentas_cad.registro import Contexto, Ferramenta, carregar_ferramentas
from cad_ia.ia import comandos, execucao, memoria, plano
from cad_ia.ia.comandos import ATALHO_TIPOS, e_comando_apagar  # noqa: F401 - reexporta
from cad_ia.ia.catalogo import Catalogo, CatalogoConsolidado, assunto_eletrico, filtrar_ferramentas, separar_ferramentas  # noqa: F401 - reexporta
from cad_ia.ia.contexto import PreSelecao, _indice_do_doc, imagem_do_plano, montar_contexto, preselecionar
from cad_ia.ia.nucleo import Nucleo
from cad_ia.ia.pedidos import Canal, agora, localizar_pedido, salvar_pedido
from cad_ia.ia.prompt import SISTEMA, sistema_agente
from cad_ia.ia.provedores import ErroProvedor, Geracao, Provedor, Sessao, provedores
from cad_ia.modelos import NovoPedido, Pedido, Proposta

log = logging.getLogger("cad_ia.ia")

PRAZO_S = float(os.environ.get("CAD_IA_IA_PRAZO_S", "900"))
MAX_FERRAMENTAS = int(os.environ.get("CAD_IA_IA_MAX_FERRAMENTAS", "40"))
LIMITE_ARGUMENTOS_EVENTO = 1500


DEPURAR = os.environ.get("CAD_IA_DEPURAR") == "1"  # eventos com texto inicial e resultados (diagnóstico)


class ErroPedido(Exception):
    """Pedido inválido (projeto/proposta/provedor inexistente). `codigo` = status HTTP sugerido."""

    def __init__(self, mensagem: str, codigo: int = 400) -> None:
        super().__init__(mensagem)
        self.codigo = codigo


def _argumentos_para_evento(argumentos: Any) -> Any:
    try:
        texto = json.dumps(argumentos, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"_texto": str(argumentos)[:LIMITE_ARGUMENTOS_EVENTO]}
    if len(texto) <= LIMITE_ARGUMENTOS_EVENTO:
        return argumentos
    return {"_resumido": texto[:LIMITE_ARGUMENTOS_EVENTO] + "…"}


def _nome_e_dados(f: Any, nome: str, argumentos: Any) -> tuple[str, Any]:
    """Evento `ferramenta`: com as ferramentas consolidadas, o nome é o da OPERAÇÃO (apagar, buscar...) e os
    argumentos são os `dados`; a interface e o histórico continuam vendo os nomes de sempre."""
    if getattr(f, "operacoes", None) is not None and isinstance(argumentos, dict) and argumentos.get("operacao") in f.operacoes:
        dados = argumentos.get("dados") if isinstance(argumentos.get("dados"), dict) else {k: v for k, v in argumentos.items() if k != "operacao"}
        return str(argumentos["operacao"]), dados
    return nome, argumentos


def _descricao_da_resposta(resposta: str, n_ops: int) -> str:
    texto = (resposta or "").strip()
    if not texto:
        return f"Proposta com {n_ops} operação(ões)."
    primeiro = texto.split("\n\n")[0].strip()
    return primeiro if len(primeiro) <= 500 else primeiro[:497] + "..."


def uso_vazio() -> dict:
    """Esqueleto do `uso` de todo pedido (os provedores acrescentam tokens e `por_ida`)."""
    return {
        "entrada": 0,
        "entrada_cache": 0,
        "saida": 0,
        "chamadas_modelo": 0,
        "por_ida": [],  # [{"entrada", "saida", "cache"}] por ida ao modelo, quando o provedor informa
        "ferramentas": 0,
        "caracteres_resultados": 0,
        "imagens": 0,
        "segundos": 0.0,
        "tamanho_inicial": {"sistema": 0, "ferramentas": 0, "texto": 0},
        "modo": "agente",  # "plano" (1 ida sem ferramentas) | "agente" (laço de ferramentas) | "atalho"
        "nivel": 2,  # 0 = sem IA (comando reconhecido) | 1 = plano | 2 = agente
        "escalou": False,  # o plano falhou e o pedido seguiu pelo agente
    }


def somar_uso(destino: dict, origem: dict) -> None:
    """Soma o consumo de uma etapa (plano ou agente) no `uso` do pedido; o provedor Claude regrava os
    totais com os da etapa dele, então cada etapa usa um dicionário próprio."""
    for chave in ("entrada", "entrada_cache", "saida", "chamadas_modelo"):
        destino[chave] = int(destino.get(chave) or 0) + int(origem.get(chave) or 0)
    destino["por_ida"] = list(destino.get("por_ida") or []) + list(origem.get("por_ida") or [])
    if origem.get("custo_usd"):
        destino["custo_usd"] = round(float(destino.get("custo_usd") or 0) + float(origem["custo_usd"]), 4)


def completar_uso(uso: dict, segundos: float) -> dict:
    """Garante os campos de `uso` mesmo em erro/cancelamento (o provedor pode ter parado antes
    de informar totais): totais a partir de `por_ida` quando faltam."""
    por_ida = uso.get("por_ida") or []
    for chave, campo in (("entrada", "entrada"), ("saida", "saida"), ("entrada_cache", "cache")):
        if not uso.get(chave) and por_ida:
            uso[chave] = sum(int(i.get(campo) or 0) for i in por_ida)
        uso.setdefault(chave, 0)
    if not uso.get("chamadas_modelo"):
        uso["chamadas_modelo"] = len(por_ida)
    for chave, padrao in uso_vazio().items():
        uso.setdefault(chave, padrao)
    uso["segundos"] = round(segundos, 2)
    return uso


NOMES_CURTOS = {"local": "Qwen local", "claude-rapido": "Claude Haiku", "claude": "Claude Opus"}


def nome_curto(provedor_id: str) -> str:
    return NOMES_CURTOS.get(provedor_id, provedor_id)


@dataclass
class Roteamento:
    modo: str  # "plano" | "agente" | "auto" (o efetivo)
    provedor_plano: str | None  # Nível 1 (None = sem plano: vai direto ao agente)
    provedor_agente: str  # Nível 2
    queda: str = ""  # por que o provedor do plano mudou (vazio = não mudou)


def rotear(
    provedor_pedido: str,
    forcado: bool,
    modo: str,
    plano_cfg: str | None,
    agente_cfg: str | None,
    suporta_plano: dict[str, bool],
    disponivel: dict[str, bool],
) -> Roteamento:
    """Escolha dos provedores por nível (função pura, testável).

    - O usuário pode forçar o provedor (`forcado`): os dois níveis usam o dele.
    - Sem forçar: o Nível 1 usa `plano_cfg` e o Nível 2 usa `agente_cfg`; o que não estiver configurado (ou não
      existir) usa o provedor do pedido.
    - Provedor do plano sem suporte a plano ou indisponível: cai para o do agente (se esse suporta e está no ar);
      senão, em `auto`, o pedido vai direto ao agente (`provedor_plano=None`).
    - `modo="agente"`: sem plano."""
    def escolher(cfg: str | None) -> str:
        return cfg if (not forcado and cfg and cfg in suporta_plano) else provedor_pedido

    agente = escolher(agente_cfg)
    if modo == "agente":
        return Roteamento(modo, None, agente)
    plano_id = escolher(plano_cfg)
    queda = ""
    if not (suporta_plano.get(plano_id) and disponivel.get(plano_id, True)):
        motivo = "não suporta o modo plano" if not suporta_plano.get(plano_id) else "está indisponível"
        if plano_id != agente and suporta_plano.get(agente) and disponivel.get(agente, True):
            queda = f"{nome_curto(plano_id)} {motivo}; o plano usa {nome_curto(agente)}"
            plano_id = agente
        elif modo == "auto":
            return Roteamento(modo, None, agente, f"{nome_curto(plano_id)} {motivo}; indo direto ao agente")
    return Roteamento(modo, plano_id, agente, queda)


_ACOES = {
    "mover": "mover", "afastar": "afastar", "aproximar": "aproximar", "passar": "mover", "alinhar": "alinhar", "deslocar": "deslocar",
    "apagar": "apagar", "copiar": "copiar", "girar": "girar", "propriedades": "trocar a camada/cor", "atributos": "alterar os atributos",
    "texto": "trocar o texto", "substituir_texto": "trocar o texto", "inserir": "inserir o símbolo", "inserir_bloco": "inserir o símbolo",
    "percurso": "desenhar o percurso", "distribuir": "distribuir",
}
_CAUSAS = (  # (padrão no motivo interno, causa em uma frase, sugestão concreta)
    (r"sobrepos|sem espa[cç]o livre|n[aã]o cabem", "o resultado ficaria sobre outros itens do desenho",
     "marque a caixa e a linha (ou o texto) que servem de referência, ou diga a direção e a distância (ex.: «leste, 2 m»)"),
    (r"FORA d[ao]|fora da [aá]rea marcada", "o programa mexeria em itens que você não marcou", "marque só o que deve mudar"),
    (r"extens[aã]o", "o resultado sairia da área do desenho", "diga para onde quer mover (direção e distância)"),
    (r"perguntou de novo|pergunta", "faltou informação e só cabia uma pergunta", "diga o item, a direção e o valor no mesmo pedido (ex.: «caixa marcada, leste, 2 m»)"),
    (r"n[aã]o (?:existe|é conjunto)|vazio|nenhum", "não achei o que o pedido cita", "marque na planta o que deve mudar"),
)


def mensagem_falha(motivo: str, programas: list[str]) -> str:
    """Resposta final quando nada deu certo: o que foi tentado em uma frase, por que não vale e UMA sugestão concreta; sem
    o erro interno da checagem (handles, coordenadas, nomes de função)."""
    acao = next((_ACOES[m] for p in programas for m in re.findall(r"cad\.(\w+)\(", p) if m in _ACOES), "fazer a alteração")
    causa, sugestao = "não consegui conferir que o resultado estava certo", "marque a área e diga o item e o valor (ex.: «caixa marcada, leste, 2 m»)"
    for padrao, c, sug in _CAUSAS:
        if re.search(padrao, motivo or "", re.IGNORECASE):
            causa, sugestao = c, sug
            break
    return f"Não consegui resolver com segurança: tentei {acao}, mas {causa}. Não deixei nenhuma proposta. Sugestão: {sugestao}."


class _OrcamentoEsgotado(Exception):
    """O agente escalado atingiu o teto de idas/tokens: interrompe o laço (levantada dentro da ferramenta)."""


class Orquestrador:
    def __init__(
        self,
        nucleo: Nucleo | None = None,
        provedores_: dict[str, Provedor] | None = None,
        ferramentas: dict[str, Ferramenta] | None = None,
        prazo_s: float | None = None,
        max_ferramentas: int | None = None,
    ) -> None:
        self.nucleo = nucleo or Nucleo()
        self._provedores = provedores_
        self._ferramentas = ferramentas
        self.prazo_s = prazo_s or PRAZO_S
        self.max_ferramentas = max_ferramentas or MAX_FERRAMENTAS
        self.escalada_max_idas = config.ESCALADA_MAX_IDAS
        self.escalada_max_tokens = config.ESCALADA_MAX_TOKENS
        self.tarefas: dict[str, asyncio.Task] = {}
        self.canais: dict[str, Canal] = {}
        # pedido -> (ctx, memória da sessão, pré-seleções): o que `_finalizar` precisa para gravar a sessão
        self._memorias: dict[str, tuple[Contexto, Any, list[PreSelecao] | None]] = {}

    # ---------------------------------------------------------------- acesso

    def provedores(self) -> dict[str, Provedor]:
        return self._provedores if self._provedores is not None else provedores()

    def ferramentas(self) -> dict[str, Ferramenta]:
        return self._ferramentas if self._ferramentas is not None else carregar_ferramentas()

    def canal(self, pedido_id: str) -> Canal | None:
        return self.canais.get(pedido_id)

    def em_execucao(self, pedido_id: str) -> bool:
        t = self.tarefas.get(pedido_id)
        return t is not None and not t.done()

    def obter_pedido(self, pedido_id: str) -> Pedido | None:
        """Lê o pedido; se ficou "em_andamento" sem tarefa (servidor reiniciou), marca erro."""
        pedido = localizar_pedido(pedido_id)
        if pedido and pedido.status == "em_andamento" and not self.em_execucao(pedido_id):
            pedido.status = "erro"
            pedido.erro = "O pedido foi interrompido (servidor reiniciado). Envie de novo."
            salvar_pedido(pedido)
            canal = Canal(pedido.projeto_id, pedido.id)
            canal.emitir("erro", {"texto": pedido.erro})
            canal.emitir("fim", {"status": "erro"})
        return pedido

    # ---------------------------------------------------------------- ciclo do pedido

    def iniciar(self, projeto_id: str, novo: NovoPedido) -> Pedido:
        """Cria o pedido e agenda a execução (precisa de event loop rodando)."""
        try:
            projeto = self.nucleo.obter_projeto(projeto_id)
        except Exception as e:  # noqa: BLE001 - FileNotFoundError, KeyError, HTTPException...
            raise ErroPedido(f"Projeto não encontrado: {projeto_id}", 404) from e
        if not novo.texto.strip() and not novo.marcacoes:
            raise ErroPedido("Escreva o pedido ou marque a planta.")
        provedor_id = novo.provedor or config.PROVEDOR_PADRAO
        if provedor_id not in self.provedores():
            raise ErroPedido(f"Provedor de IA desconhecido: {provedor_id}")
        if novo.modo == "plano" and not getattr(self.provedores()[provedor_id], "suporta_plano", False):
            raise ErroPedido(f"O provedor {provedor_id} não suporta o modo plano.")

        ajustada: Proposta | None = None
        if novo.proposta_id:
            try:
                ajustada = self.nucleo.obter_proposta(novo.proposta_id)
            except Exception as e:  # noqa: BLE001
                raise ErroPedido(f"Proposta não encontrada: {novo.proposta_id}", 404) from e
            if ajustada.projeto_id != projeto_id:
                raise ErroPedido("A proposta a ajustar é de outro projeto.")
            if ajustada.status not in ("pendente", "rascunho"):
                raise ErroPedido(
                    f"A proposta a ajustar já está {ajustada.status}; faça um pedido novo sobre a versão atual.",
                    409,
                )

        pedido = Pedido(
            id=uuid.uuid4().hex[:12],
            projeto_id=projeto_id,
            # ajuste: parte da MESMA versão base da proposta ajustada (as operações dela foram
            # pensadas sobre essa versão; o aceite detecta conflito com o que mudou depois)
            versao_base=ajustada.versao_base if ajustada is not None else projeto.versao_atual,
            texto=novo.texto,
            marcacoes=novo.marcacoes,
            regiao=novo.regiao,
            camadas_ocultas=list(novo.camadas_ocultas or []),
            modo=novo.modo,
            provedor=provedor_id,
            provedor_forcado=novo.provedor is not None,
            criado_em=agora(),
        )
        rascunho = self.nucleo.nova_proposta(projeto_id, descricao=novo.texto[:200], pedido_id=pedido.id)
        if ajustada is not None:
            rascunho.operacoes = [op.model_copy(deep=True) for op in ajustada.operacoes]
            rascunho.versao_base = ajustada.versao_base
            self.nucleo.salvar_proposta(rascunho)
        salvar_pedido(pedido)
        canal = Canal(projeto_id, pedido.id)
        self.canais[pedido.id] = canal
        canal.emitir("status", {"texto": "Pedido recebido"})
        try:
            self.nucleo.anexar_conversa(
                projeto_id,
                {
                    "tipo": "pedido",
                    "papel": "usuario",
                    "pedido_id": pedido.id,
                    "texto": novo.texto,
                    "marcacoes": [m.model_dump(mode="json") for m in novo.marcacoes],
                    "proposta_ajustada": novo.proposta_id,
                    "provedor": provedor_id,
                    "em": pedido.criado_em.isoformat(),
                },
            )
        except Exception:  # noqa: BLE001 - conversa é histórico; não impede o pedido
            log.exception("falha ao anexar o pedido à conversa")

        tarefa = asyncio.create_task(self._rodar(pedido, projeto, rascunho, ajustada, canal), name=f"pedido-{pedido.id}")
        self.tarefas[pedido.id] = tarefa
        tarefa.add_done_callback(lambda _t, pid=pedido.id: self._ao_terminar(pid))
        return pedido

    def _ao_terminar(self, pedido_id: str) -> None:
        # Assinantes já conectados guardam a referência do canal; conexões novas leem o jsonl.
        self.tarefas.pop(pedido_id, None)
        self.canais.pop(pedido_id, None)

    async def cancelar(self, pedido_id: str, espera_s: float = 10.0) -> Pedido | None:
        tarefa = self.tarefas.get(pedido_id)
        if tarefa and not tarefa.done():
            tarefa.cancel()
            await asyncio.wait({tarefa}, timeout=espera_s)
        return self.obter_pedido(pedido_id)

    async def aguardar(self, pedido_id: str, timeout: float | None = None) -> Pedido | None:
        tarefa = self.tarefas.get(pedido_id)
        if tarefa:
            await asyncio.wait({tarefa}, timeout=timeout)
        return localizar_pedido(pedido_id)

    async def _rodar(
        self, pedido: Pedido, projeto: Any, rascunho: Proposta, ajustada: Proposta | None, canal: Canal
    ) -> None:
        status, resposta, erro = "erro", "", None
        t0 = time.monotonic()
        pedido.uso = uso_vazio()  # gravado sempre, também em erro, cancelamento e prazo esgotado
        try:
            async with asyncio.timeout(self.prazo_s):
                resposta = await self._executar(pedido, projeto, rascunho, ajustada, canal)
            status = "concluido"
        except asyncio.CancelledError:
            status = "cancelado"
        except TimeoutError:
            erro = f"Tempo limite de {int(self.prazo_s)} s esgotado."
        except ErroProvedor as e:
            erro = str(e)[:1].upper() + str(e)[1:]
        except Exception as e:  # noqa: BLE001
            log.exception("pedido %s falhou", pedido.id)
            erro = f"Erro interno: {type(e).__name__}: {e}"
        completar_uso(pedido.uso, time.monotonic() - t0)
        await self._finalizar(pedido, rascunho, ajustada, canal, status, resposta, erro)

    async def _executar(
        self, pedido: Pedido, projeto: Any, rascunho: Proposta, ajustada: Proposta | None, canal: Canal
    ) -> str:
        todas = self.ferramentas()
        ctx = Contexto(
            projeto_id=pedido.projeto_id,
            versao_base=pedido.versao_base,
            rascunho=rascunho,
            extras={
                "pedido_id": pedido.id,
                "marcacoes": pedido.marcacoes,
                "regiao": pedido.regiao,
                "camadas_ocultas": list(pedido.camadas_ocultas or []),
            },
        )

        # Nível 0 (sem IA): comando reconhecido pela gramática de `comandos.py` + marcações com seleção.
        preselecoes: list[PreSelecao] | None = None
        if pedido.marcacoes:
            preselecoes = await asyncio.to_thread(self._preselecionar, pedido)
        mem = await asyncio.to_thread(memoria.abrir, self.nucleo, projeto, pedido)  # sessão do projeto (None = sem)
        self._memorias[pedido.id] = (ctx, mem, preselecoes)
        resposta = await self._rodar_nivel0(pedido, ajustada, preselecoes, ctx, todas, canal)
        if resposta is not None:
            return resposta

        uso = pedido.uso if pedido.uso is not None else uso_vazio()
        pedido.uso = uso
        modo = plano.modo_efetivo(pedido.modo, config.MODO_IA)
        rot = await self._rotear(pedido, modo)
        uso["provedor_plano"], uso["provedor_agente"] = rot.provedor_plano, rot.provedor_agente
        if rot.queda:
            log.info("pedido %s: %s", pedido.id, rot.queda)
        escalou_com_resumo = ""
        if rot.provedor_plano is not None:
            resposta, escalou_com_resumo = await self._rodar_plano(
                self.provedores()[rot.provedor_plano], pedido, projeto, ajustada, preselecoes, ctx, todas, canal, uso, modo, mem
            )
            if resposta is not None:
                uso["nivel"] = 1
                return resposta
            uso["escalou"] = True
        provedor = self.provedores()[rot.provedor_agente]
        disp = await provedor.disponibilidade()
        if not disp.disponivel:
            raise ErroProvedor(disp.detalhe)
        uso["modo"] = "agente"
        uso["nivel"] = 2
        escalado = bool(uso["escalou"])
        canal.emitir("status", {"texto": f"Análise completa ({nome_curto(rot.provedor_agente)})" + (": o plano rápido não resolveu" if escalado else "")})

        canal.emitir("status", {"texto": "Lendo a planta e preparando o contexto"})
        contexto = await asyncio.to_thread(montar_contexto, self.nucleo, projeto, pedido, ajustada, preselecoes, False, None, mem)
        ctx.extras["regiao_contexto"] = contexto.regiao
        if escalou_com_resumo:  # o agente não recomeça do zero: sabe o que o plano tentou e por que falhou
            contexto.texto += "\n\n" + escalou_com_resumo
        if DEPURAR:  # diagnóstico: guarda o texto inicial nos eventos do pedido
            canal.emitir("contexto", {"texto": contexto.texto})
        if contexto.selecoes:
            # a ferramenta selecionar continua a numeração (S3, S4...)
            ctx.extras["selecoes"] = {k: list(v) for k, v in contexto.selecoes.items()}

        permitidas = todas
        consolidado = config.FERRAMENTAS_IA == "consolidadas"
        if consolidado:
            catalogo: Any = CatalogoConsolidado(permitidas, eletrico=assunto_eletrico(pedido.texto, ajustada))
        else:
            ativas, _sob_demanda = separar_ferramentas(permitidas, pedido.texto, ajustada)
            catalogo = Catalogo(
                permitidas,
                ativas,
                definicoes_no_resultado=not getattr(provedor, "ferramentas_dinamicas", True),
            )
        sistema = sistema_agente(consolidado)
        trava = asyncio.Lock()
        chamadas = 0
        uso_provedor: dict = {}  # tokens desta etapa (somados em `uso` no fim, depois do plano, se houve)
        # Teto do agente ESCALADO (o plano já gastou e falhou): idas ao modelo e tokens de entrada acumulados.
        max_idas = self.escalada_max_idas if escalado else None
        max_tokens = self.escalada_max_tokens if escalado else None
        estado = {"estourou": False, "grave": False}

        async def executar_ferramenta(nome: str, argumentos: dict) -> execucao.ResultadoFerramenta:
            nonlocal chamadas
            f = catalogo.obter(nome)
            if escalado and (
                int(uso_provedor.get("chamadas_modelo") or 0) >= max_idas  # type: ignore[operator]
                or int(uso_provedor.get("entrada") or 0) >= max_tokens  # type: ignore[operator]
            ):
                estado["estourou"] = True
                raise _OrcamentoEsgotado()
            if f is None:
                r = execucao.erro(f"ferramenta desconhecida: {nome}")
            elif chamadas >= self.max_ferramentas:
                r = execucao.erro(
                    f"limite de {self.max_ferramentas} chamadas de ferramenta atingido; "
                    "não chame mais ferramentas e responda agora ao engenheiro"
                )
            else:
                chamadas += 1
                n_ops = len(ctx.rascunho.operacoes)
                async with trava:
                    r = await asyncio.to_thread(execucao.executar_ferramenta, f, ctx, argumentos)
                if len(ctx.rascunho.operacoes) != n_ops:  # edição: a checagem dela acusou algo grave?
                    estado["grave"] = bool(plano._GRAVE.search(r.texto)) or r.erro
            uso["ferramentas"] += 1
            uso["caracteres_resultados"] += len(r.texto)
            uso["imagens"] += 1 if r.imagem_png else 0
            nome_ev, args_ev = _nome_e_dados(f, nome, argumentos)
            canal.emitir(
                "ferramenta",
                {
                    "nome": nome_ev,
                    "argumentos": _argumentos_para_evento(args_ev),
                    "resumo": r.resumo,
                    "erro": r.erro,
                    "caracteres": len(r.texto),
                    "imagem": bool(r.imagem_png),
                    **({"resultado": r.texto[:3000]} if DEPURAR else {}),
                },
            )
            return r

        sessao = Sessao(
            sistema=sistema,
            texto_inicial=contexto.texto,
            imagem_inicial=contexto.imagem_png,
            ferramentas=catalogo.ativas(),
            executar_ferramenta=executar_ferramenta,
            emitir=canal.emitir,
            max_iteracoes=min(self.max_ferramentas, max_idas) if escalado else self.max_ferramentas,
            extras={"uso": uso_provedor, "esforco": config.CLAUDE_ESFORCO_AGENTE},
            catalogo=catalogo,
        )
        uso["imagens"] += 1 if contexto.imagem_png else 0
        try:
            uso["tamanho_inicial"] = {
                "sistema": len(sistema),
                "ferramentas": provedor.tamanho_definicoes(sessao),
                "texto": len(contexto.texto),
            }
        except Exception:  # noqa: BLE001 - medir nunca derruba o pedido
            log.debug("medição do tamanho inicial falhou", exc_info=True)
        texto_final: str | None = None
        try:
            texto_final = (await provedor.executar(sessao)).strip()
        except _OrcamentoEsgotado:
            texto_final = None
        finally:
            somar_uso(uso, uso_provedor)
            uso.setdefault("etapas", {})["agente"] = {
                "idas": int(uso_provedor.get("chamadas_modelo") or 0),
                "entrada": int(uso_provedor.get("entrada") or 0),
                "saida": int(uso_provedor.get("saida") or 0),
            }
            log.info("pedido %s (%s): uso %s", pedido.id, rot.provedor_agente, uso)
        if estado["estourou"] or texto_final is None:
            uso["orcamento_esgotado"] = True
            return self._resposta_orcamento(ctx, uso_provedor, estado["grave"], uso.get("motivo_escalada", ""), max_idas, max_tokens, uso.get("programas"))
        if mem is not None and mem.pendente_ativa and not ctx.rascunho.operacoes and memoria.extrair_pergunta(texto_final):
            uso["pergunta_recusada"] = texto_final[:300]  # a tarefa já teve a sua pergunta: nunca uma segunda
            return mensagem_falha("perguntou de novo", uso.get("programas") or [])
        return texto_final

    @staticmethod
    def _resposta_orcamento(ctx: Contexto, uso_provedor: dict, grave: bool, motivo: str, max_idas: int | None, max_tokens: int | None,
                            programas: list[str] | None = None) -> str:
        """O agente escalado bateu no teto: resposta honesta e curta. Só fica proposta se o rascunho passou na checagem."""
        if ctx.rascunho.operacoes and not grave:
            return (
                "Parei no limite de análise, mas o rascunho passou na checagem: confira bem a prévia "
                "antes de aceitar; se não for isso, peça de novo com mais detalhe."
            )
        ctx.rascunho.operacoes.clear()
        return mensagem_falha(motivo, programas or [])

    # ---------------------------------------------------------------- roteamento por nível

    async def _rotear(self, pedido: Pedido, modo: str) -> Roteamento:
        provs = self.provedores()
        ids = {pedido.provedor, config.PROVEDOR_PLANO or pedido.provedor, config.PROVEDOR_AGENTE or pedido.provedor}
        ids = {i for i in ids if i in provs}
        disponivel = {i: (await provs[i].disponibilidade()).disponivel for i in ids}
        rot = rotear(
            pedido.provedor, pedido.provedor_forcado, modo, config.PROVEDOR_PLANO, config.PROVEDOR_AGENTE,
            {i: bool(getattr(provs[i], "suporta_plano", False)) for i in ids}, disponivel,
        )
        if rot.provedor_plano is None and modo == "plano":
            raise ErroProvedor(f"o provedor {pedido.provedor} não suporta o modo plano")
        if not disponivel.get(rot.provedor_agente, True) and (rot.provedor_plano is None or modo == "agente"):
            raise ErroProvedor((await provs[rot.provedor_agente].disponibilidade()).detalhe)
        return rot

    # ---------------------------------------------------------------- modo plano (Nível 1)

    async def _rodar_plano(
        self, provedor: Provedor, pedido: Pedido, projeto: Any, ajustada: Proposta | None,
        preselecoes: list[PreSelecao] | None, ctx: Contexto, todas: dict, canal: Canal, uso: dict, modo: str,
        mem: Any = None,
    ) -> tuple[str | None, str]:
        """Plano: 1 ida sem ferramentas -> programa -> sandbox -> operações -> resposta montada pelo servidor.
        Devolve (resposta final, ""), ou (None, resumo do que falhou) para escalar ao agente (só em modo auto)."""
        uso["modo"] = "plano"
        uso["nivel"] = 1
        canal.emitir("status", {"texto": f"Plano rápido ({nome_curto(provedor.id)})"})
        com_imagem = imagem_do_plano(provedor.id, pedido.texto, pedido.marcacoes, preselecoes, ajustada is not None)
        contexto = await asyncio.to_thread(
            montar_contexto, self.nucleo, projeto, pedido, ajustada, preselecoes, True, com_imagem, mem
        )
        ctx.extras["regiao_contexto"] = contexto.regiao
        if DEPURAR:
            canal.emitir("contexto", {"texto": contexto.texto})
        if contexto.selecoes:
            ctx.extras["selecoes"] = {k: list(v) for k, v in contexto.selecoes.items()}
        uso["imagens"] += 1 if contexto.imagem_png else 0
        uso["tamanho_inicial"] = {"sistema": len(plano.sistema_plano()), "ferramentas": 0, "texto": len(contexto.texto)}
        ambiente = await asyncio.to_thread(self._ambiente, pedido)
        intencao = plano.Intencao(
            texto=pedido.texto, fator_m=ambiente.fator_m,
            selecionados={h for p in (preselecoes or []) for h in p.handles} | {h for hs in contexto.selecoes_anteriores.values() for h in hs},
            com_area=any(m.tipo in ATALHO_TIPOS or m.tipo == "seta" for m in pedido.marcacoes),
            continuacao=bool(mem is not None and mem.pendente_ativa and mem.conjuntos),
        )

        def registrar(g: Geracao) -> None:
            uso["entrada"] += g.entrada
            uso["saida"] += g.saida
            uso["entrada_cache"] += g.cache
            uso["chamadas_modelo"] += 1
            uso["por_ida"].append({"entrada": g.entrada, "saida": g.saida, "cache": g.cache})
            if g.custo_usd:
                uso["custo_usd"] = round(float(uso.get("custo_usd") or 0) + g.custo_usd, 4)

        esforco = config.CLAUDE_ESFORCO_PLANO if provedor.id.startswith("claude") else None
        try:
            r = await plano.rodar_plano(
                provedor, contexto.texto, contexto.imagem_png, ctx, todas, canal.emitir, registrar,
                intencao=intencao, esforco=esforco, sem_pergunta=bool(mem is not None and mem.pendente_ativa),
            )
        except ErroProvedor as e:
            if modo == "plano" or isinstance(e, plano.ProgramaAbandonado):
                raise
            log.warning("plano falhou no provedor, escalando para o agente: %s", e)
            r = plano.ResultadoPlano("escalar", motivo=str(e), tentativas=max(1, len(uso["por_ida"])), erros=[str(e)])
        finally:
            log.info("pedido %s (%s): plano, uso %s", pedido.id, provedor.id, uso)
        uso["ferramentas"] += r.eventos_ferramenta
        uso["tentativas_plano"] = r.tentativas
        uso["programas"] = [p[:1500] for p in r.programas]  # auditoria: o que o modelo escreveu
        if r.erros:
            uso["erros_plano"] = [e[:300] for e in r.erros]
        uso.setdefault("etapas", {})["plano"] = {"idas": uso["chamadas_modelo"], "entrada": uso["entrada"], "saida": uso["saida"]}
        if r.tipo == "escalar":
            uso["motivo_escalada"] = r.motivo[:300]
            if modo == "plano":
                raise ErroProvedor(f"o modo plano não conseguiu resolver ({r.motivo[:300]})")
            canal.emitir("status", {"texto": "O plano não resolveu; passando para o modo agente"})
            return None, plano.resumo_para_agente(r.programas, r.erros)
        return r.resposta, ""

    # ---------------------------------------------------------------- Nível 0 (sem IA)

    def _preselecionar(self, pedido: Pedido) -> list[PreSelecao] | None:
        try:
            doc = self.nucleo.abrir_documento(pedido.projeto_id, pedido.versao_base)
            return preselecionar(doc, pedido.marcacoes, list(pedido.camadas_ocultas or []) or None)
        except Exception:  # noqa: BLE001 - sem pré-seleção o contexto faz do jeito antigo
            log.debug("pré-seleção falhou", exc_info=True)
            return None

    def _ambiente(self, pedido: Pedido) -> comandos.Ambiente:
        """O que o desenho informa para a gramática do Nível 0 (e para a conferência de intenção)."""
        amb = comandos.Ambiente()
        try:
            doc = self.nucleo.abrir_documento(pedido.projeto_id, pedido.versao_base)
        except Exception:  # noqa: BLE001
            return amb
        try:
            ind = _indice_do_doc(doc)
            if ind is not None:
                amb.fator_m = ind.fator_m
                achado = re.match(r"atributo (\S+)", ind.eletrica.padrao_circuito or "")
                if achado:
                    amb.tag_circuito = achado.group(1)
        except Exception:  # noqa: BLE001
            log.debug("ambiente do nível 0: índice indisponível", exc_info=True)
        try:
            amb.camadas = [c.nome for c in doc.camadas()]
        except Exception:  # noqa: BLE001
            pass

        def descrever(h: str) -> comandos.Descricao | None:
            try:
                e = doc.entidade(h)
            except Exception:  # noqa: BLE001
                return None
            return comandos.Descricao(e.tipo, e.bloco.nome if e.bloco else None, e.camada, dict(e.bloco.atributos or {}) if e.bloco else {})

        amb.descrever = descrever
        return amb

    async def _rodar_nivel0(
        self, pedido: Pedido, ajustada: Proposta | None, pre: list[PreSelecao] | None, ctx: Contexto, todas: dict, canal: Canal
    ) -> str | None:
        """Comando da gramática (apagar, mover por medida/seta, copiar, girar, camada, circuito) vira um programa `cad.*`
        executado pelo MESMO executor do plano. Qualquer dúvida ou falha devolve None e o pedido segue para a IA."""
        if ajustada is not None or "apagar" not in todas:
            return None
        cmd = None
        if pre:
            cmd = await asyncio.to_thread(
                comandos.reconhecer, pedido.texto, list(pedido.marcacoes), pre, lambda: self._ambiente(pedido), False
            )
        if cmd is None and "conferir_legenda" in todas:  # legenda dos modelos do projeto (marcação vazia ou nenhuma)
            cmd = comandos.reconhecer_legenda(pedido.texto, list(pedido.marcacoes), pre, False)
        if cmd is None:
            return None
        ctx.extras["selecoes"] = {p.sid: list(p.handles) for p in (pre or []) if p.sid}
        ctx.extras["pedido_nivel0"] = cmd.nome
        res = await plano.rodar_comando(cmd.programa, ctx, todas, canal.emitir, consulta=cmd.nome == "legenda_conferir")
        ctx.extras.pop("selecoes", None)
        ctx.extras.pop("pedido_nivel0", None)
        if res is None:
            log.warning("comando %s sem IA falhou; seguindo pela IA", cmd.nome)
            ctx.rascunho.operacoes.clear()
            return None
        canal.emitir("status", {"texto": "Resolvido sem IA"})
        pedido.uso = {**uso_vazio(), "atalho": cmd.nome, "ferramentas": res.eventos_ferramenta, "modo": "atalho", "nivel": 0}
        return f"{res.resposta} Confira a prévia." if res.resposta.startswith("Proposta:") else res.resposta

    async def _finalizar(
        self,
        pedido: Pedido,
        rascunho: Proposta,
        ajustada: Proposta | None,
        canal: Canal,
        status: str,
        resposta: str,
        erro: str | None,
    ) -> None:
        proposta_id: str | None = None
        try:
            mudou = bool(rascunho.operacoes)
            if ajustada is not None:
                copia = [op.model_dump(mode="json") for op in ajustada.operacoes]
                mudou = mudou and [op.model_dump(mode="json") for op in rascunho.operacoes] != copia
            if ajustada is not None and status == "concluido" and mudou:
                # o engenheiro pode ter aceitado a proposta enquanto a IA trabalhava: publicar o
                # ajuste repetiria as operações dela (duplica adições, move duas vezes)
                agora_ajustada = self.nucleo.obter_proposta(ajustada.id)
                if agora_ajustada.status == "aceita":
                    status, mudou = "erro", False
                    erro = (
                        f"A proposta {ajustada.id} foi aceita enquanto a IA trabalhava (versão "
                        f"{agora_ajustada.versao_resultante}); o ajuste não foi gravado para não repetir as "
                        "operações. Faça um pedido novo sobre a versão atual."
                    )
                ajustada = agora_ajustada
            if status == "concluido" and mudou:
                rascunho.descricao = _descricao_da_resposta(resposta, len(rascunho.operacoes))
                try:
                    await asyncio.to_thread(self.nucleo.preparar_previa, rascunho)
                except Exception as e:  # noqa: BLE001
                    log.exception("prévia falhou na proposta %s", rascunho.id)
                    rascunho.avisos.append(f"A prévia não pôde ser calculada: {type(e).__name__}: {e}")
                rascunho.status = "pendente"
                self.nucleo.salvar_proposta(rascunho)
                proposta_id = rascunho.id
                if ajustada is not None:
                    relida = self.nucleo.obter_proposta(ajustada.id)  # status de agora, não o do início
                    if relida.status == "pendente":
                        relida.status = "obsoleta"
                        self.nucleo.salvar_proposta(relida)
            else:
                self.nucleo.descartar_proposta(rascunho)
        except Exception as e:  # noqa: BLE001
            log.exception("falha ao finalizar a proposta do pedido %s", pedido.id)
            if status == "concluido":
                status, erro = "erro", f"Falha ao gravar a proposta: {type(e).__name__}: {e}"
            proposta_id = None

        if status == "concluido" and not resposta:
            resposta = (
                f"Proposta com {len(rascunho.operacoes)} operação(ões) pronta para revisão."
                if proposta_id
                else "Terminei sem propor alterações."
            )
        pedido.status = status  # type: ignore[assignment]
        pedido.resposta = resposta or None
        pedido.erro = erro
        pedido.proposta_id = proposta_id
        salvar_pedido(pedido)

        texto_conversa = resposta if status == "concluido" else (erro or "Pedido cancelado.")
        try:
            self.nucleo.anexar_conversa(
                pedido.projeto_id,
                {
                    "tipo": "resposta",
                    "papel": "ia",
                    "pedido_id": pedido.id,
                    "texto": texto_conversa,
                    "proposta_id": proposta_id,
                    "status": status,
                    "provedor": pedido.provedor,
                    "uso": pedido.uso,
                    "em": agora().isoformat(),
                },
            )
        except Exception:  # noqa: BLE001
            log.exception("falha ao anexar a resposta à conversa")

        memo = self._memorias.pop(pedido.id, None)
        if status == "concluido" and memo is not None and memo[1] is not None:
            ctx, mem, pre = memo
            selecoes = {**{p.sid: list(p.handles) for p in (pre or []) if p.sid}, **{k: list(v) for k, v in (ctx.extras.get("selecoes") or {}).items()}}
            await asyncio.to_thread(
                memoria.concluir, self.nucleo, pedido.projeto_id, pedido, resposta, rascunho if proposta_id else None, selecoes,
                {p.indice: p.sid for p in (pre or []) if p.sid}, list(ctx.extras.get("fatos_novos") or []), mem,
            )
        if status == "concluido":
            canal.emitir("mensagem", {"texto": resposta})
        elif status == "cancelado":
            canal.emitir("status", {"texto": "Pedido cancelado."})
        else:
            canal.emitir("erro", {"texto": erro or "Erro desconhecido."})
        if proposta_id:
            canal.emitir("proposta", {"proposta_id": proposta_id})
        canal.emitir("fim", {"status": status, **({"uso": pedido.uso} if pedido.uso else {})})


ORQUESTRADOR = Orquestrador()
