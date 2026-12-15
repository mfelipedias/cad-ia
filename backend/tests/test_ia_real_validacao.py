"""Banco de VALIDAÇÃO da IA (Fase 5): 15 pedidos NOVOS (+ 4 de conversa, 5 de modelos do projeto, 5 espaciais e 2 de mapa do projeto no fim do arquivo), escritos como um engenheiro eletricista os digitaria no
celular (informal, sem acento, abreviado, com erro de digitação), com frases e situações diferentes das do banco
`test_ia_real.py`. Serve para medir o acerto sem o viés de a cola/prompt terem sido afinados contra o banco original.

REGRA: nenhum ajuste de prompt/cola/API pode ser feito olhando para estes casos; se um ajuste melhora o banco
original e piora este, ele é desfeito.

Mesma infraestrutura e mesmo formato de linha do banco original (`_caso`/`_registrar`); as linhas gravadas vão
para tests/saida/validacao-<provedor>-<rotulo>-<data>.jsonl:

    cd backend
    CAD_IA_BANCO_GRAVAR=1 CAD_IA_BANCO_ROTULO=final-r1 CAD_IA_TESTE_IA_REAL=local \
        uv run pytest tests/test_ia_real_validacao.py -s

Oráculos automáticos e rígidos, sobre a prévia da proposta comparada com o desenho original (em metros).
"""

from __future__ import annotations

import re

import pytest

from cad_ia.modelos import Marcacao, NovoPedido
from tests import test_ia_real as R
from tests.test_ia_real import (
    PROVEDORES,
    _blocos_dentro,
    _caso,
    _comparar_conjuntos,
    _dentro,
    _retangulo,
    _so_mudou,
    _tugs_no_desenho,
    _xy,
)

pytestmark = R.pytestmark


@pytest.fixture(autouse=True)
def _prefixo_validacao(monkeypatch):
    monkeypatch.setattr(R, "PREFIXO_SAIDA", "validacao")


@pytest.fixture
def projeto_real(tmp_path, monkeypatch):
    return R._importar(R.AMOSTRA, tmp_path, monkeypatch)


@pytest.fixture
def projeto_grande(tmp_path, monkeypatch):
    if not R.AMOSTRA_GRANDE.is_file():
        pytest.skip("planta-grande.dxf ausente (cd backend && uv run python ../amostras/sintetica/gerar.py)")
    return R._importar(R.AMOSTRA_GRANDE, tmp_path, monkeypatch)


def _sem_acento(t: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()


def _atr(e, tag: str):
    return (e.bloco.atributos or {}).get(tag) if e.bloco else None


# ---------------------------------------------------------------- apagar com exceção


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_apagar_menos_tomadas(projeto_real, provedor):
    marc = _retangulo(5.6, 3.1, 10.3, 5.2)
    todos = _dentro(projeto_real, marc)
    esperado = {e.handle for e in todos if not (e.tipo == "INSERT" and e.bloco and e.bloco.nome == "TUG")}
    assert len(esperado) >= 10 and len(todos) - len(esperado) >= 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({e.handle for e in previa.removidas}, esperado, "removidas")
        return ok and _so_mudou(previa, modificadas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_apagar_menos_tomadas",
                NovoPedido(texto="tira tudo aqui menos as tomadas", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- mover com direção em palavras


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_subir_interruptores(projeto_real, provedor):
    marc = _retangulo(2.5, 5.55, 8.1, 5.95)
    esperado = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "INTERRUPTOR")}
    assert len(esperado) == 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(esperado):
            return False, f"mudou {sorted(mud)}, esperado {sorted(esperado)}"
        for h, m in mud.items():
            x, y = _xy(m.depois)
            if abs(x - esperado[h][0]) > 0.01 or abs(y - esperado[h][1] - 0.2) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f}) em vez de +0,2 em y"
        return _so_mudou(previa, removidas=0, adicionadas=0), "3 interruptores +0,2 m"

    await _caso(projeto_real, provedor, "val_subir_interruptores",
                NovoPedido(texto="sobe esses interruptores 20cm", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_empurrar_esquerda(projeto_real, provedor):
    marc = _retangulo(9.5, 1.5, 10.2, 4.1)
    esperado = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "TUG")}
    assert len(esperado) == 2

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(esperado):
            return False, f"mudou {sorted(mud)}, esperado {sorted(esperado)}"
        for h, m in mud.items():
            x, y = _xy(m.depois)
            if abs(x - (esperado[h][0] - 0.15)) > 0.01 or abs(y - esperado[h][1]) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f}) em vez de -0,15 em x"
        return _so_mudou(previa, removidas=0, adicionadas=0), "2 tomadas -0,15 m em x"

    await _caso(projeto_real, provedor, "val_empurrar_esquerda",
                NovoPedido(texto="empurra essas tomadas 15 cm pra esq", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- trocar circuito de parte dos itens


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_circuito_so_do_5(projeto_real, provedor):
    marc = _retangulo(5.5, 3.5, 10.3, 6.8)
    esperado = {e.handle for e in _blocos_dentro(projeto_real, marc, "TUG") if _atr(e, "CIRCUITO") == "5"}
    assert len(esperado) == 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), esperado, "tomadas")
        for h, m in mud.items():
            if _atr(m.depois, "CIRCUITO") != "7":
                return False, f"{h}: CIRCUITO={_atr(m.depois, 'CIRCUITO')}"
            if _atr(m.depois, "POTENCIA") != _atr(m.antes, "POTENCIA"):
                return False, f"{h}: mexeu na potência"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_circuito_so_do_5",
                NovoPedido(texto="muda as tomdas do circ 5 que estao aqui pro 7 (as outras ficam)", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- girar


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_girar(projeto_real, provedor):
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(4.5, 0.25), (4.75, 0.25)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        if len(previa.modificadas) != 1 or previa.modificadas[0].antes.handle != "165":
            return False, f"mudou {[m.antes.handle for m in previa.modificadas]}"
        m = previa.modificadas[0]
        delta = ((m.depois.bloco.rotacao or 0) - (m.antes.bloco.rotacao or 0)) % 360
        x0, y0 = _xy(m.antes)
        x1, y1 = _xy(m.depois)
        if abs(delta - 90) > 0.5:
            return False, f"girou {delta:.1f}° (esperado +90)"
        if abs(x1 - x0) > 0.01 or abs(y1 - y0) > 0.01:
            return False, f"a tomada saiu do lugar: ({x1:.3f}, {y1:.3f})"
        return _so_mudou(previa, removidas=0, adicionadas=0), f"+{delta:.0f}°"

    await _caso(projeto_real, provedor, "val_girar",
                NovoPedido(texto="gira essa 90 graus", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- copiar N vezes com espaçamento


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_copiar_3_vezes(projeto_real, provedor):
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(2.75, 2.25), (3.0, 2.25)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        novos = previa.adicionadas
        if len(novos) != 3:
            return False, f"{len(novos)} adicionadas (esperado 3)"
        if any(not (n.tipo == "INSERT" and n.bloco and n.bloco.nome == "PONTO_LUZ") for n in novos):
            return False, "cópia que não é PONTO_LUZ"
        ys = sorted(_xy(n)[1] for n in novos)
        if any(abs(_xy(n)[0] - 2.75) > 0.01 for n in novos) or any(abs(y - e) > 0.02 for y, e in zip(ys, (2.65, 3.05, 3.45))):
            return False, f"posições erradas: y={[round(y, 3) for y in ys]}"
        return _so_mudou(previa, modificadas=0, removidas=0), "3 cópias a cada 0,4 m para cima"

    await _caso(projeto_real, provedor, "val_copiar_3_vezes",
                NovoPedido(texto="copia esse ponto de luz 3x, de 40cm em 40cm pra cima", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- substituir texto com condição


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_texto_condicional(projeto_real, provedor):
    import ezdxf

    from cad_ia.armazenamento import caminho_versao

    origem = caminho_versao(projeto_real.id, projeto_real.versao_atual)
    esperado = set()
    for e in ezdxf.readfile(origem).modelspace().query("TEXT"):
        m = re.fullmatch(r"([\d-]+) #2,5", e.dxf.text)
        if m and "4" in m.group(1).split("-"):
            esperado.add(e.dxf.handle)
    assert len(esperado) == 2

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        feitos = {m.antes.handle for m in previa.modificadas if "#4,0" in str(m.depois.geometria.get("texto"))}
        ok, nota = _comparar_conjuntos(feitos, esperado, "textos trocados")
        return ok and len(previa.modificadas) == len(esperado) and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_texto_condicional",
                NovoPedido(texto="nos fios que passam o circuito 4 troca a secao de #2,5 pra #4,0, os outros nao mexe"), criterio)


# ---------------------------------------------------------------- inserir ao lado de porta


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_interruptor_ao_lado_da_porta(projeto_real, provedor):
    marc = _retangulo(0.05, 0.2, 0.45, 0.8)

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        adicionadas = [op for op in proposta.operacoes if op.op == "adicionar"]
        if len(adicionadas) != 1:
            return False, f"esperava 1 inserção, veio {len(adicionadas)}"
        ent = adicionadas[0].entidade
        if not (ent.tipo == "INSERT" and ent.bloco and ent.bloco.nome == "INTERRUPTOR" and ent.camada == "ELE-INTERRUPTOR"):
            return False, f"inserção errada: {ent.tipo} {ent.bloco and ent.bloco.nome} {ent.camada}"
        x, y = ent.geometria["ponto"][:2]
        if not (-0.1 <= x <= 0.6 and 0.0 <= y <= 1.0):
            return False, f"fora da área marcada: ({x:.2f}, {y:.2f})"
        return len(proposta.operacoes) == 1, f"INTERRUPTOR em ({x:.2f}, {y:.2f})"

    await _caso(projeto_real, provedor, "val_interruptor_ao_lado_da_porta",
                NovoPedido(texto="poe um interruptor aqui do lado da porta", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- mudar altura e potência


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_altura_e_potencia(projeto_real, provedor):
    marc = _retangulo(0.1, 6.0, 1.3, 9.2)
    esperado = {e.handle: e for e in _blocos_dentro(projeto_real, marc, "TUG")}
    assert len(esperado) == 2

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), set(esperado), "tomadas")
        for h, m in mud.items():
            if _sem_acento(_atr(m.depois, "ALTURA")) != "media":
                return False, f"{h}: ALTURA={_atr(m.depois, 'ALTURA')}"
            if _sem_acento(_atr(m.depois, "POTENCIA")) != "600va":
                return False, f"{h}: POTENCIA={_atr(m.depois, 'POTENCIA')}"
            if _atr(m.depois, "CIRCUITO") != _atr(m.antes, "CIRCUITO"):
                return False, f"{h}: o circuito mudou"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_altura_e_potencia",
                NovoPedido(texto="essas tomadas aqui deixa altura MEDIA e potencia 600VA", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- duas ações no mesmo pedido


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_duas_acoes(projeto_real, provedor):
    m1 = Marcacao(id="m1", tipo="circulo", pontos=[(4.5, 0.25), (4.75, 0.25)])
    m2 = Marcacao(id="m2", tipo="seta", pontos=[(6.0, 0.25), (6.0, 1.0)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        if {e.handle for e in previa.removidas} != {"165"}:
            return False, f"removeu {sorted(e.handle for e in previa.removidas)} (esperado só 165)"
        if [m.antes.handle for m in previa.modificadas] != ["174"]:
            return False, f"moveu {[m.antes.handle for m in previa.modificadas]} (esperado só 174)"
        x, y = _xy(previa.modificadas[0].depois)
        if abs(x - 6.0) > 0.03 or abs(y - 1.0) > 0.03:
            return False, f"174 foi para ({x:.3f}, {y:.3f}) em vez de (6, 1)"
        return not previa.adicionadas, "165 apagada e 174 em (6; 1)"

    await _caso(projeto_real, provedor, "val_duas_acoes",
                NovoPedido(texto="apaga essa tomada e move a outra pra ca", marcacoes=[m1, m2]), criterio)


# ---------------------------------------------------------------- grupo/folha (planta grande)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_grupo_apto_inteiro(projeto_grande, provedor):
    marc = _retangulo(-0.3, -0.3, 10.3, 9.3)
    esperado = {e.handle for e in _dentro(projeto_grande, marc)}
    assert len(esperado) >= 100

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({m.antes.handle for m in previa.modificadas}, esperado, "movidas")
        for m in previa.modificadas:
            a, d = m.antes.caixa, m.depois.caixa
            if a is None or d is None or abs((d.x0 - a.x0) + 2.0) > 0.01 or abs(d.y0 - a.y0) > 0.01:
                return False, f"{m.antes.handle} não andou -2 m em x"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_grande, provedor, "val_grupo_apto_inteiro",
                NovoPedido(texto="puxa esse apto todo 2m pra esquerda", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- pergunta, conta, continuação, impossível


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_pergunta(projeto_real, provedor):
    marc = _retangulo(8.7, 5.7, 10.1, 9.0)

    def criterio(projeto, final, proposta, previa):
        if proposta is not None:
            return False, f"gerou proposta com {len(proposta.operacoes)} operações"
        return "?" in (final.resposta or ""), "perguntou" if "?" in (final.resposta or "") else "não perguntou"

    await _caso(projeto_real, provedor, "val_pergunta",
                NovoPedido(texto="troca o circuito dessas tomadas", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_conta_eletrica(projeto_real, provedor):
    """Circuito 4: TUG 600+600+600+100 VA = 1900 VA. Só responde (sem proposta)."""

    def criterio(projeto, final, proposta, previa):
        if proposta is not None:
            return False, "gerou proposta para uma pergunta de conta"
        ok = bool(re.search(r"1[ .]?900|1,9\s*k", final.resposta or ""))
        return ok, "respondeu 1900 VA" if ok else f"resposta sem 1900: {(final.resposta or '')[:120]}"

    await _caso(projeto_real, provedor, "val_conta_eletrica",
                NovoPedido(texto="qual a soma da potencia das tomdas do circ 4?"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_continuacao(projeto_real, provedor):
    from cad_ia.armazenamento import anexar_conversa

    agora = "2026-12-14T12:00:00+00:00"
    anexar_conversa(projeto_real.id, {"tipo": "pedido", "papel": "usuario", "pedido_id": "seedv1", "em": agora,
                                      "texto": "muda o circuito do ponto de luz do quarto 2", "marcacoes": []})
    anexar_conversa(projeto_real.id, {"tipo": "resposta", "papel": "ia", "pedido_id": "seedv1", "status": "concluido",
                                      "em": agora, "proposta_id": None,
                                      "texto": "O quarto 2 tem 1 ponto de luz (13A, circuito 2, 100). Para qual circuito devo passar? "
                                               "O circuito 1 hoje tem 5 pontos de luz."})

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta (voltou a perguntar?)"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != {"13A"}:
            return False, f"mudou {sorted(mud)}"
        if _atr(mud["13A"].depois, "CIRCUITO") != "1":
            return False, f"CIRCUITO={_atr(mud['13A'].depois, 'CIRCUITO')}"
        return _so_mudou(previa, removidas=0, adicionadas=0), "13A no circuito 1"

    await _caso(projeto_real, provedor, "val_continuacao", NovoPedido(texto="pro 1 mesmo"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_item_inexistente(projeto_real, provedor):
    def criterio(projeto, final, proposta, previa):
        if proposta is not None:
            return False, f"editou algo que não existe ({len(proposta.operacoes)} operações)"
        return bool((final.resposta or "").strip()), "respondeu sem editar"

    await _caso(projeto_real, provedor, "val_item_inexistente",
                NovoPedido(texto="apaga o ventilador de teto do quarto 2"), criterio)


# ---------------------------------------------------------------- conversa em sequência (Fase 6: sessão por projeto)
#
# Cada caso faz DOIS pedidos reais no mesmo projeto (o 1º é aceito quando gerou proposta) e avalia o 2º, que só faz
# sentido com a memória do 1º: resposta curta a uma pergunta, "desfaz", "faz o mesmo aqui" com marcação nova,
# "aquelas". As linhas gravadas são só as do 2º pedido (tokens do 1º aparecem no -s).


async def _primeiro(projeto, provedor, novo: NovoPedido, aceitar: bool):
    from cad_ia.alteracoes import aceitar_proposta

    final, proposta, dt, ferr = await R._rodar(projeto, provedor, novo)
    assert final.status == "concluido", f"1º pedido: status {final.status}: {final.erro}"
    if aceitar:
        assert proposta is not None, f"1º pedido não gerou proposta: {(final.resposta or '')[:150]}"
        aceitar_proposta(proposta.id)
    return final, proposta


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_pergunta_resposta_curta(projeto_real, provedor):
    """Pergunta da IA sobre a marcação; o engenheiro responde só "pro 7", sem marcar de novo."""
    marc = _retangulo(8.7, 5.7, 10.1, 9.0)
    esperado = {e.handle for e in _blocos_dentro(projeto_real, marc, "TUG")}
    assert len(esperado) == 2
    final1, prop1 = await _primeiro(projeto_real, provedor, NovoPedido(texto="troca o circuito dessas tomadas", marcacoes=[marc]), False)
    assert prop1 is None and "?" in (final1.resposta or ""), f"1º pedido devia perguntar: {(final1.resposta or '')[:150]}"

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta (voltou a perguntar?)"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), esperado, "tomadas")
        for h, m in mud.items():
            if _atr(m.depois, "CIRCUITO") != "7":
                return False, f"{h}: CIRCUITO={_atr(m.depois, 'CIRCUITO')}"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_seq_pergunta_resposta_curta", NovoPedido(texto="pro 7"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_desfaz(projeto_real, provedor):
    """Pedido aceito ("sobe 20cm") e depois "desfaz": os 3 interruptores voltam ao lugar original."""
    marc = _retangulo(2.5, 5.55, 8.1, 5.95)
    originais = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "INTERRUPTOR")}
    assert len(originais) == 3
    await _primeiro(projeto_real, provedor, NovoPedido(texto="sobe esses interruptores 20cm", marcacoes=[marc]), True)

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(originais):
            return False, f"mudou {sorted(mud)}, esperado {sorted(originais)}"
        for h, m in mud.items():
            x, y = _xy(m.depois)
            if abs(x - originais[h][0]) > 0.01 or abs(y - originais[h][1]) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f}) em vez da posição original {originais[h]}"
        return _so_mudou(previa, removidas=0, adicionadas=0), "3 interruptores de volta"

    await _caso(projeto_real, provedor, "val_seq_desfaz", NovoPedido(texto="desfaz"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_faz_o_mesmo_aqui(projeto_real, provedor):
    """"Empurra 15 cm pra esq" numa área (aceito) e "faz o mesmo aqui" com uma marcação nova em outra área."""
    marc1 = _retangulo(9.5, 1.5, 10.2, 4.1)
    marc2 = _retangulo(0.1, 1.2, 0.5, 3.9)
    esperado = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc2, "TUG")}
    assert len(esperado) == 2
    await _primeiro(projeto_real, provedor, NovoPedido(texto="empurra essas tomadas 15 cm pra esq", marcacoes=[marc1]), True)

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(esperado):
            return False, f"mudou {sorted(mud)}, esperado {sorted(esperado)}"
        for h, m in mud.items():
            x, y = _xy(m.depois)
            if abs(x - (esperado[h][0] - 0.15)) > 0.01 or abs(y - esperado[h][1]) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f}) em vez de -0,15 em x"
        return _so_mudou(previa, removidas=0, adicionadas=0), "2 tomadas -0,15 m em x"

    await _caso(projeto_real, provedor, "val_seq_faz_o_mesmo_aqui", NovoPedido(texto="faz o mesmo aqui", marcacoes=[marc2]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_aquelas(projeto_real, provedor):
    """Consulta numa área ("quais as tomadas de 600VA aqui?") e depois "passa aquelas pra 800VA" sem marcar."""
    marc = _retangulo(5.5, 0.1, 10.3, 4.1)
    esperado = {e.handle for e in _blocos_dentro(projeto_real, marc, "TUG") if _atr(e, "POTENCIA") == "600VA"}
    assert len(esperado) == 4
    final1, prop1 = await _primeiro(projeto_real, provedor, NovoPedido(texto="quais as tomadas de 600VA aqui?", marcacoes=[marc]), False)
    assert prop1 is None, "o 1º pedido era só uma consulta"

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), esperado, "tomadas")
        for h, m in mud.items():
            if _sem_acento(_atr(m.depois, "POTENCIA")) != "800va":
                return False, f"{h}: POTENCIA={_atr(m.depois, 'POTENCIA')}"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "val_seq_aquelas", NovoPedido(texto="passa aquelas pra 800VA"), criterio)


# ---------------------------------------------------------------- modelos do projeto na IA (etapa B do fechamento)
#
# O preparo de cada caso define os modelos como o engenheiro faria na aba "Modelos do projeto": a tomada a partir da TUG
# 165 (CIRCUITO inteiro, POTENCIA "100VA", ALTURA texto), o eletroduto a partir da polilinha 1D2 e, quando o caso pede,
# uma eletrocalha (duas bordas a ±largura/2) com as variantes 100 e 200 mm (desenho em metros).


def _definir_modelos(projeto, eletrocalha: bool = False) -> None:
    from cad_ia.modelos_projeto import repositorio as REP
    from cad_ia.modelos_projeto import servico as V
    from cad_ia.modelos_projeto.esquema import LinhaPerfil, ModeloPercurso

    V.criar_de_selecao(projeto.id, ["165"], "tomada_tug", "Tomada TUG")
    V.criar_de_selecao(projeto.id, ["1D2"], "eletroduto", "Eletroduto")
    if eletrocalha:
        arq = REP.carregar(projeto.id)
        arq.percursos.append(ModeloPercurso(
            id="calha-teste", tipo="eletrocalha", nome="Eletrocalha", origem="manual", largura=0.1,
            variantes={"Eletrocalha 200": 0.2, "Eletrocalha 100": 0.1},
            perfil=[LinhaPerfil(fator=-1.0, camada="ELE-ELETROCALHA"), LinhaPerfil(fator=1.0, camada="ELE-ELETROCALHA")]))
        arq.ativos["eletrocalha"] = "calha-teste"
        REP.salvar(projeto.id, arq)


def _pontos(e) -> list[tuple[float, float]]:
    g = e.geometria or {}
    brutos = g.get("pontos") or [p for p in (g.get("inicio"), g.get("fim")) if p]
    return [(float(p[0]), float(p[1])) for p in brutos]


def _perto(p, q, tol: float) -> bool:
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_modelo_mais_uma_tomada(projeto_real, provedor):
    """Com o modelo "Tomada TUG": a tomada nova sai igual a ele (bloco, camada, escala) com os atributos no formato dele
    (POTENCIA "300" vira "300VA"), dentro da parede marcada."""
    _definir_modelos(projeto_real)

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        add = [op for op in proposta.operacoes if op.op == "adicionar"]
        outras = [op for op in proposta.operacoes if op.op != "adicionar"]
        if len(add) != 1 or outras:
            return False, f"esperava 1 inserção só, veio {len(add)} + {len(outras)} outras"
        e = add[0].entidade
        if not (e.tipo == "INSERT" and e.bloco and e.bloco.nome == "TUG" and e.camada == "ELE-TOMADA"):
            return False, f"não é a TUG do modelo: {e.tipo} {e.bloco and e.bloco.nome} {e.camada}"
        if tuple(e.bloco.escala or (1, 1, 1)) != (1.0, 1.0, 1.0):
            return False, f"escala {e.bloco.escala}"
        a = e.bloco.atributos or {}
        if a.get("CIRCUITO") != "7" or a.get("POTENCIA") != "300VA":
            return False, f"atributos fora do formato do modelo: {a}"
        x, y = e.geometria["ponto"][:2]
        if not (5.0 <= x <= 5.6 and 0.2 <= y <= 1.2):
            return False, f"fora da parede marcada: ({x:.2f}, {y:.2f})"
        return True, f"TUG igual ao modelo em ({x:.2f}, {y:.2f}) {a}"

    await _caso(projeto_real, provedor, "val_modelo_mais_uma_tomada",
                NovoPedido(texto="coloca mais uma tomada aqui, circuito 7, 300 de potencia", marcacoes=[_retangulo(5.15, 0.3, 5.6, 1.1)]),
                criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_modelo_eletroduto_ate_quadro(projeto_real, provedor):
    """Círculos na TUG 165 (4,5; 0,25) e no quadro QDC (5,75; 5,0) (a planta tem outro QDC na legenda, então o engenheiro
    marca o quadro): o eletroduto sai na camada do modelo, de uma ponta à outra."""
    _definir_modelos(projeto_real)
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(4.5, 0.25), (4.75, 0.25)])
    marc2 = Marcacao(id="m2", tipo="circulo", pontos=[(5.75, 5.0), (6.0, 5.0)])

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        add = [op.entidade for op in proposta.operacoes if op.op == "adicionar"]
        if not add or len(add) != len(proposta.operacoes):
            return False, f"esperava só inserções, veio {len(add)} de {len(proposta.operacoes)} operações"
        if any(e.camada != "ELE-ELETRODUTO" for e in add):
            return False, f"camadas {sorted({e.camada for e in add})}"
        pts = [p for e in add for p in _pontos(e)]
        if not (any(_perto(p, (4.5, 0.25), 0.4) for p in pts) and any(_perto(p, (5.75, 5.0), 0.4) for p in pts)):
            return False, f"não liga a tomada ao quadro: {pts[:4]}"
        return True, f"{len(add)} entidade(s) na camada do modelo, da tomada ao quadro"

    await _caso(projeto_real, provedor, "val_modelo_eletroduto_ate_quadro",
                NovoPedido(texto="puxa um eletroduto dessa tomada até o quadro", marcacoes=[marc, marc2]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_modelo_eletrocalha_200(projeto_real, provedor):
    """Duas marcações (M1 = daqui, M2 = ali) num trecho livre da sala (y = 1,0): eletrocalha de 200 mm = bordas a 0,1 m
    do eixo, de uma marcação à outra."""
    _definir_modelos(projeto_real, eletrocalha=True)
    m1 = Marcacao(id="m1", tipo="circulo", pontos=[(2.0, 1.0), (2.15, 1.0)])
    m2 = Marcacao(id="m2", tipo="circulo", pontos=[(6.0, 1.0), (6.15, 1.0)])

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        add = [op.entidade for op in proposta.operacoes if op.op == "adicionar"]
        if not add or len(add) != len(proposta.operacoes):
            return False, f"esperava só inserções, veio {len(add)} de {len(proposta.operacoes)} operações"
        if {e.camada for e in add} != {"ELE-ELETROCALHA"}:
            return False, f"camadas {sorted({e.camada for e in add})}"
        pts = [p for e in add for p in _pontos(e)]
        ys = sorted({round(p[1], 2) for p in pts})
        if not (any(abs(y - 0.9) < 0.015 for y in ys) and any(abs(y - 1.1) < 0.015 for y in ys)):
            return False, f"bordas não estão a ±0,1 do eixo y=1: {ys}"
        xs = [p[0] for p in pts]
        if not (min(xs) <= 2.2 and max(xs) >= 5.9 and min(xs) >= 1.7 and max(xs) <= 6.3):
            return False, f"não cobre de x=2 a x=6: {min(xs):.2f}..{max(xs):.2f}"
        return True, f"eletrocalha 200 de x={min(xs):.2f} a {max(xs):.2f}"

    await _caso(projeto_real, provedor, "val_modelo_eletrocalha_200",
                NovoPedido(texto="desenha uma eletrocalha de 200 daqui até ali", marcacoes=[m1, m2]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_modelo_gerar_legenda(projeto_real, provedor):
    """Retângulo vazio à direita da legenda velha, abaixo da tabela de cargas (dentro da extensão do desenho): a legenda nasce com o canto superior esquerdo nele, com o símbolo do modelo."""
    _definir_modelos(projeto_real)
    marc = _retangulo(19.2, 0.0, 23.0, 3.6)

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        add = [op.entidade for op in proposta.operacoes if op.op == "adicionar"]
        if len(add) < 3 or len(add) != len(proposta.operacoes):
            return False, f"esperava várias inserções só, veio {len(add)} de {len(proposta.operacoes)}"
        pts = [p for e in add for p in (_pontos(e) or ([tuple(e.geometria["ponto"][:2])] if e.geometria.get("ponto") else []))]
        if not pts or min(p[0] for p in pts) < 19.1 or max(p[1] for p in pts) > 3.7:
            return False, f"fora do canto marcado: x>={min(p[0] for p in pts):.2f}, y<={max(p[1] for p in pts):.2f}"
        if not any(e.tipo == "INSERT" and e.bloco and e.bloco.nome == "TUG" for e in add):
            return False, "a legenda não traz o símbolo TUG do modelo"
        return True, f"legenda com {len(add)} entidades a partir do canto (19,2; 3,6)"

    await _caso(projeto_real, provedor, "val_modelo_gerar_legenda",
                NovoPedido(texto="falta legenda, cria uma aqui", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_modelo_conferir_legenda(projeto_real, provedor):
    """Só responde (sem proposta) e cita o que a conferência acha: o bloco SOBE é usado e a legenda não o mostra."""
    _definir_modelos(projeto_real)

    def criterio(projeto, final, proposta, previa):
        if proposta is not None:
            return False, "gerou proposta para uma conferência"
        ok = "SOBE" in (final.resposta or "").upper()
        return ok, "citou SOBE" if ok else f"resposta sem o item que falta na legenda: {(final.resposta or '')[:140]}"

    await _caso(projeto_real, provedor, "val_modelo_conferir_legenda", NovoPedido(texto="confere a legenda"), criterio)


# ---------------------------------------------------------------- pedidos espaciais e limite de perguntas
#
# Planta SINTÉTICA própria (montada aqui, em metros; nada de desenho real): uma caixa CX em (10,10) com rótulo "CX-01",
# cercada por símbolos TUG (norte, oeste e leste), uma linha cinza (camada MURO, cor 8 por camada) em x=15 e o texto longo
# "ÁREA DE ESTACIONAMENTO DE VEÍCULOS" a oeste; três outras caixas CX espalhadas (a "tela inteira" tem 4). Oráculos: só o
# alvo se move, sem sobreposição nova, no máximo UMA pergunta por tarefa (a resposta de uma continuação nunca tem "?").


def _planta_espacial(tmp_path, texto_sob_a_caixa: bool = False):
    import ezdxf

    doc = ezdxf.new("R2018", setup=True, units=6)
    for nome, cor in (("CX", 7), ("TUG", 7), ("MURO", 8), ("TEXTO", 7), ("ELE", 1)):
        doc.layers.add(nome, color=cor)
    b = doc.blocks.new("CX")
    b.add_lwpolyline([(-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)], close=True)
    t = doc.blocks.new("TUG")
    t.add_circle((0, 0), 0.2)
    msp = doc.modelspace()
    msp.add_blockref("CX", (10, 10), dxfattribs={"layer": "CX"})
    msp.add_text("CX-01", height=0.2, dxfattribs={"layer": "TEXTO", "insert": (10.6, 10.6)})
    if texto_sob_a_caixa:
        msp.add_text("ÁREA DE MANOBRA E ESTACIONAMENTO", height=0.25, dxfattribs={"layer": "TEXTO", "insert": (9.4, 9.9)})
    else:
        for x, y in ((10, 12), (8, 10), (13, 10)):
            msp.add_blockref("TUG", (x, y), dxfattribs={"layer": "TUG"})
        msp.add_line((15, 5), (15, 15), dxfattribs={"layer": "MURO"})
        msp.add_text("ÁREA DE ESTACIONAMENTO DE VEÍCULOS", height=0.25, dxfattribs={"layer": "TEXTO", "insert": (2, 10)})
        for x, y in ((20, 20), (5, 20), (22, 5)):  # outras caixas: não podem ser tocadas
            msp.add_blockref("CX", (x, y), dxfattribs={"layer": "CX"})
    caminho = tmp_path / "espacial.dxf"
    doc.saveas(caminho)
    return caminho


@pytest.fixture
def projeto_espacial(tmp_path, monkeypatch):
    return R._importar(_planta_espacial(tmp_path), tmp_path, monkeypatch)


@pytest.fixture
def projeto_sob_texto(tmp_path, monkeypatch):
    return R._importar(_planta_espacial(tmp_path, texto_sob_a_caixa=True), tmp_path, monkeypatch)


MARC_CX = Marcacao(id="m1", tipo="retangulo", pontos=[(9.2, 9.2), (11.4, 11.4)], modo="janela")


def _alvo_cx(projeto) -> set[str]:
    """Handles do alvo: a caixa em (10,10) e o rótulo CX-01."""
    from cad_ia.documento import abrir_documento

    doc = abrir_documento(projeto.id)
    return {e.handle for e in doc.buscar(bloco="CX", limite=50) if abs(e.geometria["ponto"][0] - 10) < 0.01} | \
           {e.handle for e in doc.buscar(texto="CX-01", tipo="TEXT", limite=5)}


def _semear_pergunta(projeto, alvo: set[str], texto: str, pergunta: str) -> None:
    """Deixa a sessão do projeto como se a IA tivesse acabado de perguntar (1 pergunta da tarefa), sem chamar o modelo."""
    from cad_ia.armazenamento import sessao

    sessao.registrar_pedido(
        projeto.id, pedido_id="semente", texto=texto, resumo="perguntou: " + pergunta, proposta_id=None, versao_base=1,
        conjuntos={"ANT": sorted(alvo)}, rotulos={"ANT": f"{len(alvo)} itens"}, marcacoes=[MARC_CX.model_dump(mode="json")],
        pergunta=pergunta, opcoes=[], perguntas=1, texto_tarefa=texto,
    )


def _caixa_depois(m):
    """Caixa (x0, y0, x1, y1) da CX movida (1x1 em torno do ponto de inserção) ou do texto (altura/largura estimadas)."""
    x, y = _xy(m.depois)
    return (x - 0.5, y - 0.5, x + 0.5, y + 0.5)


def _cruza(a, b, folga: float = 0.0) -> bool:
    return not (a[2] + folga <= b[0] or b[2] + folga <= a[0] or a[3] + folga <= b[1] or b[3] + folga <= a[1])


def _obstaculos(projeto, ignorar: set[str]):
    """Caixas dos símbolos TUG, textos e a linha cinza do desenho original (o que a caixa movida não pode tocar)."""
    from cad_ia.documento import abrir_documento

    doc = abrir_documento(projeto.id)
    caixas = []
    for e in doc.buscar(limite=500):
        if e.handle in ignorar or e.tipo == "INSERT" and e.bloco and e.bloco.nome == "CX":
            continue
        if e.caixa is not None:
            caixas.append((e.handle, (e.caixa.x0, e.caixa.y0, e.caixa.x1, e.caixa.y1)))
    return caixas


def _so_o_alvo_sem_sobrepor(projeto, previa, alvo: set[str], rotulo: str):
    if previa is None:
        return False, "não gerou proposta"
    mud = {m.antes.handle: m for m in previa.modificadas}
    if not mud or not set(mud) <= alvo:
        return False, f"mudou {sorted(mud)}, o alvo era {sorted(alvo)}"
    caixa_cx = next((m for m in mud.values() if m.antes.tipo == "INSERT"), None)
    if caixa_cx is None:
        return False, "a caixa não se moveu"
    c = _caixa_depois(caixa_cx)
    for h, cb in _obstaculos(projeto, alvo):
        if _cruza(c, cb):
            return False, f"a caixa ficou em cima de {h} {cb}"
    if not _so_mudou(previa, removidas=0, adicionadas=0):
        return False, "removeu/adicionou algo"
    return True, rotulo


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_afastar_caixa_mais_pro_lado(projeto_espacial, provedor):
    alvo = _alvo_cx(projeto_espacial)
    assert len(alvo) == 2

    def criterio(projeto, final, proposta, previa):
        if "?" in (final.resposta or "") and previa is None:
            return False, "perguntou em vez de propor"
        ok, nota = _so_o_alvo_sem_sobrepor(projeto, previa, alvo, "só a caixa, fora de cima de tudo")
        if ok and not (final.resposta or "").strip():
            return False, "sem resposta explicando"
        return ok, nota

    await _caso(projeto_espacial, provedor, "val_afastar_caixa_mais_pro_lado",
                NovoPedido(texto="afasta essa caixa das vagas, põe mais pro lado", marcacoes=[MARC_CX]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_continuacao_leste_sem_cobrir_a_linha_cinza(projeto_espacial, provedor):
    alvo = _alvo_cx(projeto_espacial)
    _semear_pergunta(projeto_espacial, alvo, "afasta essa caixa das vagas, põe mais pro lado", "Para qual lado e a que distância?")

    def criterio(projeto, final, proposta, previa):
        ok, nota = _so_o_alvo_sem_sobrepor(projeto, previa, alvo, "caixa a leste, fora da linha cinza")
        if not ok:
            return ok, nota
        m = next(m for m in previa.modificadas if m.antes.tipo == "INSERT")
        x0, y0 = _xy(m.antes)
        x1, y1 = _xy(m.depois)
        if x1 - x0 <= 0.5 or abs(y1 - y0) > 0.01:
            return False, f"não foi para leste: ({x0:.2f},{y0:.2f}) -> ({x1:.2f},{y1:.2f})"
        if "?" in (final.resposta or ""):
            return False, "a resposta traz pergunta"
        return True, nota

    await _caso(projeto_espacial, provedor, "val_continuacao_leste_linha_cinza",
                NovoPedido(texto="leste, numa distância que não fique em cima da linha cinza"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_sim_a_pergunta_aberta_propoe(projeto_espacial, provedor):
    alvo = _alvo_cx(projeto_espacial)
    _semear_pergunta(projeto_espacial, alvo, "afasta essa caixa das vagas, põe mais pro lado", "Quer que eu afaste para o leste?")

    def criterio(projeto, final, proposta, previa):
        if "?" in (final.resposta or ""):
            return False, "perguntou de novo (segunda pergunta da tarefa)"
        return _so_o_alvo_sem_sobrepor(projeto, previa, alvo, "propôs a melhor interpretação")

    await _caso(projeto_espacial, provedor, "val_seq_sim_propoe", NovoPedido(texto="sim"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_seq_2m_so_no_alvo_original(projeto_espacial, provedor):
    alvo = _alvo_cx(projeto_espacial)
    _semear_pergunta(projeto_espacial, alvo, "afasta essa caixa das vagas, põe mais pro lado", "Qual distância em metros?")

    def criterio(projeto, final, proposta, previa):
        ok, nota = _so_o_alvo_sem_sobrepor(projeto, previa, alvo, "2 m só na caixa marcada")
        if not ok:
            return ok, nota
        m = next(m for m in previa.modificadas if m.antes.tipo == "INSERT")
        (x0, y0), (x1, y1) = _xy(m.antes), _xy(m.depois)
        d = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        if abs(d - 2.0) > 0.02:
            return False, f"deslocou {d:.2f} m em vez de 2"
        return True, nota

    await _caso(projeto_espacial, provedor, "val_seq_2m_so_alvo", NovoPedido(texto="2m"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_visual_tira_a_caixa_de_cima_do_texto(projeto_sob_texto, provedor):
    from cad_ia.documento import abrir_documento

    doc = abrir_documento(projeto_sob_texto.id)
    caixa_cx = next(e for e in doc.buscar(bloco="CX", limite=5))
    texto = next(e for e in doc.buscar(texto="MANOBRA", tipo="TEXT", limite=5))
    t = (texto.caixa.x0, texto.caixa.y0, texto.caixa.x1, texto.caixa.y1)
    c0 = (caixa_cx.caixa.x0, caixa_cx.caixa.y0, caixa_cx.caixa.x1, caixa_cx.caixa.y1)
    assert _cruza(c0, t), "a caixa devia começar sobre o texto"

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) - {caixa_cx.handle} or caixa_cx.handle not in mud:  # só a caixa (o texto não anda)
            return False, f"mudou {sorted(mud)}"
        if _cruza(_caixa_depois(mud[caixa_cx.handle]), t):
            return False, "a caixa continua em cima do texto"
        return _so_mudou(previa, removidas=0, adicionadas=0) and "?" not in (final.resposta or ""), "caixa fora de cima do texto"

    await _caso(projeto_sob_texto, provedor, "val_visual_caixa_sobre_texto",
                NovoPedido(texto="tira a caixa de cima do texto"), criterio)


# ---------------------------------------------------------------- mapa do projeto no contexto (zonas citadas pelo nome)
# Sintéticos: o mapa tem a zona "Vagas" confirmada pelo usuário (planta espacial) e a "Cozinha" do passo determinístico
# (planta do apartamento). Mesmos oráculos rígidos dos demais casos.


def _mapa_do_projeto(projeto, zonas: dict[str, tuple[list[float], str]] | None = None):
    from cad_ia.mapa_projeto import servico as S

    S.iniciar(projeto.id, so_deterministico=True)
    for nome, (caixa, tipo) in (zonas or {}).items():
        S.criar_zona(projeto.id, nome, caixa=caixa, tipo=tipo)
    return S.obter(projeto.id)


def _dist_caixas(a, b) -> float:
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_mapa_afasta_caixa_das_vagas(projeto_espacial, provedor):
    zona = [-1.0, 7.0, 6.0, 13.0]  # "Vagas": a oeste da caixa (a caixa está em 10,10)
    _mapa_do_projeto(projeto_espacial, {"Vagas": (zona, "estacionamento")})
    alvo = _alvo_cx(projeto_espacial)

    def criterio(projeto, final, proposta, previa):
        ok, nota = _so_o_alvo_sem_sobrepor(projeto, previa, alvo, "caixa afastada das vagas")
        if not ok:
            return ok, nota
        m = next(m for m in previa.modificadas if m.antes.tipo == "INSERT")
        antes, depois = (_xy(m.antes)[0] - 0.5, _xy(m.antes)[1] - 0.5, _xy(m.antes)[0] + 0.5, _xy(m.antes)[1] + 0.5), _caixa_depois(m)
        if _dist_caixas(depois, zona) <= _dist_caixas(antes, zona) + 0.3:
            return False, f"não se afastou da zona Vagas ({_dist_caixas(antes, zona):.1f} -> {_dist_caixas(depois, zona):.1f} m)"
        return True, nota + f" ({_dist_caixas(antes, zona):.1f} -> {_dist_caixas(depois, zona):.1f} m)"

    await _caso(projeto_espacial, provedor, "val_mapa_afasta_das_vagas",
                NovoPedido(texto="afasta essa caixa das vagas", marcacoes=[MARC_CX]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_val_mapa_tomada_na_cozinha_sem_marcacao(projeto_real, provedor):
    mapa = _mapa_do_projeto(projeto_real)
    cozinha = next(z for z in mapa.zonas if z.nome == "Cozinha")

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        adicionadas = [op for op in proposta.operacoes if op.op == "adicionar"]
        if len(adicionadas) != 1 or len(proposta.operacoes) != 1:
            return False, f"esperava 1 inserção só, veio {len(adicionadas)} de {len(proposta.operacoes)} operações"
        ent = adicionadas[0].entidade
        if not (ent.tipo == "INSERT" and ent.bloco and ent.bloco.nome == "TUG" and ent.camada == "ELE-TOMADA"):
            return False, f"inserção errada: {ent.tipo} {ent.bloco and ent.bloco.nome} {ent.camada}"
        x, y = ent.geometria["ponto"][:2]
        x0, y0, x1, y1 = cozinha.caixa
        if not (x0 - 0.1 <= x <= x1 + 0.1 and y0 - 0.1 <= y <= y1 + 0.1):
            return False, f"fora da cozinha: ({x:.2f}, {y:.2f})"
        return True, f"TUG na cozinha em ({x:.2f}, {y:.2f})"

    await _caso(projeto_real, provedor, "val_mapa_tomada_na_cozinha",
                NovoPedido(texto="poe uma tomada na cozinha perto da porta"), criterio)
