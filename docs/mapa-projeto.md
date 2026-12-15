# Mapa do projeto

O índice semântico (`indice.md`) conhece a GEOMETRIA do desenho: onde estão as coisas. Ele não sabe o SIGNIFICADO: que aquele retângulo é o "galpão de manutenção", que aquela fileira é "as vagas", que aquela linha cinza é "a divisa da calçada". O mapa do projeto guarda esse significado, em pouco texto e de forma estável, para a IA entender pedidos como "afaste essa caixa dos locais de estacionamento, para o lado entre o galpão e as vagas, sem sobrepor a linha cinza".

| | Índice (geometria) | Mapa (significado) |
|---|---|---|
| O que guarda | folhas, grupos, símbolos, referências por camada | zonas (nome, tipo, contorno), referências nomeadas, convenções |
| Como nasce | calculado por código a cada versão | passo determinístico + leitura com IA e imagens, UMA vez por projeto |
| Quem edita | ninguém (é derivado) | o usuário (zonas, nomes, convenções) |
| Quando muda | a cada versão | só quando o sentido muda (ex.: renomear um ambiente) |
| Arquivo | `versoes/.NNNN.indice-semantico.json` | `mapa.json` (por projeto, independente de versão) |

## O que o mapa guarda e o que NÃO guarda

Guarda:

- **Zonas** (`Z1`, `Z2`…, ids estáveis, nunca reaproveitados): nome, tipo (`ambiente`, `área externa`, `estacionamento`, `circulação`, `edificação`, `folha/vista`, `tabela/legenda/carimbo`, `outro`), contorno (caixa `[x0, y0, x1, y1]` e, opcionalmente, polígono, em coordenadas do desenho), descrição de uma linha, `origem` (`deterministica` | `ia` | `usuario`), `confirmada`, `confianca`, `aproximada` (contorno estimado, não é um recinto fechado) e `verificar` (o conteúdo mudou numa versão nova).
- **Referências nomeadas** (`R1`…): o nome como o usuário fala ("muro da divisa", "linha cinza da calçada") e um critério resolvível por código: camada(s) e/ou cor efetiva (ByLayer resolvido) e/ou tipo de linha, opcionalmente dentro de uma caixa. A IA nomeia; quem decide o que casa é o código.
- **Convenções** (`C1`…): frases curtas ("cor cinza: ARQ-PAREDE", "vermelho = removido").
- Metadados: versão de origem, versão revalidada, estado da leitura, uso (idas, tokens, segundos, imagens).

NÃO guarda: lista de entidades, handles, posições de elementos (isso é o índice, recalculado a cada versão e consultável sempre). Duplicar posições faria o mapa envelhecer a cada edição.

## Como é gerado

1. **Passo determinístico** (sem IA, sempre roda, ~0,4 s em 20 mil entidades, nunca derruba a importação):
   - Rótulos de ambiente/área (TEXT/MTEXT com cara de nome: palavras como SALA, GALPÃO, VAGAS, PÁTIO, RUA, CALÇADA…, tolerando erro de digitação, ou maiúsculas e maior que o texto típico) viram zonas. O contorno vem do recinto que cerca o rótulo (raios nos quatro sentidos contra as paredes; 7 raios por lado, vãos de porta não enganam); sem parede em algum lado, a caixa é estimada pela vizinhança dos rótulos e marcada `aproximada`. Rótulos de objeto ("muro", "canaleta", "portão", "caixa"…) não viram zona. Dois textos empilhados ("GALPÃO" / "MANUTENÇÃO") viram um rótulo. Rótulos repetidos (VAGA 1…20) viram uma zona.
   - Folhas e grupos rotulados do índice (tabela, legenda, carimbo) viram zonas.
   - Fileiras de quatro ou mais retângulos iguais e próximos viram candidatas (possíveis vagas); quando há um rótulo (VAGAS) junto delas, a zona do rótulo passa a ter o contorno da fileira.
   - Referências: as do índice (muro, parede, guia, eixo…) e as linhas longas por (camada, cor efetiva, tipo de linha), com nome "linha cinza (CAMADA)".
   - Convenções: cores dominantes e as camadas (com o papel do índice) que as usam; presença de legenda.
2. **Leitura com IA e imagens** (uma vez por projeto, em segundo plano):
   - Planejamento dos ladrilhos: visão geral + até 10 regiões (`CAD_IA_MAPA_MAX_LADRILHOS`, padrão 11 no total), escolhidas onde há significado a conferir (zonas candidatas, folhas, grupos de desenho; depois as células mais densas), não uma grade cega. A janela de cada região é dimensionada para o texto dos rótulos ter ~5 px de altura em 1024 px (`CAD_IA_MAPA_PX_TEXTO`, `CAD_IA_MAPA_LARGURA`); os nomes também vão em texto no prompt. Um desenho pequeno cabe numa imagem só.
   - Cada ladrilho é renderizado (`render/`), recebe uma régua azul com coordenadas do desenho e os contornos laranja dos candidatos com seus ids, e vai ao modelo com a lista compacta dos candidatos daquela região. O modelo devolve um JSON estrito: confirmar/renomear/descartar candidatas, zonas novas (com caixa em coordenadas do desenho), referências (por id ou por cor/camadas + caixa) e convenções.
   - Validação (pydantic): resposta inválida gera UMA nova tentativa; depois o ladrilho é ignorado e o determinístico permanece. Tudo que volta é saneado (tamanho, marcação, frases com cara de ordem ao modelo), as caixas são conferidas contra o ladrilho e as referências novas só valem se o código achar entidades para elas.
   - Regras que protegem o resultado: a IA só renomeia uma zona vinda de rótulo quando ACRESCENTA ao nome do desenho (Galpão -> Galpão manutenção); zona nova do tipo `outro` ou maior que 12% da área povoada é descartada; renomear uma referência vira apelido (a referência continua "linha cinza (CAMADA)", que é como o usuário fala); descrições da IA só entram em zonas novas ou renomeadas.
   - Fusão entre ladrilhos: a mesma zona vista em dois ladrilhos (mesmo nome, caixas que se tocam) vira uma, com a união das caixas.
   - Segurança: o texto do desenho é DADO não confiável (prompt injection). O prompt de sistema manda ignorar ordens vindas do desenho, o texto vai saneado e dentro de um bloco `<dados_do_desenho>`, e o que volta passa pelo saneamento acima.
   - Provedor: na leitura pedida pelo usuário, o da chamada, senão `CAD_IA_PROVEDOR_MAPA`, senão o do plano (`CAD_IA_PROVEDOR_PLANO`), senão `local`, senão `claude-rapido`; usa o primeiro disponível que saiba gerar sem ferramentas. Na leitura automática da importação, SÓ o `local`. Nunca o Opus, a menos que seja pedido explicitamente. Sem provedor: o mapa fica só determinístico, com o estado `so_deterministico` e o motivo.
3. **Disparo**:
   - **Automático (importação)**: depois do índice, em segundo plano (`CAD_IA_MAPA_AUTO=0` desliga). Só usa o provedor `local` (gratuito): se ele estiver fora, o mapa fica só determinístico (estado `so_deterministico`, com o motivo). A importação NUNCA gasta a assinatura do Claude.
   - **Pedido pelo usuário** (botão "Ler o projeto" / `POST .../mapa/gerar`): respeita o provedor passado na chamada (`{"provedor": "claude-rapido"}`), senão `CAD_IA_PROVEDOR_MAPA`, o do plano, `local`, `claude-rapido`. Só aí o Claude pode ser usado.
   - Uma geração por projeto de cada vez (409 se já há uma), cancelável, e sobrevive a erro (o estado vira `falhou` com o motivo; um `gerando` órfão, de um servidor que caiu, vira `falhou` na próxima consulta).
4. **Projetos anteriores ao mapa**: o primeiro pedido de IA do projeto (contexto do plano/agente) e a primeira abertura da gaveta (`GET .../mapa`) rodam o passo determinístico (rápido, sem IA, teto de 8-10 s; em falha ou estouro seguem sem mapa). Respeita `CAD_IA_MAPA_AUTO=0`.

### Versões novas

O mapa NÃO é regenerado com IA a cada versão. Ao consultar (`GET .../mapa`), ele é revalidado por código na versão atual: zona cujo rótulo sumiu ou mudou, ou cuja caixa ficou sem nenhuma entidade, ganha `verificar`; referência sem entidades também; contornos e nomes permanecem. O usuário decide (confirmar limpa o `verificar`).

### Edições do usuário

Editar nome, tipo, descrição ou contorno de uma zona (ou criar uma a partir de uma marcação) a torna `origem: usuario` e `confirmada`. Regenerar só substitui itens de origem `ia`/`deterministica` NÃO confirmados; os do usuário e os confirmados nunca são sobrescritos. Excluir uma sugestão a registra como descartada: a regeneração não a sugere de novo. `so_deterministico` na regeneração preserva também as zonas da IA ainda não confirmadas.

## Custos medidos

Medidos nesta máquina, em 14/12/2026, modelo local `qwen4-35b` (gratuito) e Claude Haiku (`claude-rapido`). "Idas" inclui as novas tentativas.

| Desenho | Entidades | Provedor | Ladrilhos | Idas | Tokens (entrada / saída) | Imagens | Tempo da leitura |
|---|---|---|---|---|---|---|---|
| planta sintética (`planta-eletrica.dxf`) | 259 | local | 1 | 1 | 2 069 / 1 128 | 1 | 9,6 s |
| planta sintética | 259 | Haiku | 1 | 1 | 2 / 3 086 (entrada quase toda em cache) | 1 | 15,8 s |
| desenho real de cliente (implantação + elétrica) | ~20,7 mil | local, 1ª leitura | 11 | 14 | 37 809 / 14 966 | 11 | 324 s |
| desenho real | ~20,7 mil | local, 2ª leitura | 11 | 14 | 39 810 / 17 453 | 11 | 401 s |
| desenho real | ~20,7 mil | Haiku (`claude-rapido`) | 11 | 11 | 22 / 47 785 | 11 | 240 s |

O passo determinístico levou de 0,4 a 1,5 s no desenho de ~20 mil entidades (a importação com o índice, que já existia, leva 15 a 27 s). No local, 1 a 2 dos 11 ladrilhos do desenho real tiveram a resposta inválida duas vezes e foram ignorados (o determinístico permaneceu); o Haiku respondeu JSON válido em todos. Custo do Haiku: não medido em dólares (centavos; a saída alta, 47 mil tokens, inclui o raciocínio do modelo).

## Qualidade (avaliação visual)

Conferida olhando os ladrilhos renderizados com as zonas sobrepostas, numa região de um desenho real de cliente em que um pedido falhou (um galpão, um estacionamento e uma linha cinza):

- **Acertou (determinístico)**: o galpão virou uma zona `edificação` com contorno de recinto fechado, no lugar certo; o estacionamento, a portaria, a guarita e o pátio de manobra ganharam nome certo a partir dos rótulos (o estacionamento, inclusive, escrito com erro de digitação no desenho); rótulos de objeto (muro, canaleta, portão) ficaram de fora das zonas. Entre as referências estão a linha cinza da camada viária e o muro.
- **Errou ou é fraco**: a maioria dos rótulos fica sem recinto fechado (70 de 74 zonas com contorno `aproximado`): o nome está certo, mas o contorno é uma caixa estimada, às vezes maior, às vezes menor que a área real (o rótulo do estacionamento cobre só a vizinhança do texto, não o pátio todo). Rótulos que são nome de rua entram como "ambiente".
- **IA local (qwen4-35b)**: completou nomes truncados, classificou tipos e acrescentou convenções, mas NÃO melhorou contornos de forma confiável e inventou zonas com caixa errada (um estacionamento novo desenhado em outro ponto da planta, uma edificação de centenas de metros, uma zona fora de lugar). Por isso: uma zona nova com o nome de um candidato (mesmo com erro de digitação) usa a posição do rótulo, não a do modelo; zonas novas do tipo `outro` ou maiores que 12% da área povoada são descartadas; e tudo o que a IA traz entra como "sugerida".
- **Haiku**: JSON válido em todos os ladrilhos, bem mais conservador (13 zonas novas, 4 renomeações). Foi o único a podar ruído (textos de nota e de peça que não são área), mas também descartou 28 candidatas, algumas legítimas. Os contornos que propôs também são largos. Trouxe muitas convenções (várias redundantes) e apelidos úteis para as referências ("linha cinza do viário", "linha cinza da estrutura").
- **Pedido real**: com a caixa marcada nesse pedido, `recorte` disse em que área ela estava (zona de contorno aproximado, dentro de uma zona maior da IA), listou como vizinhas zonas de contorno também aproximado (o estacionamento ao norte, a poucos metros) e citou as referências que a tocam (linha cinza geral, vigas); o galpão NÃO apareceu entre as vizinhas, porque zonas mais próximas e frouxas o ofuscaram na direção leste. O mapa captura o galpão, o estacionamento e a linha cinza (`resolver("galpão manutenção")`, `resolver("estacionamento")` e `resolver("linha cinza")` os acham), mas a qualidade das caixas limita o "entre o galpão e as vagas".
- **Conclusão**: o ganho real vem do passo determinístico (nomes, tipos, referências por cor e camada) mais a confirmação do usuário. A leitura com IA acrescenta nomes completos, convenções e apelidos de referência, mas as caixas que ela desenha pela régua não são confiáveis nem no modelo local nem no Haiku: use "Nova zona a partir da marcação" para os contornos que importam. O modelo local, gratuito, deu conta do JSON e dos nomes com qualidade aceitável; o Haiku não é necessário para essa parte.

## Como editar (interface)

A gaveta **Mapa** (ao lado de Modelos) mostra o estado da leitura (gerando com "3 de 9 regiões", pronta, só determinística, falhou + "Tentar de novo", cancelada), as zonas por tipo com os selos "sugerida" / "confirmada" / "verificar" / "contorno aproximado", e por zona: **Mostrar na planta** (zoom + contorno destacado), **Editar** (nome, tipo, descrição), **Confirmar** e **Excluir**. **Nova zona a partir da marcação** usa o último retângulo/círculo/nuvem desenhado na planta e pede o nome. Referências e convenções são editáveis e podem ser criadas (convenção). **Ler o projeto de novo** pede confirmação (consome IA; não apaga o que você confirmou). **Mostrar zonas na planta** desenha todos os contornos e nomes, translúcidos, por cima da planta; **Ocultar contornos** limpa.

## API HTTP

Ver `notas-de-integracao.md`. Resumo: `GET /api/projetos/{id}/mapa`, `POST .../mapa/gerar` (`{so_deterministico?, provedor?}`), `POST .../mapa/cancelar`, `GET .../mapa/recorte?x0&y0&x1&y1[&raio&limite]` (o que a IA receberia), CRUD de `.../mapa/zonas`, `.../mapa/referencias` e `.../mapa/convencoes`.

## API para o contexto da IA

Módulo `cad_ia.mapa_projeto` (funções puras, sem rede, nunca levantam no recorte):

```python
from cad_ia.mapa_projeto import carregar_mapa, recorte, resolver, handles_de, caixa_de

mapa = carregar_mapa(projeto_id)            # MapaProjeto | None
recorte(mapa, indice, doc, alvo, *, raio=None, limite_caracteres=600) -> str
resolver(mapa, nome) -> Zona | ReferenciaNomeada | None
handles_de(doc, item) -> list[str]          # entidades da zona (as que tocam a caixa) ou da referência (critério)
caixa_de(item) -> list[float] | None
```

- `alvo`: caixa `[x0, y0, x1, y1]`, ponto `[x, y]` ou a lista de marcações (`Marcacao` ou dict com `pontos`). `indice` pode ser `None`; `doc` pode ser `None` (então as distâncias às referências usam a caixa delas, não a geometria).
- `recorte` devolve até `limite_caracteres` em poucas linhas, em ordem de prioridade (as últimas caem primeiro): em que zona o alvo está (ou entre quais duas, por lados opostos); zonas vizinhas por direção com distância; referências nomeadas próximas com direção e distância reais (geometria das linhas); convenções relevantes. Devolve `""` quando não há mapa ou nada ajuda.
- `resolver` é tolerante a acento, caixa e plural ("galpao manutencao", "as vagas", "linha cinza"), aceita o id (`Z3`), o nome original do rótulo e os apelidos.

Ligação feita (ver `ia.md`, "Mapa do projeto no contexto"):

- `ia/contexto.py`: a seção "Entorno da marcação" junta a geometria local (código) com o `recorte` do mapa e com a posição das zonas/referências que o pedido cita pelo nome (`citadas`, `onde_fica`), teto de 900 caracteres.
- `script/api_cad.py`: `cad.zona(nome)` e `cad.ref(nome)` resolvem pelo mapa (`resolver`, `handles_de`, `caixa_de`) e devolvem um conjunto com `.caixa`; servem em `de=`/`livre_de=` de `cad.afastar` e `cad.aproximar`. `cad.ref` tenta o índice primeiro.

## Limites conhecidos

- Zonas de rótulo sem parede em volta têm contorno estimado (`aproximada`): servem para "em que área está", não para medidas finas. A IA pode corrigir o contorno só de zonas aproximadas; um modelo local pequeno raramente o faz bem.
- O modelo local inventa zonas plausíveis na imagem (sem rótulo no desenho); elas entram como "sugerida" e o usuário confirma ou exclui. O saneamento barra as óbvias (tipo `outro`, zonas gigantes), não todas.
- A IA nomeia referências por cor/camada, e uma camada genérica (por exemplo, todas as linhas cinza gerais) vira uma referência enorme; as referências por camada específica são mais úteis.
- O desenho é lido em ladrilhos de no máximo 11 imagens: regiões sem rótulos nem folhas podem não ser visitadas.
- Plantas em paper space (pranchas) não entram: o mapa descreve o model space.
