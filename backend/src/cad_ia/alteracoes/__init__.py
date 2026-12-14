"""Propostas de alteração: operações, prévia, aceitar/rejeitar e versões."""

from cad_ia.alteracoes.operacoes import (  # noqa: F401
    TIPOS_CRIAVEIS,
    Aplicador,
    ErroOperacao,
    contar_novos,
    impressao,
    matriz_espelho,
    matriz_transformacao,
    transformar_entidade,
)
from cad_ia.alteracoes.script_op import (  # noqa: F401
    AplicadorScript,
    limpar_cache_scripts,
    op_script_unica,
    rodar_script,
)
from cad_ia.alteracoes.propostas import (  # noqa: F401
    aceitar_proposta,
    atualizar_previa,
    calcular_previa,
    concluir_rascunho,
    criar_proposta,
    detectar_conflitos,
    handles_tocados,
    rejeitar_proposta,
    restaurar_versao,
    simular,
    validar_operacoes,
)
