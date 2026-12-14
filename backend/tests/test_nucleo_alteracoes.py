"""Alterações: cada operação, prévia sem gravar, aceitar/conflito, versões e preservação de handles."""

from __future__ import annotations

import ezdxf
import pytest

from cad_ia import armazenamento as arm
from cad_ia.alteracoes import (
    ErroOperacao,
    aceitar_proposta,
    calcular_previa,
    criar_proposta,
    impressao,
    rejeitar_proposta,
    restaurar_versao,
)
from cad_ia.documento import abrir_documento, limpar_cache
from cad_ia.modelos import BlocoInfo, NovaEntidade, OpAdicionar, OpModificar, OpRemover, OpTransformar


def _add(tipo, camada, geometria, bloco=None):
    return OpAdicionar(entidade=NovaEntidade(tipo=tipo, camada=camada, geometria=geometria, bloco=bloco))


def _arquivo(projeto_id, n):
    return arm.caminho_versao(projeto_id, n)


def test_adicionar_todos_os_tipos(projeto):
    ops = [
        _add("LINE", "ELETRODUTOS", {"inicio": [0, 0], "fim": [1, 1]}),
        _add("LWPOLYLINE", "ELETRODUTOS", {"pontos": [[0, 0], [1, 0], [1, 1]], "bulges": [0, 0.5, 0], "fechada": False}),
        _add("CIRCLE", "QUADRO", {"centro": [5, 5], "raio": 0.2}),
        _add("ARC", "QUADRO", {"centro": [5, 5], "raio": 0.4, "angulo_inicial": 0, "angulo_final": 180}),
        _add("TEXT", "TEXTOS", {"ponto": [1, 1], "texto": "NOVO", "alinhamento": "MIDDLE_CENTER"}),
        _add("MTEXT", "TEXTOS", {"ponto": [1, 2], "texto": "linha 1\nlinha 2", "altura": 0.1}),
        _add("POINT", "0", {"ponto": [3, 3]}),
        _add("INSERT", "TOMADAS", {"ponto": [2, 2]}, BlocoInfo(nome="tomada", atributos={"circuito": "9"}, rotacao=90)),
    ]
    p = criar_proposta(projeto.id, "todos", ops)
    prev = p.previa
    assert [e.handle for e in prev.adicionadas] == [f"novo-{i}" for i in range(1, 9)]
    texto = prev.adicionadas[4]
    assert texto.geometria["ponto"] == [1.0, 1.0] and texto.geometria["alinhamento"] == "MIDDLE_CENTER"
    assert texto.geometria["altura"] == 0.15  # altura típica do desenho
    assert prev.adicionadas[5].geometria["texto_bruto"] == "linha 1\\Plinha 2"
    ins = prev.adicionadas[7]
    # ATTRIBs criados a partir das ATTDEFs, com o valor pedido e o padrão no resto
    assert ins.bloco.nome == "TOMADA" and ins.bloco.atributos == {"CIRCUITO": "9", "POTENCIA": "100"}
    assert ins.bloco.rotacao == 90
    assert prev.caixa is not None

    _, versao = aceitar_proposta(p.id)
    doc = ezdxf.readfile(_arquivo(projeto.id, versao.numero))
    novos = [e for e in doc.modelspace() if e.dxftype() == "INSERT" and e.dxf.get("rotation", 0) == 90 and e.dxf.name == "TOMADA"]
    assert len(novos) == 1
    attrs = {a.dxf.tag: a.dxf.text for a in novos[0].attribs}
    assert attrs == {"CIRCUITO": "9", "POTENCIA": "100"}
    # atributo posicionado pela transformação do bloco (ATTDEF em (0.12, 0.02) girado 90°)
    a = next(a for a in novos[0].attribs if a.dxf.tag == "CIRCUITO")
    assert a.dxf.insert.x == pytest.approx(2 - 0.02) and a.dxf.insert.y == pytest.approx(2 + 0.12)
    assert not doc.audit().has_errors


def test_camada_nova_com_aviso(projeto):
    p = criar_proposta(projeto.id, "", [_add("LINE", "NOVA_CAMADA", {"inicio": [0, 0], "fim": [1, 0]})])
    assert any("NOVA_CAMADA" in a for a in p.avisos)
    aceitar_proposta(p.id)
    doc = abrir_documento(projeto.id)
    assert "NOVA_CAMADA" in [c.nome for c in doc.camadas()]


def test_previa_nao_grava(projeto):
    antes = _arquivo(projeto.id, 1).read_bytes()
    doc = abrir_documento(projeto.id)
    h = next(iter(doc._entidades))
    n_entidades = len(doc.doc.entitydb)
    p = criar_proposta(projeto.id, "", [OpRemover(handle=h), _add("CIRCLE", "0", {"centro": [0, 0], "raio": 1})])
    calcular_previa(p)
    assert _arquivo(projeto.id, 1).read_bytes() == antes
    assert arm.obter_projeto(projeto.id).versao_atual == 1
    assert len(doc.doc.entitydb) == n_entidades  # cópias virtuais não entram no banco
    assert doc.tem(h)


def test_remover_modificar_transformar(projeto, achar):
    doc = abrir_documento(projeto.id)
    linha = achar(doc, "LINE")
    lum = achar(doc, "INSERT", bloco="LUMINARIA")
    texto = achar(doc, "TEXT")
    arco_inv = next(h for h, e in doc._entidades.items() if e.dxftype() == "ARC" and e.dxf.layer == "0")
    parede = achar(doc, "LWPOLYLINE", camada="PAREDES")
    ops = [
        OpRemover(handle=linha),
        OpModificar(handle=lum, alteracoes={"atributos": {"circuito": "99"}, "camada": "TOMADAS", "cor": 3}),
        OpModificar(handle=texto, alteracoes={"texto": "COZINHA"}),
        OpModificar(handle=arco_inv, alteracoes={"geometria": {"raio": 0.5}}),
        OpModificar(handle=parede, alteracoes={"geometria": {"pontos": [[0, 0], [4, 0], [4, 3]]}}),
        OpTransformar(handles=[lum], dx=1, dy=0.5),
        OpTransformar(handles=[lum], rotacao=90, centro=(3, 2), copiar=True),
    ]
    p = criar_proposta(projeto.id, "várias", ops)
    prev = p.previa
    assert [e.handle for e in prev.removidas] == [linha]
    mods = {m.antes.handle: m for m in prev.modificadas}
    assert set(mods) == {lum, texto, arco_inv, parede}
    m = mods[lum].depois
    assert m.bloco.atributos["CIRCUITO"] == "99" and m.camada == "TOMADAS" and m.cor == 3
    assert m.geometria["ponto"] == [3.0, 2.0]
    assert mods[texto].depois.geometria["texto"] == "COZINHA"
    # arco com extrusão invertida: continua no mesmo lugar em WCS, raio novo
    assert mods[arco_inv].depois.geometria == {"centro": [-2.0, 0.0], "raio": 0.5, "angulo_inicial": 90.0, "angulo_final": 180.0}
    assert len(mods[parede].depois.geometria["pontos"]) == 3
    copia = prev.adicionadas[0]
    assert copia.handle == "novo-1" and copia.bloco.atributos["CIRCUITO"] == "99"
    assert copia.bloco.rotacao == 90

    _, v = aceitar_proposta(p.id)
    d2 = abrir_documento(projeto.id, v.numero)
    assert not d2.tem(linha)
    e = d2.entidade(lum)
    assert e.geometria["ponto"] == [3.0, 2.0] and e.bloco.atributos["CIRCUITO"] == "99"
    # atributos acompanham o bloco movido
    attrib = next(a for a in d2.entidade_dxf(lum).attribs if a.dxf.tag == "CIRCUITO")
    assert attrib.dxf.insert.x == pytest.approx(3.18) and attrib.dxf.insert.y == pytest.approx(2.05)
    assert d2.entidade(arco_inv).geometria["raio"] == 0.5
    # versão relida do disco igual à do cache
    limpar_cache()
    d3 = abrir_documento(projeto.id, v.numero)
    assert d3.entidade(arco_inv).geometria == d2.entidade(arco_inv).geometria


def test_handles_novos_encadeados(projeto):
    ops = [
        _add("LINE", "0", {"inicio": [0, 0], "fim": [1, 0]}),
        OpTransformar(handles=["novo-1"], dx=0, dy=5),
        _add("CIRCLE", "0", {"centro": [0, 0], "raio": 1}),
        OpRemover(handle="novo-2"),
        OpModificar(handle="novo-1", alteracoes={"cor": 1}),
    ]
    prev = criar_proposta(projeto.id, "", ops).previa
    assert [e.handle for e in prev.adicionadas] == ["novo-1"]
    assert prev.adicionadas[0].geometria == {"inicio": [0.0, 5.0], "fim": [1.0, 5.0]}
    assert prev.adicionadas[0].cor == 1


@pytest.mark.parametrize(
    "op, trecho",
    [
        (OpRemover(handle="FFFFFF"), "não encontrada"),
        (_add("INSERT", "0", {"ponto": [0, 0]}, BlocoInfo(nome="NAO_EXISTE")), "bloco inexistente"),
        (_add("INSERT", "0", {"ponto": [0, 0]}, BlocoInfo(nome="TOMADA", atributos={"XYZ": "1"})), "não tem o atributo"),
        (_add("LINE", "0", {"inicio": [0, 0]}), "geometria.fim"),
        (_add("SPLINE", "0", {}), "não pode ser criado"),
        (_add("CIRCLE", "0", {"centro": [0, 0], "raio": -1}), "maior que zero"),
        (OpRemover(handle="novo-7"), "provisório"),
    ],
)
def test_operacoes_invalidas(projeto, op, trecho):
    with pytest.raises(ErroOperacao, match=trecho):
        criar_proposta(projeto.id, "", [op])


def test_modificar_invalido(projeto, achar):
    doc = abrir_documento(projeto.id)
    linha = achar(doc, "LINE")
    with pytest.raises(ErroOperacao, match="só vale para blocos"):
        criar_proposta(projeto.id, "", [OpModificar(handle=linha, alteracoes={"atributos": {"A": "1"}})])
    with pytest.raises(ErroOperacao, match="chaves"):
        criar_proposta(projeto.id, "", [OpModificar(handle=linha, alteracoes={"xyz": 1})])
    with pytest.raises(ErroOperacao, match="já foi apagada"):
        criar_proposta(projeto.id, "", [OpRemover(handle=linha), OpRemover(handle=linha)])


def test_handles_e_conteudo_preservados(projeto, achar):
    doc1 = abrir_documento(projeto.id, 1)
    linha = achar(doc1, "LINE")
    p = criar_proposta(projeto.id, "", [OpRemover(handle=linha), _add("CIRCLE", "0", {"centro": [9, 9], "raio": 1})])
    _, v = aceitar_proposta(p.id)
    limpar_cache()
    a = abrir_documento(projeto.id, 1)
    b = abrir_documento(projeto.id, v.numero)
    intocadas = [h for h in a._entidades if h != linha]
    assert intocadas and all(b.tem(h) for h in intocadas)
    for h in intocadas:
        assert impressao(a.entidade_dxf(h), a.doc.dxfversion) == impressao(b.entidade_dxf(h), b.doc.dxfversion), h
    assert len(b._entidades) == len(a._entidades)  # -1 linha +1 círculo


def test_aceitar_conflito_e_sem_conflito(projeto, achar):
    doc = abrir_documento(projeto.id)
    linha = achar(doc, "LINE")
    texto = achar(doc, "TEXT")
    p1 = criar_proposta(projeto.id, "apaga linha", [OpRemover(handle=linha)])
    p2 = criar_proposta(projeto.id, "move linha", [OpTransformar(handles=[linha], dx=1)])
    p3 = criar_proposta(projeto.id, "muda texto", [OpModificar(handle=texto, alteracoes={"texto": "X"})])
    p4 = criar_proposta(projeto.id, "só adiciona", [_add("POINT", "0", {"ponto": [0, 0]})])
    _, v2 = aceitar_proposta(p1.id)
    assert v2.numero == 2 and v2.proposta_id == p1.id
    with pytest.raises(arm.Conflito, match=linha):
        aceitar_proposta(p2.id)
    assert arm.obter_proposta(p2.id).status == "pendente"
    # p3 é da versão 1, mas não toca no que mudou: aplica sobre a versão 2
    prop3, v3 = aceitar_proposta(p3.id)
    assert v3.numero == 3 and prop3.versao_resultante == 3 and prop3.status == "aceita"
    d3 = abrir_documento(projeto.id, 3)
    assert not d3.tem(linha) and d3.entidade(texto).geometria["texto"] == "X"
    aceitar_proposta(p4.id)
    with pytest.raises(arm.Conflito):
        aceitar_proposta(p4.id)  # já aceita
    # modificação posterior também gera conflito
    p5 = criar_proposta(projeto.id, "", [OpModificar(handle=texto, alteracoes={"cor": 2})])
    p6 = criar_proposta(projeto.id, "", [OpModificar(handle=texto, alteracoes={"cor": 5})])
    aceitar_proposta(p5.id)
    with pytest.raises(arm.Conflito, match="modificada"):
        aceitar_proposta(p6.id)


def test_rejeitar_e_restaurar(projeto, achar):
    doc = abrir_documento(projeto.id)
    linha = achar(doc, "LINE")
    p = criar_proposta(projeto.id, "", [OpRemover(handle=linha)])
    assert rejeitar_proposta(p.id).status == "rejeitada"
    with pytest.raises(arm.Conflito):
        aceitar_proposta(p.id)
    p = criar_proposta(projeto.id, "", [OpRemover(handle=linha)])
    aceitar_proposta(p.id)
    assert not abrir_documento(projeto.id).tem(linha)
    v = restaurar_versao(projeto.id, 1)
    assert v.numero == 3 and "Restauração" in v.descricao
    assert arm.obter_projeto(projeto.id).versao_atual == 3
    assert abrir_documento(projeto.id).tem(linha)
    assert _arquivo(projeto.id, 3).read_bytes() == _arquivo(projeto.id, 1).read_bytes()
    assert [x.numero for x in arm.listar_versoes(projeto.id)] == [1, 2, 3]
    tipos = [linha["tipo"] for linha in arm.ler_conversa(projeto.id)]
    assert tipos == ["proposta_rejeitada", "proposta_aceita", "versao_restaurada"]


def test_original_nunca_reescrito(projeto, dados_tmp, achar):
    original = dados_tmp / "projetos" / projeto.id / "original.dxf"
    bytes_antes = original.read_bytes()
    doc = abrir_documento(projeto.id)
    p = criar_proposta(projeto.id, "", [OpRemover(handle=achar(doc, "LINE"))])
    aceitar_proposta(p.id)
    assert original.read_bytes() == bytes_antes
