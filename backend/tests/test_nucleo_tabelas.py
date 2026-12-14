"""OpScript no núcleo (prévia por diferença, tabelas, aceite) e as ferramentas de organização
(camadas, blocos, estilos, purge, contagem). O sandbox real é de outro módulo: aqui um executor
falso roda o código no próprio processo, com a mesma interface de `cad_ia.script.executar_script`."""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import (
    aceitar_proposta,
    calcular_previa,
    concluir_rascunho,
    criar_proposta,
    limpar_cache_scripts,
    scripts_prontos as sp,
    simular,
)
from cad_ia.armazenamento import ErroEntrada
from cad_ia.documento import abrir_documento
from cad_ia.ferramentas_cad.registro import Contexto, ErroFerramenta, carregar_ferramentas
from cad_ia.modelos import OpRemover, OpScript


@dataclass
class _Resultado:
    ok: bool
    saida: str = ""
    erro: str | None = None


@pytest.fixture(autouse=True)
def executor_falso(monkeypatch):
    import cad_ia.script as modulo

    chamadas = []

    def executar(origem, codigo, destino, timeout=60):
        chamadas.append(codigo)
        doc = ezdxf.readfile(origem)
        saida = io.StringIO()
        try:
            with contextlib.redirect_stdout(saida):
                exec(compile(codigo, "<script>", "exec"), {"doc": doc, "msp": doc.modelspace(), "ezdxf": ezdxf})
        except Exception as e:  # noqa: BLE001
            return _Resultado(ok=False, saida=saida.getvalue(), erro=f"{type(e).__name__}: {e}")
        if destino is not None:
            doc.saveas(destino)
        return _Resultado(ok=True, saida=saida.getvalue())

    monkeypatch.setattr(modulo, "executar_script", executar)
    limpar_cache_scripts()
    yield chamadas
    limpar_cache_scripts()


@pytest.fixture
def ctx(projeto):
    return Contexto(projeto_id=projeto.id, versao_base=1, rascunho=arm.nova_proposta(projeto.id, "teste"), extras={})


@pytest.fixture
def F():
    reg = carregar_ferramentas()

    def chamar(ctx, nome, **args):
        return reg[nome].chamar(ctx, args)

    return chamar


def _aceitar(ctx):
    return aceitar_proposta(concluir_rascunho(ctx.rascunho).id)


# ---------------------------------------------------------------- OpScript no núcleo


def test_script_previa_por_diferenca_e_aceite(projeto, achar):
    doc = abrir_documento(projeto.id, 1)
    texto = achar(doc, "TEXT", "TEXTOS")
    linha = achar(doc, "LINE", "ELETRODUTOS")
    codigo = (
        f"msp.delete_entity(doc.entitydb['{texto}'])\n"
        f"doc.entitydb['{linha}'].dxf.color = 1\n"
        "msp.add_circle((50, 50), 1, dxfattribs={'layer': 'NOVA'})\n"
        "doc.layers.add('NOVA', color=3)\n"
        "print('feito')\n"
    )
    prop = criar_proposta(projeto.id, "script", [OpScript(codigo=codigo, descricao="teste")])
    p = prop.previa
    assert [e.tipo for e in p.adicionadas] == ["CIRCLE"]
    assert [e.handle for e in p.removidas] == [texto]
    assert [m.depois.handle for m in p.modificadas] == [linha] and p.modificadas[0].depois.cor == 1
    assert any("camada criada(s): NOVA" in t for t in p.tabelas)
    assert any("saída do script: feito" in a for a in prop.avisos)
    prop, versao = aceitar_proposta(prop.id)
    doc2 = abrir_documento(projeto.id, versao.numero)
    assert not doc2.tem(texto) and doc2.entidade_dxf(linha).dxf.color == 1 and "NOVA" in doc2.doc.layers


def test_script_tem_de_ser_unica_operacao(projeto, achar):
    doc = abrir_documento(projeto.id, 1)
    with pytest.raises(ErroEntrada, match="ÚNICA"):
        criar_proposta(projeto.id, "x", [OpScript(codigo="pass"), OpRemover(handle=achar(doc, "LINE"))])


def test_script_com_erro_vira_erro_claro(projeto):
    with pytest.raises(ErroEntrada, match="o script falhou: ZeroDivisionError"):
        criar_proposta(projeto.id, "x", [OpScript(codigo="1/0")])


def test_roundtrip_sem_mudanca_nao_marca_nada(projeto):
    prop = criar_proposta(projeto.id, "nada", [OpScript(codigo="pass")])
    p = prop.previa
    assert not p.adicionadas and not p.removidas and not p.modificadas and not p.tabelas
    assert any("não mudou nada" in a for a in prop.avisos)


def test_previa_tabelas_e_indiretas(projeto):
    # cor da camada TOMADAS muda (inserções ByLayer mudam de aparência) e bloco LUMINARIA é redefinido
    codigo = (
        "doc.layers.get('TOMADAS').color = 6\n"
        "doc.blocks.get('LUMINARIA').add_circle((0, 0), 0.3)\n"
        "doc.styles.add('NOVO', font='arial.ttf')\n"
    )
    p = calcular_previa(criar_proposta(projeto.id, "t", [OpScript(codigo=codigo)]))
    texto = "\n".join(p.tabelas)
    assert "camada alterada: TOMADAS (cor 1 → 6)" in texto
    assert "bloco(s) redefinido(s): LUMINARIA" in texto
    assert "estilo de texto criado(s): NOVO" in texto
    doc = abrir_documento(projeto.id, 1)
    mods = {m.depois.handle for m in p.modificadas}
    tomadas = {e.dxf.handle for e in doc.msp.query("INSERT[name=='TOMADA']")}
    lums = {e.dxf.handle for e in doc.msp.query("INSERT[name=='LUMINARIA']")}
    assert tomadas <= mods and lums <= mods
    assert not p.adicionadas and not p.removidas


# ---------------------------------------------------------------- camadas


def test_renomear_camada(ctx, F, executor_falso):
    r = F(ctx, "renomear_camada", de="tomadas", para="ELE-TOMADAS")
    assert "camada renomeada: TOMADAS → ELE-TOMADAS" in r["previa"]["tabelas"]
    assert r["previa"]["modificadas"] == 8  # as 8 tomadas mudam de camada
    with pytest.raises(ErroFerramenta, match="mesclar"):
        F(ctx, "renomear_camada", de="TEXTOS", para="paredes")
    with pytest.raises(ErroFerramenta, match="inexistente"):
        F(ctx, "renomear_camada", de="NAO_EXISTE", para="X")
    _prop, versao = _aceitar(ctx)
    doc = abrir_documento(ctx.projeto_id, versao.numero)
    assert "ELE-TOMADAS" in doc.doc.layers and "TOMADAS" not in doc.doc.layers
    assert {e.dxf.layer for e in doc.msp.query("INSERT[name=='TOMADA']")} == {"ELE-TOMADAS"}


def test_varias_mudancas_de_tabela_juntam_no_mesmo_script(ctx, F, achar):
    F(ctx, "renomear_camada", de="TEXTOS", para="TXT")
    F(ctx, "propriedades_camada", camada="PAREDES", cor=8, travada=True)
    assert len(ctx.rascunho.operacoes) == 1
    assert "Renomear camada TEXTOS → TXT; Camada PAREDES" in ctx.rascunho.operacoes[0].descricao
    with pytest.raises(ErroFerramenta, match="proposta só dela"):
        ctx2 = Contexto(projeto_id=ctx.projeto_id, versao_base=1, rascunho=arm.nova_proposta(ctx.projeto_id), extras={})
        F(ctx2, "apagar", handles=[achar(abrir_documento(ctx.projeto_id, 1), "LINE")])
        F(ctx2, "renomear_camada", de="TEXTOS", para="TXT")
    _prop, versao = _aceitar(ctx)
    c = abrir_documento(ctx.projeto_id, versao.numero).doc.layers.get("PAREDES")
    assert c.color == 8 and c.is_locked()


def test_mesclar_e_apagar_camada(ctx, F):
    with pytest.raises(ErroFerramenta, match="mover_para"):
        F(ctx, "apagar_camada", camada="QUADRO")
    F(ctx, "mesclar_camadas", origens=["TOMADAS", "ILUMINACAO"], destino="ELETRICA")
    F(ctx, "apagar_camada", camada="QUADRO", mover_para="ELETRICA")
    _prop, versao = _aceitar(ctx)
    doc = abrir_documento(ctx.projeto_id, versao.numero)
    nomes = {c.dxf.name for c in doc.doc.layers}
    assert {"TOMADAS", "ILUMINACAO", "QUADRO"}.isdisjoint(nomes) and "ELETRICA" in nomes
    assert {e.dxf.layer for e in doc.msp.query("INSERT")} == {"ELETRICA"}


# ---------------------------------------------------------------- blocos e purge


def test_renomear_e_substituir_bloco(ctx, F):
    F(ctx, "substituir_bloco", de="INTERRUPTOR", para="LUMINARIA")
    F(ctx, "renomear_bloco", de="TOMADA", para="TUG")
    _prop, versao = _aceitar(ctx)
    doc = abrir_documento(ctx.projeto_id, versao.numero)
    assert not doc.msp.query("INSERT[name=='INTERRUPTOR']")
    assert len(doc.msp.query("INSERT[name=='TUG']")) == 8 and "TOMADA" not in doc.doc.blocks
    trocados = [e for e in doc.msp.query("INSERT[name=='LUMINARIA']") if e.dxf.layer == "ILUMINACAO" and e.dxf.rotation == 90]
    assert len(trocados) == 4
    assert all(e.get_attrib_text("COMANDO") == "a" and e.get_attrib_text("CIRCUITO") == "2" for e in trocados)


def test_limpar_nao_usados(ctx, F, projeto):
    r = F(ctx, "limpar_nao_usados", so_listar=True)
    assert r["nota"] == "só listado" and not ctx.rascunho.operacoes
    assert "QUADRO" not in r["nao_usados"]["camadas"]["nomes"]
    ctx.rascunho.operacoes = []
    # bloco e camada sem uso
    script = "doc.blocks.new('SOBRA').add_line((0, 0), (1, 1))\ndoc.layers.add('VAZIA')\n"
    p = criar_proposta(projeto.id, "prep", [OpScript(codigo=script)])
    _p, v = aceitar_proposta(p.id)
    ctx2 = Contexto(projeto_id=projeto.id, versao_base=v.numero, rascunho=arm.nova_proposta(projeto.id), extras={})
    r = F(ctx2, "limpar_nao_usados", tipos=["blocos", "camadas"])
    assert "SOBRA" in r["nao_usados"]["blocos"]["nomes"] and "VAZIA" in r["nao_usados"]["camadas"]["nomes"]
    texto = "\n".join(r["previa"]["tabelas"])
    assert "SOBRA" in texto and "VAZIA" in texto
    _prop, v2 = _aceitar(ctx2)
    doc = abrir_documento(projeto.id, v2.numero)
    assert "SOBRA" not in doc.doc.blocks and "VAZIA" not in doc.doc.layers and "TOMADA" in doc.doc.blocks


def test_scripts_prontos_passam_no_sandbox():
    verificar = pytest.importorskip("cad_ia.script").verificar_codigo
    for codigo in [
        sp.renomear_camada("A", "B"), sp.mesclar_camadas(["A"], "B"), sp.propriedades_camada("A", {"cor": 1}),
        sp.apagar_camada("A", None), sp.renomear_bloco("A", "B"), sp.substituir_bloco("A", "B", ["1F"]),
        sp.alterar_estilo_texto("S", "arial.ttf", 2.0), sp.limpar_nao_usados(["blocos", "camadas", "estilos"]),
    ]:
        verificar(codigo)


# ---------------------------------------------------------------- estilos


def test_estilos(ctx, F, achar):
    r = F(ctx, "listar_estilos")
    std = next(s for s in r["texto"] if s["nome"] == "Standard")
    assert std["usos"] >= 5 and r["cota"]
    F(ctx, "alterar_estilo_texto", estilo="standard", altura=0.2)
    with pytest.raises(ErroFerramenta, match="arquivo"):
        F(ctx, "alterar_estilo_texto", estilo="Standard", fonte="Arial")
    _prop, versao = _aceitar(ctx)
    assert abrir_documento(ctx.projeto_id, versao.numero).doc.styles.get("Standard").dxf.height == 0.2


def test_padronizar_textos(ctx, F):
    F(ctx, "selecionar", x0=-5, y0=-5, x1=10, y1=10)
    r = F(ctx, "padronizar_textos", selecao="S1", altura=0.3, camada="TEXTOS-PADRAO")
    assert r["ignorados"] > 0
    ap = simular(ctx.rascunho)
    textos = [e for e in ap.estado.values() if e is not None]
    assert textos and all(e.dxf.layer == "TEXTOS-PADRAO" for e in textos)
    assert all((e.dxf.char_height if e.dxftype() == "MTEXT" else e.dxf.height) == 0.3 for e in textos)


# ---------------------------------------------------------------- contagem


def test_contar(ctx, F):
    r = F(ctx, "contar")
    assert dict(map(tuple, r["grupos"]))["TOMADA"] == 8
    r = F(ctx, "contar", por="atributo", atributo="CIRCUITO", bloco="TOMADA")
    assert r["total"] == 8 and ["TOMADA | 1", 2] in r["grupos"]
    r = F(ctx, "contar", por="camada", regiao=[0, 0, 4, 3])  # só o 1º cômodo (centro dentro)
    assert dict(map(tuple, r["grupos"]))["TOMADAS"] == 2
    ctx.extras["marcacoes"] = [{"id": "a", "tipo": "retangulo", "pontos": [[0, 0], [4, 3]]}]
    assert F(ctx, "contar", marcacao="M1", por="bloco")["total"] == 4
    r = F(ctx, "contar", por="cor", limite=1)
    assert r["outros"]["grupos"] >= 1
    with pytest.raises(ErroFerramenta, match="TAG"):
        F(ctx, "contar", por="atributo")


def test_contar_semelhantes(ctx, F):
    # 3 "luminárias explodidas" (círculo + X), uma delas girada, e um círculo solto
    for cx, cy, ang in [(100, 0, 0), (110, 0, 0), (120, 0, 30)]:
        F(ctx, "desenhar_circulo", centro=[cx, cy], raio=0.15, camada="0")
        import math

        for a in (45 + ang, 135 + ang):
            dx, dy = 0.14 * math.cos(math.radians(a)), 0.14 * math.sin(math.radians(a))
            F(ctx, "desenhar_linha", inicio=[cx - dx, cy - dy], fim=[cx + dx, cy + dy], camada="0")
    _prop, versao = _aceitar(ctx)
    ctx2 = Contexto(projeto_id=ctx.projeto_id, versao_base=versao.numero, rascunho=arm.nova_proposta(ctx.projeto_id), extras={})
    r = F(ctx2, "contar_semelhantes", regiao=[90, -10, 130, 10])
    g = r["grupos"][0]
    assert g["qtd"] == 3 and "círculo r=0.15" in g["forma"] and "linha 0.28 x2" in g["forma"]
    assert len(ctx2.extras["selecoes"][g["selecao"]]) == 9
    r = F(ctx2, "contar_semelhantes", modo="entidade", regiao=[90, -10, 130, 10])
    assert {x["forma"]: x["qtd"] for x in r["grupos"]} == {"linha 0.28": 6, "círculo r=0.15": 3}
    doc = abrir_documento(ctx.projeto_id, versao.numero)
    circ = [e.dxf.handle for e in doc.msp.query("CIRCLE") if e.dxf.center.x == 120][0]
    r = F(ctx2, "contar_semelhantes", modelo=circ)
    assert r["qtd"] == 3
    # paredes iguais (4 cômodos 4x3) contam no desenho todo, modo entidade
    r = F(ctx2, "contar_semelhantes", modo="entidade")
    assert any(x["qtd"] == 4 and x["forma"] == "polilinha fechada 4 trecho(s) 14" for x in r["grupos"])
