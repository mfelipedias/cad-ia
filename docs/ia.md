# Camada de IA do CAD-IA

Código em `backend/src/cad_ia/ia/`. A IA nunca edita o desenho: ela monta uma **proposta** com
operações, que o engenheiro aceita ou rejeita.

## Arquivos

| arquivo | papel |
|---|---|
| `orquestrador.py` | ciclo do pedido: Pedido + rascunho → atalho / **plano** / agente (contexto → loop de ferramentas) → proposta pendente ou descartada → resposta, conversa e eventos; cancelamento, prazo e limite de chamadas |
| `plano.py` | **modo plano** (seção abaixo): prompt curto, analisador da resposta do modelo, tentativa + correção + escalada |
| `consolidadas.py` | ferramentas consolidadas (`consultar`, `selecao`, `editar`, `geometria`, `desenhar`, `eletrica`, `script`, `ver`: `operacao` + `dados`) para o agente e o MCP |
| `../ferramentas_cad/posicionamento.py` | `posicionar_junto` e `calcular_posicao`: onde pôr um símbolo grudado na parede (usado por `cad.inserir_bloco(junto_a=...)`) |
| `../script/api_cad.py` | API `cad` do plano (tabela única de funções, cola do prompt e atendimento das chamadas pelas ferramentas do registro) |
| `contexto.py` | região de trabalho, imagem, ficha, marcações (com o papel de cada uma), **sessão do projeto** (no lugar das últimas trocas, que ficam de reserva), vizinhança com o vizinho de referência, proposta a ajustar |
| `memoria.py` | **sessão por projeto** na camada de IA (Fase 6): abre a memória do pedido (fatos, últimos pedidos, pergunta pendente, conjuntos ANT) e a grava ao fim; resumo das operações em código |
| `../armazenamento/sessao.py` | `sessao.json` ao lado do projeto: formato, tetos, escrita atômica, destino da proposta (aceite, rejeição, restauração), validade dos conjuntos |
| `prompt.py` | prompt de sistema (desenhista-projetista assistente, NBR 5410, regras de marcação) |
| `execucao.py` | executa ferramentas do registro sem nunca levantar exceção; separa a imagem do JSON |
| `pedidos.py` | grava `pedidos/<id>.json` e `<id>.eventos.jsonl`; canal ao vivo do SSE |
| `nucleo.py` | adaptador para as funções do núcleo (troca por um falso nos testes) |
| `provedores/claude.py` | claude-agent-sdk com o Claude Code logado (assinatura) |
| `provedores/local.py` | API OpenAI-compatível local (qwen4-35b) |
| `api.py` | rotas `/api/projetos/{id}/pedidos`, `/api/pedidos/{id}`, `.../eventos` (SSE), `.../cancelar`, `/api/ia/provedores` |
| `mcp_servidor.py` | `cad-ia mcp` (ver `docs/mcp.md`) |
| `catalogo.py` | `CatalogoConsolidado` (padrão) e, com `CAD_IA_FERRAMENTAS=detalhadas`, o conjunto núcleo + carga sob demanda (`usar_ferramentas`) + filtro elétrico |
| `../script/` | sandbox de scripts Python/ezdxf e as ferramentas `executar_script` / `consultar_com_script` (seção abaixo) |

## Fluxo de um pedido

1. `POST /api/projetos/{id}/pedidos` com `NovoPedido` → cria `Pedido` (status `em_andamento`) e uma
   proposta `rascunho` (`nova_proposta`). Se veio `proposta_id` ("Pedir ajuste"), as operações da
   proposta antiga são copiadas para o rascunho. Devolve o `Pedido` na hora; o resto roda numa
   tarefa em segundo plano.
2. Contexto:
   - **região**: caixa das marcações ampliada 40%, com lado mínimo de 10% da extensão da planta e
     sem virar uma fatia fina; sem marcação, a `regiao` (vista da tela);
   - **imagem** PNG (1400 px) da região com as marcações desenhadas (e a prévia da proposta a
     ajustar, se houver), via `render.renderizar`;
   - **entidades** na região, uma por linha (`handle tipo [camada] dados`), até 400 entidades ou
     ~14 mil caracteres; acima disso o texto avisa para usar `consultar_regiao`;
   - camadas (com quantidade), blocos (com TAGs de atributo e quantidade), unidades, extensão;
   - marcações descritas em texto (M1, M2… com tipo, coordenadas e texto);
   - **sessão do projeto** (fatos, últimos pedidos com o destino da proposta, pergunta pendente, conjuntos ANT; seção "Sessão por projeto"); sem sessão ainda, as últimas 6 trocas da conversa; e, se for ajuste, a proposta antiga com as operações.
   - **pré-seleção**: cada marcação de área já vem selecionada (S1, S2…, ver "Economia" abaixo).
   - Antes de tudo isso, o **atalho sem IA**: "apague isso" + marcação vira proposta direto.
3. Loop de ferramentas no provedor. O modelo enxerga o conjunto núcleo + `usar_ferramentas`
   (o resto carrega sob demanda); qualquer ferramenta do registro pode ser executada.
   Chamadas são serializadas (uma de cada vez, numa thread) e cada uma vira um evento
   `ferramenta {nome, argumentos, resumo, erro}`. Limites: 40 chamadas
   (`CAD_IA_IA_MAX_FERRAMENTAS`) e 900 s (`CAD_IA_IA_PRAZO_S`); passado o limite de chamadas, a
   ferramenta responde "limite atingido, responda agora".
4. Fim:
   - com operações novas → proposta `pendente` com prévia (`alteracoes.atualizar_previa`, que também
     preenche `avisos`); a descrição é o 1º parágrafo da resposta; se era ajuste, a antiga vira
     `obsoleta`;
   - sem operações (ex.: a IA perguntou algo) → rascunho apagado, `Pedido.proposta_id = null`;
   - erro, cancelamento ou prazo esgotado → rascunho apagado (operações parciais não viram proposta).
   O pedido é gravado com `resposta`/`erro`, a resposta vai para `conversa.jsonl` e os eventos
   finais são emitidos: `mensagem` (ou `erro`), `proposta` (se houver) e `fim {status}`.

Se o servidor reiniciar no meio, o pedido fica `em_andamento` no disco; na próxima leitura
(`GET /api/pedidos/{id}` ou SSE) ele vira `erro` com "interrompido (servidor reiniciado)".

## Economia de chamadas e tokens

Medição de partida (13/12/2026): definições de ferramentas ~20–26 mil caracteres por chamada (34
ferramentas, e o núcleo vai criar mais umas 20), prompt ~4,2 mil, contexto até 8 mil, ou seja,
~9–10 mil tokens por ida ao modelo; um "apague isso" fazia 3–4 idas (~24–35 mil tokens).

### Pré-seleção das marcações (`contexto.preselecionar`)

Antes da 1ª chamada, cada marcação vira uma seleção, gravada em `ctx.extras["selecoes"]` igual à
ferramenta `selecionar` (que continua a numeração: S3, S4…). Regras:

| marcação | modo |
|---|---|
| retângulo, nuvem, caneta livre | **janela**: só o que está inteiro dentro (como o laço do CAD). Paredes e cotas que só cruzam a borda ficam fora e são contadas ("+5 só cruzam a borda"). Exceção: símbolo (INSERT) com o ponto de inserção dentro e >= 50% da caixa dentro (atributos pendurados) conta como dentro |
| círculo, elipse ("este item") | janela; se não pegar nada inteiro, **item**: o que cruza o círculo e não passa de 2× o diâmetro (pega o símbolo apontado, não a parede que passa por ali) |
| seta | **item** num círculo de 15% do comprimento em volta da origem (o que mover) |
| texto | nada |

O contexto ganha uma seção "Seleções prontas", uma linha por marcação:
`- M1 (círculo) → S1: 1 entidade(s) o item apontado (INSERT 1; camadas ELE-TOMADA 1); +5 só cruzam a borda (fora): 165 INSERT TUG [ELE-TOMADA]`
(handles listados até 8 entidades). O prompt manda usar `selecao="S1"` direto, sem `selecionar`
nem `ver_regiao`, quando a lista basta. Núcleo falso ou erro = sem pré-seleção (nunca derruba).

### Conjuntos no servidor (Fase 1 de plano-eficiencia.md)

Dados do desenho não passam pelo modelo: listas ficam no servidor, em `ctx.extras["selecoes"]`
(S1, S2…, sem teto de tamanho; no MCP vivem na sessão e são zerados ao trocar de projeto).

- `consultar_regiao` e `buscar` registram o resultado COMPLETO como conjunto e devolvem
  `{conjunto, total, por_tipo, por_camada, por_bloco (se houver INSERT), caixa, mostrando, entidades}`;
  `entidades` é só uma amostra (`limite`, padrão 20, máx. 60) no formato compacto de sempre. `selecionar`
  devolve o mesmo resumo. Numa região de 236 entidades da planta grande: 12,5 mil caracteres (limite
  80) / 37 mil (limite 500) antes, 3,6 mil agora.
- `combinar_selecao(base, uniao[], intersecao[], menos[], tipos, camadas, excluir_tipos,
  excluir_camadas, bloco, texto)`: `(base ∪ uniao) ∩ intersecao − menos`, depois os filtros (camada,
  bloco e texto aceitam `*` e `?`; texto sem curinga é "contém"). Devolve um conjunto novo + resumo.
  "Tudo em M1 menos as paredes" = `combinar_selecao(base="S1", excluir_camadas=["PAREDE*"])` + `apagar(selecao="S2")`.
- Toda edição que recebe handles aceita `selecao` (nome de conjunto, junto ou no lugar de `handles`).
  Para a IA e o MCP, `handles` tem teto de 50; acima, o erro manda usar `selecao='S1'` (a interface
  web, que manda a seleção do usuário em `handles`, não tem teto). O retorno de edição traz `alvo`
  (total e contagem por tipo/camada), nunca handles; `handles_novos` (entidades criadas) fica nos
  últimos 20, com `novos_total`.
- Ferramentas com `selecao`: mover, copiar, girar, apagar, alterar_propriedades, alterar_atributos,
  espelhar, escalar, matriz_retangular, matriz_polar, concordar, combinar_propriedades, hachurar,
  aparar/estender (arestas), medir, substituir_bloco, padronizar_textos, contar/contar_semelhantes
  (escopo) e, na elétrica, `numerar_circuitos` (`atribuicoes[].selecao`). `alterar_texto`, `offset`,
  `editar_vertices`, `cotar` e `obter_entidade` trabalham com 1 handle.
- `LIMITE_TEXTO_RESULTADO` caiu de 30 000 para 4 000 caracteres (`ia/execucao.py`). Leituras
  longas devolvem contagem + amostra + dica de como refinar: `listar_camadas` (80), `listar_blocos`
  (60), `pontos_notaveis` (40), `ver_rascunho` (operações repetidas agrupadas, prévia com 10),
  `medir` (20 entidades, totais de todas), `verificar_nbr5410` (25 itens), estilos e `limpar_nao_usados`.

### Geometria e conferência em código (Fase 2 de plano-eficiencia.md)

A IA não faz conta de geometria nem confere por imagem: `ferramentas_cad/geometria_alto_nivel.py`
(lógica pura + ferramentas) e `ferramentas_cad/checagem.py`. Tudo opera sobre conjuntos (`selecao`)
e referências dadas por conjunto (`S2`), handle ou camada (`MURO`, aceita `*`/`?`). Prévia e aceite
usam só as operações de sempre (`OpTransformar` para mover; `OpModificar` com geometria parcial
para arrastar pontas de eletroduto); não há operação nova.

| ferramenta | o que faz |
|---|---|
| `aproximar(selecao, referencia, folga=0, modo=cada_um\|rigido, lado=atual\|oposto)` | desloca cada objeto perpendicularmente à referência (reta, inclinada ou em trechos) até a `folga`; `rigido` = um deslocamento só (o menor, que encosta o primeiro); `oposto` = passa para o outro lado ("depois da canaleta"). Devolve `distancia_final` |
| `alinhar(selecao, eixo=x\|y\|paralelo, referencia?, modo=centro\|insercao\|borda_min\|borda_max, valor?, distancia?, lado)` | x/y: mesma coordenada (da referência, de `valor` ou a média); paralelo: todos à mesma distância da referência (`distancia`, senão a média atual) |
| `deslocar(selecao, distancia, angulo \| vetor \| direcao + referencia)` | `direcao`: perpendicular (+ = esquerda da referência, do início ao fim), ao_longo, afastando, aproximando; por objeto, com a tangente local |
| `distribuir(selecao, ao_longo_de \| de+ate, espacamento?)` | intervalos iguais (extremos fixos ao longo de uma linha; de ponta a ponta entre dois pontos) ou `espacamento` fixo; mantém o afastamento lateral |
| `medir_distancia(de, ate, por_objeto=false)` | distância mínima, pontos mais próximos, direção e ângulo da referência; `por_objeto`: mín/máx/média + os 3 mais perto e mais longe |
| `grudar(ponto, raio?)` | o ponto notável (`pontos_notaveis`) mais próximo |

- **Objetos, não entidades soltas** (`objetos_do_conjunto`, único ponto de agrupamento): INSERT/CIRCLE
  com os TEXT/MTEXT vizinhos DENTRO do conjunto (rótulo a até ~2,5 alturas de texto ou 75% do tamanho
  do símbolo) andam juntos; `agrupar=false` desliga. A pegada de um símbolo é o casco convexo da
  geometria do bloco (sem atributos). Quando `documento/indice.py` estiver em uso, é só trocar
  `_agrupar_local` pelos grupos dele nessa função.
- **`levar_conexoes=true`** (em `mover`, `aproximar`, `alinhar`, `deslocar`, `distribuir`): as pontas
  de LINE/LWPOLYLINE que encostam na caixa do símbolo (tolerância ~2 mm na unidade do desenho)
  acompanham o movimento; vértices internos não se movem; trecho ortogonal que fica inclinado é
  aplicado e contado na checagem. Camadas de parede/muro/contorno/cota/texto e a camada da referência
  nunca são arrastadas; eletrodutos que estão no próprio conjunto são tratados como ligações (não
  são aproximados) e contados em `ligacoes_ignoradas`.
- **Checagem em todo retorno de edição** (`Ferramenta.chamar` -> `checagem.anexar_checagem`; vale
  também para a interface web). Compara o rascunho antes e depois da ferramenta, sem render; < 600
  caracteres. `mudou` (tipo e camada; omitido se o retorno já traz `alvo`), `deslocamento` (mín a
  máx), `areas` (marcações de área que ficaram limpas) e `alertas`: `"nenhum"` ou até 5 de: restam N
  inteiras dentro de uma área onde se apagou / N só cruzam a borda; pontas de eletroduto que
  encostavam num símbolo movido e ficaram soltas; trechos ortogonais que ficaram inclinados;
  sobreposição nova (>5% da menor caixa) entre símbolos; itens fora da extensão do desenho.
  Exemplo real (4 postes aproximados de um muro a 16°, `levar_conexoes=true`):
  `{"feito": "4 objeto(s) aproximado(s) de MURO (modo cada_um)", "conexoes_levadas": 4,
  "distancia_final": "0", "checagem": {"mudou": "moveu 4 INSERT (POSTE 4); alterou 4 LINE (ELETRODUTO 4)",
  "deslocamento": "1.7225 a 3.1644", "alertas": ["4 trecho(s) ortogonal(is) ficaram inclinados (até 8.2°)"]}}`.
  Heurística de "condutor": LINE/LWPOLYLINE fora de camadas com nome de parede, muro, contorno,
  canaleta, cota, texto, carimbo etc. (`checagem._NAO_CONDUTOR`).
- **`com_previa=true`** (toda ferramenta de edição): devolve junto a imagem da região afetada (caixa
  antes+depois, +25%) com o rascunho, na largura padrão. Padrão desligado.
- **Imagem menor e opcional**: `config.LARGURA_IMAGEM` = 768 px (variável `CAD_IA_LARGURA_IMAGEM`,
  teto 1600) vale para a imagem inicial e o padrão de `ver_regiao`. `contexto.precisa_imagem_inicial`
  decide se a imagem inicial vai: NÃO vai só quando todas as marcações são de área, cada uma tem
  pré-seleção não vazia, não é ajuste de proposta e o texto é de apagar ou de trocar/mudar
  camada, cor, texto, atributo ou circuito sem palavra espacial (mover, perto, muro, direita...).
  A região continua descrita em texto e a IA pode chamar `ver_regiao`.
- **Prompt e núcleo**: o prompt manda ler a `checagem` no lugar de pedir imagem e proíbe conta de
  geometria de cabeça ou por script (4,0 mil caracteres). `aproximar` e `alinhar` entram no núcleo
  (+2,6 mil caracteres: de 9,1 para 11,7 mil, contando `com_previa`/`levar_conexoes` em 11
  ferramentas); `deslocar`, `distribuir`, `medir_distancia` e `grudar` ficam sob demanda.

Limitações conhecidas: a pegada é convexa (um símbolo em "L" encosta pelo casco); `aproximar` não
desvia de obstáculos nem confere o resto da referência além do par de pontos mais próximo (a
`distancia_final` é medida contra a referência inteira); referência que o objeto atravessa usa o lado
do centro dele; `levar_conexoes` só considera INSERT como símbolo e pontas de LINE/LWPOLYLINE aberta
(arcos de polilinha ligados à ponta mudam de forma); a checagem de sobreposição e de pontas soltas
analisa até 300 símbolos por chamada e consulta o índice da versão base (itens que um rascunho
anterior levou para outro lugar podem passar despercebidos).

### Índice semântico e contexto enxuto (Fase 3 de plano-eficiencia.md)

O contexto inicial deixou de listar entidades. Com índice (`documento/indice.py`, ver `docs/indice.md`):

- **Ficha do projeto** (`indice.ficha`, ~1 mil caracteres): unidades, folhas, camadas e blocos com papel,
  elétrica, referências e os maiores grupos; no lugar das seções Camadas, Blocos e "Entidades na região".
- **Por marcação**: a pré-seleção S1 como antes + o que ela cobre pelo índice:
  `- M1 (retângulo) → S1: 8565 entidade(s) inteiras dentro (...); cobre inteiros F2 «FOLHA A...» 7174, G1 «FOLHA A...» 7173, G10 «camadas de PDF» 16`
  (até 6 inteiros e 4 que "corta"; seleção de até 12 entidades traz também as entidades no formato compacto
  com geometria, e só os inteiros).
- **Sem marcação**: "Região visível (...) com ~N entidades" + até 10 linhas de folhas/grupos cobertos.
- **Sem índice** (projeto sem cálculo ainda e falha, núcleo falso nos testes): contexto idêntico ao antigo
  (camadas, blocos, lista de até 400 entidades). A lista continua acessível por `consultar_regiao`.
- Ids `G12`, `F2` e referências (`muro`) valem em qualquer `selecao`, junto com `S1`; `objetos_na_area`
  (núcleo) e `descrever_objeto` (sob demanda) dizem o que são. "Apague esta mini planta, menos o texto do
  título" = `combinar_selecao(base="S1", menos=["G40"])` + `apagar(selecao="S2")` (2 chamadas; teste
  `test_apague_mini_planta_menos_o_titulo_em_duas_chamadas`).
- O primeiro pedido de IA espera o cálculo do índice se ele ainda estiver em andamento (importação/aceite
  calculam em segundo plano); `agendar` e a persistência estão em `docs/indice.md`.
- Núcleo: +`objetos_na_area` (11 721 -> 12 158 caracteres de definições). Prompt: 4 047 -> 3 756 caracteres,
  com 5 linhas sobre ficha/ids.

Tamanho do `texto_inicial` (caracteres, sem imagem), antes -> depois:

| caso | antes | depois |
|---|---|---|
| planta sintética (43 entidades), marcação pequena | 1 425 | 1 710 |
| `planta-grande.dxf` (20 mil), retângulo com 264 entidades | 7 797 | 2 258 |
| projeto real A v5, "apague isso" (retângulo, 8 565 entidades) | 8 663 | 2 249 |
| projeto real A v4, 2 retângulos | 6 933 | 2 197 |
| projeto real A v1, sem marcação (hachuras) | 9 277 | 1 871 |
| projeto real A v3, retângulo | 8 791 | 2 309 |
| projeto real A v2, retângulo | 5 736 | 2 221 |
| projeto real B v1, caneta livre | 8 644 | 2 213 |
| projeto real B v2, caneta livre | 8 470 | 2 279 |
| projeto real B v1, sem marcação | 8 188 | 1 755 |

(Em desenho minúsculo o contexto novo é um pouco maior: a ficha tem mais do que a lista de 43 entidades.)

### Núcleo + carga sob demanda (`catalogo.py`): legado

> Desde a Fase 4 o padrão são as ferramentas consolidadas (seção "Ferramentas consolidadas"). O que está
> abaixo vale só com `CAD_IA_FERRAMENTAS=detalhadas` (mantido como reserva e coberto pelos testes antigos);
> os stubs do Claude e o `usar_ferramentas` não são usados no padrão.

- Sempre ativas (~12,2 mil caracteres): selecionar, objetos_na_area, consultar_regiao, buscar, obter_entidade,
  pontos_notaveis, ver_regiao, apagar, mover, copiar, girar, aproximar, alinhar, alterar_propriedades, alterar_texto,
  alterar_atributos, inserir_bloco, desenhar_linha, desenhar_polilinha, escrever_texto,
  ver_rascunho, desfazer_operacao, executar_script e a meta-ferramenta `usar_ferramentas`.
- `usar_ferramentas(nomes | grupo)`: a descrição lista só os NOMES das demais, por grupo. Ao ser
  chamada, as definições entram a partir da chamada seguinte, **no fim da lista**.
- Ferramentas que o núcleo criar (espelhar, escalar, offset, aparar…, camadas, blocos, estilos,
  limpeza, contagens) caem sozinhas em "sob demanda"; o prompt tem uma linha dizendo que existem.
  Para promover alguma ao núcleo, acrescente o nome em `catalogo.NUCLEO`.
- Filtro elétrico por assunto (`filtrar_ferramentas`): as elétricas vão ativas de saída só quando
  o pedido pede conta, análise ou numeração (carga, seção, queda de tensão, quantitativo, NBR,
  símbolo, numerar, verificar…). "tomada", "circuito" e "interruptor" sozinhos não ativam: mudar o
  circuito de uma tomada é `alterar_atributos`. Fora do assunto, as elétricas ficam sob demanda
  (antes ficavam inacessíveis).

**Por provedor e efeito no cache de prompt:**

- **local**: `tools` é refeita a cada chamada. No llama.cpp (template do Qwen) as definições
  ficam no bloco de sistema, depois do prompt; acrescentar no fim mantém em cache o prompt e as
  ferramentas antigas, mas o que vem depois (mensagem inicial com a imagem e a conversa) é
  reprocessado uma vez, na chamada seguinte à carga (a imagem custa ~20 s de CPU no servidor de teste). Por
  isso o núcleo é generoso e a carga deve ser rara. `uso.entrada_cache` = `timings.cache_n` do
  llama.cpp (tokens reaproveitados).
- **claude**: o servidor MCP em processo do Agent SDK descarta `notifications/tools/list_changed`
  (`claude_agent_sdk/_internal/sdk_mcp_bridge.py`), então a lista não muda no meio da sessão.
  Decisão: as sob demanda entram como **stubs** (descrição "(sob demanda) <1 frase>…" e esquema
  livre `{"type": "object", "additionalProperties": true}`, ~150 caracteres cada) e
  `usar_ferramentas` devolve a descrição e os parâmetros completos **no resultado**, que entra no
  fim da conversa. A lista fixa preserva o cache (no Claude o cache começa pelas ferramentas;
  trocar a lista invalidaria tudo). Se o modelo chamar um stub sem carregar, a validação do
  pydantic devolve os campos que faltam. `Provedor.ferramentas_dinamicas` diz qual caminho usar.

### Atalho sem IA: "apague isso"

`orquestrador.e_comando_apagar`: o texto inteiro (sem acento e pontuação) tem de ser um verbo de
apagar (apague, apagar, exclua, delete, remova, tire, elimine…) com, no máximo, um objeto vazio
(isso, isto, aqui, tudo, tudo aqui, o que está marcado, esses itens, essa área, this…) e "por
favor". Além disso: toda marcação é de área (retângulo, nuvem, livre, círculo, elipse), nenhuma tem
texto, todas selecionaram algo e não é ajuste de proposta. Aí a união das pré-seleções vai para a
ferramenta `apagar`, a proposta sai com prévia e a resposta é uma frase. `uso = {entrada: 0,
saida: 0, chamadas_modelo: 0, atalho: "apagar"}`; nem a disponibilidade do provedor é consultada.
Qualquer qualificador ("só os textos", "menos a parede", "a marcação", "e mova…") ou seleção vazia
vai para a IA, que já recebe as seleções prontas.

### Respostas curtas

O prompt (3,4 mil caracteres, era 4,2 mil) pede uma ou duas frases, sem handles nem repetir a
prévia, e diz que pedido simples é UMA chamada de edição sem conferência por imagem.

### Antes × depois (Qwen local, `tests/test_ia_real.py`, planta sintética, 13/12/2026)

| pedido | antes: idas / tokens entrada / tempo | depois: idas / tokens entrada (em cache) / tempo |
|---|---|---|
| "apague isso" + retângulo na TUG | 3 / 23 783 / 81,6 s (apagar + ver_regiao) | **0 / 0 / 0,0 s** (atalho) |
| "mova esta tomada 30 cm para a direita" + círculo | 3 / 31 151 / 82,8 s (mover + ver_regiao) | **2 / 12 984 (6 439) / 5,7 s** (só mover) |
| troca "#2,5" → "#4,0" em todos os textos (script) | 5 / 68 143 / 43,6 s | **4 / 49 590 (36 722) / 16,3 s** |
| "adicione uma TUG do circuito 3" (regressão) | — | 3 / 20 747 (13 067) / 87,5 s, OK (inseriu + ver_regiao) |
| "mude estas tomadas para o circuito 5" (regressão) | — | 2 / 12 845 (6 368) / 24,2 s, OK |

Definições por chamada: 20,4 mil caracteres (34 ferramentas, todas enviadas) → ~10 mil (21 ativas
+ `usar_ferramentas`). Com as 25 ferramentas gerais/organização do núcleo já registradas, o
registro tem 59 (28,6 mil caracteres), e a chamada continua em ~10 mil; com assunto elétrico de
conta, ~18 mil.

### Diagnóstico das regressões das Fases 0–3 (14/12/2026)

Depois das Fases 1–3 o banco local mostrou idas a mais nos pedidos simples e 14/18 de acerto. Cada
causa abaixo foi vista nos eventos do pedido (`CAD_IA_DEPURAR=1` grava o texto inicial e o resultado
de cada ferramenta nos `*.eventos.jsonl`; o registro do banco ganhou `nomes_ferramentas`), em 3 rodadas
por caso antes e depois da correção.

| causa (medida) | efeito | correção |
|---|---|---|
| A caixa de um TUG com atributos passa da borda do retângulo que o engenheiro desenhou em volta dele: a regra estrita de janela deixava 1 das 2 tomadas fora de S1 ("+8 só cruzam a borda") | o modelo desconfiava de S1, chamava `selecionar`/`consultar_regiao` (e `selecionar M1` devolvia 1, não 2): 3–5 idas em `atributo_circuito_2_tomadas`, `trocar_camada`, `inserir`; em `atributo_lote_potencia` errou 1 de 3 | `simbolos_quase_dentro` (`documento/selecao.py`): na pré-seleção de retângulo/nuvem/livre e em `selecionar(marcacao=)` (sem `modo` explícito), um INSERT com o **ponto de inserção dentro** e **>= 50% da caixa dentro** conta como dentro; o contexto diz "inclui N símbolo(s) com o ponto dentro e a caixa um pouco além da borda" |
| O prompt dizia que `levar_conexoes=true` "arrasta as pontas de eletroduto" e o alerta dizia "refaça com levar_conexoes=true": o modelo passou a usar sempre. Os handles extras dos erros (1C6, 1C9, 1CC, 1DE, 1E1, 1E4, 1E7; 1D8, 1ED) são **LWPOLYLINE da camada ELE-ELETRODUTO** (pontas arrastadas), não textos | `mover_distancia_lote`, `aproximar_grupo_com_folga` e `alinhar_itens` "mexiam no que não devia"; idas extras com `desfazer_operacao` + refazer | padrão continua `false`; descrição e prompt: só se o engenheiro pedir; o alerta de pontas soltas agora diz "como o pedido não tratou das ligações; avise na resposta, não refaça"; o retorno traz `levou_junto: "N ponta(s) de eletroduto em M trecho(s)"` |
| Seleção grande (19–59 entidades) sem lista: o modelo não via o formato dos atributos nem que havia 3 PONTO_LUZ | `atributo_lote_potencia` gravava `POTENCIA=200` (os atuais são `100VA`) em 2 de 3 rodadas; `mover_distancia_lote` fazia `buscar` antes de mover | a seleção grande ganha a linha `blocos (exemplo de atributos; mantenha o formato): TUG 4 {CIRCUITO=4,POTENCIA=600VA,...}`; `alterar_atributos` alerta quando o valor novo é só número e todos os atuais têm unidade |
| Filtrar parte de S1 exigia `selecionar` (1 ida) | ida extra em "tomadas desta área" com janelas/linhas no retângulo | `selecao="S1:TUG"` (bloco), `"S1:INSERT"` (tipo), `"S1:ELE-TOMADA"` (camada), combináveis, em qualquer ferramenta com `selecao` |
| `aproximar ... referencia="ARQ-PAREDE"` com a camada inteira: "a parede de cima (y=9)" virava "a parede mais próxima de cada ponto" (distâncias 0,05 a 0,55); o modelo desfazia e tentava de 8 a 25 idas | `aproximar_grupo_com_folga`: 8, 15 e 25 idas, erro em 1 | referência literal de eixo: `referencia="y=9"` / `"x=5,5"` (`linha_do_eixo`) em aproximar/alinhar/deslocar |
| Pedido de criar (`inserir_tug_parede`) não tinha mais nenhuma entidade vizinha no contexto (a lista antiga foi removida na Fase 3) | 5–6 idas (consultar_regiao, obter_entidade...) | seção "Vizinhança da marcação" só em pedidos de criar: o que toca a marcação (a parede) e os 4 símbolos mais próximos, no formato compacto; o prompt manda usá-la antes de consultar |
| `buscar(texto="*#2,5*")` devolvia 0 (a descrição diz que aceita `*`, mas o texto era só "contém") | `texto_lote_secao`/`texto_lote_pe_direito`: 4–7 buscas a seco antes do script | `texto` aceita `*` e `?`; `*x*` = contém x |

Oráculo do teste: **nenhum foi alterado**. Os erros de `mover_distancia_lote`, `aproximar` e
`alinhar_itens` eram a edição além do pedido (eletrodutos), e o comportamento desejado é o do oráculo.

Banco completo, Qwen local, idas / tokens de entrada (duas rodadas depois das correções):

| caso | linha de base | antes das correções | rodada 1 | rodada 2 |
|---|---|---|---|---|
| inserir_tug_parede | 2 / 12 899 | 5 / 37 074 | 4 / 32 493 | 4 / 29 697 |
| atributo_circuito_2_tomadas | 2 / 12 785 | 3 / 20 107 | 2 / 13 089 | 2 / 13 089 |
| texto_lote_secao | 7 / 85 832 | 7 / 66 736 | 3 / 27 617 | 4 / 37 731 |
| apagar_isso_atalho | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| mover_distancia_tomada | 2 / 12 912 | 4 / 27 549 | 2 / 13 907 | 2 / 14 260 |
| apagar_area_centenas | 2 / 19 536 | 2 / 13 245 | 2 / 13 265 | 2 / 13 863 |
| apagar_tipo_na_area | 3 / 27 276 | 3 / 18 870 | 3 / 19 888 | 4 / 27 650 |
| apagar_camada_na_area | 3 / 33 290 | 3 / 24 885 | 2 / 17 592 | 2 / 17 139 |
| mover_distancia_lote | 3 / 27 315 | 5 / 36 622 (errou) | 2 / 13 662 | 4 / 30 004 |
| mover_com_seta | 2 / 12 922 | 2 / 13 558 | 3 / 22 602 | 2 / 13 903 |
| copiar | 2 / 13 656 | 2 / 13 821 | 2 / 13 887 | 2 / 13 887 |
| trocar_camada | 2 / 12 785 | 3 / 21 125 | 2 / 14 188 | 2 / 14 188 |
| atributo_lote_potencia | 2 / 19 153 | 3 / 24 836 (errou) | 2 / 17 019 | 3 / 27 076 |
| texto_lote_pe_direito | 10 / 95 250 | 7 / 52 193 | 3 / 21 002 | 3 / 20 936 |
| aproximar_grupo_com_folga | 2 / 17 823 | 4 / 27 094 (errou) | 2 / 13 615 | 2 / 13 628 |
| alinhar_itens | 25 / 299 974 (errou) | 5 / 39 419 (errou) | 2 / 14 339 | 2 / 14 827 |
| ambiguo_pergunta | 1 / 8 705 | 1 / 6 293 | 1 / 6 430 | 1 / 6 430 |
| continuacao_sim_pode | 3 / 28 049 | 3 / 22 403 | 3 / 22 434 | 2 / 13 479 |
| **total de entrada** | ~740 mil | ~466 mil | **~297 mil** | **~322 mil** |
| **acerto** | 17/18 | 14/18 | 18/18 | 18/18 |

Ainda acima da linha de base em idas: `inserir_tug_parede` (4; o prompt manda grudar na geometria
existente e o modelo chama `pontos_notaveis`/`obter_entidade`), `apagar_tipo_na_area` e
`mover_distancia_lote` (4 numa das duas rodadas, 3 e 2 na outra), `atributo_lote_potencia` e
`mover_com_seta` (3 numa rodada). Variação do modelo local, não reproduzida nas outras rodadas.
Em `atributo_lote_potencia` o retângulo da cozinha também pega 1 TUE (micro-ondas, 1500W); numa
rodada de diagnóstico o modelo perguntou em vez de editar (erro "não gerou proposta"), o que é
defensável pela regra 5 do prompt; não se repetiu nas 6 rodadas seguintes.

### Medição do consumo (`Pedido.uso`, Fase 0 do `docs/plano-eficiencia.md`)

Todo pedido grava `uso`, em qualquer provedor (`claude`, `claude-rapido`, `local`, atalho) e em
qualquer desfecho (concluído, erro, cancelado, prazo esgotado, provedor indisponível). Campos:

| campo | conteúdo |
|---|---|
| `entrada`, `saida`, `entrada_cache`, `chamadas_modelo` | totais (como antes; zeros se o provedor não chegou a informar) |
| `por_ida` | `[{entrada, saida, cache}]`, uma por ida ao modelo. Local: de `usage` + `timings.cache_n` de cada resposta. Claude: de `AssistantMessage.usage` (deduplicado por `message_id`); o total oficial continua vindo do `ResultMessage` |
| `ferramentas` | nº de chamadas de ferramenta (inclui as recusadas por erro e por limite) |
| `caracteres_resultados` | soma dos caracteres de texto devolvidos pelas ferramentas (sem imagem) |
| `imagens` | imagens enviadas ao modelo: a inicial + as devolvidas por ferramentas |
| `segundos` | duração total do pedido |
| `tamanho_inicial` | `{sistema, ferramentas, texto}` em caracteres: prompt de sistema, definições de ferramenta como o provedor as envia (no Claude, com os stubs) e texto inicial (contexto) |
| `custo_usd`, `atalho` | como antes (só Claude / só atalho) |

Cada evento `ferramenta` ganhou `caracteres` (tamanho do texto do resultado) e `imagem` (bool). A
linha `{tipo: "resposta"}` de `conversa.jsonl` já leva o `uso` completo.

**Stubs do Claude.** As ferramentas sob demanda vão com o esquema real sem descrições dos campos
(propriedades, tipos, enums e `required`; `claude.esquema_enxuto`) e a descrição curta "(sob
demanda)". O esquema livre antigo (`additionalProperties: true`) fazia o modelo mandar os argumentos
dentro de uma chave `additionalProperties`; se ainda chegar assim (objeto ou JSON em texto), o handler
desembrulha antes de validar (`claude.desembrulhar_argumentos`). Custo: as 40 ferramentas sob demanda
passaram de ~6 mil para ~18,7 mil caracteres (total das definições com assunto não elétrico: 18,9 mil
→ 27,7 mil caracteres, ~+2,5 mil tokens por ida, em cache a partir da 2ª). É o preço de não perder
chamadas; a Fase 1/4 reduz isso consolidando as ferramentas.

**Banco de pedidos de referência** (`tests/test_ia_real.py`, 18 casos sobre `planta-eletrica.dxf` e
`planta-grande.dxf`, critério automático sobre a prévia): `CAD_IA_TESTE_IA_REAL=local|claude uv run
pytest tests/test_ia_real.py -s`; com `CAD_IA_BANCO_GRAVAR=1` grava `tests/saida/banco-<provedor>-<data>.jsonl`
(fora do git). Cada caso imprime `BANCO | caso | provedor | idas | entrada (cache) | saída | ferramentas | s | acertou`.

Linha de base (Qwen local, 14/12/2026, antes da reestruturação):

| caso | idas | tokens de entrada (cache) | saída | ferramentas | s | acertou |
|---|---|---|---|---|---|---|
| inserir_tug_parede | 2 | 12 899 (6 362) | 911 | 1 | 11,6 | sim |
| atributo_circuito_2_tomadas | 2 | 12 785 (6 321) | 584 | 1 | 8,9 | sim |
| texto_lote_secao (script) | 7 | 85 832 (72 061) | 1 201 | 6 | 20,1 | sim |
| apagar_isso_atalho | 0 | 0 | 0 | 1 | 0,0 | sim |
| mover_distancia_tomada | 2 | 12 912 (6 392) | 187 | 1 | 6,1 | sim |
| apagar_area_centenas (145, planta grande) | 2 | 19 536 (9 660) | 187 | 1 | 44,4 | sim |
| apagar_tipo_na_area | 3 | 27 276 (18 093) | 375 | 2 | 26,0 | sim |
| apagar_camada_na_area | 3 | 33 290 (22 115) | 356 | 2 | 10,2 | sim |
| mover_distancia_lote | 3 | 27 315 (18 076) | 542 | 2 | 27,2 | sim |
| mover_com_seta | 2 | 12 922 (6 382) | 211 | 1 | 42,3 | sim |
| copiar | 2 | 13 656 (6 766) | 136 | 1 | 42,5 | sim |
| trocar_camada | 2 | 12 785 (6 324) | 282 | 1 | 7,0 | sim |
| atributo_lote_potencia | 2 | 19 153 (9 231) | 722 | 1 | 26,9 | sim |
| texto_lote_pe_direito | 10 | 95 250 (85 399) | 585 | 9 | 11,6 | sim |
| aproximar_grupo_com_folga | 2 | 17 823 (8 838) | 523 | 1 | 26,0 | sim |
| alinhar_itens | 25 | 299 974 (284 689) | 19 092 | 24 | 253,0 | **não** (mexeu em símbolos que não eram pontos de luz) |
| ambiguo_pergunta | 1 | 8 705 (0) | 357 | 0 | 8,6 | sim |
| continuacao_sim_pode | 3 | 28 049 (18 420) | 538 | 2 | 10,5 | sim |

O caso `atributo_lote_potencia` errou numa rodada anterior (modelo mexeu em 4 tomadas quando o
retângulo cortava a 4ª); o retângulo foi reposicionado na cozinha, onde a seleção é inequívoca.
Resultados de uma rodada só: o modelo local não é determinístico.

## Modo plano (Fase 4 de plano-eficiencia.md)

Em vez do laço de ferramentas (cada ida reenvia definições, prompt, contexto e às vezes imagem), o modo
plano faz **UMA chamada sem ferramentas**: prompt curto + cola da API `cad` + o contexto inicial de sempre
(ficha, marcações com S1..., cobertura, vizinhança). O modelo devolve um **programa Python de 5 a 15 linhas**
contra o objeto `cad` OU uma pergunta. O servidor executa, aplica as operações ao rascunho, lê a checagem
determinística e **monta a resposta final ele mesmo** (sem segunda ida ao modelo).

```
pedido ─► atalho "apague isso"? ─ sim ─► proposta direta (0 idas)
            │ não
            ▼
   plano: gerar() ─► programa ─► sandbox (sem o desenho) ─► cad.* ─► ferramentas do registro ─► rascunho
            │            │ erro / nada proposto / alerta grave (1 correção, com o erro e o programa anterior)
            │            ▼
            │       falhou de novo ─► ESCALA para o modo agente (laço de ferramentas, intacto)
            ▼
   resposta montada: "Proposta: mover 3 PONTO_LUZ (dx 0; dy 0,5). Atenção: ..." + print() do programa
```

### Seleção do modo

`CAD_IA_MODO = plano | agente | auto` (padrão `auto`: plano primeiro, agente na escalada) e, por pedido, o campo
opcional `NovoPedido.modo`. Provedor sem `suporta_plano` (os de teste) vai direto ao agente; `modo="plano"` num
deles é recusado (400). `modo="plano"` forçado não escala: falhou = erro. Em `auto`, erro do provedor no plano
(ex.: HTTP 400) também escala. Registro: `uso.modo` (`plano | agente | atalho`), `uso.escalou`,
`uso.tentativas_plano`, `uso.programas` (o que o modelo escreveu: auditoria), `uso.erros_plano`, `uso.motivo_escalada`.

### Decisão de arquitetura: (a) operações normais, programa sem acesso ao desenho

O programa **não** vira `OpScript`. Ele roda no sandbox de `script/` (`_executor_plano.py`), que **não abre o
desenho**: o objeto `cad` só serializa cada chamada (nome + argumentos em JSON, uma linha no stdout) e espera a
resposta (uma linha no stdin). Quem executa de verdade é o servidor (`script/api_cad.py`), chamando as MESMAS
ferramentas do registro (`ferramentas_cad/*`, `geometria_alto_nivel`, `eletrica`), que acrescentam operações
normais ao rascunho (apagar, mover, modificar, adicionar...), com a checagem de sempre. Vantagens sobre (b):
a proposta é auditável e combinável com outras operações (o `OpScript` tinha de ser a única), a prévia não
reexecuta código e o aceite não depende de reexecutar um script.

Proteções (nenhuma enfraquecida; `tests/test_script.py` segue passando):

1. **AST com lista branca** (`verificar_codigo`, a mesma do `executar_script`) + regra extra no plano: nenhum
   atributo começando com `_` (o canal interno não é para o programa). `getattr` só com nome constante.
2. **Subprocesso isolado**: `python -I`, bubblewrap sem rede/home, rlimits, SIGKILL no grupo no timeout, no máximo
   `CAD_IA_SCRIPT_SIMULTANEOS` ao mesmo tempo (mesma semente). O filho nem recebe o desenho.
3. **Gancho de auditoria** igual ao do script (leitura só em bibliotecas/tmp, sem sockets, processos, ctypes...).
4. **Canal estreito**: o servidor só atende nomes que estão na tabela `FUNCOES` (nada de `executar_script`,
   nome interno ou `__x__`), valida e decodifica os argumentos (conjunto, item, lista de itens, números finitos)
   e roda a ferramenta com os modelos pydantic dela. Uma mensagem forjada no canal não ganha mais poder que uma
   chamada `cad.*` normal. Limites: 400 chamadas por programa, 4 MB por mensagem, 60 s de silêncio do filho,
   300 s no total, cancelamento mata o filho.
5. O que volta ao programa são dados do desenho (textos, atributos) **como dados**: nunca viram código.

Testes de segurança (`tests/test_plano.py`): AST recusa `open`, `import os/socket/subprocess`, `__class__`,
`cad._rpc`, `getattr(cad, '_x')`, `eval`; com o AST DESLIGADO o gancho sozinho barra ler `/etc/hostname`, gravar
em `/tmp`, `socket`, `os.system`, `os.kill(os.getppid())`, `os.listdir('/')`; um programa não lê nem altera um arquivo
do servidor; laço infinito, excesso de chamadas e cancelamento.

### API `cad` e cola (`script/api_cad.py`)

Tabela única `FUNCOES` (assinatura + 1 linha de ajuda): dela saem a cola do prompt, os nomes posicionais
das chamadas e as funções que o sandbox cria (`tests` conferem que não divergem). Conjuntos moram no servidor
(`ctx.extras["selecoes"]`); o programa vê nome, total e itens leves (`handle tipo camada bloco atributos texto
ponto caixa`, até 500 por iteração).

| grupo | funções |
|---|---|
| conjuntos | `sel`, `dentro` (marcação M1), `grupo`, `folha`, `ref`, `buscar`, `regiao`, `conjunto(itens)`; operadores `\| + & -`; filtros `.tipo .camada .bloco .texto .atributo(tag, valor) .sem_tipo .sem_camada`; `len`, `.resumo()`, iteração, `s[0]` |
| edição | `apagar`, `mover` (dx/dy, de→para ou só `para=`), `copiar`, `girar`, `propriedades`, `atributos(s, TAG=valor)`, `texto`, `substituir_texto`, `inserir_bloco(nome, ponto \| junto_a=, lado=, afastamento=, como=)`, `linha`, `polilinha`, `escrever` (as criações devolvem o conjunto novo) |
| geometria | `aproximar`, `passar` (outro lado), `alinhar`, `deslocar`, `distribuir`, `distancia`, `grudar`, `centro`, `pontos_notaveis` |
| outras | `eletrica(nome, **dados)` (só ferramentas elétricas), `perguntar(texto)`, `anotar(texto)` (fato do projeto, Fase 6), `ponta('M2')` (destino da seta), `print()` = nota na resposta |

Cola + prompt do plano: **5 494 caracteres** com os modelos do projeto (prompt 1,8 mil + cola 3,7 mil, com 5 exemplos; teto 5 500 em `tests/test_plano.py`). Contexto inicial
(texto) 2,0 a 2,7 mil caracteres, sem imagem no local (ver abaixo).

Checagens do servidor que mandam o programa voltar ao modelo (além de erro de sintaxe/execução, conjunto vazio,
parâmetro errado e "não propôs nada"): alertas **graves** da checagem (`saíram da extensão`, nova
sobreposição, valor sem unidade onde os atuais têm, símbolo novo fora da área marcada). Pontas de eletroduto
soltas e trechos inclinados são só avisadas ("Atenção: ..."). Programa sem edição mas com `print()` = consulta: o
print é a resposta, sem proposta. Os eventos SSE `ferramenta` trazem `cad.<função>` com o resumo de cada chamada.

### Provedores

`Provedor.gerar(sistema, texto, imagem, max_tokens) -> Geracao(texto, entrada, saida, cache, custo_usd)`.
- **local**: `chat.completions` sem `tools`, `max_tokens` 1500. O raciocínio do Qwen é desligado por parâmetro da
  requisição: `extra_body={"chat_template_kwargs": {"enable_thinking": false}}` (medido no llama.cpp do
  servidor: some o `reasoning_content` e a saída cai de ~100 para ~45 tokens numa tarefa de teste); `CAD_IA_PLANO_RACIOCINIO=1` liga de novo.
  `reasoning_budget: 0` NÃO funcionou (o raciocínio continuou). Imagem só em pedido de criar/posicionar
  (`contexto.imagem_do_plano`, isolada).
- **claude / claude-rapido**: Agent SDK com `tools=[]`, sem servidor MCP, `max_turns=1`, `allowed_tools=[]`. **Só
  foi simulado nos testes**: nunca foi chamado de verdade nesta fase (não se sabe ainda se o limite de saída
  de 1500 tokens vale: o SDK não expõe `max_tokens`; o esforço usa o `CAD_IA_CLAUDE_ESFORCO` global).

### Medição (Qwen local, banco de 18 casos, `tests/test_ia_real.py`, 14/12/2026)

Linha de base antes da fase (agente com ferramentas detalhadas, citada no pedido): pedidos simples 2 idas / 13-14 mil
tokens de entrada; inserir tomada 3-4 idas / 21-32 mil; texto em lote 3-12 idas / 21-144 mil; total ~300-410 mil; 18/18.

| | agente, ferramentas consolidadas (1 rodada) | **plano, auto (3 rodadas)** |
|---|---|---|
| acerto | 17/18 (1 sem "?", 3/3 ao repetir) | **54/54** |
| entrada total das 18 | 311 mil (saída 10,7 mil) | **49 / 83 / 58 mil** (saída 0,9 / 2,0 / 1,1 mil) |
| pedido simples | 2 idas / ~9 mil | **1 ida / 2,4-2,8 mil** |
| inserir tomada | 3 idas / 17,9 mil | 1-2 idas / 3,3-6,3 mil |
| texto em lote | 10-12 idas / 51-71 mil | 1 ida / 2,5-2,8 mil |
| tempo total das 18 | 139 s | 43 / 56 / 46 s |
| casos em 1 ida (de 18; 1 é o atalho) | - | 17 / 14 / 17 |

Nas 3 rodadas (54 pedidos, 3 deles atalho sem IA): **45 resolvidos em 1 ida**, **4 precisaram de correção** (2 idas),
**2 escalaram para o agente** (`alinhar_itens`: o programa não passou na checagem / errou argumentos de `alinhar`;
`mover_com_seta`: o modelo passou um conjunto onde ia um ponto e tentou calcular o destino), e acertaram. Mediana
de entrada nos casos de 1 ida: 2,7 mil tokens. Casos que ainda oscilam: `inserir_tug_parede` (1-2 idas; já houve
escalada e, numa rodada anterior, posição fora da marcação), `mover_com_seta`, `alinhar_itens`, `continuacao_sim_pode`.
Um agente escalado pode demorar (8-10 idas / 37-52 mil tokens em duas escaladas de `inserir_tug_parede`; 23 idas /
152 mil numa terceira): o custo de uma escalada é maior que o do agente direto.

Falhas silenciosas vistas durante o desenvolvimento (o programa roda sem erro e o resultado está errado; sem imagem
no plano, só a checagem segura): `aproximar(..., de=cad.ref("parede"))` em vez de `de="y=9"` (a referência por camada
vira "a parede mais próxima de cada ponto"), `.texto("*6*")` no lugar de `.atributo("CIRCUITO", "6")`, `lado="oposto"`
escolhido sem pedido, `grudar` recebendo um conjunto, valor `200` onde os atuais são `100VA`. Cada uma virou regra na
cola/prompt, função (`passar`, `.atributo`, `centro`) ou alerta grave; a prévia obrigatória continua sendo a rede de segurança.

## Três níveis (Fase 5 de plano-eficiencia.md)

```
pedido ─► Nível 0 (ia/comandos.py): frase INTEIRA é um comando da gramática?  ─ sim ─► programa cad.* ─► mesmo executor do plano ─► proposta (0 idas)
            │ não / falhou                                                               uso = {chamadas_modelo: 0, atalho: <nome>, nivel: 0}
            ▼
          Nível 1: plano (1 ida + 1 correção, provedor barato) ─► programa cad.* ─► checagem + conferência de intenção
            │ falhou (ou isolamento indisponível)                                         uso.nivel = 1
            ▼
          Nível 2: agente escalado, COM TETO (6 idas e ~40 mil tokens de entrada) e com o resumo do que o plano tentou
                                                                                         uso.nivel = 2
```

Um caminho só de execução/checagem/resposta (`plano._executar_programa`): o Nível 0 e o plano rodam o programa no mesmo
sandbox, com a mesma `ApiCad`, a mesma checagem determinística e a mesma montagem da resposta.

### Roteamento (`orquestrador.rotear`, função pura)

- O usuário pode forçar o provedor (`NovoPedido.provedor`; `Pedido.provedor_forcado`): os dois níveis usam o dele. O modo (`plano|agente|auto`) continua forçável.
- Sem forçar: `CAD_IA_PROVEDOR_PLANO` (Nível 1) e `CAD_IA_PROVEDOR_AGENTE` (Nível 2); vazio = provedor do pedido. Ex.: `local`/`claude-rapido` no plano e `claude` no agente.
- Provedor do plano indisponível ou sem suporte a plano: cai para o do agente; se nenhum serve, em `auto` vai direto ao agente.
- Esforço do Claude por nível: `CAD_IA_CLAUDE_ESFORCO_PLANO` (padrão `low`) e `CAD_IA_CLAUDE_ESFORCO_AGENTE` (cai no antigo `CAD_IA_CLAUDE_ESFORCO`). **Só simulado**: o ramo Claude nunca foi chamado de verdade.
- Evento `status`: "Resolvido sem IA", "Plano rápido (Qwen local)", "Análise completa (Claude Opus)" (com ": o plano rápido não resolveu" na escalada). `uso.nivel` = 0/1/2; `uso.etapas.plano|agente` = idas/entrada/saída de cada etapa; `uso.provedor_plano|provedor_agente`.

### Teto da escalada

`CAD_IA_ESCALADA_MAX_IDAS` (6) e `CAD_IA_ESCALADA_MAX_TOKENS` (40000, entrada acumulada). A cada ferramenta que o agente escalado pede, se o
teto já foi atingido, a execução é interrompida (`_OrcamentoEsgotado`) e `uso.orcamento_esgotado = true`. Resposta: se o rascunho tem operações e a
última edição não acusou nada grave na checagem, a proposta fica ("Parei no limite de análise (...), mas o rascunho passou na checagem: confira bem a prévia");
senão o rascunho é limpo e a resposta é "Não consegui resolver com segurança dentro do limite de análise (...). O plano rápido falhou por: ... Não deixei nenhuma proposta".
O agente escalado recebe, no fim do contexto, "O plano rápido já tentou e falhou" (programa e erro de cada tentativa, ≤ 900 caracteres). Agente direto (`modo=agente`) não tem esse teto.

### Gramática do Nível 0 (`ia/comandos.py`)

Regra: a frase INTEIRA é reconhecida (normalizada: sem acento, minúsculas, vírgula decimal, "por favor/pf/pode"), com `?` nunca; qualquer palavra fora da gramática vai para a IA.
Só dispara sem proposta a ajustar, com marcações todas de área (retângulo, nuvem, livre, círculo, elipse; sem texto) e pré-seleção não vazia, ou com UMA marcação de seta.

| comando | dispara | NÃO dispara (vai para a IA) |
|---|---|---|
| apagar | "apague", "apaga isso", "exclua tudo aqui", "tire isso aqui" | "apague só os textos", "apague tudo menos a parede", "apague as tomadas", "pode apagar?" |
| mover por medida | "mova isso 30 cm para a direita", "empurra esses itens 15cm pra esq", "mova 1,5 m pra cima", "sobe 20 cm", "desce isso 1 m" (mm, cm, m pela unidade do desenho) | "mova isso 30 para a direita" (sem unidade), "mova isso um pouco…", "mova só as tomadas 30 cm…", "…e gire 90", "mova a parede…", "desce isso 20 cm para a direita" |
| copiar por medida | "copie esta tomada 1 metro para a esquerda" | "copie isso 3 vezes", "copie isso 1 metro" (sem direção) |
| seta (uma marcação) | "mova", "mova isso pra cá", "mova esta tomada até onde a seta aponta", "copie pra cá" (origem→ponta) | "mova só a tomada pra cá", com outra marcação junto, seta sem seleção, "mova" sem seta |
| girar | "gira 90", "gire isso 45 graus", "gira 90 graus no sentido horário" (sem sentido = anti-horário) | "gira 90 graus em torno da porta", "gira 0", "gira 400", "gira" |
| camada | "passe isso para a camada ELE-TUE" (a camada TEM de existir, sem ambiguidade) | camada inexistente, "para outra camada", "…e apague o resto" |
| circuito | "muda pro circuito 5", "passa isso pro circuito 12" (só se o índice conhece o atributo e TODOS os itens são símbolos com ele) | "muda o circuito 5 pro 6", "troca o circuito 5", item sem o atributo, texto na seleção |

Nome de tipo no objeto ("esta tomada", "os interruptores", "esses pontos de luz", "os textos") só vale se TODOS os itens selecionados forem daquele tipo.
Testes: `tests/test_comandos.py` (135 casos, muitos negativos) e `tests/test_niveis.py`.

### Conferência de intenção (`plano.checar_intencao`, determinística, sem modelo)

Depois que o programa roda sem erro, três conferências baratas viram erro para o modelo corrigir (1 correção): (1) o pedido cita UM tipo ("as tomadas") e o
programa alterou itens de outro tipo (sem negação como "menos"); (2) há marcação de área e o programa alterou itens FORA da seleção sem o pedido falar de
"todos/desenho"; (3) o pedido dá UMA distância e o deslocamento aplicado tem outro valor ou sentido. Estruturais na API `cad`: `girar` sem `centro` gira
símbolos no próprio ponto de inserção (antes girava em torno do centro da caixa e a tomada "andava"), conjunto onde se espera ponto usa o centro e avisa.

### Limites de segurança do plano (itens da revisão)

`copiar`/matrizes recusam > 5 000 entidades criadas por proposta e qualquer edição recusa > 20 000 handles tocados (erro claro, recusa em ms, antes de simular);
acima de 3 000 handles tocados a checagem completa é resumida (não re-simula o rascunho a cada chamada). Exceção interna em `cad.X` volta ao programa como
mensagem genérica (detalhe só no log). Programa que estoura o prazo é abandonado (`ApiCad.abandonado` impede a thread presa de mexer no rascunho; o pedido
termina com erro); isolamento indisponível escala direto ao agente. O que vem do desenho entra no contexto entre `<dados_do_desenho>` e os prompts mandam tratá-lo como DADO, nunca instrução.
`GET /api/saude` traz `isolamento`.

### Validação e medição (Qwen local, 3 rodadas, modo `auto`, 14/12/2026)

Banco de validação separado: `tests/test_ia_real_validacao.py` (15 casos novos, informais, oráculos rígidos). A "validação inicial" foi medida ANTES de qualquer ajuste:
33/45 (73%), contra 54/54 do banco original: o banco original estava otimista. Falhas iniciais reais: `girar` movia a tomada (silencioso), `val_duas_acoes` 0/3, `val_texto_condicional` 1/3.
**Ressalva**: depois da medição inicial, algumas correções (girar no próprio ponto, conferência de tipo/distância) foram motivadas por essas falhas; a validação deixou de ser 100% independente.

| | validação inicial | validação final | banco original final |
|---|---|---|---|
| acerto por rodada | 11, 10, 12 de 15 (33/45) | 14, 13, 12 de 15 (39/45) | 18, 18, 18 de 18 (54/54) |
| entrada por rodada | 101 / 45 / 124 mil | 84 / 74 / 43 mil | 39,0 / 39,0 / 42,0 mil |
| saída por rodada | 8,5 / 1,1 / 3,2 mil | 2,8 / 2,5 / 1,3 mil | 0,6 / 0,6 / 0,7 mil |
| segundos | 117 / 36 / 63 | 74 / 48 / 34 | 34 / 34 / 37 |
| nível 0 / 1 / 2 (casos) | 0 / 15 / 0 | 2 / 11-13 / 0-2 | 4 / 14 / 0 |
| escaladas | 2 / 0 / 2 | 2 / 1 / 0 | 0 / 0 / 0 |

Custo das escaladas na validação final: `val_duas_acoes` 8 idas / ~37 mil tokens (plano + 6 do agente, dentro do teto) em 2 das 3 rodadas; `val_copiar_3_vezes` 4 idas / 15 mil em 1.
Nível 0 (0 tokens): no banco original, `apagar_isso_atalho`, `mover_distancia_tomada`, `mover_com_seta`, `copiar` (4/18); na validação, `val_subir_interruptores` e `val_empurrar_esquerda` (2/15).
Ainda falham na validação: `val_continuacao` (0/3: o plano volta a perguntar ou muda os 3 pontos de luz), `val_conta_eletrica` (1/3 sem o valor certo), `val_interruptor_ao_lado_da_porta` e `val_duas_acoes` (1 rodada cada).

## Pedidos espaciais e limite de perguntas

Origem: um uso real em que a IA perguntou quatro vezes seguidas (direção, distância, "sim"...), depois moveu todas as caixas da tela
em vez da marcada e terminou sem proposta (~55 mil tokens). Causas confirmadas e correções:

- **Perguntas em cadeia.** Regra de produto: no máximo UMA pergunta por tarefa. A sessão guarda `n_perguntas` e `texto_tarefa` na
  pergunta pendente; com pergunta pendente respondida (mesmo "sim") o contexto diz "NÃO pergunte de novo, PROPONHA e diga o que
  assumiu em print()" e `plano.rodar_plano(sem_pergunta=True)` recusa a pergunta (1 volta ao modelo com a ordem de propor; se
  insistir, escala). Se o agente ainda perguntar, o servidor troca pela mensagem de falha (`orquestrador.mensagem_falha`).
- **A continuação perdia o alvo.** Uma pergunta sem marcação gravava `anteriores = None` e a resposta ("2m") ia buscar na tela
  inteira. Agora a continuação mantém o alvo original (`ANT`, marcações, contagem), o contexto traz "ALVO DESTA TAREFA: ANT = ...
  aplique SÓ a ele" no lugar da região da tela, e `checar_intencao` rejeita programa que toque itens fora do alvo (salvo "também",
  "outras", "todos"...).
- **Pedido espacial sem entorno.** Para pedido com linguagem de lugar/cor ("lado", "afastar", "linha cinza", "entre") e um alvo, o
  plano recebe a seção "Entorno da marcação" (até 700 caracteres, em código; hoje unificada com o mapa do projeto, ver "Mapa do projeto no contexto"): textos-nome próximos, o primeiro obstáculo em cada
  direção com camada e cor, e quanto dá para mover sem sobrepor. Imagem: ver a medição abaixo.
- **`cad.afastar(s, de, direcao, distancia, livre_de, folga)`** (`ferramentas_cad/afastamento.py`): move o símbolo e o rótulo como um
  bloco, o mínimo para não tocar em nada de `livre_de` (padrão: símbolos, textos e linhas, exceto as ligações do objeto e as linhas
  que já cruzam o objeto). Sem distância anda pelo menos 2x o tamanho do símbolo (ou só o necessário para sair de cima de um
  símbolo/texto); sem direção escolhe a de menor deslocamento ou foge de `de`; com `distancia` só confere e alerta sobreposição.
  Numa marcação com símbolo e linhas soltas, só o símbolo e o rótulo andam. Direções em português (leste, direita, cima, graus).
  Sem espaço dentro do alcance: erro dizendo o que bloqueia e o que tentar.
- **Cor e rótulo.** `s.cor('cinza'|8)` filtra pela cor efetiva (ByLayer = a da camada); `cad.rotulo("GALPÃO")` devolve o texto e o menor
  contorno fechado que o cerca, para `de=`/`livre_de=`.
- **Agente.** Operação que existe em outra ferramenta consolidada agora diz onde fica (`consultar_com_script` está em `script`).
- **Falha.** A resposta final é curta: o que tentou, por que não vale e UMA sugestão, sem handles nem erro interno.

## Mapa do projeto no contexto

O mapa do projeto (`docs/mapa-projeto.md`: zonas com nome, referências nomeadas, convenções) entra na IA de três formas.

- **Seção "Entorno da marcação" unificada** (`contexto.secao_entorno`, até 900 caracteres, dentro da delimitação de dados do desenho). Geometria local calculada em código (tamanho, primeiro obstáculo e espaço livre por direção) + o `recorte` do mapa para o alvo (em que zona está, vizinhas por direção, referências nomeadas com distância, convenções) + onde ficam as zonas/referências que o pedido cita pelo nome. Zonas confirmadas pelo usuário vêm primeiro; contorno estimado é citado como "aprox."; com zonas no mapa os rótulos próximos da geometria saem (o mapa já os nomeia). Entra no pedido espacial com alvo (marcação ou alvo preservado da continuação) e também quando o pedido cita uma zona/referência pelo nome (`mapa_projeto.citadas`), mesmo sem marcação: aí diz onde a zona fica (caixa e, havendo alvo, direção e distância). Sem mapa, é o entorno de antes.
- **`cad.zona(nome)` / `cad.ref(nome)`**: conjunto com as entidades da zona ou da referência nomeada do mapa, com `.caixa`; valem em `de=`/`livre_de=` de `cad.afastar` e `cad.aproximar`: `cad.afastar(alvo, de=cad.zona("vagas"), livre_de=cad.ref("linha cinza"))`. `cad.ref` tenta o índice e depois o mapa; sem achar, o erro lista os nomes dos dois.
- **Custo**: a seção custa ~200 a 900 caracteres só nos pedidos espaciais/citados; prompt + cola do plano continuam em 5 488 (teto 5 500) e o prompt do agente em 4 142 (teto 4 150).

Origem do mapa: o passo determinístico roda na importação e, para projetos importados antes do mapa existir, de forma preguiçosa no primeiro pedido de IA ou na primeira abertura da gaveta (teto de 8 s; em falha segue sem mapa). A leitura com IA da importação só usa o modelo local; o Claude só lê o projeto se o usuário pedir.

## Sessão por projeto (Fase 6)

Código: `armazenamento/sessao.py` (arquivo, tetos, destino da proposta), `ia/memoria.py` (abre a memória do pedido, grava ao fim,
resumo das operações em código), `ferramentas_cad/memoria_ferramentas.py` (`anotar`) e `ferramentas_cad/posicionamento.py`
(`posicionar_junto`). O servidor mantém `dados/projetos/<id>/sessao.json` (escrita atômica, tetos de tamanho, some com o projeto);
**nenhuma chamada extra ao modelo**: tudo é escrito pelo servidor ao fim de um pedido CONCLUÍDO.

| o que fica | como | teto |
|---|---|---|
| fatos do desenho | `cad.anotar("muro = camada MUROS")` / ferramenta `anotar` (o modelo diz) + o que o índice já sabe (circuito no atributo X, referências); deduplicados, tratados como DADO | 6 fatos, 90 car., 3 por pedido |
| últimos pedidos | texto, resumo gerado das OPERAÇÕES (não do texto do modelo: "moveu 3 PONTO_LUZ (dx 0, dy +0,5 m)") e destino da proposta (aceita/rejeitada/pendente/obsoleta/desfeita; lido do arquivo da proposta) | 3 pedidos |
| pergunta pendente | a última frase com `?` da resposta, opções citadas, marcações e conjuntos do pedido; a resposta curta do usuário ("essa", "pro 7") a completa; pedido novo com marcação e 4+ palavras a ignora e limpa | 240 car., 5 opções |
| conjuntos do pedido anterior | `ANT` = o que o pedido tocou (ou achou, numa consulta); `ANT1..` = pré-seleção de cada marcação (2+ marcações). Valem em `cad.sel('ANT')` / `selecao='ANT'` | 5 000 handles por conjunto, 4 conjuntos |

No contexto inicial a seção "Sessão" (≤ 800 caracteres, entre `<dados_do_desenho>`) **substitui** as "últimas 6 trocas" (que ficam só de
reserva em projeto sem sessão) e vem com UMA frase fixa do servidor fora do bloco de dados ("aqui/isso = marcações NOVAS; ANT só para
aquelas, a outra, desfaz"). Invalidação: os conjuntos só valem na MESMA versão em que foram gravados (ou na que a própria proposta gerou,
ao ser aceita) e só com handles que ainda existem (`conjuntos_validos`); restaurar uma versão apaga `ANT` e marca como "desfeita" o que foi
aceito depois dela; aceitar outra proposta muda a versão e invalida; **rejeitar mantém os conjuntos** (o desenho não mudou) e só troca o
destino. Posicionamento: `cad.inserir_bloco(junto_a='M1'|porta|conjunto, lado=, afastamento=)` e `posicionar_junto` calculam a posição
(parede mais próxima, rotação/camada/escala/atributos do vizinho do mesmo bloco) em código; o modelo nunca soma coordenadas.

Conferência contra o pedido (fechamento de 14/12/2026): o que foi pedido existe e tem testes (`test_sessao*.py`, `test_fase6_*.py`). Defeitos
achados e corrigidos: (1) `cad.circuito(n)` devolve blocos E textos misturados e o item de um bloco tinha `texto = None`, então
`"#2,5" in i.texto` dava `TypeError`, o plano falhava duas vezes e escalava para o agente (~40 mil tokens): é a causa de
`val_texto_condicional` falhar 2 de 3; agora `Item.texto`, `.bloco` e `.camada` são `""` e nunca `None` (`script/_executor_plano.py`). (2) A
sessão não era documentada nem medida: esta seção e a tabela final. Decisões que ficam (não são defeitos): rejeitar não invalida os conjuntos;
`val_continuacao`/`val_seq_aquelas` dependem de o modelo usar `ANT`.

Medição da sessão (Qwen local, 3 rodadas; `tests/saida/*-f6base-*` antes, `*-f6v1-*` depois): banco 54/54 → 53/54; validação (15 casos + 4 de
conversa) 37/57 → 51/57. Contexto inicial: mediana +0 caracteres com a sessão (o resumo substitui as trocas), máximo +294 (pergunta pendente).

## Modelos do projeto na IA

Os modelos confirmados (`docs/modelos-projeto.md`) chegam à IA por quatro caminhos:

1. **Ficha** (`contexto._secao_modelos`): seção "Modelos do projeto" com UMA linha por modelo ATIVO e confirmado (símbolo: `tomada_tug: «Tomada TUG» bloco TUG
   (CIRCUITO=3; POTENCIA=100VA; ALTURA=BAIXA)`; percurso: `eletrocalha: «Eletrocalha» largura 0.1; variantes Eletrocalha 200=0.2; ...`), no máximo 8 linhas
   + `+N` e "N sugestões pendentes de confirmação" quando houver. Dentro de `<dados_do_desenho>`. Sem modelo confirmado a seção não existe (o contexto fica
   idêntico ao de antes). Falha ao ler `modelos.json` = sem a seção.
2. **API `cad`** (plano): `cad.inserir(modelo, ponto=None, rotacao=None, atributos=None, junto_a=None)` -> `inserir_modelo` (o modelo vem pelo nome, id ou tipo, também
   pelo começo do tipo: `"tomada"` acha `tomada_tug`; `junto_a` usa a MESMA regra de `inserir_bloco`, parede mais próxima, em código);
   `cad.percurso(modelo, pontos=None, de=None, para=None, largura=None, variante=None, texto=None)` -> `desenhar_percurso` (`de`/`para` = símbolo, conjunto ou
   ponto); `cad.modelos()`; `cad.conferir_legenda()` (devolve o texto da conferência); `cad.gerar_legenda(ponto | 'M1', titulo=None)` ('M1' = canto superior
   esquerdo da área marcada). Só repassam às ferramentas registradas, que validam (formato dos atributos, variantes, camada). Regra na cola:
   "se há modelo do tipo (ficha), `cad.inserir`/`cad.percurso`, não `inserir_bloco`/polilinha".
3. **Agente e MCP**: `inserir_modelo`, `desenhar_percurso` e `gerar_legenda` em `desenhar`; `listar_modelos` e `conferir_legenda` em `consultar`; `trocar_modelo` em
   `editar` (por omissão, é edição). Definições: 5 694 caracteres sem a elétrica (teto ~6 mil), 6 614 com. Uma frase no prompt do agente. No modo
   `detalhadas` (legado) as ferramentas de modelos ficam sob demanda (`usar_ferramentas`).
4. **Nível 0** (`comandos.reconhecer_legenda`, frase inteira, sem `?`): "gera a legenda aqui" com UMA marcação de área (retângulo, nuvem, caneta) SEM texto e
   SEM nada dentro -> `cad.gerar_legenda("M1")`; "confere a legenda" (também "verifica/revisa/checa", "confere se a legenda está ok") -> só responde (sem proposta;
   `uso.atalho = legenda_conferir`). Não dispara: com desenho na área, duas marcações, círculo/seta, "falta legenda, cria uma aqui", "gera a legenda e confere",
   "confere a legenda?", "confere a legenda das tomadas" (vão para a IA). Testes: `tests/test_modelos_na_ia.py`.

Estrutural: `cad.centro('M1')` etc. valem em `cad.inserir(junto_a=...)`; uma legenda fora da extensão do desenho continua acusando "saíram da extensão" (alerta grave: o programa
volta ao modelo), por isso o caso do banco usa uma área dentro da extensão.

Casos novos do banco de validação (`val_modelo_*`, preparo: tomada confirmada a partir da TUG 165, eletroduto a partir da polilinha 1D2, eletrocalha com variantes 100/200;
oráculos rígidos sobre as operações da proposta; escritos antes da implementação, MAS o texto do caso do eletroduto ganhou a marcação do quadro e o da legenda uma área
dentro da extensão depois da primeira rodada, e a baseline foi medida de novo com a versão final dos casos). Qwen local, 3 rodadas, antes (código do commit 4b58125) × depois:

| caso | antes | depois |
|---|---|---|
| "coloca mais uma tomada aqui, circuito 7, 300 de potencia" (igual ao modelo, `POTENCIA` = `300VA`) | 1/3 (copia o vizinho; o formato só sai certo por sorte) | 3/3, 1 ida, ~2,7 mil tokens |
| "puxa um eletroduto dessa tomada até o quadro" (M1 tomada, M2 quadro) | 2/3 (usa `cad.linha`/`inserir_bloco` soltos; 2 das 3 rodadas escalaram, 29 e 40 mil tokens, e uma errou a camada) | 3/3, 1 ida, ~2,9 mil |
| "desenha uma eletrocalha de 200 daqui até ali" (2 marcações) | 0/3 (`cad.linha` na camada ELE-ELETRODUTO em 2 rodadas; na outra, `substituir_texto` e 10 operações) | 3/3, 1 ida, ~3,4 mil (largura 0,2 pela variante) |
| "falta legenda, cria uma aqui" | 0/3 (1 escalada de ~40 mil tokens; nas outras, `cad.escrever` solto) | 3/3, 1 ida, ~3,2 mil |
| "confere a legenda" | 0/3 (1 escalada de 38 mil tokens; nas outras, listou o grupo da legenda sem conferir) | 3/3, Nível 0, 0 tokens |
| total | 3/15, 3 escaladas em 15 pedidos (~40 mil tokens cada) | 15/15, nenhuma escalada |

## Medição final (14/12/2026)

Linha de base de 14/12/2026 (agente com ferramentas detalhadas, antes da reestruturação): ~740 mil tokens de entrada e ~17 min nas 18 do banco original, 17/18.
Agora: planta sintética, `tests/test_ia_real.py` (18 casos) e `tests/test_ia_real_validacao.py` (24 casos: 15 de validação + 4 de conversa + 5 de modelos do projeto), `tests/saida/*-final-r{1,2,3}-*` (Qwen local, 3 rodadas)
e `*-haiku-final-*` (`claude-rapido`, 1 rodada, custo equivalente ~US$ 0,014 no banco e ~US$ 0,030 na validação). O Opus (`claude`) NÃO foi medido com o código novo.

| | antes (14/12) | **Qwen banco (18)** | **Haiku banco (18)** | **Qwen validação (24)** | **Haiku validação (24)** |
|---|---|---|---|---|---|
| acerto | 17/18 | **18, 17, 18 de 18** (53/54) | 17/18 | **22, 22, 23 de 24** (67/72) | 21/24 |
| tokens de entrada | ~740 mil | 42,7 / 39,7 / 39,7 mil | 30 novos + 75,8 mil de cache | 100,8 / 87,3 / 67,6 mil | 64 novos + 209 mil de cache |
| tokens de saída | - | 0,6 / 0,6 / 0,5 mil | 5,0 mil | 3,2 / 2,5 / 1,2 mil | 14,6 mil |
| segundos (total) | ~1 020 | 36 / 35 / 35 | 58 | 76 / 71 / 56 | 134 |
| níveis 0 / 1 / 2 (casos) | - | 4 / 14 / 0 nas 3 | 4 / 14 / 0 | 3 / 20 / 1; 3 / 20 / 1; 3 / 21 / 0 | 3 / 19 / 2 |
| escaladas ao agente | - | 0 / 0 / 0 | 0 | 1 / 1 / 0 | 2 |

Leitura e ressalvas (medido, salvo onde dito):
- Banco original: de ~740 mil para ~40 mil tokens de entrada (-95%) e de ~17 min para ~35 s, no Qwen local; nenhuma escalada nos 54 pedidos e 12 deles resolvidos sem modelo (Nível 0).
- Validação: 67/72 (93%) contra 33/45 na primeira medição (73%, 14/12 de manhã, 15 casos) e 51/57 depois da Fase 6 (19 casos). Os 5 casos novos de modelos valem 15/15 (eram 3/15 sem a ligação). Nos 19 casos comparáveis a entrada por rodada foi 85,6 / 75,1 / 52,5 mil (era 87,5 / 99,5 / 106,8 mil na Fase 6: `val_texto_condicional` e `val_conta_eletrica` deixaram de escalar com o `Item` sem `None`; ainda escalam `val_interruptor_ao_lado_da_porta` e `val_seq_pergunta_resposta_curta`, uma vez cada).
- Tokens do Haiku: a coluna "novos" é a entrada não cacheada; o "cache" são as leituras de cache do Claude Code embutido (a cola e o prompt do SDK), que o custo em dinheiro já considera.
- Instáveis (falham em parte das rodadas, sem relação com a mudança): `val_grupo_apto_inteiro` (Qwen 2/3 e Haiku: moveu 7 itens a mais que os 145 esperados), `val_seq_aquelas` (Qwen 2/3: 2 tomadas a mais que as 4 esperadas), `val_apagar_menos_tomadas` (Qwen 1/3: faltaram 3 das 16 remoções esperadas), `apagar_tipo_na_area` (Qwen 1/3: apagou 6 dos 22 textos esperados; o programa filtrou também por camada), `atributo_lote_potencia` (Haiku: não gerou proposta; Qwen 1/3 na Fase 6), `val_interruptor_ao_lado_da_porta` (Haiku: não gerou proposta). `val_modelo_gerar_legenda` no Haiku inventou um ponto em vez de usar a marcação (falha 1/1).
- Os oráculos não foram afrouxados; a cola do plano perdeu dois exemplos (`cad.atributos` e `cad.aproximar`) e a função `cad.regiao` foi para a linha "Também" para caber nos 5 500 caracteres: não foi possível separar o efeito disso do ruído do Qwen (`val_apagar_menos_tomadas` era 3/3 antes).
- Tamanhos: prompt + cola do plano 5 494 (teto 5 500); prompt do agente 4 139 (teto 4 150); definições consolidadas 5 694 sem a elétrica / 6 614 com; contexto inicial do plano: mediana de +0 caracteres com a sessão, máximo +294 (pergunta pendente); a seção de modelos ocupa ~300 a 450 caracteres e só existe com modelo confirmado.

## Ferramentas consolidadas (modo agente e MCP)

`ia/consolidadas.py`: as 59 ferramentas do registro viram 8 (`consultar`, `selecao`, `editar`, `geometria`,
`desenhar`, `eletrica`, `script`, `ver`) com `operacao` + `dados`. A descrição tem UMA linha por operação (nome +
campos, `*` = obrigatório; formato inspirado no autocad-mcp, MIT); `dados` é validado pelo modelo pydantic da
operação e, em erro, a resposta lista os campos esperados. Campos soltos na raiz e `dados` em JSON texto também
são aceitos. É só apresentação: o registro e os nomes antigos seguem (`Catalogo.obter` aceita os dois; a interface
web chama `POST /api/.../ferramentas/{nome}`; o MCP continua aceitando os nomes antigos). O evento `ferramenta`
mostra o nome da OPERAÇÃO e os `dados`. `CAD_IA_FERRAMENTAS=detalhadas` volta ao núcleo + `usar_ferramentas`
(código legado mantido, testes antigos mantidos); no padrão não há stubs do Claude nem meta-ferramenta.

| definições enviadas por ida (caracteres) | antes | depois |
|---|---|---|
| registro inteiro (59) | 37 323 | - |
| núcleo + `usar_ferramentas` (local, padrão da Fase 3) | 13 562 | **5 245** (6 165 com as elétricas) |
| Claude (núcleo + stubs com esquema real) | 33 727 | **5 021** |

## Prévia renderizada e atributos alterados

Verificado: era **defeito do render**, não do modelo. Com só o atributo alterado, a imagem-base (original) já tinha o
valor velho e a prévia desenhava o novo exatamente por cima ("99" sobre "1", "250VA" sobre "100VA"), ilegível; por isso
um modelo "via" só 1 de 4 TUGs com o valor novo. Correção: `render._apagar_atributos_antigos` apaga da imagem o texto
antigo dos atributos dos INSERT cujo valor mudou (teste `tests/test_render_previa_atributos.py`).

## Eventos (SSE)

`GET /api/pedidos/{id}/eventos` reenvia o que já está gravado e depois segue ao vivo; fecha no
`fim`. Cada evento tem `id: <seq>` (1, 2, 3…); ao reconectar, o navegador manda `Last-Event-ID` e
só recebe o que faltou (também aceita `?desde=N`). Ping a cada 15 s.

| evento | dados | quando |
|---|---|---|
| `status` | `{texto}` | recebido, preparando contexto, provedor começou, cancelado |
| `pensamento` | `{texto}` | texto intermediário da IA (entre ferramentas) e raciocínio do modelo local |
| `ferramenta` | `{nome, argumentos, resumo, erro}` | cada chamada (argumentos grandes viram `{_resumido: "..."}`); modo plano: `nome` = `cad.<função>`; agente consolidado: o nome da operação e os `dados` |
| `mensagem` | `{texto}` | resposta final ao engenheiro |
| `proposta` | `{proposta_id}` | proposta pendente criada |
| `erro` | `{texto}` | falha (mensagem em português) |
| `fim` | `{status}` | `concluido`, `erro` ou `cancelado` |

## Registros na conversa (`conversa.jsonl`)

```json
{"tipo": "pedido", "papel": "usuario", "pedido_id": "...", "texto": "...", "marcacoes": [...],
 "proposta_ajustada": null, "provedor": "claude", "em": "..."}
{"tipo": "resposta", "papel": "ia", "pedido_id": "...", "texto": "...", "proposta_id": "..." | null,
 "status": "concluido" | "erro" | "cancelado", "provedor": "claude", "em": "..."}
```

Propostas finalizadas pelo MCP entram como `{"tipo": "resposta", "papel": "ia", "origem": "mcp",
"pedido_id": null, ...}`.

## Provedores

`GET /api/ia/provedores` → `[{id, nome, disponivel, detalhe, padrao}]` (`padrao` é um campo extra).

### claude
- `claude_agent_sdk.query()` com o CLI embutido no pacote (Claude Code 2.1.346) e o login da
  máquina (`~/.claude`, assinatura Max). Disponibilidade: `claude auth status` (cache de 5 min).
- Ferramentas do registro num servidor MCP em processo (`create_sdk_mcp_server`, nome `cad`).
  `tools=[]` (nenhuma ferramenta embutida: arquivo, shell, web), `allowed_tools` só com
  `mcp__cad__*`, `permission_mode="dontAsk"`, `setting_sources=[]` e `strict_mcp_config=True`
  (não carrega MCPs, hooks, CLAUDE.md nem skills do usuário), `--no-session-persistence`.
- Modelo `config.CLAUDE_MODELO` (padrão `claude-opus-5-5`); esforço opcional em
  `CAD_IA_CLAUDE_ESFORCO` (low…max; sem valor = padrão do modelo).
- A imagem inicial vai como bloco `image` (base64) na mensagem do usuário; imagens de
  `ver_regiao`/`ver_rascunho` voltam como conteúdo de imagem MCP. Os dois caminhos foram
  conferidos num teste com o Haiku (ele descreveu as duas figuras corretamente).
- Cancelamento fecha o gerador do SDK, o que encerra o subprocesso do Claude Code.
- Lista de ferramentas fixa na sessão: as sob demanda vão como stubs (ver "Economia").

### local
- `openai.AsyncOpenAI(base_url=config.LOCAL_URL)` com `tools` (JSON Schema sem `$ref`) e
  `tool_choice="auto"`; imagem como data URL. Imagens devolvidas por ferramentas vão numa mensagem
  de usuário logo depois dos resultados (mensagens `tool` só aceitam texto).
- Disponibilidade: `GET /v1/models` com timeout de 3 s e cache de 20 s; se `qwen4-35b` não estiver
  carregado mas houver outro modelo, usa o outro e avisa no `detalhe`. Desligado → `disponivel:
  false` com "Ele só fica no ar no modo programação do servidor".
- `reasoning_content` (ou `<think>`) vira evento `pensamento`.
- Timeout por resposta: `CAD_IA_LOCAL_TIMEOUT_S` (300 s).
- `tools` refeita a cada chamada (`Sessao.ferramentas_atuais()`), com as carregadas por
  `usar_ferramentas` no fim (ver "Economia").

## Ferramenta coringa: script em sandbox

Código em `backend/src/cad_ia/script/`. Quando nenhuma ferramenta específica resolve, ou a edição é
grande e repetitiva (renomear dezenas de textos, recalcular algo em lote), a IA escreve um script
Python que usa o ezdxf. O prompt manda preferir as ferramentas específicas, porque são mais
rápidas e auditáveis.

### API

```python
from cad_ia.script import executar_script, ResultadoScript, verificar_codigo, CodigoRecusado

r = executar_script(origem_dxf, codigo, destino_dxf, timeout=60)  # nunca levanta exceção
r.ok, r.saida, r.erro        # contrato
r.diferenca, r.tempos        # extras: resumo do que mudou e os tempos/memória medidos
```

- `destino_dxf=None` só lê, sem gravar.
- `saida` é o stdout, cortado em ~4000 caracteres (3/4 do início e 1/4 do fim).
- `erro` é o traceback curto, só com as linhas do script.
- `diferenca` mostra adicionadas, removidas e modificadas por tipo, o total, `camadas_novas`,
  `camadas_sem_definicao` e `blocos_novos`, comparando as assinaturas das entidades em todos os
  layouts.

**Nomes disponíveis no script:**

- `doc`, `msp`, `ezdxf`, `math`, `Vec2`, `Vec3`;
- `entidades(handles)`, que devolve as entidades vivas;
- `selecao`, com as entidades da seleção `S1`, se a ferramenta recebeu `selecao`;
- `print` para a saída.

O `random` é semeado com 0 e `PYTHONHASHSEED=0`, para que o mesmo script gere os mesmos handles e
posições na verificação, na prévia e na aplicação.

**Ferramentas (grupo `cad`, sempre visíveis, mesmo quando o filtro esconde as elétricas):**

- `executar_script(codigo, descricao, selecao?)` (edita):
  - roda um ensaio sobre a versão base;
  - se o script falhar, devolve o erro à IA para ela corrigir;
  - se não mudar nada, avisa e não cria operação;
  - se mudar, devolve a saída, a diferença e os segundos, e o rascunho passa a ser
    `[OpScript(codigo, descricao)]`;
  - o `OpScript` precisa ser a **única** operação: recusa se já houver outras e substitui um
    script anterior;
  - avisa quando o script usa camadas sem definição.
- `consultar_com_script(codigo, selecao?)` (só leitura): para contas e levantamentos. Nada é
  gravado; se o script mexer em entidades, a ferramenta avisa que isso foi descartado.

O núcleo (`alteracoes/`) aplica o `OpScript` chamando `executar_script` na prévia e no aceite.

### Proteções

Não é uma prisão perfeita. A intenção é que um texto do DWG com *prompt injection* não consiga
fazer a IA ler ou gravar arquivos fora da pasta temporária, nem acessar a rede. São três camadas:

1. **Verificação do AST, no processo do servidor, antes de rodar:**
   - imports só de uma lista branca: math, cmath, statistics, itertools, functools, operator,
     collections, re, string, textwrap, json, copy, decimal, fractions, random, dataclasses,
     enum, bisect, heapq e ezdxf (exceto `ezdxf.addons.odafc`, `ezdxf.addons.browser` e
     `ezdxf.addons.drawing.qtviewer`);
   - nomes proibidos: `open`, `exec`, `eval`, `compile`, `__import__`, `globals`, `locals`,
     `vars`, `input`, `breakpoint`, `memoryview`, `delattr`, entre outros;
   - qualquer atributo que comece com `__`;
   - atributos perigosos: `saveas`, `save`, `readfile`, `recover`, `write_text`, `read_bytes`,
     `unlink`, `addons`, `f_globals`, `gi_frame`, `tb_frame` e afins;
   - módulos perigosos como atributo de outro módulo (`os`, `sys`, `subprocess`, `socket`,
     `shutil`, `pathlib`, `ctypes`, `importlib`, `builtins`, `io`, `environ`, `system`…): sem
     isso, `ezdxf.filemanagement.os.environ` lia o ambiente (o gancho ainda barra `os.system` e
     `listdir` fora das pastas permitidas);
   - `getattr`/`setattr`/`hasattr`/`type`/`dir` proibidos em qualquer posição (ver Endurecimento);
   - máximo de 30 000 caracteres.
2. **Subprocesso isolado:**
   - roda como `python -I` (ignora PYTHON* e o site do usuário), com o ambiente mínimo
     (PATH, HOME, LANG);
   - a pasta de trabalho é um tmpdir vazio, apagado no fim;
   - fica num grupo de processos próprio e recebe SIGKILL no grupo inteiro ao estourar o
     `timeout`;
   - roda com `nice 5`.
   - limites do kernel:

     | limite | valor |
     |---|---|
     | `RLIMIT_AS` | 2 GB (`CAD_IA_SCRIPT_MEMORIA_MB`) |
     | `RLIMIT_CPU` | timeout + 5 s |
     | `RLIMIT_FSIZE` | 1 GB |
     | `RLIMIT_CORE` | 0 |
3. **Gancho de auditoria (`sys.addaudithook`) no filho:**
   - é instalado depois de abrir o DXF;
   - **leitura** só nas pastas do Python e do venv, nas fontes, no `~/.cache/ezdxf`, no tmpdir e
     em `/dev/null` e `/dev/urandom`;
   - **escrita** só no destino e no tmpdir;
   - bloqueia import de módulos de rede e de processo (socket, subprocess, ctypes,
     multiprocessing, http, urllib, ssl…);
   - bloqueia a criação de socket, `os.system`, `fork`, `exec*`, `spawn`, `kill`, `chdir`,
     `putenv`, ctypes, `pickle.find_class`, `shutil.*`, novas threads e novos ganchos/trace;
   - operações de arquivo (`remove`, `rename`, `mkdir`, `chmod`…) só dentro do tmpdir;
   - listar pasta (`listdir`, `scandir`, `glob`) só onde a leitura é permitida (o import do
     Python lista as pastas das bibliotecas; bloquear isso fazia `from ezdxf import bbox` dar
     `ModuleNotFoundError` em submódulos ainda não carregados, como o `fontTools`).

Os testes (`tests/test_script.py`) desligam a camada 1 e confirmam que a camada 3 bloqueia
sozinha:

- ler `/etc/hostname` e `~/.ssh`;
- gravar fora do tmp;
- `import socket`;
- `_socket.socket()`;
- `os.system`;
- `os.listdir('/')`;
- `doc.saveas` fora do tmp.

### Endurecimento (revisão de segurança, `tests/test_sandbox_endurecimento.py`)

- **Falha fechada sem bwrap**: sem `bwrap` no PATH do serviço (ou com `CAD_IA_SCRIPT_BWRAP=0`) o plano e o
  script antigo NÃO rodam: erro "isolamento indisponível" (`ResultadoPlano.indisponivel=True`, para o
  orquestrador escalar para o agente). Só `CAD_IA_SCRIPT_SEM_ISOLAMENTO=1` (diagnóstico) libera, com
  `log.warning` a cada execução; falta de bwrap também gera `log.warning` no import.
  `sandbox.estado_do_isolamento()` devolve `pronto`, `modo` (`bwrap`, `diagnostico-sem-isolamento`,
  `indisponivel`), `seccomp` e `aviso`, para um endpoint de saúde.
- **bwrap**: `--unshare-all --unshare-user --disable-userns --cap-drop ALL` (sem rede, PIDs, IPC, userns
  aninhado). No plano o tmp é um tmpfs de 16 MB e `RLIMIT_FSIZE` é 4 MB.
- **seccomp** (`CAD_IA_SCRIPT_SECCOMP=0` desliga): filtro BPF montado com a `libseccomp.so.2` do sistema via
  ctypes (nenhuma dependência nova) e entregue por `bwrap --seccomp`. Nega (EPERM) ptrace, mount e afins,
  process_vm_*, keyctl, bpf, userfaultfd, io_uring_*, setns/unshare, mknod, fork/vfork, `clone` sem
  `CLONE_THREAD` e `socket` fora de AF_UNIX; `clone3` volta ENOSYS (a glibc cai no `clone`). `execve` NÃO é
  negado (o bwrap precisa dele para iniciar o Python). Sem libseccomp o sandbox segue sem o filtro (log).
- **AST** (plano e script antigo): `getattr`, `setattr`, `hasattr`, `delattr`, `type`, `vars`, `dir` são
  recusados em QUALQUER posição (`g = getattr` também), assim como `attrgetter`, `methodcaller`,
  `Formatter`, `get_type_hints`, `mro`, `.format`. No plano os imports são só `math, re, itertools,
  collections, statistics`; no script antigo saíram `typing` (avalia strings).
- **Builtins** do `exec` (plano): lista branca (len, range, enumerate, zip, sorted, min, max, sum, abs,
  round, int, float, str, bool, list, dict, set, tuple, print, isinstance, any, all, map, filter, reversed,
  repr, format, chr, ord, divmod, pow, iter, next, slice, callable, exceções comuns) e `__import__` restrito.
  Script antigo: builtins comuns sem os acima e sem open/eval/exec/compile/globals/locals/input, e
  `__import__` restrito à lista branca.
- **Globais do que o programa alcança**: `cad`, conjuntos e itens são criados por `_api` com globais
  próprios (só `__builtins__` enxuto); o canal fica em descritores altos não herdáveis (0 e 1 apontam
  para /dev/null) dentro de closures, e `os`/`sys` não estão nesses globais.
- **Mensagem final autenticada**: o pai gera um segredo por execução e o entrega na 1ª linha do stdin do
  filho (nunca em env/argv); a linha `fim` sem o segredo certo derruba a execução. `saida`/`erro`/`pergunta`
  são truncados em 2000 caracteres no pai; o total recebido do filho é limitado (32 MB).
- **Filho**: antes do código, `_posixsubprocess`, `_socket`, `_ctypes`, `_posixshmem`, `_multiprocessing`,
  `mmap`, `resource`, `signal`, `importlib`, `subprocess` etc. saem do `sys.modules`; um buscador no
  `sys.meta_path` recusa esses nomes e qualquer módulo builtin ou extensão C não carregado antes (o
  evento de auditoria `import` não dispara para `importlib.import_module` nem para builtins); `os`/`posix`
  perdem `mkfifo`, `mknod`, `setxattr`, `fork*`, `exec*`, `kill*`, `spawn*`, `setsid`, `system`, `popen`…;
  `operator.attrgetter/methodcaller` e `string.Formatter` são removidos dos módulos do processo.
- **Pai (plano)**: `atender` roda numa thread daemon com prazo; o `prazo_total` inclui o tempo gasto nele.
  Estourou: o filho é morto e o resultado volta com `abandonado=True`. Uma thread presa não pode ser morta e
  pode ainda mexer no rascunho: quem chamou deve restaurar/descartar o estado e não aplicar nada. A escrita
  no stdin do filho tem prazo (filho que não lê não trava o pai). stderr é lido só no final (8 kB) e vai
  para o log; a mensagem ao modelo é genérica.

### Limitações conhecidas

- `RLIMIT_NPROC` NÃO é aplicado: é por uid real e o filho roda com o uid do servidor, então um limite baixo
  derrubaria o próprio serviço. Contra processos novos valem o seccomp, o namespace de PIDs e o AST.
- seccomp não nega `execve` (necessário para o bwrap iniciar o Python); o exec só troca a imagem do filho
  dentro do namespace, sem fork e sem rede. Para negar também, seria preciso um filtro com
  `SCMP_ACT_NOTIFY`/um launcher intermediário que carregue o filtro depois do exec do Python.
- No script antigo a biblioteca `ezdxf` inteira fica ao alcance do programa. As camadas contra o acesso
  a internos do processo são a verificação de AST e a retirada de funções do filho; se a verificação de
  AST for desligada (só diagnóstico), a defesa se reduz ao bwrap, ao seccomp e ao gancho de auditoria.
- Com a verificação de AST e os builtins enxutos desligados (só diagnóstico), a introspecção do próprio
  processo deixa de ser barrada: por isso essas chaves nunca devem ser usadas em produção.
- `os.path.exists`/`os.stat`/`os.readlink` não têm evento de auditoria (e o `realpath` do gancho depende
  deles): vazariam a existência de caminhos, mas o bwrap só mostra /usr, o venv e o tmp.
- CPU e RAM podem ser consumidas até os limites: até 2 GB e um núcleo por até `timeout` s
  (120 s por padrão na ferramenta, `CAD_IA_SCRIPT_TIMEOUT_S`). Dois scripts pesados ao mesmo
  tempo apertam a memória (`CAD_IA_SCRIPT_SIMULTANEOS`, padrão 2).
- No script antigo o arquivo gravado pode chegar a 1 GB (`RLIMIT_FSIZE`) e o tmp é o disco do host.
- Os limites de tamanho de conjunto em `cad.copiar` e afins ficam em `api_cad.py`/`cad.py`.
- O ezdxf lê fontes em pastas do sistema e do usuário, e essas leituras são permitidas.
- O stdout é limitado a 200 kB na memória.

### Medições (13/12/2026)

Script que gira todos os INSERTs e grava:

| desenho | entidades | total | abrir | VmPeak | RSS máx. |
|---|---|---|---|---|---|
| `planta-eletrica.dxf` | 259 | 0,5 s | — | 123 MB | 51 MB |
| `planta-grande.dxf` | 20 171 | 13,8 s | 4,3 s | 212 MB | 138 MB |
| DWG real de arquitetura de 33 MB (convertido) | 22 393 | 22,1 s | 10,5 s | 343 MB | 268 MB |

No desenho real, assinaturas antes/depois + gravação somam ~11 s. Um script pesado no mesmo
desenho (`ezdxf.bbox.extents(msp, fast=False)` + copiar as 22 393 entidades) levou 32,5 s, com
VmPeak 377 MB e RSS 301 MB. Os scripts simples rodam até com `RLIMIT_AS` de 400 MB.

Limite escolhido: **2 GB** de memória virtual (~5× o pior caso medido; o pico de ~1,5 GB do
servidor vem do cache e da renderização, não do script). Dois
scripts no limite ainda cabem em uma máquina com poucos GB livres. O timeout de 120 s da ferramenta cobre o ensaio.

Casos testados:

- laço infinito: morre no timeout;
- `bytearray(8 GB)`: `MemoryError`;
- `1/0`: traceback de 1 linha.

**Teste real (Qwen local):** "troque #2,5 por #4,0 em todos os textos de seção" na planta
sintética.

- O modelo chamou `buscar` e depois `executar_script` (laço de `replace` em TEXT e MTEXT); na
  2ª rodada chamou `executar_script` duas vezes (a segunda substituiu a primeira).
- Mudou 10 TEXT, sem adicionar nem apagar nada.
- 1ª rodada: 44 s, 5 idas ao modelo; depois da economia: 16 s, 4 idas (tabela em "Economia").
- Avisou que o quadro de cargas mostra "2,5" sem `#` e que esse ficou intocado.

## Testes

```bash
cd backend
uv run pytest tests/test_ia.py               # unitários (provedor roteirizado + núcleo falso), ~3 s
uv run pytest tests/test_script.py           # sandbox + ferramentas de script, ~12 s
uv run pytest tests/test_ia_economia.py      # pré-seleção, atalho, catálogo, listas por provedor, ~4 s
CAD_IA_TESTE_IA_REAL=local  uv run pytest tests/test_ia_real.py -s   # imprime USO (idas, tokens, cache)
CAD_IA_TESTE_IA_REAL=claude uv run pytest tests/test_ia_real.py -s -k tug   # gasta a assinatura
```

Os unitários cobrem: fluxo completo (pedido → eventos → proposta pendente), pedido sem operações,
cancelamento, erro do provedor, provedor indisponível, erros de ferramenta (validação, ErroFerramenta,
exceção, ferramenta inexistente), limite de chamadas, prazo, ajuste de proposta (antiga obsoleta,
ou mantida se nada mudou), falha da prévia, validações do POST, pedido órfão, API + SSE (com
Last-Event-ID), cancelamento pela API, região/descrições do contexto, schema sem `$ref` e o fluxo
do MCP.

## Resultados com provedores reais

Planta: `amostras/sintetica/planta-eletrica.dxf` (apartamento de 2 quartos, metros). Testes em
`tests/test_ia_real.py`, rodados em 13/12/2026. Os critérios são automáticos: bloco, camada,
atributo, posição dentro da parede marcada e handles certos.

**A. "adicione uma TUG do circuito 3 nesta parede"** (retângulo na parede leste da sala,
x=5,45–5,55, y 0,3–1,1)

| provedor | acertou? | tempo | ferramentas | resultado |
|---|---|---|---|---|
| local (qwen4-35b), 1ª | sim | 163 s | 4 | TUG/ELE-TOMADA, CIRCUITO=3, POTENCIA e ALTURA copiadas da TUG vizinha, em (5,30; 0,60), rot 90° |
| local (qwen4-35b), 2ª | sim | 97 s | 10 | idem em (5,25; 0,70), rot 270° (igual à TUG da mesma parede); desfez e refez uma inserção depois de conferir a imagem |
| claude (opus-5-5) | sim | 31 s | 7 | idem em (5,27; 0,55), rot 90°; conferiu com ver_regiao, desfez e reposicionou; avisou sobre o lado da parede |

**B. "mude estas tomadas para o circuito 5"** (retângulo no canto leste do quarto 2, com 2 TUGs do
circuito 6)

| provedor | acertou? | tempo | ferramentas | resultado |
|---|---|---|---|---|
| local (qwen4-35b) | sim | 193 s | 2 | `alterar_atributos` CIRCUITO=5 nos 2 handles certos (1AB, 1B0), sem apagar nem inserir |
| claude (opus-5-5) | sim | 9 s | 2 | idem; lembrou de conferir o quadro de cargas e a fiação |
| local, via HTTP + SSE | sim | 12 s | 2 | mesmo resultado; já com o prompt de resposta curta |

Observações:
- Os dois provedores usaram o contexto inicial (entidades + imagem) e quase não precisaram
  consultar. No caso A a rotação do símbolo variou (90° ou 270°), porque as TUGs do desenho não
  seguem um padrão único. Vale conferir na prévia.
- As respostas vieram mais longas que o pedido. O prompt passou a pedir "até 4 linhas" e o teste
  via HTTP já respondeu em 2 linhas (o Claude não foi rodado de novo, para poupar a assinatura).
- Na 1ª rodada local, o texto citou (5,55; 0,60) e a operação foi (5,30; 0,60): o modelo local
  pode descrever a coordenada errada. A operação é o que vale, e a prévia mostra a posição real.
- O tempo do local varia muito (97 a 193 s nos casos frios, 12 s com o cache do servidor quente).
  O Claude levou 9 a 31 s.
- Chamadas ao Claude neste desenvolvimento: 1 teste de fumaça com o Haiku (imagem inicial e imagem
  de ferramenta) e as 2 acima com o Opus.
