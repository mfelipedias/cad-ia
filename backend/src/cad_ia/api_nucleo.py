"""Rotas HTTP do núcleo (docs/contrato.md): projetos, entidades, render, versões, propostas, exportação."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from cad_ia import armazenamento as arm
from cad_ia.armazenamento.base import dxf_completo, gravar_atomico
from cad_ia.alteracoes import aceitar_proposta, criar_proposta, rejeitar_proposta, restaurar_versao
from cad_ia.documento import abrir_documento, limpar_cache
from cad_ia.modelos import Caixa, Camada, DefinicaoBloco, Entidade, Operacao, Projeto, Proposta, Versao
from cad_ia.render import renderizar

log = logging.getLogger("cad_ia.api")


class RotaNucleo(APIRoute):
    """Converte os erros do núcleo em HTTP: NaoEncontrado 404, Conflito 409, ErroEntrada 400."""

    def get_route_handler(self) -> Callable:
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except arm.NaoEncontrado as e:
                return JSONResponse({"detail": str(e)}, status_code=404)
            except arm.Conflito as e:
                return JSONResponse({"detail": str(e)}, status_code=409)
            except arm.ErroEntrada as e:
                return JSONResponse({"detail": str(e)}, status_code=400)

        return handler


router = APIRouter(prefix="/api", route_class=RotaNucleo, tags=["núcleo"])

TAMANHO_MAXIMO = int(os.environ.get("CAD_IA_UPLOAD_MAX_MB", "200")) * 1024 * 1024
BLOCO = 1024 * 1024


def _tmp_dir() -> Path:
    d = arm.dir_dados() / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- projetos


@router.post("/projetos", response_model=Projeto)
def criar_projeto(arquivo: UploadFile = File(...), nome: str | None = Form(None)) -> Projeto:
    nome_arquivo = Path(arquivo.filename or "desenho.dxf").name
    ext = Path(nome_arquivo).suffix.lower()
    if ext not in (".dwg", ".dxf"):
        raise HTTPException(400, "formato não suportado: envie um arquivo .dwg ou .dxf")
    fd, tmp = tempfile.mkstemp(dir=_tmp_dir(), prefix="upload-", suffix=ext)
    tmp_path = Path(tmp)
    try:
        total = 0
        with os.fdopen(fd, "wb") as f:
            while True:
                pedaco = arquivo.file.read(BLOCO)
                if not pedaco:
                    break
                total += len(pedaco)
                if total > TAMANHO_MAXIMO:
                    raise HTTPException(413, f"arquivo maior que {TAMANHO_MAXIMO // (1024 * 1024)} MB")
                f.write(pedaco)
        if total == 0:
            raise HTTPException(400, "arquivo vazio")
        return arm.importar_projeto(tmp_path, nome_arquivo, nome=nome, mover=True)
    finally:
        tmp_path.unlink(missing_ok=True)


@router.get("/projetos", response_model=list[Projeto])
def listar_projetos() -> list[Projeto]:
    return arm.listar_projetos()


@router.get("/projetos/{projeto_id}", response_model=Projeto)
def obter_projeto(projeto_id: str) -> Projeto:
    return arm.obter_projeto(projeto_id)


@router.delete("/projetos/{projeto_id}")
def apagar_projeto(projeto_id: str) -> dict:
    arm.apagar_projeto(projeto_id)
    limpar_cache(projeto_id)
    from cad_ia.documento.indice_servico import limpar_cache as limpar_indices

    limpar_indices(projeto_id)
    return {"ok": True}


def _so_model_space(origem: Path) -> Path:
    """Cópia do DXF sem as entidades do paper space ativo (código 67 = 1 na seção ENTITIES).

    O visualizador (dxf-viewer) não separa layouts e desenhava o carimbo/moldura da prancha por
    cima da planta, em coordenadas de papel; a IA e a seleção só trabalham no model space.
    Fica em cache ao lado da versão (versões não mudam depois de gravadas).
    """
    destino = origem.with_name(f".{origem.stem}.modelo.dxf")
    if (
        destino.is_file()
        and destino.stat().st_mtime_ns >= origem.stat().st_mtime_ns
        and dxf_completo(destino)  # cache cortado por queda de energia: refaz
    ):
        return destino
    linhas = origem.read_bytes().splitlines(keepends=True)
    saida: list[bytes] = []
    i, n = 0, len(linhas) - 1
    em_entities = False
    while i < n:
        cod, val = linhas[i].strip(), linhas[i + 1].strip()
        if cod == b"0" and val == b"SECTION" and i + 3 <= n and linhas[i + 3].strip() == b"ENTITIES":
            em_entities = True
        elif cod == b"0" and val == b"ENDSEC":
            em_entities = False
        if em_entities and cod == b"0" and val not in (b"SECTION",):
            # junta a entidade inteira (até o próximo código 0)
            j = i + 2
            papel = False
            while j < n and linhas[j].strip() != b"0":
                if linhas[j].strip() == b"67" and linhas[j + 1].strip() == b"1":
                    papel = True
                j += 2
            if not papel:
                saida.extend(linhas[i:j])
            i = j
            continue
        saida.append(linhas[i])
        saida.append(linhas[i + 1])
        i += 2
    saida.extend(linhas[i:])
    gravar_atomico(destino, b"".join(saida))  # tmp + fsync + rename
    return destino


@router.get("/projetos/{projeto_id}/dxf")
def baixar_dxf(projeto_id: str, versao: int | None = None, completo: bool = False) -> FileResponse:
    """DXF da versão para o visualizador: só o model space (completo=true devolve o arquivo inteiro)."""
    caminho = arm.caminho_versao(projeto_id, versao)
    arquivo = caminho if completo else _so_model_space(caminho)
    return FileResponse(arquivo, media_type="application/dxf", filename=caminho.name)


@router.get("/projetos/{projeto_id}/camadas", response_model=list[Camada])
def camadas(projeto_id: str, versao: int | None = None) -> list[Camada]:
    return abrir_documento(projeto_id, versao).camadas()


@router.get("/projetos/{projeto_id}/blocos", response_model=list[DefinicaoBloco])
def blocos(projeto_id: str, versao: int | None = None) -> list[DefinicaoBloco]:
    return abrir_documento(projeto_id, versao).blocos()


def _lista(valor: str | None) -> list[str] | None:
    if not valor:
        return None
    itens = [v.strip() for v in valor.split(",") if v.strip()]
    return itens or None


def _caixa_opcional(x0, y0, x1, y1) -> Caixa | None:
    valores = [x0, y0, x1, y1]
    if all(v is None for v in valores):
        return None
    if any(v is None for v in valores):
        raise arm.ErroEntrada("informe x0, y0, x1 e y1 juntos")
    return Caixa(x0=x0, y0=y0, x1=x1, y1=y1)


@router.get("/projetos/{projeto_id}/entidades", response_model=list[Entidade])
def entidades(
    projeto_id: str,
    response: Response,
    x0: float | None = None,
    y0: float | None = None,
    x1: float | None = None,
    y1: float | None = None,
    camada: str | None = Query(None, description="uma ou mais camadas separadas por vírgula"),
    tipo: str | None = Query(None, description="um ou mais tipos (LINE, INSERT...) separados por vírgula"),
    limite: int = Query(500, ge=1, le=20000),
    versao: int | None = None,
) -> list[Entidade]:
    doc = abrir_documento(projeto_id, versao)
    caixa = _caixa_opcional(x0, y0, x1, y1)
    if caixa is None:
        caixa = doc.extensao() or Caixa(x0=0, y0=0, x1=0, y1=0)
    handles, total = doc.consultar(caixa, _lista(camada), _lista(tipo), limite)
    response.headers["X-Total"] = str(total)
    return [doc.entidade(h) for h in handles]


@router.get("/projetos/{projeto_id}/entidades/{handle}", response_model=Entidade)
def entidade(projeto_id: str, handle: str, versao: int | None = None) -> Entidade:
    return abrir_documento(projeto_id, versao).entidade(handle)


@router.get("/projetos/{projeto_id}/render.png")
def render_png(
    projeto_id: str,
    x0: float | None = None,
    y0: float | None = None,
    x1: float | None = None,
    y1: float | None = None,
    largura: int = Query(1600, ge=64, le=4000),
    proposta: str | None = None,
    marcacoes: str | None = Query(None, description="JSON com lista de Marcacao"),
    versao: int | None = None,
) -> Response:
    caixa = _caixa_opcional(x0, y0, x1, y1)
    if caixa is None:
        prop = arm.obter_proposta(proposta) if proposta else None
        v = versao or (prop.versao_base if prop else None)
        caixa = abrir_documento(projeto_id, v).extensao()
        if caixa is None:
            raise arm.ErroEntrada("desenho vazio: informe a região (x0, y0, x1, y1)")
    marcs: Any = None
    if marcacoes:
        try:
            marcs = json.loads(marcacoes)
        except json.JSONDecodeError:
            raise arm.ErroEntrada("'marcacoes' precisa ser JSON válido") from None
    if proposta:
        prop_obj = arm.obter_proposta(proposta)
        if prop_obj.projeto_id != projeto_id:
            raise arm.NaoEncontrado(f"proposta {proposta} não é deste projeto")
    try:
        png = renderizar(projeto_id, caixa, largura, proposta or None, marcs, versao)
    except (ValueError, TypeError) as e:
        if isinstance(e, arm.ErroArmazenamento):
            raise
        raise arm.ErroEntrada(f"parâmetros inválidos para o render: {e}") from None
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- versões e exportação


@router.get("/projetos/{projeto_id}/versoes", response_model=list[Versao])
def versoes(projeto_id: str) -> list[Versao]:
    arm.obter_projeto(projeto_id)
    return arm.listar_versoes(projeto_id)


@router.post("/projetos/{projeto_id}/versoes/{numero}/restaurar", response_model=Versao)
def restaurar(projeto_id: str, numero: int) -> Versao:
    arm.obter_projeto(projeto_id)
    return restaurar_versao(projeto_id, numero)


def _conversao_exportar():
    try:
        from cad_ia import conversao

        return getattr(conversao, "exportar", None)
    except ImportError:
        return None


def _conversao_exportar_relatorio():
    try:
        from cad_ia import conversao

        return (
            getattr(conversao, "exportar_com_relatorio", None),
            getattr(conversao, "perda_grave_na_exportacao", None),
            getattr(conversao, "exportar", None),
        )
    except ImportError:
        return None, None, None


@router.get("/projetos/{projeto_id}/exportar")
def exportar(projeto_id: str, formato: str = "dxf", versao: int | None = None, forcar: bool = False) -> FileResponse:
    """Download. Exportação com perda grave (DWG pela rota de reserva ou auditoria com perdas
    graves) é recusada com 409 e a explicação; `forcar=true` entrega mesmo assim."""
    formato = formato.lower().strip(".")
    if formato not in ("dxf", "dwg"):
        raise arm.ErroEntrada("formato de exportação inválido: use dxf ou dwg")
    projeto = arm.obter_projeto(projeto_id)
    numero = versao or projeto.versao_atual
    origem = arm.caminho_versao(projeto_id, numero)
    nome = f"{Path(projeto.arquivo_original).stem}_rev{numero}.{formato}"
    exportar_fn = _conversao_exportar()
    if exportar_fn is None:
        if formato == "dwg":
            raise HTTPException(501, "exportação DWG ainda não disponível: exporte em DXF e salve como DWG no nanoCAD")
        return FileResponse(origem, media_type="application/dxf", filename=nome)
    d = Path(tempfile.mkdtemp(dir=_tmp_dir(), prefix="exportar-"))
    destino = d / nome
    grave = None
    try:
        com_relatorio, avaliar, real = _conversao_exportar_relatorio()
        if com_relatorio is not None and avaliar is not None and exportar_fn is real:
            avisos, auditoria, rota = com_relatorio(origem, destino, formato)
            grave = avaliar(avisos, auditoria, rota)
        else:  # conversão substituída (testes) ou sem relatório
            avisos = exportar_fn(origem, destino, formato) or []
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        if formato == "dxf":
            log.warning("exportação DXF pela conversão falhou, enviando a versão: %s", e)
            return FileResponse(origem, media_type="application/dxf", filename=nome)
        raise HTTPException(500, f"falha ao exportar {formato.upper()}: {e}") from None
    if not destino.is_file():
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(500, f"a exportação {formato.upper()} não gerou arquivo")
    if grave and not forcar:
        shutil.rmtree(d, ignore_errors=True)
        detalhe = "; ".join(str(a) for a in (avisos or [])[:6])
        raise arm.Conflito(
            f"a exportação {formato.upper()} sairia com perdas: {grave}."
            + (f" Detalhes: {detalhe}." if detalhe else "")
            + " Para baixar mesmo assim, repita com forcar=true (ou exporte em DXF)."
        )
    headers = {}
    if avisos:
        # cabeçalho só aceita latin-1: manda JSON com escapes
        headers["X-Avisos"] = json.dumps([str(a) for a in avisos], ensure_ascii=True)[:4000]
    media = "application/dxf" if formato == "dxf" else "application/acad"
    return FileResponse(
        destino,
        media_type=media,
        filename=nome,
        headers=headers,
        background=BackgroundTask(shutil.rmtree, d, ignore_errors=True),
    )


# ---------------------------------------------------------------- propostas


class NovaProposta(BaseModel):
    descricao: str = ""
    operacoes: list[Operacao] = Field(default_factory=list)


@router.get("/projetos/{projeto_id}/propostas", response_model=list[Proposta])
def listar_propostas(projeto_id: str, status: str | None = None) -> list[Proposta]:
    return arm.listar_propostas(projeto_id, status or None)


@router.post("/projetos/{projeto_id}/propostas", response_model=Proposta)
def nova_proposta(projeto_id: str, corpo: NovaProposta) -> Proposta:
    return criar_proposta(projeto_id, corpo.descricao, corpo.operacoes)


@router.get("/propostas/{proposta_id}", response_model=Proposta)
def obter_proposta(proposta_id: str) -> Proposta:
    return arm.obter_proposta(proposta_id)


class ResultadoAceite(BaseModel):
    proposta: Proposta
    versao: Versao


@router.post("/propostas/{proposta_id}/aceitar", response_model=ResultadoAceite)
def aceitar(proposta_id: str) -> ResultadoAceite:
    proposta, versao = aceitar_proposta(proposta_id)
    return ResultadoAceite(proposta=proposta, versao=versao)


@router.post("/propostas/{proposta_id}/rejeitar", response_model=Proposta)
def rejeitar(proposta_id: str) -> Proposta:
    return rejeitar_proposta(proposta_id)


@router.get("/projetos/{projeto_id}/conversa")
def conversa(projeto_id: str, ultimas: int | None = Query(None, ge=1)) -> list[dict]:
    return arm.ler_conversa(projeto_id, ultimas)


# ---------------------------------------------------------------- seleção e ações diretas (sem IA)


class PedidoSelecao(BaseModel):
    marcacao: dict | None = None  # Marcacao (retangulo, circulo, elipse, livre, nuvem)
    caixa: Caixa | None = None
    poligono: list[list[float]] | None = None
    modo: str = "janela"  # janela | cruzando
    camadas: list[str] | None = None
    tipos: list[str] | None = None
    excluir_camadas: list[str] | None = None
    versao: int | None = None


def _selecionar(projeto_id: str, sel: PedidoSelecao) -> tuple[Any, list[str]]:
    from cad_ia.documento.selecao import ErroSelecao, geometria_da_area, selecionar

    if sel.modo not in ("janela", "cruzando"):
        raise HTTPException(400, "modo deve ser 'janela' ou 'cruzando'")
    doc = abrir_documento(projeto_id, sel.versao)
    try:
        area = geometria_da_area(sel.marcacao, sel.caixa, sel.poligono)
        return doc, selecionar(doc, area, sel.modo, sel.camadas, sel.tipos, sel.excluir_camadas)  # type: ignore[arg-type]
    except ErroSelecao as e:
        raise HTTPException(400, str(e)) from None


@router.post("/projetos/{projeto_id}/selecao")
def selecao(projeto_id: str, corpo: PedidoSelecao) -> dict:
    """Seleção por área, como no CAD. Devolve os handles e a contagem por tipo e camada."""
    from cad_ia.documento.selecao import resumo_selecao

    doc, hs = _selecionar(projeto_id, corpo)
    return {"handles": hs, **resumo_selecao(doc, hs)}


class AcaoDireta(BaseModel):
    acao: str  # apagar | mover | copiar | camada | cor
    handles: list[str] | None = None
    selecao: PedidoSelecao | None = None
    dx: float = 0.0
    dy: float = 0.0
    camada: str | None = None
    cor: int | None = None
    aplicar: bool = False  # True: aceita na hora (vira versão nova)


@router.post("/projetos/{projeto_id}/acoes")
def acao_direta(projeto_id: str, corpo: AcaoDireta) -> dict:
    """Ação de CAD sem IA sobre uma seleção: cria a proposta (com prévia) e, se aplicar=True, já aceita."""
    from cad_ia.modelos import OpModificar, OpRemover, OpTransformar

    hs = list(corpo.handles or [])
    if corpo.selecao is not None:
        hs += _selecionar(projeto_id, corpo.selecao)[1]
    hs = list(dict.fromkeys(hs))
    if not hs:
        raise HTTPException(400, "nada selecionado nessa área")
    n = len(hs)
    if corpo.acao == "apagar":
        ops: list = [OpRemover(handle=h) for h in hs]
        desc = f"Apagar {n} objeto(s)"
    elif corpo.acao in ("mover", "copiar"):
        if corpo.dx == 0 and corpo.dy == 0:
            raise HTTPException(400, "deslocamento zero")
        ops = [OpTransformar(handles=hs, dx=corpo.dx, dy=corpo.dy, copiar=corpo.acao == "copiar")]
        desc = f"{'Mover' if corpo.acao == 'mover' else 'Copiar'} {n} objeto(s)"
    elif corpo.acao == "camada":
        if not corpo.camada:
            raise HTTPException(400, "informe a camada")
        ops = [OpModificar(handle=h, alteracoes={"camada": corpo.camada}) for h in hs]
        desc = f"Mudar {n} objeto(s) para a camada {corpo.camada}"
    elif corpo.acao == "cor":
        if corpo.cor is None:
            raise HTTPException(400, "informe a cor (ACI; 256 = da camada)")
        ops = [OpModificar(handle=h, alteracoes={"cor": corpo.cor}) for h in hs]
        desc = f"Mudar a cor de {n} objeto(s)"
    else:
        raise HTTPException(400, "ação desconhecida (apagar, mover, copiar, camada, cor)")
    proposta = criar_proposta(projeto_id, desc, ops)
    arm.anexar_conversa(projeto_id, {"tipo": "acao", "papel": "usuario", "texto": desc,
                                     "proposta_id": proposta.id, "em": arm.agora().isoformat()})
    if not corpo.aplicar:
        return {"proposta": proposta, "versao": None, "total": n}
    proposta, versao = aceitar_proposta(proposta.id)
    return {"proposta": proposta, "versao": versao, "total": n}


# ---------------------------------------------------------------- ferramentas de CAD direto pelo usuário


@router.get("/ferramentas")
def listar_ferramentas(grupo: str | None = None) -> list[dict]:
    """Registro de ferramentas (as mesmas da IA) com o JSON Schema da entrada."""
    from cad_ia.ferramentas_cad.registro import carregar_ferramentas

    return [
        {"nome": f.nome, "descricao": f.descricao, "grupo": f.grupo, "edita": f.edita, "esquema": f.schema()}
        for f in carregar_ferramentas().values()
        if not grupo or f.grupo == grupo
    ]


class ChamadaFerramenta(BaseModel):
    argumentos: dict[str, Any] = Field(default_factory=dict)
    versao: int | None = None  # padrão: a atual
    marcacoes: list[dict] | None = None  # Marcacao (M1, M2... na ordem)
    selecoes: dict[str, list[str]] | None = None  # {"S1": [handles]} para argumentos com selecao
    aplicar: bool = False  # True: aceita a proposta na hora (vira versão nova)
    camadas_ocultas: list[str] | None = None  # ocultas na tela: a ferramenta selecionar as ignora


# scripts livres só entram pela IA (e com o sandbox isolado); a interface não precisa deles
FERRAMENTAS_SO_DA_IA = {"executar_script", "consultar_com_script"}


@router.post("/projetos/{projeto_id}/ferramentas/{nome}")
def chamar_ferramenta(projeto_id: str, nome: str, corpo: ChamadaFerramenta) -> dict:
    """Roda uma ferramenta do registro com um Contexto novo. Se ela editou, cria a proposta
    (pendente, com prévia) e, com aplicar=true, já aceita."""
    from pydantic import ValidationError

    from cad_ia.alteracoes import concluir_rascunho
    from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
    from cad_ia.modelos import Marcacao
    from cad_ia.modelos import Proposta as ModeloProposta

    ferramenta = carregar_ferramentas().get(nome)
    if ferramenta is None:
        raise arm.NaoEncontrado(f"ferramenta inexistente: {nome}")
    if nome in FERRAMENTAS_SO_DA_IA:
        raise arm.ErroEntrada(f"{nome} só pode ser usada pela IA")
    projeto = arm.obter_projeto(projeto_id)
    versao = corpo.versao or projeto.versao_atual
    arm.caminho_versao(projeto_id, versao)  # 404 se a versão não existe
    rascunho = ModeloProposta(
        id=arm.novo_id(), projeto_id=projeto_id, versao_base=versao, status="rascunho", criada_em=arm.agora()
    )
    extras: dict[str, Any] = {"selecoes": {k.upper(): list(v) for k, v in (corpo.selecoes or {}).items()}}
    if corpo.marcacoes:
        try:
            extras["marcacoes"] = [Marcacao.model_validate(m) for m in corpo.marcacoes]
        except ValidationError as e:
            raise arm.ErroEntrada(f"marcação inválida: {e.errors()[0].get('msg')}") from None
    if corpo.camadas_ocultas:
        extras["camadas_ocultas"] = list(corpo.camadas_ocultas)
    antes = set(extras["selecoes"])
    ctx = Contexto(projeto_id=projeto_id, versao_base=versao, rascunho=rascunho, extras=extras)
    try:
        resultado = ferramenta.chamar(ctx, corpo.argumentos)
    except ValidationError as e:
        erro = e.errors()[0]
        raise arm.ErroEntrada(f"argumento inválido em {'.'.join(map(str, erro.get('loc', ())))}: {erro.get('msg')}") from None
    except ErroFerramenta as e:
        raise arm.ErroEntrada(str(e)) from None
    except (arm.ErroArmazenamento, HTTPException):
        raise
    except Exception as e:  # noqa: BLE001 - bug ou entrada que a ferramenta não previu: 400 claro, nunca 500
        log.exception("ferramenta %s falhou com %s", nome, corpo.argumentos)
        raise arm.ErroEntrada(
            f"a ferramenta {nome} não conseguiu processar esses argumentos ({type(e).__name__}: {e})"
        ) from None
    saida: dict[str, Any] = {"resultado": resultado, "proposta": None, "versao": None}
    novas = {k: v for k, v in ctx.extras.get("selecoes", {}).items() if k not in antes}
    if novas:
        saida["selecoes"] = novas
    if not (ferramenta.edita and rascunho.operacoes):
        return saida
    feito = resultado.get("feito") if isinstance(resultado, dict) else None
    rascunho.descricao = rascunho.descricao or (str(feito)[:200] if feito else nome.replace("_", " ").capitalize())
    proposta = concluir_rascunho(rascunho)
    arm.anexar_conversa(projeto_id, {"tipo": "acao", "papel": "usuario", "texto": proposta.descricao,
                                     "ferramenta": nome, "proposta_id": proposta.id, "em": arm.agora().isoformat()})
    saida["proposta"] = proposta
    if corpo.aplicar:
        proposta, v = aceitar_proposta(proposta.id)
        saida["proposta"], saida["versao"] = proposta, v
    return saida


# ---------------------------------------------------------------- snap e pranchas


@router.get("/projetos/{projeto_id}/snap")
def snap(
    projeto_id: str,
    x: float,
    y: float,
    raio: float = Query(..., gt=0),
    versao: int | None = None,
    limite: int = Query(20, ge=1, le=200),
) -> list[dict]:
    """Pontos de encaixe perto de (x, y): [{x, y, tipo, handle}], do mais perto ao mais longe."""
    return abrir_documento(projeto_id, versao).snap(x, y, raio, limite)


@router.get("/projetos/{projeto_id}/layouts")
def layouts(projeto_id: str, versao: int | None = None) -> list[dict]:
    """Pranchas (paper space): [{nome, papel, total_entidades, viewports}] na ordem das abas."""
    return abrir_documento(projeto_id, versao).layouts()


@router.get("/projetos/{projeto_id}/indice")
def indice_semantico(projeto_id: str, versao: int | None = None) -> dict:
    """Resumo do índice semântico da versão: folhas, grupos (sem os símbolos) e referências, com
    id, rótulo, caixa e contagem. Calcula na hora se ainda não existe (3–4 s em 20 mil entidades).
    `disponivel: false` se o cálculo falhou."""
    from cad_ia.documento.indice_servico import indice_de, resumo

    doc = abrir_documento(projeto_id, versao)
    return resumo(indice_de(doc), doc.versao)


@router.get("/projetos/{projeto_id}/layouts/{nome}/imagem.{formato}")
def imagem_layout(
    projeto_id: str, nome: str, formato: str, versao: int | None = None, largura: int = Query(4000, ge=200, le=6000)
) -> Response:
    """Prancha com o conteúdo das viewports (SVG ou PNG). 1ª vez pode demorar (cache em disco)."""
    from cad_ia.render.prancha import renderizar_prancha

    if formato not in ("svg", "png"):
        raise arm.NaoEncontrado("use imagem.svg ou imagem.png")
    dados, meta = renderizar_prancha(projeto_id, nome, versao, formato, largura)
    cabecalhos = {
        "X-Caixa-Papel": ",".join(str(v) for v in meta["caixa"]),
        "Cache-Control": "private, max-age=86400" if versao else "no-cache",
    }
    media = "image/svg+xml" if formato == "svg" else "image/png"
    return Response(dados, media_type=media, headers=cabecalhos)


@router.get("/projetos/{projeto_id}/layouts/{nome}/entidades", response_model=list[Entidade])
def entidades_layout(
    projeto_id: str, nome: str, response: Response, versao: int | None = None, limite: int = Query(2000, ge=1, le=20000)
) -> list[Entidade]:
    """Entidades da prancha em coordenadas de papel (`layout` preenchido; sem a viewport da folha)."""
    doc = abrir_documento(projeto_id, versao)
    if doc.layout_existe(nome) is None:
        raise arm.ErroEntrada("o model space não é prancha: use /entidades")
    hs = doc.handles_layout(nome)
    response.headers["X-Total"] = str(len(hs))
    return [doc.entidade(h) for h in hs[:limite]]
