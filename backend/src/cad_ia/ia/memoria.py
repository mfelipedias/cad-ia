"""Sessão por projeto na camada de IA (Fase 6 do plano-eficiencia): lê `sessao.json` para o contexto do pedido
e grava o que o pedido deixou (resumo de uma linha, destino, conjuntos ANT, pergunta pendente, fatos).

Tudo é feito pelo servidor, sem chamada extra ao modelo. O resumo substitui as "últimas 6 trocas da conversa"
no contexto (que continuam como reserva quando o projeto ainda não tem sessão). O que vem do desenho ou do
modelo (fatos, textos dos pedidos) entra delimitado como DADO, nunca como instrução.

Conjuntos do pedido anterior (valem como `selecao` / `cad.sel(...)` no pedido seguinte, se a versão do desenho
for a mesma e os handles existirem):
- `ANT`: o que o pedido tocou (edição) ou achou/selecionou (consulta, pergunta);
- `ANT1`, `ANT2`...: a pré-seleção de cada marcação dele, só quando havia mais de uma marcação.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from cad_ia.armazenamento import sessao
from cad_ia.modelos import OpAdicionar, OpModificar, OpRemover, OpScript, OpTransformar

log = logging.getLogger("cad_ia.ia.memoria")

LIMITE_SECAO = 800  # caracteres da seção no contexto
PALAVRAS_PEDIDO_NOVO = 4  # pedido com marcação e pelo menos isto de palavras não é "resposta" a uma pergunta pendente
NOME_ANT = "ANT"


def _virgula(v: float) -> str:
    """Número com sinal e vírgula decimal ("+0,5", "-0,15"); zero sem sinal."""
    if abs(v) < 0.005:
        return "0"
    return f"{v:+.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _cortar(t: str, n: int) -> str:
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


# ---------------------------------------------------------------- resumo das operações (gerado em código)


def _rotulo_entidade(e: Any) -> str:
    return e.bloco.nome if getattr(e, "bloco", None) else str(e.tipo)


def rotular_conjunto(doc: Any, handles: list[str], maximo: int = 200) -> str:
    """`3 INTERRUPTOR` ou `2 TUG, 1 LINE` (blocos pelo nome, o resto pelo tipo)."""
    cont: dict[str, int] = {}
    for h in handles[:maximo]:
        try:
            r = _rotulo_entidade(doc.entidade(h))
        except Exception:  # noqa: BLE001 - handle que não existe nesta versão
            continue
        cont[r] = cont.get(r, 0) + 1
    if not cont:
        return f"{len(handles)} item(ns)"
    escala = len(handles) / max(1, sum(cont.values()))
    itens = sorted(cont.items(), key=lambda kv: -kv[1])[:3]
    return ", ".join(f"{round(q * escala)} {nome}" for nome, q in itens) + (f" +{len(cont) - 3} tipos" if len(cont) > 3 else "")


def resumir_operacoes(operacoes: list, doc: Any, unidade: str | None = None) -> str:
    """O que a proposta faz, em uma linha, a partir das operações (não do texto do modelo): "moveu 3 PONTO_LUZ
    (dx 0, dy +0,5 m)"; "alterou 2 TUG (CIRCUITO=7)"; "apagou 4 LINE"."""
    u = f" {unidade}" if unidade else ""
    partes: list[str] = []

    def grupo(handles: list[str]) -> str:
        return rotular_conjunto(doc, list(handles)) if doc is not None else f"{len(handles)} item(ns)"

    remover = [op.handle for op in operacoes if isinstance(op, OpRemover)]
    if remover:
        partes.append(f"apagou {grupo(remover)}")
    for op in operacoes:
        if isinstance(op, OpTransformar):
            verbo = "copiou" if op.copiar else ("girou" if op.rotacao and not (op.dx or op.dy) else "moveu")
            medida = []
            if op.dx or op.dy or op.copiar:
                medida.append(f"dx {_virgula(op.dx)}, dy {_virgula(op.dy)}{u}")
            if op.rotacao:
                medida.append(f"{_virgula(op.rotacao)}°")
            if op.escala != 1.0:
                medida.append(f"escala {op.escala:g}")
            partes.append(f"{verbo} {grupo(op.handles)} ({'; '.join(medida)})" if medida else f"{verbo} {grupo(op.handles)}")
    modificar = [op for op in operacoes if isinstance(op, OpModificar)]
    if modificar:
        mudancas: dict[str, str] = {}
        for op in modificar:
            for k, v in op.alteracoes.items():
                if k == "atributos" and isinstance(v, dict):
                    for tag, val in v.items():
                        mudancas.setdefault(str(tag), f"{tag}={val}")
                elif k == "geometria":
                    mudancas.setdefault("geometria", "geometria")
                else:
                    mudancas.setdefault(k, f"{k}={_cortar(str(v), 30)}")
        partes.append(f"alterou {grupo([op.handle for op in modificar])} ({', '.join(list(mudancas.values())[:3])})")
    adicionar = [op for op in operacoes if isinstance(op, OpAdicionar)]
    if adicionar:
        nomes: dict[str, int] = {}
        for op in adicionar:
            en = op.entidade
            r = (en.bloco.nome if getattr(en, "bloco", None) else en.tipo)
            nomes[r] = nomes.get(r, 0) + 1
        partes.append("inseriu " + ", ".join(f"{q} {n}" for n, q in list(nomes.items())[:3]))
    for op in operacoes:
        if isinstance(op, OpScript):
            partes.append("script: " + _cortar(op.descricao or "edição livre", 60))
    if not partes:
        return "sem alteração"
    return _cortar("; ".join(partes[:3]) + (f"; +{len(partes) - 3}" if len(partes) > 3 else ""), sessao.MAX_RESUMO)


# ---------------------------------------------------------------- pergunta pendente


_SENTENCA = re.compile(r"[^.!?\n]*\?")


def extrair_pergunta(resposta: str) -> str | None:
    """A pergunta com que a IA terminou (a última frase com `?`, com a frase anterior se for curta), ou None."""
    texto = (resposta or "").strip()
    if "?" not in texto[-400:]:
        return None
    achados = _SENTENCA.findall(texto)
    if not achados:
        return None
    ultima = achados[-1].strip()
    corpo = texto[: texto.rfind(achados[-1]) + len(achados[-1])]
    anterior = corpo[: corpo.rfind(ultima)].strip().rsplit("\n", 1)[-1].strip()
    if anterior and len(ultima) < 90 and len(anterior) + len(ultima) < sessao.MAX_PERGUNTA - 5 and not anterior.endswith("?"):
        return f"{anterior} {ultima}"
    return ultima


def extrair_opcoes(pergunta: str) -> list[str]:
    """Opções citadas: depois de ":" ou do "entre/qual", separadas por vírgula ou "ou" ("5 ou 6", "A, B ou C").
    Só itens curtos; menos de 2 não é lista de opções."""
    p = (pergunta or "").strip().rstrip("?").strip()
    for corte in (":", " entre ", " qual d", " quais d"):
        i = p.lower().rfind(corte)
        if i >= 0:
            p = p[i + len(corte):]
            break
    else:
        m = re.search(r"((?:[\w.#/-]+(?: [\w.#/-]+){0,3}, )+[\w.#/-]+(?: [\w.#/-]+){0,3} ou [\w.#/-]+(?: [\w.#/-]+){0,3})$", p) or \
            re.search(r"([\w.#/-]+(?: [\w.#/-]+){0,3} ou [\w.#/-]+(?: [\w.#/-]+){0,3})$", p)
        p = m.group(1) if m else ""
    itens = [i.strip(" «»\"'()") for i in re.split(r",| ou ", p)]
    itens = [i for i in itens if i and len(i) <= sessao.MAX_OPCAO and len(i.split()) <= 5]
    unicos = list(dict.fromkeys(itens))
    return unicos[: sessao.MAX_OPCOES] if len(unicos) >= 2 else []


_HANDLE = re.compile(r"\b(?=[0-9A-Fa-f]*\d)(?=[0-9A-Fa-f]*[A-Fa-f])[0-9A-Fa-f]{2,}\b")


def handles_citados(texto: str, doc: Any, maximo: int = 30) -> list[str]:
    """Handles que o texto cita (ex.: "o ponto de luz 13A") e que existem no desenho. Só valem tokens com dígito E letra
    hexadecimal (13A, 1AB): número puro ("100", "5") é circuito/potência, não handle."""
    achados: list[str] = []
    for m in _HANDLE.finditer(texto or ""):
        h = m.group(0).upper()
        if h not in achados:
            try:
                if doc.tem_qualquer(h):
                    achados.append(h)
            except Exception:  # noqa: BLE001
                continue
        if len(achados) >= maximo:
            break
    return achados


# ---------------------------------------------------------------- leitura (para o contexto)


@dataclass
class Memoria:
    """O que a sessão entrega a UM pedido: texto do contexto, conjuntos ANT e se há pergunta pendente."""

    sessao: dict
    texto: str = ""  # seção "## Sessão" (vazia = nada a mostrar)
    conjuntos: dict[str, list[str]] = field(default_factory=dict)
    pendente_ativa: bool = False
    tem_historico: bool = False  # há sessão: o contexto dispensa as "últimas trocas" da conversa
    fatos_indice: list[str] = field(default_factory=list)
    nota: str = ""

    marcacoes_novas: int = 0  # marcações do pedido atual
    perguntas_feitas: int = 0  # perguntas já feitas na tarefa em andamento (0 = este pedido não responde a pergunta)
    texto_tarefa: str = ""  # o pedido original da tarefa em andamento
    resposta_vaga: bool = False  # a resposta é só "sim"/"tanto faz": não traz o dado que faltava

    def instrucao_para(self, plano: bool = True) -> str:
        """Orientação fixa do servidor (fora do bloco de dados): como usar a sessão neste pedido. No modo plano os
        conjuntos entram como cad.sel('ANT'); no agente, como selecao='ANT'."""
        ant = "cad.sel('ANT')" if plano else "selecao='ANT'"
        partes = []
        if self.pendente_ativa:
            alvo = ""
            if self.conjuntos:
                rotulo = ", ".join(f"{n} = {_rotulo_conj(self, self.sessao, n)}" for n in list(self.conjuntos)[:3])
                alvo = (f"ALVO DESTA TAREFA: {rotulo} (do pedido «{self.texto_tarefa}»). Aplique a resposta SÓ a ele ({ant}); "
                        "não busque outros itens no desenho. ")
            partes.append("O pedido atual é a RESPOSTA à pergunta pendente. " + alvo + f"Você já perguntou {max(1, self.perguntas_feitas)}x nesta tarefa: NÃO pergunte de novo. PROPONHA com a "
                          "melhor interpretação" + (" (a resposta é vaga: escolha o valor mais sensato)" if self.resposta_vaga else "") + " e diga o que assumiu em print()")
        if self.conjuntos and not self.pendente_ativa:
            if self.marcacoes_novas:
                partes.append("\"aqui\"/\"isso\" = as marcações NOVAS (S1...); \"faz o mesmo\" = repetir nelas a ação do último pedido; "
                              f"{ant} só para \"aquelas\", \"a outra\", \"desfaz\"")
            else:
                partes.append(f"{ant} = alvo de \"aquelas\", \"a outra\", \"o mesmo\", \"desfaz\"")
        elif self.conjuntos and self.marcacoes_novas:
            partes.append(f"As marcações NOVAS (S1...) também valem; {ant} é o alvo original")
        return ("; ".join(partes) + ".") if partes else ""

    @property
    def instrucao(self) -> str:
        return self.instrucao_para(True)


_VAGA = re.compile(r"^\s*(sim|s|ok|isso|pode|claro|certo|beleza|uhum|tanto faz|qualquer( um| uma)?|o que (achar|preferir) melhor)\W*$", re.IGNORECASE)


def _palavras(t: str) -> int:
    return len(re.findall(r"\w+", t or ""))


def pedido_claramente_novo(texto: str, n_marcacoes: int) -> bool:
    """Marcação nova e um pedido com corpo (4+ palavras) não é "resposta" à pergunta pendente. Resposta curta
    ("essa", "pro 7", "a primeira") continua sendo resposta, com ou sem marcação."""
    return n_marcacoes > 0 and _palavras(texto) >= PALAVRAS_PEDIDO_NOVO


def fatos_do_indice(ind: Any) -> list[str]:
    """Fatos que o índice já sabe (em texto curto): onde fica o circuito e quais camadas são referências."""
    fatos: list[str] = []
    if ind is None:
        return fatos
    try:
        m = re.match(r"(atributo|texto)\s+(\S+)", ind.eletrica.padrao_circuito or "")
        if m:
            fatos.append(f"circuito fica no {m.group(1)} {m.group(2)}")
        for r in (ind.referencias or [])[:2]:
            if r.camadas:
                fatos.append(f"{r.nome} = camada {', '.join(r.camadas[:2])}")
    except Exception:  # noqa: BLE001 - enfeite
        log.debug("fatos do índice falharam", exc_info=True)
    return fatos


def _linha_destino(p: dict, vivo: dict[str, str]) -> str:
    destino = vivo.get(p.get("proposta_id") or "", p.get("destino") or "")
    if p.get("destino") == "desfeita":
        destino = "desfeita"
    if not p.get("proposta_id"):
        return ""
    nomes = {"aceita": f"proposta aceita (v{p.get('versao_resultante')})" if p.get("versao_resultante") else "proposta aceita",
             "rejeitada": "proposta rejeitada", "pendente": "proposta pendente", "obsoleta": "proposta obsoleta (ajustada)",
             "desfeita": "proposta aceita e depois desfeita (versão restaurada)", "rascunho": "proposta pendente"}
    return nomes.get(destino, f"proposta {destino}")


def _destinos_vivos(sess: dict) -> dict[str, str]:
    """Status atual das propostas dos últimos pedidos (a fonte da verdade é o arquivo da proposta)."""
    vivo: dict[str, str] = {}
    from cad_ia.armazenamento import obter_proposta

    for p in sess["pedidos"]:
        pid = p.get("proposta_id")
        if pid:
            try:
                vivo[pid] = obter_proposta(pid).status
            except Exception:  # noqa: BLE001 - proposta apagada
                vivo[pid] = p.get("destino") or "desconhecido"
    return vivo


def _indice(doc: Any) -> Any:
    from cad_ia.ia.contexto import _indice_do_doc

    return _indice_do_doc(doc)


def abrir(nucleo: Any, projeto: Any, pedido: Any, ind: Any = None) -> Memoria | None:
    """Memória deste pedido, ou None se o núcleo não tem sessão (núcleo falso dos testes) ou ela falhar."""
    if not getattr(nucleo, "sessao_habilitada", False):
        return None
    try:
        sess = sessao.ler(projeto.id)
        doc = nucleo.abrir_documento(projeto.id, pedido.versao_base)
        ind = ind if ind is not None else _indice(doc)
        n_marc = len(pedido.marcacoes or [])
        mem = Memoria(sessao=sess, tem_historico=bool(sess["pedidos"] or sess["fatos"]), marcacoes_novas=n_marc)
        mem.fatos_indice = fatos_do_indice(ind)
        if not mem.tem_historico:  # reserva: projeto sem sessão; só a pergunta que a conversa deixou em aberto
            _pergunta_da_conversa(nucleo, projeto, pedido, doc, mem)
            return mem
        pend = sess.get("pendente")
        mem.pendente_ativa = bool(pend) and not pedido_claramente_novo(pedido.texto, n_marc)
        if mem.pendente_ativa:
            mem.perguntas_feitas = int(pend.get("n_perguntas") or 1)
            mem.texto_tarefa = str(pend.get("texto_tarefa") or pend.get("texto") or "")
            mem.resposta_vaga = bool(_VAGA.match(pedido.texto or ""))
        existe = doc.tem_qualquer
        conj, nota = sessao.conjuntos_validos(sess.get("anteriores"), pedido.versao_base, existe)
        # uma pergunta pendente com conjuntos próprios vale mesmo se `anteriores` já não existir
        if not conj and mem.pendente_ativa:
            conj, nota = sessao.conjuntos_validos(pend, pedido.versao_base, existe)
        mem.conjuntos, mem.nota = conj, nota
        mem.texto = _secao(sess, mem, _destinos_vivos(sess), doc, ind is not None)
        return mem
    except Exception:  # noqa: BLE001 - a memória é um extra: sem ela o contexto volta ao antigo
        log.warning("sessão do projeto indisponível; seguindo sem ela", exc_info=True)
        return None


def _pergunta_da_conversa(nucleo: Any, projeto: Any, pedido: Any, doc: Any, mem: Memoria) -> None:
    """Sem sessão (projeto antigo, conversa semeada): se a última resposta da IA terminou em pergunta e não gerou proposta,
    ela fica pendente (sem marcações nem conjuntos, só o que ela cita). As "últimas trocas" continuam no contexto."""
    try:
        reg = [r for r in nucleo.ler_conversa(projeto.id) if r.get("pedido_id") != pedido.id]
    except Exception:  # noqa: BLE001
        return
    if not reg or (reg[-1].get("papel") or "") != "ia" or reg[-1].get("proposta_id") or reg[-1].get("status", "concluido") != "concluido":
        return
    pergunta = extrair_pergunta(str(reg[-1].get("texto") or ""))
    if not pergunta or pedido_claramente_novo(pedido.texto, len(pedido.marcacoes or [])):
        return
    texto = next((str(r.get("texto") or "") for r in reversed(reg[:-1]) if (r.get("papel") or "") == "usuario"), "")
    citados = handles_citados(str(reg[-1].get("texto") or ""), doc)
    sess = vazia_sessao_com_pendente(texto, pergunta, citados)
    mem.sessao, mem.pendente_ativa = sess, True
    mem.perguntas_feitas, mem.texto_tarefa = 1, texto
    mem.conjuntos = {NOME_ANT: citados} if citados else {}
    mem.texto = _secao(sess, mem, {}, doc, True)


def vazia_sessao_com_pendente(texto: str, pergunta: str, citados: list[str]) -> dict:
    s = sessao.vazia()
    s["pendente"] = {"pedido_id": "", "texto": _cortar(texto, sessao.MAX_TEXTO), "pergunta": _cortar(pergunta, sessao.MAX_PERGUNTA),
                     "opcoes": extrair_opcoes(pergunta), "marcacoes": [], "conjuntos": {NOME_ANT: citados} if citados else {},
                     "rotulos": {NOME_ANT: f"{len(citados)} item(ns) citados"} if citados else {}, "versao": None}
    return s


def _rotulo_conj(mem: Memoria, sess: dict, nome: str) -> str:
    for chave in ("anteriores", "pendente"):
        v = sess.get(chave) or {}
        if nome in (v.get("rotulos") or {}):
            return v["rotulos"][nome]
    return f"{len(mem.conjuntos.get(nome, []))} item(ns)"


def _secao(sess: dict, mem: Memoria, vivo: dict[str, str], doc: Any, com_ficha: bool) -> str:
    linhas: list[str] = []
    fatos = [f["t"] for f in sess["fatos"] if f["origem"] == "modelo" or not com_ficha]
    if fatos:
        linhas.append("Fatos: " + "; ".join(fatos) + ".")
    pend = sess.get("pendente") if mem.pendente_ativa else None
    if pend:
        opc = f" Opções citadas: {'; '.join(pend['opcoes'])}." if pend.get("opcoes") else ""
        linhas.append(f"PERGUNTA PENDENTE (sua, ao pedido «{pend['texto']}»): «{pend['pergunta']}»{opc}")
    ultimo = sess["pedidos"][-1] if sess["pedidos"] else None
    anteriores = list(sess["pedidos"][-sessao.MAX_PEDIDOS:])
    if ultimo and not pend:
        anteriores = anteriores[:-1]
        dest = _linha_destino(ultimo, vivo)
        linhas.append(f"Último pedido: «{ultimo['texto']}» → {ultimo['resumo']}" + (f"; {dest}" if dest else "") + ".")
    elif pend:
        anteriores = anteriores[:-1]
    for p in reversed(anteriores[-2:]):
        dest = _linha_destino(p, vivo)
        linhas.append(f"Antes: «{p['texto']}» → {p['resumo']}" + (f"; {dest}" if dest else "") + ".")
    if mem.conjuntos:
        itens = []
        for nome in mem.conjuntos:
            itens.append(f"{nome} = {_rotulo_conj(mem, sess, nome)}" + (" (marcação da pergunta)" if pend and nome == NOME_ANT else ""))
        consulta = bool(ultimo and ultimo.get("resumo", "").startswith("respondeu:") and not pend)
        linhas.append("Conjuntos do pedido anterior: " + "; ".join(itens)
                      + (" (a área toda da consulta: aplique de novo o filtro dela)." if consulta else "."))
    elif mem.nota:
        linhas.append(f"({mem.nota})")
    if not linhas:
        return ""
    texto = "\n".join(linhas)
    while len(texto) > LIMITE_SECAO and len(linhas) > 1:  # corta o mais antigo primeiro (as linhas "Antes")
        i = next((j for j in range(len(linhas) - 1, -1, -1) if linhas[j].startswith("Antes")), None)
        if i is None:
            break
        del linhas[i]
        texto = "\n".join(linhas)
    return texto[:LIMITE_SECAO]


# ---------------------------------------------------------------- escrita (fim do pedido)


def _nomes_ant(selecoes: dict[str, list[str]], mapa_marcacoes: dict[int, str], tocados: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Os conjuntos que o pedido deixa: ANT = tocados (edição) ou o último conjunto não vazio criado (consulta/pergunta);
    ANT1.. = pré-seleção de cada marcação (só com 2 ou mais marcações)."""
    saida: dict[str, list[str]] = {}
    principal = list(tocados)
    if not principal and mapa_marcacoes:  # consulta/pergunta sobre a área marcada: "aquelas" são os itens dela
        principal = list(dict.fromkeys(h for sid in mapa_marcacoes.values() for h in selecoes.get(sid, [])))
    if not principal:
        proprios = [h for k, h in selecoes.items() if re.fullmatch(r"S\d+", k) and h]
        if proprios:
            principal = list(proprios[-1])
    if principal:
        saida[NOME_ANT] = principal
    if len(mapa_marcacoes) >= 2:
        for i, sid in sorted(mapa_marcacoes.items()):
            if selecoes.get(sid):
                saida[f"{NOME_ANT}{i}"] = list(selecoes[sid])
    return saida, principal


def concluir(
    nucleo: Any, projeto_id: str, pedido: Any, resposta: str, proposta: Any | None, selecoes: dict[str, list[str]],
    mapa_marcacoes: dict[int, str], fatos_modelo: list[str], mem: Memoria | None, ind: Any = None,
) -> None:
    """Grava a sessão ao fim de um pedido CONCLUÍDO. Nunca levanta (a sessão é um extra)."""
    if not getattr(nucleo, "sessao_habilitada", False):
        return
    try:
        from cad_ia.alteracoes.propostas import handles_tocados

        doc = nucleo.abrir_documento(projeto_id, pedido.versao_base)
        ops = list(proposta.operacoes) if proposta is not None else []
        conj, principal = _nomes_ant(selecoes, mapa_marcacoes, sorted(handles_tocados(ops)) if ops else [])
        em_andamento = mem is not None and mem.pendente_ativa  # este pedido responde a uma pergunta da IA
        if em_andamento and not ops and not pedido.marcacoes and mem.conjuntos:
            conj = {k: list(v) for k, v in mem.conjuntos.items()}  # a continuação mantém o ALVO original (não o que a busca achou)
        rotulos = {nome: rotular_conjunto(doc, hs) for nome, hs in conj.items()}
        unidade = None
        try:
            unidade = doc.unidades()
        except Exception:  # noqa: BLE001
            pass
        if ops:
            resumo = resumir_operacoes(ops, doc, unidade)
            pergunta = None
        else:
            pergunta = extrair_pergunta(resposta)
            if not pergunta and resposta.startswith("Não consegui resolver") and (conj or em_andamento):
                # falha: o próximo pedido do engenheiro continua a MESMA tarefa, com o mesmo alvo (nada de "a tela inteira")
                pergunta = _cortar(resposta.split("Sugestão:", 1)[-1].strip(" ."), 150) or "Como quer prosseguir?"
            resumo = ("perguntou: " if pergunta else "respondeu: ") + _cortar(pergunta or resposta, 110)
            citados = handles_citados(resposta, doc) if pergunta else []
            if citados:  # a pergunta fala de itens específicos: eles são o ANT (mais preciso que a marcação inteira)
                conj[NOME_ANT] = citados
                rotulos[NOME_ANT] = rotular_conjunto(doc, citados)
        sessao.registrar_pedido(
            projeto_id, pedido_id=pedido.id, texto=pedido.texto, resumo=resumo,
            proposta_id=proposta.id if proposta is not None else None, versao_base=pedido.versao_base,
            conjuntos=conj, rotulos=rotulos,
            marcacoes=[m.model_dump(mode="json") for m in (pedido.marcacoes or [])] or (list((mem.sessao.get("pendente") or {}).get("marcacoes") or []) if em_andamento else []),
            perguntas=(mem.perguntas_feitas + 1) if em_andamento else 1, texto_tarefa=mem.texto_tarefa if em_andamento else None,
            pergunta=pergunta, opcoes=extrair_opcoes(pergunta) if pergunta else [],
            fatos=fatos_modelo, fatos_indice=fatos_do_indice(ind if ind is not None else _indice(doc)),
        )
    except Exception:  # noqa: BLE001
        log.warning("não consegui gravar a sessão do projeto %s", projeto_id, exc_info=True)


normalizar_fato = sessao.normalizar_fato
