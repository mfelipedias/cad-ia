# Índice semântico do desenho

Módulo `backend/src/cad_ia/documento/indice.py`. Calculado sem IA a partir de um `Documento`
(model space apenas), serve para a IA falar de objetos (`G12`, `F2`, `muro`) em vez de centenas de
handles, e gera a **ficha do projeto** (~1 000 caracteres) que substitui a lista de entidades do
contexto inicial. Está ligado à importação, ao aceite de proposta, ao contexto da IA, às ferramentas
(`selecao="G12"`), ao MCP e a uma rota web (Fase 3 do `docs/plano-eficiencia.md`); ver "Integração" abaixo.

## API pública

```python
from cad_ia.documento import indice as I

ind = I.calcular(doc, catalogo=None, ajustes=None, com_eletrica=True) -> I.Indice
I.salvar(ind, caminho) -> None            # JSON compacto, atômico (tmp + rename)
I.carregar(caminho) -> I.Indice | None    # None se ausente, corrompido ou outra VERSAO_FORMATO
I.ficha(ind) -> str                       # <= 1 200 car. típico, <= 2 000 no pior caso ("+N")
I.cobertura(ind, area, incluir_simbolos=False, incluir_folhas=True) -> list[I.Cobertura]
I.descrever(ind, "G12") -> str            # uma linha; aceita F*, G*, nome de referência
I.handles_de(ind, "G12" | "F2" | "muro") -> list[str]   # KeyError se não existe
```

`area` de `cobertura`: `Caixa`, `[x0,y0,x1,y1]` ou lista de pontos (polígono). Cada `Cobertura` traz
`id, tipo, rotulo, cobertura ("inteiro"|"parcial"), fracao, n`. Inteiros vêm primeiro. A decisão é
pela **caixa** do grupo (não pelas entidades): serve para "o que a marcação pegou"; para o
modo janela/cruzando exato por entidade, continue usando `documento/selecao.py`.

`Indice` (pydantic): `versao_formato, projeto_id, versao_desenho, unidades, unidade_efetiva, fator_m,
extensao, total_entidades, altura_texto, folhas[], grupos[], soltas, referencias[], eletrica,
camadas[], blocos[], avisos[], tempo_s`. Subir `VERSAO_FORMATO` quando o formato **ou uma
heurística** mudar, para invalidar caches. Os ids são estáveis: mesma entrada, mesmos ids (ordenação
por tamanho e posição; `tempo_s` é o único campo que varia).

## O que é calculado

**Folhas (`F1`…)**: moldura retangular (LWPOLYLINE fechada de 4 vértices ortogonais, ou 4 LINEs que
fecham um retângulo) com >= 30 entidades dentro (pelo centro da caixa) e lado >= 3 % da extensão.
Molduras quase iguais (borda dupla) viram uma só (as duas ficam em `handles_moldura`). Retângulos
cujo conteúdo é quase só texto e traços ortogonais (tabelas) não são folha. `pai` = menor folha que
contém. Rótulo: texto com palavra-chave (planta, corte, detalhe, implantação, quadro…) de maior
altura; sem palavra-chave, só se houver até 3 textos. `handles` = tudo que está dentro, inclusive
subfolhas.

**Grupos (`G1`…)**, dois níveis, com ids contínuos (primeiro os de desenho, depois os símbolos):
- *Clusters*: união de entidades cujas caixas ficam a menos de `max(0,75 x altura típica de texto,
  0,08 % da extensão)`, sem atravessar a fronteira de uma folha. Entidades com lado > 30 % da
  extensão não ligam ninguém. Uma segunda passada junta clusters "tabulares" (só texto e traços
  ortogonais) a menos de 4 alturas de texto, para a tabela não virar uma coluna por grupo.
  Tipos: `tabela` (>= 4 textos e >= 4 traços ortogonais, >= 85 % do cluster), `texto` (só texto),
  `carimbo`/`legenda` (camada ou bloco dominante com esse nome, até 300 entidades), `desenho`
  (o resto). Entidade isolada que não é INSERT não forma grupo (`soltas`).
- *Símbolos* (`tipo="simbolo"`, campo `bloco`, `pai` = cluster que o contém): cada INSERT mais os
  textos curtos (<= 24 caracteres, uma linha) até 2 alturas de texto da sua caixa; cada texto vai
  para o INSERT mais próximo. Rótulo: bloco + atributos/textos. Limite de 6 000 INSERTs.
Cada grupo tem `caixa, n, por_tipo, por_camada (5 maiores), folha, handles`. Rótulo de cluster:
título com palavra-chave dentro ou logo ao redor (até ~4 alturas de texto), senão "blocos X" ou
"camadas A, B".

**Referências lineares**: camadas por nome (sem acento) viram `muro` (muro, fechamento, cerca,
alambrado, gradil, wall-fnce), `canaleta` (canaleta, calha, valeta, sarjeta), `guia` (guia, meio-fio,
curb), `eixo` (eixo, axis, centerline), `parede` (parede, alvenaria, wall, par-). Camadas que
também citam eletroduto/fiação/tomada/iluminação ficam de fora. Cada uma: `handles, camadas, caixa,
comprimento` (unidades do desenho), `comprimento_m`.

**Elétrica**: reaproveita `eletrica.pontos.analisar` e `eletrica.quadro.montar_circuitos` (catálogo e
ajustes do projeto). `quadros` (nome, handle, grupo-símbolo, nº de circuitos); `circuitos` (pontos
com carga, outros, `identificacao` = `atributo:TAG` ou `texto`, handles dos textos usados);
`padrao_circuito` ("atributo CIRCUITO (36 de 36 pontos)"); `eletrodutos` (por trecho: camada,
comprimento, e para cada ponta os handles de símbolos cuja caixa fica a <= 10 cm — convertido pela
unidade efetiva — da ponta; polilinhas fechadas não têm pontas).

**Papéis**: camada por nome (tabela `PAPEL_CAMADA`, ex.: PDF importado vira "lixo de PDF importado
(traços soltos)", `PDF_*Alvenaria` vira "parede (PDF importado)") e, sem nome reconhecível, pelo
conteúdo (>= 50 % cotas, hachuras, texto, símbolos); bloco pela categoria do catálogo elétrico ou
por nome (`PAPEL_BLOCO`), com as TAGs dos atributos.

**Ficha**: unidades/extensão/nº de entidades, folhas, camadas e blocos principais (com papel,
contagem, TAGs), elétrica (quadros, nº de circuitos, padrão), referências, grupos maiores. Os limites
de itens encolhem até caber em 1 200 caracteres; "+N" indica o que foi cortado.

## Medido (este repositório, uma CPU)

| desenho | entidades | tempo | folhas | grupos (não símbolo + símbolos) | ficha |
|---|---|---|---|---|---|
| `planta-eletrica.dxf` | 259 | 0,07 s | 0 | 4 + 48 | 1 004 car. |
| `planta-grande.dxf` | 20 171 | ~3,1 s | 0 | 133 + 5 681 | 1 052 car. |
| projeto elétrico real A (v2) | 20 696 | ~3,0 s | 0 | 37 + 789 | 976 car. |
| DWG real B de arquitetura, importado de PDF (v1) | 22 393 | ~3,9 s | 8 | 18 + 206 | 959 car. |

(O tempo do índice exclui abrir o DXF. JSON: 16 KB, 1,7 MB, 365 KB e 532 KB.)

## Limites conhecidos

- Grupos de desenho dependem da distância entre entidades: uma mini planta cujas partes ficam
  separadas por mais que o `gap` vira vários grupos (no DWG real B a "mini planta de
  implantação" de 466 entidades saiu como 4 grupos, 340 + 112 + 9 + 4 = 465, todos cobertos por
  `cobertura` com a marcação do usuário). Por outro lado, tudo que se toca vira um grupo só (uma
  planta inteira é um grupo).
- Duas plantas coladas (menos que o `gap`) viram um grupo.
- Rótulos são heurísticos: o título da folha pode ser o de outra vista, rótulos de grupo sem
  palavra-chave caem em "camadas A, B". Grupos repetidos (apartamentos iguais) têm o mesmo rótulo;
  `descrever` inclui o centro para distinguir.
- Folha só é detectada se a moldura for retângulo ortogonal; molduras de INSERT, rotacionadas ou
  com arcos não entram. Folhas do paper space (layouts) não são indexadas.
- A unidade vem de `eletrica.unidades.resolver_unidades`: se o `$INSUNITS` estiver errado,
  `comprimento_m` fica errado (a ficha avisa "unidade declarada duvidosa" e mostra o comprimento
  na unidade do desenho).
- A cobertura é por caixa de grupo, não por entidade.
- Papéis de camada por nome: camadas sem convenção ("ELE-02", "TXT") caem em "elétrica (genérica)" ou
  "desenho (sem papel claro)".

## Integração

**Onde fica e quando é calculado** (`documento/indice_servico.py`):
- Arquivo `versoes/.NNNN.indice-semantico.json`, oculto como `.NNNN.modelo.dxf` e as pranchas em cache.
  Versões são só as de `versoes/indice.json` (arquivos `NNNN.dxf`), então o arquivo não é versão, e a
  exportação lê só o DXF. `apagar_projeto` leva a pasta junto e limpa o cache em memória.
- `indice_de(doc)`: memória (6 versões) → disco (`carregar`) → calcula e grava. Se `carregar` devolve
  `None` (projeto antigo, arquivo corrompido, outra `VERSAO_FORMATO`) recalcula. O cache é conferido pelo
  nº de entidades do documento. Nunca levanta: falha = aviso no log, `None`, e não tenta de novo naquele
  processo; o contexto cai no formato antigo e `selecao="G12"` dá erro claro.
- `agendar(doc)` roda `indice_de` numa thread (daemon): chamado ao fim de `importar_projeto` e depois de
  gravar a versão de um aceite. A resposta HTTP não espera; quem pedir o índice antes (primeiro pedido de
  IA, `/indice`) espera a mesma conta (uma trava por versão). `CAD_IA_INDICE_SEGUNDO_PLANO=0` calcula na
  hora (os testes usam). Restaurar versão não agenda: calcula no primeiro uso.
- `Documento` ganhou os acessores `handles_msp`, `caixas_msp`, `ordem_msp` e `entidades_msp` (somente
  leitura); o `indice.py` não lê mais atributos privados.

**Ids como conjuntos**: `cad._conjunto` aceita `S*` (da sessão) e, se não for S, `G12`, `F2` ou o nome de
uma referência (`muro`, `parede`...) via `handles_de`. Vale em todo `selecao` (edição, `combinar_selecao`,
geometria `referencia`/`de`/`ate`, `executar_script`/`consultar_com_script`). Id que parece do índice e
não existe: "G99 não existe no índice; há folhas F1...; grupos G1 «...» (G1..G137); referências muro...".
Em `resolver_conjunto` (geometria) `F2`/`G12` valem como id do índice mesmo que também sejam handles
hexadecimais; ao agrupar objetos, símbolo + textos vêm dos grupos `simbolo` do índice (reserva: local).

**Ferramentas** (grupo `cad`): `objetos_na_area(marcacao|x0..y1, simbolos)` (no `NUCLEO`: +437
caracteres) e `descrever_objeto(id)` (sob demanda), até 15 linhas, uma por objeto.

**Contexto da IA**: `ficha(ind)` no lugar de camadas + blocos + lista de entidades; cada marcação ganha
"cobre inteiros G31 «...» 340, ...; corta F2 ..." (`cobertura` pela geometria da marcação); até 12
entidades a lista compacta vem junto; sem marcação, a região visível em até 10 linhas de folhas/grupos.
Sem índice, o contexto é o antigo. Detalhes e medições em `docs/ia.md`.

**MCP**: `abrir_projeto` devolve `ficha`. **Web**: `GET /api/projetos/{id}/indice?versao=N` devolve
`{disponivel, versao, total_entidades, unidade, folhas[{id,rotulo,caixa,n,pai}], grupos[{id,tipo,rotulo,caixa,n,folha}]
(sem símbolos, até 500), grupos_total, simbolos, referencias[{nome,camadas,caixa,n,comprimento_m}]}`; calcula na
hora se faltar; `disponivel:false` se o cálculo falhar.

## Pendências

- Estrutura elétrica (quadros, circuitos, eletrodutos) já está no índice, mas nenhuma ferramenta a consulta
  ainda (só entra na ficha).
- Interface web ainda não usa a rota `/indice`.
