"""Propostas: prévia simulada, aceitar (com detecção de conflito), rejeitar, restaurar versão."""

from __future__ import annotations

import logging
import shutil
from typing import Iterable

from pydantic import TypeAdapter, ValidationError

from cad_ia.alteracoes.operacoes import Aplicador, ErroOperacao, impressao
from cad_ia.alteracoes.script_op import AplicadorScript, op_script_unica, rodar_script, simular_script
from cad_ia.armazenamento import (
    Conflito,
    ErroEntrada,
    agora,
    anexar_conversa,
    arquivo_temporario,
    caminho_versao,
    novo_id,
    obter_projeto,
    obter_proposta,
    registrar_versao,
    salvar_proposta,
    trava_projeto,
)
from cad_ia.documento import Documento, abrir_documento, ler_dxf, limpar_cache, registrar_documento
from cad_ia.modelos import (
    OpAdicionar,
    OpImportarBiblioteca,
    Operacao,
    OpModificar,
    OpRemover,
    OpTransformar,
    Previa,
    Proposta,
    Versao,
)

log = logging.getLogger("cad_ia.alteracoes")

_ops_adapter = TypeAdapter(list[Operacao])


def _sessao(gancho: str, projeto_id: str, *args) -> None:
    """Avisa a memória de sessão do projeto (destino da proposta, versão restaurada). A sessão é um extra: nunca derruba
    o aceite, a rejeição nem a restauração."""
    try:
        from cad_ia.armazenamento import sessao

        getattr(sessao, gancho)(projeto_id, *args)
    except Exception:  # noqa: BLE001
        log.warning("sessão: %s falhou (ignorado)", gancho, exc_info=True)


def validar_operacoes(operacoes: Iterable) -> list[Operacao]:
    try:
        return _ops_adapter.validate_python(
            [op.model_dump() if hasattr(op, "model_dump") else op for op in operacoes]
        )
    except ValidationError as e:
        raise ErroEntrada(f"operações inválidas: {e.errors()[0].get('msg')} em {e.errors()[0].get('loc')}") from None


def simular(proposta: Proposta, base: Documento | None = None) -> Aplicador:
    """Aplica as operações em cópias virtuais sobre a versão base (nada é gravado)."""
    if base is None:
        base = abrir_documento(proposta.projeto_id, proposta.versao_base)
    script = op_script_unica(proposta.operacoes)
    if script is not None:
        return simular_script(base, script)
    if any(isinstance(op, OpImportarBiblioteca) for op in proposta.operacoes):
        # traz blocos/linetypes: só num desenho privado (o do cache é compartilhado e não pode mudar)
        if base.projeto_id is None or base.versao is None:
            raise ErroOperacao("importar_biblioteca precisa de um desenho de projeto")
        privado = ler_dxf(caminho_versao(base.projeto_id, base.versao))
        ap = Aplicador(base, privado)
    else:
        ap = Aplicador(base)
    ap.aplicar_todas(proposta.operacoes)
    return ap


def calcular_previa(proposta: Proposta) -> Previa:
    """Prévia da proposta sobre a sua versão base, sem gravar nada."""
    return simular(proposta).previa()


def atualizar_previa(proposta: Proposta) -> Proposta:
    """Recalcula `previa` e `avisos` da proposta (não grava)."""
    ap = simular(proposta)
    proposta.previa = ap.previa()
    proposta.avisos = list(ap.avisos)
    return proposta


def concluir_rascunho(proposta: Proposta) -> Proposta:
    """Fecha um rascunho: com operações vira 'pendente' (com prévia); sem operações fica rascunho."""
    if proposta.operacoes:
        atualizar_previa(proposta)
        proposta.status = "pendente"
    salvar_proposta(proposta)
    return proposta


def criar_proposta(projeto_id: str, descricao: str, operacoes: list, pedido_id: str | None = None) -> Proposta:
    """Proposta manual (API): validada, com prévia, status 'pendente'."""
    projeto = obter_projeto(projeto_id)
    ops = validar_operacoes(operacoes)
    if not ops:
        raise ErroEntrada("a proposta precisa de ao menos uma operação")
    proposta = Proposta(
        id=novo_id(),
        projeto_id=projeto_id,
        versao_base=projeto.versao_atual,
        descricao=descricao or "",
        status="pendente",
        criada_em=agora(),
        operacoes=ops,
        pedido_id=pedido_id,
    )
    atualizar_previa(proposta)
    salvar_proposta(proposta)
    return proposta


def handles_tocados(operacoes: Iterable[Operacao]) -> set[str]:
    tocados: set[str] = set()
    for op in operacoes:
        if isinstance(op, (OpRemover, OpModificar)):
            tocados.add(op.handle)
        elif isinstance(op, OpTransformar):
            tocados.update(op.handles)
    return {h for h in tocados if not h.startswith("novo-")}


def detectar_conflitos(proposta: Proposta, versao_atual: int, tocados: set[str] | None = None) -> list[str]:
    """Handles que a proposta toca e que foram removidos/modificados depois da versão base."""
    if tocados is None:
        tocados = handles_tocados(proposta.operacoes)
    if not tocados or proposta.versao_base == versao_atual:
        return []
    base = abrir_documento(proposta.projeto_id, proposta.versao_base)
    atual = abrir_documento(proposta.projeto_id, versao_atual)
    conflitos = []
    for h in sorted(tocados):
        if not base.tem_qualquer(h):
            continue  # a validação da operação acusa
        if not atual.tem_qualquer(h):
            conflitos.append(f"{h} (apagada depois da versão {proposta.versao_base})")
            continue
        ib = impressao(base.entidade_dxf(h), base.doc.dxfversion)
        ia = impressao(atual.entidade_dxf(h), atual.doc.dxfversion)
        if ib != ia:
            conflitos.append(f"{h} (modificada depois da versão {proposta.versao_base})")
    return conflitos


def aceitar_proposta(proposta_id: str) -> tuple[Proposta, Versao]:
    """Aplica a proposta na versão atual e grava uma versão nova.

    Se a versão base não é a atual, só aplica quando nenhuma entidade tocada mudou depois
    (senão: Conflito, HTTP 409).
    """
    proposta = obter_proposta(proposta_id)
    with trava_projeto(proposta.projeto_id):
        proposta = obter_proposta(proposta_id)
        if proposta.status not in ("pendente", "rascunho"):
            raise Conflito(f"a proposta já está {proposta.status}")
        if not proposta.operacoes:
            raise ErroEntrada("a proposta não tem operações")
        projeto = obter_projeto(proposta.projeto_id)
        atual = projeto.versao_atual
        script = op_script_unica(proposta.operacoes)
        if script is not None:
            versao, previa_final, avisos = _aceitar_script(proposta, script, atual)
        else:
            versao, previa_final, avisos = _aceitar_operacoes(proposta, atual)
        proposta.status = "aceita"
        proposta.versao_resultante = versao.numero
        proposta.previa = previa_final
        proposta.avisos = list(dict.fromkeys(proposta.avisos + avisos))
        salvar_proposta(proposta)
    anexar_conversa(
        proposta.projeto_id,
        {"tipo": "proposta_aceita", "proposta_id": proposta.id, "versao": versao.numero, "descricao": proposta.descricao},
    )
    _sessao("ao_aceitar", proposta.projeto_id, proposta.id, versao.numero)
    return proposta, versao


def _resumo_previa(previa: Previa) -> dict:
    """O que a prévia mostra ao engenheiro, para comparar a prévia aprovada com a do aceite."""
    return {
        "removidas": sorted(e.handle for e in previa.removidas),
        "modificadas": sorted(m.depois.handle for m in previa.modificadas),
        "adicionadas": sorted(e.tipo for e in previa.adicionadas),
        "tabelas": list(previa.tabelas),
    }


def _diferencas_de_previa(aprovada: Previa, final: Previa) -> list[str]:
    a, b = _resumo_previa(aprovada), _resumo_previa(final)
    motivos = []
    if a["removidas"] != b["removidas"]:
        extra = sorted(set(b["removidas"]) - set(a["removidas"]))
        motivos.append(
            f"removeria {len(b['removidas'])} entidade(s) (a prévia mostrava {len(a['removidas'])})"
            + (f", inclusive {', '.join(extra[:10])}" if extra else "")
        )
    if a["modificadas"] != b["modificadas"]:
        motivos.append(f"modificaria {len(b['modificadas'])} entidade(s) (a prévia mostrava {len(a['modificadas'])})")
    if a["adicionadas"] != b["adicionadas"]:
        motivos.append(f"criaria {len(b['adicionadas'])} entidade(s) (a prévia mostrava {len(a['adicionadas'])})")
    if a["tabelas"] != b["tabelas"]:
        novas = [t for t in b["tabelas"] if t not in a["tabelas"]]
        sumidas = [t for t in a["tabelas"] if t not in b["tabelas"]]
        detalhe = "; ".join([*(f"agora: {t}" for t in novas[:5]), *(f"não mais: {t}" for t in sumidas[:5])])
        motivos.append(f"as mudanças de tabela mudaram ({detalhe or 'ordem diferente'})")
    return motivos


def _aceitar_script(proposta: Proposta, script, atual: int):
    """Roda o script de novo (na versão atual) e grava o resultado como versão nova.

    Se a base ficou para trás: só aceita quando nada do que o script mexeu na base mudou depois
    E quando o resultado na versão atual é o mesmo que a prévia aprovada mostrou (um script só de
    tabelas, como o purge, não toca entidade nenhuma e passaria pela primeira checagem)."""
    sim_base = None
    if proposta.versao_base != atual:
        sim_base = simular_script(abrir_documento(proposta.projeto_id, proposta.versao_base), script)
        tocados = set(sim_base.estado)
        conflitos = detectar_conflitos(proposta, atual, tocados)
        if conflitos:
            raise Conflito(
                "a planta mudou depois desta proposta e o script mexe em entidades alteradas: "
                + ", ".join(conflitos[:20])
                + ". Peça um ajuste para refazer a proposta sobre a versão atual."
            )
    base_atual = abrir_documento(proposta.projeto_id, atual)
    tmp = arquivo_temporario(proposta.projeto_id)
    try:
        try:
            item = rodar_script(proposta.projeto_id, atual, script.codigo, destino=tmp)
        except ErroOperacao as e:
            if proposta.versao_base != atual:
                raise Conflito(f"o script não roda mais sobre a versão atual: {e}") from None
            raise
        sim = AplicadorScript(base_atual, item)
        previa_final = sim.previa()
        if sim_base is not None:
            motivos = _diferencas_de_previa(sim_base.previa(), previa_final)
            if motivos:
                raise Conflito(
                    "o desenho mudou desde a prévia e o script agora faria outra coisa: "
                    + "; ".join(motivos)
                    + ". Gere a proposta de novo sobre a versão atual."
                )
        versao = registrar_versao(
            proposta.projeto_id, tmp, descricao=proposta.descricao or script.descricao or "Script aceito",
            proposta_id=proposta.id,
        )
    finally:
        tmp.unlink(missing_ok=True)
    try:
        registrar_documento(Documento(item["doc"], proposta.projeto_id, versao.numero))
    except Exception:  # o cache é só otimização
        log.exception("falha ao indexar a versão nova em memória")
    return versao, previa_final, list(sim.avisos)


def _camadas_citadas(operacoes: Iterable[Operacao]) -> set[str]:
    nomes: set[str] = set()
    for op in operacoes:
        if isinstance(op, OpAdicionar) and op.entidade.camada:
            nomes.add(str(op.entidade.camada).strip())
        elif isinstance(op, OpModificar) and isinstance(op.alteracoes, dict) and op.alteracoes.get("camada"):
            nomes.add(str(op.alteracoes["camada"]).strip())
    return nomes


def _camadas_sumidas(proposta: Proposta, atual: int) -> list[str]:
    """Camadas que a proposta usa, existiam na base e não existem mais (renomeadas/apagadas
    depois): aplicar recriaria a camada velha com propriedades padrão."""
    nomes = _camadas_citadas(proposta.operacoes)
    if not nomes:
        return []
    base = {c.dxf.name.casefold() for c in abrir_documento(proposta.projeto_id, proposta.versao_base).doc.layers}
    agora_ = {c.dxf.name.casefold() for c in abrir_documento(proposta.projeto_id, atual).doc.layers}
    return sorted(n for n in nomes if n.casefold() in base and n.casefold() not in agora_)


def _aceitar_operacoes(proposta: Proposta, atual: int):
    if proposta.versao_base != atual:
        conflitos = detectar_conflitos(proposta, atual)
        if conflitos:
            raise Conflito(
                "a planta mudou depois desta proposta e ela mexe em entidades alteradas: "
                + ", ".join(conflitos)
                + ". Peça um ajuste para refazer a proposta sobre a versão atual."
            )
        sumidas = _camadas_sumidas(proposta, atual)
        if sumidas:
            raise Conflito(
                f"a camada {', '.join(sumidas)} foi renomeada ou apagada depois desta proposta; aplicar "
                "recriaria a camada antiga com propriedades padrão. Gere a proposta de novo."
            )
    base_atual = abrir_documento(proposta.projeto_id, atual)
    # prévia de referência sobre a versão atual (também valida tudo antes de gravar)
    try:
        sim = simular(proposta, base_atual)
    except ErroOperacao as e:
        if proposta.versao_base != atual:
            raise Conflito(f"a proposta não se aplica mais à versão atual: {e}") from None
        raise
    previa_final = sim.previa()
    # Edita uma CÓPIA independente, relida do arquivo da versão: o Documento do cache continua
    # sendo a versão `atual` intacta para quem ainda está lendo (render de prancha, consultas),
    # que senão veria (e gravaria em cache) o conteúdo da versão nova com o número da antiga.
    doc = ler_dxf(caminho_versao(proposta.projeto_id, atual))
    ap = Aplicador(base_atual, doc)
    ap.aplicar_todas(proposta.operacoes)
    tmp = arquivo_temporario(proposta.projeto_id)
    try:
        doc.saveas(tmp)
        versao = registrar_versao(
            proposta.projeto_id,
            tmp,
            descricao=proposta.descricao or "Proposta aceita",
            proposta_id=proposta.id,
        )
    finally:
        tmp.unlink(missing_ok=True)
    # tira as versões antigas do cache (como antes: RAM); quem ainda as segura continua lendo
    # um desenho íntegro, que o coletor solta quando terminar
    limpar_cache(proposta.projeto_id)
    try:
        novo = Documento(doc, proposta.projeto_id, versao.numero)
        registrar_documento(novo)
    except Exception:  # o cache é só otimização
        log.exception("falha ao indexar a versão nova em memória")
    else:
        try:  # índice semântico da versão nova em segundo plano; falha não afeta o aceite
            from cad_ia.documento.indice_servico import agendar

            agendar(novo)
        except Exception:  # noqa: BLE001
            log.warning("índice semântico: não consegui agendar o cálculo", exc_info=True)
    return versao, previa_final, list(sim.avisos)


def rejeitar_proposta(proposta_id: str) -> Proposta:
    proposta = obter_proposta(proposta_id)
    with trava_projeto(proposta.projeto_id):
        proposta = obter_proposta(proposta_id)
        if proposta.status == "aceita":
            raise Conflito("a proposta já foi aceita; para desfazer, restaure uma versão anterior")
        proposta.status = "rejeitada"
        salvar_proposta(proposta)
    anexar_conversa(proposta.projeto_id, {"tipo": "proposta_rejeitada", "proposta_id": proposta.id})
    _sessao("ao_rejeitar", proposta.projeto_id, proposta.id)
    return proposta


def restaurar_versao(projeto_id: str, numero: int) -> Versao:
    """Cria uma versão nova com o conteúdo idêntico ao da versão `numero`."""
    with trava_projeto(projeto_id):
        origem = caminho_versao(projeto_id, numero)
        tmp = arquivo_temporario(projeto_id)
        try:
            shutil.copyfile(origem, tmp)
            versao = registrar_versao(projeto_id, tmp, descricao=f"Restauração da versão {numero}")
        finally:
            tmp.unlink(missing_ok=True)
    anexar_conversa(projeto_id, {"tipo": "versao_restaurada", "de": numero, "versao": versao.numero})
    _sessao("ao_restaurar", projeto_id, numero, versao.numero)
    return versao
