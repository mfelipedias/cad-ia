"""Conversão DWG⇄DXF com auditoria de fidelidade.

    importar(origem, destino_dxf) -> RelatorioImportacao   # DWG ou DXF → DXF que o ezdxf abre
    exportar(origem_dxf, destino, formato) -> list[str]     # avisos
    auditar(a, b) -> RelatorioFidelidade                    # compara dois desenhos

Rotas DWG (ver rotas.py): ODA File Converter, CADCraft CLI e LibreDWG, em cadeia de fallback
configurável por CAD_IA_ROTA_DWG. Relatório comparativo das rotas: docs/fidelidade.md
(`uv run python -m cad_ia.conversao.fidelidade ARQUIVOS...`).
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from pathlib import Path
from typing import Literal

from ezdxf.document import Drawing

from cad_ia.conversao.auditoria import (
    abrir_dxf,
    auditar,
    auditar_documento,
    comparar,
    leitor_referencia,
    resumir,
    resumir_documento,
)
from cad_ia.conversao.modelos import (
    ROTULO_VEREDITO,
    Diferenca,
    RelatorioFidelidade,
    RelatorioImportacao,
    ResumoDesenho,
    TentativaRota,
)
from cad_ia.conversao.rotas import (
    ROTAS,
    ErroConversao,
    ordem_exportacao,
    ordem_importacao,
    rotas_disponiveis,
    versao_dwg,
)

__all__ = [
    "importar", "exportar", "exportar_com_relatorio", "auditar", "detectar_formato",
    "rotas_disponiveis", "ErroConversao", "RelatorioImportacao", "RelatorioFidelidade",
    "ResumoDesenho", "Diferenca", "TentativaRota",
]

log = logging.getLogger(__name__)

_PESO = {"ok": 0, "perdas": 1, "perdas_graves": 2}


def detectar_formato(caminho: Path) -> Literal["dwg", "dxf"]:
    """Pelo conteúdo (assinatura AC10xx do DWG), com a extensão como desempate."""
    with open(caminho, "rb") as f:
        inicio = f.read(6)
    if inicio.startswith(b"AC1") or inicio.startswith(b"AC2"):
        return "dwg"
    if caminho.suffix.lower() == ".dwg" and not inicio.strip().startswith(b"0"):
        return "dwg"
    return "dxf"


def _verificar() -> bool:
    return os.environ.get("CAD_IA_VERIFICAR_CONVERSAO", "1") not in ("0", "nao", "não", "false")


def _pontuar(rel: RelatorioFidelidade | None) -> tuple[int, int, int]:
    if rel is None:
        return (1, 0, 0)
    return (_PESO[rel.veredito], rel.contagem("grave"), rel.contagem("perda"))


_CATEGORIAS_ESTRUTURAIS = {"entidades", "camadas", "blocos", "layouts", "atributos"}


def _perda_estrutural(rel: RelatorioFidelidade) -> bool:
    """Perda grave em contagens (entidades sumiram), não só conteúdo divergente."""
    return any(d.gravidade == "grave" and d.categoria in _CATEGORIAS_ESTRUTURAIS for d in rel.diferencas)


def _avisos_auditoria(rel: RelatorioFidelidade, limite: int = 8) -> list[str]:
    if rel.veredito == "ok":
        return []
    linhas = [f"Auditoria: {rel.resumo}"]
    for d in [d for d in rel.diferencas if d.gravidade != "info"][:limite]:
        linhas.append(f"{d.gravidade}: {d.categoria} {d.item}: {d.detalhe}".rstrip(": "))
    return linhas


# ----------------------------------------------------------------- importação


def importar(origem: Path, destino_dxf: Path) -> RelatorioImportacao:
    """Converte DWG/DXF em um DXF que o ezdxf abre e audita o resultado.

    DXF que o ezdxf abre direto é copiado byte a byte. DWG passa pela cadeia de rotas; se uma
    rota der perdas graves na auditoria, as próximas também são tentadas e fica a melhor."""
    origem, destino_dxf = Path(origem), Path(destino_dxf)
    destino_dxf.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    formato = detectar_formato(origem)
    if formato == "dxf":
        rel = _importar_dxf(origem, destino_dxf)
    else:
        rel = _importar_dwg(origem, destino_dxf)
    rel.segundos = round(time.perf_counter() - t0, 3)
    return rel


def _importar_dxf(origem: Path, destino: Path) -> RelatorioImportacao:
    doc, avisos, recuperado = abrir_dxf(origem)
    avisos += auditar_documento(doc)
    corrigido = recuperado or any("correção" in a for a in avisos)
    if corrigido:
        doc.saveas(destino)
        avisos.append("DXF regravado pelo ezdxf depois da recuperação/correção")
    elif origem.resolve() != destino.resolve():
        shutil.copyfile(origem, destino)
    if doc.dxfversion <= "AC1009":
        avisos.append(f"DXF antigo ({doc.dxfversion}, R12): edição limitada no ezdxf")
    auditoria = None
    if corrigido and _verificar():
        # compara a leitura recuperada (antes) com o que foi gravado (depois)
        auditoria = comparar(resumir_documento(doc, str(origem)), resumir(destino))
    elif _verificar():
        resumo = resumir(destino, doc=doc)  # cópia byte a byte: o retrato é o mesmo (e fica no cache)
        auditoria = comparar(resumo, resumo)
    return RelatorioImportacao(
        origem=str(origem), destino=str(destino), formato_origem="dxf", rota="ezdxf",
        tentativas=[TentativaRota(rota="ezdxf", ok=True)], recuperado=recuperado,
        avisos=avisos, auditoria=auditoria,
    )


def _converter_dwg(rota: str, origem: Path, destino: Path) -> tuple[list[str], bool, Drawing]:
    """Roda a rota e garante que o ezdxf abre o resultado (regrava se precisou corrigir)."""
    avisos = ROTAS[rota].dwg_para_dxf(origem, destino)
    doc, avisos_leitura, recuperado = abrir_dxf(destino)
    avisos += avisos_leitura
    avisos_audit = auditar_documento(doc)
    avisos += avisos_audit
    if recuperado or avisos_audit:
        doc.saveas(destino)
        avisos.append("DXF regravado pelo ezdxf depois da recuperação/correção")
    return avisos, recuperado, doc


def _importar_dwg(origem: Path, destino: Path) -> RelatorioImportacao:
    ordem = ordem_importacao()
    tentativas: list[TentativaRota] = []
    melhor: tuple | None = None  # (pontuação, rota, arquivo tmp, avisos, recuperado, auditoria)
    resumo_ref: dict[str, ResumoDesenho] = {}

    for i, rota in enumerate(ordem):
        if not ROTAS[rota].disponivel():
            tentativas.append(TentativaRota(rota=rota, ok=False, erro="indisponível"))
            continue
        tmp = destino.with_name(f".{destino.name}.{rota}.tmp.dxf")
        t0 = time.perf_counter()
        try:
            avisos, recuperado, doc = _converter_dwg(rota, origem, tmp)
        except Exception as e:  # noqa: BLE001 - qualquer falha passa para a próxima rota
            tmp.unlink(missing_ok=True)
            tentativas.append(TentativaRota(rota=rota, ok=False, erro=str(e)[:500],
                                            segundos=round(time.perf_counter() - t0, 3)))
            log.warning("rota %s falhou para %s: %s", rota, origem, e)
            continue
        tentativas.append(TentativaRota(rota=rota, ok=True, segundos=round(time.perf_counter() - t0, 3)))

        auditoria = None
        if _verificar():
            leitor = os.environ.get("CAD_IA_LEITOR_AUDITORIA") or leitor_referencia(evitar=rota)
            try:
                if leitor not in resumo_ref:
                    resumo_ref[leitor] = resumir(origem, leitor)
                auditoria = comparar(resumo_ref[leitor], resumir_documento(doc, str(tmp)))
                if leitor == rota:
                    avisos.append("auditoria sem leitor independente (só há uma rota DWG)")
            except Exception as e:  # noqa: BLE001
                avisos.append(f"auditoria não rodou (leitor {leitor}): {e}")
        del doc
        nota = _pontuar(auditoria)
        if melhor is None or nota < melhor[0]:
            if melhor is not None:
                melhor[2].unlink(missing_ok=True)
            melhor = (nota, rota, tmp, avisos, recuperado, auditoria)
        else:
            tmp.unlink(missing_ok=True)
        if nota[0] < _PESO["perdas_graves"]:
            break  # bom o bastante; não precisa tentar as próximas
        if auditoria is not None and not _perda_estrutural(auditoria):
            # Só texto/geometria divergente com as mesmas contagens: costuma ser diferença
            # entre leitores, não perda. Tentar as outras rotas custa minutos e elas são piores.
            avisos.append("divergências só de conteúdo; outras rotas não foram tentadas")
            break
        restantes = [r for r in ordem[i + 1:] if ROTAS[r].disponivel()]
        if restantes:
            log.info("rota %s com perdas graves; tentando %s", rota, restantes)

    if melhor is None:
        erros = "; ".join(f"{t.rota}: {t.erro}" for t in tentativas)
        raise ErroConversao(f"Nenhuma rota conseguiu converter o DWG ({erros})")

    _, rota, tmp, avisos, recuperado, auditoria = melhor
    os.replace(tmp, destino)
    if auditoria is not None:
        auditoria.b.arquivo = str(destino)
        avisos = avisos + _avisos_auditoria(auditoria)
    falhas = [t for t in tentativas if not t.ok and t.erro != "indisponível"]
    for t in falhas:
        avisos.append(f"rota {t.rota} falhou: {t.erro}")
    return RelatorioImportacao(
        origem=str(origem), destino=str(destino), formato_origem="dwg", rota=rota,
        tentativas=tentativas, recuperado=recuperado, avisos=avisos, auditoria=auditoria,
    )


# ----------------------------------------------------------------- exportação


def exportar(
    origem_dxf: Path, destino: Path, formato: Literal["dxf", "dwg"], doc: Drawing | None = None
) -> list[str]:
    """Exporta o DXF de uma versão. Devolve avisos (vazio = tudo certo).

    `doc` (opcional): o ezdxf.Drawing já aberto desse mesmo DXF, para a auditoria não reler
    o arquivo (ler um DXF grande leva segundos)."""
    avisos, _, _ = exportar_com_relatorio(origem_dxf, destino, formato, doc=doc)
    return avisos


def exportar_com_relatorio(
    origem_dxf: Path,
    destino: Path,
    formato: Literal["dxf", "dwg"],
    rotas: list[str] | None = None,
    doc: Drawing | None = None,
) -> tuple[list[str], RelatorioFidelidade | None, str]:
    """Como `exportar`, mas devolve também a auditoria e a rota usada."""
    origem_dxf, destino = Path(origem_dxf), Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if formato == "dxf":
        if origem_dxf.resolve() != destino.resolve():
            shutil.copyfile(origem_dxf, destino)
        return [], None, "copia"
    if formato != "dwg":
        raise ErroConversao(f"formato de exportação desconhecido: {formato}")

    versao = versao_dwg()
    ordem = rotas or ordem_exportacao()
    falhas: list[str] = []
    resumo_origem: ResumoDesenho | None = None
    melhor: tuple | None = None  # (nota, rota, tmp, avisos, auditoria)

    for rota in ordem:
        if not ROTAS[rota].disponivel():
            continue
        tmp = destino.with_name(f".{destino.name}.{rota}.tmp.dwg")
        try:
            avisos = ROTAS[rota].dxf_para_dwg(origem_dxf, tmp, versao)
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            falhas.append(f"rota {rota} falhou: {str(e)[:300]}")
            continue
        auditoria = None
        if _verificar():
            leitor = os.environ.get("CAD_IA_LEITOR_AUDITORIA") or leitor_referencia(evitar=None)
            try:
                if resumo_origem is None:
                    resumo_origem = resumir(origem_dxf, doc=doc)
                auditoria = comparar(resumo_origem, resumir(tmp, leitor))
            except Exception as e:  # noqa: BLE001
                avisos.append(f"não deu para conferir o DWG gerado (leitor {leitor}): {e}")
        nota = _pontuar(auditoria)
        if melhor is None or nota < melhor[0]:
            if melhor is not None:
                melhor[2].unlink(missing_ok=True)
            melhor = (nota, rota, tmp, avisos, auditoria)
        else:
            tmp.unlink(missing_ok=True)
        if nota[0] < _PESO["perdas_graves"]:
            break
        if auditoria is not None and not _perda_estrutural(auditoria):
            break  # só conteúdo divergente: as outras rotas são piores e custam minutos

    if melhor is None:
        detalhe = "; ".join(falhas) or "nenhuma rota DWG disponível (instale o ODA File Converter)"
        raise ErroConversao(f"Não foi possível gerar o DWG: {detalhe}")
    _, rota, tmp, avisos, auditoria = melhor
    os.replace(tmp, destino)
    if auditoria is not None:
        auditoria.b.arquivo = str(destino)
        avisos = avisos + _avisos_auditoria(auditoria)
    if rota != ordem[0]:
        avisos.insert(0, f"DWG gerado pela rota {rota} (fallback)")
    return falhas + avisos, auditoria, rota


def perda_grave_na_exportacao(avisos: list[str], auditoria: RelatorioFidelidade | None, rota: str) -> str | None:
    """Explicação se o arquivo exportado não é confiável (None = pode entregar sem perguntar).

    Grave: o DWG saiu por uma rota de reserva (ex.: CADCraft, quando o ODA falhou ou não existe)
    ou a auditoria do arquivo gerado achou perdas graves."""
    motivos = []
    if any(str(a).startswith("DWG gerado pela rota") for a in avisos):
        motivos.append(f"o DWG foi gerado pela rota de reserva {rota}, não pela principal")
    if auditoria is not None and auditoria.veredito == "perdas_graves":
        motivos.append(f"a conferência do arquivo gerado achou perdas graves: {auditoria.resumo}")
    return "; ".join(motivos) or None


def descrever(rel: RelatorioImportacao) -> str:
    """Uma linha legível sobre a importação (para logs e interface)."""
    v = ROTULO_VEREDITO[rel.auditoria.veredito] if rel.auditoria else "sem auditoria"
    return f"{Path(rel.origem).name}: {rel.formato_origem.upper()} via {rel.rota}, {v}"
