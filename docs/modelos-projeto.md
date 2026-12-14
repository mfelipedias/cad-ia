# Modelos do projeto (etapa 1)

Código: `backend/src/cad_ia/modelos_projeto/`. Testes: `backend/tests/test_modelos_projeto.py`.

Um **modelo** é o padrão que o usuário confirmou para um elemento do projeto. A IA e as ferramentas usam o
modelo para criar elementos iguais, contar e gerar/revisar a legenda.

- `ModeloSimbolo`: bloco (INSERT), camada, escala, rotação, estilo/altura do texto dos atributos, atributos
  (TAG -> exemplo, formato detectado: `numero_unidade`, `inteiro`, `decimal`, `circuito`, `letra`, `texto`,
  `vazio`; se é constante e o valor mais comum), handle de origem, ocorrências na versão consultada.
- `ModeloPercurso` (eletroduto, eletrocalha, perfilado, leito, fiação, outro): **perfil transversal** (lista de
  linhas, cada uma com `fator` de deslocamento = fator x largura / 2, camada, tipo de linha, cor, espessura),
  `largura` padrão (0 = linha simples), `variantes` nomeadas de largura, `tampa` (aberta|reta), `cantos`
  (vivo|chanfrado|arco), `anotacao` (texto junto ao trecho: `#2,5`, `Ø20`, `100x50`, circuito).
- `origem`: `sugerido` (calculado pelo servidor, não gravado) | `confirmado` | `manual`.
  `origem_modelo`: `projeto` (tirado do desenho) | `programa` (biblioteca embutida; ver "Biblioteca do programa").
  `ativos` guarda o modelo ativo por tipo (`PUT .../modelos/ativos`); sem escolha vale o primeiro confirmado.

## Armazenamento
`<DADOS>/projetos/<id>/modelos.json`, escrita atômica (`gravar_atomico`), independente da versão do desenho.
Só os confirmados/manuais ficam gravados; as sugestões são recalculadas a cada consulta (ids estáveis:
hash do bloco/camada) e os descartes ficam em `descartados`. Cada modelo guarda `versao_definicao`; ao consultar,
é revalidado na versão pedida (`situacao`: `ok`, `exemplar_ausente` = o símbolo de origem sumiu mas o bloco existe,
`bloco_ausente` = o bloco/camada não existe mais).

## Seleção que não serve
Etapa 1 aceita só: um INSERT (ou vários do mesmo bloco) e linhas/polilinhas retas (com textos opcionais para a
anotação). Símbolo explodido (traços soltos), blocos diferentes ou mistura de bloco com linha são **recusados**
com mensagem dizendo o que selecionar (HTTP 400); não se cria bloco automaticamente. Etapa 2: explodidos.

## Percurso: como o perfil é inferido
- 1 linha/polilinha aberta: percurso simples.
- Polilinha fechada: só retângulo alongado (>= 2x), com bordas em +-1 e tampa reta.
- 2+ linhas/polilinhas retas com o mesmo número de vértices: eixo = média das duas bordas extremas, largura =
  distância entre elas, demais linhas (centro) entram com seu fator. **Confere**: refaz as bordas a partir do eixo
  (offset com cantos vivos ou chanfrados) e recusa se alguma passar de 2% da largura.
- Limites: não trata arcos (bulge), bordas com vértices diferentes, nem curvas. Pares de uma camada são procurados
  só entre as 80 primeiras entidades, por caixas que se tocam; a sugestão traz um aviso com a largura mais comum.

## Desenhar percurso
`desenhar_percurso(modelo, pontos | de/para, largura | variante, tampa, texto)`: bordas por offset do eixo
(shapely, cantos vivos concordados; recusa quando a largura faz a borda interna se cruzar), tampa nas pontas,
anotação rotacionada ao longo do maior trecho. Tipo de linha/espessura próprios entram por `modificar` no novo handle.

## Legenda
`GET .../legenda/conferir`: itens usados sem modelo, modelos sem ocorrência e, se há legenda (grupo `legenda` do
índice ou camada LEGENDA/SIMBOLOGIA/CONVENÇÕES), itens que ela mostra e o desenho não usa e vice-versa; devolve
`mensagens` em linguagem simples. `POST .../legenda/gerar` cria **proposta** (nunca edita direto): título, uma
linha por modelo (símbolo/perfil + "nome - descrição") e moldura, na camada de legenda do desenho (ou `LEGENDA`,
que o catálogo já ignora na contagem), com a altura de texto típica do índice.

## Biblioteca do programa (etapa 2)
Código: `modelos_projeto/biblioteca/` (`definicoes.py` -> `gerar_biblioteca.py` -> `biblioteca.json` + `biblioteca.dxf`, versionados;
regenerar: `uv run python -m cad_ia.modelos_projeto.biblioteca.gerar_biblioteca`; o teste confere que dá o mesmo resultado),
`programa.py` (itens como modelos do desenho, escala, importação), `troca.py`. Testes: `tests/test_biblioteca_modelos.py`.

**Aviso importante.** A simbologia é a "convenção usual de mercado" em projetos elétricos prediais brasileiros, desenhada do zero com linhas,
arcos, círculos e sólidos (nada copiado de norma, de biblioteca de terceiros ou da internet). **Não é certificação de conformidade com norma.**
Confira com o padrão exigido pelo cliente ou pela concessionária. O texto está no JSON (`aviso`) e aparece na gaveta.

**Itens.** Símbolos (bloco `CADIA_<ID>`, geometria em unidade "1 = tamanho nominal", origem no centro, parede embaixo, `portas` = pontos de
ligação, atributos padrão): tomada baixa/média/alta (TUG) e TUE, interruptor simples/duplo/triplo/paralelo (S3)/intermediário (S4), ponto de luz
no teto, arandela, luminária fluorescente e LED linear, quadro de distribuição, quadro de medição, caixa de passagem (parede e piso), eletroduto
que sobe/desce/passa, campainha e botão, telefone, dados, TV, sensor de presença, motor, aterramento. Percursos: eletroduto na laje/teto
(contínua), na parede (traço-ponto), no piso (tracejada); eletrocalha (50-300 mm, tampa reta), perfilado (50-150), leito (50-300, eixo
tracejado) e fiação (anotação `#2,5`). Cada item: `id`, `tipo` (categoria do catálogo), `nome`, `descricao` de uma linha, `tamanho_mm`
(símbolo) ou `largura_mm`/`variantes_mm` (percurso, medidas reais), camada sugerida (`ELE-...`) e cor ACI.

**Escala.** Tamanho no desenho = `tamanho_mm` x **fator** (unidades do desenho por mm de papel). Fator, em ordem: ajuste do usuário no projeto
(`fator_programa` no `modelos.json`; `PUT .../modelos/programa/fator`), mediana (tamanho do bloco do modelo do projeto do mesmo tipo / tamanho
nominal do item do programa), texto típico do desenho / 2,5 mm. Larguras de percurso (mm reais) são convertidas pela unidade do desenho
(`$INSUNITS`; sem unidade, chuta pelo tamanho da planta e avisa). Padrões de linha (`CADIA_TRACEJADA`, `CADIA_TRACO_PONTO`) são escalados
pelo mesmo fator. Camada: a do modelo do projeto do mesmo tipo (ativo ou o primeiro), senão a sugerida.

**Integração.** `GET .../modelos` lista também os do programa (`origem_modelo="programa"`, id `prog:<item>`, `miniatura`, `no_desenho`) e
`fator_programa {estimado, fonte, ajustado, usado}`; nada disso vai ao `modelos.json` (só `ativos` e `fator_programa`). `PUT .../modelos/ativos`
aceita `prog:...`. `inserir_modelo`, `desenhar_percurso` e `gerar_legenda` aceitam modelo do programa (nome, id ou tipo com ativo). Tipo sem
ativo e sem modelo do projeto não escolhe sozinho: a mensagem lista os do programa. `GET /api/biblioteca` e
`GET /api/biblioteca/{item}/miniatura.svg` independem de projeto.

**Como bloco/linetype entram na proposta.** Nova operação `importar_biblioteca` (`OpImportarBiblioteca` em `modelos.py`): `{itens, fator,
camadas{nome: cor}, notas}`. Idempotente; cria o bloco `CADIA_...`, os tipos de linha e as camadas que faltam; pode vir junto de operações normais
(diferente de `OpScript`, que precisa ser única). Prévia e aceite: `propostas.simular` roda essa proposta num desenho privado relido do arquivo
(o do cache é compartilhado), como o aceite já fazia; a prévia lista na `tabelas` o que será criado. Só entra se algo falta (bloco criado uma
vez; a 2a proposta não repete) e o rascunho não repete a importação.

**Trocar pelo modelo do programa.** `POST .../modelos/{mid}/trocar` `{programa, camada: manter|sugerida, handles?, area?}` e ferramenta
`trocar_modelo`: sempre PROPOSTA com prévia. Símbolo: cada INSERT antigo é removido e um novo criado (handles novos), com o centro da caixa da
geometria no mesmo ponto, mesma rotação, escala que dá o mesmo tamanho (pela caixa), camada mantida ou sugerida, atributos por TAG (equivalências
CIRC/CIRCUITO/CKT, POT/POTENCIA/CARGA, ALT/ALTURA, COMANDO/CMD, NOME/QUADRO/ID; valor ajustado ao formato). Atributos sem correspondência (com
valor) e os do símbolo novo que ficam vazios vão no aviso da proposta, nunca se perdem em silêncio. Percurso: só simples (uma linha): muda tipo
de linha, cor e, se pedido, camada. Eletrocalha/perfilado/leito: recusa (400) com mensagem. Limites de 5 000 criadas / 20 000 tocadas valem.

## Falta ligar (outros módulos)
Ver o relatório do agente: ficha do projeto, cola do plano (`cad.inserir`/`cad.percurso`) e prompt.
