"""Operações de proposta a partir dos modelos: inserir símbolo igual ao exemplar e desenhar percurso."""

from __future__ import annotations

from cad_ia.modelos import BlocoInfo, NovaEntidade, OpAdicionar, OpModificar
from cad_ia.modelos_projeto import percurso as P
from cad_ia.modelos_projeto.esquema import ModeloPercurso, ModeloSimbolo, ajustar_valor


class ErroUso(ValueError):
    pass


def inserir_ops(doc, m: ModeloSimbolo, pontos: list[list[float]], atributos: dict[str, str] | None = None,
                rotacao: float | None = None, camada: str | None = None) -> tuple[list, list[str], list[str]]:
    """(operações, avisos, tags sem valor). Atributos: o que veio, ajustado ao formato do modelo; o resto
    fica com o valor do exemplar se for igual em todas as ocorrências, senão vazio (a IA/usuário preenche)."""
    nome = doc.bloco_existe(m.bloco)
    if nome is None and m.origem_modelo == "programa":
        nome = m.bloco  # entra na proposta pela operação importar_biblioteca (ver programa.op_importar)
    if nome is None:
        raise ErroUso(f"o bloco {m.bloco} do modelo '{m.nome}' não existe neste desenho")
    if not pontos:
        raise ErroUso("informe o ponto de inserção")
    avisos: list[str] = []
    atributos = atributos or {}
    tags = {t.casefold(): t for t in m.atributos}
    valores: dict[str, str] = {}
    for k, v in atributos.items():
        tag = tags.get(str(k).casefold())
        if tag is None:
            raise ErroUso(f"o modelo '{m.nome}' não tem o atributo {k!r} (atributos: {', '.join(m.atributos) or 'nenhum'})")
        novo, aviso = ajustar_valor(m.atributos[tag], str(v))
        valores[tag] = novo
        if aviso:
            avisos.append(f"{tag}: {aviso}")
    sem_valor = []
    for tag, a in m.atributos.items():
        if tag in valores:
            continue
        if a.constante:
            valores[tag] = a.exemplo
        else:
            valores[tag] = ""
            sem_valor.append(tag)
    ops = []
    for p in pontos:
        ops.append(OpAdicionar(entidade=NovaEntidade(
            tipo="INSERT", camada=camada or m.camada, geometria={"ponto": [float(p[0]), float(p[1])]},
            bloco=BlocoInfo(nome=nome, atributos=dict(valores), escala=m.escala,
                            rotacao=m.rotacao if rotacao is None else rotacao))))
    return ops, avisos, sem_valor


def _ops_do_desenho(d: P.DesenhoPercurso, primeiro_novo: int) -> list:
    ops: list = []
    n = primeiro_novo
    for t in d.tracos:
        tipo = "LINE" if len(t.pontos) == 2 else "LWPOLYLINE"
        if tipo == "LINE":
            g = {"inicio": list(t.pontos[0]), "fim": list(t.pontos[1])}
        else:
            g = {"pontos": [list(p) for p in t.pontos], "fechada": False}
        cor = t.perfil.cor if t.perfil else None
        ops.append(OpAdicionar(entidade=NovaEntidade(tipo=tipo, camada=t.camada, cor=cor, geometria=g)))
        n += 1
        alt = {}
        if t.perfil and not t.perfil.tipo_linha_da_camada:
            alt["tipo_linha"] = t.perfil.tipo_linha
        if t.perfil and t.perfil.espessura is not None:
            alt["espessura"] = t.perfil.espessura
        if alt:
            ops.append(OpModificar(handle=f"novo-{n}", alteracoes=alt))
    if d.texto:
        x = d.texto
        ops.append(OpAdicionar(entidade=NovaEntidade(tipo="TEXT", camada=x["camada"], geometria={
            "ponto": x["ponto"], "texto": x["texto"], "altura": x["altura"], "rotacao": x["rotacao"]})))
    return ops


def percurso_ops(doc, m: ModeloPercurso, pontos, largura=None, variante=None, tampa=None, texto=None,
                 primeiro_novo: int = 0) -> tuple[list, list[str]]:
    try:
        d = P.desenhar(m, pontos, largura, variante, tampa, texto, doc.altura_texto_tipica())
    except P.ErroPercurso as e:
        raise ErroUso(str(e)) from None
    return _ops_do_desenho(d, primeiro_novo), d.avisos
