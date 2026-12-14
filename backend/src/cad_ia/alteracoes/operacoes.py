"""Aplicação de operações (adicionar, remover, modificar, transformar) sobre um desenho ezdxf.

O mesmo `Aplicador` serve para:
- simular (prévia): trabalha com cópias virtuais das entidades do Documento em cache, sem tocar
  no desenho compartilhado;
- aplicar de verdade: trabalha num ezdxf.Drawing privado (lido do arquivo da versão atual), que
  depois é gravado como versão nova.

Handles provisórios: cada entidade criada (OpAdicionar, ou cada cópia de OpTransformar com
copiar=True) recebe "novo-N", N = 1, 2, 3... na ordem das operações. Operações seguintes podem
usar esses handles (ex.: desenhar e depois mover).
"""

from __future__ import annotations

import math
from typing import Any, Iterable

from ezdxf.entities import DXFGraphic, factory
from ezdxf.enums import TextEntityAlignment
from ezdxf.lldxf.tagwriter import TagCollector
from ezdxf.math import Matrix44, Vec3

from cad_ia.armazenamento import ErroEntrada, NaoEncontrado
from cad_ia.documento import Documento
from cad_ia.documento.geometria import (
    CalculadoraCaixas,
    extrusao_invertida,
    extrusao_normal,
    geometria,
    serializar,
    unir,
)
from cad_ia.modelos import (
    Caixa,
    Entidade,
    ModificacaoPrevia,
    NovaEntidade,
    Operacao,
    OpAdicionar,
    OpImportarBiblioteca,
    OpModificar,
    OpRemover,
    OpScript,
    OpTransformar,
    Previa,
)


class ErroOperacao(ErroEntrada):
    """Operação inválida (handle inexistente, bloco inexistente, valor fora do formato...)."""


TIPOS_CRIAVEIS = ("LINE", "LWPOLYLINE", "CIRCLE", "ARC", "TEXT", "MTEXT", "INSERT", "POINT", "HATCH", "DIMENSION")

CHAVES_GEOMETRIA = {
    "LINE": {"inicio", "fim"},
    "LWPOLYLINE": {"pontos", "fechada", "bulges", "largura", "larguras"},
    "CIRCLE": {"centro", "raio"},
    "ARC": {"centro", "raio", "angulo_inicial", "angulo_final"},
    "ELLIPSE": {"centro", "eixo_maior", "razao", "param_inicial", "param_final"},
    "POINT": {"ponto"},
    "TEXT": {"ponto", "texto", "altura", "rotacao", "estilo", "alinhamento"},
    "MTEXT": {"ponto", "texto", "texto_bruto", "altura", "largura", "rotacao", "estilo"},
    "INSERT": {"ponto", "rotacao", "escala"},
    # só na criação:
    "HATCH": {"contornos", "padrao", "escala", "angulo", "solida"},
    "DIMENSION": {"tipo_cota", "p1", "p2", "posicao", "angulo", "centro", "raio", "estilo", "texto"},
}
CHAVES_EDITAVEIS = {t: c for t, c in CHAVES_GEOMETRIA.items() if t not in ("HATCH", "DIMENSION")}

CHAVES_MODIFICAR = {"camada", "cor", "geometria", "atributos", "texto", "tipo_linha", "escala_tipo_linha", "espessura"}


# ---------------------------------------------------------------- validação de valores


def _num(v: Any, nome: str, positivo: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ErroOperacao(f"'{nome}' precisa ser um número (recebi {v!r})") from None
    if not math.isfinite(x):
        raise ErroOperacao(f"'{nome}' precisa ser um número finito")
    if positivo and x <= 0:
        raise ErroOperacao(f"'{nome}' precisa ser maior que zero (recebi {x})")
    return x


def _pt(v: Any, nome: str) -> Vec3:
    if isinstance(v, dict) and "x" in v and "y" in v:
        v = [v["x"], v["y"]]
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        raise ErroOperacao(f"'{nome}' precisa ser um ponto [x, y] (recebi {v!r})")
    return Vec3(_num(v[0], f"{nome}[0]"), _num(v[1], f"{nome}[1]"), 0.0)


def _texto_mtext(texto: str) -> str:
    return str(texto).replace("\r\n", "\n").replace("\n", "\\P")


# ---------------------------------------------------------------- MTEXT: trocar o texto sem perder a formatação

_MT_COM_ARG = "fFHCcTQWAp"  # \f...; \H...; \C...; etc. (até o ';')
_MT_LIGA = "LlOoKk"  # sublinhado, sobrelinha, riscado


def _tokens_mtext(bruto: str) -> list[tuple[str, str]] | None:
    """MTEXT bruto -> [(trecho bruto, texto puro)]; puro "" = código de formatação. None se tiver
    algo que não sei mapear com segurança."""
    from ezdxf.tools.text import plain_mtext

    out: list[tuple[str, str]] = []
    i, n = 0, len(bruto)
    while i < n:
        c = bruto[i]
        if c == "\\":
            if i + 1 >= n:
                return None
            d = bruto[i + 1]
            if d == "P":
                out.append(("\\P", "\n"))
                i += 2
            elif d == "~":
                out.append(("\\~", " "))
                i += 2
            elif d in "\\{}":
                out.append((bruto[i : i + 2], d))
                i += 2
            elif d in _MT_LIGA:
                out.append((bruto[i : i + 2], ""))
                i += 2
            elif d in _MT_COM_ARG or d == "S":
                j = bruto.find(";", i + 2)
                if j < 0:
                    return None
                tok = bruto[i : j + 1]
                out.append((tok, plain_mtext(tok, split=False) if d == "S" else ""))
                i = j + 1
            else:
                return None
        elif c in "{}":
            out.append((c, ""))
            i += 1
        elif bruto.startswith("%%", i) and i + 2 < n:
            tok = bruto[i : i + 3]
            out.append((tok, plain_mtext(tok, split=False)))
            i += 3
        else:
            out.append((c, c))
            i += 1
    return out


def _escapar_mtext(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\P")


def mtext_com_formatacao(bruto: str, novo: str) -> str:
    """Novo texto PURO num MTEXT que tem formatação (\\f, \\H, \\C, {}, \\P...): calcula a diferença
    (difflib) entre o texto puro antigo e o novo e aplica só nos trechos de texto, mantendo os
    códigos. Se não der para mapear com segurança, mantém a formatação do 1º trecho. Texto novo
    que já traz códigos MTEXT, ou MTEXT sem formatação: como antes (só \\n -> \\P)."""
    import difflib
    import re

    from ezdxf.tools.text import plain_mtext

    novo = str(novo).replace("\r\n", "\n")
    simples = _texto_mtext(novo)
    if re.search(r"\\[A-Za-z~]", novo) or "{" in novo:
        return simples
    toks = _tokens_mtext(bruto or "")
    if not toks or not any(p == "" for _r, p in toks):
        return simples  # sem formatação
    antigo = "".join(p for _r, p in toks)

    def confere(resultado: str) -> bool:
        try:
            return plain_mtext(resultado, split=False) == novo
        except Exception:  # noqa: BLE001
            return False

    def reserva() -> str:
        prefixo = []
        for r, p in toks:
            if p:
                break
            prefixo.append(r)
        pre = "".join(prefixo)
        abertas = pre.count("{") - pre.count("}")
        r = pre + _escapar_mtext(novo) + "}" * max(abertas, 0)
        return r if confere(r) else simples

    if antigo != plain_mtext(bruto, split=False):
        return reserva()
    manter = [True] * len(antigo)
    antes: dict[int, list[str]] = {}  # inserir antes do caractere k (depois da formatação dele)
    depois: dict[int, list[str]] = {}  # inserir logo depois do caractere k (antes da formatação seguinte)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, antigo, novo, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for k in range(i1, i2):
            manter[k] = False
        pedaco = novo[j1:j2]
        if not pedaco:
            continue
        if tag == "replace" or i1 == 0:
            if i1 < len(antigo):
                antes.setdefault(i1, []).append(pedaco)
            else:
                depois.setdefault(len(antigo) - 1, []).append(pedaco)
        else:  # inserção: herda a formatação do caractere anterior
            depois.setdefault(i1 - 1, []).append(pedaco)
    saida: list[str] = []
    k = 0
    for r, p in toks:
        if not p:
            saida.append(r)
            continue
        ini, fim = k, k + len(p)
        k = fim
        saida += [_escapar_mtext(x) for x in antes.get(ini, [])]
        if any(x in antes for x in range(ini + 1, fim)) or any(x in depois for x in range(ini, fim - 1)):
            return reserva()  # inserção no meio de um símbolo (%%c, \\S1/2;)
        mant = manter[ini:fim]
        if all(mant):
            saida.append(r)
        elif any(mant):
            return reserva()
        saida += [_escapar_mtext(x) for x in depois.get(fim - 1, [])]
    if not antigo and novo:
        saida.append(_escapar_mtext(novo))
    resultado = "".join(saida)
    return resultado if confere(resultado) else reserva()


def _alinhamento(nome: Any) -> TextEntityAlignment:
    try:
        return TextEntityAlignment[str(nome).upper()]
    except KeyError:
        validos = ", ".join(a.name for a in TextEntityAlignment)
        raise ErroOperacao(f"alinhamento inválido: {nome!r}. Use um de: {validos}") from None


_PADROES: dict[type, frozenset] = {}


def _tags_padrao(e: DXFGraphic) -> frozenset:
    """Tags (código, valor) que só repetem o valor padrão do atributo DXF.

    Gravar e reler o DXF pelo ezdxf omite atributos com valor padrão que o arquivo original (ODA)
    trazia explícitos (largura 0 de polilinha, extrusão 0,0,1...); sem descartá-los, uma entidade
    intocada pareceria modificada ao comparar versões de arquivos diferentes."""
    tipo = type(e)
    s = _PADROES.get(tipo)
    if s is None:
        pares: set[tuple[int, str]] = set()
        classes = [tipo]
        if e.dxftype() == "INSERT":
            from ezdxf.entities import Attrib

            classes.append(Attrib)
        for cls in classes:
            for attr in getattr(cls.DXFATTRIBS, "_attribs", {}).values():
                d = attr.default
                if d is None:
                    continue
                if isinstance(d, (tuple, list, Vec3)):
                    for k, v in enumerate(tuple(d)):
                        pares.add((attr.code + 10 * k, str(float(v))))
                elif isinstance(d, (int, float)) and not isinstance(d, bool):
                    pares.update({(attr.code, str(d)), (attr.code, str(float(d)))})
                    if float(d).is_integer():
                        pares.add((attr.code, str(int(d))))
                else:
                    pares.add((attr.code, str(d)))
        s = _PADROES[tipo] = frozenset(pares)
    return s


def impressao(e: DXFGraphic, dxfversion: str) -> list:
    """Impressão digital (tags DXF) para comparar versões de uma entidade, inclusive entre arquivos."""
    tc = TagCollector(dxfversion=dxfversion)
    e.export_dxf(tc)
    padrao = _tags_padrao(e)
    # handle/dono/reatores mudam em cópias e entre arquivos; não são "desenho"
    return [
        par
        for par in ((t.code, str(t.value)) for t in tc.tags if t.code not in (5, 102, 330, 360))
        if par not in padrao
    ]


def matriz_espelho(p1: Vec3, p2: Vec3) -> Matrix44:
    """Reflexão pela reta que passa por p1 e p2."""
    d = p2 - p1
    if d.magnitude < 1e-12:
        raise ErroOperacao("os dois pontos do eixo de espelho não podem ser iguais")
    ang = math.atan2(d.y, d.x)
    return Matrix44.chain(
        Matrix44.translate(-p1.x, -p1.y, 0),
        Matrix44.z_rotate(-ang),
        Matrix44.scale(1, -1, 1),
        Matrix44.z_rotate(ang),
        Matrix44.translate(p1.x, p1.y, 0),
    )


def matriz_transformacao(
    centro: Vec3, dx: float, dy: float, rotacao: float, escala: float, espelho: Matrix44 | None = None
) -> Matrix44:
    """Escala e rotação em torno do centro, depois o espelho (se houver), depois dx/dy."""
    partes = [
        Matrix44.translate(-centro.x, -centro.y, 0),
        Matrix44.scale(escala, escala, escala),
        Matrix44.z_rotate(math.radians(rotacao)),
        Matrix44.translate(centro.x, centro.y, 0),
    ]
    if espelho is not None:
        partes.append(espelho)
    partes.append(Matrix44.translate(dx, dy, 0))
    return Matrix44.chain(*partes)


def _det2(m: Matrix44) -> float:
    a, b = m.get_row(0)[:2]
    c, d = m.get_row(1)[:2]
    return a * d - b * c


def _angulo_legivel(a: float) -> float:
    """Ângulo de texto normalizado para (-90, 90]: texto nunca fica de cabeça para baixo."""
    a = math.fmod(a, 360.0)
    if a < 0:
        a += 360.0
    if 90.0 < a + 1e-9 and a <= 270.0 + 1e-9 and not math.isclose(a, 90.0):
        a -= 180.0
    if a > 270.0:
        a -= 360.0
    return 0.0 if abs(a) < 1e-9 else a


def contar_novos(operacoes: Iterable[Operacao]) -> int:
    """Quantos handles 'novo-N' as operações criam (para numerar o próximo)."""
    n = 0
    for op in operacoes:
        if isinstance(op, OpAdicionar):
            n += 1
        elif isinstance(op, OpTransformar) and op.copiar:
            n += len(op.handles)
    return n


# ---------------------------------------------------------------- aplicador


class Aplicador:
    def __init__(self, base: Documento, doc=None) -> None:
        """base: Documento da versão sobre a qual se aplica (serializa o 'antes').
        doc: Drawing privado para aplicar de verdade; None = simulação (só cópias virtuais)."""
        self.base = base
        self.simulacao = doc is None
        self.doc = base.doc if doc is None else doc
        self.msp = self.doc.modelspace()
        self.estado: dict[str, DXFGraphic | None] = {}
        self.novos: dict[str, DXFGraphic | None] = {}
        self.contador = 0
        self.avisos: list[str] = []
        self._camadas = {layer.dxf.name.casefold(): layer.dxf.name for layer in self.doc.layers}
        self._camadas_novas: set[str] = set()
        self._calc = CalculadoraCaixas(self.doc)
        self.layout_novos: dict[str, str | None] = {}  # novo-N -> prancha (None = model space)
        self.tabelas: list[str] = []  # resumo das mudanças em tabelas/definições (scripts)
        self.blocos_importados: dict[str, str] = {}  # casefold -> nome (blocos trazidos da biblioteca)
        self.forcar_modificadas: set[str] = set()  # afetadas indiretamente (bloco redefinido...)

    # ------------------------------------------------------------ utilidades

    def _aviso(self, texto: str) -> None:
        if texto not in self.avisos:
            self.avisos.append(texto)

    def camada(self, nome: Any) -> str:
        nome = str(nome or "").strip()
        if not nome:
            raise ErroOperacao("informe a camada")
        if any(c in nome for c in '<>/\\":;?*|=`'):
            raise ErroOperacao(f"nome de camada inválido: {nome!r}")
        existente = self._camadas.get(nome.casefold())
        if existente:
            return existente
        if nome.casefold() not in self._camadas_novas:
            self._camadas_novas.add(nome.casefold())
            self._aviso(f"a camada '{nome}' não existia e será criada")
            if not self.simulacao:
                self.doc.layers.add(nome)
        return nome

    def _estilo(self, nome: Any) -> str:
        nome = str(nome)
        if nome in self.doc.styles:
            return self.doc.styles.get(nome).dxf.name
        validos = ", ".join(s.dxf.name for s in self.doc.styles)
        raise ErroOperacao(f"estilo de texto inexistente: {nome!r}. Estilos do desenho: {validos}")

    def _estilo_padrao(self) -> str:
        if "Standard" in self.doc.styles:
            return "Standard"
        for s in self.doc.styles:
            return s.dxf.name
        return "Standard"

    def resolver(self, handle: str) -> DXFGraphic:
        handle = str(handle).strip()
        if handle.startswith("novo-"):
            if handle not in self.novos:
                raise ErroOperacao(f"handle provisório inexistente: {handle}")
            e = self.novos[handle]
            if e is None:
                raise ErroOperacao(f"a entidade {handle} já foi apagada nesta proposta")
            return e
        if handle in self.estado:
            e = self.estado[handle]
            if e is None:
                raise ErroOperacao(f"a entidade {handle} já foi apagada nesta proposta")
            return e
        if not self.base.tem_qualquer(handle):
            raise ErroOperacao(f"entidade não encontrada: {handle}")
        if self.simulacao:
            original = self.base.entidade_dxf(handle)
            try:
                e = original.copy()
            except Exception:
                raise ErroOperacao(
                    f"a entidade {handle} ({original.dxftype()}) não pode ser alterada pelo CAD-IA"
                ) from None
            e.doc = self.doc  # só para consultar blocos/estilos; não entra no banco de entidades
        else:
            e = self.doc.entitydb.get(handle)
            if e is None or not e.is_alive:
                raise ErroOperacao(f"entidade não encontrada: {handle}")
        self.estado[handle] = e
        return e

    def layout_do_handle(self, handle: str) -> str | None:
        if handle.startswith("novo-"):
            return self.layout_novos.get(handle)
        try:
            return self.base.layout_de(handle)
        except NaoEncontrado:
            return None

    def _layout_destino(self, nome: str | None) -> str | None:
        try:
            return self.base.layout_existe(nome)
        except NaoEncontrado as e:
            raise ErroOperacao(str(e)) from None

    def _espaco(self, layout: str | None):
        return self.msp if layout is None else self.doc.layouts.get(layout)

    def _registrar_novo(self, e: DXFGraphic, layout: str | None = None, ja_no_desenho: bool = False) -> str:
        self.contador += 1
        h = f"novo-{self.contador}"
        if self.simulacao:
            e.doc = self.doc
        elif not ja_no_desenho:
            self._espaco(layout).add_entity(e)
        self.novos[h] = e
        self.layout_novos[h] = layout
        return h

    # ------------------------------------------------------------ operações

    def aplicar(self, op: Operacao) -> None:
        if isinstance(op, OpAdicionar):
            self.adicionar(op.entidade)
        elif isinstance(op, OpRemover):
            self.remover(op.handle)
        elif isinstance(op, OpModificar):
            self.modificar(op.handle, op.alteracoes)
        elif isinstance(op, OpTransformar):
            self.transformar(op)
        elif isinstance(op, OpImportarBiblioteca):
            self.importar_biblioteca(op)
        elif isinstance(op, OpScript):
            raise ErroOperacao("a operação 'script' precisa ser a ÚNICA operação da proposta")
        else:  # pragma: no cover
            raise ErroOperacao(f"operação desconhecida: {op!r}")

    def aplicar_todas(self, operacoes: Iterable[Operacao]) -> None:
        for i, op in enumerate(operacoes, 1):
            try:
                self.aplicar(op)
            except ErroOperacao as e:
                raise ErroOperacao(f"operação {i} ({op.op}): {e}") from None

    def adicionar(self, nova: NovaEntidade) -> str:
        layout = self._layout_destino(nova.layout)
        if (nova.tipo or "").upper() == "DIMENSION":
            e, ja = self._construir_cota(nova, layout)
            return self._registrar_novo(e, layout, ja_no_desenho=ja)
        e = self.construir(nova)
        return self._registrar_novo(e, layout)

    def importar_biblioteca(self, op: OpImportarBiblioteca) -> None:
        """Blocos/tipos de linha/camadas da biblioteca do programa. Só num desenho privado (ver `simular`)."""
        from cad_ia.modelos_projeto import biblioteca as B

        if self.simulacao:
            raise ErroOperacao("importar_biblioteca precisa de um desenho privado (use `simular`)")
        for n in op.notas:
            self._aviso(n)
        try:
            resumo, _ = B.importar_no_desenho(self.doc, op.itens, op.fator, op.camadas)
        except ValueError as e:
            raise ErroOperacao(str(e)) from None
        for r in resumo:
            if r.startswith("camada "):
                nome = r.split()[1]
                self._camadas[nome.casefold()] = nome
            self.tabelas.append(r)
        for mid in op.itens:
            it = B.item(mid)
            if it and it["classe"] == "simbolo":
                self.blocos_importados[it["bloco"].casefold()] = it["bloco"]

    def remover(self, handle: str) -> None:
        e = self.resolver(handle)
        if not self.simulacao:
            layout = e.get_layout() or self.msp
            layout.delete_entity(e)
        if handle.startswith("novo-"):
            self.novos[handle] = None
        else:
            self.estado[handle] = None

    def modificar(self, handle: str, alteracoes: dict[str, Any]) -> None:
        if not alteracoes:
            raise ErroOperacao("nenhuma alteração informada")
        desconhecidas = set(alteracoes) - CHAVES_MODIFICAR
        if desconhecidas:
            raise ErroOperacao(
                f"chaves não aceitas em 'alteracoes': {sorted(desconhecidas)}. Use: {sorted(CHAVES_MODIFICAR)}"
            )
        e = self.resolver(handle)
        t = e.dxftype()
        if "camada" in alteracoes:
            e.dxf.layer = self.camada(alteracoes["camada"])
        if "cor" in alteracoes:
            cor = alteracoes["cor"]
            if cor is None:
                cor = 256
            cor = int(_num(cor, "cor"))
            if not 0 <= cor <= 256:
                raise ErroOperacao("'cor' é um índice ACI de 0 a 256 (256 = ByLayer, 0 = ByBlock)")
            e.dxf.color = cor
        if "tipo_linha" in alteracoes:
            e.dxf.linetype = self._tipo_linha(alteracoes["tipo_linha"])
        if "escala_tipo_linha" in alteracoes:
            e.dxf.ltscale = _num(alteracoes["escala_tipo_linha"], "escala_tipo_linha", True)
        if "espessura" in alteracoes:
            esp = int(_num(alteracoes["espessura"], "espessura"))
            if not (-3 <= esp <= 211):
                raise ErroOperacao("'espessura' em centésimos de mm (0 a 211), -1 = da camada, -2 = do bloco, -3 = padrão")
            e.dxf.lineweight = esp
        if "geometria" in alteracoes:
            g = alteracoes["geometria"]
            if not isinstance(g, dict):
                raise ErroOperacao("'geometria' precisa ser um objeto com as chaves do tipo")
            self._escrever_geometria(e, g)
        if "texto" in alteracoes:
            texto = str(alteracoes["texto"])
            if t == "TEXT":
                e.dxf.text = texto
            elif t == "MTEXT":
                e.text = mtext_com_formatacao(e.text, texto)
            elif t == "DIMENSION":
                e.dxf.text = texto
            else:
                raise ErroOperacao(f"'texto' só vale para TEXT, MTEXT e DIMENSION (esta é {t}); em blocos use 'atributos'")
        if "atributos" in alteracoes:
            if t != "INSERT":
                raise ErroOperacao(f"'atributos' só vale para blocos (INSERT); esta entidade é {t}")
            valores = alteracoes["atributos"]
            if not isinstance(valores, dict):
                raise ErroOperacao("'atributos' precisa ser um objeto TAG -> valor")
            self._alterar_atributos(e, valores)

    def transformar(self, op: OpTransformar) -> list[str]:
        if not op.handles:
            raise ErroOperacao("informe ao menos um handle")
        escala = _num(op.escala, "escala", positivo=True)
        ents = [self.resolver(h) for h in op.handles]
        if op.centro is not None:
            centro = _pt(op.centro, "centro")
        else:
            caixa = unir(self._calc.caixa(e) for e in ents)
            if caixa is None:
                raise ErroOperacao("não consegui calcular o centro do conjunto; informe 'centro'")
            centro = Vec3((caixa[0] + caixa[2]) / 2, (caixa[1] + caixa[3]) / 2, 0)
        espelho = None
        if op.espelho is not None:
            espelho = matriz_espelho(_pt(op.espelho[0], "espelho[0]"), _pt(op.espelho[1], "espelho[1]"))
        m = matriz_transformacao(
            centro, _num(op.dx, "dx"), _num(op.dy, "dy"), _num(op.rotacao, "rotacao"), escala, espelho
        )
        criados = []
        for h, e in zip(op.handles, ents):
            alvo = e
            if op.copiar:
                try:
                    alvo = e.copy()
                except Exception:
                    raise ErroOperacao(f"a entidade {h} ({e.dxftype()}) não pode ser copiada") from None
                if self.simulacao:
                    alvo.doc = self.doc
            try:
                transformar_entidade(alvo, m, self._calc)
            except ErroOperacao:
                raise
            except Exception as ex:
                raise ErroOperacao(f"não consegui transformar {h} ({e.dxftype()}): {ex}") from None
            if op.copiar:
                criados.append(self._registrar_novo(alvo, self.layout_do_handle(h)))
            if getattr(alvo, "cad_ia_redesenhar", False):
                alvo.cad_ia_redesenhar = False
                if not self.simulacao and not _redesenhar_cota(alvo):
                    self._aviso(f"a cota {h} foi transformada mas não consegui refazer o desenho dela")
        return criados

    # ------------------------------------------------------------ construção

    def construir(self, nova: NovaEntidade) -> DXFGraphic:
        t = (nova.tipo or "").upper()
        if t not in TIPOS_CRIAVEIS:
            raise ErroOperacao(f"tipo não pode ser criado: {nova.tipo!r}. Tipos aceitos: {', '.join(TIPOS_CRIAVEIS)}")
        attribs: dict[str, Any] = {"layer": self.camada(nova.camada)}
        if nova.cor is not None:
            cor = int(_num(nova.cor, "cor"))
            if not 0 <= cor <= 256:
                raise ErroOperacao("'cor' é um índice ACI de 0 a 256")
            attribs["color"] = cor
        g = nova.geometria or {}
        desconhecidas = set(g) - CHAVES_GEOMETRIA[t]
        if desconhecidas:
            raise ErroOperacao(f"chaves de geometria não aceitas para {t}: {sorted(desconhecidas)}. Use: {sorted(CHAVES_GEOMETRIA[t])}")

        def req(chave: str) -> Any:
            if chave not in g:
                raise ErroOperacao(f"{t} precisa de geometria.{chave}")
            return g[chave]

        if t == "LINE":
            attribs.update(start=_pt(req("inicio"), "inicio"), end=_pt(req("fim"), "fim"))
            return factory.new("LINE", dxfattribs=attribs)
        if t == "LWPOLYLINE":
            e = factory.new("LWPOLYLINE", dxfattribs=attribs)
            self._escrever_lwpolyline(e, {"pontos": req("pontos"), "fechada": g.get("fechada", False), "bulges": g.get("bulges"), "largura": g.get("largura", 0.0), "larguras": g.get("larguras")})
            return e
        if t == "CIRCLE":
            attribs.update(center=_pt(req("centro"), "centro"), radius=_num(req("raio"), "raio", True))
            return factory.new("CIRCLE", dxfattribs=attribs)
        if t == "ARC":
            attribs.update(
                center=_pt(req("centro"), "centro"),
                radius=_num(req("raio"), "raio", True),
                start_angle=_num(req("angulo_inicial"), "angulo_inicial"),
                end_angle=_num(req("angulo_final"), "angulo_final"),
            )
            return factory.new("ARC", dxfattribs=attribs)
        if t == "POINT":
            attribs["location"] = _pt(req("ponto"), "ponto")
            return factory.new("POINT", dxfattribs=attribs)
        if t == "TEXT":
            texto = str(req("texto"))
            attribs.update(
                text=texto,
                height=_num(g.get("altura") or self.base.altura_texto_tipica(), "altura", True),
                rotation=_num(g.get("rotacao", 0.0), "rotacao"),
                style=self._estilo(g["estilo"]) if g.get("estilo") else self._estilo_padrao(),
            )
            e = factory.new("TEXT", dxfattribs=attribs)
            ponto = _pt(req("ponto"), "ponto")
            al = g.get("alinhamento")
            e.set_placement(ponto, align=_alinhamento(al) if al else TextEntityAlignment.LEFT)
            return e
        if t == "MTEXT":
            if "texto_bruto" in g:
                bruto = str(g["texto_bruto"])
            else:
                bruto = _texto_mtext(req("texto"))
            attribs.update(
                insert=_pt(req("ponto"), "ponto"),
                char_height=_num(g.get("altura") or self.base.altura_texto_tipica(), "altura", True),
                style=self._estilo(g["estilo"]) if g.get("estilo") else self._estilo_padrao(),
            )
            if g.get("largura"):
                attribs["width"] = _num(g["largura"], "largura", True)
            e = factory.new("MTEXT", dxfattribs=attribs)
            e.text = bruto
            if g.get("rotacao"):
                e.set_rotation(_num(g["rotacao"], "rotacao"))
            return e
        if t == "INSERT":
            if nova.bloco is None or not nova.bloco.nome:
                raise ErroOperacao("INSERT precisa de 'bloco' com o nome do bloco")
            nome = self.base.bloco_existe(nova.bloco.nome) or self.blocos_importados.get(nova.bloco.nome.casefold())
            if nome is None:
                raise ErroOperacao(f"bloco inexistente no desenho: {nova.bloco.nome!r} (use listar_blocos)")
            sx, sy, sz = (_num(v, "escala") for v in nova.bloco.escala)
            if 0 in (sx, sy, sz):
                raise ErroOperacao("a escala do bloco não pode ser zero")
            attribs.update(
                name=nome,
                insert=_pt(req("ponto"), "ponto"),
                xscale=sx,
                yscale=sy,
                zscale=sz,
                rotation=_num(nova.bloco.rotacao, "rotacao"),
            )
            if "rotacao" in g:
                attribs["rotation"] = _num(g["rotacao"], "rotacao")
            if "escala" in g:
                s = g["escala"]
                if isinstance(s, (list, tuple)):
                    attribs.update(xscale=_num(s[0], "escala"), yscale=_num(s[1] if len(s) > 1 else s[0], "escala"))
                else:
                    attribs.update(xscale=_num(s, "escala", True), yscale=_num(s, "escala", True), zscale=_num(s, "escala", True))
            e = factory.new("INSERT", dxfattribs=attribs)
            self._preencher_atributos(e, nova.bloco.atributos or {})
            return e
        if t == "HATCH":
            return self._construir_hachura(attribs, g)
        raise ErroOperacao(f"tipo não suportado: {t}")  # pragma: no cover

    def _tipo_linha(self, nome: Any) -> str:
        nome = str(nome or "").strip()
        if nome.casefold() in ("bylayer", "bycamada", "da camada"):
            return "ByLayer"
        if nome.casefold() == "byblock":
            return "ByBlock"
        for lt in self.doc.linetypes:
            if lt.dxf.name.casefold() == nome.casefold():
                return lt.dxf.name
        validos = ", ".join(lt.dxf.name for lt in self.doc.linetypes)
        raise ErroOperacao(f"tipo de linha inexistente: {nome!r}. Tipos do desenho: {validos}")

    def _construir_hachura(self, attribs: dict, g: dict) -> DXFGraphic:
        from ezdxf.tools import pattern as padroes

        contornos = g.get("contornos")
        if not contornos or not isinstance(contornos, list):
            raise ErroOperacao("HATCH precisa de geometria.contornos: lista de contornos fechados")
        padrao = str(g.get("padrao") or "SOLID").upper()
        solida = bool(g.get("solida", padrao == "SOLID")) or padrao == "SOLID"
        e = factory.new("HATCH", dxfattribs=attribs)
        cor = attribs.get("color", 256)
        if solida:
            e.set_solid_fill(color=cor)
        else:
            if padrao not in padroes.load():
                exemplos = "ANSI31, ANSI32, ANSI37, AR-CONC, AR-SAND, BRICK, CROSS, DOTS, GRASS, HEX, LINE, NET"
                raise ErroOperacao(f"padrão de hachura inexistente: {padrao!r}. Exemplos: SOLID, {exemplos}")
            e.set_pattern_fill(
                padrao,
                color=cor,
                angle=_num(g.get("angulo", 0.0), "angulo"),
                scale=_num(g.get("escala", 1.0), "escala", True),
            )
        e.dxf.color = cor
        for i, c in enumerate(contornos):
            if isinstance(c, dict):
                pts, bulges = c.get("pontos") or [], c.get("bulges")
            else:
                pts, bulges = c, None
            bulges = bulges or [0.0] * (len(pts) if isinstance(pts, list) else 0)
            if not isinstance(pts, list) or len(bulges) != len(pts):
                raise ErroOperacao(f"contorno {i + 1}: 'bulges' precisa ter um valor por ponto")
            # 2 pontos só fecham uma área se ao menos um trecho for arco (círculo = 2 bulges 1)
            curvo = any(abs(_num(b, "bulge")) > 1e-12 for b in bulges)
            if len(pts) < 3 and not (len(pts) == 2 and curvo):
                raise ErroOperacao(f"contorno {i + 1} da hachura precisa de ao menos 3 pontos (ou 2 com arco)")
            vs = []
            for k, (p, b) in enumerate(zip(pts, bulges)):
                v = _pt(p, f"contornos[{i}][{k}]")
                vs.append((v.x, v.y, _num(b, "bulge")))
            e.paths.add_polyline_path(vs, is_closed=True, flags=1 if i == 0 else 16)
        return e

    def _construir_cota(self, nova: NovaEntidade, layout: str | None) -> tuple[DXFGraphic, bool]:
        """Cota. Na simulação: entidade virtual só com os pontos (sem bloco). De verdade: criada
        e desenhada (bloco *D) pelo ezdxf com o estilo de cota do desenho."""
        g = dict(nova.geometria or {})
        desconhecidas = set(g) - CHAVES_GEOMETRIA["DIMENSION"]
        if desconhecidas:
            raise ErroOperacao(f"chaves de geometria não aceitas para DIMENSION: {sorted(desconhecidas)}")
        tipo = str(g.get("tipo_cota") or "linear").lower()
        if tipo not in ("linear", "alinhada", "raio", "diametro"):
            raise ErroOperacao("tipo_cota: use linear, alinhada, raio ou diametro")
        estilo = str(g.get("estilo") or "Standard")
        nomes = {d.dxf.name.casefold(): d.dxf.name for d in self.doc.dimstyles}
        if estilo.casefold() not in nomes:
            raise ErroOperacao(f"estilo de cota inexistente: {estilo!r}. Estilos: {', '.join(nomes.values())}")
        estilo = nomes[estilo.casefold()]
        attribs: dict[str, Any] = {"layer": self.camada(nova.camada)}
        if nova.cor is not None:
            attribs["color"] = int(_num(nova.cor, "cor"))
        texto = str(g.get("texto") or "<>")

        if tipo in ("linear", "alinhada"):
            for k in ("p1", "p2", "posicao"):
                if k not in g:
                    raise ErroOperacao(f"cota {tipo} precisa de geometria.{k}")
            p1, p2, pos = _pt(g["p1"], "p1"), _pt(g["p2"], "p2"), _pt(g["posicao"], "posicao")
            if (p2 - p1).magnitude < 1e-12:
                raise ErroOperacao("p1 e p2 da cota não podem ser iguais")
            if tipo == "linear":
                ang = _num(g.get("angulo", 0.0), "angulo")
                direcao = Vec3.from_deg_angle(ang)
            else:
                direcao = (p2 - p1).normalize()
                ang = direcao.angle_deg
            # ponto da linha de cota alinhado com p1 (projeção de p1 na reta que passa pela posição)
            base_pt = pos + direcao * (p1 - pos).dot(direcao)
            if self.simulacao:
                e = factory.new("DIMENSION", dxfattribs={
                    **attribs, "dimstyle": estilo, "defpoint": base_pt, "defpoint2": p1, "defpoint3": p2,
                    "angle": ang, "dimtype": 0 if tipo == "linear" else 1, "text": texto,
                    "text_midpoint": base_pt + direcao * (p2 - p1).dot(direcao) / 2,
                })
                return e, False
            esp = self._espaco(layout)
            if tipo == "linear":
                d = esp.add_linear_dim(base=pos, p1=p1, p2=p2, angle=ang, text=texto, dimstyle=estilo, dxfattribs=attribs)
            else:
                normal = Vec3(-direcao.y, direcao.x, 0)
                dist = (pos - p1).dot(normal)
                d = esp.add_aligned_dim(p1=p1, p2=p2, distance=dist, text=texto, dimstyle=estilo, dxfattribs=attribs)
            d.render()
            return d.dimension, True

        if "centro" not in g or "raio" not in g:
            raise ErroOperacao(f"cota de {tipo} precisa de geometria.centro e geometria.raio")
        c = _pt(g["centro"], "centro")
        raio = _num(g["raio"], "raio", True)
        ang = _num(g.get("angulo", 45.0), "angulo")
        ponto = c + Vec3.from_deg_angle(ang, raio)
        if self.simulacao:
            if tipo == "raio":
                da = {"defpoint": c, "defpoint4": ponto, "dimtype": 4}
            else:
                da = {"defpoint": c - Vec3.from_deg_angle(ang, raio), "defpoint4": ponto, "dimtype": 3}
            e = factory.new("DIMENSION", dxfattribs={**attribs, **da, "dimstyle": estilo, "text": texto,
                                                     "text_midpoint": ponto})
            return e, False
        esp = self._espaco(layout)
        if tipo == "raio":
            d = esp.add_radius_dim(center=c, radius=raio, angle=ang, text=texto, dimstyle=estilo, dxfattribs=attribs)
        else:
            d = esp.add_diameter_dim(center=c, radius=raio, angle=ang, text=texto, dimstyle=estilo, dxfattribs=attribs)
        d.render()
        return d.dimension, True

    def _attdefs(self, nome_bloco: str) -> list:
        blk = self.doc.blocks.get(nome_bloco)
        return list(blk.attdefs()) if blk is not None else []

    def _preencher_atributos(self, ins: DXFGraphic, valores: dict[str, str]) -> None:
        """Cria os ATTRIBs a partir das ATTDEFs do bloco (como o AutoCAD faz ao inserir)."""
        attdefs = self._attdefs(ins.dxf.name)
        tags = {a.dxf.tag.casefold(): a.dxf.tag for a in attdefs if a.dxf.hasattr("tag")}
        valores_norm = {}
        for k, v in valores.items():
            tag = tags.get(str(k).casefold())
            if tag is None:
                disp = ", ".join(tags.values()) or "nenhum"
                raise ErroOperacao(f"o bloco {ins.dxf.name} não tem o atributo {k!r} (atributos: {disp})")
            valores_norm[tag] = "" if v is None else str(v)
        m = ins.matrix44()
        for attdef in attdefs:
            self._criar_attrib(ins, attdef, valores_norm.get(attdef.dxf.tag), m)

    def _criar_attrib(self, ins: DXFGraphic, attdef, valor: str | None, m: Matrix44 | None = None) -> None:
        da = attdef.dxfattribs(drop={"prompt", "handle", "owner"})
        if "tag" not in da or "insert" not in da:
            return
        if valor is None:
            valor = da.get("text", "")
        da["text"] = valor
        a = factory.new("ATTRIB", dxfattribs=da)
        if attdef.has_embedded_mtext_entity:
            mt = attdef.virtual_mtext_entity()
            mt.text = valor
            a.embed_mtext(mt)
        a.transform(m or ins.matrix44())
        ins.attribs.append(a)
        if ins.seqend is None and not self.simulacao and ins.doc is not None and ins.is_bound:
            ins.new_seqend()
        if not self.simulacao and ins.is_bound:
            factory.bind(a, self.doc)
            a.dxf.owner = ins.dxf.handle

    def _alterar_atributos(self, ins: DXFGraphic, valores: dict[str, Any]) -> None:
        existentes = {a.dxf.tag.casefold(): a for a in ins.attribs}
        attdefs = {a.dxf.tag.casefold(): a for a in self._attdefs(ins.dxf.name) if a.dxf.hasattr("tag")}
        for k, v in valores.items():
            chave = str(k).casefold()
            valor = "" if v is None else str(v)
            if chave in existentes:
                existentes[chave].dxf.text = valor
                if existentes[chave].has_embedded_mtext_entity:
                    existentes[chave].embed_mtext(_mtext_virtual(existentes[chave], valor))
            elif chave in attdefs:
                self._criar_attrib(ins, attdefs[chave], valor)
            else:
                disp = sorted({a.dxf.tag for a in ins.attribs} | {a.dxf.tag for a in attdefs.values()})
                raise ErroOperacao(
                    f"o bloco {ins.dxf.name} não tem o atributo {k!r} (atributos: {', '.join(disp) or 'nenhum'})"
                )

    # ------------------------------------------------------------ geometria

    def _normalizar_extrusao(self, e: DXFGraphic) -> None:
        if not extrusao_normal(e):
            e.dxf.extrusion = (0, 0, 1)
            if e.dxf.hasattr("elevation"):
                e.dxf.elevation = 0.0

    def _texto_para_wcs(self, e: DXFGraphic) -> None:
        """TEXT com extrusão ≠ +Z: insert, align_point e rotação vão para WCS antes de trocar a
        extrusão (só zerar a extrusão levaria o texto de (5,2) para (-5,2))."""
        if extrusao_normal(e):
            return
        ocs = e.ocs()
        for nome in ("insert", "align_point"):
            if e.dxf.hasattr(nome):
                p = ocs.to_wcs(Vec3(e.dxf.get(nome)))
                e.dxf.set(nome, Vec3(p.x, p.y, 0))
        d = ocs.to_wcs(Vec3.from_deg_angle(float(e.dxf.get("rotation", 0.0))))
        e.dxf.rotation = Vec3(d.x, d.y, 0).angle_deg % 360.0
        e.dxf.extrusion = (0, 0, 1)

    def _escrever_lwpolyline(self, e: DXFGraphic, g: dict, larguras_antigas: list | None = None) -> None:
        """`larguras` (opcional): [[inicial, final]...] por vértice. Sem ela, as larguras por
        vértice atuais ficam se o número de vértices não mudou."""
        pts = g["pontos"]
        if not isinstance(pts, (list, tuple)) or len(pts) < 2:
            raise ErroOperacao("'pontos' precisa ter ao menos 2 pontos [x, y]")
        bulges = g.get("bulges") or [0.0] * len(pts)
        if len(bulges) != len(pts):
            raise ErroOperacao(f"'bulges' precisa ter um valor por ponto ({len(pts)}); recebi {len(bulges)}")
        larguras = g.get("larguras")
        if larguras is None and larguras_antigas is not None and len(larguras_antigas) == len(pts):
            larguras = larguras_antigas
        larguras = larguras or [(0.0, 0.0)] * len(pts)
        if not isinstance(larguras, (list, tuple)) or len(larguras) != len(pts):
            raise ErroOperacao(f"'larguras' precisa ter um par [inicial, final] por ponto ({len(pts)})")
        dados = []
        for i, (p, b, w) in enumerate(zip(pts, bulges, larguras)):
            v = _pt(p, f"pontos[{i}]")
            if not isinstance(w, (list, tuple)) or len(w) != 2:
                raise ErroOperacao(f"'larguras[{i}]' precisa ser [inicial, final]")
            s0, s1 = (max(0.0, _num(x, f"larguras[{i}]")) for x in w)
            dados.append((v.x, v.y, s0, s1, _num(b, f"bulges[{i}]")))
        self._normalizar_extrusao(e)
        e.set_points(dados, format="xyseb")
        e.closed = bool(g.get("fechada", False))
        largura = g.get("largura") or 0.0
        e.dxf.const_width = max(0.0, _num(largura, "largura"))

    def _escrever_geometria(self, e: DXFGraphic, parcial: dict) -> None:
        t = e.dxftype()
        permitidas = CHAVES_EDITAVEIS.get(t)
        if permitidas is None or t == "POLYLINE":
            raise ErroOperacao(
                f"não dá para editar a geometria de {t} ponto a ponto; use mover/girar (transformar) "
                "ou apague e desenhe de novo"
            )
        desconhecidas = set(parcial) - permitidas
        if desconhecidas:
            raise ErroOperacao(f"chaves de geometria não aceitas para {t}: {sorted(desconhecidas)}. Use: {sorted(permitidas)}")
        atual = geometria(e)
        g = {**atual, **parcial}
        if t == "LINE":
            e.dxf.start = _pt(g["inicio"], "inicio")
            e.dxf.end = _pt(g["fim"], "fim")
        elif t == "LWPOLYLINE":
            if "pontos" in parcial and "bulges" not in parcial and len(parcial["pontos"]) != len(atual["pontos"]):
                g["bulges"] = None
            antigas = [(s0, s1) for s0, s1 in e.get_points("se")]
            self._escrever_lwpolyline(e, g, antigas if any(s0 or s1 for s0, s1 in antigas) else None)
        elif t in ("CIRCLE", "ARC"):
            self._normalizar_extrusao(e)
            e.dxf.center = _pt(g["centro"], "centro")
            e.dxf.radius = _num(g["raio"], "raio", True)
            if t == "ARC":
                e.dxf.start_angle = _num(g["angulo_inicial"], "angulo_inicial")
                e.dxf.end_angle = _num(g["angulo_final"], "angulo_final")
        elif t == "ELLIPSE":
            if extrusao_invertida(e):  # g já está normalizado para +Z (geometria)
                e.dxf.extrusion = (0, 0, 1)
            e.dxf.center = _pt(g["centro"], "centro")
            e.dxf.major_axis = _pt(g["eixo_maior"], "eixo_maior")
            razao = _num(g["razao"], "razao", True)
            if razao > 1:
                raise ErroOperacao("'razao' da elipse vai de 0 a 1")
            e.dxf.ratio = razao
            e.dxf.start_param = _num(g["param_inicial"], "param_inicial")
            e.dxf.end_param = _num(g["param_final"], "param_final")
        elif t == "POINT":
            e.dxf.location = _pt(g["ponto"], "ponto")
        elif t == "TEXT":
            self._texto_para_wcs(e)
            if "texto" in parcial:
                e.dxf.text = str(parcial["texto"])
            if "altura" in parcial:
                e.dxf.height = _num(parcial["altura"], "altura", True)
            if "rotacao" in parcial:
                e.dxf.rotation = _num(parcial["rotacao"], "rotacao")
            if "estilo" in parcial:
                e.dxf.style = self._estilo(parcial["estilo"])
            ponto = _pt(g["ponto"], "ponto")
            if "alinhamento" in parcial:
                e.set_placement(ponto, align=_alinhamento(parcial["alinhamento"]))
            elif "ponto" in parcial:
                velho = _pt(atual["ponto"], "ponto")
                e.transform(Matrix44.translate(ponto.x - velho.x, ponto.y - velho.y, 0))
        elif t == "MTEXT":
            if "texto_bruto" in parcial:
                e.text = str(parcial["texto_bruto"])
            elif "texto" in parcial:
                e.text = mtext_com_formatacao(e.text, parcial["texto"])
            if "ponto" in parcial:
                e.dxf.insert = _pt(parcial["ponto"], "ponto")
            if "altura" in parcial:
                e.dxf.char_height = _num(parcial["altura"], "altura", True)
            if "largura" in parcial:
                e.dxf.width = max(0.0, _num(parcial["largura"], "largura"))
            if "rotacao" in parcial:
                e.set_rotation(_num(parcial["rotacao"], "rotacao"))
            if "estilo" in parcial:
                e.dxf.style = self._estilo(parcial["estilo"])
        elif t == "INSERT":
            p0 = _pt(atual["ponto"], "ponto")
            if "rotacao" in parcial:
                atual_rot = serializar(e).bloco.rotacao if e.dxftype() == "INSERT" else 0.0
                delta = _num(parcial["rotacao"], "rotacao") - atual_rot
                if delta:
                    e.transform(matriz_transformacao(p0, 0, 0, delta, 1.0))
            if "escala" in parcial:
                s = parcial["escala"]
                if isinstance(s, (list, tuple)):
                    if not s:
                        raise ErroOperacao("'escala' vazia")
                    vals = [_num(v, "escala") for v in s]
                    if 0 in vals:
                        raise ErroOperacao("a escala do bloco não pode ser zero")
                    sx0 = float(e.dxf.get("xscale", 1.0)) or 1.0
                    sy0 = float(e.dxf.get("yscale", 1.0)) or 1.0
                    fx = vals[0] / sx0
                    fy = (vals[1] if len(vals) > 1 else vals[0]) / sy0
                    if not (math.isclose(fx, 1.0) and math.isclose(fy, 1.0)):
                        # escala nos eixos do próprio bloco, em volta do ponto de inserção: o
                        # transform leva junto a posição e a altura dos atributos
                        rot = math.radians(float(e.dxf.get("rotation", 0.0)))
                        m = Matrix44.chain(
                            Matrix44.translate(-p0.x, -p0.y, 0),
                            Matrix44.z_rotate(-rot),
                            Matrix44.scale(fx, fy, 1.0),
                            Matrix44.z_rotate(rot),
                            Matrix44.translate(p0.x, p0.y, 0),
                        )
                        e.transform(m)
                    if len(vals) > 2:
                        e.dxf.zscale = vals[2]
                else:
                    nova = _num(s, "escala", True)
                    fator = nova / abs(float(e.dxf.get("xscale", 1.0)) or 1.0)
                    if not math.isclose(fator, 1.0):
                        e.transform(matriz_transformacao(p0, 0, 0, 0, fator))
            if "ponto" in parcial:
                p1 = _pt(parcial["ponto"], "ponto")
                e.transform(Matrix44.translate(p1.x - p0.x, p1.y - p0.y, 0))

    # ------------------------------------------------------------ resultado

    def caixa(self, e: DXFGraphic):
        return self._calc.caixa(e)

    def previa(self) -> Previa:
        adicionadas = [
            serializar(e, self.caixa(e), handle=h, layout=self.layout_novos.get(h))
            for h, e in self.novos.items()
            if e is not None
        ]
        removidas: list[Entidade] = []
        modificadas: list[ModificacaoPrevia] = []
        for h, e in self.estado.items():
            antes = self.base.entidade(h)
            if e is None:
                removidas.append(antes)
                continue
            depois = serializar(e, self.caixa(e), handle=h, layout=antes.layout)
            if h in self.forcar_modificadas or depois.model_dump() != antes.model_dump() or self._mudou_por_dentro(h, e):
                modificadas.append(ModificacaoPrevia(antes=antes, depois=depois))
        # só o model space: o que está nas pranchas tem coordenadas de papel
        caixas = [x.caixa for x in adicionadas + removidas if x.layout is None] + [
            c for m in modificadas if m.antes.layout is None for c in (m.antes.caixa, m.depois.caixa)
        ]
        uniao = unir((c.x0, c.y0, c.x1, c.y1) for c in caixas if c is not None)
        return Previa(
            adicionadas=adicionadas,
            removidas=removidas,
            modificadas=modificadas,
            caixa=Caixa(x0=uniao[0], y0=uniao[1], x1=uniao[2], y1=uniao[3]) if uniao else None,
            tabelas=list(self.tabelas),
        )

    def _mudou_por_dentro(self, h: str, e: DXFGraphic) -> bool:
        """Mudanças que a serialização não mostra (HATCH/DIMENSION movidos, tipo de linha...)."""
        try:
            return impressao(e, self.doc.dxfversion) != impressao(self.base.entidade_dxf(h), self.doc.dxfversion)
        except Exception:
            return True

    def mapa_handles(self) -> dict[str, str]:
        """novo-N -> handle real (só depois de aplicar de verdade)."""
        return {h: e.dxf.handle for h, e in self.novos.items() if e is not None and e.dxf.handle}


def _mtext_virtual(attrib, valor: str):
    mt = attrib.virtual_mtext_entity()
    mt.text = mtext_com_formatacao(mt.text, valor)
    return mt


# ---------------------------------------------------------------- transformação (com espelho legível)

_TEXTOS = ("TEXT", "ATTRIB", "MTEXT")


def _centro(c) -> Vec3:
    return Vec3((c[0] + c[2]) / 2, (c[1] + c[3]) / 2, 0)


def _espelhar_texto(e: DXFGraphic, m: Matrix44, calc: CalculadoraCaixas) -> None:
    """Texto sob reflexão, como o AutoCAD com MIRRTEXT=0: vai para o lugar espelhado mas continua
    legível (sem inverter nem ficar de cabeça para baixo)."""
    c0 = calc.caixa(e)
    t = e.dxftype()
    rot0 = e.get_rotation() if t == "MTEXT" else float(e.dxf.get("rotation", 0.0))
    fator = math.sqrt(abs(_det2(m)))
    direcao = m.transform_direction(Vec3.from_deg_angle(rot0))
    nova_rot = _angulo_legivel(direcao.angle_deg)
    if t == "MTEXT":
        e.dxf.char_height = float(e.dxf.get("char_height", 1.0)) * fator
        if e.dxf.get("width"):
            e.dxf.width = float(e.dxf.width) * fator
        e.dxf.insert = m.transform(Vec3(e.dxf.insert))
        e.set_rotation(nova_rot)
    else:
        e.dxf.height = float(e.dxf.get("height", 1.0)) * fator
        for nome in ("insert", "align_point"):
            if e.dxf.hasattr(nome):
                setattr(e.dxf, nome, m.transform(Vec3(e.dxf.get(nome))))
        e.dxf.rotation = nova_rot
        e.dxf.text_generation_flag = 0
    if c0 is not None:
        alvo = m.transform(_centro(c0))
        c1 = calc.caixa(e)
        if c1 is not None:
            d = alvo - _centro(c1)
            e.transform(Matrix44.translate(d.x, d.y, 0))


def _normalizar_espelhado(e: DXFGraphic) -> None:
    """Depois de uma reflexão o ezdxf inverte a extrusão (0,0,-1); regrava em WCS com +Z."""
    t = e.dxftype()
    if not extrusao_invertida(e):
        return
    g = geometria(e)
    if t in ("CIRCLE", "ARC"):
        e.dxf.extrusion = (0, 0, 1)
        e.dxf.center = Vec3(*g["centro"], 0)
        if t == "ARC":
            e.dxf.start_angle = g["angulo_inicial"]
            e.dxf.end_angle = g["angulo_final"]
    elif t == "LWPOLYLINE":
        larguras = [(s0, s1) for s0, s1 in e.get_points("se")]
        bulges = g.get("bulges") or [0.0] * len(g["pontos"])
        e.dxf.extrusion = (0, 0, 1)
        e.dxf.elevation = 0.0
        e.set_points(
            [(x, y, s0, s1, b) for (x, y), (s0, s1), b in zip(g["pontos"], larguras, bulges)], format="xyseb"
        )
    elif t == "ELLIPSE":
        # centro e eixo maior são WCS; com extrusão -Z o parâmetro corre no sentido horário
        e.dxf.extrusion = (0, 0, 1)
        e.dxf.start_param = g["param_inicial"]
        e.dxf.end_param = g["param_final"]


def _cota_para_wcs(e: DXFGraphic) -> None:
    """DIMENSION com extrusão invertida (depois de espelhar) -> pontos/ângulos OCS em WCS com +Z."""
    from ezdxf.math import OCS

    if not e.dxf.hasattr("extrusion") or extrusao_normal(e):
        return
    ocs = OCS(e.dxf.extrusion)
    for nome in ("text_midpoint", "defpoint5", "insert"):
        if e.dxf.hasattr(nome):
            p = ocs.to_wcs(Vec3(e.dxf.get(nome)))
            e.dxf.set(nome, Vec3(p.x, p.y, 0))
    for nome in ("text_rotation", "horizontal_direction", "angle"):
        if e.dxf.hasattr(nome):
            d = ocs.to_wcs(Vec3.from_deg_angle(float(e.dxf.get(nome))))
            e.dxf.set(nome, Vec3(d.x, d.y, 0).angle_deg % 360.0)
    e.dxf.extrusion = (0, 0, 1)


def _redesenhar_cota(e: DXFGraphic) -> bool:
    """Refaz o bloco *D da cota (medida e texto novos). False se não deu (virtual, sem estilo...)."""
    if e.dxftype() != "DIMENSION" or e.is_virtual or e.doc is None:
        return False
    try:
        e.render()
        return True
    except Exception:  # noqa: BLE001 - cota que o ezdxf não sabe desenhar: fica o bloco transformado
        return False


def transformar_entidade(e: DXFGraphic, m: Matrix44, calc: CalculadoraCaixas) -> None:
    """Aplica a matriz. Com reflexão: textos continuam legíveis e blocos ficam com escala X negativa."""
    espelha = _det2(m) < 0
    t = e.dxftype()
    if not espelha:
        e.transform(m)
        if t == "DIMENSION" and not math.isclose(abs(_det2(m)), 1.0, rel_tol=1e-9):
            e.cad_ia_redesenhar = True  # escalada: a medida mudou, o texto do bloco não
        return
    if t in ("TEXT", "MTEXT"):
        _espelhar_texto(e, m, calc)
        return
    if t == "DIMENSION":
        e.transform(m)
        _cota_para_wcs(e)
        e.cad_ia_redesenhar = True  # o bloco *D sai espelhado: refazer depois de entrar no desenho
        return
    if t == "INSERT":
        originais = [(a, a.copy()) for a in e.attribs]
        e.transform(m)
        if float(e.dxf.get("yscale", 1.0)) < 0:  # (rot, sx, -sy) == (rot+180, -sx, sy)
            e.dxf.yscale = -float(e.dxf.yscale)
            e.dxf.xscale = -float(e.dxf.get("xscale", 1.0))
            e.dxf.rotation = math.fmod(float(e.dxf.get("rotation", 0.0)) + 180.0, 360.0)
        for a, orig in originais:
            # volta o ATTRIB ao estado de antes e aplica a regra de texto legível; atributos que
            # não estavam gravados (rotação 0 lida do arquivo) voltam ao padrão
            antes = orig.dxfattribs(drop={"handle", "owner"})
            for nome in a.dxfattribs(drop={"handle", "owner"}):
                if nome not in antes:
                    a.dxf.discard(nome)
            for nome, valor in antes.items():
                a.dxf.set(nome, valor)
            if a.dxf.hasattr("extrusion"):
                a.dxf.extrusion = orig.dxf.get("extrusion", (0, 0, 1))
            _espelhar_texto(a, m, calc)
        return
    e.transform(m)
    _normalizar_espelhado(e)
