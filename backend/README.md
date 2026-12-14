# CAD-IA: backend

FastAPI + ezdxf. Pacote `cad_ia` em `src/cad_ia/`; testes em `tests/`.

```bash
cd backend
uv sync
uv run cad-ia serve                       # http://127.0.0.1:18300 (padrão: só local)
uv run cad-ia mcp                         # servidor MCP (stdio)
uv run cad-ia importar ARQ.dxf            # importa um desenho como projeto novo
uv run pytest -q --ignore=tests/test_ia_real.py --ignore=tests/test_ia_real_validacao.py
```

Requer Python 3.12 e, para a IA executar programas, `bubblewrap` no PATH. O app não tem autenticação:
veja `../SECURITY.md`. Configuração por variáveis `CAD_IA_*`: tabela no `../README.md` e modelo em
`../.env.example`. Documentação por área em `../docs/`.
