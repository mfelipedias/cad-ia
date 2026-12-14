"""Documento: um DXF aberto com índice espacial, consultas e serialização.

`abrir_documento(projeto_id, versao)` usa um cache LRU em memória por (projeto, versão).
`Documento.doc` é o ezdxf.Drawing compartilhado: SOMENTE LEITURA.
"""

from __future__ import annotations

import fnmatch
import math
import os
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path
from types import MappingProxyType
from typing import Any, Iterable, Mapping

import ezdxf
import numpy as np
from ezdxf import recover
from ezdxf.entities import DXFGraphic
from shapely import LineString, STRtree, box

from cad_ia.armazenamento import Conflito, NaoEncontrado, caminho_versao, obter_projeto
from cad_ia.armazenamento.base import dxf_completo
from cad_ia.documento.geometria import (
    CaixaT,
    CalculadoraCaixas,
    geometria,
    pontos_arco,
    pontos_polilinha,
    r,
    serializar,
    texto_puro,
    unir,
    xy as xy_,
)
from cad_ia.modelos import Caixa, Camada, DefinicaoBloco, Entidade

LIMITE_SEGS_SNAP = 400  # trechos considerados nas interseções do snap (os mais perto do cursor)

UNIDADES = {
    1: "in", 2: "ft", 3: "mi", 4: "mm", 5: "cm", 6: "m", 7: "km", 8: "µin", 9: "mil",
    10: "yd", 11: "Å", 12: "nm", 13: "µm", 14: "dm", 15: "dam", 16: "hm", 17: "Gm",
}


def normalizar(texto: str) -> str:
    """Minúsculas sem acento (para busca)."""
    t = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


class ArquivoTruncado(Conflito, ezdxf.DXFStructureError):
    """DXF cortado (queda de energia, disco cheio): falta o fim `0 / EOF` (HTTP 409)."""


def ler_dxf(caminho: Path, exigir_completo: bool = True):
    """Lê o DXF; se estiver corrompido, tenta o modo de recuperação do ezdxf.

    Com `exigir_completo` (versões e resultados de script: arquivos gravados pelo próprio
    CAD-IA), um arquivo sem o fim `0 / EOF` é recusado com erro claro em vez de virar um
    desenho vazio."""
    if exigir_completo and not dxf_completo(caminho):
        raise ArquivoTruncado(
            f"o arquivo {Path(caminho).name} está incompleto (cortado antes do fim; queda de energia "
            "ou disco cheio?). Nada foi gravado; restaure uma versão anterior."
        )
    try:
        return ezdxf.readfile(caminho)
    except ezdxf.DXFStructureError:
        doc, _auditor = recover.readfile(caminho)
        return doc


def _como_tupla(caixa: Caixa | CaixaT | dict | Iterable[float]) -> CaixaT:
    if isinstance(caixa, Caixa):
        c = (caixa.x0, caixa.y0, caixa.x1, caixa.y1)
    elif isinstance(caixa, dict):
        c = (caixa["x0"], caixa["y0"], caixa["x1"], caixa["y1"])
    else:
        c = tuple(float(v) for v in caixa)  # type: ignore[assignment]
    x0, y0, x1, y1 = c
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


class Documento:
    def __init__(self, doc, projeto_id: str | None = None, versao: int | None = None) -> None:
        self.doc = doc
        self.projeto_id = projeto_id
        self.versao = versao
        self.msp = doc.modelspace()
        self._calc = CalculadoraCaixas(doc)
        self._entidades: dict[str, DXFGraphic] = {}
        self._caixas: dict[str, CaixaT] = {}
        self._handles: list[str] = []
        self._ordem: dict[str, int] = {}
        self._buscaveis: dict[str, str] | None = None
        self._trava = threading.Lock()
        t0 = time.perf_counter()
        self._indexar()
        self.tempo_indice = time.perf_counter() - t0

    # ------------------------------------------------------------ índice

    def _indexar(self) -> None:
        geoms = []
        for i, e in enumerate(self.msp):
            h = e.dxf.handle
            self._entidades[h] = e
            self._ordem[h] = i
            c = self._calc.caixa(e)
            if c is None:
                continue
            self._caixas[h] = c
            self._handles.append(h)
            geoms.append(c)
        if geoms:
            arr = np.asarray(geoms, dtype=float)
            self._arvore: STRtree | None = STRtree(box(arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]))
        else:
            self._arvore = None

    @property
    def quantidade(self) -> int:
        return len(self._entidades)

    def caixa_de(self, handle: str) -> CaixaT | None:
        return self._caixas.get(handle)

    # Acessores somente leitura do que a indexação guarda (usados pelo índice semântico).

    @property
    def handles_msp(self) -> list[str]:
        """Handles do model space COM caixa, na ordem do desenho (cópia)."""
        return list(self._handles)

    @property
    def caixas_msp(self) -> Mapping[str, CaixaT]:
        """handle -> caixa [x0,y0,x1,y1] (visão somente leitura)."""
        return MappingProxyType(self._caixas)

    @property
    def ordem_msp(self) -> Mapping[str, int]:
        """handle -> posição no model space (visão somente leitura)."""
        return MappingProxyType(self._ordem)

    @property
    def entidades_msp(self) -> Mapping[str, DXFGraphic]:
        """handle -> entidade ezdxf do model space (visão somente leitura; não altere as entidades)."""
        return MappingProxyType(self._entidades)

    def entidade_dxf(self, handle: str) -> DXFGraphic:
        """Entidade ezdxf do model space (somente leitura!)."""
        e = self._entidades.get(handle)
        if e is None:
            self._indexar_papel()
            e = self._papel.get(handle)
        if e is None:
            e2 = self.doc.entitydb.get(handle)
            if e2 is None or not e2.is_alive:
                raise NaoEncontrado(f"entidade não encontrada: {handle}")
            raise NaoEncontrado(f"a entidade {handle} ({e2.dxftype()}) não está no model space nem numa prancha")
        return e

    def tem(self, handle: str) -> bool:
        """Está no model space."""
        return handle in self._entidades

    # ------------------------------------------------------------ pranchas (paper space)

    def _indexar_papel(self) -> None:
        if getattr(self, "_papel", None) is not None:
            return
        papel: dict[str, DXFGraphic] = {}
        layout_de: dict[str, str] = {}
        caixas: dict[str, CaixaT | None] = {}
        for layout in self.doc.layouts:
            if layout.is_modelspace:
                continue
            for e in layout:
                h = e.dxf.handle
                papel[h] = e
                layout_de[h] = layout.name
                caixas[h] = self._calc.caixa(e)
        self._papel_caixas = caixas
        self._layout_de = layout_de
        self._papel = papel

    def tem_qualquer(self, handle: str) -> bool:
        """Está no model space ou numa prancha."""
        if handle in self._entidades:
            return True
        self._indexar_papel()
        return handle in self._papel

    def layout_de(self, handle: str) -> str | None:
        """None = model space; senão o nome da prancha."""
        if handle in self._entidades:
            return None
        self._indexar_papel()
        if handle not in self._papel:
            raise NaoEncontrado(f"entidade não encontrada: {handle}")
        return self._layout_de[handle]

    def layout_existe(self, nome: str | None) -> str | None:
        """Nome exato da prancha (sem diferenciar maiúsculas); 'Model'/None = model space -> None."""
        if nome is None or str(nome).strip().casefold() in ("", "model", "modelo", "model space"):
            return None
        alvo = str(nome).strip().casefold()
        for n in self.doc.layouts.names():
            if n.casefold() == alvo and n != "Model":
                return n
        raise NaoEncontrado(
            f"prancha inexistente: {nome!r}. Pranchas: {', '.join(self.nomes_layouts()) or 'nenhuma'}"
        )

    def nomes_layouts(self) -> list[str]:
        return [n for n in self.doc.layouts.names_in_taborder() if n != "Model"]

    def layouts(self) -> list[dict]:
        """Pranchas: nome, papel (largura/altura/unidade), total de entidades e viewports."""
        self._indexar_papel()
        contagem = Counter(
            n for h, n in self._layout_de.items()
            if not (self._papel[h].dxftype() == "VIEWPORT" and self._papel[h].dxf.get("id", 0) == 1)
        )
        saida = []
        for nome in self.nomes_layouts():
            layout = self.doc.layouts.get(nome)
            d = layout.dxf_layout.dxf
            papel = None
            try:
                (x0, y0), (x1, y1) = layout.get_paper_limits()
                unidade = {0: "pol", 1: "mm", 2: "px"}.get(int(d.get("plot_paper_units", 1)), "mm")
                papel = {"largura": r(x1 - x0, 3), "altura": r(y1 - y0, 3), "unidade": unidade,
                         "x0": r(x0, 3), "y0": r(y0, 3)}
            except Exception:
                pass
            vps = []
            for v in layout.query("VIEWPORT"):
                if v.dxf.get("id", 0) == 1:
                    continue  # a "viewport" da própria folha
                w, h = float(v.dxf.get("width", 0)), float(v.dxf.get("height", 0))
                vh = float(v.dxf.get("view_height", 0) or 0)
                vps.append({
                    "handle": v.dxf.handle,
                    "centro": xy_(v.dxf.center),
                    "largura": r(w, 3),
                    "altura": r(h, 3),
                    "centro_vista": xy_(v.dxf.get("view_center_point", (0, 0))),
                    "altura_vista": r(vh, 3),
                    "escala": r(h / vh, 6) if vh else None,  # unidades de papel por unidade do desenho
                    "ligada": v.dxf.get("status", 1) > 0,
                })
            saida.append({"nome": nome, "papel": papel, "total_entidades": contagem.get(nome, 0), "viewports": vps})
        return saida

    def handles_layout(self, nome: str) -> list[str]:
        exato = self.layout_existe(nome)
        if exato is None:
            return list(self._entidades)
        self._indexar_papel()
        # a viewport "da própria folha" (id 1) não é desenho
        return [
            h
            for h, n in self._layout_de.items()
            if n == exato and not (self._papel[h].dxftype() == "VIEWPORT" and self._papel[h].dxf.get("id", 0) == 1)
        ]

    # ------------------------------------------------------------ consultas

    def entidade(self, handle: str) -> Entidade:
        e = self.entidade_dxf(handle)
        if handle in self._entidades:
            return serializar(e, self._caixas.get(handle))
        return serializar(e, self._papel_caixas.get(handle), layout=self._layout_de.get(handle))

    def _candidatos(self, caixa: CaixaT) -> list[str]:
        if self._arvore is None:
            return []
        idx = self._arvore.query(box(*caixa))
        return [self._handles[i] for i in idx]

    def _toca(self, e: DXFGraphic, caixa: CaixaT) -> bool:
        """Teste fino para linhas/polilinhas/arcos (a caixa delas pode tocar sem a linha tocar)."""
        t = e.dxftype()
        c = self._caixas[e.dxf.handle]
        if caixa[0] <= c[0] and caixa[1] <= c[1] and caixa[2] >= c[2] and caixa[3] >= c[3]:
            return True  # totalmente dentro
        try:
            if t == "LINE":
                s0, s1 = e.dxf.start, e.dxf.end
                g = LineString([(s0.x, s0.y), (s1.x, s1.y)])
            elif t in ("LWPOLYLINE", "POLYLINE") and (t == "LWPOLYLINE" or e.is_2d_polyline or e.is_3d_polyline):
                geo = geometria(e)
                pts = pontos_polilinha(geo["pontos"], geo.get("bulges"), geo["fechada"])
                if len(pts) < 2:
                    return True
                g = LineString(pts)
            elif t in ("CIRCLE", "ARC"):
                geo = geometria(e)
                a0, a1 = (geo.get("angulo_inicial", 0.0), geo.get("angulo_final", 360.0))
                span = (a1 - a0) % 360.0 or 360.0
                n = max(8, int(span / 10))
                cx, cy = geo["centro"]
                rr = geo["raio"]
                pts = [
                    (cx + rr * math.cos(math.radians(a0 + span * k / n)), cy + rr * math.sin(math.radians(a0 + span * k / n)))
                    for k in range(n + 1)
                ]
                g = LineString(pts)
            else:
                return True
            return g.intersects(box(*caixa))
        except Exception:
            return True

    def consultar(
        self,
        caixa: Caixa | CaixaT,
        camadas: Iterable[str] | None = None,
        tipos: Iterable[str] | None = None,
        limite: int | None = 500,
        precisa: bool = True,
    ) -> tuple[list[str], int]:
        """Handles das entidades que tocam a caixa (mais perto do centro primeiro) e o total."""
        cx = _como_tupla(caixa)
        cams = {normalizar(c) for c in camadas} if camadas else None
        tps = {t.upper() for t in tipos} if tipos else None
        achados = []
        for h in self._candidatos(cx):
            e = self._entidades[h]
            if tps and e.dxftype() not in tps:
                continue
            if cams and normalizar(e.dxf.get("layer", "0")) not in cams:
                continue
            if precisa and not self._toca(e, cx):
                continue
            achados.append(h)
        mx, my = (cx[0] + cx[2]) / 2, (cx[1] + cx[3]) / 2

        def dist(h: str) -> float:
            c = self._caixas[h]
            return math.hypot((c[0] + c[2]) / 2 - mx, (c[1] + c[3]) / 2 - my)

        achados.sort(key=dist)
        total = len(achados)
        if limite is not None:
            achados = achados[: max(0, int(limite))]
        return achados, total

    def entidades_na_caixa(
        self,
        caixa: Caixa | CaixaT,
        camadas: Iterable[str] | None = None,
        tipos: Iterable[str] | None = None,
        limite: int = 500,
    ) -> list[Entidade]:
        handles, _ = self.consultar(caixa, camadas, tipos, limite)
        return [self.entidade(h) for h in handles]

    def _texto_buscavel(self) -> dict[str, str]:
        if self._buscaveis is None:
            b = {}
            for h, e in self._entidades.items():
                t = e.dxftype()
                if t in ("TEXT", "MTEXT"):
                    b[h] = normalizar(texto_puro(e))
                elif t == "INSERT":
                    partes = [e.dxf.get("name", "")]
                    partes += [f"{a.dxf.get('tag', '')}={a.dxf.get('text', '')}" for a in e.attribs]
                    b[h] = normalizar(" ".join(partes))
                elif t == "DIMENSION":
                    b[h] = normalizar(e.dxf.get("text", ""))
            self._buscaveis = b
        return self._buscaveis

    def buscar(
        self,
        texto: str | None = None,
        camada: str | None = None,
        bloco: str | None = None,
        tipo: str | None = None,
        limite: int = 200,
        caixa: Caixa | CaixaT | None = None,
    ) -> list[Entidade]:
        handles, _ = self.buscar_handles(texto, camada, bloco, tipo, limite, caixa)
        return [self.entidade(h) for h in handles]

    def buscar_handles(
        self,
        texto: str | None = None,
        camada: str | None = None,
        bloco: str | None = None,
        tipo: str | None = None,
        limite: int | None = 200,
        caixa: Caixa | CaixaT | None = None,
    ) -> tuple[list[str], int]:
        """Busca por texto (em TEXT/MTEXT/atributos, sem acento e sem caixa), camada, bloco e tipo.
        Camada e bloco aceitam curingas (* e ?); o texto também ("*#2,5*" = contém "#2,5"; sem curinga, contém). Devolve (handles, total)."""
        txt = normalizar(texto) if texto else None
        if caixa is not None:
            candidatos, _ = self.consultar(caixa, limite=None, precisa=False)
            candidatos.sort(key=lambda h: self._ordem[h])
        else:
            candidatos = list(self._entidades.keys())
        buscaveis = self._texto_buscavel() if txt else {}

        def casa(valor: str, padrao: str) -> bool:
            v, p = normalizar(valor), normalizar(padrao)
            if any(ch in p for ch in "*?["):
                return fnmatch.fnmatchcase(v, p)
            return v == p

        if txt and ("*" in txt or "?" in txt):  # curinga no texto ("*#2,5*" é "contém #2,5"): sem isso dava 0 achados
            padrao = "*" + txt.strip("*") + "*" if txt.startswith("*") or txt.endswith("*") else txt
            casa_texto = lambda v: fnmatch.fnmatchcase(v, padrao.replace("[", "[[]"))  # noqa: E731
        else:
            casa_texto = lambda v: txt in v  # noqa: E731
        achados = []
        for h in candidatos:
            e = self._entidades[h]
            t = e.dxftype()
            if tipo and t != tipo.upper():
                continue
            if camada and not casa(e.dxf.get("layer", "0"), camada):
                continue
            if bloco and (t != "INSERT" or not casa(e.dxf.get("name", ""), bloco)):
                continue
            if txt and not casa_texto(buscaveis.get(h, "")):
                continue
            achados.append(h)
        total = len(achados)
        if limite is not None:
            achados = achados[: max(0, int(limite))]
        return achados, total

    def camadas(self) -> list[Camada]:
        contagem = Counter(e.dxf.get("layer", "0") for e in self._entidades.values())
        vistas = set()
        saida = []
        for layer in self.doc.layers:
            nome = layer.dxf.name
            vistas.add(nome.casefold())
            cor = layer.dxf.get("color", 7)
            saida.append(
                Camada(
                    nome=nome,
                    cor=abs(cor),
                    ligada=layer.is_on(),
                    congelada=layer.is_frozen(),
                    travada=layer.is_locked(),
                    quantidade=contagem.get(nome, 0),
                )
            )
        for nome, qtd in contagem.items():  # camada usada mas sem registro na tabela
            if nome.casefold() not in vistas:
                saida.append(Camada(nome=nome, quantidade=qtd))
        saida.sort(key=lambda c: c.nome.casefold())
        return saida

    def nomes_camadas(self) -> set[str]:
        return {layer.dxf.name.casefold() for layer in self.doc.layers}

    def blocos(self) -> list[DefinicaoBloco]:
        contagem = Counter(e.dxf.get("name", "") for e in self._entidades.values() if e.dxftype() == "INSERT")
        saida = []
        for blk in self.doc.blocks:
            nome = blk.name
            if nome.startswith("*") or blk.block_record.is_any_layout:
                continue
            if blk.block_record.is_xref:
                continue
            tags = [a.dxf.tag for a in blk.attdefs()]
            cb = self._calc.caixa_bloco(nome)
            saida.append(
                DefinicaoBloco(
                    nome=nome,
                    atributos=tags,
                    quantidade=contagem.get(nome, 0),
                    caixa=Caixa(x0=r(cb[0]), y0=r(cb[1]), x1=r(cb[2]), y1=r(cb[3])) if cb else None,
                )
            )
        saida.sort(key=lambda b: (-b.quantidade, b.nome.casefold()))
        return saida

    def bloco_existe(self, nome: str) -> str | None:
        """Nome exato do bloco (busca sem diferenciar maiúsculas) ou None."""
        if nome in self.doc.blocks:
            return self.doc.blocks.get(nome).name
        alvo = nome.casefold()
        for blk in self.doc.blocks:
            if blk.name.casefold() == alvo:
                return blk.name
        return None

    def pontos_notaveis(self, caixa: Caixa | CaixaT, limite: int = 300) -> list[dict]:
        """Pontos para 'grudar' (osnap): {ponto, tipo, handle}. Só os que caem dentro da caixa."""
        cx = _como_tupla(caixa)
        handles, _ = self.consultar(cx, limite=None)
        prioridade = {"insercao": 0, "extremidade": 1, "centro": 2, "meio": 3, "quadrante": 4}
        vistos: set[tuple[float, float, str]] = set()
        pontos: list[dict] = []

        def add(p: Any, tipo: str, h: str) -> None:
            x, y = float(p[0]), float(p[1])
            if not (cx[0] <= x <= cx[2] and cx[1] <= y <= cx[3]):
                return
            chave = (round(x, 4), round(y, 4), tipo)
            if chave in vistos:
                return
            vistos.add(chave)
            pontos.append({"ponto": [r(x, 4), r(y, 4)], "tipo": tipo, "handle": h})

        for h in handles:
            e = self._entidades[h]
            t = e.dxftype()
            g = geometria(e)
            try:
                if t == "LINE":
                    a, b = g["inicio"], g["fim"]
                    add(a, "extremidade", h)
                    add(b, "extremidade", h)
                    add(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "meio", h)
                elif t in ("LWPOLYLINE", "POLYLINE") and "pontos" in g:
                    pts = g["pontos"]
                    bul = g.get("bulges") or [0.0] * len(pts)
                    for p in pts:
                        add(p, "extremidade", h)
                    n = len(pts)
                    for i in range(n if g["fechada"] else n - 1):
                        a, b = pts[i], pts[(i + 1) % n]
                        if bul[i]:
                            seg = pontos_polilinha([a, b], [bul[i]], False, 2)
                            add(seg[1], "meio", h)
                        else:
                            add(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), "meio", h)
                elif t == "CIRCLE":
                    c, rr = g["centro"], g["raio"]
                    add(c, "centro", h)
                    for a in (0, 90, 180, 270):
                        add((c[0] + rr * math.cos(math.radians(a)), c[1] + rr * math.sin(math.radians(a))), "quadrante", h)
                elif t == "ARC":
                    c, rr, a0, a1 = g["centro"], g["raio"], g["angulo_inicial"], g["angulo_final"]
                    add(c, "centro", h)
                    ps = pontos_arco(c, rr, a0, a1)
                    add(ps[0], "extremidade", h)
                    add(ps[1], "extremidade", h)
                    span = (a1 - a0) % 360.0 or 360.0
                    am = math.radians(a0 + span / 2)
                    add((c[0] + rr * math.cos(am), c[1] + rr * math.sin(am)), "meio", h)
                    for p in ps[2:]:
                        add(p, "quadrante", h)
                elif t in ("INSERT", "TEXT", "MTEXT"):
                    add(g["ponto"], "insercao", h)
                elif t == "POINT":
                    add(g["ponto"], "insercao", h)
                elif t == "ELLIPSE":
                    add(g["centro"], "centro", h)
            except (KeyError, IndexError, TypeError):
                continue
        pontos.sort(key=lambda p: prioridade[p["tipo"]])
        return pontos[: max(0, int(limite))]

    _TIPO_SNAP = {"extremidade": "fim", "meio": "meio", "centro": "centro", "quadrante": "quadrante", "insercao": "insercao"}

    def snap(self, x: float, y: float, raio: float, limite: int = 20) -> list[dict]:
        """Pontos de encaixe a até `raio` de (x, y), do mais perto ao mais longe:
        {x, y, tipo: fim|meio|centro|quadrante|insercao|intersecao, handle}."""
        from cad_ia.ferramentas_cad import curvas as cv

        raio = float(raio)
        if not (raio > 0 and math.isfinite(raio)):
            raise ValueError("raio precisa ser maior que zero")
        cx = (x - raio, y - raio, x + raio, y + raio)
        achados: list[tuple[float, dict]] = []
        for p in self.pontos_notaveis(cx, limite=2000):
            d = math.hypot(p["ponto"][0] - x, p["ponto"][1] - y)
            if d <= raio:
                achados.append((d, {"x": p["ponto"][0], "y": p["ponto"][1], "tipo": self._TIPO_SNAP[p["tipo"]], "handle": p["handle"]}))
        # interseções entre trechos que passam pela caixa (só linhas, arcos, círculos, polilinhas)
        handles, _ = self.consultar(cx, tipos=["LINE", "ARC", "CIRCLE", "LWPOLYLINE"], limite=300)
        segs: list[tuple[float, float, float, float]] = []
        dono_seg: list[int] = []
        arcos: list[tuple[int, Any]] = []
        for k, h in enumerate(handles):
            e = self._entidades[h]
            try:
                prims, _f = cv.caminho_de_geometria(e.dxftype(), geometria(e))
            except (cv.ErroGeometria, KeyError, ValueError):
                continue
            for p in prims:
                if isinstance(p, cv.Seg):
                    (ax, ay), (bx, by) = p.p0, p.p1
                    if max(ax, bx) >= cx[0] and min(ax, bx) <= cx[2] and max(ay, by) >= cx[1] and min(ay, by) <= cx[3]:
                        segs.append((ax, ay, bx, by))
                        dono_seg.append(k)
                elif abs(math.hypot(p.c[0] - x, p.c[1] - y) - p.r) <= raio:
                    arcos.append((k, p))
        candidatos: list[tuple[float, float, int]] = []
        if len(segs) > LIMITE_SEGS_SNAP:  # fica com os trechos mais perto do cursor
            a = np.asarray(segs, dtype=float)
            P0, D = a[:, :2], a[:, 2:] - a[:, :2]
            with np.errstate(divide="ignore", invalid="ignore"):
                tt = np.clip((((x, y) - P0) * D).sum(1) / (D * D).sum(1), 0, 1)
            dist = np.hypot(P0[:, 0] + np.nan_to_num(tt) * D[:, 0] - x, P0[:, 1] + np.nan_to_num(tt) * D[:, 1] - y)
            ordem = np.argsort(dist)[:LIMITE_SEGS_SNAP].tolist()
            segs = [segs[n] for n in ordem]
            dono_seg = [dono_seg[n] for n in ordem]
        if len(segs) > 1:
            a = np.asarray(segs, dtype=float)
            dono = np.asarray(dono_seg)
            P0, D = a[:, :2], a[:, 2:] - a[:, :2]
            with np.errstate(divide="ignore", invalid="ignore"):
                cruz = D[:, None, 0] * D[None, :, 1] - D[:, None, 1] * D[None, :, 0]
                qp = P0[None, :, :] - P0[:, None, :]
                t = (qp[..., 0] * D[None, :, 1] - qp[..., 1] * D[None, :, 0]) / cruz
                u = (qp[..., 0] * D[:, None, 1] - qp[..., 1] * D[:, None, 0]) / cruz
                tol = 1e-9
                ok = (np.abs(cruz) > 1e-15) & (t >= -tol) & (t <= 1 + tol) & (u >= -tol) & (u <= 1 + tol)
                ok &= dono[:, None] != dono[None, :]
                ok &= np.triu(np.ones_like(ok, dtype=bool), 1)
            ii, jj = np.nonzero(ok)
            for i_, j_ in zip(ii.tolist(), jj.tolist()):
                tt = t[i_, j_]
                candidatos.append((P0[i_, 0] + tt * D[i_, 0], P0[i_, 1] + tt * D[i_, 1], int(dono[i_])))
        if arcos:
            arcos = sorted(arcos, key=lambda ka: abs(math.hypot(ka[1].c[0] - x, ka[1].c[1] - y) - ka[1].r))[:100]
            tol_a = max(raio * 1e-9, 1e-12)
            a = np.asarray(segs, dtype=float).reshape(-1, 4)
            dono = np.asarray(dono_seg)
            for ka, pa in arcos:
                if len(a):  # arco x segmentos, vetorizado: |P0 + tD - c|² = r²
                    P0, D = a[:, :2], a[:, 2:] - a[:, :2]
                    F = P0 - np.asarray(pa.c)
                    A = (D * D).sum(1)
                    B = 2 * (F * D).sum(1)
                    C = (F * F).sum(1) - pa.r * pa.r
                    disc = B * B - 4 * A * C
                    for sinal in (-1.0, 1.0):
                        with np.errstate(divide="ignore", invalid="ignore"):
                            t = (-B + sinal * np.sqrt(np.maximum(disc, 0))) / (2 * A)
                        ok = (disc >= 0) & (A > 0) & (t >= -1e-9) & (t <= 1 + 1e-9) & (dono != ka)
                        for n in np.nonzero(ok)[0].tolist():
                            q = (P0[n, 0] + t[n] * D[n, 0], P0[n, 1] + t[n] * D[n, 1])
                            if cv.contem(pa, q, tol_a):
                                candidatos.append((q[0], q[1], ka))
                for kb, pb in arcos:  # arco x arco
                    if kb > ka or (kb == ka):
                        continue
                    for q in cv.intersecoes([pa], [pb], tol_a):
                        candidatos.append((q[0], q[1], ka))
        vistos = set()
        for qx, qy, k in candidatos:
            d = math.hypot(qx - x, qy - y)
            chave = (round(qx, 6), round(qy, 6))
            if d <= raio and chave not in vistos:
                vistos.add(chave)
                achados.append((d, {"x": r(qx, 6), "y": r(qy, 6), "tipo": "intersecao", "handle": handles[k]}))
        prioridade = {"fim": 0, "intersecao": 1, "centro": 2, "insercao": 3, "meio": 4, "quadrante": 5}
        achados.sort(key=lambda t: (round(t[0] / raio, 6), prioridade[t[1]["tipo"]]))
        return [p for _d, p in achados[: max(1, int(limite))]]

    def altura_texto_tipica(self) -> float:
        """Mediana da altura dos textos do model space (padrão para textos novos)."""
        if getattr(self, "_altura_texto", None) is None:
            alturas = []
            for e in self._entidades.values():
                t = e.dxftype()
                if t == "TEXT":
                    alturas.append(float(e.dxf.get("height", 0) or 0))
                elif t == "MTEXT":
                    alturas.append(float(e.dxf.get("char_height", 0) or 0))
            alturas = sorted(a for a in alturas if a > 0)
            if alturas:
                self._altura_texto = alturas[len(alturas) // 2]
            else:
                ext = self.extensao()
                tam = max(ext.x1 - ext.x0, ext.y1 - ext.y0) if ext else 0.0
                self._altura_texto = round(tam / 200, 3) if tam > 0 else 2.5
        return self._altura_texto

    def extensao(self) -> Caixa | None:
        c = unir(self._caixas.values())
        if c is None:
            return None
        return Caixa(x0=r(c[0]), y0=r(c[1]), x1=r(c[2]), y1=r(c[3]))

    def unidades(self) -> str | None:
        return UNIDADES.get(int(self.doc.header.get("$INSUNITS", 0) or 0))


# ---------------------------------------------------------------- cache


_cache: "OrderedDict[tuple[str, int], Documento]" = OrderedDict()
_cache_trava = threading.Lock()
_carregando: dict[tuple[str, int], threading.Lock] = {}


def _max_cache() -> int:
    return max(1, int(os.environ.get("CAD_IA_CACHE_DOCUMENTOS", "3")))


def abrir_documento(projeto_id: str, versao: int | None = None) -> Documento:
    if versao is None:
        versao = obter_projeto(projeto_id).versao_atual
    chave = (projeto_id, int(versao))
    with _cache_trava:
        doc = _cache.get(chave)
        if doc is not None:
            _cache.move_to_end(chave)
            return doc
        trava = _carregando.setdefault(chave, threading.Lock())
    with trava:
        with _cache_trava:
            doc = _cache.get(chave)
            if doc is not None:
                return doc
        caminho = caminho_versao(projeto_id, versao)
        documento = Documento(ler_dxf(caminho), projeto_id, int(versao))
        registrar_documento(documento)
        with _cache_trava:
            _carregando.pop(chave, None)
        return documento


def registrar_documento(documento: Documento) -> None:
    """Põe um Documento já aberto no cache (ex.: a versão que acabou de ser gravada)."""
    if documento.projeto_id is None or documento.versao is None:
        return
    with _cache_trava:
        chave = (documento.projeto_id, documento.versao)
        _cache[chave] = documento
        _cache.move_to_end(chave)
        while len(_cache) > _max_cache():
            _cache.popitem(last=False)


def limpar_cache(projeto_id: str | None = None) -> None:
    with _cache_trava:
        if projeto_id is None:
            _cache.clear()
        else:
            for chave in [k for k in _cache if k[0] == projeto_id]:
                del _cache[chave]


invalidar = limpar_cache
