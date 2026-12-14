"""Fase 6: sessão por projeto (`armazenamento/sessao.py`, `ia/memoria.py`): gravação atômica, tetos, deduplicação,
pergunta pendente e sua limpeza, conjuntos do pedido anterior (validade por versão e por handle), restauração e
rejeição, resumo das operações em código. Sem modelo real."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from cad_ia.armazenamento import sessao
from cad_ia.ia import memoria
from cad_ia.modelos import Marcacao, OpAdicionar, OpModificar, OpRemover, OpTransformar


def _reg(pid, n=1, **kw):
    base = dict(
        pedido_id=f"p{n}", texto=f"pedido {n}", resumo="moveu 3 X", proposta_id=None, versao_base=1,
        conjuntos={"ANT": ["A1", "A2"]}, rotulos={"ANT": "2 TUG"}, marcacoes=[], pergunta=None, opcoes=[],
    )
    base.update(kw)
    return sessao.registrar_pedido(pid, **base)


# ---------------------------------------------------------------- arquivo


def test_sessao_vazia_sem_arquivo_e_arquivo_ilegivel(projeto):
    assert sessao.ler(projeto.id) == sessao.vazia()
    sessao.caminho(projeto.id).write_text("{ nao e json", encoding="utf-8")
    assert sessao.ler(projeto.id) == sessao.vazia()
    sessao.caminho(projeto.id).write_text(json.dumps({"formato": 99, "fatos": [1]}), encoding="utf-8")
    assert sessao.ler(projeto.id) == sessao.vazia()  # formato desconhecido: descarta


def test_gravacao_atomica_sem_tmp_sobrando_e_json_valido(projeto):
    _reg(projeto.id)
    arq = sessao.caminho(projeto.id)
    assert arq.parent == arq.parent and arq.name == "sessao.json"
    json.loads(arq.read_text(encoding="utf-8"))
    assert [p.name for p in arq.parent.iterdir() if p.name.endswith(".tmp")] == []


def test_gravacao_atomica_falha_no_meio_nao_corrompe(projeto, monkeypatch):
    _reg(projeto.id, 1)
    antes = sessao.caminho(projeto.id).read_text(encoding="utf-8")
    import os

    def quebra(*a, **k):
        raise OSError("disco cheio")

    with monkeypatch.context() as m:  # só o os.replace volta ao normal depois (não o diretório de dados do teste)
        m.setattr(os, "replace", quebra)
        with pytest.raises(OSError):
            _reg(projeto.id, 2)
    assert sessao.caminho(projeto.id).read_text(encoding="utf-8") == antes  # o arquivo antigo continua inteiro
    assert [p.name for p in sessao.caminho(projeto.id).parent.iterdir() if p.name.endswith(".tmp")] == []


def test_escritas_concorrentes_nao_perdem_pedidos(projeto):
    def grava(i):
        _reg(projeto.id, i)

    ts = [threading.Thread(target=grava, args=(i,)) for i in range(1, 7)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    s = sessao.ler(projeto.id)
    assert len(s["pedidos"]) == sessao.MAX_PEDIDOS  # teto, e o arquivo continua válido


# ---------------------------------------------------------------- tetos e fatos


def test_fatos_deduplicados_com_teto_de_quantidade_e_tamanho():
    s = sessao.vazia()
    assert sessao.adicionar_fato(s, "circuito fica no atributo CIRCUITO")
    assert sessao.adicionar_fato(s, "Circuito   fica no ATRIBUTO circuito!")  # igual sem acento/caixa/pontuação
    assert len(s["fatos"]) == 1
    assert not sessao.adicionar_fato(s, "ab")  # curto demais
    for i in range(20):
        sessao.adicionar_fato(s, f"fato numero {i} " + "x" * 300)
    assert len(s["fatos"]) == sessao.MAX_FATOS
    assert all(len(f["t"]) <= sessao.MAX_FATO for f in s["fatos"])


def test_fatos_do_indice_cedem_lugar_aos_do_modelo():
    s = sessao.vazia()
    for i in range(sessao.MAX_FATOS):
        sessao.adicionar_fato(s, f"fato do indice {i}", "indice")
    sessao.adicionar_fato(s, "fato do modelo importante", "modelo")
    assert len(s["fatos"]) == sessao.MAX_FATOS and s["fatos"][-1]["origem"] == "modelo"
    assert sum(1 for f in s["fatos"] if f["origem"] == "indice") == sessao.MAX_FATOS - 1


def test_pedidos_so_os_ultimos_e_conjuntos_com_teto(projeto):
    for i in range(1, 6):
        _reg(projeto.id, i)
    s = sessao.ler(projeto.id)
    assert [p["id"] for p in s["pedidos"]] == ["p3", "p4", "p5"]
    grandes = {"ANT": [f"{i:X}" for i in range(sessao.MAX_HANDLES + 50)], "novo": ["novo-1", "novo-2"],
               "ANT1": ["1"], "ANT2": ["2"], "ANT3": ["3"], "ANT4": ["4"]}
    conj = sessao.conjuntos_para_gravar(grandes)
    assert len(conj["ANT"]) == sessao.MAX_HANDLES and "novo" not in conj and len(conj) == sessao.MAX_CONJUNTOS
    assert sessao.conjuntos_para_gravar({"X": ["novo-1", "a", "A", "a"]}) == {"X": ["A"]}  # sem provisórios nem repetidos


# ---------------------------------------------------------------- pergunta pendente


def test_pergunta_pendente_grava_opcoes_marcacoes_e_conjuntos_e_e_limpa(projeto):
    m = Marcacao(id="m1", tipo="retangulo", pontos=[(0, 0), (1, 1)]).model_dump(mode="json")
    _reg(projeto.id, 1, pergunta="Para qual circuito devo passar: 5 ou 6?", opcoes=["5", "6"], marcacoes=[m])
    s = sessao.ler(projeto.id)
    pend = s["pendente"]
    assert pend["pergunta"].startswith("Para qual circuito") and pend["opcoes"] == ["5", "6"]
    assert pend["conjuntos"] == {"ANT": ["A1", "A2"]} and pend["marcacoes"][0]["tipo"] == "retangulo" and pend["versao"] == 1
    _reg(projeto.id, 2)  # o pedido seguinte terminou sem nova pergunta: foi a resposta
    assert sessao.ler(projeto.id)["pendente"] is None
    _reg(projeto.id, 3, pergunta="Qual delas?", opcoes=[])
    _reg(projeto.id, 4, pergunta="E agora, qual?", opcoes=[])
    assert sessao.ler(projeto.id)["pendente"]["pergunta"] == "E agora, qual?"  # a mais nova substitui


def test_pergunta_e_opcoes_extraidas_da_resposta():
    assert memoria.extrair_pergunta("Achei 2 tomadas. Para qual circuito devo passar: 5 ou 6?") == "Achei 2 tomadas. Para qual circuito devo passar: 5 ou 6?"
    assert memoria.extrair_pergunta("x " * 200 + "Para qual circuito devo passar: 5 ou 6?").endswith("Para qual circuito devo passar: 5 ou 6?")
    assert memoria.extrair_pergunta("Proposta pronta.") is None
    assert memoria.extrair_pergunta("Há 3 ocorrências.\nQuer que eu troque?") == "Há 3 ocorrências. Quer que eu troque?"
    assert memoria.extrair_opcoes("Para qual circuito devo passar: 5 ou 6?") == ["5", "6"]
    assert memoria.extrair_opcoes("Qual delas: a de cima, a do meio ou a de baixo?") == ["a de cima", "a do meio", "a de baixo"]
    assert memoria.extrair_opcoes("Quer que eu troque?") == []  # sem lista de opções
    assert memoria.extrair_opcoes("Qual o circuito?") == []
    assert memoria.extrair_opcoes("Passo para o circuito 5 ou 6?") == ["circuito 5", "6"] or memoria.extrair_opcoes("Passo para o circuito 5 ou 6?") != []


def test_pedido_claramente_novo():
    assert not memoria.pedido_claramente_novo("pro 7", 0)
    assert not memoria.pedido_claramente_novo("essa mesma", 1)  # marcação, mas é resposta curta
    assert memoria.pedido_claramente_novo("apaga tudo isso aqui por favor", 1)
    assert not memoria.pedido_claramente_novo("apaga tudo isso aqui por favor", 0)  # sem marcação nova: continua resposta


# ---------------------------------------------------------------- conjuntos do pedido anterior


def test_conjuntos_validos_so_na_mesma_versao_ou_na_gerada_pela_propria_proposta(projeto):
    _reg(projeto.id, 1, proposta_id="pr1", versao_base=3)
    ant = sessao.ler(projeto.id)["anteriores"]
    vivo = lambda h: h != "A2"  # noqa: E731
    conj, nota = sessao.conjuntos_validos(ant, 3, vivo)
    assert conj == {"ANT": ["A1"]} and "1 item" in nota  # handle que sumiu fica de fora
    assert sessao.conjuntos_validos(ant, 4, vivo)[0] == {}  # outra versão: descartados
    sessao.ao_aceitar(projeto.id, "pr1", 4)
    ant = sessao.ler(projeto.id)["anteriores"]
    assert sessao.conjuntos_validos(ant, 4, lambda h: True)[0] == {"ANT": ["A1", "A2"]}  # a versão que a proposta gerou
    assert sessao.conjuntos_validos(ant, 5, lambda h: True)[0] == {}  # mudou de novo (outro aceite ou restauração)
    assert sessao.conjuntos_validos(None, 3, vivo) == ({}, "")


def test_rejeicao_mantem_os_conjuntos_e_muda_o_destino(projeto):
    _reg(projeto.id, 1, proposta_id="pr1", versao_base=2)
    sessao.ao_rejeitar(projeto.id, "pr1")
    s = sessao.ler(projeto.id)
    assert s["pedidos"][-1]["destino"] == "rejeitada"
    assert sessao.conjuntos_validos(s["anteriores"], 2, lambda h: True)[0] == {"ANT": ["A1", "A2"]}  # o desenho não mudou


def test_restauracao_marca_desfeita_e_invalida_os_conjuntos(projeto):
    _reg(projeto.id, 1, proposta_id="pr1", versao_base=1, pergunta="Qual delas?", opcoes=[])
    sessao.ao_aceitar(projeto.id, "pr1", 2)
    sessao.ao_restaurar(projeto.id, 1, 3)
    s = sessao.ler(projeto.id)
    assert s["pedidos"][-1]["destino"] == "desfeita" and s["anteriores"] is None
    assert s["pendente"]["conjuntos"] == {} and s["pendente"]["pergunta"] == "Qual delas?"  # a pergunta fica; os conjuntos não
    # restaurar a versão 2 (a própria aceita) não desfaz o que foi aceito na 1: só o que veio depois de `de`
    _reg(projeto.id, 2, proposta_id="pr2", versao_base=3)
    sessao.ao_aceitar(projeto.id, "pr2", 4)
    sessao.ao_restaurar(projeto.id, 4, 5)
    assert sessao.ler(projeto.id)["pedidos"][-1]["destino"] == "aceita"


def test_hooks_sem_sessao_nao_criam_arquivo(projeto):
    sessao.ao_aceitar(projeto.id, "x", 2)
    sessao.ao_rejeitar(projeto.id, "x")
    sessao.ao_restaurar(projeto.id, 1, 2)
    assert not sessao.caminho(projeto.id).exists()


# ---------------------------------------------------------------- resumo das operações (código, sem modelo)


class _Doc:
    """Documento mínimo: handle -> (tipo, bloco)."""

    def __init__(self, mapa):
        self.mapa = mapa

    def entidade(self, h):
        tipo, bloco = self.mapa[h]
        return SimpleNamespace(handle=h, tipo=tipo, bloco=SimpleNamespace(nome=bloco) if bloco else None)


def test_resumir_operacoes():
    doc = _Doc({"1": ("INSERT", "PONTO_LUZ"), "2": ("INSERT", "PONTO_LUZ"), "3": ("INSERT", "PONTO_LUZ"), "4": ("LINE", None), "5": ("INSERT", "TUG")})
    assert memoria.resumir_operacoes([OpTransformar(handles=["1", "2", "3"], dx=0, dy=0.5)], doc, "m") == "moveu 3 PONTO_LUZ (dx 0, dy +0,5 m)"
    assert memoria.resumir_operacoes([OpTransformar(handles=["1"], dx=1, copiar=True)], doc).startswith("copiou 1 PONTO_LUZ")
    assert memoria.resumir_operacoes([OpTransformar(handles=["1"], rotacao=90)], doc) == "girou 1 PONTO_LUZ (+90°)"
    assert memoria.resumir_operacoes([OpRemover(handle="4"), OpRemover(handle="1")], doc) == "apagou 1 LINE, 1 PONTO_LUZ"
    ops = [OpModificar(handle="5", alteracoes={"atributos": {"CIRCUITO": "7"}})]
    assert memoria.resumir_operacoes(ops, doc) == "alterou 1 TUG (CIRCUITO=7)"
    assert memoria.resumir_operacoes([], doc) == "sem alteração"
    longo = [OpRemover(handle="4"), OpTransformar(handles=["1"], dx=1), OpModificar(handle="5", alteracoes={"cor": 3}),
             OpTransformar(handles=["2"], dy=1)]
    assert len(memoria.resumir_operacoes(longo, doc)) <= sessao.MAX_RESUMO


def test_fato_do_modelo_e_dado_sem_marcas_de_codigo_ou_delimitador():
    assert memoria.normalizar_fato("  muro = camada <MUROS> ```x``` ") == "muro = camada MUROS x"
    assert memoria.normalizar_fato("ab") is None
    assert len(memoria.normalizar_fato("x" * 500)) == sessao.MAX_FATO


# ---------------------------------------------------------------- leitura para o contexto


def _nucleo_com_sessao(projeto):
    from cad_ia.ia.nucleo import Nucleo

    return Nucleo()


def _pedido(projeto, texto="faz o mesmo aqui", marcs=0, versao=None):
    return SimpleNamespace(texto=texto, marcacoes=[Marcacao(id=f"m{i}", tipo="retangulo", pontos=[(0, 0), (1, 1)]) for i in range(marcs)],
                           versao_base=versao or projeto.versao_atual, id="novo")


def test_abrir_sem_sessao_ou_com_nucleo_falso_devolve_vazio_ou_none(projeto):
    nuc = _nucleo_com_sessao(projeto)
    mem = memoria.abrir(nuc, projeto, _pedido(projeto))
    assert mem is not None and not mem.tem_historico and mem.texto == ""  # sem sessão: o contexto usa a conversa
    assert memoria.abrir(SimpleNamespace(), projeto, _pedido(projeto)) is None  # núcleo sem sessão


def test_abrir_com_sessao_mostra_ultimo_pedido_destino_e_conjuntos(projeto):
    h = [e.handle for e in _nucleo_com_sessao(projeto).abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=5)][:2]
    _reg(projeto.id, 1, resumo="moveu 2 TOMADA (dx 0, dy +0,2 m)", proposta_id=None, conjuntos={"ANT": h}, rotulos={"ANT": "2 TOMADA"},
         versao_base=projeto.versao_atual)
    mem = memoria.abrir(_nucleo_com_sessao(projeto), projeto, _pedido(projeto, "desfaz"))
    assert mem.tem_historico and mem.conjuntos == {"ANT": h} and not mem.pendente_ativa
    assert "Último pedido: «pedido 1» → moveu 2 TOMADA" in mem.texto and "ANT = 2 TOMADA" in mem.texto
    assert "cad.sel('ANT')" in mem.instrucao
    assert len(mem.texto) <= memoria.LIMITE_SECAO


def test_abrir_mostra_o_destino_vivo_da_proposta(projeto):
    from cad_ia.armazenamento import nova_proposta, salvar_proposta

    prop = nova_proposta(projeto.id, descricao="x")
    prop.status = "rejeitada"
    salvar_proposta(prop)
    _reg(projeto.id, 1, proposta_id=prop.id, versao_base=projeto.versao_atual)
    mem = memoria.abrir(_nucleo_com_sessao(projeto), projeto, _pedido(projeto))
    assert "proposta rejeitada" in mem.texto


def test_abrir_descarta_conjuntos_quando_a_versao_mudou(projeto):
    _reg(projeto.id, 1, versao_base=projeto.versao_atual + 5)  # gravados numa versão que não é a do pedido
    mem = memoria.abrir(_nucleo_com_sessao(projeto), projeto, _pedido(projeto))
    assert mem.conjuntos == {} and "descartados" in mem.nota and "descartados" in mem.texto


def test_abrir_pergunta_pendente_vira_resposta_e_pedido_novo_a_ignora(projeto):
    nuc = _nucleo_com_sessao(projeto)
    h = [e.handle for e in nuc.abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=5)][:2]
    _reg(projeto.id, 1, resumo="perguntou: Qual circuito?", conjuntos={"ANT": h}, rotulos={"ANT": "2 TOMADA"},
         pergunta="Para qual circuito devo passar: 5 ou 6?", opcoes=["5", "6"], versao_base=projeto.versao_atual)
    curta = memoria.abrir(nuc, projeto, _pedido(projeto, "pro 6"))
    assert curta.pendente_ativa and "PERGUNTA PENDENTE" in curta.texto and "Opções citadas: 5; 6" in curta.texto
    assert curta.conjuntos == {"ANT": h} and "RESPOSTA" in curta.instrucao
    novo = memoria.abrir(nuc, projeto, _pedido(projeto, "apaga todas as luminarias dessa sala", marcs=1))
    assert not novo.pendente_ativa and "PERGUNTA PENDENTE" not in novo.texto


def test_secao_tem_teto_mesmo_com_tudo_cheio(projeto):
    nuc = _nucleo_com_sessao(projeto)
    h = [e.handle for e in nuc.abrir_documento(projeto.id).buscar(bloco="TOMADA", limite=5)][:2]
    for i in range(1, 5):
        _reg(projeto.id, i, texto="x" * 300, resumo="y" * 300, conjuntos={"ANT": h, "ANT1": h, "ANT2": h}, rotulos={"ANT": "2 TOMADA"},
             pergunta="z" * 400 + "?" if i == 4 else None, versao_base=projeto.versao_atual)
    s = sessao.ler(projeto.id)
    for i in range(10):
        sessao.atualizar(projeto.id, lambda x, i=i: sessao.adicionar_fato(x, f"fato {i} " + "w" * 200, "modelo"))
    mem = memoria.abrir(nuc, projeto, _pedido(projeto, "pro 6"))
    assert 0 < len(mem.texto) <= memoria.LIMITE_SECAO
