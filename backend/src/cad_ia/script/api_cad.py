"""API `cad` de alto nível do MODO PLANO (lado do servidor).

O modelo escreve um programa curto contra o objeto `cad`; o programa roda no sandbox
(`_executor_plano.py`, sem acesso ao desenho) e cada chamada `cad.*` chega aqui como uma linha JSON.
`ApiCad.atender` valida o nome e os argumentos e chama as MESMAS ferramentas do registro
(`ferramentas_cad/*`, `eletrica/ferramentas.py`, `geometria_alto_nivel.py`), que acrescentam
OPERAÇÕES NORMAIS ao rascunho (apagar, mover, modificar...): não há `OpScript`, a proposta é
auditável e combinável, e a prévia usa o caminho de sempre.

A tabela `FUNCOES` é a fonte única: a assinatura (que dá os nomes dos parâmetros posicionais) e a
linha de ajuda da cola que vai ao modelo (`cola()`) saem dela, então cola e código não divergem.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, Ferramenta

log = logging.getLogger("cad_ia.script.api_cad")

LIMITE_ITENS = 500


class ErroApi(ErroFerramenta):
    """Uso errado da API `cad` (mensagem em português para o modelo corrigir o programa)."""


# ---------------------------------------------------------------- tabela única


@dataclass(frozen=True)
class Funcao:
    assinatura: str  # "mover(s, dx=0, dy=0)"
    ajuda: str  # uma linha; vazio = interna (fora da cola)
    grupo: str = "edicao"

    @property
    def nome(self) -> str:
        return self.assinatura.split("(", 1)[0]

    @property
    def parametros(self) -> list[tuple[str, bool]]:
        """[(nome, é_kwargs)] na ordem da assinatura."""
        interno = self.assinatura[self.assinatura.index("(") + 1 : self.assinatura.rindex(")")]
        saida, nivel, atual = [], 0, ""
        for ch in interno + ",":
            if ch in "([{":
                nivel += 1
            elif ch in ")]}":
                nivel -= 1
            if ch == "," and nivel == 0:
                p = atual.strip()
                if p:
                    kw = p.startswith("**")
                    nome = re.split(r"[=:]", p.lstrip("*"))[0].strip().rstrip(".")
                    saida.append((nome, kw))
                atual = ""
            else:
                atual += ch
        return saida


FUNCOES: list[Funcao] = [
    # conjuntos (moram no servidor; o programa só vê nome, total e itens leves)
    Funcao("sel(nome)", "conjunto pronto: 'S1' (marcação), 'S1:TUG', 'G12', 'ANT'", "conjunto"),
    Funcao("dentro(m, modo=None)", "inteiro em 'M1' (modo='cruzando': e o que cruza)", "conjunto"),
    Funcao("grupo(id)", "grupo do índice (G12)", "extra"),
    Funcao("folha(id)", "folha/moldura (F2)", "extra"),
    Funcao("ref(nome)", "referência (muro, 'linha cinza'): índice ou mapa", "conjunto"),
    Funcao("zona(nome)", "zona do mapa ('vagas'): conjunto com .caixa; vale em de=/livre_de=", "conjunto"),
    Funcao("buscar(texto=None, camada=None, bloco=None, tipo=None, regiao=None)", "busca (* e ?); regiao=[x0,y0,x1,y1]", "conjunto"),
    Funcao("regiao(x0, y0, x1, y1, modo='janela')", "o que está na caixa", "extra"),
    Funcao("rotulo(texto)", "texto + contorno que o cerca ('GALPÃO'): p/ de=/livre_de=", "conjunto"),
    Funcao("circuito(n)", "blocos e fiação ('1-4-9 #2,5') do circuito n, no desenho todo", "conjunto"),
    Funcao("conjunto(itens)", "conjunto([i for i in s if cond])", "conjunto"),
    # edição
    Funcao("apagar(s)", "apaga"),
    Funcao("mover(s, dx=0, dy=0, de=None, para=None)", "por dx/dy ou até `para` ('pra cá' = cad.ponta('M2'))"),
    Funcao("copiar(s, dx=0, dy=0, vezes=1)", "copia"),
    Funcao("girar(s, angulo, centro=None)", "gira (graus); símbolos giram no próprio ponto"),
    Funcao("propriedades(s, camada=None, cor=None)", "troca camada/cor"),
    Funcao("atributos(s, **tags)", "muda atributos de blocos: CIRCUITO='5'"),
    Funcao("texto(s, novo)", "troca o texto"),
    Funcao("substituir_texto(s, de, para)", "troca um trecho nos textos"),
    Funcao("inserir_bloco(nome, ponto=None, rotacao=None, atributos=None, como=None, junto_a=None, lado=None, afastamento=None)", "insere símbolo. Sem `ponto`, junto_a='M1'|porta|conjunto cola na parede mais próxima como o vizinho (ou como=)"),
    Funcao("inserir(modelo, ponto=None, rotacao=None, atributos=None, junto_a=None)", "insere símbolo do MODELO do projeto (nome ou tipo), atributos no formato dele"),
    Funcao("percurso(modelo, pontos=None, de=None, para=None, largura=None, variante=None, texto=None)", "desenha eletroduto/eletrocalha do MODELO (de/para: símbolo ou ponto)"),
    Funcao("modelos()", "modelos do projeto", "extra"),
    Funcao("conferir_legenda()", "confere a legenda", "extra"),
    Funcao("gerar_legenda(ponto, titulo=None)", "cria a legenda no ponto ou no canto da marcação ('M1')", "extra"),
    Funcao("linha(p1, p2, camada, cor=None)", "desenha (devolve o novo)", "extra"),
    Funcao("polilinha(pontos, camada, fechada=False)", "desenha (devolve o novo)", "extra"),
    Funcao("escrever(ponto, texto, camada, altura=None, rotacao=None)", "escreve texto novo (devolve o novo)", "extra"),
    # geometria (a conta é do código)
    Funcao("aproximar(s, de, folga=0, modo='cada_um')", "encosta cada objeto em `de` (cad.ref('muro'), 'y=9', conjunto) com folga (modo='rigido': juntos)"),
    Funcao("passar(s, de, folga=0)", "lado oposto de `de`", "extra"),
    Funcao("alinhar(s, eixo, de=None, modo='centro', valor=None, distancia=None)", "eixo 'x'|'y'|'paralelo'; coordenada de `de`/`valor`/média"),
    Funcao("afastar(s, de=None, direcao=None, distancia=None, livre_de=None, folga=None)", "afasta SEM sobrepor, o mínimo p/ não tocar em livre_de (conjunto|camada|cor|'tudo'; padrão: símbolos, textos, linhas); direcao leste|oeste|norte|sul|cima|baixo|graus, ou longe de `de`"),
    Funcao("deslocar(s, distancia, angulo=None, direcao=None, de=None)", "direcao perpendicular|ao_longo|afastando|aproximando (com de=), ou angulo"),
    Funcao("distribuir(s, ao_longo_de=None, de=None, ate=None, espacamento=None)", "espaça por igual", "extra"),
    Funcao("distancia(a, b)", "distância mínima: dict (distancia, pontos)", "extra"),
    Funcao("grudar(ponto, raio=None)", "ponto notável mais perto: dict com `ponto`", "interna"),
    Funcao("centro(alvo)", "ponto [x, y] do centro de 'M1' (seta: origem) ou conjunto/item", "consulta"),
    Funcao("ponta(m=None)", "destino da seta 'M2': ponto [x, y]", "consulta"),
    Funcao("pontos_notaveis(x0, y0, x1, y1, limite=20)", "pontos notáveis na caixa", "interna"),
    Funcao("eletrica(nome, **dados)", "quadro_de_cargas", "consulta"),
    Funcao("perguntar(texto)", "encerra com uma pergunta", "interna"),
    Funcao("anotar(texto)", "fato p/ os próximos pedidos: cad.anotar('muro = camada X')", "controle"),
    # internas (usadas pelos operadores/iteração do objeto Conjunto; fora da cola)
    Funcao("_itens(s)", "", "interna"),
    Funcao("_combinar(s, uniao=None, intersecao=None, menos=None, tipos=None, camadas=None, bloco=None, texto=None, excluir_tipos=None, excluir_camadas=None, atributo=None, circuito=None, cor=None)", "", "interna"),
]
POR_NOME: dict[str, Funcao] = {f.nome: f for f in FUNCOES}


def nomes_para_sandbox() -> dict[str, list[str]]:
    """Funções que o objeto `cad` do sandbox cria (inclui as internas e `perguntar`)."""
    return {f.nome: [p for p, _ in f.parametros] for f in FUNCOES}


EXEMPLOS = """\
cad.inserir_bloco("TUG", junto_a="M1", atributos={"CIRCUITO": "3"})
cad.apagar(cad.sel("S1")); cad.mover(cad.sel("S2"), para=cad.ponta("M2"))  # círculo = essa; seta = a outra, pra cá
cad.afastar(cad.sel("S1"), de=cad.rotulo("VAGA"), livre_de=cad.buscar(camada="MURO*").cor("cinza"))"""


def cola() -> str:
    """Texto da API para o prompt do modelo (gerado da tabela)."""
    linhas = [
        "Conjuntos (s): len(s), s.resumo(), for i in s (itens: handle tipo camada cor bloco atributos texto ponto caixa; "
        "até 500), s | t, s & t, s - t, s.tipo('TEXT'), s.camada('ELE-*'), s.bloco('TUG'), s.texto('*2,5*') (textos e atributos), "
        "s.atributo('CIRCUITO', '6') (valor exato), s.circuito(4). Aceitam conjunto, item, handle ('1AB') ou lista. "
        "Pontos [x, y] nas unidades do desenho. print() = nota na resposta."
    ]
    extras = []
    for f in FUNCOES:
        if f.grupo == "interna":
            continue
        if f.grupo == "extra":
            extras.append(f"cad.{f.assinatura}")
            continue
        linhas.append(f"cad.{f.assinatura} - {f.ajuda}")
    linhas.append("Também: " + ", ".join(extras))
    linhas.append("Exemplos:\n" + EXEMPLOS)
    return "\n".join(linhas)


# ---------------------------------------------------------------- argumentos vindos do sandbox


@dataclass(frozen=True)
class _Conj:
    nome: str


@dataclass(frozen=True)
class _Item:
    handle: str


def _decodificar(v: Any) -> Any:
    if isinstance(v, dict):
        if set(v) == {"$c"}:
            return _Conj(str(v["$c"]))
        if set(v) == {"$i"}:
            return _Item(str(v["$i"]))
        return {k: _decodificar(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_decodificar(x) for x in v]
    return v


def _limpar(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _num(v: float) -> str:
    texto = f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:g}"
    return texto.replace(".", ",")


class ApiCad:
    """Atende as chamadas `cad.*` de UM programa do plano sobre o contexto (ctx) do pedido."""

    def __init__(self, ctx: Contexto, ferramentas: dict[str, Ferramenta]) -> None:
        self.ctx = ctx
        self.ferramentas = ferramentas
        self.partes: list[str] = []  # o que foi proposto, em português (monta a resposta final)
        self.alertas: list[str] = []  # alertas da checagem (todas as edições)
        self.eventos: list[dict] = []  # um por chamada cad.* (evento `ferramenta` da interface)
        self.edicoes = 0
        self.abandonado = False  # o plano desistiu deste programa (prazo): a thread presa não pode mais mexer no rascunho
        self.afetados: set[str] = set()  # handles existentes que as edições tocaram (conferência de intenção)
        self.deslocamentos: list[tuple[str, float, float]] = []  # (função, dx, dy) por passo de mover/copiar/deslocar
        self._atual = ""

    # ---------------------------------------------------------------- despacho

    def atender(self, msg: dict) -> dict:
        nome = str(msg.get("m") or "")
        f = POR_NOME.get(nome)
        if f is None or nome == "perguntar":
            validas = ", ".join(x.nome for x in FUNCOES if x.grupo != "interna")
            return {"ok": False, "erro": f"cad.{nome} não existe; use: {validas}"}
        self._atual = nome
        argumentos = None
        try:
            args = _decodificar(msg.get("a") or [])
            kw = _decodificar(msg.get("k") or {})
            if not isinstance(args, list) or not isinstance(kw, dict):
                raise ErroApi("argumentos inválidos")
            argumentos = self._ligar(f, args, kw)
            resultado = getattr(self, f"_f_{nome}")(**argumentos)
        except ValidationError as e:
            from cad_ia.ia.execucao import _erros_validacao

            return self._falha(nome, argumentos, f"argumentos inválidos em cad.{nome}: {_erros_validacao(e)}")
        except ErroFerramenta as e:
            return self._falha(nome, argumentos, str(e))
        except Exception:  # noqa: BLE001 - bug do servidor: o detalhe fica só no log; o programa recebe algo genérico
            log.exception("falha interna em cad.%s", nome)
            return self._falha(nome, argumentos, f"falha interna em cad.{nome} (tente de outro jeito ou faça uma pergunta ao engenheiro)")
        if nome not in ("_itens", "_combinar") and not f.nome.startswith("_"):
            resumo = resultado.resumo() if isinstance(resultado, _ConjResp) else self._resumo_valor(resultado)
            self._evento(nome, argumentos, resumo, False)
        if isinstance(resultado, _ConjResp):
            return {"ok": True, "conj": resultado.dados}
        return {"ok": True, "v": resultado}

    def _falha(self, nome: str, argumentos: dict | None, erro: str) -> dict:
        if not nome.startswith("_"):
            self._evento(nome, argumentos, "erro: " + erro[:160], True)
        return {"ok": False, "erro": erro}

    def _ligar(self, f: Funcao, args: list, kw: dict) -> dict:
        params = f.parametros
        nomes = [p for p, k in params if not k]
        coletor = next((p for p, k in params if k), None)
        if len(args) > len(nomes):
            raise ErroApi(f"cad.{f.nome} recebe no máximo {len(nomes)} argumento(s) posicional(is): {', '.join(nomes)}")
        ligado: dict[str, Any] = dict(zip(nomes, args))
        extras: dict[str, Any] = {}
        for k, v in kw.items():
            if k in nomes:
                if k in ligado:
                    raise ErroApi(f"cad.{f.nome}: '{k}' foi dado duas vezes")
                ligado[k] = v
            elif coletor:
                extras[k] = v
            else:
                raise ErroApi(f"cad.{f.nome} não tem o parâmetro '{k}' (assinatura: {f.assinatura})")
        if coletor:
            ligado[coletor] = extras
        return ligado

    def _evento(self, nome: str, argumentos: dict | None, resumo: str, erro: bool) -> None:
        self.eventos.append({"nome": f"cad.{nome}", "argumentos": self._args_evento(argumentos), "resumo": resumo[:200], "erro": erro})

    @staticmethod
    def _args_evento(argumentos: dict | None) -> dict:
        saida = {}
        for k, v in (argumentos or {}).items():
            if isinstance(v, _Conj):
                v = v.nome
            elif isinstance(v, _Item):
                v = v.handle
            elif isinstance(v, list) and len(v) > 6:
                v = f"[{len(v)} itens]"
            saida[k] = v
        return saida

    @staticmethod
    def _resumo_valor(v: Any) -> str:
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return ", ".join(f"{k}: {str(x)[:40]}" for k, x in list(v.items())[:4])
        return str(v)[:120]

    # ---------------------------------------------------------------- ferramentas e conjuntos

    def _tool(self, nome: str, dados: dict) -> dict:
        f = self.ferramentas.get(nome)
        if f is None:
            raise ErroApi(f"a ferramenta {nome} não está disponível")
        if self.abandonado:
            raise ErroApi("o programa foi abandonado (prazo esgotado)")
        r = f.chamar(self.ctx, _limpar(dados))
        if f.edita:
            self.edicoes += 1
            self._registrar_afetados(dados)
            ck = r.get("checagem") if isinstance(r, dict) else None
            if isinstance(ck, dict) and isinstance(ck.get("alertas"), list):
                for a in ck["alertas"]:
                    if a not in self.alertas:
                        self.alertas.append(a)
        return r

    def _registrar_afetados(self, dados: dict) -> None:
        from cad_ia.ferramentas_cad.cad import _selecoes

        nome = dados.get("selecao")
        if isinstance(nome, str):
            self.afetados.update(h for h in (_selecoes(self.ctx).get(nome) or []) if not h.startswith("novo-"))

    def _doc(self):
        from cad_ia.ferramentas_cad.cad import _doc

        return _doc(self.ctx)

    def _alvo(self, v: Any, para: str = "", vazio_ok: bool = False) -> str:
        """Nome de conjunto para qualquer coisa que o programa passou como alvo (conjunto, item, lista, nome)."""
        from cad_ia.ferramentas_cad.cad import _conjunto, _novo_conjunto

        if isinstance(v, _Conj):
            nome = v.nome
        elif isinstance(v, (str, int)) and not isinstance(v, bool):
            nome = str(v).strip()
            if not nome:
                raise ErroApi(f"{para or 'alvo'}: nome vazio")
            try:
                _conjunto(self.ctx, nome)
            except ErroFerramenta:
                if self._handle_existe(nome):  # handle que o modelo viu no contexto (vizinhança, amostra)
                    return _novo_conjunto(self.ctx, [nome.upper()])
                raise
        elif isinstance(v, _Item):
            return _novo_conjunto(self.ctx, [v.handle])
        elif isinstance(v, list) and v:
            hs = []
            for x in v:
                if isinstance(x, _Item):
                    hs.append(x.handle)
                elif isinstance(x, (str, int)) and not isinstance(x, bool):
                    hs.append(str(x).strip().upper())
                else:
                    raise ErroApi(f"{para or 'alvo'}: esperava itens, recebi {type(x).__name__}")
            return _novo_conjunto(self.ctx, list(dict.fromkeys(hs)))
        elif isinstance(v, list):
            raise ErroApi(f"{para or 'alvo'}: a lista de itens está vazia (nada a fazer)")
        else:
            raise ErroApi(f"{para or 'alvo'}: esperava um conjunto (cad.sel('S1')...), recebi {type(v).__name__}")
        if not _conjunto(self.ctx, nome) and not vazio_ok:
            raise ErroApi(f"{nome} está vazio: confira os filtros (nada a fazer)")
        return nome

    def _handle_existe(self, h: str) -> bool:
        try:
            self._doc().entidade_dxf(h.upper())
            return True
        except Exception:  # noqa: BLE001
            return False

    def _ref(self, v: Any) -> str | None:
        """Referência de aproximar/alinhar: conjunto, item, camada, 'y=9' ou handle."""
        if v is None:
            return None
        if isinstance(v, _Item):
            return v.handle
        if isinstance(v, _Conj):
            return v.nome
        if isinstance(v, str):
            return v
        raise ErroApi(f"referência inválida ({type(v).__name__}); use cad.ref('muro'), um conjunto, 'y=9' ou uma camada")

    def _ponto(self, v: Any, para: str = "ponto") -> list[float]:
        if isinstance(v, (_Item, _Conj)):
            h = v.handle if isinstance(v, _Item) else None
            if h is None:
                from cad_ia.ferramentas_cad.cad import _conjunto

                hs = [x for x in _conjunto(self.ctx, v.nome) if not x.startswith("novo-")] or _conjunto(self.ctx, v.nome)
                if not hs:
                    raise ErroApi(f"{v.nome} está vazio")
                if len(hs) > 1:  # conjunto onde se espera um ponto: usa o centro dele (e avisa)
                    c = self._f_centro(v)
                    aviso = f"{para}: usei o centro de {v.nome} ({len(hs)} itens)"
                    if aviso not in self.alertas:
                        self.alertas.append(aviso)
                    return [float(c[0]), float(c[1])]
                h = hs[0]
            e = self._doc().entidade(h)
            g = e.geometria or {}
            p = g.get("ponto") or g.get("centro") or g.get("inicio")
            if p is None and e.caixa is not None:
                p = [(e.caixa.x0 + e.caixa.x1) / 2, (e.caixa.y0 + e.caixa.y1) / 2]
            if p is None:
                raise ErroApi(f"{para}: o item não tem um ponto")
            return [float(p[0]), float(p[1])]
        if isinstance(v, list) and len(v) >= 2 and all(isinstance(x, (int, float)) for x in v[:2]):
            return [float(v[0]), float(v[1])]
        raise ErroApi(f"{para} precisa ser [x, y] (ou um item)")

    def _resposta_conj(self, nome: str, total: int, r: dict | None = None, rotulo: str | None = None, caixa: list | None = None) -> "_ConjResp":
        base = rotulo or nome
        partes = []
        if r:
            for chave in ("por_bloco", "por_tipo"):
                if r.get(chave):
                    partes.append(", ".join(f"{k} {n}" for k, n in list(r[chave].items())[:4]))
                    break
            if r.get("por_camada"):
                partes.append("camadas " + ", ".join(f"{k} {n}" for k, n in list(r["por_camada"].items())[:3]))
        txt = f"{base}: {total} item(ns)" + (f" ({'; '.join(partes)})" if partes else "")
        dados = {"nome": nome, "total": total, "txt": txt}
        if caixa:
            dados["caixa"] = [round(float(v), 3) for v in caixa]
        return _ConjResp(dados)

    def _do_mapa(self, nome: Any):
        """Zona ou referência nomeada do mapa do projeto como conjunto (com `.caixa`); None se o mapa não a conhece."""
        from cad_ia.mapa_projeto import caixa_de, carregar_mapa, handles_de, resolver

        try:
            mapa = carregar_mapa(self.ctx.projeto_id)
        except Exception:  # noqa: BLE001
            mapa = None
        item = resolver(mapa, str(nome)) if mapa is not None else None
        if item is None:
            return None
        hs = handles_de(self._doc(), item)
        if not hs:
            raise ErroApi(f"«{item.nome}» (mapa do projeto) não tem entidades no desenho; use cad.regiao(...) com a caixa {caixa_de(item)}")
        from cad_ia.ferramentas_cad.cad import _novo_conjunto

        s = _novo_conjunto(self.ctx, hs)
        r = self._conj_existente(s)
        r.dados["txt"] = f"{item.nome} ({s}): {len(hs)} item(ns)"
        if caixa_de(item):
            r.dados["caixa"] = [round(float(v), 3) for v in caixa_de(item)]
        return r

    def _nomes_disponiveis(self) -> str:
        from cad_ia.mapa_projeto import carregar_mapa

        try:
            m = carregar_mapa(self.ctx.projeto_id)
        except Exception:  # noqa: BLE001
            m = None
        partes = []
        if m is not None:
            if m.zonas:
                partes.append("zonas do mapa: " + ", ".join(z.nome for z in m.zonas[:14]))
            if m.referencias:
                partes.append("referências do mapa: " + ", ".join(r.nome for r in m.referencias[:10]))
        return "; ".join(partes) or "o projeto não tem mapa"

    def _ids_indice(self) -> str:
        from cad_ia.ferramentas_cad.cad import _ids_validos, _indice

        try:
            ind = _indice(self.ctx)
            return f"do índice: {_ids_validos(ind)}"[:240] if ind is not None else ""
        except Exception:  # noqa: BLE001
            return ""

    def _f_zona(self, nome):
        """`cad.zona("vagas")`: o que está dentro da zona do mapa do projeto (conjunto com `.caixa`)."""
        r = self._do_mapa(nome)
        if r is None:
            raise ErroApi(f"zona «{nome}» não existe; {self._nomes_disponiveis()}")
        return r

    def _f_ref(self, nome):
        """`cad.ref("muro")`: referência do índice; se não houver, a referência nomeada do mapa ("linha cinza")."""
        try:
            return self._conj_existente(str(nome))
        except ErroFerramenta:
            r = self._do_mapa(nome)
            if r is None:
                raise ErroApi(f"referência «{nome}» não existe; {self._nomes_disponiveis()}; {self._ids_indice()}") from None
            return r

    def _conj_existente(self, nome: str) -> "_ConjResp":
        from cad_ia.documento.selecao import resumo_selecao
        from cad_ia.ferramentas_cad.cad import _conjunto

        hs = _conjunto(self.ctx, nome)
        r = None
        if hs:
            try:
                r = resumo_selecao(self._doc(), [h for h in hs if not h.startswith("novo-")], 4, com_caixa=False)
            except Exception:  # noqa: BLE001 - o resumo é enfeite
                r = None
        return self._resposta_conj(nome.strip().upper() if re.fullmatch(r"[sSgGfF]\d+", nome.strip()) else nome.strip(), len(hs), r)

    # ---------------------------------------------------------------- conjuntos

    def _f_sel(self, nome):
        return self._conj_existente(self._alvo(nome, "sel", vazio_ok=True))

    def _f_dentro(self, m, modo=None):
        r = self._tool("selecionar", {"marcacao": str(m), "modo": modo})
        return self._resposta_conj(r["selecao"], r["total"], r)

    def _f_buscar(self, texto=None, camada=None, bloco=None, tipo=None, regiao=None):
        if not any([texto, camada, bloco, tipo]) and regiao:  # só a caixa: tudo o que toca a região
            if not isinstance(regiao, list) or len(regiao) != 4:
                raise ErroApi("regiao precisa ser [x0, y0, x1, y1]")
            r = self._tool("consultar_regiao", {"x0": regiao[0], "y0": regiao[1], "x1": regiao[2], "y1": regiao[3], "limite": 1})
            return self._resposta_conj(r["conjunto"], r["total"], r)
        r = self._tool("buscar", {"texto": texto, "camada": camada, "bloco": bloco, "tipo": tipo, "regiao": regiao, "limite": 1})
        return self._resposta_conj(r["conjunto"], r["total"], r)

    def _f_regiao(self, x0, y0, x1, y1, modo="janela"):
        r = self._tool("selecionar", {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "modo": modo})
        return self._resposta_conj(r["selecao"], r["total"], r)

    def _f_rotulo(self, texto):
        """`cad.rotulo("GALPÃO")`: textos do desenho que casam + o menor contorno fechado que cerca cada um."""
        r = self._tool("achar_rotulo", {"texto": str(texto)})
        return self._resposta_conj(r["conjunto"], r["total"], r, r.get("rotulo"))

    def _f_circuito(self, n):
        """`cad.circuito(4)`: os blocos e textos de fiação do circuito 4 em TODO o desenho (refine com .texto/.bloco/.tipo)."""
        a = self._tool("buscar", {"tipo": "INSERT", "limite": 1})["conjunto"]
        b = self._tool("buscar", {"tipo": "TEXT", "limite": 1})["conjunto"]
        c = self._tool("combinar_selecao", {"base": a, "uniao": [b]})["conjunto"]
        return self._filtrar_circuito(c, str(n))

    def _f_conjunto(self, itens):
        return self._conj_existente(self._alvo(itens, "conjunto"))

    def _f__combinar(self, s, uniao=None, intersecao=None, menos=None, tipos=None, camadas=None, bloco=None, texto=None,
                     excluir_tipos=None, excluir_camadas=None, atributo=None, circuito=None, cor=None):
        r = self._tool("combinar_selecao", {
            "base": self._alvo(s, vazio_ok=True),
            "uniao": [self._alvo(x, vazio_ok=True) for x in uniao or []],
            "intersecao": [self._alvo(x, vazio_ok=True) for x in intersecao or []],
            "menos": [self._alvo(x, vazio_ok=True) for x in menos or []], "tipos": tipos, "camadas": camadas, "bloco": bloco, "texto": texto,
            "excluir_tipos": excluir_tipos, "excluir_camadas": excluir_camadas, "cor": cor,
        })
        if atributo:
            return self._filtrar_atributo(r["conjunto"], atributo)
        if circuito is not None:
            return self._filtrar_circuito(r["conjunto"], str(circuito))
        return self._resposta_conj(r["conjunto"], r["total"], r)

    def _filtrar_circuito(self, nome: str, numero: str) -> "_ConjResp":
        """`s.circuito(4)`: blocos cujo atributo de circuito é 4 e textos de fiação cujo 1º termo lista o circuito
        ("1-4-9 #2,5" passa pelos circuitos 1, 4 e 9). Sem regex do modelo (nada de padrão arbitrário no servidor)."""
        from cad_ia.documento.documento import normalizar
        from cad_ia.ferramentas_cad.cad import _indice, _selecoes

        alvo = normalizar(numero).strip()
        if not alvo:
            raise ErroApi("circuito(n): informe o número do circuito")
        tag = "CIRCUITO"
        try:
            ind = _indice(self.ctx)
            m = re.match(r"atributo (\S+)", (ind.eletrica.padrao_circuito or "") if ind is not None else "")
            tag = m.group(1) if m else tag
        except Exception:  # noqa: BLE001
            pass
        doc = self._doc()
        mantidos = []
        for h in _selecoes(self.ctx)[nome]:
            if h.startswith("novo-"):
                continue
            e = doc.entidade(h)
            if e.tipo == "INSERT" and e.bloco:
                atrs = {normalizar(str(k)): normalizar(str(v)).strip() for k, v in (e.bloco.atributos or {}).items()}
                if atrs.get(normalizar(tag)) == alvo:
                    mantidos.append(h)
            elif e.tipo in ("TEXT", "MTEXT"):
                m = re.match(r"\s*([0-9A-Za-z]{1,6}(?:-[0-9A-Za-z]{1,6}){0,15})(?=\s|$)", str((e.geometria or {}).get("texto") or ""))
                if m and alvo in [normalizar(x) for x in m.group(1).split("-")]:
                    mantidos.append(h)
        _selecoes(self.ctx)[nome] = mantidos
        return self._conj_existente(nome)

    def _filtrar_atributo(self, nome: str, atributo: Any) -> "_ConjResp":
        """Fica só com os blocos cujo atributo TAG tem o valor dado (igualdade sem acento/caixa; aceita * e ?)."""
        import fnmatch

        from cad_ia.documento.documento import normalizar
        from cad_ia.ferramentas_cad.cad import _selecoes

        if not (isinstance(atributo, (list, tuple)) and len(atributo) == 2):
            raise ErroApi("atributo(tag, valor): ex. s.atributo('CIRCUITO', '6')")
        tag, valor = normalizar(str(atributo[0])), normalizar(str(atributo[1]))
        doc = self._doc()
        mantidos = []
        for h in _selecoes(self.ctx)[nome]:
            if h.startswith("novo-"):
                continue
            e = doc.entidade(h)
            atrs = {normalizar(str(k)): normalizar(str(v)) for k, v in ((e.bloco.atributos or {}) if e.bloco else {}).items()}
            if tag in atrs and fnmatch.fnmatchcase(atrs[tag], valor):
                mantidos.append(h)
        _selecoes(self.ctx)[nome] = mantidos
        return self._conj_existente(nome)

    def _f__itens(self, s):
        from cad_ia.ferramentas_cad.cad import _conjunto

        hs = [h for h in _conjunto(self.ctx, self._alvo(s, vazio_ok=True)) if not h.startswith("novo-")]
        if len(hs) > LIMITE_ITENS:
            raise ErroApi(f"{len(hs)} itens: filtre antes ou use as operações em lote")
        doc = self._doc()
        itens = []
        for h in hs:
            e = doc.entidade(h)
            g = e.geometria or {}
            d: dict[str, Any] = {"handle": e.handle, "tipo": e.tipo, "camada": e.camada}
            try:
                from cad_ia.documento.selecao import cor_efetiva

                cor = cor_efetiva(doc, doc.entidade_dxf(h))
                if cor is not None:
                    d["cor"] = cor
            except Exception:  # noqa: BLE001 - a cor é um extra do item
                pass
            if e.bloco:
                d["bloco"] = e.bloco.nome
                d["atributos"] = dict(e.bloco.atributos or {})
            if g.get("texto") is not None:
                d["texto"] = str(g["texto"])
            p = g.get("ponto") or g.get("centro") or g.get("inicio")
            if p:
                d["ponto"] = [round(float(p[0]), 4), round(float(p[1]), 4)]
            if e.caixa is not None:
                d["caixa"] = [round(v, 4) for v in (e.caixa.x0, e.caixa.y0, e.caixa.x1, e.caixa.y1)]
            itens.append(d)
        return itens

    # ---------------------------------------------------------------- edições

    def _frase_alvo(self, r: dict) -> str:
        alvo = r.get("alvo") or {}
        total = alvo.get("total")
        if total is None:
            return "itens"
        blocos, tipos = alvo.get("por_bloco") or {}, alvo.get("por_tipo") or {}
        if len(blocos) == 1 and sum(blocos.values()) == total:
            return f"{total} {next(iter(blocos))}"
        if len(tipos) == 1:
            return f"{total} {next(iter(tipos))}"
        return f"{total} entidades"

    def _editar(self, tool: str, dados: dict, verbo: str) -> str:
        r = self._tool(tool, dados)
        frase = verbo.replace("{alvo}", self._frase_alvo(r))
        self.partes.append(frase)
        extra = r.get("levou_junto")
        return f"{frase}" + (f" ({extra})" if extra else "")

    def _f_apagar(self, s):
        return self._editar("apagar", {"selecao": self._alvo(s, "s")}, "apagar {alvo}")

    def _f_mover(self, s, dx=0, dy=0, de=None, para=None):
        if de is None and para is not None:  # "move essa pra cá": do ponto do próprio item (ou centro do conjunto) até `para`
            de = s if isinstance(s, (_Conj, _Item)) else self._ponto_de_conjunto(s)
        if (de is None) != (para is None):
            raise ErroApi("mover: informe 'de' e 'para' juntos (ou só 'para', que parte do ponto do item; ou use dx/dy)")
        dados: dict[str, Any] = {"selecao": self._alvo(s, "s")}
        if de is not None:
            p0, p1 = self._ponto(de, "de"), self._ponto(para, "para")
            dados.update(de=p0, para=p1)
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        else:
            dados.update(dx=dx, dy=dy)
        self.deslocamentos.append(("mover", float(dx), float(dy)) if de is None else ("mover_seta", float(dx), float(dy)))
        return self._editar("mover", dados, f"mover {{alvo}} (dx {_num(dx)}; dy {_num(dy)})")

    def _f_copiar(self, s, dx=0, dy=0, vezes=1):
        self.deslocamentos.append(("copiar", float(dx), float(dy)))
        return self._editar("copiar", {"selecao": self._alvo(s, "s"), "dx": dx, "dy": dy, "vezes": vezes},
                            f"copiar {{alvo}} (dx {_num(dx)}; dy {_num(dy)}; {vezes}x)")

    def _f_girar(self, s, angulo, centro=None):
        if centro is None:
            em_lugar = self._girar_no_lugar(s, angulo)
            if em_lugar is not None:
                return em_lugar
        return self._editar("girar", {"selecao": self._alvo(s, "s"), "angulo": angulo, "centro": centro and self._ponto(centro, "centro")},
                            f"girar {{alvo}} em {_num(angulo)}°")

    def _girar_no_lugar(self, s, angulo):
        """Sem `centro`, símbolos (INSERT) giram no PRÓPRIO ponto de inserção (cada um no seu lugar), como o
        engenheiro espera de "gira essa tomada"; o resto gira em torno do centro do conjunto (a regra da ferramenta)."""
        from cad_ia.ferramentas_cad.cad import _conjunto, _novo_conjunto

        nome = self._alvo(s, "s")
        hs = [h for h in _conjunto(self.ctx, nome) if not h.startswith("novo-")]
        if not hs or len(hs) > 300:
            return None
        doc = self._doc()
        ents = [doc.entidade(h) for h in hs]
        if any(e.tipo != "INSERT" or not (e.geometria or {}).get("ponto") for e in ents):
            return None
        for e in ents:
            self._tool("girar", {"selecao": _novo_conjunto(self.ctx, [e.handle]), "angulo": angulo,
                                 "centro": [float(e.geometria["ponto"][0]), float(e.geometria["ponto"][1])]})
        self.afetados.update(hs)
        frase = f"girar {self._frase_alvo({'alvo': {'total': len(hs), 'por_bloco': {ents[0].bloco.nome: len(hs)} if len({x.bloco.nome for x in ents if x.bloco}) == 1 else {}}})} em {_num(angulo)}° (cada um no próprio ponto)"
        self.partes.append(frase)
        return frase

    def _f_propriedades(self, s, camada=None, cor=None):
        quais = " e ".join(x for x in (camada and f"camada {camada}", cor is not None and f"cor {cor}") if x)
        return self._editar("alterar_propriedades", {"selecao": self._alvo(s, "s"), "camada": camada, "cor": cor}, f"passar {{alvo}} para {quais}")

    def _f_atributos(self, s, tags):
        if not tags:
            raise ErroApi("informe ao menos um atributo: cad.atributos(s, CIRCUITO='5')")
        valores = {str(k): str(v) for k, v in tags.items()}
        quais = ", ".join(f"{k}={v}" for k, v in valores.items())
        return self._editar("alterar_atributos", {"selecao": self._alvo(s, "s"), "atributos": valores}, f"alterar {quais} em {{alvo}}")

    def _textos(self, s) -> list:
        from cad_ia.ferramentas_cad.cad import _conjunto

        doc = self._doc()
        saida = []
        for h in _conjunto(self.ctx, self._alvo(s, "s")):
            if h.startswith("novo-"):
                continue
            e = doc.entidade(h)
            if e.tipo in ("TEXT", "MTEXT"):
                saida.append(e)
        if not saida:
            raise ErroApi("o conjunto não tem nenhum TEXT/MTEXT (filtre com .tipo('TEXT'))")
        return saida

    def _gravar_textos(self, ops: list, verbo: str) -> str:
        from cad_ia.ferramentas_cad.cad import _validar_e_acrescentar

        if not ops:
            raise ErroApi("nenhum texto mudou (o trecho procurado não aparece nos itens do conjunto)")
        if self.abandonado:
            raise ErroApi("o programa foi abandonado (prazo esgotado)")
        _validar_e_acrescentar(self.ctx, ops)
        self.edicoes += 1
        frase = verbo.replace("{n}", f"{len(ops)} texto(s)")
        self.partes.append(frase)
        return frase

    def _f_texto(self, s, novo):
        from cad_ia.modelos import OpModificar

        ops = [OpModificar(handle=e.handle, alteracoes={"texto": str(novo)}) for e in self._textos(s)]
        return self._gravar_textos(ops, f"trocar {{n}} por «{str(novo)[:40]}»")

    def _f_substituir_texto(self, s, de, para):
        from cad_ia.modelos import OpModificar

        de, para = str(de), str(para)
        if not de:
            raise ErroApi("'de' não pode ser vazio")
        ops = []
        for e in self._textos(s):
            g = e.geometria or {}
            if e.tipo == "MTEXT" and de in str(g.get("texto_bruto") or ""):
                ops.append(OpModificar(handle=e.handle, alteracoes={"texto_bruto": str(g["texto_bruto"]).replace(de, para)}))
            elif de in str(g.get("texto") or ""):
                ops.append(OpModificar(handle=e.handle, alteracoes={"texto": str(g["texto"]).replace(de, para)}))
        return self._gravar_textos(ops, f"em {{n}}, trocar «{de[:30]}» por «{para[:30]}»")

    def _ponto_de_conjunto(self, s) -> "_Conj":
        return _Conj(self._alvo(s, "s"))

    def _junto(self, v: Any):
        """`junto_a`: marcação 'M1', conjunto, item, handle, camada ou ponto [x, y] (o que a ferramenta de posição entende)."""
        if isinstance(v, _Conj):
            return v.nome
        if isinstance(v, _Item):
            return v.handle
        if isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return [float(v[0]), float(v[1])]
        if isinstance(v, list):
            return self._alvo(v, "junto_a")
        if isinstance(v, str) and v.strip():
            return v.strip()
        raise ErroApi("junto_a: use a marcação 'M1', um conjunto/item (a porta) ou um ponto [x, y]")

    def _f_inserir_bloco(self, nome, ponto=None, rotacao=None, atributos=None, como=None, junto_a=None, lado=None, afastamento=None):
        from cad_ia.ferramentas_cad.cad import _conjunto

        camada = escala = None
        atrib: dict[str, str] = {}
        onde = ""
        if junto_a is not None:
            from cad_ia.ferramentas_cad.posicionamento import calcular_posicao
            # com os dois, `junto_a` manda (a posição é calculada pela parede; `ponto` solto é o que a ferramenta evita)

            pos = calcular_posicao(self.ctx, nome, self._junto(junto_a), lado, afastamento, self._ref(como) if como is not None else None,
                                   perto_de=ponto)  # `ponto`, se veio junto, só diz onde o engenheiro apontou
            ponto, camada, escala = pos["ponto"], pos["camada"], pos["escala"]
            rotacao = pos["rotacao"] if rotacao is None else rotacao
            atrib = dict(pos["atributos"])
            nome = nome or pos["bloco"]
            como = None
            onde = f", a {pos['distancia_da_parede']} da parede" + (f", como {pos['vizinho']}" if pos.get("vizinho") else "")
        elif ponto is None:
            raise ErroApi("inserir_bloco precisa de `ponto` ou de `junto_a` (ex.: junto_a='M1')")
        if como is not None:
            h = como.handle if isinstance(como, _Item) else (_conjunto(self.ctx, self._alvo(como, "como")) or [None])[0]
            if h is None or h.startswith("novo-"):
                raise ErroApi("'como' precisa ser um símbolo existente no desenho")
            e = self._doc().entidade(h)
            if e.tipo != "INSERT" or not e.bloco:
                raise ErroApi("'como' precisa ser um símbolo (INSERT)")
            nome = nome or e.bloco.nome
            camada, rotacao_c = e.camada, e.bloco.rotacao
            escala = e.bloco.escala[0] if e.bloco.escala else None
            atrib = dict(e.bloco.atributos or {})
            rotacao = rotacao_c if rotacao is None else rotacao
        if not nome:
            raise ErroApi("informe o nome do bloco (ou como=<símbolo vizinho>)")
        atrib.update({str(k): str(v) for k, v in (atributos or {}).items()})
        p = self._ponto(ponto)
        dados = {"bloco": str(nome), "ponto": p, "camada": camada, "rotacao": rotacao, "escala": escala, "atributos": atrib}
        r = self._tool("inserir_bloco", dados)
        self._conferir_dentro_da_marcacao(p, "o símbolo novo")
        self.partes.append(f"inserir 1 {nome} em ({_num(p[0])}; {_num(p[1])})" + (" junto à parede" if onde else ""))
        return self._conj_novos(r, f"{nome} novo em ({_num(p[0])}; {_num(p[1])}; rot {_num(float(rotacao or 0))}){onde}" if onde else f"{nome} novo")

    def _modelo_de(self, ref: Any):
        """Modelo pelo nome, id ou tipo; "tomada" também acha o único tipo que começa por ela (`tomada_tug`)."""
        from cad_ia.modelos_projeto import servico as V

        c = V.Ctx(self.ctx.projeto_id, self.ctx.versao_base)
        try:
            return V.achar_modelo(c, str(ref))
        except LookupError as e:
            alvo = str(ref).strip().casefold().replace(" ", "_")
            todos = [m for m in V.estado(self.ctx.projeto_id, self.ctx.versao_base)["modelos"] if m.ativo and m.origem != "sugerido"]
            achados = [m for m in todos if alvo and (m.tipo.startswith(alvo) or m.tipo.endswith(alvo))]
            if len(achados) == 1:
                return achados[0]
            raise ErroApi(str(e)) from None

    def _f_inserir(self, modelo, ponto=None, rotacao=None, atributos=None, junto_a=None):
        m = self._modelo_de(modelo)
        dados: dict[str, Any] = {"modelo": m.id, "atributos": {str(k): str(v) for k, v in (atributos or {}).items()}, "rotacao": rotacao}
        if junto_a is not None:
            from cad_ia.ferramentas_cad.posicionamento import calcular_posicao

            bloco = getattr(m, "bloco", None)
            if not bloco:
                raise ErroApi(f"'{modelo}' não é um modelo de símbolo (para percurso use cad.percurso)")
            pos = calcular_posicao(self.ctx, bloco, self._junto(junto_a), None, None, None,
                                   perto_de=ponto)  # mesma regra de inserir_bloco: parede mais próxima, como o vizinho
            dados["ponto"] = pos["ponto"]
            if rotacao is None:
                dados["rotacao"] = pos["rotacao"]
        elif ponto is not None:
            dados["ponto"] = self._ponto(ponto)
        else:
            raise ErroApi("inserir precisa de `ponto` ou de `junto_a` (ex.: junto_a='M1')")
        r = self._tool("inserir_modelo", dados)
        p = dados["ponto"]
        nome = str(r.get("feito") or modelo).split(" (")[0]
        self.partes.append(f"inserir {nome} em ({_num(p[0])}; {_num(p[1])})")
        return self._conj_novos(r, f"{nome} em ({_num(p[0])}; {_num(p[1])})")

    def _f_percurso(self, modelo, pontos=None, de=None, para=None, largura=None, variante=None, texto=None):
        pts = [self._ponto(p, "pontos") for p in (pontos or [])]
        if de is not None:
            pts.insert(0, self._ponto(de, "de"))
        if para is not None:
            pts.append(self._ponto(para, "para"))
        if len(pts) < 2:
            raise ErroApi("percurso precisa de pelo menos 2 pontos (pontos=[...] ou de=/para=)")
        r = self._tool("desenhar_percurso", {"modelo": self._modelo_de(modelo).id, "pontos": pts, "largura": largura, "variante": variante, "texto": texto})
        nome = str(r.get("feito") or modelo).split(" com ")[0]
        self.partes.append(f"desenhar {nome} ({len(pts)} pontos)")
        return self._conj_novos(r, f"{nome} novo")

    def _f_modelos(self):
        r = self._tool("listar_modelos", {})
        return {"modelos": [{k: v for k, v in m.items() if k in ("nome", "tipo", "bloco", "camada", "atributos", "largura", "variantes")}
                            for m in r.get("modelos", [])],
                "sugestoes_pendentes": len(r.get("sugestoes_pendentes") or [])}

    def _f_conferir_legenda(self):
        r = self._tool("conferir_legenda", {})
        msgs = [str(m) for m in (r.get("mensagens") or [])]
        if not (r.get("legenda") or {}).get("existe", True):
            msgs.insert(0, "O desenho não tem legenda.")
        return " ".join(msgs) or "A legenda confere com os modelos e com o que o desenho usa."

    def _canto_da_marcacao(self, m: str) -> list[float]:
        """Canto superior esquerdo de uma marcação de área 'M1' ("a legenda aqui" começa nesse canto); seta: a origem; senão, o centro."""
        marcs = list(self.ctx.extras.get("marcacoes") or [])
        i = int(m.strip()[1:])
        if not 1 <= i <= len(marcs):
            raise ErroApi(f"marcação {m} não existe (há {len(marcs)})")
        mk = marcs[i - 1]
        tipo = mk.get("tipo") if isinstance(mk, dict) else getattr(mk, "tipo", None)
        pts = (mk.get("pontos") if isinstance(mk, dict) else getattr(mk, "pontos", None)) or []
        if tipo in ("retangulo", "nuvem", "livre") and pts:
            return [min(float(q[0]) for q in pts), max(float(q[1]) for q in pts)]
        return self._ponto(self._f_centro(m))

    def _f_gerar_legenda(self, ponto, titulo=None):
        if isinstance(ponto, str) and re.fullmatch(r"[mM]\d+", ponto.strip()):
            ponto = self._canto_da_marcacao(ponto)
        r = self._tool("gerar_legenda", {"ponto": self._ponto(ponto), "titulo": titulo})
        self.partes.append("gerar a legenda")
        return str(r.get("feito") or "legenda gerada")

    def _conferir_dentro_da_marcacao(self, p: list[float], o_que: str) -> None:
        """Criar algo "nesta parede/área" deve cair na área marcada (com folga de 25% do tamanho dela): se há
        marcações de área e o ponto não cai em nenhuma, é quase sempre coordenada errada (alerta grave: o
        orquestrador volta ao modelo uma vez e, se persistir, escala)."""
        areas = []
        for i, m in enumerate(self.ctx.extras.get("marcacoes") or [], 1):
            tipo = m.get("tipo") if isinstance(m, dict) else getattr(m, "tipo", None)
            pts = m.get("pontos") if isinstance(m, dict) else getattr(m, "pontos", None)
            if tipo not in ("retangulo", "nuvem", "livre", "circulo", "elipse") or not pts:
                continue
            xs, ys = [float(q[0]) for q in pts], [float(q[1]) for q in pts]
            if tipo == "circulo" and len(pts) >= 2:  # centro + ponto na borda
                r = ((xs[1] - xs[0]) ** 2 + (ys[1] - ys[0]) ** 2) ** 0.5
                xs, ys = [xs[0] - r, xs[0] + r], [ys[0] - r, ys[0] + r]
            margem = 0.25 * max(max(xs) - min(xs), max(ys) - min(ys))
            areas.append((i, min(xs) - margem, min(ys) - margem, max(xs) + margem, max(ys) + margem))
        if not areas or any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for _i, x0, y0, x1, y1 in areas):
            return
        alerta = f"{o_que} ficou fora da área marcada ({', '.join(f'M{i}' for i, *_ in areas)})"
        if alerta not in self.alertas:
            self.alertas.append(alerta)

    def _f_linha(self, p1, p2, camada, cor=None):
        r = self._tool("desenhar_linha", {"inicio": self._ponto(p1, "p1"), "fim": self._ponto(p2, "p2"), "camada": camada, "cor": cor})
        self.partes.append("desenhar 1 linha")
        return self._conj_novos(r, "linha nova")

    def _f_polilinha(self, pontos, camada, fechada=False):
        if not isinstance(pontos, list) or len(pontos) < 2:
            raise ErroApi("pontos: lista de [x, y] com pelo menos 2 pontos")
        r = self._tool("desenhar_polilinha", {"pontos": [self._ponto(p, "pontos") for p in pontos], "camada": camada, "fechada": fechada})
        self.partes.append("desenhar 1 polilinha")
        return self._conj_novos(r, "polilinha nova")

    def _f_escrever(self, ponto, texto, camada, altura=None, rotacao=None):
        r = self._tool("escrever_texto", {"ponto": self._ponto(ponto), "texto": str(texto), "camada": camada, "altura": altura, "rotacao": rotacao})
        self.partes.append(f"escrever o texto «{str(texto)[:30]}»")
        return self._conj_novos(r, "texto novo")

    def _conj_novos(self, r: dict, rotulo: str) -> "_ConjResp":
        """O que a criação gerou, como conjunto (handles provisórios `novo-N`): dá para aproximar/mover o recém-criado."""
        from cad_ia.ferramentas_cad.cad import _novo_conjunto

        novos = list(r.get("handles_novos") or [])
        if not novos:
            raise ErroApi("a criação não gerou entidade")
        return self._resposta_conj(_novo_conjunto(self.ctx, novos), len(novos), None, rotulo)

    # ---------------------------------------------------------------- geometria

    def _geo(self, tool: str, s, dados: dict, verbo: str) -> str:
        dados["selecao"] = self._alvo(s, "s")
        r = self._tool(tool, dados)
        frase = verbo.replace("{alvo}", self._frase_alvo(r))
        self.partes.append(frase)
        final = r.get("distancia_final")
        return frase + (f" (distância final {final})" if final is not None else "")

    def _f_passar(self, s, de, folga=0):
        return self._f_aproximar(s, de, folga, "cada_um", lado="oposto")

    def _f_aproximar(self, s, de, folga=0, modo="cada_um", lado="atual"):
        ref = self._ref(de)
        if not ref:
            raise ErroApi("aproximar precisa de 'de' (cad.ref('muro'), 'y=9', um conjunto)")
        return self._geo("aproximar", s, {"referencia": ref, "folga": folga, "lado": lado, "modo": modo},
                         f"aproximar {{alvo}} de {ref} (folga {_num(folga)})")

    def _f_alinhar(self, s, eixo, de=None, modo="centro", valor=None, distancia=None):
        return self._geo("alinhar", s, {"eixo": eixo, "referencia": self._ref(de), "modo": modo, "valor": valor, "distancia": distancia},
                         f"alinhar {{alvo}} ({eixo})")

    def _livre_de(self, v: Any):
        """`livre_de`: conjunto(s), camada, 'tudo' ou uma cor (8, 'cinza': as linhas dessa cor, no desenho todo)."""
        from cad_ia.documento.selecao import COR_NOMES, ErroSelecao, cores_aci, cor_efetiva
        from cad_ia.ferramentas_cad.cad import _novo_conjunto

        if v is None:
            return None
        if isinstance(v, list) and v and not any(isinstance(x, (_Conj, _Item)) for x in v):
            return [self._livre_de(x) if not isinstance(x, str) else x for x in v]
        if isinstance(v, list):
            return [self._alvo(x, "livre_de", vazio_ok=True) for x in v] if all(isinstance(x, _Conj) for x in v) else [self._alvo(v, "livre_de")]
        if isinstance(v, (_Conj, _Item)):
            return [self._alvo(v, "livre_de", vazio_ok=True)]
        eh_cor = isinstance(v, (int, float)) and not isinstance(v, bool)
        if isinstance(v, str) and (v.strip().isdigit() or v.strip().lower() in COR_NOMES):
            eh_cor = True
        if eh_cor:
            try:
                cores = cores_aci(v)
            except ErroSelecao as e:
                raise ErroApi(str(e)) from None
            doc = self._doc()
            hs = [h for h, e in doc._entidades.items() if e.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE") and cor_efetiva(doc, e) in cores]
            if not hs:
                raise ErroApi(f"livre_de: nenhuma linha da cor {v} no desenho")
            return [_novo_conjunto(self.ctx, hs)]
        if isinstance(v, str):
            return "tudo" if v.strip().lower() == "tudo" else [v.strip()]
        raise ErroApi("livre_de: use um conjunto, camada(s), uma cor (8, 'cinza') ou 'tudo'")

    def _f_afastar(self, s, de=None, direcao=None, distancia=None, livre_de=None, folga=None):
        dados = {"selecao": self._alvo(s, "s"), "de": self._ref(de), "direcao": direcao, "distancia": distancia,
                 "livre_de": self._livre_de(livre_de), "folga": folga}
        r = self._tool("afastar", dados)
        vetor = r.get("vetor")
        if vetor:
            self.deslocamentos.append(("afastar", float(vetor[0]), float(vetor[1])))
        frase = str(r.get("frase") or "afastar")
        self.partes.append(frase)
        return frase + (f" [limite: {r['limitou']}]" if r.get("limitou") else "")

    def _f_deslocar(self, s, distancia, angulo=None, direcao=None, de=None):
        if direcao is None and de is None and angulo is not None:
            import math

            self.deslocamentos.append(("deslocar", float(distancia) * math.cos(math.radians(angulo)), float(distancia) * math.sin(math.radians(angulo))))
        return self._geo("deslocar", s, {"distancia": distancia, "angulo": angulo, "direcao": direcao, "referencia": self._ref(de)},
                         f"deslocar {{alvo}} {_num(distancia)}")

    def _f_distribuir(self, s, ao_longo_de=None, de=None, ate=None, espacamento=None):
        return self._geo("distribuir", s, {"ao_longo_de": self._ref(ao_longo_de), "de": de and self._ponto(de, "de"),
                                          "ate": ate and self._ponto(ate, "ate"), "espacamento": espacamento},
                         "distribuir {alvo} em intervalos iguais")

    def _f_distancia(self, a, b):
        r = self._tool("medir_distancia", {"de": self._ref(a) if not isinstance(a, list) else a, "ate": self._ref(b) if not isinstance(b, list) else b})
        return {k: v for k, v in r.items() if k != "checagem"}

    def _f_centro(self, alvo):
        if isinstance(alvo, str) and re.fullmatch(r"[mM]\d+", alvo.strip()):
            marcs = list(self.ctx.extras.get("marcacoes") or [])
            i = int(alvo.strip()[1:])
            if not 1 <= i <= len(marcs):
                raise ErroApi(f"marcação {alvo} não existe (há {len(marcs)})")
            m = marcs[i - 1]
            pts = m.get("pontos") if isinstance(m, dict) else getattr(m, "pontos", None)
            if not pts:
                raise ErroApi(f"a marcação {alvo} não tem pontos")
            xs, ys = [float(q[0]) for q in pts], [float(q[1]) for q in pts]
            tipo = m.get("tipo") if isinstance(m, dict) else getattr(m, "tipo", None)
            if tipo in ("circulo", "seta") and len(pts) >= 2:
                return [round(xs[0], 4), round(ys[0], 4)]  # círculo: o centro; seta: a origem
            return [round((min(xs) + max(xs)) / 2, 4), round((min(ys) + max(ys)) / 2, 4)]
        nome = self._alvo(alvo, "alvo")
        from cad_ia.ferramentas_cad.cad import _conjunto

        caixas = [c for c in (self._doc().caixa_de(h) for h in _conjunto(self.ctx, nome) if not h.startswith("novo-")) if c]
        if not caixas:
            raise ErroApi("centro: o conjunto não tem geometria")
        return [round((min(c[0] for c in caixas) + max(c[2] for c in caixas)) / 2, 4),
                round((min(c[1] for c in caixas) + max(c[3] for c in caixas)) / 2, 4)]

    def _f_ponta(self, m=None):
        marcs = list(self.ctx.extras.get("marcacoes") or [])

        def dados(mk):
            return (mk.get("tipo") if isinstance(mk, dict) else getattr(mk, "tipo", None),
                    mk.get("pontos") if isinstance(mk, dict) else getattr(mk, "pontos", None))

        setas = [i for i, mk in enumerate(marcs, 1) if dados(mk)[0] == "seta" and len(dados(mk)[1] or []) >= 2]
        if m is not None and not (isinstance(m, str) and re.fullmatch(r"[mM]\d+", m.strip())):
            raise ErroApi("ponta(m) recebe a marcação da seta: cad.ponta('M2')")
        i = int(m.strip()[1:]) if m is not None else None
        if i is None or not 1 <= i <= len(marcs) or dados(marcs[i - 1])[0] != "seta":
            if len(setas) != 1:  # com UMA seta no pedido, o engano de número não atrapalha: usa a única
                if i is not None and 1 <= i <= len(marcs):
                    raise ErroApi(f"{m} não é uma seta (é {dados(marcs[i - 1])[0]}); use cad.centro('{m.strip().upper()}') para o centro dela")
                raise ErroApi(f"marcação {m} não existe (há {len(marcs)})" if i is not None else "não há seta nas marcações deste pedido")
            if i is not None:
                aviso = f"cad.ponta('M{i}') não é uma seta: usei a ponta da seta M{setas[0]}"
                if aviso not in self.alertas:
                    self.alertas.append(aviso)
            i = setas[0]
        pts = dados(marcs[i - 1])[1]
        return [round(float(pts[-1][0]), 4), round(float(pts[-1][1]), 4)]

    def _f_anotar(self, texto):
        from cad_ia.ferramentas_cad.memoria_ferramentas import anotar_fato

        r = anotar_fato(self.ctx, texto)
        return ("anotado: " + r["anotado"]) if r.get("anotado") else ("anotação ignorada: " + r.get("ignorado", ""))

    def _f_grudar(self, ponto, raio=None):
        if not isinstance(ponto, list):
            raise ErroApi("grudar(ponto) recebe um ponto [x, y] (de um item: i.ponto); ele devolve o ponto notável mais perto")
        p = self._ponto(ponto)
        r = dict(self._tool("grudar", {"ponto": p, "raio": raio}))
        if not r.get("encontrado") or not r.get("ponto"):
            r["encontrado"], r["ponto"] = False, p  # nada por perto: o ponto fica onde está
        return r

    def _f_pontos_notaveis(self, x0, y0, x1, y1, limite=20):
        return self._tool("pontos_notaveis", {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "limite": limite})

    def _f_eletrica(self, nome, dados):
        f = self.ferramentas.get(str(nome))
        if f is None or getattr(f, "grupo", "") != "eletrica":
            validas = ", ".join(n for n, x in self.ferramentas.items() if getattr(x, "grupo", "") == "eletrica")
            raise ErroApi(f"'{nome}' não é uma ferramenta elétrica (há: {validas})")
        limpo = {k: (self._alvo(v) if isinstance(v, (_Conj, _Item)) else v) for k, v in dados.items()}
        r = self._tool(str(nome), limpo)
        if f.edita:
            self.partes.append(f"aplicar {nome}")
        return r

    # ---------------------------------------------------------------- resposta final

    def resposta(self, notas: str = "") -> str:
        """Frase final montada em código: o que foi proposto + alertas da checagem + notas do programa."""
        partes = list(dict.fromkeys(self.partes))
        if len(partes) > 4:
            partes = partes[:3] + [f"mais {len(partes) - 3} alteração(ões)"]
        texto = "Proposta: " + "; ".join(partes) + "." if partes else ""
        if self.alertas:
            texto += " Atenção: " + "; ".join(self.alertas[:3]) + "."
        notas = (notas or "").strip()
        if notas:
            texto = (texto + "\n\n" + notas).strip()
        return texto


class _ConjResp:
    """Resposta que vira um objeto Conjunto no sandbox."""

    def __init__(self, dados: dict) -> None:
        self.dados = dados

    def resumo(self) -> str:
        return self.dados.get("txt", "")


# `_f_grupo/_f_folha/_f_ref` usam o 1º argumento (id ou nome) tal como `sel`
def _alias(nome_param: str):
    def f(self, **k):
        return self._conj_existente(str(k[nome_param]))

    return f


ApiCad._f_grupo = _alias("id")  # type: ignore[attr-defined]
ApiCad._f_folha = _alias("id")  # type: ignore[attr-defined]
