"""Acesso ao núcleo (armazenamento, documento, alterações, render) pelas assinaturas do CONTRATO.

Tudo passa por esta classe para que os testes troquem o núcleo por um falso e para que a IA não
dependa da ordem de import dos módulos do núcleo.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from cad_ia import config
from cad_ia.modelos import Caixa, Marcacao, Previa, Projeto, Proposta

log = logging.getLogger("cad_ia.ia")


def dir_dados() -> Path:
    """Mesma regra do armazenamento: CAD_IA_DADOS lido na hora (os testes trocam), senão config."""
    valor = os.environ.get("CAD_IA_DADOS")
    return Path(valor) if valor else Path(config.DADOS)


def dir_projeto(projeto_id: str) -> Path:
    return dir_dados() / "projetos" / projeto_id


class Nucleo:
    """Implementação real (cad_ia.armazenamento, .documento, .alteracoes, .render)."""

    # sessão por projeto (sessao.json, Fase 6): núcleos falsos dos testes não têm e seguem com as últimas trocas
    sessao_habilitada = True

    # ---------------------------------------------------------------- armazenamento
    def obter_projeto(self, projeto_id: str) -> Projeto:
        from cad_ia.armazenamento import obter_projeto

        return obter_projeto(projeto_id)

    def listar_projetos(self) -> list[Projeto]:
        from cad_ia import armazenamento

        if hasattr(armazenamento, "listar_projetos"):
            return list(armazenamento.listar_projetos())
        projetos = []
        raiz = dir_dados() / "projetos"
        for p in sorted(raiz.glob("*/projeto.json")) if raiz.is_dir() else []:
            try:
                projetos.append(Projeto.model_validate_json(p.read_text()))
            except ValueError:
                continue
        return sorted(projetos, key=lambda x: x.criado_em, reverse=True)

    def nova_proposta(self, projeto_id: str, descricao: str = "", pedido_id: str | None = None) -> Proposta:
        from cad_ia.armazenamento import nova_proposta

        return nova_proposta(projeto_id, descricao=descricao, pedido_id=pedido_id)

    def salvar_proposta(self, proposta: Proposta) -> None:
        from cad_ia.armazenamento import salvar_proposta

        salvar_proposta(proposta)

    def obter_proposta(self, proposta_id: str) -> Proposta:
        from cad_ia.armazenamento import obter_proposta

        return obter_proposta(proposta_id)

    def descartar_proposta(self, proposta: Proposta) -> None:
        """Remove um rascunho que não virou proposta (sem operações)."""
        from cad_ia import armazenamento

        for nome in ("apagar_proposta", "remover_proposta", "excluir_proposta"):
            funcao = getattr(armazenamento, nome, None)
            if funcao:
                funcao(proposta.id)
                return
        arquivo = dir_projeto(proposta.projeto_id) / "propostas" / f"{proposta.id}.json"
        arquivo.unlink(missing_ok=True)

    def anexar_conversa(self, projeto_id: str, registro: dict) -> None:
        from cad_ia.armazenamento import anexar_conversa

        anexar_conversa(projeto_id, registro)

    def ler_conversa(self, projeto_id: str) -> list[dict]:
        from cad_ia import armazenamento

        for nome in ("ler_conversa", "obter_conversa", "listar_conversa"):
            funcao = getattr(armazenamento, nome, None)
            if funcao:
                return list(funcao(projeto_id))
        arquivo = dir_projeto(projeto_id) / "conversa.jsonl"
        if not arquivo.is_file():
            return []
        linhas = []
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            try:
                linhas.append(json.loads(linha))
            except ValueError:
                continue
        return linhas

    # ---------------------------------------------------------------- documento
    def abrir_documento(self, projeto_id: str, versao: int | None = None) -> Any:
        from cad_ia.documento import abrir_documento

        return abrir_documento(projeto_id, versao)

    # ---------------------------------------------------------------- alterações e render
    def calcular_previa(self, proposta: Proposta) -> Previa:
        from cad_ia.alteracoes import calcular_previa

        return calcular_previa(proposta)

    def preparar_previa(self, proposta: Proposta) -> None:
        """Preenche `previa` (e os `avisos` da simulação, se o núcleo oferecer)."""
        from cad_ia import alteracoes

        if hasattr(alteracoes, "atualizar_previa"):
            alteracoes.atualizar_previa(proposta)
        else:
            proposta.previa = self.calcular_previa(proposta)

    def renderizar(
        self,
        projeto_id: str,
        caixa: Caixa,
        largura: int = 1600,
        proposta: Proposta | None = None,
        marcacoes: list[Marcacao] | None = None,
        versao: int | None = None,
    ) -> bytes:
        from cad_ia.render import renderizar

        return renderizar(projeto_id, caixa, largura=largura, proposta=proposta, marcacoes=marcacoes, versao=versao)
