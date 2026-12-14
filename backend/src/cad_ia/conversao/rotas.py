"""Rotas externas de conversão DWG⇄DXF: ODA File Converter, LibreDWG e CADCraft CLI.

Cada rota é um binário em `ferramentas/` (fora do git). Uma rota ausente fica indisponível e a
cadeia de fallback pula para a próxima. Variáveis de ambiente:

- CAD_IA_ROTA_DWG: ordem das rotas, separadas por vírgula (padrão em ORDEM_PADRAO).
- CAD_IA_ROTA_DWG_EXPORTAR: ordem só para DXF→DWG (padrão: a mesma de CAD_IA_ROTA_DWG).
- CAD_IA_VERSAO_DWG: versão do DWG exportado (2000, 2004, 2007, 2010, 2013, 2018; padrão 2018).
- CAD_IA_ODA: executável do ODA File Converter.
- CAD_IA_LIBREDWG: pasta com dwg2dxf e dxf2dwg.
- CAD_IA_TIMEOUT_CONVERSAO: limite por conversão, em segundos (padrão 300).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from cad_ia import config

# Ordem decidida pela Fase 0 (docs/fidelidade.md).
# LibreDWG saiu da ordem automática: grava DWG que nem a ODA lê e tem histórico longo de falhas de
# memória com DWG malformado (arquivo de terceiro). Continua disponível pedindo a rota explicitamente.
ORDEM_PADRAO = ("oda", "cadcraft")

VERSOES_DWG = ("2000", "2004", "2007", "2010", "2013", "2018")


class ErroConversao(Exception):
    """Falha de uma rota (ou de todas). A mensagem é para o usuário."""


def _timeout() -> float:
    return float(os.environ.get("CAD_IA_TIMEOUT_CONVERSAO", "300"))


def versao_dwg() -> str:
    v = os.environ.get("CAD_IA_VERSAO_DWG", "2018").strip().upper().removeprefix("ACAD").removeprefix("R")
    if v not in VERSOES_DWG:
        raise ErroConversao(f"CAD_IA_VERSAO_DWG inválida: {v!r} (use {', '.join(VERSOES_DWG)})")
    return v


def _rodar(cmd: list[str], env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_timeout(),
            env={**os.environ, **(env or {})},
            cwd=cwd,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as e:
        raise ErroConversao(f"{Path(cmd[0]).name}: passou de {e.timeout:.0f} s") from e
    except OSError as e:
        raise ErroConversao(f"{Path(cmd[0]).name}: não executou ({e})") from e


def _saida_ruim(destino: Path) -> bool:
    return not destino.is_file() or destino.stat().st_size == 0


def _ultimas_linhas(texto: str, n: int = 6) -> str:
    linhas = [l for l in texto.strip().splitlines() if l.strip()]
    return " | ".join(linhas[-n:])


class Rota:
    nome = ""
    descricao = ""

    def disponivel(self) -> bool:
        raise NotImplementedError

    def detalhe(self) -> str:
        """Versão ou motivo de estar indisponível."""
        return ""

    def dwg_para_dxf(self, origem: Path, destino: Path) -> list[str]:
        raise NotImplementedError

    def dxf_para_dwg(self, origem: Path, destino: Path, versao: str = "2018") -> list[str]:
        raise NotImplementedError


class RotaCadcraft(Rota):
    nome = "cadcraft"
    descricao = "CADCraft CLI (acadrust); descarta o que não entende"

    @property
    def exe(self) -> Path:
        return config.CADCRAFT_CLI

    def disponivel(self) -> bool:
        return self.exe.exists() and os.access(self.exe, os.X_OK)

    def detalhe(self) -> str:
        if not self.disponivel():
            return f"não encontrado em {self.exe}"
        r = _rodar([str(self.exe), "--version"])
        return r.stdout.strip() or "?"

    def _converter(self, origem: Path, destino: Path) -> list[str]:
        destino.unlink(missing_ok=True)
        r = _rodar([str(self.exe), "convert", str(origem), str(destino)])
        if r.returncode != 0 or _saida_ruim(destino):
            raise ErroConversao(f"cadcraft falhou: {_ultimas_linhas(r.stderr + r.stdout)}")
        saida = (r.stderr + "\n" + r.stdout).splitlines()
        return [l for l in saida if l.strip() and not l.startswith("wrote ")][:20]

    def dwg_para_dxf(self, origem: Path, destino: Path) -> list[str]:
        return self._converter(origem, destino)

    def dxf_para_dwg(self, origem: Path, destino: Path, versao: str = "2018") -> list[str]:
        avisos = self._converter(origem, destino)
        if versao != "2018":
            avisos.append(f"cadcraft só grava DWG 2018 (pedido: {versao})")
        return avisos


class RotaLibreDWG(Rota):
    nome = "libredwg"
    descricao = "GNU LibreDWG (dwg2dxf/dxf2dwg); gravação de DWG experimental"

    @property
    def pasta(self) -> Path:
        valor = os.environ.get("CAD_IA_LIBREDWG")
        return Path(valor) if valor else config.FERRAMENTAS / "libredwg" / "inst" / "bin"

    def disponivel(self) -> bool:
        return (self.pasta / "dwg2dxf").is_file() and (self.pasta / "dxf2dwg").is_file()

    def detalhe(self) -> str:
        if not self.disponivel():
            return f"não encontrado em {self.pasta}"
        r = _rodar([str(self.pasta / "dwg2dxf"), "--version"])
        return (r.stdout.strip().splitlines() or ["?"])[0]

    def dwg_para_dxf(self, origem: Path, destino: Path) -> list[str]:
        destino.unlink(missing_ok=True)
        r = _rodar([str(self.pasta / "dwg2dxf"), "-y", "-o", str(destino), str(origem)])
        if r.returncode != 0 and _saida_ruim(destino):
            raise ErroConversao(f"dwg2dxf falhou (código {r.returncode}): {_ultimas_linhas(r.stderr)}")
        if _saida_ruim(destino):
            raise ErroConversao("dwg2dxf não gerou o DXF")
        avisos = []
        if r.returncode != 0:
            avisos.append(f"dwg2dxf terminou com código {r.returncode} (DXF gerado mesmo assim)")
        return avisos + _avisos_libredwg(r.stderr)

    def dxf_para_dwg(self, origem: Path, destino: Path, versao: str = "2018") -> list[str]:
        destino.unlink(missing_ok=True)
        r = _rodar(
            [str(self.pasta / "dxf2dwg"), "-y", "--as", f"r{versao}", "-o", str(destino), str(origem)]
        )
        if _saida_ruim(destino):
            raise ErroConversao(f"dxf2dwg falhou (código {r.returncode}): {_ultimas_linhas(r.stderr)}")
        avisos = []
        if r.returncode != 0:
            avisos.append(f"dxf2dwg terminou com código {r.returncode} (DWG gerado mesmo assim)")
        return avisos + _avisos_libredwg(r.stderr)


def _avisos_libredwg(stderr: str) -> list[str]:
    linhas = [l.strip() for l in stderr.splitlines() if l.strip()]
    erros = [l for l in linhas if l.upper().startswith(("ERROR", "WARNING"))]
    if not erros:
        return []
    unicos = list(dict.fromkeys(erros))
    saida = unicos[:5]
    if len(erros) > 5:
        saida.append(f"(libredwg: {len(erros)} mensagens de erro/aviso no total)")
    return saida


class RotaODA(Rota):
    nome = "oda"
    descricao = "ODA File Converter (gratuito, Teigha/ODA SDK), sem tela via Qt offscreen"

    @property
    def exe(self) -> Path:
        valor = os.environ.get("CAD_IA_ODA")
        if valor:
            return Path(valor)
        base = config.FERRAMENTAS / "oda" / "pkg" / "usr" / "bin"
        candidatos = sorted(base.glob("ODAFileConverter_*/ODAFileConverter")) if base.is_dir() else []
        return candidatos[-1] if candidatos else base / "ODAFileConverter"

    def disponivel(self) -> bool:
        return self.exe.is_file() and os.access(self.exe, os.X_OK)

    def detalhe(self) -> str:
        if not self.disponivel():
            return f"não encontrado em {self.exe}"
        return self.exe.parent.name.replace("ODAFileConverter_", "ODA File Converter ")

    def _env(self) -> dict:
        env = {"QT_QPA_PLATFORM": os.environ.get("CAD_IA_ODA_QPA", "offscreen")}
        libs = config.FERRAMENTAS / "oda" / "libs"  # libOpenGL.so.0 extraído do .deb
        if libs.is_dir():
            env["LD_LIBRARY_PATH"] = ":".join(
                p for p in (str(libs), os.environ.get("LD_LIBRARY_PATH", "")) if p
            )
        return env

    def _converter(self, origem: Path, destino: Path, versao: str, tipo: str) -> list[str]:
        destino.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="cadia-oda-") as tmp:
            ent, sai = Path(tmp, "entrada"), Path(tmp, "saida")
            ent.mkdir()
            sai.mkdir()
            nome = "desenho" + origem.suffix.lower()
            shutil.copyfile(origem, ent / nome)
            # ODAFileConverter <pasta entrada> <pasta saída> <versão> <DWG|DXF> <recursivo> <auditar> [filtro]
            r = _rodar(
                [str(self.exe), str(ent), str(sai), f"ACAD{versao}", tipo, "0", "1", nome],
                env=self._env(),
            )
            gerado = sai / ("desenho." + tipo.lower())
            avisos = []
            for extra in sai.iterdir():
                if extra != gerado and extra.is_file():
                    texto = extra.read_text(errors="replace").strip()
                    if texto:
                        avisos.append(f"ODA ({extra.suffix}): {_ultimas_linhas(texto, 4)}")
            if _saida_ruim(gerado):
                detalhe = " ".join(avisos) or _ultimas_linhas(r.stderr + r.stdout)
                raise ErroConversao(f"ODA não gerou o arquivo (código {r.returncode}): {detalhe}")
            shutil.move(gerado, destino)
        return avisos

    def dwg_para_dxf(self, origem: Path, destino: Path) -> list[str]:
        return self._converter(origem, destino, "2018", "DXF")

    def dxf_para_dwg(self, origem: Path, destino: Path, versao: str = "2018") -> list[str]:
        return self._converter(origem, destino, versao, "DWG")


ROTAS: dict[str, Rota] = {r.nome: r for r in (RotaODA(), RotaCadcraft(), RotaLibreDWG())}


def _ordem(var: str, padrao: tuple[str, ...]) -> list[str]:
    valor = os.environ.get(var)
    nomes = [n.strip().lower() for n in valor.split(",")] if valor else list(padrao)
    desconhecidas = [n for n in nomes if n and n not in ROTAS]
    if desconhecidas:
        raise ErroConversao(f"{var}: rota desconhecida {desconhecidas} (use {', '.join(ROTAS)})")
    return [n for n in nomes if n]


def ordem_importacao() -> list[str]:
    return _ordem("CAD_IA_ROTA_DWG", ORDEM_PADRAO)


def ordem_exportacao() -> list[str]:
    if os.environ.get("CAD_IA_ROTA_DWG_EXPORTAR"):
        return _ordem("CAD_IA_ROTA_DWG_EXPORTAR", ORDEM_PADRAO)
    return ordem_importacao()


def rotas_disponiveis() -> list[dict]:
    """Para a interface/diagnóstico: [{nome, descricao, disponivel, detalhe}]."""
    saida = []
    for r in ROTAS.values():
        try:
            detalhe = r.detalhe()
        except ErroConversao as e:
            detalhe = str(e)
        saida.append(
            {"nome": r.nome, "descricao": r.descricao, "disponivel": r.disponivel(), "detalhe": detalhe}
        )
    return saida


def cronometrar(func, *args) -> tuple[list[str], float]:
    t0 = time.perf_counter()
    avisos = func(*args)
    return avisos, time.perf_counter() - t0
