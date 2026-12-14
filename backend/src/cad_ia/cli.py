"""Linha de comando `cad-ia`.

    cad-ia serve [--host 127.0.0.1] [--porta N]   sobe a API + interface (porta padrão de config)
    cad-ia mcp [--projeto ID]                    servidor MCP stdio (Claude Code/OpenCode)
    cad-ia importar ARQ [--nome NOME]            importa um DWG/DXF como projeto novo
    cad-ia auditar A B                           compara dois desenhos (fidelidade)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from cad_ia import config


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("cad_ia.app:app", host=args.host, port=args.porta, log_level="info")
    return 0


def _mcp(args: argparse.Namespace) -> int:
    from cad_ia.ia.mcp_servidor import main

    main(args.projeto)
    return 0


def _importar(args: argparse.Namespace) -> int:
    origem = Path(args.arquivo).expanduser().resolve()
    if not origem.is_file():
        print(f"Arquivo não encontrado: {origem}", file=sys.stderr)
        return 2
    from cad_ia.armazenamento import importar_projeto

    projeto = importar_projeto(origem, origem.name, nome=args.nome or origem.stem)
    print(projeto.model_dump_json(indent=2) if hasattr(projeto, "model_dump_json") else projeto)
    return 0


def _auditar(args: argparse.Namespace) -> int:
    try:
        from cad_ia.conversao import auditar
    except ImportError:
        print("cad_ia.conversao.auditar ainda não existe.", file=sys.stderr)
        return 1
    a, b = Path(args.a).expanduser().resolve(), Path(args.b).expanduser().resolve()
    for c in (a, b):
        if not c.is_file():
            print(f"Arquivo não encontrado: {c}", file=sys.stderr)
            return 2
    relatorio = auditar(a, b)
    print(relatorio.model_dump_json(indent=2) if hasattr(relatorio, "model_dump_json") else relatorio)
    return 0


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cad-ia", description="CAD-IA: plantas elétricas DWG/DXF com IA.")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("serve", help="sobe a API e a interface web")
    p.add_argument("--host", default="127.0.0.1", help="endereço de escuta (padrão: só local; sem autenticação, veja SECURITY.md)")
    p.add_argument("--porta", type=int, default=config.PORTA)
    p.set_defaults(func=_serve)

    p = sub.add_parser("mcp", help="servidor MCP stdio com as ferramentas do CAD")
    p.add_argument("--projeto", help="id do projeto já aberto na sessão")
    p.set_defaults(func=_mcp)

    p = sub.add_parser("importar", help="importa um DWG/DXF como projeto novo")
    p.add_argument("arquivo")
    p.add_argument("--nome")
    p.set_defaults(func=_importar)

    p = sub.add_parser("auditar", help="compara dois desenhos (entidades, camadas, blocos)")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(func=_auditar)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = criar_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
