"""Scripts prontos (código fixo e testado) para mudanças em tabelas: camadas, blocos e estilos.

Mudança de tabela (renomear camada, redefinir/renomear bloco, purge...) não cabe nas operações
por entidade. Em vez de criar outro tipo de operação, as ferramentas de organização geram uma
`OpScript` com um destes códigos: a prévia (diferença de entidades + resumo das tabelas em
`Previa.tabelas`), o aceite e a verificação de conflito são os mesmos de qualquer script.

Cada função devolve código Python para o sandbox (`cad_ia.script`), que recebe `doc` e `msp`.
Os parâmetros entram como literais (repr) e cada trecho roda dentro da própria função, para
poder concatenar vários na mesma proposta. Erros de uso viram ValueError com mensagem em PT-BR.
"""

from __future__ import annotations

import textwrap
from typing import Any

# Funções auxiliares comuns aos trechos (sem nomes com "__": o sandbox recusa).
_AUXILIARES = '''
def todas_entidades(doc):
    """Entidades de todos os layouts e de todas as definições de bloco (com ATTRIBs)."""
    for blk in doc.blocks:
        for e in blk:
            yield e
            if e.dxftype() == "INSERT":
                for a in e.attribs:
                    yield a


def nome_camada(doc, nome):
    for c in doc.layers:
        if c.dxf.name.casefold() == str(nome).casefold():
            return c.dxf.name
    return None
'''


def _trecho(nome: str, corpo: str, **parametros: Any) -> str:
    linhas = [f"{k} = {v!r}" for k, v in parametros.items()]
    corpo = "\n".join(linhas) + "\n" + textwrap.dedent(corpo).strip("\n")
    return (
        f"def {nome}():\n"
        + textwrap.indent(textwrap.dedent(_AUXILIARES).strip("\n"), "    ")
        + "\n\n"
        + textwrap.indent(corpo, "    ")
        + f"\n\n\n{nome}()\n"
    )


def renomear_camada(de: str, para: str) -> str:
    return _trecho(
        "renomear_camada",
        """
        atual = nome_camada(doc, DE)
        if atual is None:
            raise ValueError(f"camada inexistente: {DE}")
        outra = nome_camada(doc, PARA)
        if outra is not None and outra.casefold() != atual.casefold():
            raise ValueError(f"já existe a camada {outra}; use mesclar_camadas")
        doc.layers.get(atual).rename(PARA)
        print(f"camada {atual} -> {PARA}")
        """,
        DE=de,
        PARA=para,
    )


def mesclar_camadas(origens: list[str], destino: str) -> str:
    return _trecho(
        "mesclar_camadas",
        """
        alvo = nome_camada(doc, DESTINO)
        if alvo is None:
            doc.layers.add(DESTINO)
            alvo = DESTINO
        nomes = set()
        for o in ORIGENS:
            n = nome_camada(doc, o)
            if n is None:
                raise ValueError(f"camada inexistente: {o}")
            if n.casefold() != alvo.casefold():
                nomes.add(n.casefold())
        movidas = 0
        for e in todas_entidades(doc):
            if str(e.dxf.get("layer", "0")).casefold() in nomes:
                e.dxf.layer = alvo
                movidas += 1
        removidas = []
        for c in list(doc.layers):
            n = c.dxf.name
            if n.casefold() in nomes and n.casefold() not in ("0", "defpoints"):
                if str(doc.header.get("$CLAYER", "0")).casefold() == n.casefold():
                    doc.header["$CLAYER"] = alvo
                doc.layers.remove(n)
                removidas.append(n)
        print(f"{movidas} entidade(s) para {alvo}; camadas removidas: {', '.join(removidas)}")
        """,
        ORIGENS=list(origens),
        DESTINO=destino,
    )


def propriedades_camada(camada: str, props: dict[str, Any]) -> str:
    return _trecho(
        "propriedades_camada",
        """
        n = nome_camada(doc, CAMADA)
        if n is None:
            raise ValueError(f"camada inexistente: {CAMADA}")
        c = doc.layers.get(n)
        if "cor" in PROPS:
            ligada = c.is_on()
            c.color = int(PROPS["cor"])
            if not ligada:
                c.off()
        if "tipo_linha" in PROPS:
            lt = PROPS["tipo_linha"]
            achado = None
            for t in doc.linetypes:
                if t.dxf.name.casefold() == str(lt).casefold():
                    achado = t.dxf.name
            if achado is None:
                raise ValueError(f"tipo de linha inexistente: {lt}")
            c.dxf.linetype = achado
        if "espessura" in PROPS:
            c.dxf.lineweight = int(PROPS["espessura"])
        if "plotavel" in PROPS:
            c.dxf.plot = 1 if PROPS["plotavel"] else 0
        if "congelada" in PROPS:
            if PROPS["congelada"]:
                c.freeze()
            else:
                c.thaw()
        if "desligada" in PROPS:
            if PROPS["desligada"]:
                c.off()
            else:
                c.on()
        if "travada" in PROPS:
            if PROPS["travada"]:
                c.lock()
            else:
                c.unlock()
        print(f"camada {n}: {sorted(PROPS)}")
        """,
        CAMADA=camada,
        PROPS=dict(props),
    )


def apagar_camada(camada: str, mover_para: str | None) -> str:
    return _trecho(
        "apagar_camada",
        """
        n = nome_camada(doc, CAMADA)
        if n is None:
            raise ValueError(f"camada inexistente: {CAMADA}")
        if n.casefold() in ("0", "defpoints"):
            raise ValueError(f"a camada {n} não pode ser apagada")
        dela = [e for e in todas_entidades(doc) if str(e.dxf.get("layer", "0")).casefold() == n.casefold()]
        if dela and MOVER_PARA is None:
            raise ValueError(f"a camada {n} tem {len(dela)} entidade(s); informe mover_para")
        if dela:
            alvo = nome_camada(doc, MOVER_PARA)
            if alvo is None:
                doc.layers.add(MOVER_PARA)
                alvo = MOVER_PARA
            for e in dela:
                e.dxf.layer = alvo
        if str(doc.header.get("$CLAYER", "0")).casefold() == n.casefold():
            doc.header["$CLAYER"] = "0"
        doc.layers.remove(n)
        print(f"camada {n} apagada ({len(dela)} entidade(s) movida(s))")
        """,
        CAMADA=camada,
        MOVER_PARA=mover_para,
    )


def renomear_bloco(de: str, para: str) -> str:
    return _trecho(
        "renomear_bloco",
        """
        atual = None
        for b in doc.blocks:
            if b.name.casefold() == DE.casefold():
                atual = b.name
        if atual is None:
            raise ValueError(f"bloco inexistente: {DE}")
        for b in doc.blocks:
            if b.name.casefold() == PARA.casefold() and b.name != atual:
                raise ValueError(f"já existe o bloco {b.name}; use substituir_bloco")
        refs = 0
        for e in todas_entidades(doc):
            if e.dxftype() == "INSERT" and e.dxf.name == atual:
                e.dxf.name = PARA
                refs += 1
        doc.blocks.rename_block(atual, PARA)
        print(f"bloco {atual} -> {PARA} ({refs} inserção(ões))")
        """,
        DE=de,
        PARA=para,
    )


def substituir_bloco(de: str, para: str, handles: list[str] | None) -> str:
    return _trecho(
        "substituir_bloco",
        """
        def achar(nome):
            for b in doc.blocks:
                if b.name.casefold() == nome.casefold():
                    return b.name
            raise ValueError(f"bloco inexistente: {nome}")
        velho, novo = achar(DE), achar(PARA)
        if velho == novo:
            raise ValueError("o bloco de origem e o de destino são o mesmo")
        tags_novo = {a.dxf.tag.upper() for a in doc.blocks.get(novo).attdefs()}
        so = {h.upper() for h in HANDLES} if HANDLES else None
        trocados = 0
        for layout in doc.layouts:
            for e in list(layout.query("INSERT")):
                if e.dxf.name != velho or (so is not None and e.dxf.handle.upper() not in so):
                    continue
                valores = {a.dxf.tag.upper(): a.dxf.text for a in e.attribs}
                e.delete_all_attribs()
                e.dxf.name = novo
                if tags_novo:
                    e.add_auto_attribs({t: v for t, v in valores.items() if t in tags_novo})
                trocados += 1
        if so is not None and trocados == 0:
            raise ValueError("nenhuma das entidades informadas é inserção do bloco de origem")
        print(f"{trocados} inserção(ões) de {velho} trocadas por {novo}")
        """,
        DE=de,
        PARA=para,
        HANDLES=list(handles) if handles else None,
    )


def alterar_estilo_texto(estilo: str, fonte: str | None, altura: float | None) -> str:
    return _trecho(
        "alterar_estilo_texto",
        """
        achado = None
        for s in doc.styles:
            if s.dxf.name.casefold() == ESTILO.casefold():
                achado = s
        if achado is None:
            raise ValueError(f"estilo de texto inexistente: {ESTILO}")
        if FONTE is not None:
            achado.dxf.font = FONTE
        if ALTURA is not None:
            achado.dxf.height = float(ALTURA)
        print(f"estilo {achado.dxf.name} alterado")
        """,
        ESTILO=estilo,
        FONTE=fonte,
        ALTURA=altura,
    )


# Purge: o mesmo código lista (APLICAR=False, roda no próprio processo, só lê) e apaga (sandbox).
_PURGE = """
from ezdxf.lldxf.tagwriter import TagCollector

# Referências por handle em TODO o desenho (entidades, tabelas, blocos e objetos): códigos de
# ponteiro (320-369, 390-399, 480-481) e XDATA 1005. Pega o que o uso "por nome" não vê:
# bloco dinâmico citado pelos *U (AcDbBlockRepBTag), setas de DIMSTYLE e overrides de cota,
# conteúdo de MLEADER, estilo de texto de MLEADER/MLEADERSTYLE/tipo de linha, tabelas...
# Na dúvida, NÃO purga: se a varredura falhar, nada daquele tipo é apagado.
def varrer_referencias():
    refs = {}
    donos = {}
    versao = doc.dxfversion
    for e in list(doc.entitydb.values()):
        if not e.is_alive:
            continue
        h = str(e.dxf.handle).upper()
        donos[h] = str(e.dxf.get("owner", "") or "").upper()
        coletor = TagCollector(dxfversion=versao)
        e.export_dxf(coletor)
        for t in coletor.tags:
            c = t.code
            if (320 <= c <= 369) or (390 <= c <= 399) or (480 <= c <= 481) or c == 1005:
                v = str(t.value).upper()
                if v and v != "0" and v != h:
                    refs.setdefault(v, set()).add(h)
    return refs, donos

try:
    REFS, DONOS = varrer_referencias()
    VARREDURA_OK = True
except Exception as erro_varredura:
    REFS, DONOS = {}, {}
    VARREDURA_OK = False
    print(f"purge: varredura de referências falhou ({erro_varredura}); nada é apagado")

def pertence(h, alvos):
    passos = 0
    while h and passos < 40:
        if h in alvos:
            return True
        h = DONOS.get(h, "")
        passos += 1
    return False

def referenciado_por_handle(alvos):
    alvos = {str(a).upper() for a in alvos if a}
    for alvo in alvos:
        for quem in REFS.get(alvo, ()):
            if not pertence(quem, alvos):  # o que está dentro do próprio bloco/entrada não conta
                return True
    return False

nomes_protegidos = set()
for d in doc.dimstyles:
    for chave in ("dimblk", "dimblk1", "dimblk2", "dimldrblk"):
        n = d.dxf.get(chave)
        if n:
            nomes_protegidos.add(str(n).casefold())
for var in ("$DIMBLK", "$DIMBLK1", "$DIMBLK2", "$DIMLDRBLK"):
    n = doc.header.get(var)
    if n:
        nomes_protegidos.add(str(n).casefold())

def candidato_bloco(b):
    r = b.block_record
    if r.is_any_layout or b.name.startswith("*") or b.name.startswith("_") or r.is_xref:
        return False
    if b.name.casefold() in nomes_protegidos:
        return False
    if not VARREDURA_OK:
        return False
    return not referenciado_por_handle([r.dxf.handle, b.block.dxf.handle if b.block else None])

blocos = []
camadas = []
estilos = []
if "blocos" in TIPOS:
    # inserções a partir dos layouts, descendo pelos blocos usados (como o PURGE do CAD)
    fila = [lay for lay in doc.layouts]
    vistos = set()
    while fila:
        espaco = fila.pop()
        for e in espaco:
            if e.dxftype() == "INSERT":
                n = e.dxf.name
                if n not in vistos:
                    vistos.add(n)
                    if n in doc.blocks:
                        fila.append(doc.blocks.get(n))
    for b in doc.blocks:
        if b.block_record.is_any_layout or b.name.startswith("*"):
            for e in b:  # cotas/hachuras anônimas podem inserir blocos
                if e.dxftype() == "INSERT":
                    vistos.add(e.dxf.name)
    blocos = sorted((b.name for b in doc.blocks if b.name not in vistos and candidato_bloco(b)), key=str.casefold)

def usados_em_tudo(atributo):
    usados = set()
    for b in doc.blocks:
        if b.name in blocos:
            continue  # vai ser apagado: não conta como uso
        for e in b:
            if e.dxf.is_supported(atributo):
                usados.add(str(e.dxf.get(atributo, "")).casefold())
            if e.dxftype() == "INSERT":
                for a in e.attribs:
                    usados.add(str(a.dxf.get(atributo, "")).casefold())
    return usados

if "camadas" in TIPOS:
    usadas = usados_em_tudo("layer")
    usadas |= {"0", "defpoints", str(doc.header.get("$CLAYER", "0")).casefold()}
    for lay in doc.layouts:
        for v in lay.query("VIEWPORT"):
            try:
                congeladas = list(v.frozen_layers)
            except AttributeError:
                congeladas = []
            for n in congeladas:
                usadas.add(str(n).casefold())
    camadas = sorted(
        (c.dxf.name for c in doc.layers
         if c.dxf.name.casefold() not in usadas and VARREDURA_OK and not referenciado_por_handle([c.dxf.handle])),
        key=str.casefold,
    )

if "estilos" in TIPOS:
    usados = usados_em_tudo("style")
    usados |= {"standard", str(doc.header.get("$TEXTSTYLE", "Standard")).casefold()}
    usados.add(str(doc.header.get("$DIMTXSTY", "Standard")).casefold())
    for d in doc.dimstyles:
        n = d.dxf.get("dimtxsty")
        if n:
            usados.add(str(n).casefold())
    estilos = sorted(
        (s.dxf.name for s in doc.styles
         if s.dxf.name and s.dxf.name.casefold() not in usados and not (int(s.dxf.get("flags", 0)) & 1)
         and VARREDURA_OK and not referenciado_por_handle([s.dxf.handle])),
        key=str.casefold,
    )

RESULTADO = {"blocos": blocos, "camadas": camadas, "estilos": estilos}
if APLICAR:
    for n in blocos:
        doc.blocks.delete_block(n, safe=False)
    for n in camadas:
        doc.layers.remove(n)
    for n in estilos:
        doc.styles.remove(n)
    print(f"purge: {len(blocos)} bloco(s), {len(camadas)} camada(s), {len(estilos)} estilo(s)")
"""


def limpar_nao_usados(tipos: list[str], aplicar: bool = True) -> str:
    return _trecho("limpar_nao_usados", _PURGE + "\nreturn RESULTADO\n", TIPOS=list(tipos), APLICAR=aplicar)


def listar_nao_usados(doc, tipos: list[str]) -> dict[str, list[str]]:
    """Roda o purge só lendo, no próprio processo (código fixo, sem gravar nada no `doc`)."""
    codigo = limpar_nao_usados(tipos, aplicar=False).replace("\n\nlimpar_nao_usados()\n", "\n\nSAIDA = limpar_nao_usados()\n")
    ambiente: dict[str, Any] = {"doc": doc, "msp": doc.modelspace()}
    exec(compile(codigo, "<purge>", "exec"), ambiente)  # noqa: S102 - código fixo deste módulo
    return ambiente["SAIDA"]
