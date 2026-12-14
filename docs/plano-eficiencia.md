# Plano de reestruturação da IA: rápida, barata e viável no modelo local

Escrito em 14/12/2026, a partir de 17 pedidos reais de uso gravados durante o desenvolvimento e da leitura do
código em `backend/src/cad_ia/ia/`. Complementa o `plano.md`; não muda os cinco princípios de lá
(original intocado, IA só propõe, dados e não só imagem, conta em código, fidelidade medida).

## 1. O problema, medido

| pedido | provedor | idas | tokens de entrada | saída | tempo | resultado |
|---|---|---|---|---|---|---|
| "aproxime essa instalação do muro" | Opus | 2 | 43 513 | 1 498 | ~1 min | só devolveu uma pergunta |
| "aproxime tudo do muro, colado" | Opus | 14 | 527 995 | 16 243 | 4 min 43 s | proposta (US$ 0,75 equivalente) |
| "alinhe esses elementos depois da canaleta" | Qwen local | 3 | 49 927 | 13 134 | 2 min 36 s | estourou o limite sem responder |
| "apagar tudo dentro do retângulo" | Opus | 41 chamadas | não gravado | — | 4 min 26 s | parou no limite de 40, pela metade |

Causas, em ordem de peso:

1. **Laço de ferramentas que reenvia tudo.** Cada ida custa ~20 mil tokens de base (definições,
   prompt, contexto, imagem) e o custo cresce com o número de idas.
2. **Dados do desenho passam pelo modelo.** Listas de entidades entram como resultado e handles
   voltam como argumento, em lotes de centenas.
3. **Geometria feita de cabeça.** O Qwen gastou 13 mil tokens de raciocínio em trigonometria.
4. **Conferência por imagem.** Um `ver_regiao` de 1400–1600 px depois de quase toda edição; no
   local, ~20 s de CPU por imagem.
5. **Sem memória entre pedidos.** Cada pedido redescobre o desenho, mesmo sendo continuação.
6. **Um modelo só para tudo.** O Opus atende também o que é trivial.
7. **Stubs do Claude confundem.** O esquema livre fez o modelo mandar o código dentro de
   `additionalProperties` e perder chamadas.

## 2. Arquitetura alvo

```
pedido + marcações
      │
      ▼
 Nível 0: sem IA ── comandos reconhecidos por regra (apagar, mover, trocar camada/atributo/texto)
      │ não reconheceu
      ▼
 Nível 1: plano único ── modelo barato (Haiku ou local), contexto mínimo, sem imagem,
      │                   devolve UM programa curto contra a API `cad`
      │ falhou na checagem, ou pedido marcado como difícil
      ▼
 Nível 2: agente ── Opus, mesma API `cad`, pode consultar, ver imagem e iterar (poucas idas)

 Em todos os níveis:
   ficha do projeto + índice semântico (calculados na importação, sem IA)
   conjuntos no servidor (S1, G12…), nunca listas de handles
   execução no sandbox → checagem determinística → proposta com prévia
```

O que muda de papel:

- A IA deixa de ser um operador que chama 59 ferramentas uma a uma e passa a ser um **planejador
  que escreve um programa curto**. O servidor executa, confere e monta a proposta.
- O registro de ferramentas (`ferramentas_cad/`) continua existindo como **implementação** da API
  `cad` e do servidor MCP; deixa de ser enviado inteiro ao modelo.

## 3. Fases

Cada fase termina rodando o banco de pedidos da Fase 0 e comparando com a anterior. Uma fase só
fica se melhorar tokens ou tempo sem piorar o acerto.

### Fase 0: medir (pré-requisito de tudo)

- Gravar `uso` em todo pedido, nos três provedores, com tokens por ida e tamanho de cada resultado
  de ferramenta (hoje os pedidos antigos têm `uso: null` e os eventos guardam só o resumo).
- Medir de onde vêm os ~20 mil tokens de base do Claude: quanto é nosso (definições, prompt,
  contexto, imagem) e quanto é do Claude Code embutido no Agent SDK.
- Montar um **banco de ~15 pedidos reais** em `tests/test_ia_real.py`, sobre a planta sintética e
  um DWG real: os 4 da tabela acima, os 5 já existentes e casos de apagar, mover, trocar atributo,
  inserir símbolo, substituir texto em lote e pergunta ambígua. Critério automático de acerto por
  pedido; saída: idas, tokens, tempo, acerto.
- Arquivos: `ia/orquestrador.py`, `ia/pedidos.py`, `ia/provedores/*.py`, `tests/test_ia_real.py`.

### Fase 1: conjuntos no servidor e resultados enxutos

- Toda consulta (`consultar_regiao`, `buscar`, `selecionar`) passa a devolver **resumo + nome de
  conjunto** (`S3: 2 194 entidades; LINE 1 404, LWPOLYLINE 338…; camadas PAREDE 468…`) e no máximo
  ~20 linhas de amostra. Lista completa só com pedido explícito e teto.
- Operações de conjunto: união, diferença, filtro por tipo/camada/bloco sobre um conjunto já
  existente, sem repassar handles.
- Toda ferramenta de edição aceita `selecao`; `handles` fica para casos pontuais (até ~20).
- Baixar `LIMITE_TEXTO_RESULTADO` (30 mil caracteres) para algo em torno de 4 mil.
- Corrigir os stubs do Claude: esquema real mínimo no lugar de `additionalProperties: true`.
- Arquivos: `documento/selecao.py`, `ferramentas_cad/cad.py`, `ia/execucao.py`,
  `ia/provedores/claude.py`.
- Meta: "apagar tudo dentro do retângulo" em 1–2 idas, nunca mais batendo no limite de chamadas.

### Fase 2: geometria e conferência em código

- Funções de geometria de alto nível, determinísticas: `distancia(a, b)`,
  `aproximar(sel, de=ref, folga=)`, `alinhar(sel, ref)`, `deslocar_perpendicular(sel, ref, d)`,
  `grudar(ponto)`.
- `mover_com_conexoes(sel, …)`: move símbolos levando as pontas de eletroduto encostadas nas
  portas do bloco, e recusa quando criaria trecho torto. Ideia portada de
  `symbol_normalization.py` do autocad-mcp (MIT).
- Toda edição devolve uma **checagem determinística**: o que mudou por tipo e camada, o que ficou
  dentro da área marcada, pontas soltas, sobreposições. É o que a IA lê no lugar da imagem.
- `com_previa: true` opcional nas ferramentas de edição devolve a imagem na mesma chamada, em vez
  de um `ver_regiao` separado.
- Imagem menor por padrão (768 px; hoje 1400) e fora do contexto inicial quando o pedido não é
  espacial.
- Arquivos: novo `ferramentas_cad/geometria_alto_nivel.py`, `ferramentas_cad/cad.py`,
  `alteracoes/propostas.py`, `ia/contexto.py`, `ia/prompt.py`.
- Meta: "aproxime tudo do muro" sem trigonometria no raciocínio e sem reescrever script.

### Fase 3: índice semântico e ficha do projeto

Calculados uma vez na importação e a cada versão nova, sem IA, guardados ao lado da versão.

- **Folhas e molduras**: retângulos grandes que contêm desenho ("folha do corte", "implantação").
- **Grupos**: entidades que formam um objeto (símbolo + texto ao lado, mini planta, carimbo), por
  proximidade e contenção. Cada grupo recebe id (`G12`), caixa, contagem e um rótulo.
- **Estrutura elétrica**: quadros, circuitos e seus pontos, trechos de eletroduto e a que símbolos
  encostam; padrão de identificação do circuito (atributo ou texto). Reaproveita `eletrica/`.
- **Referências**: muros, paredes, canaletas e eixos por camada, como linhas de referência nomeadas.
- **Ficha do projeto** (~300 tokens): unidades, escala, camadas com papel, blocos com papel,
  padrão de circuito, folhas. Substitui a lista de até 400 entidades do contexto inicial.
- A pré-seleção das marcações passa a apontar grupos ("M1 → G12: mini planta de implantação,
  466 entidades") em vez de contagens soltas.
- Arquivos: novo `documento/indice.py`, `armazenamento/importacao.py`, `ia/contexto.py`,
  `eletrica/servico.py`.
- Meta: contexto inicial abaixo de ~2 mil tokens sem imagem.

### Fase 4: plano único (a mudança principal)

- Biblioteca `cad` de alto nível, usada dentro do sandbox de `script/` que já existe:

  ```python
  s = cad.dentro("M1")                      # conjunto, não lista
  cad.apagar(s - s.camada("PAREDE"))
  t = cad.grupo("G12"); cad.aproximar(t, de=cad.ref("muro"), folga=0.6)
  cad.atributo(cad.dentro("M2").bloco("TUG"), CIRCUITO="5")
  ```

  Ela chama as mesmas funções do registro; o ezdxf cru continua disponível como saída de emergência.
- O modelo recebe **uma cola da API** (~1,5 mil tokens) no lugar das definições de ferramenta, a
  ficha do projeto, as marcações com seus conjuntos e o pedido. Devolve um programa de 5–15 linhas
  ou uma pergunta.
- O servidor executa, roda a checagem da Fase 2 e monta a proposta. Se o programa falhar ou a
  checagem acusar problema, volta **uma** vez ao modelo com o erro resumido; depois escala.
- A proposta guarda o programa (como já guarda o `OpScript`), então prévia e aceite repetem a
  mesma execução.
- Ferramentas consolidadas para o modo agente (Nível 2) e para o MCP: poucas ferramentas com
  `operacao` + `dados`, uma linha por operação na descrição e validação pydantic no servidor
  (formato do autocad-mcp, com a validação que ele não tem).
- Arquivos: novo `script/api_cad.py`, `script/_executor.py`, `ia/prompt.py`, `ia/orquestrador.py`,
  `ia/catalogo.py`, `ia/mcp_servidor.py`.
- Meta: a maioria dos pedidos em 1 ida, com menos de ~5 mil tokens de entrada.

### Fase 5: três níveis e escolha de modelo

- **Nível 0**: ampliar `e_comando_apagar` para uma pequena gramática de comandos (apagar, mover
  por distância, copiar, girar, trocar camada, trocar atributo, substituir texto). Na interface,
  os mesmos comandos viram botões sobre a seleção, sem passar pelo chat.
- **Nível 1**: plano único com `claude-rapido` (Haiku 5.5) ou o local. No local: sem imagem por
  padrão, raciocínio limitado e `max_tokens` proporcional ao tamanho esperado do programa.
- **Nível 2**: Opus, só quando o Nível 1 falha duas vezes, quando o pedido cria ou posiciona algo
  novo sem referência clara, ou quando o usuário pede.
- O usuário continua podendo forçar o provedor. O evento `status` mostra o nível usado.
- Definir `CAD_IA_CLAUDE_ESFORCO` por nível em vez de um valor global.
- Arquivos: `ia/orquestrador.py`, `ia/provedores/*.py`, `config.py`, `frontend/src/telas/Editor.tsx`.

### Fase 6: sessão por projeto

- Guardar por projeto um **resumo curto** do que já foi descoberto e decidido (qual camada é o
  muro, que o circuito fica no atributo `CIRCUITO`, o que foi apagado na versão anterior, a
  pergunta pendente e a resposta dada).
- O resumo entra no contexto no lugar das "últimas 6 trocas"; "pronto" e "ainda tem desenho aqui"
  deixam de recomeçar do zero.
- Uma pergunta da IA fica registrada como pendente, e a resposta do usuário é ligada a ela.
- Arquivos: `ia/contexto.py`, `ia/pedidos.py`, `armazenamento/base.py`.

### Fase 7 (decisão, não obrigatória): API direta no lugar do Agent SDK

Só se a Fase 0 mostrar que o Claude Code embutido pesa nos tokens de base ou no tempo de
arranque. Dá controle total do cache e do contexto, mas troca a assinatura por cobrança por token.
Com o plano único em Haiku 5.5 (US$ 0,10/0,50 por milhão de tokens), o custo por pedido tende a
ser de frações de centavo; a decisão é sua.

## 4. Ordem e dependências

```
Fase 0 ─► Fase 1 ─► Fase 2 ─┬─► Fase 4 ─► Fase 5
                    Fase 3 ─┘             Fase 6 (independente, depois da 3)
                                          Fase 7 (só com os números da 0)
```

- Fases 1 e 2 já dão ganho com a arquitetura atual e são as de menor risco.
- A Fase 4 depende das três anteriores: sem conjuntos, geometria em código e índice, o programa
  único não cabe em 15 linhas.
- A Fase 5 só faz sentido com o plano único funcionando.

## 5. Riscos

- **Índice semântico errado** (grupo que junta o que não devia): o rótulo é sugestão, a seleção
  real continua sendo geométrica e a prévia mostra o que entra.
- **Programa único errado sem a IA ver o resultado**: a checagem determinística e a prévia
  obrigatória seguram; a escalada para o Nível 2 cobre o que sobrar.
- **Gramática do Nível 0 interpretando demais**: só casa com frase inteira reconhecida, como o
  atalho de apagar faz hoje; qualquer qualificador vai para a IA.
- **Regressão de acerto ao trocar de modelo**: por isso o banco da Fase 0 roda a cada fase.

## 6. O que não muda

Propostas, versões, prévia colorida, aceite e rejeição, auditoria de fidelidade, módulo elétrico,
sandbox de scripts e servidor MCP continuam como estão. A reestruturação é da camada entre o
pedido e a proposta.

## 7. Situação em 14/12/2026

O que foi feito, por fase (código em `backend/src/cad_ia/`, números medidos no Qwen local salvo onde dito; detalhes e a tabela final em `docs/ia.md`):

| fase | feito | resultado medido |
|---|---|---|
| 0 | `Pedido.uso` gravado sempre (idas, tokens por ida, resultados, imagens, segundos, tamanho inicial); banco de pedidos reais `tests/test_ia_real.py` | base: ~740 mil tokens de entrada e ~17 min nas 18, 17/18 |
| 1 | conjuntos no servidor (S1, G12, ANT...), resultados enxutos, `combinar_selecao`, stubs do Claude corrigidos | pedidos de conjunto sem listas de handles |
| 2 | geometria e checagem em código (`aproximar`, `alinhar`, `deslocar`, `grudar`...); toda edição devolve `checagem` | sem trigonometria no raciocínio do modelo |
| 3 | índice semântico (folhas, grupos, estrutura elétrica, referências) e ficha do projeto | contexto inicial ~2 a 2,7 mil caracteres, sem imagem no local |
| 4 | modo plano: UM programa `cad.*` por pedido, executado no sandbox sem acesso ao desenho; ferramentas consolidadas (8) para o agente e o MCP | banco 54/54; ~40 mil tokens de entrada para 18 pedidos |
| 5 | três níveis: comandos sem IA (apagar, mover, copiar, girar, camada, circuito, legenda), plano barato, agente escalado com teto (6 idas, 40 mil tokens); provedor por nível | 12 de 54 pedidos do banco sem modelo; nenhuma escalada |
| 6 | sessão por projeto (fatos, últimos pedidos, pergunta pendente, conjuntos `ANT`), `cad.anotar`, posicionamento junto a parede/porta em código | validação com conversa 37/57 -> 51/57 |
| fecho | `Item.texto`/`.bloco` nunca `None` (causa de `val_texto_condicional`); modelos do projeto na ficha, na API `cad` (`inserir`, `percurso`, `modelos`, `conferir_legenda`, `gerar_legenda`), no agente/MCP e na legenda sem IA | casos de modelos 3/15 -> 15/15 |

Números finais (3 rodadas no Qwen local; 1 no Haiku `claude-rapido`): banco original 53/54 no Qwen (17/18 no Haiku) com ~40 mil tokens de entrada e ~35 s por rodada de 18;
validação de 24 casos 67/72 no Qwen (21/24 no Haiku), 52 a 101 mil tokens de entrada por rodada, 56 a 76 s. Contra a base de 14/12 (~740 mil tokens, ~17 min): -95% de entrada, -97% de tempo no banco.

Pendências e o que NÃO foi feito ou medido:
- **Fase 7 (API direta no lugar do Agent SDK) não foi feita.** Decisão do autor: troca assinatura por cobrança por token; no Haiku a maior parte da entrada medida é leitura de cache (209 mil de cache contra 64 novos em 24 casos; não separei quanto é do Claude Code embutido), então a decisão depende de custo real.
- **Nada foi medido no Opus** (`claude`) com o código novo: o nível 2 em produção, o esforço por nível e o limite de saída do plano no Claude só foram verificados no Haiku (1 rodada) e com provedores simulados.
- **Modelos do projeto, etapa 2:** símbolos explodidos (traços soltos) e blocos diferentes ainda são recusados na definição; a IA só usa o que o usuário confirmou (não confirma sugestões sozinha).
- **Riscos residuais do sandbox** (isolamento depende do bubblewrap instalado; limites e proteções em `docs/ia.md`, "Proteções", "Endurecimento" e "Limitações conhecidas"): o programa do plano não vê o desenho, mas código de modelo em sandbox nunca é risco zero; a prévia obrigatória continua sendo a rede de segurança.
- **Itens instáveis do banco** (falham em parte das rodadas do Qwen, sem regressão atribuível): `val_grupo_apto_inteiro`, `val_seq_aquelas`, `val_apagar_menos_tomadas`, `apagar_tipo_na_area`, `atributo_lote_potencia`, `val_interruptor_ao_lado_da_porta`; cada um está com a nota do oráculo em `docs/ia.md`, "Medição final".
- Ressalva de método: o banco de validação deixou de ser 100% independente (correções posteriores olharam suas falhas); os 5 casos de modelos foram escritos antes da implementação, mas dois ajustaram o preparo (marcação do quadro, área da legenda) depois da primeira rodada.
