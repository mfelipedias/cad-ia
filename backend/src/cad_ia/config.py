"""Configuração lida do ambiente. Todos os módulos pegam caminhos e portas daqui."""

from __future__ import annotations

import os
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parents[3]


def _caminho(var: str, padrao: Path) -> Path:
    valor = os.environ.get(var)
    return Path(valor) if valor else padrao


# Onde ficam projetos, versões, propostas e conversas (testes devem apontar para um tmp).
DADOS = _caminho("CAD_IA_DADOS", RAIZ_PROJETO / "dados")

# Binários externos
FERRAMENTAS = _caminho("CAD_IA_FERRAMENTAS", RAIZ_PROJETO / "ferramentas")
CADCRAFT_CLI = _caminho("CAD_IA_CADCRAFT_CLI", FERRAMENTAS / "cadcraft-cli")

# Frontend compilado servido em /
FRONTEND_DIST = _caminho("CAD_IA_FRONTEND_DIST", RAIZ_PROJETO / "frontend" / "dist")

# Amostras
AMOSTRAS = RAIZ_PROJETO / "amostras"

# IA
PROVEDOR_PADRAO = os.environ.get("CAD_IA_PROVEDOR", "claude")  # "claude" | "claude-rapido" | "local"
CLAUDE_MODELO = os.environ.get("CAD_IA_CLAUDE_MODELO", "claude-opus-5-5")
# Modelo do provedor "claude-rapido" (pedidos do dia a dia: mais rápido e gasta bem menos da assinatura)
CLAUDE_MODELO_RAPIDO = os.environ.get("CAD_IA_CLAUDE_MODELO_RAPIDO", "claude-haiku-5-5")
# Modo da IA: "plano" (UMA chamada sem ferramentas que devolve um programa curto contra a API `cad`),
# "agente" (laço de ferramentas) ou "auto" (plano primeiro; escala para o agente se falhar). Cada pedido
# pode forçar o seu (NovoPedido.modo).
MODO_IA = os.environ.get("CAD_IA_MODO", "auto").strip().lower()
if MODO_IA not in ("plano", "agente", "auto"):
    MODO_IA = "auto"
# Três níveis (Fase 5): provedor do Nível 1 (plano) e do Nível 2 (agente), quando o pedido não força um provedor.
# Vazio = o provedor do pedido. Ex.: CAD_IA_PROVEDOR_PLANO=local ou claude-rapido, CAD_IA_PROVEDOR_AGENTE=claude.
# Se o provedor barato estiver indisponível, o plano cai para o do agente.
PROVEDOR_PLANO = os.environ.get("CAD_IA_PROVEDOR_PLANO", "").strip().lower() or None
PROVEDOR_AGENTE = os.environ.get("CAD_IA_PROVEDOR_AGENTE", "").strip().lower() or None
# Esforço do Claude por nível (low|medium|high|xhigh|max); o do agente cai no valor global antigo.
CLAUDE_ESFORCO_PLANO = os.environ.get("CAD_IA_CLAUDE_ESFORCO_PLANO", "low").strip().lower() or None
CLAUDE_ESFORCO_AGENTE = (os.environ.get("CAD_IA_CLAUDE_ESFORCO_AGENTE") or os.environ.get("CAD_IA_CLAUDE_ESFORCO") or "").strip().lower() or None
# Teto do agente ESCALADO (depois que o plano falhou): idas ao modelo e tokens de entrada acumulados.
ESCALADA_MAX_IDAS = int(os.environ.get("CAD_IA_ESCALADA_MAX_IDAS", "6"))
ESCALADA_MAX_TOKENS = int(os.environ.get("CAD_IA_ESCALADA_MAX_TOKENS", "40000"))
# Como as ferramentas vão ao modelo (modo agente) e ao MCP: "consolidadas" (8 ferramentas com `operacao` +
# `dados`, ~6 mil caracteres) ou "detalhadas" (as ~59 do registro com núcleo + usar_ferramentas, ~12-28 mil).
FERRAMENTAS_IA = os.environ.get("CAD_IA_FERRAMENTAS", "consolidadas").strip().lower()
if FERRAMENTAS_IA not in ("consolidadas", "detalhadas"):
    FERRAMENTAS_IA = "consolidadas"
# MCP: "consolidadas" lista as 8 (os nomes antigos continuam chamáveis), "todas" lista as do registro, "ambas" as duas.
MCP_FERRAMENTAS = os.environ.get("CAD_IA_MCP_FERRAMENTAS", "consolidadas").strip().lower()
if MCP_FERRAMENTAS not in ("consolidadas", "todas", "ambas"):
    MCP_FERRAMENTAS = "consolidadas"
LOCAL_URL = os.environ.get("CAD_IA_LOCAL_URL", "http://127.0.0.1:18085/v1")
LOCAL_MODELO = os.environ.get("CAD_IA_LOCAL_MODELO", "qwen4-35b")



def _largura_imagem() -> int:
    try:
        v = int(os.environ.get("CAD_IA_LARGURA_IMAGEM", "768"))
    except ValueError:
        v = 768
    return max(200, min(v, 1600))


# Largura (px) das imagens que a IA vê (região inicial e ver_regiao): imagem pequena custa menos
# tokens e, no modelo local, ~20 s de CPU a menos. Configurável; teto 1600.
LARGURA_IMAGEM = _largura_imagem()

PORTA = int(os.environ.get("CAD_IA_PORTA", "18300"))

# Hosts aceitos pela API (TrustedHostMiddleware), separados por vírgula; aceita curinga (`*.exemplo.net`).
# Para acessar por outro nome ou IP (LAN, VPN), liste-o em CAD_IA_HOSTS. "testserver" é o host do TestClient.
HOSTS_PERMITIDOS = os.environ.get(
    "CAD_IA_HOSTS",
    "localhost,127.0.0.1,testserver",
).split(",")
