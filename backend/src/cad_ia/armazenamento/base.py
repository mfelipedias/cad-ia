"""Armazenamento em disco (dados/projetos/<id>/...), conforme docs/contrato.md.

Tudo é gravado de forma atômica (arquivo temporário + rename). O diretório de dados é lido de
CAD_IA_DADOS a cada chamada, para que os testes possam apontar para um tmp.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel, TypeAdapter

from cad_ia import config
from cad_ia.modelos import Pedido, Projeto, Proposta, Versao


# ---------------------------------------------------------------- erros


class ErroArmazenamento(Exception):
    """Base dos erros do núcleo."""


class NaoEncontrado(ErroArmazenamento, LookupError):
    """Projeto, versão, proposta ou entidade inexistente (HTTP 404)."""


class Conflito(ErroArmazenamento):
    """Operação incompatível com o estado atual (HTTP 409)."""


class ErroEntrada(ErroArmazenamento, ValueError):
    """Dados de entrada inválidos (HTTP 400)."""


# ---------------------------------------------------------------- utilidades

_RE_ID = re.compile(r"^[0-9a-f]{12}$")
_travas: dict[str, threading.RLock] = {}
_trava_global = threading.Lock()


def agora() -> datetime:
    return datetime.now(timezone.utc)


def novo_id() -> str:
    return uuid.uuid4().hex[:12]


def dir_dados() -> Path:
    valor = os.environ.get("CAD_IA_DADOS")
    return Path(valor) if valor else config.DADOS


def dir_projetos() -> Path:
    return dir_dados() / "projetos"


def _validar_id(valor: str, o_que: str = "projeto") -> str:
    if not isinstance(valor, str) or not _RE_ID.match(valor):
        raise NaoEncontrado(f"{o_que} não encontrado: {valor!r}")
    return valor


def dir_projeto(projeto_id: str) -> Path:
    return dir_projetos() / _validar_id(projeto_id)


def trava_projeto(projeto_id: str) -> threading.RLock:
    """Trava por projeto (criação de versão, aceite de proposta)."""
    with _trava_global:
        return _travas.setdefault(projeto_id, threading.RLock())


def sincronizar_arquivo(caminho: Path) -> None:
    """fsync do conteúdo de um arquivo já gravado (antes de renomeá-lo para o lugar definitivo)."""
    fd = os.open(caminho, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sincronizar_diretorio(pasta: Path) -> None:
    """fsync do diretório: o rename só sobrevive a uma queda de energia depois disso."""
    try:
        fd = os.open(pasta, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:  # sistemas de arquivos que não aceitam fsync de diretório
        pass
    finally:
        os.close(fd)


def gravar_atomico(caminho: Path, conteudo: bytes | str) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    dados = conteudo.encode("utf-8") if isinstance(conteudo, str) else conteudo
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, prefix=f".{caminho.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, caminho)
        sincronizar_diretorio(caminho.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def gravar_json(caminho: Path, valor: Any) -> None:
    if isinstance(valor, BaseModel):
        texto = valor.model_dump_json(indent=2)
    else:
        texto = json.dumps(_jsonavel(valor), ensure_ascii=False, indent=2)
    gravar_atomico(caminho, texto)


def _jsonavel(valor: Any) -> Any:
    if isinstance(valor, BaseModel):
        return valor.model_dump(mode="json")
    if isinstance(valor, dict):
        return {k: _jsonavel(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [_jsonavel(v) for v in valor]
    if isinstance(valor, datetime):
        return valor.isoformat()
    if isinstance(valor, Path):
        return str(valor)
    return valor


def ler_json(caminho: Path) -> Any:
    return json.loads(caminho.read_text(encoding="utf-8"))


def dxf_completo(caminho: Path) -> bool:
    """True se o DXF termina no marcador `0 / EOF` (texto) ou é binário com o fim esperado.

    O ezdxf abre um DXF cortado pela metade sem erro (e com 0 entidades); gravar uma versão nova
    a partir disso apagaria o desenho do cliente."""
    try:
        with open(caminho, "rb") as f:
            inicio = f.read(22)
            f.seek(0, os.SEEK_END)
            tamanho = f.tell()
            f.seek(max(0, tamanho - 256))
            fim = f.read()
    except OSError:
        return False
    if tamanho == 0:
        return False
    if inicio.startswith(b"AutoCAD Binary DXF"):
        return fim.rstrip(b"\x00").endswith(b"EOF")
    linhas = [x.strip() for x in fim.replace(b"\r", b"").split(b"\n") if x.strip()]
    return len(linhas) >= 2 and linhas[-1].upper() == b"EOF" and linhas[-2] == b"0"


def mover_atomico(origem: Path, destino: Path) -> None:
    """Move um arquivo para o destino (mesmo sistema de arquivos: rename atômico).

    Faz fsync do conteúdo antes do rename e do diretório depois (queda de energia no meio não
    deixa uma versão vazia/truncada com o nome definitivo)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    sincronizar_arquivo(origem)
    try:
        os.replace(origem, destino)
    except OSError:
        tmp = destino.with_name(f".{destino.name}.{novo_id()}.tmp")
        shutil.copyfile(origem, tmp)
        sincronizar_arquivo(tmp)
        os.replace(tmp, destino)
        origem.unlink(missing_ok=True)
    sincronizar_diretorio(destino.parent)


# ---------------------------------------------------------------- projetos


def _arquivo_projeto(projeto_id: str) -> Path:
    return dir_projeto(projeto_id) / "projeto.json"


def obter_projeto(projeto_id: str) -> Projeto:
    caminho = _arquivo_projeto(projeto_id)
    if not caminho.is_file():
        raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
    projeto = Projeto.model_validate_json(caminho.read_text(encoding="utf-8"))
    return _reconciliar_projeto(projeto)


def _reconciliar_projeto(projeto: Projeto) -> Projeto:
    """Queda de energia entre gravar indice.json e projeto.json: o índice manda.

    registrar_versao grava o arquivo da versão, depois o índice e por último o projeto; se o
    projeto ficou para trás, a versão atual é a maior do índice cujo arquivo existe."""
    try:
        arq = dir_versoes(projeto.id) / "indice.json"
        if not arq.is_file():
            return projeto
        numeros = [v.numero for v in _versoes_adapter.validate_json(arq.read_text(encoding="utf-8"))]
    except Exception:  # índice ilegível: fica com o projeto.json
        return projeto
    maior = max((n for n in numeros if (dir_versoes(projeto.id) / _nome_versao(n)).is_file()), default=0)
    if maior > projeto.versao_atual:
        projeto.versao_atual = maior
        try:
            with trava_projeto(projeto.id):
                salvar_projeto(projeto)
        except OSError:
            pass
    return projeto


def salvar_projeto(projeto: Projeto) -> None:
    gravar_json(_arquivo_projeto(projeto.id), projeto)


def listar_projetos() -> list[Projeto]:
    base = dir_projetos()
    if not base.is_dir():
        return []
    projetos = []
    for d in base.iterdir():
        arq = d / "projeto.json"
        if _RE_ID.match(d.name) and arq.is_file():
            try:
                projetos.append(Projeto.model_validate_json(arq.read_text(encoding="utf-8")))
            except Exception:  # projeto corrompido não derruba a lista
                continue
    projetos.sort(key=lambda p: p.criado_em, reverse=True)
    return projetos


def apagar_projeto(projeto_id: str) -> None:
    d = dir_projeto(projeto_id)
    if not d.is_dir():
        raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
    # renomeia antes de apagar: o projeto some de uma vez para quem estiver listando
    lixo = d.with_name(f".apagando-{projeto_id}-{novo_id()}")
    os.replace(d, lixo)
    shutil.rmtree(lixo, ignore_errors=True)
    with _trava_global:
        _travas.pop(projeto_id, None)


def caminho_original(projeto_id: str) -> Path:
    p = obter_projeto(projeto_id)
    return dir_projeto(projeto_id) / f"original.{p.formato_original}"


# ---------------------------------------------------------------- versões


def dir_versoes(projeto_id: str) -> Path:
    return dir_projeto(projeto_id) / "versoes"


def _nome_versao(numero: int) -> str:
    return f"{numero:04d}.dxf"


def caminho_versao(projeto_id: str, versao: int | None = None) -> Path:
    if versao is None:
        versao = obter_projeto(projeto_id).versao_atual
    caminho = dir_versoes(projeto_id) / _nome_versao(int(versao))
    if not caminho.is_file():
        raise NaoEncontrado(f"versão {versao} não encontrada no projeto {projeto_id}")
    return caminho


_versoes_adapter = TypeAdapter(list[Versao])


def listar_versoes(projeto_id: str) -> list[Versao]:
    arq = dir_versoes(projeto_id) / "indice.json"
    if not arq.is_file():
        if not dir_projeto(projeto_id).is_dir():
            raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
        return []
    return _versoes_adapter.validate_json(arq.read_text(encoding="utf-8"))


def _salvar_versoes(projeto_id: str, versoes: list[Versao]) -> None:
    gravar_atomico(
        dir_versoes(projeto_id) / "indice.json",
        _versoes_adapter.dump_json(versoes, indent=2).decode("utf-8"),
    )


def registrar_versao(
    projeto_id: str, arquivo_dxf: Path, descricao: str, proposta_id: str | None = None
) -> Versao:
    """Move `arquivo_dxf` para a próxima versão do projeto e atualiza índice e projeto.

    Chame com a trava do projeto se precisar que a versão base não mude no meio do caminho.
    """
    if not dxf_completo(arquivo_dxf):
        raise Conflito("o DXF da versão nova saiu incompleto (sem o fim EOF); nada foi gravado")
    with trava_projeto(projeto_id):
        projeto = obter_projeto(projeto_id)
        versoes = listar_versoes(projeto_id)
        numero = max([v.numero for v in versoes] + [projeto.versao_atual, 0]) + 1
        mover_atomico(arquivo_dxf, dir_versoes(projeto_id) / _nome_versao(numero))
        versao = Versao(numero=numero, criada_em=agora(), descricao=descricao, proposta_id=proposta_id)
        versoes.append(versao)
        _salvar_versoes(projeto_id, versoes)
        projeto.versao_atual = numero
        salvar_projeto(projeto)
        return versao


def arquivo_temporario(projeto_id: str, sufixo: str = ".dxf") -> Path:
    """Caminho temporário dentro do projeto (mesmo disco das versões: rename atômico)."""
    d = dir_projeto(projeto_id) / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{novo_id()}{sufixo}"


# ---------------------------------------------------------------- propostas


def _arquivo_proposta(projeto_id: str, proposta_id: str) -> Path:
    return dir_projeto(projeto_id) / "propostas" / f"{_validar_id(proposta_id, 'proposta')}.json"


_proposta_projeto: dict[str, str] = {}  # cache proposta_id -> projeto_id


def _reconciliar_proposta(proposta: Proposta, versoes: list[Versao] | None = None) -> Proposta:
    """Queda entre registrar a versão e salvar a proposta: ela ficou 'pendente', mas o índice já
    tem a versão gerada por ela. Marca como aceita (e não deixa aceitar de novo)."""
    if proposta.status not in ("pendente", "rascunho", "obsoleta") or proposta.versao_resultante is not None:
        return proposta
    try:
        if versoes is None:
            versoes = listar_versoes(proposta.projeto_id)
    except Exception:
        return proposta
    gerada = next((v for v in versoes if v.proposta_id == proposta.id), None)
    if gerada is not None:
        proposta.status = "aceita"
        proposta.versao_resultante = gerada.numero
        try:
            salvar_proposta(proposta)
        except OSError:
            pass
    return proposta


def salvar_proposta(proposta: Proposta) -> None:
    gravar_json(_arquivo_proposta(proposta.projeto_id, proposta.id), proposta)
    _proposta_projeto[proposta.id] = proposta.projeto_id


def obter_proposta(proposta_id: str) -> Proposta:
    _validar_id(proposta_id, "proposta")
    projeto_id = _proposta_projeto.get(proposta_id)
    candidatos: Iterable[Path]
    if projeto_id and _arquivo_proposta(projeto_id, proposta_id).is_file():
        candidatos = [_arquivo_proposta(projeto_id, proposta_id)]
    else:
        candidatos = dir_projetos().glob(f"*/propostas/{proposta_id}.json")
    for arq in candidatos:
        proposta = Proposta.model_validate_json(arq.read_text(encoding="utf-8"))
        _proposta_projeto[proposta.id] = proposta.projeto_id
        return _reconciliar_proposta(proposta)
    raise NaoEncontrado(f"proposta não encontrada: {proposta_id}")


def listar_propostas(projeto_id: str, status: str | None = None) -> list[Proposta]:
    d = dir_projeto(projeto_id)
    if not d.is_dir():
        raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
    propostas = []
    try:
        versoes = listar_versoes(projeto_id)
    except Exception:
        versoes = []
    for arq in (d / "propostas").glob("*.json"):
        try:
            p = _reconciliar_proposta(Proposta.model_validate_json(arq.read_text(encoding="utf-8")), versoes)
        except Exception:
            continue
        if status is None or p.status == status:
            propostas.append(p)
    propostas.sort(key=lambda p: p.criada_em, reverse=True)
    return propostas


def apagar_proposta(proposta_id: str) -> None:
    """Apaga o arquivo de uma proposta (ex.: rascunho que não virou nada)."""
    proposta = obter_proposta(proposta_id)
    _arquivo_proposta(proposta.projeto_id, proposta_id).unlink(missing_ok=True)
    _proposta_projeto.pop(proposta_id, None)


def nova_proposta(projeto_id: str, descricao: str = "", pedido_id: str | None = None) -> Proposta:
    """Cria (e grava) uma proposta em rascunho sobre a versão atual."""
    projeto = obter_projeto(projeto_id)
    proposta = Proposta(
        id=novo_id(),
        projeto_id=projeto_id,
        versao_base=projeto.versao_atual,
        descricao=descricao,
        status="rascunho",
        criada_em=agora(),
        pedido_id=pedido_id,
    )
    salvar_proposta(proposta)
    return proposta


# ---------------------------------------------------------------- conversa


_trava_conversa = threading.Lock()


def anexar_conversa(projeto_id: str, registro: dict) -> None:
    """Acrescenta uma linha JSON em conversa.jsonl (ganha `em` se não tiver)."""
    d = dir_projeto(projeto_id)
    if not d.is_dir():
        raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
    registro = dict(registro)
    registro.setdefault("em", agora().isoformat())
    linha = json.dumps(_jsonavel(registro), ensure_ascii=False) + "\n"
    with _trava_conversa, open(d / "conversa.jsonl", "a", encoding="utf-8") as f:
        f.write(linha)


def ler_conversa(projeto_id: str, ultimas: int | None = None) -> list[dict]:
    d = dir_projeto(projeto_id)
    if not d.is_dir():
        raise NaoEncontrado(f"projeto não encontrado: {projeto_id}")
    arq = d / "conversa.jsonl"
    if not arq.is_file():
        return []
    linhas = []
    for linha in arq.read_text(encoding="utf-8").splitlines():
        if linha.strip():
            try:
                linhas.append(json.loads(linha))
            except json.JSONDecodeError:
                continue
    return linhas[-ultimas:] if ultimas else linhas


# ---------------------------------------------------------------- pedidos (auxiliares p/ a IA)


def _arquivo_pedido(projeto_id: str, pedido_id: str) -> Path:
    return dir_projeto(projeto_id) / "pedidos" / f"{_validar_id(pedido_id, 'pedido')}.json"


_pedido_projeto: dict[str, str] = {}


def salvar_pedido(pedido: Pedido) -> None:
    gravar_json(_arquivo_pedido(pedido.projeto_id, pedido.id), pedido)
    _pedido_projeto[pedido.id] = pedido.projeto_id


def obter_pedido(pedido_id: str) -> Pedido:
    _validar_id(pedido_id, "pedido")
    projeto_id = _pedido_projeto.get(pedido_id)
    if projeto_id and _arquivo_pedido(projeto_id, pedido_id).is_file():
        candidatos: Iterable[Path] = [_arquivo_pedido(projeto_id, pedido_id)]
    else:
        candidatos = dir_projetos().glob(f"*/pedidos/{pedido_id}.json")
    for arq in candidatos:
        pedido = Pedido.model_validate_json(arq.read_text(encoding="utf-8"))
        _pedido_projeto[pedido.id] = pedido.projeto_id
        return pedido
    raise NaoEncontrado(f"pedido não encontrado: {pedido_id}")


def caminho_eventos_pedido(projeto_id: str, pedido_id: str) -> Path:
    return dir_projeto(projeto_id) / "pedidos" / f"{_validar_id(pedido_id, 'pedido')}.eventos.jsonl"
