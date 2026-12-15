"""Importação de um arquivo enviado (DWG/DXF) como projeto novo."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from cad_ia.armazenamento.base import (
    ErroEntrada,
    agora,
    dir_projeto,
    dir_versoes,
    gravar_json,
    novo_id,
    salvar_projeto,
)
from cad_ia.modelos import Projeto, Versao

log = logging.getLogger("cad_ia.importacao")


def _conversao():
    """Módulo de conversão (DWG⇄DXF + auditoria), se já existir."""
    try:
        from cad_ia import conversao

        if hasattr(conversao, "importar"):
            return conversao
    except ImportError:
        pass
    return None


def _nome_seguro(nome: str) -> str:
    nome = Path(nome or "desenho.dxf").name
    return nome.replace("/", "_").replace("\\", "_") or "desenho.dxf"


def _indexar_semantico(documento) -> None:
    """Índice semântico da versão 1 em segundo plano (3–4 s em 20 mil entidades); nunca derruba a importação."""
    try:
        from cad_ia.documento.indice_servico import agendar

        agendar(documento)
    except Exception:  # noqa: BLE001
        log.warning("índice semântico: não consegui agendar o cálculo", exc_info=True)


def _mapear(documento) -> None:
    """Mapa do projeto (zonas e significado) em segundo plano, depois do índice; nunca derruba a importação."""
    try:
        from cad_ia.mapa_projeto.servico import agendar_na_importacao

        agendar_na_importacao(documento)
    except Exception:  # noqa: BLE001
        log.warning("mapa do projeto: não consegui agendar a leitura", exc_info=True)


def importar_projeto(origem: Path, nome_arquivo: str, nome: str | None = None, mover: bool = False) -> Projeto:
    """Cria o projeto a partir de `origem` (DWG ou DXF).

    Guarda o original (somente leitura), gera versoes/0001.dxf e importacao.json.
    Com mover=True, o arquivo de origem é movido em vez de copiado (upload temporário).
    """
    from cad_ia.documento import Documento, dxf_completo, ler_dxf, registrar_documento

    nome_arquivo = _nome_seguro(nome_arquivo)
    ext = Path(nome_arquivo).suffix.lower().lstrip(".")
    if ext not in ("dwg", "dxf"):
        raise ErroEntrada("formato não suportado: envie um arquivo .dwg ou .dxf")
    conv = _conversao()
    if ext == "dwg" and conv is None:
        raise ErroEntrada("importação de DWG ainda não disponível: envie o DXF")

    projeto_id = novo_id()
    d = dir_projeto(projeto_id)
    (d / "versoes").mkdir(parents=True)
    (d / "propostas").mkdir()
    (d / "pedidos").mkdir()
    original = d / f"original.{ext}"
    try:
        if mover:
            shutil.move(str(origem), original)
        else:
            shutil.copyfile(origem, original)
        original.chmod(0o444)

        v1 = dir_versoes(projeto_id) / "0001.dxf"
        avisos: list[str] = []
        relatorio: dict = {"rota": "copia-dxf", "avisos": []}
        if conv is not None:
            try:
                rel = conv.importar(original, v1)
            except ErroEntrada:
                raise
            except Exception as e:
                raise ErroEntrada(f"não consegui importar o arquivo: {e}") from e
            relatorio = rel.model_dump(mode="json") if hasattr(rel, "model_dump") else dict(rel)
            avisos = [str(a) for a in (getattr(rel, "avisos", None) or relatorio.get("avisos") or [])]
        else:
            shutil.copyfile(original, v1)
        if not v1.is_file():
            raise ErroEntrada("a conversão não gerou o DXF da versão 1")
        if not dxf_completo(v1):
            # DXF enviado sem o fim (EOF): regrava pelo ezdxf para a versão 1 ficar íntegra
            try:
                ler_dxf(v1, exigir_completo=False).saveas(v1)
            except Exception as e:
                raise ErroEntrada(f"não consegui abrir o desenho: {e}") from e
            aviso = "o DXF enviado terminava sem o marcador de fim (EOF): pode estar incompleto"
            avisos.append(aviso)
            relatorio["avisos"] = list(relatorio.get("avisos") or []) + [aviso]
        try:
            documento = Documento(ler_dxf(v1), projeto_id, 1)
        except Exception as e:
            raise ErroEntrada(f"não consegui abrir o desenho: {e}") from e

        projeto = Projeto(
            id=projeto_id,
            nome=(nome or Path(nome_arquivo).stem).strip() or Path(nome_arquivo).stem,
            criado_em=agora(),
            formato_original=ext,  # type: ignore[arg-type]
            arquivo_original=nome_arquivo,
            versao_atual=1,
            unidades=documento.unidades(),
            extensao=documento.extensao(),
            avisos_importacao=avisos,
        )
        gravar_json(d / "importacao.json", relatorio)
        gravar_json(
            dir_versoes(projeto_id) / "indice.json",
            [Versao(numero=1, criada_em=projeto.criado_em, descricao=f"Importação de {nome_arquivo}")],
        )
        salvar_projeto(projeto)
        registrar_documento(documento)
        _indexar_semantico(documento)
        _mapear(documento)
        return projeto
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
