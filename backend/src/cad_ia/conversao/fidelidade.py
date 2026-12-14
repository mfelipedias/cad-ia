"""Compara as rotas DWG⇄DXF em arquivos de teste e escreve docs/fidelidade.md.

    cd backend && uv run python -m cad_ia.conversao.fidelidade ARQUIVOS_OU_PASTAS...
        [--saida ../docs/fidelidade.md] [--json ../docs/fidelidade.json] [--rotas oda,cadcraft,libredwg]

Para cada arquivo e cada rota disponível:
- Importação (só DWG): DWG → DXF pela rota; o DXF precisa abrir no ezdxf (direto ou com recover);
  compara com a leitura de referência (ODA, que usa o ODA SDK compatível com o AutoCAD). A
  linha da própria ODA é comparada com a leitura da LibreDWG, como verificação cruzada.
- Exportação (ida e volta): o DXF (o original, ou a leitura de referência do DWG) é regravado
  pelo ezdxf, como o CAD-IA faz a cada versão, convertido em DWG pela rota e relido pela ODA
  (o que o AutoCAD/nanoCAD vão ver). Compara com o DXF regravado.

Para DWGs próprios (em amostras/reais/, ignorada pelo git), é o mesmo comando apontando para lá.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import ezdxf

from cad_ia import config
from cad_ia.conversao import auditoria as aud
from cad_ia.conversao.modelos import ROTULO_VEREDITO, RelatorioFidelidade
from cad_ia.conversao.rotas import ROTAS, versao_dwg

SIMBOLO = {"ok": "✅ ok", "perdas": "⚠️ perdas", "perdas_graves": "❌ graves"}


@dataclass
class Resultado:
    arquivo: str
    rota: str
    etapa: str  # "importacao" | "exportacao"
    ok: bool
    veredito: str | None = None
    entidades: tuple[int, int] | None = None
    ezdxf: str = ""  # "direto" | "recover" | "falhou"
    segundos: float = 0.0
    erro: str | None = None
    referencia: str = ""
    resumo: str = ""
    diferencas: list[dict] = field(default_factory=list)
    markdown: str = ""


def _coletar(alvos: list[str]) -> list[Path]:
    arquivos: list[Path] = []
    for alvo in alvos:
        p = Path(alvo)
        if p.is_dir():
            arquivos += sorted(
                f for f in p.rglob("*")
                if f.suffix.lower() in (".dwg", ".dxf") and "report" not in f.parts and f.is_file()
            )
        elif p.is_file():
            arquivos.append(p)
        else:
            print(f"aviso: {alvo} não existe", file=sys.stderr)
    return arquivos


def _de_relatorio(res: Resultado, rel: RelatorioFidelidade) -> None:
    res.veredito = rel.veredito
    res.entidades = (rel.a.total_entidades, rel.b.total_entidades)
    res.resumo = rel.resumo
    res.diferencas = [d.model_dump() for d in rel.diferencas if d.gravidade != "info"][:30]
    res.markdown = rel.markdown(limite=15)


def _abrir_ezdxf(caminho: Path) -> tuple[str, list[str]]:
    try:
        ezdxf.readfile(caminho)
        return "direto", []
    except Exception:  # noqa: BLE001
        pass
    try:
        _, avisos, _ = aud.abrir_dxf(caminho)
        return "recover", avisos
    except Exception as e:  # noqa: BLE001
        return "falhou", [str(e)]


def avaliar(arquivo: Path, rotas: list[str], tmp: Path) -> tuple[list[Resultado], dict]:
    resultados: list[Resultado] = []
    info: dict = {"arquivo": str(arquivo), "formato": arquivo.suffix.lower().lstrip(".")}
    nome = arquivo.name
    base = tmp / arquivo.stem
    base.mkdir(parents=True, exist_ok=True)

    # 1. DXF de partida e leitura de referência
    if arquivo.suffix.lower() == ".dwg":
        leitor_ref = "oda" if ROTAS["oda"].disponivel() else aud.leitor_referencia()
        dxf_ref = base / "referencia.dxf"
        try:
            ROTAS[leitor_ref].dwg_para_dxf(arquivo, dxf_ref)
            resumo_ref = aud.resumir(dxf_ref)
            resumo_ref.lido_por = f"ezdxf via {leitor_ref}"
        except Exception as e:  # noqa: BLE001
            info["erro"] = f"leitura de referência ({leitor_ref}) falhou: {e}"
            dxf_ref, resumo_ref = None, None
        info["referencia"] = leitor_ref
        # verificação cruzada da referência
        cruzado = next((r for r in ("libredwg", "cadcraft") if r != leitor_ref and ROTAS[r].disponivel()), None)

        for rota in rotas:
            res = Resultado(nome, rota, "importacao", ok=False)
            saida = base / f"imp-{rota}.dxf"
            t0 = time.perf_counter()
            try:
                ROTAS[rota].dwg_para_dxf(arquivo, saida)
                res.segundos = round(time.perf_counter() - t0, 2)
                res.ezdxf, avisos = _abrir_ezdxf(saida)
                if res.ezdxf == "falhou":
                    raise RuntimeError("ezdxf não abriu o DXF: " + "; ".join(avisos)[:300])
                res.ok = True
                if rota == leitor_ref and cruzado:
                    res.referencia = f"{cruzado} (cruzada)"
                    rel = aud.comparar(aud.resumir(arquivo, cruzado), aud.resumir(saida))
                elif resumo_ref is not None:
                    res.referencia = leitor_ref
                    rel = aud.comparar(resumo_ref, aud.resumir(saida))
                else:
                    rel = None
                if rel is not None:
                    _de_relatorio(res, rel)
            except Exception as e:  # noqa: BLE001
                res.segundos = round(time.perf_counter() - t0, 2)
                res.erro = str(e)[:400]
            resultados.append(res)
        origem_dxf = dxf_ref
    else:
        origem_dxf = arquivo
        res = Resultado(nome, "ezdxf", "importacao", ok=False)
        t0 = time.perf_counter()
        res.ezdxf, avisos = _abrir_ezdxf(arquivo)
        res.segundos = round(time.perf_counter() - t0, 2)
        res.ok = res.ezdxf != "falhou"
        res.erro = None if res.ok else "; ".join(avisos)[:400]
        resultados.append(res)

    if origem_dxf is None:
        return resultados, info

    # 2. Exportação: DXF regravado pelo ezdxf → DWG pela rota → relido pela referência
    try:
        doc, _, _ = aud.abrir_dxf(origem_dxf)
        regravado = base / "regravado-ezdxf.dxf"
        doc.saveas(regravado)
        resumo_origem = aud.resumir(regravado)
    except Exception as e:  # noqa: BLE001
        info["erro_exportacao"] = f"ezdxf não regravou o DXF: {e}"
        return resultados, info
    info["entidades"] = resumo_origem.total_entidades
    versao = versao_dwg()
    leitor_volta = "oda" if ROTAS["oda"].disponivel() else None
    for rota in rotas:
        res = Resultado(nome, rota, "exportacao", ok=False)
        dwg = base / f"exp-{rota}.dwg"
        t0 = time.perf_counter()
        try:
            ROTAS[rota].dxf_para_dwg(regravado, dwg, versao)
            res.segundos = round(time.perf_counter() - t0, 2)
            leitor = leitor_volta or rota
            res.referencia = f"relido por {leitor}"
            try:
                relido = aud.resumir(dwg, leitor)
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"DWG gerado, mas a {leitor} não conseguiu lê-lo: {e}") from e
            rel = aud.comparar(resumo_origem, relido)
            res.ok = True
            _de_relatorio(res, rel)
        except Exception as e:  # noqa: BLE001
            res.segundos = res.segundos or round(time.perf_counter() - t0, 2)
            res.erro = str(e)[:400]
        resultados.append(res)
    return resultados, info


# ----------------------------------------------------------------- relatório


def _celula(r: Resultado | None) -> str:
    if r is None:
        return "—"
    if not r.ok:
        return f"💥 falhou ({r.segundos:.1f} s)"
    partes = [SIMBOLO.get(r.veredito, "ok (sem comparação)") if r.veredito else "abre"]
    if r.entidades:
        partes.append(f"{r.entidades[0]}→{r.entidades[1]}")
    if r.ezdxf == "recover":
        partes.append("recover")
    partes.append(f"{r.segundos:.1f} s")
    return " · ".join(partes)


def _placar(resultados: list[Resultado], rota: str, etapa: str) -> dict:
    rs = [r for r in resultados if r.rota == rota and r.etapa == etapa]
    return {
        "total": len(rs),
        "ok": sum(1 for r in rs if r.ok and r.veredito == "ok"),
        "perdas": sum(1 for r in rs if r.ok and r.veredito == "perdas"),
        "graves": sum(1 for r in rs if r.ok and r.veredito == "perdas_graves"),
        "falhas": sum(1 for r in rs if not r.ok),
        "segundos": round(sum(r.segundos for r in rs), 1),
    }


PREFERENCIA = ("oda", "cadcraft", "libredwg")  # desempate: a referência primeiro, não a mais rápida


def _nota(p: dict, rota: str = "") -> tuple:
    pref = PREFERENCIA.index(rota) if rota in PREFERENCIA else len(PREFERENCIA)
    return (p["falhas"] + p["graves"], p["perdas"], pref)


def escrever_markdown(resultados: list[Resultado], infos: list[dict], rotas: list[str], destino: Path) -> str:
    agora = datetime.now().strftime("%d/%m/%Y %H:%M")
    linhas = [
        "# Fidelidade das rotas DWG⇄DXF",
        "",
        f"Gerado em {agora} por `uv run python -m cad_ia.conversao.fidelidade` "
        f"({len(infos)} arquivo(s)). DWG exportado na versão {versao_dwg()}.",
        "",
        "## Rotas",
        "",
        "| rota | disponível | versão | observação |",
        "|---|---|---|---|",
    ]
    for r in ROTAS.values():
        try:
            det = r.detalhe()
        except Exception as e:  # noqa: BLE001
            det = str(e)
        linhas.append(f"| {r.nome} | {'sim' if r.disponivel() else 'não'} | {det} | {r.descricao} |")

    linhas += [
        "",
        "## Como ler",
        "",
        "- **Importação** (só DWG): DWG → DXF pela rota, aberto no ezdxf e comparado com a leitura de "
        "referência pela ODA. A linha da ODA é comparada com a leitura da LibreDWG (verificação cruzada; "
        "diferenças ali podem ser da LibreDWG).",
        "- **Exportação**: o DXF é regravado pelo ezdxf (como cada versão do CAD-IA), convertido em DWG "
        "pela rota e relido pela ODA, que é o que o AutoCAD/nanoCAD do cliente vão abrir.",
        "- Veredito: ✅ ok · ⚠️ perdas (leves: estilo, definição de bloco não usada, XDATA, pequenas "
        "mudanças) · ❌ graves (entidades, textos, atributos, inserções ou camadas sumiram, geometria "
        "alterada em mais de 1%, unidade mudou) · 💥 a rota falhou.",
        "- `A→B` = entidades no model space antes → depois.",
        "",
        "## Placar por rota",
        "",
        "| rota | etapa | arquivos | ✅ ok | ⚠️ perdas | ❌ graves | 💥 falhas | tempo total |",
        "|---|---|---|---|---|---|---|---|",
    ]
    placares: dict[tuple[str, str], dict] = {}
    for etapa in ("importacao", "exportacao"):
        for rota in rotas:
            p = _placar(resultados, rota, etapa)
            if p["total"] == 0:
                continue
            placares[(rota, etapa)] = p
            linhas.append(
                f"| {rota} | {'importação' if etapa == 'importacao' else 'exportação'} | {p['total']} | "
                f"{p['ok']} | {p['perdas']} | {p['graves']} | {p['falhas']} | {p['segundos']} s |"
            )

    # recomendação
    def melhor(etapa: str) -> str | None:
        cands = [(rota, p) for (rota, e), p in placares.items() if e == etapa]
        if not cands:
            return None
        return min(cands, key=lambda x: _nota(x[1], x[0]))[0]

    rec_imp, rec_exp = melhor("importacao"), melhor("exportacao")
    linhas += ["", "## Recomendação", ""]
    if rec_imp or rec_exp:
        vazio = {"falhas": 99, "graves": 99, "perdas": 99}

        def nota_total(r: str) -> tuple:
            ni = _nota(placares.get((r, "importacao"), vazio), r)
            ne = _nota(placares.get((r, "exportacao"), vazio), r)
            return (ni[0] + ne[0], ni[1] + ne[1], ni[2])

        ordem_sugerida = sorted(rotas, key=nota_total)
        linhas += [
            f"- Importação (DWG→DXF): **{rec_imp or '—'}**.",
            f"- Exportação (DXF→DWG): **{rec_exp or '—'}**.",
            f"- Cadeia sugerida (importação + exportação somadas): `CAD_IA_ROTA_DWG={','.join(ordem_sugerida)}` "
            "(a primeira que não der perdas graves vence; se todas derem, fica a melhor).",
            "- Empate em fidelidade é decidido a favor da referência (ODA), não da mais rápida: a "
            "importação da ODA é conferida pela leitura da LibreDWG, e a das outras, pela da ODA.",
            "- Rota mais segura sempre disponível: exportar DXF e salvar como DWG no nanoCAD/AutoCAD.",
        ]
    linhas += _notas_extras()

    # tabela por arquivo
    linhas += ["", "## Resultados por arquivo", ""]
    cab = "| arquivo | entidades | " + " | ".join(
        f"importação {r}" for r in rotas) + " | " + " | ".join(f"exportação {r}" for r in rotas) + " |"
    linhas += [cab, "|" + "---|" * (2 + 2 * len(rotas))]
    por_arquivo: dict[str, list[Resultado]] = {}
    for r in resultados:
        por_arquivo.setdefault(r.arquivo, []).append(r)
    for info in infos:
        nome = Path(info["arquivo"]).name
        rs = por_arquivo.get(nome, [])
        def achar(rota, etapa):
            return next((r for r in rs if r.rota == rota and r.etapa == etapa), None)
        imp = []
        for rota in rotas:
            if info["formato"] == "dxf":
                ez = achar("ezdxf", "importacao")
                imp.append("DXF: ezdxf " + (ez.ezdxf if ez else "?") if rota == rotas[0] else "")
            else:
                imp.append(_celula(achar(rota, "importacao")))
        exp = [_celula(achar(rota, "exportacao")) for rota in rotas]
        linhas.append(f"| `{nome}` ({info['formato'].upper()}) | {info.get('entidades', '?')} | "
                      + " | ".join(imp) + " | " + " | ".join(exp) + " |")
        if info.get("erro") or info.get("erro_exportacao"):
            linhas.append(f"| ↳ erro | | {info.get('erro') or info.get('erro_exportacao')} |")

    # detalhes das perdas
    problemas = [r for r in resultados if (r.ok and r.veredito and r.veredito != "ok") or not r.ok]
    if problemas:
        linhas += ["", "## Detalhes das perdas", ""]
        for r in problemas:
            etapa = "importação" if r.etapa == "importacao" else "exportação"
            linhas.append(f"### `{r.arquivo}`: {etapa} por {r.rota}"
                          + (f" (comparado com {r.referencia})" if r.referencia else ""))
            linhas.append("")
            if not r.ok:
                linhas.append(f"Falhou: {r.erro}")
            else:
                linhas.append(r.markdown)
            linhas.append("")
    texto = "\n".join(linhas).rstrip() + "\n"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    return texto


def _notas_extras() -> list[str]:
    return [
        "",
        "Como rodar e configurar:",
        "",
        "- Relatório: `cd backend && uv run python -m cad_ia.conversao.fidelidade ../amostras/reais` "
        "(aceita arquivos e pastas; `--rotas oda,cadcraft` limita; `--json arquivo.json` grava os dados).",
        "- Corpus usado aqui: `amostras/sintetica/` (gerada por `gerar.py`), `amostras/corpus/` "
        "(clone de storytold/cadcraft-corpus) e `amostras/corpus-libredwg/` (DWGs do AutoCAD 2000–2018 "
        "da suíte de testes da LibreDWG). Os dois últimos ficam fora do git.",
        "- Variáveis: `CAD_IA_ROTA_DWG` (ordem das rotas), `CAD_IA_ROTA_DWG_EXPORTAR` (só exportação), "
        "`CAD_IA_VERSAO_DWG` (2000…2018, padrão 2018), `CAD_IA_ODA`, `CAD_IA_LIBREDWG`, "
        "`CAD_IA_TIMEOUT_CONVERSAO` (s, padrão 300), `CAD_IA_VERIFICAR_CONVERSAO=0` (pula a auditoria "
        "automática), `CAD_IA_LEITOR_AUDITORIA` (rota que relê o DWG na auditoria).",
        "",
        "Observações da avaliação (Fase 0):",
        "",
        "- **ODA File Converter** roda sem tela com `QT_QPA_PLATFORM=offscreen`: o pacote só traz o "
        "plugin xcb, então o `libqoffscreen.so` foi copiado do wheel PyQt6-Qt6 6.9.2 (mesma série "
        "Qt 6.9 do ODA) e o `libOpenGL.so.0` foi extraído do .deb `libopengl0` (sem instalar). "
        "Instalação (sem sudo): `bash backend/src/cad_ia/conversao/instalar_ferramentas.sh oda`.",
        "- **CADCraft CLI** descarta o que não entende (ex.: MLEADER) e às vezes reescreve "
        "polilinhas; só grava DWG 2018.",
        "- **LibreDWG 0.15** compilada de fonte (`ferramentas/libredwg/`); a gravação de DWG ainda "
        "é marcada como experimental pelo projeto.",
        "- **acadrust com patches** (Limpar DWG) não foi avaliada: exige instalar Rust/cargo e a ODA "
        "já cobre as duas direções sem perdas nos testes.",
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("alvos", nargs="+", help="arquivos DWG/DXF ou pastas")
    ap.add_argument("--saida", default=str(config.RAIZ_PROJETO / "docs" / "fidelidade.md"))
    ap.add_argument("--json", default=None, help="também grava os resultados em JSON")
    ap.add_argument("--rotas", default=None, help="rotas a avaliar (padrão: todas as disponíveis)")
    args = ap.parse_args(argv)

    nomes = args.rotas.split(",") if args.rotas else list(ROTAS)
    rotas = [n for n in nomes if n in ROTAS and ROTAS[n].disponivel()]
    if not rotas:
        print("nenhuma rota DWG disponível", file=sys.stderr)
        return 2
    arquivos = _coletar(args.alvos)
    if not arquivos:
        print("nenhum arquivo DWG/DXF encontrado", file=sys.stderr)
        return 2

    resultados: list[Resultado] = []
    infos: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="cadia-fid-") as tmp:
        for i, arq in enumerate(arquivos, 1):
            t0 = time.perf_counter()
            rs, info = avaliar(arq, rotas, Path(tmp) / f"{i:03d}")
            resultados += rs
            infos.append(info)
            vereditos = ", ".join(
                f"{r.etapa[:3]}/{r.rota}={ROTULO_VEREDITO.get(r.veredito, 'abre') if r.ok else 'FALHOU'}"
                for r in rs
            )
            print(f"[{i}/{len(arquivos)}] {arq.name} ({time.perf_counter() - t0:.1f} s): {vereditos}")

    escrever_markdown(resultados, infos, rotas, Path(args.saida))
    print(f"relatório: {args.saida}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"infos": infos, "resultados": [r.__dict__ for r in resultados]},
                       ensure_ascii=False, indent=1, default=str),
            encoding="utf-8",
        )
        print(f"json: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
