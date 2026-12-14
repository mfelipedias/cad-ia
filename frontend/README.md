# CAD-IA: interface web

Vite + TypeScript + Preact. A planta é desenhada pelo `dxf-viewer` (WebGL, three.js). As marcações
e a prévia das propostas ficam num canvas 2D por cima, redesenhado no mesmo quadro da câmera.

## Rodar

```bash
cd frontend
npm install

npm run dev        # http://127.0.0.1:18311, /api vai para BACKEND_URL (padrão http://127.0.0.1:18300)
BACKEND_URL=http://127.0.0.1:18310 npm run dev   # aponta para outro backend

npm run dev:mock   # API simulada em memória (mock/api-mock.ts), sem backend
npm run build      # tsc + build de produção em dist/ (o backend serve dist em / e /assets)
```

O modo mock serve a planta de exemplo `mock/planta-exemplo.dxf` (gerada por
`cd backend && uv run python ../frontend/mock/gerar_amostra.py`, que também grava a lista de
entidades em `mock/planta-exemplo.json`) e, se existirem, as amostras de `amostras/sintetica/`.
O estado do mock some ao reiniciar o Vite. No pedido à IA simulada: "circuito N" muda o atributo
CIRCUITO das tomadas marcadas, seta e caneta viram eletroduto novo, "remove" apaga, "adiciona"
cria tomada + texto, e a palavra "erro" simula falha do provedor.

## Capturas de tela (opcional)

Com `npm run dev:mock` rodando e um `playwright-core` já instalado na máquina (não baixa navegador):

```bash
PLAYWRIGHT_CORE=/caminho/node_modules/playwright-core node scripts/capturas.mjs
```

Gera `capturas/` (fora do git) em 390×844 (celular) e 1340×800 (tablet): projetos, planta,
marcações, andamento da IA, prévia, aceite, tema escuro com a gaveta de camadas.

## Entrada

| dispositivo | ação |
|---|---|
| caneta (S Pen, `pointerType "pen"`) | desenha com a ferramenta ativa; botão lateral ou ferramenta mão move |
| dedo | um dedo move, dois dedos dão zoom (pinça) e movem juntos |
| dedo com "dedo desenha" ligado | um dedo desenha, dois dedos movem/zoom (padrão no celular, que não tem caneta) |
| mouse | botão esquerdo desenha, botão do meio move, rodinha dá zoom no cursor |
| teclado | H R C A L N T E escolhem a ferramenta, Ctrl+Z desfaz, + − 0 para zoom |

Rejeição de palma: com a caneta encostada ou usada há menos de 0,7 s, toques são ignorados.
Ao primeiro uso da caneta, "dedo desenha" desliga sozinho.

As marcações guardam coordenadas do desenho (model space). A conversão é feita aqui com a vista
(centro, px por unidade) mais o `origin` que o dxf-viewer subtrai das coordenadas; os controles
próprios do dxf-viewer ficam desligados. As marcações do projeto ficam salvas no navegador
(localStorage) até serem limpas ou até a proposta que as usou ser aceita.

Cada pedido à IA leva só as marcações **ativas** (desenhadas depois do pedido anterior); num
"Pedir ajuste" vão junto as do pedido original. As enviadas ficam esmaecidas na planta, ligadas à
mensagem do chat (tocar no balão realça e dá zoom nelas), e somem quando a proposta daquele pedido é
aceita, rejeitada ou substituída, ou no "limpar antigas" do composer (localStorage
`cad-ia:marcacoes-antigas:<projeto>`). O rodapé de cada resposta mostra o consumo (`uso` do evento
`fim` ou de `GET /pedidos/{id}`): "59,7 mil tokens · 3 chamadas · US$ 0,07 (equiv.)".

## Ações diretas (sem IA)

Ao terminar uma marcação de área (retângulo, círculo, caneta livre, nuvem) ou tocar numa delas,
abre um menu junto dela (no celular, encaixado acima das ferramentas) com a contagem do que está
dentro (`POST /selecao`) e: Selecionar (destaca até 8000 objetos), Apagar, Mover, Copiar,
Camada (lista de `/camadas` com busca) e Perguntar à IA.

- Retângulo arrastado da esquerda para a direita = **janela** (borda azul contínua, só o que está
  inteiro dentro); da direita para a esquerda = **cruzando** (verde tracejado, tudo o que toca).
  O botão Janela/Cruzando no menu troca o modo.
- Mover/Copiar: arraste do ponto base ao destino (o fantasma acompanha) ou digite dx/dy.
- Tudo passa por `POST /acoes`: sem a opção "Aplicar direto, sem prévia" (localStorage, desligada
  por padrão) vira uma proposta com prévia colorida e botão grande Aplicar; com ela, aplica na hora.
- Depois de aplicar, a planta recarrega na mesma câmera e um aviso de 10 s oferece **Desfazer**
  (`POST /versoes/{n-1}/restaurar`, que cria uma revisão nova igual à anterior).

O modo simulado (`npm run dev:mock`) responde `/selecao` e `/acoes` com a prévia, mas não altera o DXF.

## Ferramentas de edição (model space)

O botão de ferramentas (lápis, barra lateral; no celular, gaveta encaixada) abre a paleta em grupos
**Desenhar / Modificar / Anotar / Medir** (+ "Outras" com o que o registro tiver a mais). A paleta é
montada a partir de `GET /ferramentas?grupo=cad`: cada comando de `src/planta/comandos.ts` lista os
nomes aceitos e o "modo de clique" (passos `@p0`, `@h0`, `@pts`, `@hs`); se o núcleo não tem a
ferramenta, o botão aparece desabilitado.

- Fluxo: seleção (a do menu da marcação vira a da ferramenta; senão a barra pede janela/clique) →
  dica do ponto pedido → campos numéricos opcionais → fantasma ao vivo → envio a
  `POST /ferramentas/{nome}` → prévia com Aplicar/Descartar (ou aplica direto) → Desfazer.
- Encaixe: `GET /snap` com debounce e cancelamento da requisição anterior; marcador por tipo
  (fim, meio, centro, quadrante, inserção, interseção). Botões **Orto** e **Snap**, seletor da
  camada atual, **Esc/Cancelar** sempre visível.
- **Medir** é local (sem proposta): balão com distância, ângulo e área ao lado do último ponto.

## Organizar (gaveta)

Camadas (renomear, mesclar várias, propriedades, apagar, limpar as sem uso), Blocos (renomear,
substituir A→B, limpar), Estilos de texto (fonte e altura, padronizar textos) e **Contar** (desenho
todo, seleção ou marcação; por bloco, bloco+atributo, camada, tipo ou cor; formas repetidas via
`contar_semelhantes`; "Copiar CSV"). Tudo vai por `POST /ferramentas/{nome}` e vira proposta com
prévia; `previa.tabelas` (mudanças de tabela) aparece no cartão. A seleção vai como
`selecoes: {"S1": handles}` + `selecao: "S1"`; a marcação como `marcacoes: [m]` + `marcacao: "M1"`.
Mudanças de tabela numa planta grande levam ~35 s na prévia e no aceite: o cartão mostra o tempo.

## Pranchas (aba)

`#/p/<id>/pranchas` (ou o seletor Planta | Pranchas no topo). Lista `GET /layouts`, mostra a imagem
(`imagem.svg` no PC, `imagem.png?largura=4000` no celular, com fallback para o outro formato) com
arrastar, pinça, roda e duplo clique para enquadrar. A área de papel vem do cabeçalho
`X-Caixa-Papel` (senão dos limites do papel) e serve para realçar o texto em edição e para tocar
num texto da imagem. A 1ª renderização de uma prancha grande leva ~1 min: aparece "Gerando a
prancha… N s". O painel (no celular, folha de baixo) traz os atributos do carimbo e os textos do
paper space (`/layouts/{nome}/entidades`), editáveis no lugar: Enter gera a proposta
(`alterar_atributos` / `alterar_texto`), Esc desfaz; ao aplicar, a imagem da revisão nova entra
sem piscar.

## Modo simulado

`npx vite --mode mock --port 18315` e abra `#/p/a1b2c3d4e5f6`. O registro do mock
(`mock/ferramentas.json`) é uma cópia do registro real (`carregar_ferramentas()`); o mock aplica
de verdade as ferramentas de geometria e de tabela em memória (o Desfazer não reverte tabelas).
Sem PNG de prancha no mock (só SVG).

## Arquivos

- `src/planta/Planta.ts`: visualizador, câmera, entrada (caneta/dedo/mouse), marcações.
- `src/planta/desenho.ts`: desenho das marcações e da prévia (verde, vermelho tracejado, amarelo com o antes em cinza).
- `src/telas/Projetos.tsx`, `src/telas/Editor.tsx`: as duas telas; `src/telas/Pranchas.tsx`: aba Pranchas.
- `src/planta/comandos.ts`, `src/telas/SessaoComando.ts`, `src/componentes/FerramentasCad.tsx`: ferramentas de edição.
- `src/componentes/Organizar.tsx`: gaveta Organizar (camadas, blocos, estilos, contar).
- `src/componentes/Painel.tsx`: conversa, andamento da IA, propostas, seletor de provedor.
- `src/componentes/Gavetas.tsx`: revisões e camadas.
- `src/api.ts`: cliente HTTP e SSE. `src/tipos.ts`: espelho de `backend/src/cad_ia/modelos.py`.
- `mock/`: API simulada e planta de exemplo (só desenvolvimento).
- `src/fontes/NotoSans-Regular.ttf`: fonte dos textos da planta (OFL).
