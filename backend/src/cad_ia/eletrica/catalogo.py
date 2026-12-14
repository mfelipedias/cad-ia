"""Catálogo de símbolos elétricos e classificação dos blocos (INSERT) do desenho.

- Catálogo global: <DADOS>/eletrica/catalogo.json (criado como cópia de catalogo_padrao.json).
- Ajustes por projeto: <DADOS>/projetos/<id>/eletrica.json (AjustesProjeto).
- Os regex valem sobre o nome NORMALIZADO (texto.normalizar). A categoria de maior prioridade que
  casar vence; a confiança diz de onde veio a decisão.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from cad_ia import config
from cad_ia.eletrica.parametros import AjustesProjeto
from cad_ia.eletrica.texto import normalizar
from cad_ia.modelos import Entidade

CAMINHO_PADRAO = Path(__file__).with_name("catalogo_padrao.json")


class Categoria(BaseModel):
    id: str
    nome: str
    grupo: str  # tomada, interruptor, iluminacao, quadro, passagem, eletroduto, telecom, sinal, sensor, equipamento, fiacao
    tipo_carga: Literal["iluminacao", "tug", "tue"] | None = None
    potencia_va: float | None = None  # potência padrão quando o desenho não informa
    unidade_potencia: Literal["VA", "W"] = "VA"  # unidade suposta para valores sem unidade
    tensao_v: float | None = None  # tensão nominal típica do equipamento (ex.: chuveiro 220)
    prioridade: int = 0
    linear: bool = False  # categoria de linhas (eletroduto), não de blocos
    regex_bloco: list[str] = Field(default_factory=list)
    regex_camada: list[str] = Field(default_factory=list)
    regex_descricao: list[str] = Field(default_factory=list)  # refina TUE pela descrição do atributo
    tags_atributo: list[str] = Field(default_factory=list)


class Catalogo(BaseModel):
    versao: int = 1
    descricao: str = ""
    tags_circuito: list[str] = Field(default_factory=list)
    tags_potencia: list[str] = Field(default_factory=list)
    tags_fase: list[str] = Field(default_factory=list)
    tags_tensao: list[str] = Field(default_factory=list)
    tags_quadro: list[str] = Field(default_factory=list)
    tags_nome_quadro: list[str] = Field(default_factory=list)
    tags_descricao: list[str] = Field(default_factory=list)
    regex_camadas_ignoradas: list[str] = Field(default_factory=list)
    categorias: list[Categoria] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validar(self) -> "Catalogo":
        ids = [c.id for c in self.categorias]
        repetidos = {i for i in ids if ids.count(i) > 1}
        if repetidos:
            raise ValueError(f"categorias repetidas: {', '.join(sorted(repetidos))}")
        for c in self.categorias:
            for r in c.regex_bloco + c.regex_camada + c.regex_descricao:
                try:
                    re.compile(r)
                except re.error as e:
                    raise ValueError(f"regex inválido em '{c.id}': {r!r} ({e})") from e
        for r in self.regex_camadas_ignoradas:
            try:
                re.compile(r)
            except re.error as e:
                raise ValueError(f"regex inválido em regex_camadas_ignoradas: {r!r} ({e})") from e
        return self

    def categoria(self, cid: str | None) -> Categoria | None:
        return next((c for c in self.categorias if c.id == cid), None)


# ---------------------------------------------------------------- arquivos


def _dados() -> Path:
    """Diretório de dados lido a cada chamada (CAD_IA_DADOS tem prioridade, como no núcleo)."""
    valor = os.environ.get("CAD_IA_DADOS")
    return Path(valor) if valor else config.DADOS


def caminho_catalogo() -> Path:
    return _dados() / "eletrica" / "catalogo.json"


def caminho_ajustes(projeto_id: str) -> Path:
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", projeto_id or ""):
        raise ValueError(f"id de projeto inválido: {projeto_id!r}")
    return _dados() / "projetos" / projeto_id / "eletrica.json"


def _gravar_json(caminho: Path, dados: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=1)
        os.replace(tmp, caminho)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def catalogo_padrao() -> Catalogo:
    return Catalogo.model_validate_json(CAMINHO_PADRAO.read_text(encoding="utf-8"))


def carregar_catalogo() -> Catalogo:
    """Catálogo global; na primeira vez, copia o padrão para <DADOS>/eletrica/catalogo.json."""
    c = caminho_catalogo()
    if not c.exists():
        padrao = catalogo_padrao()
        _gravar_json(c, padrao.model_dump(mode="json"))
        return padrao
    return Catalogo.model_validate_json(c.read_text(encoding="utf-8"))


def salvar_catalogo(cat: Catalogo | dict) -> Catalogo:
    cat = cat if isinstance(cat, Catalogo) else Catalogo.model_validate(cat)
    _gravar_json(caminho_catalogo(), cat.model_dump(mode="json"))
    return cat


def carregar_ajustes(projeto_id: str) -> AjustesProjeto:
    c = caminho_ajustes(projeto_id)
    if not c.exists():
        return AjustesProjeto()
    return AjustesProjeto.model_validate_json(c.read_text(encoding="utf-8"))


def salvar_ajustes(projeto_id: str, ajustes: AjustesProjeto | dict) -> AjustesProjeto:
    a = ajustes if isinstance(ajustes, AjustesProjeto) else AjustesProjeto.model_validate(ajustes)
    a.params()  # valida os parâmetros antes de gravar
    _gravar_json(caminho_ajustes(projeto_id), a.model_dump(mode="json", exclude_none=True))
    return a


# ---------------------------------------------------------------- classificação


@lru_cache(maxsize=4096)
def _re(padrao: str) -> re.Pattern:
    return re.compile(padrao)


def _casa(padroes: list[str], texto: str) -> str | None:
    for p in padroes:
        if _re(p).search(texto):
            return p
    return None


def camada_ignorada(camada: str, catalogo: Catalogo) -> bool:
    return _casa(catalogo.regex_camadas_ignoradas, normalizar(camada)) is not None


@dataclass
class Classificacao:
    categoria: Categoria | None
    confianca: float
    motivo: str


def classificar_bloco(
    nome_bloco: str, camada: str, tags: list[str], catalogo: Catalogo, ajustes_blocos: dict[str, str | None] | None = None
) -> Classificacao:
    """Classifica um INSERT pelo nome do bloco, pela camada e pelas TAGs dos atributos."""
    ajustes_blocos = ajustes_blocos or {}
    if nome_bloco in ajustes_blocos:
        cid = ajustes_blocos[nome_bloco]
        if not cid:
            return Classificacao(None, 1.0, "marcado como não elétrico no projeto")
        cat = catalogo.categoria(cid)
        if cat:
            return Classificacao(cat, 1.0, "ajuste do projeto")
        return Classificacao(None, 0.0, f"ajuste do projeto aponta categoria inexistente '{cid}'")

    nb, nc = normalizar(nome_bloco), normalizar(camada)
    tags_n = {normalizar(t) for t in tags}
    candidatos: list[tuple[int, int, Categoria, str, float]] = []
    for cat in catalogo.categorias:
        if cat.linear:
            continue
        rb = _casa(cat.regex_bloco, nb)
        rc = _casa(cat.regex_camada, nc)
        if not rb and not rc:
            continue
        if rb and rc:
            conf, motivo = 0.95, f"nome do bloco ({rb}) e camada ({rc})"
        elif rb:
            conf, motivo = 0.85, f"nome do bloco ({rb})"
        else:
            conf, motivo = 0.5, f"só pela camada ({rc})"
        if tags_n & {normalizar(t) for t in cat.tags_atributo}:
            conf = min(0.99, conf + 0.04)
        candidatos.append((1 if rb else 0, cat.prioridade, cat, motivo, conf))
    if not candidatos:
        motivo = "bloco dinâmico/anônimo (nome efetivo não disponível)" if nome_bloco.startswith("*") else "nenhum padrão do catálogo"
        return Classificacao(None, 0.0, motivo)
    # nome do bloco pesa mais que camada; depois prioridade da categoria
    candidatos.sort(key=lambda c: (c[0], c[1]), reverse=True)
    _, _, cat, motivo, conf = candidatos[0]
    if len(candidatos) > 1 and candidatos[1][0] == candidatos[0][0]:
        outro = candidatos[1][2]
        if outro.grupo != cat.grupo:
            conf = max(0.3, conf - 0.1)
            motivo += f"; também casou com '{outro.id}'"
    return Classificacao(cat, round(conf, 2), motivo)


@dataclass
class ResultadoClassificacao:
    por_handle: dict[str, Classificacao] = field(default_factory=dict)
    classificados: list[dict] = field(default_factory=list)
    nao_classificados: list[dict] = field(default_factory=list)
    nao_eletricos: list[dict] = field(default_factory=list)  # marcados assim nos ajustes do projeto
    ignorados: int = 0  # INSERTs em camadas ignoradas (legenda, carimbo...) ou fora da região

    def resumo(self) -> dict:
        por_cat: dict[str, int] = {}
        for c in self.classificados:
            por_cat[c["categoria"]] = por_cat.get(c["categoria"], 0) + c["quantidade"]
        return {
            "por_categoria": por_cat,
            "blocos_classificados": len(self.classificados),
            "blocos_nao_classificados": len(self.nao_classificados),
            "insercoes_ignoradas": self.ignorados,
        }


def classificar(
    entidades: list[Entidade], catalogo: Catalogo, ajustes: AjustesProjeto | None = None, ignorar_camadas: bool = True
) -> ResultadoClassificacao:
    """Classifica todos os INSERTs. Agrupa por (bloco, categoria) para a interface."""
    ajustes = ajustes or AjustesProjeto()
    res = ResultadoClassificacao()
    grupos: dict[tuple[str, str | None], dict] = {}
    cache: dict[tuple[str, str, tuple[str, ...]], Classificacao] = {}
    for e in entidades:
        if e.tipo.upper() != "INSERT" or e.bloco is None:
            continue
        if ignorar_camadas and camada_ignorada(e.camada, catalogo):
            res.ignorados += 1
            continue
        tags = tuple(sorted(e.bloco.atributos.keys()))
        chave = (e.bloco.nome, e.camada, tags)
        cl = cache.get(chave)
        if cl is None:
            cl = cache[chave] = classificar_bloco(e.bloco.nome, e.camada, list(tags), catalogo, ajustes.blocos)
        res.por_handle[e.handle] = cl
        cid = cl.categoria.id if cl.categoria else None
        g = grupos.setdefault(
            (e.bloco.nome, cid),
            {"bloco": e.bloco.nome, "categoria": cid, "quantidade": 0, "camadas": set(), "confianca": 1.0,
             "motivo": cl.motivo, "handles": []},
        )
        g["quantidade"] += 1
        g["camadas"].add(e.camada)
        if cl.confianca < g["confianca"]:
            g["confianca"], g["motivo"] = cl.confianca, cl.motivo
        if len(g["handles"]) < 20:
            g["handles"].append(e.handle)
    for (bloco, cid), g in sorted(grupos.items(), key=lambda kv: (-kv[1]["quantidade"], kv[0][0])):
        g["camadas"] = sorted(g["camadas"])
        if cid is None:
            g.pop("categoria")
            g.pop("confianca")
            if ajustes.blocos.get(bloco, "?") in (None, ""):
                res.nao_eletricos.append(g)
            else:
                res.nao_classificados.append(g)
        else:
            cat = catalogo.categoria(cid)
            g["nome_categoria"] = cat.nome if cat else cid
            res.classificados.append(g)
    return res
