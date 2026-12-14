"""Ferramentas elétricas (Fase 3): catálogo de símbolos, quantitativo, quadro de cargas e NBR 5410.

Organização:
- texto, unidades, geometria: utilidades puras;
- catalogo: catálogo de símbolos (global + ajustes por projeto) e classificação de blocos;
- pontos: extrai os pontos elétricos (categoria, circuito, potência, fases) de list[Entidade];
- quantitativo, quadro, nbr5410, verificacoes: contas determinísticas (funções puras);
- desenho: monta operações de proposta (numerar circuitos, desenhar o quadro de cargas);
- servico: cola com o núcleo (abrir_documento/obter_projeto);
- ferramentas: ferramentas da IA (grupo "eletrica"); api: rotas HTTP.

Contas de engenharia são feitas aqui, nunca pela IA. Fontes e hipóteses: docs/eletrica.md.
"""
