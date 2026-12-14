"""Camada de IA do CAD-IA: orquestrador de pedidos, provedores (Claude e local), API e MCP.

- `orquestrador`: recebe NovoPedido, monta o contexto, roda o loop de ferramentas, gera a proposta.
- `provedores`: "claude" (claude-agent-sdk) e "local" (API OpenAI-compatível).
- `api`: rotas /api/projetos/{id}/pedidos, /api/pedidos/..., /api/ia/provedores.
- `mcp_servidor`: servidor MCP stdio (`cad-ia mcp`) para Claude Code/OpenCode.
"""
