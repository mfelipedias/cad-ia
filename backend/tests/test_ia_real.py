"""Banco de pedidos de referência da IA, com provedores REAIS (Fase 0 do docs/plano-eficiencia.md).

Não roda por padrão (gasta a assinatura do Claude / ocupa o modelo local). Para rodar:

    cd backend
    CAD_IA_TESTE_IA_REAL=local  uv run pytest tests/test_ia_real.py -s
    CAD_IA_TESTE_IA_REAL=claude uv run pytest tests/test_ia_real.py -s -k tug   # 1 chamada ao Claude

Gravar as linhas em tests/saida/banco-<provedor>-<data>.jsonl (para comparar fases):

    CAD_IA_BANCO_GRAVAR=1 CAD_IA_TESTE_IA_REAL=local uv run pytest tests/test_ia_real.py -s

Cada caso tem um critério automático de acerto (sobre a prévia da proposta, comparada com o que o
desenho original pede) e imprime uma linha de tabela:

    BANCO | caso | provedor | idas | entrada (cache) | saída | ferramentas | segundos | acertou

Os casos "grande" usam amostras/sintetica/planta-grande.dxf (gerada por gerar.py, ~20 mil
entidades); sem o arquivo, são pulados. `CAD_IA_BANCO_PRAZO` (padrão 600 s) limita cada pedido.
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
from datetime import date
from pathlib import Path

import pytest

from cad_ia import config
from cad_ia.modelos import Marcacao, NovoPedido

PROVEDORES = [p for p in os.environ.get("CAD_IA_TESTE_IA_REAL", "").split(",") if p]
AMOSTRA = config.AMOSTRAS / "sintetica" / "planta-eletrica.dxf"
AMOSTRA_GRANDE = config.AMOSTRAS / "sintetica" / "planta-grande.dxf"
GRAVAR = os.environ.get("CAD_IA_BANCO_GRAVAR") == "1"
PRAZO_S = float(os.environ.get("CAD_IA_BANCO_PRAZO", "600"))
PASTA_SAIDA = Path(__file__).parent / "saida"
# o banco de validação (test_ia_real_validacao.py) troca o prefixo para não misturar as linhas; ROTULO
# identifica a rodada (ex.: "inicial-r1") e entra no nome do arquivo
PREFIXO_SAIDA = "banco"
ROTULO = os.environ.get("CAD_IA_BANCO_ROTULO", "")

NUCLEO_PRONTO = importlib.util.find_spec("cad_ia.ferramentas_cad.cad") is not None

pytestmark = [
    pytest.mark.skipif(not PROVEDORES, reason="defina CAD_IA_TESTE_IA_REAL=local|claude"),
    pytest.mark.skipif(not AMOSTRA.is_file(), reason="amostra sintética ausente"),
    pytest.mark.skipif(not NUCLEO_PRONTO, reason="ferramentas do núcleo (ferramentas_cad/cad.py) ausentes"),
]


def _importar(amostra: Path, tmp_path, monkeypatch):
    monkeypatch.setenv("CAD_IA_DADOS", str(tmp_path))
    monkeypatch.setattr(config, "DADOS", tmp_path)
    from cad_ia import documento
    from cad_ia.armazenamento import importar_projeto

    if hasattr(documento, "limpar_cache"):
        documento.limpar_cache()
    projeto = importar_projeto(amostra, amostra.name, nome="Apartamento sintético")
    if os.environ.get("CAD_IA_BANCO_MAPA", "1") != "0":  # como em produção: todo projeto tem o mapa determinístico (sem IA)
        from cad_ia.mapa_projeto import servico as mapa

        mapa.iniciar(projeto.id, so_deterministico=True)
    return projeto


@pytest.fixture
def projeto_real(tmp_path, monkeypatch):
    return _importar(AMOSTRA, tmp_path, monkeypatch)


@pytest.fixture
def projeto_grande(tmp_path, monkeypatch):
    if not AMOSTRA_GRANDE.is_file():
        pytest.skip("planta-grande.dxf ausente (cd backend && uv run python ../amostras/sintetica/gerar.py)")
    return _importar(AMOSTRA_GRANDE, tmp_path, monkeypatch)


# ---------------------------------------------------------------- execução e registro


async def _rodar(projeto, provedor: str, novo: NovoPedido, prazo: float = PRAZO_S):
    from cad_ia.armazenamento import obter_proposta
    from cad_ia.ia.orquestrador import Orquestrador
    from cad_ia.ia.pedidos import ler_eventos

    orq = Orquestrador(prazo_s=prazo)
    novo.provedor = provedor
    disp = await orq.provedores()[provedor].disponibilidade()
    if not disp.disponivel:
        pytest.skip(f"{provedor} indisponível: {disp.detalhe}")
    t0 = time.monotonic()
    pedido = orq.iniciar(projeto.id, novo)
    final = await orq.aguardar(pedido.id, timeout=prazo + 30)
    dt = time.monotonic() - t0
    eventos = ler_eventos(projeto.id, pedido.id)
    ferramentas = [e["dados"]["nome"] for e in eventos if e["tipo"] == "ferramenta"]
    proposta = obter_proposta(final.proposta_id) if final.proposta_id else None
    print(f"\n=== {provedor} · {dt:.0f} s · {len(ferramentas)} ferramentas: {', '.join(ferramentas)}")
    print(f"status={final.status} erro={final.erro}\nresposta: {final.resposta}")
    print(f"USO {provedor}: {json.dumps(final.uso, ensure_ascii=False)} · {dt:.1f} s")
    if proposta:
        for op in proposta.operacoes[:6]:
            print("  op:", json.dumps(op.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False)[:300])
        if len(proposta.operacoes) > 6:
            print(f"  … {len(proposta.operacoes)} operações")
        if proposta.avisos:
            print("  avisos:", proposta.avisos)
    return final, proposta, dt, ferramentas


def _registrar(caso: str, provedor: str, final, dt: float, ferramentas: list[str], ok: bool, nota: str) -> None:
    uso = final.uso or {}
    linha = {
        "caso": caso,
        "provedor": provedor,
        "idas": uso.get("chamadas_modelo", 0),
        "entrada": uso.get("entrada", 0),
        "entrada_cache": uso.get("entrada_cache", 0),
        "saida": uso.get("saida", 0),
        "ferramentas": uso.get("ferramentas", len(ferramentas)),
        "segundos": round(dt, 1),
        "acertou": ok,
        "status": final.status,
        "modo": uso.get("modo"),
        "escalou": bool(uso.get("escalou")),
        "nivel": uso.get("nivel"),
        "atalho": uso.get("atalho"),
        "etapas": uso.get("etapas"),
        "nomes_ferramentas": ferramentas,
        "nota": nota,
        "uso": uso,
    }
    print(
        f"BANCO | {caso} | {provedor} | {linha['idas']} idas | {linha['entrada']} ({linha['entrada_cache']}) ent. | "
        f"{linha['saida']} saída | {linha['ferramentas']} ferr. [{','.join(ferramentas)}] | nível {linha['nivel']} modo {linha['modo']}{' (escalou)' if linha['escalou'] else ''} | {dt:.1f} s | {'ACERTOU' if ok else 'ERROU'} {nota}"
    )
    if GRAVAR:
        PASTA_SAIDA.mkdir(exist_ok=True)
        nome = "-".join(x for x in (PREFIXO_SAIDA, provedor, ROTULO, date.today().isoformat()) if x)
        with (PASTA_SAIDA / f"{nome}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")


async def _caso(projeto, provedor: str, caso: str, novo: NovoPedido, criterio):
    """Roda o pedido, avalia `criterio(projeto, final, proposta, previa) -> (ok, nota)`, registra a linha."""
    from cad_ia.alteracoes import calcular_previa

    final, proposta, dt, ferramentas = await _rodar(projeto, provedor, novo)
    previa = None
    if proposta is not None:
        try:
            previa = calcular_previa(proposta)
        except Exception as e:  # noqa: BLE001
            previa = None
            print("  prévia falhou:", repr(e))
    if final.status != "concluido":
        ok, nota = False, f"status {final.status}: {final.erro}"
    else:
        try:
            ok, nota = criterio(projeto, final, proposta, previa)
        except Exception as e:  # noqa: BLE001 - critério que quebra = não acertou
            ok, nota = False, f"critério falhou: {type(e).__name__}: {e}"
    _registrar(caso, provedor, final, dt, ferramentas, ok, nota)
    assert ok, nota
    return final, proposta, previa


# ---------------------------------------------------------------- oráculos (sobre o desenho original)


def _doc(projeto):
    from cad_ia.documento import abrir_documento

    return abrir_documento(projeto.id)


def _retangulo(x0, y0, x1, y1, id_="m1") -> Marcacao:
    return Marcacao(id=id_, tipo="retangulo", pontos=[(x0, y0), (x1, y1)])


def _dentro(projeto, marc: Marcacao) -> list:
    """Entidades inteiras dentro da marcação (a regra de janela do CAD, a mesma do pré-selecionar)."""
    from cad_ia.ia.contexto import preselecionar

    doc = _doc(projeto)
    pre = preselecionar(doc, [marc])
    return [doc.entidade(h) for h in (pre[0].handles if pre else [])]


def _blocos_dentro(projeto, marc: Marcacao, bloco: str) -> list:
    return [e for e in _dentro(projeto, marc) if e.tipo == "INSERT" and e.bloco and e.bloco.nome == bloco]


def _tugs_no_desenho(projeto_id):
    from cad_ia.documento import abrir_documento

    doc = abrir_documento(projeto_id)
    return {e.handle: e for e in doc.buscar(bloco="TUG", limite=500)}


def _so_mudou(previa, modificadas=None, removidas=None, adicionadas=None) -> bool:
    """None = tanto faz; senão, a contagem tem de bater."""
    return all(
        esperado is None or len(real) == esperado
        for real, esperado in ((previa.modificadas, modificadas), (previa.removidas, removidas), (previa.adicionadas, adicionadas))
    )


def _xy(e) -> tuple[float, float]:
    return tuple(e.geometria["ponto"][:2])  # type: ignore[return-value]


def _comparar_conjuntos(real: set, esperado: set, rotulo: str) -> tuple[bool, str]:
    if real == esperado:
        return True, f"{len(real)} {rotulo}"
    return False, f"{rotulo}: faltou {len(esperado - real)}, sobrou {len(real - esperado)} (esperado {len(esperado)})"


# ---------------------------------------------------------------- casos já existentes


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_tug_circuito_3_na_parede(projeto_real, provedor):
    """Retângulo na parede leste da sala (x=5,5; y 0,3–1,1): adicionar 1 TUG do circuito 3."""

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        adicionadas = [op for op in proposta.operacoes if op.op == "adicionar"]
        if len(adicionadas) != 1:
            return False, f"esperava 1 inserção, veio {len(adicionadas)}"
        ent = adicionadas[0].entidade
        if not (ent.tipo == "INSERT" and ent.bloco and ent.bloco.nome == "TUG" and ent.camada == "ELE-TOMADA"):
            return False, f"inserção errada: {ent.tipo} {ent.bloco and ent.bloco.nome} {ent.camada}"
        if ent.bloco.atributos.get("CIRCUITO") != "3":
            return False, f"circuito {ent.bloco.atributos.get('CIRCUITO')}"
        x, y = ent.geometria["ponto"][:2]
        if not (5.0 <= x <= 5.6 and 0.2 <= y <= 1.2):
            return False, f"fora da parede marcada: ({x:.2f}, {y:.2f})"
        return True, f"TUG em ({x:.2f}, {y:.2f})"

    await _caso(
        projeto_real, provedor, "inserir_tug_parede",
        NovoPedido(texto="adicione uma TUG do circuito 3 nesta parede", marcacoes=[_retangulo(5.15, 0.3, 5.6, 1.1)]),
        criterio,
    )


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_tomadas_para_circuito_5(projeto_real, provedor):
    """Retângulo no canto leste do quarto 2: as 2 TUGs do circuito 6 passam para o circuito 5."""
    tugs = _tugs_no_desenho(projeto_real.id)
    alvo = {h for h, e in tugs.items() if 8.7 <= e.geometria["ponto"][0] <= 10.1 and 5.7 <= e.geometria["ponto"][1] <= 9.0}
    assert len(alvo) == 2

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        mudados = {op.handle: op.alteracoes["atributos"].get("CIRCUITO")
                   for op in proposta.operacoes if op.op == "modificar" and "atributos" in op.alteracoes}
        if set(mudados) != alvo:
            return False, f"mudou {sorted(mudados)}, esperado {sorted(alvo)}"
        if any(v != "5" for v in mudados.values()):
            return False, f"valores {mudados}"
        if [op for op in proposta.operacoes if op.op in ("remover", "adicionar")]:
            return False, "adicionou/removeu algo"
        return True, f"{len(mudados)} TUGs"

    await _caso(
        projeto_real, provedor, "atributo_circuito_2_tomadas",
        NovoPedido(texto="mude estas tomadas para o circuito 5", marcacoes=[_retangulo(8.7, 5.7, 10.1, 9.0)]),
        criterio,
    )


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_script_troca_secao_nos_textos(projeto_real, provedor):
    """Edição repetitiva (≈10 textos): '#2,5' → '#4,0' em todos os textos."""
    import ezdxf

    from cad_ia.armazenamento import caminho_versao

    origem = caminho_versao(projeto_real.id, projeto_real.versao_atual)
    esperado = {e.dxf.handle for e in ezdxf.readfile(origem).modelspace().query("TEXT") if "#2,5" in e.dxf.text}
    assert esperado

    def criterio(projeto, final, proposta, previa):
        if proposta is None or previa is None:
            return False, "não gerou proposta"
        feitos = {m.antes.handle for m in previa.modificadas
                  if "#2,5" in str(m.antes.geometria.get("texto")) and "#2,5" not in str(m.depois.geometria.get("texto"))
                  and "#4,0" in str(m.depois.geometria.get("texto"))}
        ok, nota = _comparar_conjuntos(feitos, esperado, "textos trocados")
        extras = len(previa.modificadas) - len(feitos)
        return ok and not previa.removidas and not previa.adicionadas, nota + (f"; {extras} outras mudanças" if extras else "")

    await _caso(
        projeto_real, provedor, "texto_lote_secao",
        NovoPedido(texto="em todos os textos da planta que indicam a seção do condutor, troque #2,5 por #4,0 (ex.: '1-3 #2,5' vira '1-3 #4,0')"),
        criterio,
    )


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_apague_isso(projeto_real, provedor):
    """"apague isso" + retângulo em volta da TUG 179 (8,8; 0,25): remove só ela (atalho sem IA)."""

    def criterio(projeto, final, proposta, previa):
        if proposta is None:
            return False, "não gerou proposta"
        removidos = {op.handle for op in proposta.operacoes if op.op == "remover"}
        return removidos == {"179"}, f"removeu {sorted(removidos)}"

    await _caso(projeto_real, provedor, "apagar_isso_atalho",
                NovoPedido(texto="apague isso", marcacoes=[_retangulo(8.6, 0.12, 9.3, 0.6)]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_mover_tomada(projeto_real, provedor):
    """Círculo na TUG 165 (4,5; 0,25): mover 30 cm para a direita (desenho em metros)."""
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(4.5, 0.25), (4.75, 0.25)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mudou = {m.antes.handle: m for m in previa.modificadas}
        if set(mudou) != {"165"}:
            return False, f"mudou {sorted(mudou)}"
        dx = mudou["165"].depois.geometria["ponto"][0] - mudou["165"].antes.geometria["ponto"][0]
        return abs(dx - 0.3) < 1e-6 and not previa.adicionadas and not previa.removidas, f"dx={dx:.4f}"

    await _caso(projeto_real, provedor, "mover_distancia_tomada",
                NovoPedido(texto="mova esta tomada 30 cm para a direita", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- casos novos: apagar


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_apagar_area_grande(projeto_grande, provedor):
    """Apartamento inteiro da planta grande (centenas de entidades): apagar tudo dentro do retângulo."""
    marc = _retangulo(-0.3, -0.3, 10.3, 9.3)
    esperado = {e.handle for e in _dentro(projeto_grande, marc)}
    assert len(esperado) >= 100, len(esperado)

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({e.handle for e in previa.removidas}, esperado, "removidas")
        return ok and _so_mudou(previa, modificadas=0, adicionadas=0), nota

    await _caso(projeto_grande, provedor, "apagar_area_centenas",
                NovoPedido(texto="apague tudo dentro do retângulo", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_apagar_so_textos_na_area(projeto_real, provedor):
    marc = _retangulo(-0.3, -0.3, 10.3, 5.0)
    esperado = {e.handle for e in _dentro(projeto_real, marc) if e.tipo in ("TEXT", "MTEXT")}
    assert esperado

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({e.handle for e in previa.removidas}, esperado, "textos removidos")
        return ok and _so_mudou(previa, modificadas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "apagar_tipo_na_area",
                NovoPedido(texto="apague só os textos dentro do retângulo", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_apagar_camada_na_area(projeto_real, provedor):
    marc = _retangulo(-0.3, -0.3, 10.3, 5.0)
    esperado = {e.handle for e in _dentro(projeto_real, marc) if e.camada == "ELE-ELETRODUTO"}
    assert esperado

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({e.handle for e in previa.removidas}, esperado, "removidas na camada")
        return ok and _so_mudou(previa, modificadas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "apagar_camada_na_area",
                NovoPedido(texto="apague só o que está na camada ELE-ELETRODUTO dentro do retângulo", marcacoes=[marc]), criterio)


# ---------------------------------------------------------------- mover, copiar, camada, atributo


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_mover_pontos_de_luz_50cm(projeto_real, provedor):
    marc = _retangulo(-0.2, -0.2, 10.2, 4.4)
    esperado = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "PONTO_LUZ")}
    assert len(esperado) == 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(esperado):
            return False, f"mudou {sorted(mud)}, esperado {sorted(esperado)}"
        for h, m in mud.items():
            x, y = _xy(m.depois)
            if abs(x - esperado[h][0]) > 0.01 or abs(y - esperado[h][1] - 0.5) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f}) em vez de +0,5 em y"
        return _so_mudou(previa, removidas=0, adicionadas=0), "3 pontos de luz +0,5 m"

    await _caso(projeto_real, provedor, "mover_distancia_lote",
                NovoPedido(texto="mova os pontos de luz deste retângulo 50 cm para cima", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_mover_com_seta(projeto_real, provedor):
    seta = Marcacao(id="m1", tipo="seta", pontos=[(4.5, 0.25), (4.5, 1.25)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        if len(previa.modificadas) != 1:
            return False, f"{len(previa.modificadas)} modificadas"
        m = previa.modificadas[0]
        x, y = _xy(m.depois)
        ok = m.antes.bloco and m.antes.bloco.nome == "TUG" and abs(x - 4.5) < 0.02 and abs(y - 1.25) < 0.02
        return bool(ok) and _so_mudou(previa, removidas=0, adicionadas=0), f"TUG foi para ({x:.3f}, {y:.3f})"

    await _caso(projeto_real, provedor, "mover_com_seta",
                NovoPedido(texto="mova esta tomada até onde a seta aponta", marcacoes=[seta]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_copiar_tomada(projeto_real, provedor):
    marc = Marcacao(id="m1", tipo="circulo", pontos=[(9.0, 4.75), (9.25, 4.75)])

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        if len(previa.adicionadas) != 1:
            return False, f"{len(previa.adicionadas)} adicionadas"
        n = previa.adicionadas[0]
        x, y = _xy(n)
        ok = n.tipo == "INSERT" and n.bloco and n.bloco.nome == "TUG" and abs(x - 8.0) < 0.02 and abs(y - 4.75) < 0.02
        return bool(ok) and _so_mudou(previa, modificadas=0, removidas=0), f"cópia em ({x:.3f}, {y:.3f})"

    await _caso(projeto_real, provedor, "copiar",
                NovoPedido(texto="copie esta tomada 1 metro para a esquerda", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_trocar_camada(projeto_real, provedor):
    marc = _retangulo(8.7, 5.7, 10.1, 9.0)
    esperado = {h for h, e in _tugs_no_desenho(projeto_real.id).items()
                if 8.7 <= e.geometria["ponto"][0] <= 10.1 and 5.7 <= e.geometria["ponto"][1] <= 9.0}
    assert len(esperado) == 2

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        ok, nota = _comparar_conjuntos({m.antes.handle for m in previa.modificadas}, esperado, "tomadas")
        if any(m.depois.camada != "ELE-TUE" for m in previa.modificadas):
            return False, "camada final diferente de ELE-TUE"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "trocar_camada",
                NovoPedido(texto="passe as tomadas desta área para a camada ELE-TUE", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_atributo_varias_tomadas(projeto_real, provedor):
    marc = _retangulo(5.6, -0.2, 10.3, 3.0)  # cozinha: 4 TUGs
    # pelo ponto de inserção (a caixa de uma TUG girada com atributos pode passar da borda da janela)
    tomadas = {h: e for h, e in _tugs_no_desenho(projeto_real.id).items()
               if 5.6 <= e.geometria["ponto"][0] <= 10.3 and -0.2 <= e.geometria["ponto"][1] <= 3.0}
    assert len(tomadas) >= 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), set(tomadas), "tomadas")
        for h, m in mud.items():
            if m.depois.bloco.atributos.get("POTENCIA") != "200VA":
                return False, f"{h}: POTENCIA={m.depois.bloco.atributos.get('POTENCIA')}"
            if m.depois.bloco.atributos.get("CIRCUITO") != tomadas.get(h, m.antes).bloco.atributos.get("CIRCUITO"):
                return False, f"{h}: o circuito mudou"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "atributo_lote_potencia",
                NovoPedido(texto="mude a potência destas tomadas para 200VA", marcacoes=[marc]), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_texto_em_lote(projeto_real, provedor):
    import ezdxf

    from cad_ia.armazenamento import caminho_versao

    origem = caminho_versao(projeto_real.id, projeto_real.versao_atual)
    esperado = {e.dxf.handle for e in ezdxf.readfile(origem).modelspace().query("TEXT") if "PD = 2,70 m" in e.dxf.text}
    assert esperado

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        feitos = {m.antes.handle for m in previa.modificadas if "PD = 2,80 m" in str(m.depois.geometria.get("texto"))}
        ok, nota = _comparar_conjuntos(feitos, esperado, "textos trocados")
        return ok and _so_mudou(previa, removidas=0, adicionadas=0) and len(previa.modificadas) == len(esperado), nota

    await _caso(projeto_real, provedor, "texto_lote_pe_direito",
                NovoPedido(texto="troque 'PD = 2,70 m' por 'PD = 2,80 m' em todos os textos do desenho"), criterio)


# ---------------------------------------------------------------- geometria de grupo


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_aproximar_com_folga(projeto_real, provedor):
    """3 pontos de luz do quarto (y=7,25) vão para 1 m da parede de cima (eixo y=9): y final ≈ 8,0
    (aceita de 7,85 a 8,05: a folga pode ser contada do eixo ou da face da parede)."""
    marc = _retangulo(1.5, 6.8, 8.8, 7.7)
    esperado = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "PONTO_LUZ")}
    assert len(esperado) == 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas}
        if set(mud) != set(esperado):
            return False, f"mudou {sorted(mud)}, esperado {sorted(esperado)}"
        ys = []
        for h, m in mud.items():
            x, y = _xy(m.depois)
            ys.append(y)
            if abs(x - esperado[h][0]) > 0.01 or not 7.85 <= y <= 8.05:
                return False, f"{h}: ({x:.3f}, {y:.3f})"
        return _so_mudou(previa, removidas=0, adicionadas=0), f"y = {', '.join(f'{y:.3f}' for y in ys)}"

    await _caso(projeto_real, provedor, "aproximar_grupo_com_folga",
                NovoPedido(texto="aproxime estes pontos de luz da parede de cima (y = 9), deixando 1 m de folga", marcacoes=[marc]),
                criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_alinhar_itens(projeto_real, provedor):
    """3 pontos de luz (y 2,25 / 1,5 / 3,75) numa região com outros símbolos: alinhar pelo y do mais à esquerda."""
    marc = _retangulo(2.4, 1.2, 8.1, 4.0)
    luzes = {e.handle: _xy(e) for e in _blocos_dentro(projeto_real, marc, "PONTO_LUZ")}
    assert len(luzes) == 3

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta"
        mud = {m.antes.handle: m for m in previa.modificadas if m.antes.tipo == "INSERT"}
        if not set(mud) <= set(luzes) or [m for m in previa.modificadas if m.antes.tipo != "INSERT"]:
            return False, f"mexeu no que não devia: {sorted(mud)}"
        for h, (x0, y0) in luzes.items():
            x, y = _xy(mud[h].depois) if h in mud else (x0, y0)
            if abs(x - x0) > 0.01 or abs(y - 2.25) > 0.01:
                return False, f"{h}: ({x:.3f}, {y:.3f})"
        return _so_mudou(previa, removidas=0, adicionadas=0), "3 pontos de luz em y=2,25"

    await _caso(projeto_real, provedor, "alinhar_itens",
                NovoPedido(texto="alinhe estes três pontos de luz na mesma linha horizontal do que está mais à esquerda", marcacoes=[marc]),
                criterio)


# ---------------------------------------------------------------- conversa


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_pedido_ambiguo_pergunta(projeto_real, provedor):
    def criterio(projeto, final, proposta, previa):
        if proposta is not None:
            return False, f"gerou proposta com {len(proposta.operacoes)} operações"
        return "?" in (final.resposta or ""), "perguntou" if "?" in (final.resposta or "") else "não perguntou"

    await _caso(projeto_real, provedor, "ambiguo_pergunta", NovoPedido(texto="deixe isso mais bonito"), criterio)


@pytest.mark.parametrize("provedor", PROVEDORES)
async def test_real_continuacao_sim_pode(projeto_real, provedor):
    """Conversa semeada: a IA perguntou se podia mudar as 6 TUGs do circuito 6 para 200VA; o pedido é só 'sim, pode'."""
    import ezdxf

    from cad_ia.armazenamento import anexar_conversa, caminho_versao

    origem = caminho_versao(projeto_real.id, projeto_real.versao_atual)
    esperado = set()
    for e in ezdxf.readfile(origem).modelspace().query("INSERT"):
        if e.dxf.name == "TUG" and any(a.dxf.tag == "CIRCUITO" and a.dxf.text == "6" for a in e.attribs):
            esperado.add(e.dxf.handle)
    assert len(esperado) == 6
    agora = "2026-12-14T12:00:00+00:00"
    anexar_conversa(projeto_real.id, {"tipo": "pedido", "papel": "usuario", "pedido_id": "seed1", "em": agora,
                                      "texto": "troque a potência das tomadas do circuito 6", "marcacoes": []})
    anexar_conversa(projeto_real.id, {"tipo": "resposta", "papel": "ia", "pedido_id": "seed1", "status": "concluido",
                                      "em": agora, "proposta_id": None,
                                      "texto": "Achei 6 tomadas no circuito 6, todas com 100VA. Para qual valor devo mudar? "
                                               "Se quiser 200VA nas 6, é só confirmar."})
    anexar_conversa(projeto_real.id, {"tipo": "pedido", "papel": "usuario", "pedido_id": "seed2", "em": agora,
                                      "texto": "200VA nas 6", "marcacoes": []})
    anexar_conversa(projeto_real.id, {"tipo": "resposta", "papel": "ia", "pedido_id": "seed2", "status": "concluido",
                                      "em": agora, "proposta_id": None,
                                      "texto": "Entendi: mudar a POTENCIA das 6 TUGs do circuito 6 para 200VA. Posso gerar a proposta?"})

    def criterio(projeto, final, proposta, previa):
        if previa is None:
            return False, "não gerou proposta (voltou a perguntar?)"
        mud = {m.antes.handle: m for m in previa.modificadas}
        ok, nota = _comparar_conjuntos(set(mud), esperado, "tomadas")
        if any(m.depois.bloco.atributos.get("POTENCIA") != "200VA" for m in mud.values()):
            return False, "POTENCIA diferente de 200VA"
        return ok and _so_mudou(previa, removidas=0, adicionadas=0), nota

    await _caso(projeto_real, provedor, "continuacao_sim_pode", NovoPedido(texto="sim, pode"), criterio)
