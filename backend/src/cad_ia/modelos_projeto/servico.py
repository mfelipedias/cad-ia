"""Cola dos modelos do projeto com o núcleo: abre o desenho, revalida, grava, cria propostas."""

from __future__ import annotations

from cad_ia import armazenamento as arm
from cad_ia.documento import abrir_documento
from cad_ia.documento.indice_servico import indice_de
from cad_ia.eletrica.catalogo import carregar_ajustes, carregar_catalogo
from cad_ia.modelos import Caixa
from cad_ia.modelos_projeto import biblioteca as B
from cad_ia.modelos_projeto import legenda as L
from cad_ia.modelos_projeto import programa as PG
from cad_ia.modelos_projeto import repositorio as R
from cad_ia.modelos_projeto import sugestao as S
from cad_ia.modelos_projeto.esquema import (
    TIPOS_PERCURSO,
    ArquivoModelos,
    Modelo,
    ModeloPercurso,
    ModeloSimbolo,
    tipos_simbolo,
)


class Ctx:
    def __init__(self, projeto_id: str, versao: int | None = None) -> None:
        self.projeto_id = projeto_id
        self.doc = abrir_documento(projeto_id, versao)  # 404 se não existe
        self.catalogo = carregar_catalogo()
        self.ajustes = carregar_ajustes(projeto_id)
        self.indice = indice_de(self.doc)
        self.arquivo = R.carregar(projeto_id)
        self._excl: set[str] | None = None
        self._prog: tuple[list[Modelo], dict] | None = None

    @property
    def excluir(self) -> set[str]:
        if self._excl is None:
            self._excl = L.localizar_legenda(self.doc, self.indice)["handles"]
        return self._excl

    def programa(self) -> tuple[list[Modelo], dict]:
        """Modelos do programa (biblioteca) como modelos deste desenho + info do fator de escala."""
        if self._prog is None:
            self._prog = PG.construir(self.doc, self.arquivo)
        return self._prog

    @property
    def fator(self) -> float:
        return self.programa()[1]["usado"]

    def revalidar(self, m: Modelo) -> Modelo:
        if m.origem_modelo == "programa":
            return m
        S.revalidar(self.doc, m, self.catalogo, self.excluir)
        return m

    def sugestoes(self) -> list[Modelo]:
        a = self.arquivo
        cobertos = {m.bloco.casefold() for m in a.simbolos}
        cob_p = {S.id_percurso_sugerido(m.camada) for m in a.percursos}
        sug: list[Modelo] = [
            *S.sugerir_simbolos(self.doc, self.catalogo, self.ajustes, self.excluir, cobertos),
            *S.sugerir_percursos(self.doc, self.indice, self.catalogo, cob_p, self.excluir),
        ]
        for m in sug:
            if isinstance(m, ModeloSimbolo):
                m.ocorrencias = len(S.ocorrencias_simbolo(self.doc, m, self.catalogo, self.excluir))
            self.revalidar(m)
        return [m for m in sug if m.id not in a.descartados]


def _marcar_ativos(a: ArquivoModelos, modelos: list[Modelo]) -> None:
    ids = {m.id for m in modelos}
    for m in modelos:
        m.ativo = a.ativos.get(m.tipo) == m.id
    for tipo in {m.tipo for m in modelos}:
        escolhido = a.ativos.get(tipo)
        if escolhido is None or (a.achar(escolhido) is None and escolhido not in ids):
            primeiro = next((m for m in modelos if m.tipo == tipo and m.origem != "sugerido"
                             and m.origem_modelo == "projeto"), None)
            if primeiro:
                primeiro.ativo = True


def estado(projeto_id: str, versao: int | None = None) -> dict:
    c = Ctx(projeto_id, versao)
    mods = [c.revalidar(m) for m in c.arquivo.todos()]
    prog, info = c.programa()
    _marcar_ativos(c.arquivo, mods + prog)
    return {
        "versao": c.doc.versao,
        "modelos": mods + prog,
        "fator_programa": info,
        "aviso_biblioteca": B.AVISO_NORMA,
        "sugestoes": c.sugestoes(),
        "tipos_simbolo": [{"id": k, "nome": v} for k, v in tipos_simbolo().items()],
        "tipos_percurso": [{"id": k, "nome": v} for k, v in TIPOS_PERCURSO.items()],
        "ativos": c.arquivo.ativos,
    }


def _validar_tipo(m: Modelo, tipo: str) -> None:
    validos = TIPOS_PERCURSO if isinstance(m, ModeloPercurso) else tipos_simbolo()
    if tipo not in validos:
        raise arm.ErroEntrada(f"tipo inválido: {tipo!r} (use {', '.join(validos)})")


def criar_de_selecao(projeto_id: str, handles: list[str], tipo: str | None, nome: str, descricao: str = "",
                     versao: int | None = None) -> Modelo:
    nome = (nome or "").strip()
    if not nome:
        raise arm.ErroEntrada("dê um nome ao modelo")
    c = Ctx(projeto_id, versao)
    try:
        m = S.definir_de_selecao(c.doc, handles, tipo, nome, descricao.strip(), c.catalogo, c.ajustes, arm.novo_id())
    except S.ErroSelecao as e:
        raise arm.ErroEntrada(str(e)) from None
    with arm.trava_projeto(projeto_id):
        a = R.carregar(projeto_id)
        lista = a.simbolos if isinstance(m, ModeloSimbolo) else a.percursos
        for i, velho in enumerate(lista):
            igual = (velho.bloco.casefold() == m.bloco.casefold() and velho.camada.casefold() == m.camada.casefold()) \
                if isinstance(m, ModeloSimbolo) else (velho.camada.casefold() == m.camada.casefold() and velho.tipo == m.tipo)
            if igual:
                m.id = velho.id
                lista[i] = m
                break
        else:
            lista.append(m)
        a.descartados = [d for d in a.descartados if d != m.id]
        R.salvar(projeto_id, a)
    c.arquivo = R.carregar(projeto_id)
    return c.revalidar(m)


def _persistir_sugestao(c: Ctx, mid: str) -> Modelo | None:
    s = next((m for m in c.sugestoes() if m.id == mid), None)
    if s is None:
        return None
    s.origem = "confirmado"
    with arm.trava_projeto(c.projeto_id):
        a = R.carregar(c.projeto_id)
        (a.simbolos if isinstance(s, ModeloSimbolo) else a.percursos).append(s)
        R.salvar(c.projeto_id, a)
    c.arquivo = R.carregar(c.projeto_id)
    return s


def confirmar(projeto_id: str, mid: str) -> Modelo:
    c = Ctx(projeto_id)
    m = c.arquivo.achar(mid)
    if m is None:
        m = _persistir_sugestao(c, mid)
        if m is None:
            raise arm.NaoEncontrado(f"modelo não encontrado: {mid}")
        return c.revalidar(m)
    if m.origem == "sugerido":
        with arm.trava_projeto(projeto_id):
            a = R.carregar(projeto_id)
            a.achar(mid).origem = "confirmado"
            R.salvar(projeto_id, a)
        m.origem = "confirmado"
    return c.revalidar(m)


CAMPOS_SIMBOLO = {"tipo", "nome", "descricao"}
CAMPOS_PERCURSO = {"tipo", "nome", "descricao", "largura", "variantes", "tampa", "cantos", "anotacao"}


def atualizar(projeto_id: str, mid: str, campos: dict) -> Modelo:
    c = Ctx(projeto_id)
    m = c.arquivo.achar(mid) or _persistir_sugestao(c, mid)
    if m is None:
        raise arm.NaoEncontrado(f"modelo não encontrado: {mid}")
    permitidos = CAMPOS_PERCURSO if isinstance(m, ModeloPercurso) else CAMPOS_SIMBOLO
    ruins = set(campos) - permitidos
    if ruins:
        raise arm.ErroEntrada(f"campos não editáveis neste modelo: {', '.join(sorted(ruins))}")
    if "tipo" in campos:
        _validar_tipo(m, campos["tipo"])
    if "nome" in campos and not str(campos["nome"]).strip():
        raise arm.ErroEntrada("o nome não pode ficar vazio")
    with arm.trava_projeto(projeto_id):
        a = R.carregar(projeto_id)
        alvo = a.achar(mid)
        dados = alvo.model_dump()
        dados.update(campos)
        try:
            novo = type(alvo).model_validate(dados)
        except ValueError as e:
            raise arm.ErroEntrada(f"valores inválidos: {e}") from None
        if isinstance(novo, ModeloPercurso) and (novo.largura < 0 or any(v <= 0 for v in novo.variantes.values())):
            raise arm.ErroEntrada("largura e variantes precisam ser positivas")
        novo.origem = "manual" if novo.origem == "manual" else "confirmado"
        lista = a.simbolos if isinstance(novo, ModeloSimbolo) else a.percursos
        lista[lista.index(alvo)] = novo
        R.salvar(projeto_id, a)
    return c.revalidar(novo)


def excluir(projeto_id: str, mid: str) -> None:
    c = Ctx(projeto_id)
    with arm.trava_projeto(projeto_id):
        a = R.carregar(projeto_id)
        m = a.achar(mid)
        if m is None:
            if any(s.id == mid for s in c.sugestoes()):  # descartar uma sugestão
                a.descartados.append(mid)
                R.salvar(projeto_id, a)
                return
            raise arm.NaoEncontrado(f"modelo não encontrado: {mid}")
        (a.simbolos if isinstance(m, ModeloSimbolo) else a.percursos).remove(m)
        a.ativos = {k: v for k, v in a.ativos.items() if v != mid}
        R.salvar(projeto_id, a)


def sugerir(projeto_id: str, restaurar_descartados: bool = False, versao: int | None = None) -> list[Modelo]:
    if restaurar_descartados:
        with arm.trava_projeto(projeto_id):
            a = R.carregar(projeto_id)
            a.descartados = []
            R.salvar(projeto_id, a)
    return Ctx(projeto_id, versao).sugestoes()


def definir_ativo(projeto_id: str, tipo: str, mid: str | None) -> dict:
    with arm.trava_projeto(projeto_id):
        a = R.carregar(projeto_id)
        if mid is None:
            a.ativos.pop(tipo, None)
        else:
            if B.eh_do_programa(mid):
                it = B.item(mid)
                if it is None or it["tipo"] != tipo:
                    raise arm.ErroEntrada("o modelo do programa precisa existir e ser do mesmo tipo")
            else:
                m = a.achar(mid)
                if m is None or m.tipo != tipo:
                    raise arm.ErroEntrada("o modelo ativo precisa existir e ser do mesmo tipo")
            a.ativos[tipo] = mid
        R.salvar(projeto_id, a)
    return a.ativos


def definir_fator(projeto_id: str, fator: float | None) -> float | None:
    """Ajuste por projeto do fator de escala dos modelos do programa (None volta à estimativa)."""
    if fator is not None and not (0 < fator < 1e6):
        raise arm.ErroEntrada("o fator de escala precisa ser um número positivo")
    with arm.trava_projeto(projeto_id):
        a = R.carregar(projeto_id)
        a.fator_programa = fator
        R.salvar(projeto_id, a)
    return fator


def ocorrencias_de(projeto_id: str, mid: str, versao: int | None = None) -> dict:
    c = Ctx(projeto_id, versao)
    m = c.arquivo.achar(mid) or next((s for s in c.programa()[0] if s.id == mid), None) \
        or next((s for s in c.sugestoes() if s.id == mid), None)
    if m is None:
        raise arm.NaoEncontrado(f"modelo não encontrado: {mid}")
    hs = S.ocorrencias(c.doc, m, c.catalogo, c.excluir)
    cx = [c.doc.caixa_de(h) for h in hs if c.doc.caixa_de(h)]
    caixa = [min(x[0] for x in cx), min(x[1] for x in cx), max(x[2] for x in cx), max(x[3] for x in cx)] if cx else None
    return {"modelo": mid, "total": len(hs), "handles": hs, "caixa": caixa}


def usaveis(c: Ctx) -> list[Modelo]:
    return [c.revalidar(m) for m in c.arquivo.todos()]


def achar_modelo(c: Ctx, ref: str, permitir_sugerido: bool = True) -> Modelo:
    """Por id, nome ou tipo (o ativo do tipo). Só os do projeto primeiro; depois as sugestões."""
    ref = str(ref).strip()
    todos = c.arquivo.todos() + c.programa()[0]
    _marcar_ativos(c.arquivo, todos)
    for teste in (lambda m: m.id == ref, lambda m: m.nome.casefold() == ref.casefold(),
                  lambda m: m.tipo == ref and m.ativo):
        achados = [m for m in todos if teste(m)]
        if achados:
            return c.revalidar(achados[0])
    if permitir_sugerido:
        for m in c.sugestoes():
            if m.id == ref or m.nome.casefold() == ref.casefold() or m.tipo == ref:
                m.avisos.append("modelo ainda não confirmado pelo usuário")
                return m
    do_tipo = [m.nome for m in c.programa()[0] if m.tipo == ref]
    if do_tipo:
        raise LookupError(f"o tipo {ref!r} não tem modelo ativo; modelos do programa disponíveis: {', '.join(do_tipo)} "
                          "(cite o nome ou escolha um como ativo)")
    nomes = ", ".join(m.nome for m in todos if m.origem_modelo == "projeto") or "nenhum modelo confirmado"
    raise LookupError(f"modelo {ref!r} não encontrado (modelos: {nomes})")


def conferir_legenda(projeto_id: str, versao: int | None = None) -> dict:
    c = Ctx(projeto_id, versao)
    return L.conferir(c.doc, usaveis(c), c.indice, c.catalogo, c.ajustes)


def operacoes_legenda(c: Ctx, ponto, ids: list[str] | None, incluir_sugeridos: bool, titulo: str, primeiro_novo: int = 0):
    mods = usaveis(c)
    _marcar_ativos(c.arquivo, mods + c.programa()[0])
    prog = [m for m in c.programa()[0] if (ids and m.id in ids) or (not ids and (m.ativo or m.ocorrencias))]
    mods += prog
    if incluir_sugeridos:
        mods += c.sugestoes()
    if ids:
        mods = [m for m in mods if m.id in ids]
    mods = [m for m in mods if m.situacao != "bloco_ausente"]
    if not mods:
        raise arm.ErroEntrada("não há modelos confirmados para montar a legenda: confirme ao menos um modelo")
    extra = {}
    for m in mods:
        it = B.item(m.biblioteca_id) if m.origem_modelo == "programa" and isinstance(m, ModeloSimbolo) else None
        if it:
            x0, y0, x1, y1 = it["caixa"]
            extra[m.bloco] = Caixa(x0=x0, y0=y0, x1=x1, y1=y1)
    try:
        ops, avisos = L.gerar(c.doc, mods, ponto, c.indice, primeiro_novo, titulo or "LEGENDA", extra)
    except ValueError as e:
        raise arm.ErroEntrada(str(e)) from None
    imp = PG.op_importar(c.doc, mods, c.fator)
    if imp is not None:
        ops = [imp, *ops]
    return ops, avisos
