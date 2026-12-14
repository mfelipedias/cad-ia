# Segurança

## O que você precisa saber antes de rodar

- **O app não tem autenticação nem contas de usuário.** Quem alcança a porta pode importar desenhos,
  enviar pedidos, **gastar a cota de IA** configurada (assinatura do Claude ou o modelo local) e fazer
  a IA **executar programas no sandbox**.
- **Não exponha o app à internet.** O padrão de `cad-ia serve` é `127.0.0.1` (só a própria máquina). Para
  acessar de outro aparelho, use uma VPN ou um proxy reverso com autenticação, e só então escute em
  outro endereço (`--host`).
- `CAD_IA_HOSTS` lista os hosts aceitos no cabeçalho `Host` (padrão `localhost,127.0.0.1,testserver`).
  Acrescente apenas os nomes que você realmente usa para acessar; aceita curinga (`*.exemplo.net`).
  Não é autenticação: só reduz ataques por nome de host (DNS rebinding).
- Os dados (`dados/`) são arquivos em disco sem criptografia; proteja o diretório como protegeria os desenhos.

## Sandbox da IA

A IA escreve programas curtos que o servidor executa. Eles rodam num subprocesso isolado, com camadas
de defesa em profundidade:

1. verificação de AST antes de executar (recusa construções perigosas);
2. **bubblewrap** (sem rede, sem home, sistema de arquivos mínimo e somente leitura, namespaces separados);
3. filtro **seccomp** (chamadas de sistema perigosas negadas);
4. gancho de auditoria do Python dentro do processo, limites de CPU, memória, tamanho e tempo.

Isso reduz o risco, **não o elimina**: é defesa em profundidade, não uma garantia. As limitações
conhecidas estão em `docs/ia.md` ("Limitações conhecidas"). Sem o `bwrap` instalado, a execução **falha
fechada** (a IA não executa programas), e o app avisa em `GET /api/saude`.

### Variáveis que nunca devem ser usadas em produção

- `CAD_IA_SCRIPT_SEM_ISOLAMENTO=1`: desliga o isolamento (só para diagnóstico em máquina descartável).
- `CAD_IA_DEPURAR=1`: inclui texto e resultados internos nos eventos (vaza conteúdo do desenho).
- `CAD_IA_SCRIPT_BWRAP=0`, `CAD_IA_SCRIPT_SECCOMP=0`: desligam camadas do sandbox.

## Desenhos de terceiros são entrada não confiável

Textos, nomes de camadas e atributos de um DWG/DXF entram no contexto da IA e podem conter instruções
escritas para enganá-la (injeção de prompt). Mitigações: a IA só **propõe** (a prévia e o aceite são
sempre seus), o original nunca é alterado e as revisões podem ser restauradas. Mesmo assim, confira a
prévia antes de aceitar, principalmente em desenhos que você não produziu. Arquivos DWG malformados
também podem explorar falhas dos conversores externos: converta arquivos de origem desconhecida em
ambiente isolado.

## Como relatar um problema

Use o **relato privado de vulnerabilidade do GitHub** (aba Security > Report a vulnerability) ou abra uma
issue sem detalhes de exploração pedindo contato. Não publique detalhes antes de uma correção.
