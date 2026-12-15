"""Aplicação FastAPI. Cada módulo expõe um `router` próprio; aqui só se monta tudo.

Rodar: cd backend && uv run uvicorn cad_ia.app:app --host 127.0.0.1 --port 18300

O app NÃO tem autenticação: por isso o padrão é só a máquina local. Só use --host 0.0.0.0 atrás de
VPN ou de um proxy com autenticação, e liste os nomes de acesso em CAD_IA_HOSTS (veja SECURITY.md).
"""

from __future__ import annotations

import importlib
import logging

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from cad_ia import config

log = logging.getLogger("cad_ia")

app = FastAPI(title="CAD-IA", version="0.1.0")
# DXF é texto e comprime ~6x: plantas de 30 MB chegam bem mais rápido no celular/tablet.
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

# Contra DNS rebinding: só responde pelos nomes/IPs do servidor (a API não tem login).
# CAD_IA_HOSTS="a,b,c" substitui a lista.
_HOSTS = [h.strip() for h in config.HOSTS_PERMITIDOS if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=_HOSTS)

LIMITE_CORPO = 210 * 1024 * 1024  # upload de 200 MB + folga do multipart


@app.middleware("http")
async def _recusar_corpo_gigante(request, chamar):
    # o Starlette grava o upload inteiro no /tmp antes do limite da rota valer: recusa já pelo cabeçalho
    tamanho = request.headers.get("content-length")
    if tamanho and tamanho.isdigit() and int(tamanho) > LIMITE_CORPO:
        return PlainTextResponse("arquivo grande demais (limite 200 MB)", status_code=413)
    return await chamar(request)

# (módulo, obrigatório). Routers usam prefixo /api.
ROUTERS = [
    ("cad_ia.api_nucleo", True),  # projetos, versões, propostas, render, exportação
    ("cad_ia.ia.api", False),  # pedidos à IA + SSE
    ("cad_ia.eletrica.api", False),  # catálogo, quantitativo, quadro de cargas
    ("cad_ia.modelos_projeto.api", False),  # modelos do projeto e legenda
    ("cad_ia.mapa_projeto.api", False),  # mapa do projeto (significado: zonas, referências, convenções)
]

for nome, obrigatorio in ROUTERS:
    try:
        modulo = importlib.import_module(nome)
    except ModuleNotFoundError as e:
        if obrigatorio or e.name != nome:
            raise
        log.warning("router ausente (ainda em desenvolvimento): %s", nome)
        continue
    app.include_router(modulo.router)


@app.get("/api/saude")
def saude() -> dict:
    from cad_ia.script import sandbox

    try:
        isolamento = sandbox.estado_do_isolamento()
    except Exception:  # noqa: BLE001 - a saúde nunca derruba o serviço
        isolamento = {"pronto": False, "modo": "desconhecido"}
    return {"ok": True, "isolamento": isolamento}


if config.FRONTEND_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{caminho:path}", include_in_schema=False)
    def spa(caminho: str):
        alvo = (config.FRONTEND_DIST / caminho).resolve()
        if caminho and alvo.is_file() and config.FRONTEND_DIST.resolve() in alvo.parents:
            return FileResponse(alvo)
        return FileResponse(config.FRONTEND_DIST / "index.html")
