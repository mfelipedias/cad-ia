"""OpScript: código Python (ezdxf) da IA rodado no sandbox (`cad_ia.script`) sobre uma cópia.

A prévia sai por diferença de handles entre a versão base e o desenho que o script gravou:
handle novo = adicionada, sumido = removida, impressão DXF diferente = modificada.
O resultado fica num cache pequeno em memória (rodar o script de novo a cada render custa caro).
"""

from __future__ import annotations

import hashlib
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

from ezdxf.lldxf.tagwriter import TagCollector

from cad_ia.alteracoes.operacoes import Aplicador, ErroOperacao, impressao
from cad_ia.armazenamento import caminho_versao
from cad_ia.documento import Documento, ler_dxf
from cad_ia.documento.geometria import CalculadoraCaixas
from cad_ia.modelos import Operacao, OpScript

TIMEOUT_SCRIPT_S = 120.0
_CACHE_MAX = 2
_cache: OrderedDict[tuple, tuple] = OrderedDict()
_trava = threading.Lock()


def op_script_unica(operacoes: list[Operacao]) -> OpScript | None:
    """A OpScript da proposta (None se não há). Erro se vier misturada com outras operações."""
    scripts = [op for op in operacoes if isinstance(op, OpScript)]
    if not scripts:
        return None
    if len(operacoes) != 1:
        raise ErroOperacao(
            "a operação 'script' precisa ser a ÚNICA operação da proposta; "
            "faça o resto dentro do próprio script ou numa proposta separada"
        )
    return scripts[0]


def _executar(origem: Path, codigo: str, destino: Path):
    try:
        from cad_ia.script import executar_script  # preguiçoso: pacote do agente da IA
    except ImportError:
        raise ErroOperacao("execução de script ainda não disponível neste servidor") from None
    r = executar_script(origem, codigo, destino, timeout=TIMEOUT_SCRIPT_S)
    if not r.ok:
        saida = (r.saida or "").strip()
        detalhe = f"\nsaída do script:\n{saida[-1500:]}" if saida else ""
        raise ErroOperacao(f"o script falhou: {r.erro or 'erro desconhecido'}{detalhe}")
    if not destino.is_file():
        raise ErroOperacao("o script terminou mas não gravou o desenho resultante")
    return r


def rodar_script(projeto_id: str, versao: int, codigo: str, destino: Path | None = None):
    """Roda o script sobre a versão e devolve {doc, saida, diff}. Usa o cache se der.

    Com `destino`, o arquivo resultante fica lá (para virar versão nova) e o cache é ignorado.
    """
    chave = (projeto_id, versao, hashlib.sha256(codigo.encode()).hexdigest())
    if destino is None:
        with _trava:
            if chave in _cache:
                _cache.move_to_end(chave)
                return _cache[chave]
    origem = caminho_versao(projeto_id, versao)
    if destino is not None:
        r = _executar(origem, codigo, destino)
        return {"doc": ler_dxf(destino), "saida": r.saida or "", "diff": None}
    with tempfile.TemporaryDirectory(prefix="cad-ia-op-script-") as tmp:
        arq = Path(tmp) / "resultado.dxf"
        r = _executar(origem, codigo, arq)
        doc = ler_dxf(arq)
    item = {"doc": doc, "saida": r.saida or "", "diff": None}
    with _trava:
        _cache[chave] = item
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return item


def limpar_cache_scripts() -> None:
    with _trava:
        _cache.clear()


def _entidades_por_handle(doc) -> dict[str, tuple]:
    """handle -> (entidade, prancha|None) em todos os layouts (model e paper space)."""
    saida: dict[str, tuple] = {}
    for layout in doc.layouts:
        nome = None if layout.is_modelspace else layout.name
        for e in layout:
            if e.dxftype() == "VIEWPORT" and e.dxf.get("id", 0) == 1:
                continue
            saida[e.dxf.handle] = (e, nome)
    return saida


def _diferenca(base_doc, resultado) -> tuple[dict, list]:
    depois = _entidades_por_handle(resultado)
    antes = _entidades_por_handle(base_doc)
    versao = base_doc.dxfversion
    estado: dict = {}
    for h, (e0, _lay) in antes.items():
        novo = depois.get(h)
        if novo is None:
            estado[h] = None
        elif impressao(novo[0], versao) != impressao(e0, versao):
            estado[h] = novo[0]
    novos = [(e, lay) for h, (e, lay) in depois.items() if h not in antes]
    return estado, novos


# ---------------------------------------------------------------- tabelas e definições

LIMITE_INDIRETAS = 500  # entidades afetadas indiretamente marcadas como modificadas na prévia
LIMITE_LINHAS_TABELAS = 60
_CABECALHO = ("$INSUNITS", "$LTSCALE", "$DIMSCALE", "$DIMSTYLE", "$TEXTSTYLE", "$CLAYER", "$MIRRTEXT")


def _lista_curta(nomes: list[str], limite: int = 12) -> str:
    nomes = sorted(nomes, key=str.casefold)
    extra = f" (+{len(nomes) - limite})" if len(nomes) > limite else ""
    return ", ".join(nomes[:limite]) + extra


def _props_camada(c) -> dict:
    return {
        "cor": abs(int(c.dxf.get("color", 7))),
        "ligada": c.is_on(),
        "congelada": c.is_frozen(),
        "travada": c.is_locked(),
        "tipo de linha": c.dxf.get("linetype", "Continuous"),
        "espessura": c.dxf.get("lineweight", -3),
        "plotável": bool(c.dxf.get("plot", 1)),
    }


def _props_estilo(s) -> dict:
    return {
        "fonte": s.dxf.get("font", ""),
        "altura": round(float(s.dxf.get("height", 0.0)), 6),
        "largura": round(float(s.dxf.get("width", 1.0)), 6),
        "inclinação": round(float(s.dxf.get("oblique", 0.0)), 6),
    }


# códigos de grupo do DIMSTYLE que apontam para outra tabela/bloco (handle) -> nome da variável
_DIMSTYLE_PONTEIROS = {
    340: "dimtxsty", 341: "dimldrblk", 342: "dimblk", 343: "dimblk1", 344: "dimblk2",
    345: "dimltype", 346: "dimltex1", 347: "dimltex2",
}


def _props_dimstyle(d) -> dict:
    """Atributos do estilo de cota sem os que só repetem o padrão (somem ao regravar o DXF).

    Os `*_handle` só aparecem em memória depois de gravar o desenho (o ezdxf os preenche na
    exportação); lido do arquivo, não existem. Para comparar um documento do cache com um lido
    do arquivo sem "estilo alterado" falso, os ponteiros vêm da exportação, resolvidos em nomes."""
    saida = {}
    for k, v in d.dxfattribs(drop={"handle", "owner", "name"}).items():
        if k.endswith("_handle") or k in _DIMSTYLE_PONTEIROS.values():
            continue
        attr = d.DXFATTRIBS.get(k)
        padrao = getattr(attr, "default", None)
        if v in ("", None) or (padrao is not None and v == padrao):
            continue
        saida[k] = round(v, 9) if isinstance(v, float) else v
    try:
        tc = TagCollector(dxfversion=d.doc.dxfversion if d.doc else "AC1032")
        d.export_dxf(tc)
        db = d.doc.entitydb if d.doc else {}
        for t in tc.tags:
            nome = _DIMSTYLE_PONTEIROS.get(t.code)
            if nome and t.value not in ("", "0", None):
                alvo = db.get(str(t.value))
                if alvo is not None and alvo.dxftype() == "BLOCK_RECORD":
                    saida[nome] = alvo.dxf.get("name", str(t.value))
                elif alvo is not None and alvo.dxf.hasattr("name"):
                    saida[nome] = alvo.dxf.name
                else:
                    saida[nome] = f"#{t.value}"
    except Exception:  # noqa: BLE001 - só descrição
        pass
    return saida


def _comparar_tabela(rotulo: str, antes, depois, props, fem: bool = False) -> tuple[list[str], set[str]]:
    """Compara duas tabelas pelo handle das entradas. Devolve (linhas, nomes com propriedade mudada)."""
    o = "a" if fem else "o"
    a = {e.dxf.handle: e for e in antes}
    b = {e.dxf.handle: e for e in depois}
    linhas: list[str] = []
    criadas = [b[h].dxf.name for h in b if h not in a]
    removidas = [a[h].dxf.name for h in a if h not in b]
    if criadas:
        linhas.append(f"{rotulo} criad{o}(s): {_lista_curta(criadas)}")
    if removidas:
        linhas.append(f"{rotulo} removid{o}(s): {_lista_curta(removidas)}")
    alteradas: set[str] = set()
    for h in a.keys() & b.keys():
        na, nb = a[h].dxf.name, b[h].dxf.name
        if na != nb:
            linhas.append(f"{rotulo} renomead{o}: {na} → {nb}")
        if props is None:
            continue
        pa, pb = props(a[h]), props(b[h])
        mud = [k for k in dict.fromkeys([*pa, *pb]) if pa.get(k) != pb.get(k)]
        if mud:
            alteradas.add(nb)
            if len(mud) > 4:
                detalhe = ", ".join(mud[:4]) + f" (+{len(mud) - 4})"
            else:
                detalhe = ", ".join(f"{k} {_valor(pa.get(k))} → {_valor(pb.get(k))}" for k in mud)
            linhas.append(f"{rotulo} alterad{o}: {nb} ({detalhe})")
    return linhas, alteradas


def _valor(v) -> str:
    if isinstance(v, bool):
        return "sim" if v else "não"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _blocos_comuns(doc) -> dict:
    """handle do BLOCK_RECORD -> bloco (sem layouts nem blocos anônimos de cota/hachura)."""
    saida = {}
    for blk in doc.blocks:
        rec = blk.block_record
        if rec.is_any_layout or blk.name.startswith("*"):
            continue
        saida[rec.dxf.handle] = blk
    return saida


def _assinatura_bloco(blk, versao: str) -> tuple:
    return tuple(tuple(impressao(e, versao)) for e in blk)


def _assinaturas_base(base: Documento) -> dict:
    cache = getattr(base, "_assinaturas_blocos", None)
    if cache is None:
        v = base.doc.dxfversion
        cache = {h: (b.name, hash(_assinatura_bloco(b, v))) for h, b in _blocos_comuns(base.doc).items()}
        base._assinaturas_blocos = cache
    return cache


def _diferenca_tabelas(base: Documento, res) -> tuple[list[str], dict]:
    """Resumo legível das mudanças em tabelas/definições e o que elas afetam indiretamente."""
    a = base.doc
    linhas: list[str] = []
    efeitos: dict = {"camadas": {}, "estilos": set(), "dimstyles": set(), "blocos": set()}

    l, alt = _comparar_tabela("camada", a.layers, res.layers, _props_camada, fem=True)
    linhas += l
    for nome in alt:  # o que mudou na camada decide quais entidades dela mudam de aparência
        antes = next((c for c in a.layers if c.dxf.name.casefold() == nome.casefold()), None)
        depois = res.layers.get(nome) if nome in res.layers else None
        if antes is not None and depois is not None:
            pa, pb = _props_camada(antes), _props_camada(depois)
            efeitos["camadas"][nome] = {k for k in pa if pa[k] != pb[k]}
    l, alt = _comparar_tabela("estilo de texto", a.styles, res.styles, _props_estilo)
    linhas += l
    efeitos["estilos"] = alt
    l, alt = _comparar_tabela("estilo de cota", a.dimstyles, res.dimstyles, _props_dimstyle)
    linhas += l
    efeitos["dimstyles"] = alt
    l, _ = _comparar_tabela("tipo de linha", a.linetypes, res.linetypes, None)
    linhas += l

    # blocos
    v = res.dxfversion
    ba = _assinaturas_base(base)
    bb = _blocos_comuns(res)
    criados = [bb[h].name for h in bb if h not in ba]
    removidos = [ba[h][0] for h in ba if h not in bb]
    if criados:
        linhas.append(f"bloco(s) criado(s): {_lista_curta(criados)}")
    if removidos:
        linhas.append(f"bloco(s) removido(s): {_lista_curta(removidos)}")
    redefinidos = []
    for h in ba.keys() & bb.keys():
        nome_a, assin_a = ba[h]
        blk = bb[h]
        if nome_a != blk.name:
            linhas.append(f"bloco renomeado: {nome_a} → {blk.name}")
        if hash(_assinatura_bloco(blk, v)) != assin_a:
            redefinidos.append(blk.name)
    if redefinidos:
        linhas.append(f"bloco(s) redefinido(s): {_lista_curta(redefinidos)}")
    efeitos["blocos"] = set(redefinidos)

    for var in _CABECALHO:
        va, vb = a.header.get(var), res.header.get(var)
        if va != vb:
            linhas.append(f"cabeçalho {var}: {_valor(va)} → {_valor(vb)}")
    linhas += _diferenca_cabecalho(a, res)
    linhas += _diferenca_layouts(a, res)
    for rotulo, ta, tb in (
        ("UCS", a.ucs, res.ucs),
        ("vista salva (VIEW)", a.views, res.views),
        ("janela de vista (VPORT)", a.viewports, res.viewports),
    ):
        linhas += _diferenca_tabela_crua(rotulo, ta, tb)
    linhas += _diferenca_grupos(a, res)
    if len(linhas) > LIMITE_LINHAS_TABELAS:
        linhas = linhas[:LIMITE_LINHAS_TABELAS] + [f"… e mais {len(linhas) - LIMITE_LINHAS_TABELAS} mudança(s)"]
    return linhas, efeitos


# variáveis que o próprio ato de gravar muda (não são mudança do desenho)
_CABECALHO_VOLATIL = frozenset({
    "$TDUPDATE", "$TDUUPDATE", "$TDINDWG", "$TDUSRTIMER", "$VERSIONGUID", "$HANDSEED",
    "$ACADMAINTVER", "$LASTSAVEDBY", "$DWGCODEPAGE", "$ACADVER", "$TDCREATE", "$TDUCREATE",
})


def _valor_cab(v) -> str:
    if isinstance(v, (tuple, list)) or hasattr(v, "x"):
        try:
            return "(" + ", ".join(f"{float(c):g}" for c in v) + ")"
        except (TypeError, ValueError):
            pass
    return _valor(v)


def _diferenca_cabecalho(a, res) -> list[str]:
    """Todas as variáveis de cabeçalho (fora as já descritas e as que mudam a cada gravação)."""
    nomes = (set(a.header.varnames()) | set(res.header.varnames())) - _CABECALHO_VOLATIL - set(_CABECALHO)
    mud = []
    for var in sorted(nomes):
        va, vb = a.header.get(var), res.header.get(var)
        if va != vb:
            mud.append((var, va, vb))
    if not mud:
        return []
    if len(mud) <= 8:
        return [f"cabeçalho {var}: {_valor_cab(va)} → {_valor_cab(vb)}" for var, va, vb in mud]
    return [f"cabeçalho: {len(mud)} variáveis alteradas ({_lista_curta([m[0] for m in mud], 10)})"]


def _layouts_por_handle(doc) -> dict[str, str]:
    saida = {}
    for nome in doc.layouts.names():
        lay = doc.layouts.get(nome)
        if lay.is_modelspace:
            continue
        saida[lay.dxf_layout.dxf.handle] = nome
    return saida


def _diferenca_layouts(a, res) -> list[str]:
    la, lb = _layouts_por_handle(a), _layouts_por_handle(res)
    linhas = []
    criadas = [lb[h] for h in lb if h not in la]
    removidas = [la[h] for h in la if h not in lb]
    if criadas:
        linhas.append(f"prancha(s) criada(s): {_lista_curta(criadas)}")
    if removidas:
        linhas.append(f"prancha(s) removida(s): {_lista_curta(removidas)}")
    for h in la.keys() & lb.keys():
        if la[h] != lb[h]:
            linhas.append(f"prancha renomeada: {la[h]} → {lb[h]}")
    return linhas


def _diferenca_tabela_crua(rotulo: str, antes, depois) -> list[str]:
    """Tabelas sem descrição própria: compara a impressão DXF de cada entrada pelo handle."""
    a = {e.dxf.handle: e for e in antes}
    b = {e.dxf.handle: e for e in depois}
    linhas = []
    criadas = [str(b[h].dxf.get("name", h)) for h in b if h not in a]
    removidas = [str(a[h].dxf.get("name", h)) for h in a if h not in b]
    alteradas = []
    for h in a.keys() & b.keys():
        try:
            va = impressao(a[h], a[h].doc.dxfversion)
            vb = impressao(b[h], b[h].doc.dxfversion)
        except Exception:  # noqa: BLE001
            continue
        if va != vb:
            alteradas.append(str(b[h].dxf.get("name", h)))
    for verbo, nomes in (("criada(s)", criadas), ("removida(s)", removidas), ("alterada(s)", alteradas)):
        if nomes:
            linhas.append(f"{rotulo} {verbo}: {_lista_curta(nomes)}")
    return linhas


def _grupos(doc) -> dict[str, tuple[str, tuple]]:
    saida = {}
    try:
        for nome, g in doc.groups:
            saida[g.dxf.handle] = (nome, tuple(sorted(e.dxf.handle for e in g)))
    except Exception:  # noqa: BLE001
        pass
    return saida


def _diferenca_grupos(a, res) -> list[str]:
    ga, gb = _grupos(a), _grupos(res)
    linhas = []
    criados = [gb[h][0] for h in gb if h not in ga]
    removidos = [ga[h][0] for h in ga if h not in gb]
    alterados = [gb[h][0] for h in ga.keys() & gb.keys() if ga[h] != gb[h]]
    for verbo, nomes in (("criado(s)", criados), ("removido(s)", removidos), ("alterado(s)", alterados)):
        if nomes:
            linhas.append(f"grupo(s) {verbo}: {_lista_curta([n or '(sem nome)' for n in nomes])}")
    return linhas


def _assinatura_objetos(doc) -> dict[str, tuple[str, str, int]]:
    """handle -> (tipo, dono, hash da impressão) dos objetos não gráficos (seção OBJECTS).

    Fora os metadados que o ezdxf regrava a cada gravação (EZDXF_META), os grupos e os
    layouts (descritos à parte)."""
    meta = set()
    descritos = set()  # dicionários de grupos e de layouts: as mudanças já têm linha própria
    try:
        m = doc.rootdict.get("EZDXF_META")
        if m is not None:
            meta.add(m.dxf.handle)
        for chave in ("ACAD_GROUP", "ACAD_LAYOUT"):
            d = doc.rootdict.get(chave)
            if d is not None:
                descritos.add(d.dxf.handle)
    except Exception:  # noqa: BLE001
        pass
    v = doc.dxfversion
    saida = {}
    for o in doc.objects:
        if not o.is_alive or o.dxftype() in ("GROUP", "LAYOUT") or o.dxf.handle in meta | descritos:
            continue
        dono = str(o.dxf.get("owner", ""))
        if dono in meta:
            continue
        try:
            tags = impressao(o, v)
            if meta and o.dxftype() == "DICTIONARY":  # a entrada EZDXF_META do dicionário raiz
                tags = [t for t in tags if t != (3, "EZDXF_META") and not (t[0] == 350 and t[1] in meta)]
            assin = hash(tuple(tags))
        except Exception:  # noqa: BLE001
            assin = 0
        saida[o.dxf.handle] = (o.dxftype(), dono, assin)
    return saida


def _blocos_anonimos(doc) -> dict[str, object]:
    """handle do BLOCK_RECORD -> bloco anônimo (*U, *D, *X...), fora os layouts."""
    return {
        b.block_record.dxf.handle: b
        for b in doc.blocks
        if b.name.startswith("*") and not b.block_record.is_any_layout
    }


def _assinaturas_base_extras(base: Documento) -> tuple[dict, dict]:
    cache = getattr(base, "_assinaturas_extras", None)
    if cache is None:
        v = base.doc.dxfversion
        anon = {h: (b.name, hash(_assinatura_bloco(b, v))) for h, b in _blocos_anonimos(base.doc).items()}
        cache = (anon, _assinatura_objetos(base.doc))
        base._assinaturas_extras = cache
    return cache


def _mudancas_escondidas(base: Documento, res, estado: dict, depois: dict[str, tuple]) -> tuple[list[str], set[str]]:
    """Diferenças que a comparação de entidades e tabelas não vê: blocos anônimos (*U, *D) e
    objetos não gráficos. Devolve (linhas, handles de entidades a marcar como modificadas).

    Regra de segurança: o que não dá para atribuir a uma entidade vira "outras alterações: N",
    nunca "o script não mudou nada"."""
    anon_a, obj_a = _assinaturas_base_extras(base)
    v = res.dxfversion
    anon_b = {h: (b.name, hash(_assinatura_bloco(b, v))) for h, b in _blocos_anonimos(res).items()}
    # dono de cada bloco anônimo: INSERT (*U, bloco dinâmico) ou DIMENSION (*D)
    dono_bloco: dict[str, list[str]] = {}
    for h, (e, _lay) in depois.items():
        t = e.dxftype()
        nome = e.dxf.get("name") if t == "INSERT" else e.dxf.get("geometry") if t == "DIMENSION" else None
        if nome:
            dono_bloco.setdefault(str(nome).casefold(), []).append(h)
    forcar: set[str] = set()
    outras = 0
    for h, (nome, assin) in anon_a.items():
        novo = anon_b.get(h)
        if novo is not None and novo[1] == assin and novo[0] == nome:
            continue
        donos = [d for d in dono_bloco.get(((novo or (nome,))[0]).casefold(), []) if base.tem_qualquer(d)]
        if donos:
            forcar.update(d for d in donos if d not in estado)
        elif novo is not None:  # bloco anônimo mudou e ninguém visível o usa
            outras += 1
    # objetos (dicionários, XRECORD, grupos já descritos...): os de dicionário de extensão de uma
    # entidade marcam a entidade; o resto conta como "outras"
    obj_b = _assinatura_objetos(res)
    donos_a = {h: o[1] for h, o in obj_a.items()}
    donos_b = {h: o[1] for h, o in obj_b.items()}

    for h in set(obj_a) | set(obj_b):
        oa, ob = obj_a.get(h), obj_b.get(h)
        if oa is not None and ob is not None and oa[0] == ob[0] and oa[2] == ob[2]:
            continue
        # sobe pelos donos (dicionário de extensão -> entidade, entrada de tabela, bloco...)
        dono = h
        for _ in range(20):
            prox = (donos_b if ob is not None else donos_a).get(dono) or (
                str(res.entitydb[dono].dxf.get("owner", "")) if dono in res.entitydb
                else str(base.doc.entitydb[dono].dxf.get("owner", "")) if dono in base.doc.entitydb else ""
            )
            if dono in depois or base.tem_qualquer(dono) or not prox or prox == "0":
                break
            if dono != h and dono not in res.entitydb:
                break  # dono removido (bloco, camada, estilo...): para aqui
            dono = prox
        if dono in depois:
            if dono not in estado and base.tem_qualquer(dono):
                forcar.add(dono)
            continue
        if base.tem_qualquer(dono):
            continue  # entidade removida: a remoção já aparece na prévia
        if dono != h and dono in base.doc.entitydb and dono not in res.entitydb:
            continue  # o dono (camada, bloco, estilo...) foi removido: já está nas linhas das tabelas
        outras += 1
    linhas = []
    if outras:
        linhas.append(f"outras alterações: {outras} (objetos não gráficos ou blocos anônimos que a prévia não sabe descrever)")
    return linhas, forcar


def _blocos_afetados(res, redefinidos: set[str]) -> set[str]:
    """Blocos redefinidos + os que os contêm (inserções aninhadas), em nomes do resultado."""
    if not redefinidos:
        return set()
    contem: dict[str, set[str]] = {}
    for blk in res.blocks:
        if blk.block_record.is_any_layout:
            continue
        for e in blk.query("INSERT"):
            contem.setdefault(e.dxf.name, set()).add(blk.name)
    afetados = set(redefinidos)
    fila = list(redefinidos)
    while fila:
        for pai in contem.get(fila.pop(), ()):
            if pai not in afetados:
                afetados.add(pai)
                fila.append(pai)
    return afetados


def _afetadas_indiretamente(efeitos: dict, depois: dict[str, tuple]) -> list[str]:
    """Handles (do resultado) cuja aparência muda por causa das tabelas, sem a entidade mudar."""
    camadas = {n.casefold(): props for n, props in efeitos["camadas"].items()}
    estilos = {n.casefold() for n in efeitos["estilos"]}
    dimstyles = {n.casefold() for n in efeitos["dimstyles"]}
    blocos = {n.casefold() for n in efeitos.get("blocos_afetados", set())}
    if not (camadas or estilos or dimstyles or blocos):
        return []
    saida = []
    for h, (e, _lay) in depois.items():
        t = e.dxftype()
        props = camadas.get(str(e.dxf.get("layer", "0")).casefold())
        if props:
            if props & {"ligada", "congelada", "plotável", "travada"}:
                saida.append(h)
                continue
            if "cor" in props and e.dxf.get("color", 256) == 256:
                saida.append(h)
                continue
            if "tipo de linha" in props and str(e.dxf.get("linetype", "ByLayer")).casefold() == "bylayer":
                saida.append(h)
                continue
            if "espessura" in props and e.dxf.get("lineweight", -1) == -1:
                saida.append(h)
                continue
        if blocos and t == "INSERT" and str(e.dxf.get("name", "")).casefold() in blocos:
            saida.append(h)
        elif estilos and t in ("TEXT", "MTEXT") and str(e.dxf.get("style", "Standard")).casefold() in estilos:
            saida.append(h)
        elif dimstyles and t == "DIMENSION" and str(e.dxf.get("dimstyle", "Standard")).casefold() in dimstyles:
            saida.append(h)
    return saida


class AplicadorScript(Aplicador):
    """Aplicador "pronto": estado/novos vêm da diferença entre a base e o resultado do script."""

    def __init__(self, base: Documento, item: dict) -> None:
        super().__init__(base)
        resultado, saida = item["doc"], item["saida"]
        self.doc = resultado
        self.msp = resultado.modelspace()
        self._calc = CalculadoraCaixas(resultado)
        self.saida = saida
        if item.get("diff") is None:
            item["diff"] = _diferenca(base.doc, resultado)
        if item.get("tabelas") is None:
            item["tabelas"] = self._tabelas_e_indiretas(base, resultado, item["diff"][0])
        estado, novos = item["diff"]
        self.estado.update(estado)
        tabelas, indiretas = item["tabelas"]
        self.tabelas = list(tabelas)
        for h, e in indiretas.items():
            if h not in self.estado:
                self.estado[h] = e
                self.forcar_modificadas.add(h)
        for e, lay in novos:
            self.contador += 1
            nh = f"novo-{self.contador}"
            self.novos[nh] = e
            self.layout_novos[nh] = lay
        if not self.estado and not self.novos and not self.tabelas:
            self._aviso("o script não mudou nada no desenho")
        if saida.strip():
            self._aviso("saída do script: " + saida.strip()[-500:])

    @staticmethod
    def _tabelas_e_indiretas(base: Documento, resultado, estado: dict) -> tuple[list[str], dict]:
        linhas, efeitos = _diferenca_tabelas(base, resultado)
        efeitos["blocos_afetados"] = _blocos_afetados(resultado, efeitos["blocos"])
        depois = _entidades_por_handle(resultado)
        base_hs = {h for h in depois if base.tem_qualquer(h)}
        candidatos = [h for h in _afetadas_indiretamente(efeitos, depois) if h in base_hs and h not in estado]
        escondidas, forcar = _mudancas_escondidas(base, resultado, estado, depois)
        linhas += escondidas
        vistos = set(candidatos)
        candidatos += [h for h in forcar if h in base_hs and h not in vistos]
        indiretas = {h: depois[h][0] for h in candidatos[:LIMITE_INDIRETAS]}
        if len(candidatos) > LIMITE_INDIRETAS:
            linhas.append(
                f"{len(candidatos)} entidades mudam por causa das tabelas, blocos anônimos ou objetos; "
                f"a prévia marca só {LIMITE_INDIRETAS}"
            )
        elif candidatos:
            linhas.append(f"{len(candidatos)} entidade(s) mudam por causa das tabelas, blocos anônimos ou objetos")
        return linhas, indiretas

    def aplicar(self, op):  # pragma: no cover - o resultado já vem pronto
        raise ErroOperacao("operação de script não se combina com outras")

    def mapa_handles(self) -> dict[str, str]:
        return {h: e.dxf.handle for h, e in self.novos.items() if e is not None}


def simular_script(base: Documento, op: OpScript) -> AplicadorScript:
    if base.projeto_id is None or base.versao is None:
        raise ErroOperacao("script precisa de um documento de projeto salvo")
    return AplicadorScript(base, rodar_script(base.projeto_id, base.versao, op.codigo))
