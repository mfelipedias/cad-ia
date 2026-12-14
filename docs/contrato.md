# Contrato técnico do CAD-IA

Leia `plano.md` primeiro. Este arquivo define o que cada parte entrega e como as partes conversam.
Os modelos Python estão em `backend/src/cad_ia/modelos.py` (fonte da verdade dos formatos JSON).
O registro de ferramentas da IA está em `backend/src/cad_ia/ferramentas_cad/registro.py`.

Precisa mudar o contrato? Registre em `docs/notas-de-integracao.md` (quem, o quê, por quê),
adapte seu código ao contrato atual e siga em frente. Quem integra decide.

## Ambiente

- Repositório: `<repo>` (raiz do projeto, git).
- Backend: `backend/` (uv, Python 3.12, pacote `cad_ia` em `backend/src/cad_ia`).
  Dependências já instaladas: fastapi, uvicorn, ezdxf 1.4, pydantic 2, python-multipart, pillow,
  shapely, sse-starlette, mcp, claude-agent-sdk, openai, httpx, matplotlib, pytest.
  Adicionar dependência: `cd backend && uv add pacote` (avise no relatório).
  Testes: `cd backend && uv run pytest`. Testes usam `CAD_IA_DADOS` num diretório temporário.
- CADCraft CLI 0.21.0: `ferramentas/cadcraft-cli` (headless; subcomandos info, convert, run,
  commands, mcp, roundtrip; `--help` em cada um; man pages em
  `ferramentas/cadcraft/pkg/usr/share/man/man1/`).
- Frontend: `frontend/` (Node 22, Vite + TypeScript). Build em `frontend/dist`, servido pelo
  backend em `/`.
- Portas: aplicação 18300 (padrão, `CAD_IA_PORTA`); servidor de desenvolvimento do frontend (vite) 18311.
  Instâncias de teste usam outras portas para não colidir com a principal.
- Sem sudo: tudo roda em espaço de usuário. Evite vários processos pesados ao mesmo tempo.
- Textos da interface, mensagens de erro e documentação em **português do Brasil**.

## Armazenamento (`dados/`)

```
dados/projetos/<projeto_id>/
  projeto.json                 Projeto
  original.<dwg|dxf>           arquivo enviado (somente leitura, nunca reescrito)
  importacao.json              relatório de fidelidade da importação
  versoes/0001.dxf, 0002.dxf…  cada versão completa (0001 = importação)
  versoes/indice.json          [Versao]
  propostas/<proposta_id>.json Proposta
  pedidos/<pedido_id>.json     Pedido
  pedidos/<pedido_id>.eventos.jsonl  eventos do pedido (para reconectar o SSE)
  conversa.jsonl               histórico do chat (pedido do usuário, resposta, proposta)
```
IDs: `uuid4().hex[:12]`. Escrita atômica (grava em tmp e renomeia).

## Formato de `Entidade.geometria` por tipo

Pontos são `[x, y]`. Ângulos em graus.

| tipo | geometria |
|---|---|
| LINE | `inicio`, `fim` |
| LWPOLYLINE, POLYLINE (2D) | `pontos: [[x,y]…]`, `fechada: bool`, `bulges: [..]` (só se algum ≠ 0), `largura` (constante, opcional) |
| CIRCLE | `centro`, `raio` |
| ARC | `centro`, `raio`, `angulo_inicial`, `angulo_final` |
| ELLIPSE | `centro`, `eixo_maior: [dx,dy]`, `razao`, `param_inicial`, `param_final` |
| SPLINE | `pontos_controle`, `pontos_ajuste` (se houver), `fechada` |
| POINT | `ponto` |
| TEXT | `ponto`, `texto`, `altura`, `rotacao`, `estilo`, `alinhamento` (opcional) |
| MTEXT | `ponto`, `texto` (texto puro, sem códigos), `texto_bruto`, `altura`, `largura`, `rotacao`, `estilo` |
| INSERT | `ponto` (+ `Entidade.bloco` com nome, atributos, escala, rotação) |
| HATCH | `padrao`, `solida: bool` (contornos não são serializados; use `caixa`) |
| DIMENSION | `medida`, `texto`, `estilo`, `pontos: {defpoint…}` |
| LEADER, MLEADER, outros | `{}` (só `caixa`) |

`NovaEntidade` usa o mesmo formato. Tipos que a IA pode **criar**: LINE, LWPOLYLINE, CIRCLE, ARC,
TEXT, MTEXT, INSERT (de bloco já definido no desenho), POINT, HATCH e DIMENSION. Para INSERT, os
atributos das ATTDEF são criados automaticamente; `bloco.atributos` sobrescreve os valores.
Só na criação:

| tipo | geometria de criação |
|---|---|
| HATCH | `contornos: [[[x,y]…] \| {pontos, bulges?}]` (o 1º é o externo; os outros viram furos pela regra par-ímpar), `padrao` (SOLID, ANSI31…), `escala`, `angulo` |
| DIMENSION | `tipo_cota: linear\|alinhada\|raio\|diametro`, `estilo` (DIMSTYLE existente); linear/alinhada: `p1`, `p2`, `posicao` (ponto da linha de cota), `angulo` (linear: 0 horizontal, 90 vertical); raio/diametro: `centro`, `raio`, `angulo` (direção); `texto` (padrão `<>` = medida) |

**Pranchas (paper space).** `Entidade.layout` = `null` no model space ou o nome da prancha;
coordenadas dessas entidades são de papel. Handles de qualquer layout podem ser usados em
remover/modificar/transformar; `NovaEntidade.layout` cria na prancha (erro se ela não existir;
"Model" ou `null` = model space). `Previa.caixa` só considera o model space.

**Operações.** `OpModificar.alteracoes`: `camada`, `cor`, `geometria` (parcial), `atributos`,
`texto`, `tipo_linha`, `escala_tipo_linha`, `espessura`. `OpTransformar.espelho = [p1, p2]`:
reflexão pela reta, aplicada depois de escala/rotação e antes de dx/dy; textos (TEXT, MTEXT,
ATTRIB) continuam legíveis como com MIRRTEXT=0 e INSERT espelhado fica com escala X negativa.
`OpScript {codigo, descricao}`: precisa ser a **única** operação da proposta; roda no sandbox
(`cad_ia.script.executar_script`) sobre a versão base na prévia e de novo sobre a versão atual no
aceite (conflito 409 se alguma entidade que ele mexe mudou depois). A prévia sai por diferença
de handles (novas, removidas, modificadas — inclusive no paper space) e:
- `Previa.tabelas: list[str]` — uma frase por mudança de tabela/definição: camadas, estilos de
  texto, estilos de cota e tipos de linha criados/removidos/renomeados/alterados (com o quê
  mudou), blocos criados/removidos/renomeados/redefinidos e variáveis de cabeçalho ($INSUNITS,
  $LTSCALE, $DIMSCALE, $DIMSTYLE, $TEXTSTYLE, $CLAYER, $MIRRTEXT). Até 60 linhas.
- Entidades afetadas **indiretamente** entram em `modificadas` (antes = depois): INSERT de bloco
  redefinido (inclusive aninhado), entidades ByLayer de camada cuja cor/tipo de linha/espessura
  mudou (todas, se ligou/desligou/congelou), TEXT/MTEXT de estilo alterado, DIMENSION de estilo
  de cota alterado. No máximo 500; acima disso uma linha em `tabelas` diz quantas são.

Mudanças de tabela das ferramentas (renomear/mesclar/apagar camada, propriedades de camada,
renomear/substituir bloco, purge, estilo de texto) são `OpScript` com **código fixo e testado**
(`cad_ia/alteracoes/scripts_prontos.py`), não um tipo novo de operação: reaproveita prévia,
aceite e conflito dos scripts, e o frontend não precisa conhecer outra operação. Custo: numa
planta de 33 MB cada prévia/aceite leva ~35 s (abrir e gravar o DXF no subprocesso). Várias
mudanças de tabela seguidas se juntam no mesmo script; misturar com edição de entidade dá erro.

## API HTTP (prefixo `/api`)

Núcleo (`cad_ia/api_nucleo.py`, router FastAPI):

| método e rota | o quê |
|---|---|
| `POST /api/projetos` (multipart: `arquivo`, `nome?`) | importa DWG/DXF → `Projeto`. Conversão DWG→DXF via `cad_ia.conversao.importar`. |
| `GET /api/projetos` | `[Projeto]` (mais recente primeiro) |
| `GET /api/projetos/{id}` | `Projeto` |
| `DELETE /api/projetos/{id}` | apaga o projeto |
| `GET /api/projetos/{id}/dxf?versao=N` | arquivo DXF da versão (padrão: atual) para o visualizador |
| `GET /api/projetos/{id}/camadas` | `[Camada]` |
| `GET /api/projetos/{id}/blocos` | `[DefinicaoBloco]` |
| `GET /api/projetos/{id}/entidades?x0&y0&x1&y1&camada&tipo&limite=500` | `[Entidade]` que tocam a caixa |
| `GET /api/projetos/{id}/entidades/{handle}` | `Entidade` |
| `GET /api/projetos/{id}/render.png?x0&y0&x1&y1&largura=1600&proposta=ID&marcacoes=JSON` | PNG da região, opcionalmente com prévia da proposta e marcações desenhadas |
| `GET /api/projetos/{id}/versoes` | `[Versao]` |
| `POST /api/projetos/{id}/versoes/{n}/restaurar` | cria versão nova igual à n → `Versao` |
| `GET /api/projetos/{id}/exportar?formato=dxf\|dwg&versao=N&forcar=false` | download (nome: `<original>_rev<N>.<ext>`); DWG via `cad_ia.conversao.exportar`. Exportação com **perda grave** (DWG gerado por rota de reserva, ex. CADCraft, ou auditoria do arquivo gerado com perdas graves) é recusada com **409** e a explicação em `detail`; `forcar=true` baixa mesmo assim. Avisos leves continuam só no cabeçalho `X-Avisos` (JSON) |
| `GET /api/projetos/{id}/propostas?status=` | `[Proposta]` |
| `POST /api/projetos/{id}/propostas` (body: `{descricao, operacoes}`) | cria proposta manual (pendente, com prévia) |
| `GET /api/propostas/{pid}` | `Proposta` (com `previa`) |
| `POST /api/propostas/{pid}/aceitar` | aplica na versão atual → `{proposta, versao}`; 409 se `versao_base` ≠ atual e houver conflito (handle removido/modificado depois) |
| `POST /api/propostas/{pid}/rejeitar` | `Proposta` |
| `GET /api/projetos/{id}/conversa` | linhas do `conversa.jsonl` |
| `GET /api/ferramentas?grupo=` | registro de ferramentas (ver abaixo) |
| `POST /api/projetos/{id}/ferramentas/{nome}` | roda uma ferramenta direto, sem IA (ver abaixo) |
| `GET /api/projetos/{id}/snap?x&y&raio&versao&limite=20` | pontos de encaixe (ver abaixo) |
| `GET /api/projetos/{id}/layouts?versao=` | pranchas (ver abaixo) |
| `GET /api/projetos/{id}/layouts/{nome}/imagem.svg\|imagem.png?versao&largura=4000` | prancha desenhada com as viewports |
| `GET /api/projetos/{id}/layouts/{nome}/entidades?versao&limite=2000` | `[Entidade]` da prancha (coordenadas de papel, `layout` preenchido); cabeçalho `X-Total` |

Formatos das rotas novas do núcleo:

- `GET /api/ferramentas?grupo=cad` → `[{nome, descricao, grupo, edita: bool, esquema}]`;
  `esquema` é o JSON Schema (enxuto) da entrada, o mesmo que a IA recebe. Sem `grupo`, todas.
- `POST /api/projetos/{id}/ferramentas/{nome}` corpo
  `{argumentos: {…}, versao?: int, marcacoes?: [Marcacao], selecoes?: {"S1": [handles]}, aplicar?: false}`
  → `{resultado: {…}, proposta: Proposta|null, versao: Versao|null, selecoes?: {"S1": [handles]}}`.
  Roda com um Contexto novo (rascunho em memória sobre `versao` ou a atual; `marcacoes` viram
  M1, M2… na ordem; `selecoes` alimenta argumentos `selecao`). Ferramenta de leitura: só
  `resultado`. Ferramenta que editou: cria a proposta **pendente com prévia** (descrição =
  `resultado.feito`) e registra `{tipo: "acao", papel: "usuario", texto, ferramenta, proposta_id,
  em}` na conversa; com `aplicar=true` já aceita e devolve `versao`. `selecoes` na resposta traz
  as seleções criadas pela ferramenta (`selecionar`, `contar_semelhantes`) com os handles.
  Erros: 404 ferramenta/projeto/versão inexistente; 400 argumento inválido ou erro de uso
  (`detail` em português, a mesma mensagem que a IA veria); 409 no aceite com conflito.
- `GET /api/projetos/{id}/snap?x=&y=&raio=` → `[{x, y, tipo, handle}]` do mais perto ao mais
  longe (empate: fim, intersecao, centro, insercao, meio, quadrante), só o que está a até `raio`;
  `tipo`: `fim|meio|centro|quadrante|insercao|intersecao`. Só model space. Interseções entre
  linhas, arcos, círculos e polilinhas (os 400 trechos mais perto do cursor).
- `GET /api/projetos/{id}/layouts` → `[{nome, papel: {largura, altura, unidade: mm|pol|px, x0, y0}|null,
  total_entidades, viewports: [{handle, centro: [x,y], largura, altura, centro_vista: [x,y],
  altura_vista, escala, ligada}]}]` na ordem das abas. `centro/largura/altura` em papel;
  `centro_vista/altura_vista` no model space; `escala` = unidades de papel por unidade do desenho.
- `GET …/layouts/{nome}/imagem.svg|png` → `image/svg+xml` ou `image/png` (fundo branco, cores
  ACI); cabeçalho `X-Caixa-Papel: x0,y0,x1,y1` = área de papel que a imagem cobre (para
  sobrepor as entidades). Cache em disco por versão (`versoes/.000N.prancha-*.{svg,png,json}`).
  A 1ª vez é lenta (prancha A0 com 7 viewports na planta de 33 MB: ~62 s; SVG 4,6 MB, PNG
  4000 px 360 KB); depois sai do cache. Prefira o PNG no celular.

IA (`cad_ia/ia/api.py`):

| método e rota | o quê |
|---|---|
| `POST /api/projetos/{id}/pedidos` (body `NovoPedido`) | inicia o pedido em segundo plano → `Pedido` |
| `GET /api/pedidos/{pid}` | `Pedido` |
| `GET /api/pedidos/{pid}/eventos` | SSE de `EventoPedido` (reenvia os já ocorridos, depois ao vivo) |
| `POST /api/pedidos/{pid}/cancelar` | cancela |
| `GET /api/ia/provedores` | `[{id, nome, disponivel: bool, detalhe}]` |

Eventos SSE (`event: <tipo>`, `data: <json de dados>`):
`status {texto}` · `pensamento {texto}` · `ferramenta {nome, argumentos, resumo}` ·
`mensagem {texto}` (resposta parcial/final ao usuário) · `proposta {proposta_id}` ·
`erro {texto}` · `fim {status}`.

Elétrica (`cad_ia/eletrica/api.py`):

| método e rota | o quê |
|---|---|
| `GET/PUT /api/eletrica/catalogo` | catálogo global de símbolos |
| `GET /api/projetos/{id}/eletrica/simbolos` | blocos do projeto classificados (+ não classificados) |
| `PUT /api/projetos/{id}/eletrica/simbolos` | ajustes de classificação só deste projeto |
| `GET /api/projetos/{id}/eletrica/quantitativo?formato=json\|csv` | quantitativo |
| `GET /api/projetos/{id}/eletrica/quadro-cargas` | quadro de cargas por quadro/circuito com fases |
| `GET /api/projetos/{id}/eletrica/verificacoes` | lista de verificações NBR 5410 (ok/alerta/erro) |
| `POST /api/eletrica/calcular/{queda-tensao\|secao\|ocupacao-eletroduto}` | calculadoras |

## Interfaces Python entre módulos

Conversão (`cad_ia.conversao`), dono: agente de conversão:
```python
def importar(origem: Path, destino_dxf: Path) -> RelatorioImportacao   # DWG ou DXF → DXF que o ezdxf abre
def exportar(origem_dxf: Path, destino: Path, formato: Literal["dxf","dwg"]) -> list[str]  # avisos
def auditar(a: Path, b: Path) -> RelatorioFidelidade   # compara dois desenhos
# RelatorioImportacao: rota usada, avisos, auditoria (pydantic, em cad_ia/conversao/modelos.py)
```
Até a conversão ficar pronta, o núcleo pode aceitar só DXF (copiar o arquivo).

Núcleo (`cad_ia.documento`, `cad_ia.alteracoes`, `cad_ia.armazenamento`, `cad_ia.render`), dono:
agente do núcleo. Funções que IA e elétrica usam:
```python
# armazenamento
obter_projeto(projeto_id) -> Projeto
caminho_versao(projeto_id, versao: int | None = None) -> Path
salvar_proposta(proposta) / obter_proposta(pid) -> Proposta
nova_proposta(projeto_id, descricao="", pedido_id=None) -> Proposta   # status "rascunho", versao_base = atual
anexar_conversa(projeto_id, registro: dict)
# documento (com cache em memória por (projeto, versão); invalidar ao criar versão)
abrir_documento(projeto_id, versao=None) -> Documento
Documento.entidades_na_caixa(caixa, camadas=None, tipos=None, limite=500) -> list[Entidade]
Documento.entidade(handle) -> Entidade
Documento.buscar(texto=None, camada=None, bloco=None, tipo=None, limite=200) -> list[Entidade]
Documento.camadas() -> list[Camada];  Documento.blocos() -> list[DefinicaoBloco]
Documento.pontos_notaveis(caixa, limite=300) -> list[dict]   # {ponto, tipo: extremidade|meio|centro|insercao|quadrante, handle}
Documento.extensao() -> Caixa;  Documento.unidades() -> str | None
Documento.snap(x, y, raio, limite=20) -> list[dict]   # {x, y, tipo, handle} (rota /snap)
Documento.tem(h) (model space) / tem_qualquer(h) (qualquer layout) / layout_de(h) -> str | None
Documento.layouts() -> list[dict];  handles_layout(nome) -> list[str];  layout_existe(nome) -> str | None
Documento.doc  # ezdxf.Drawing (somente leitura!)
# alterações
calcular_previa(proposta) -> Previa              # simula numa cópia, não grava
aceitar_proposta(pid) -> tuple[Proposta, Versao]
rejeitar_proposta(pid) -> Proposta
# render
renderizar(projeto_id, caixa, largura=1600, proposta=None, marcacoes=None, versao=None) -> bytes  # PNG
cad_ia.render.prancha.renderizar_prancha(projeto_id, nome, versao=None, formato="svg"|"png", largura=4000) -> (bytes, meta)
```

Ferramentas da IA (registro `cad_ia.ferramentas_cad.registro`):
- `cad_ia/ferramentas_cad/cad.py` (núcleo): `consultar_regiao`, `buscar`, `obter_entidade`,
  `listar_camadas`, `listar_blocos`, `pontos_notaveis`, `ver_regiao` (PNG, com rascunho opcional),
  `inserir_bloco`, `desenhar_linha`, `desenhar_polilinha`, `desenhar_circulo`, `desenhar_arco`,
  `escrever_texto`, `mover`, `copiar`, `girar`, `apagar`, `alterar_propriedades`,
  `alterar_atributos`, `alterar_texto`, `ver_rascunho` (lista operações + prévia resumida),
  `desfazer_operacao` (remove a última operação do rascunho), `selecionar` (seleção S1, S2… usada
  no campo `selecao` de todas as ferramentas que recebem alvos).
  Ferramentas de edição validam (handle existe, bloco existe, camada existe ou será criada com aviso).
- `cad_ia/ferramentas_cad/gerais.py` (núcleo, grupo cad): `espelhar`, `escalar`, `offset`,
  `aparar`, `estender` (arestas por handles/seleção; vazio = o que encosta), `concordar` (fillet
  de 2 linhas ou dos cantos de uma polilinha; raio 0 = canto vivo), `matriz_retangular`,
  `matriz_polar`, `cotar` (horizontal/vertical/alinhada/raio/diametro, estilo do desenho),
  `hachurar` (polilinha fechada/círculo, pontos ou ponto interno), `medir` (só leitura),
  `editar_vertices`, `combinar_propriedades`. Enxergam o rascunho (dá para aparar um `novo-N`).
- `cad_ia/ferramentas_cad/organizacao.py` (núcleo, grupo cad): `renomear_camada`,
  `mesclar_camadas`, `propriedades_camada`, `apagar_camada`, `renomear_bloco`,
  `substituir_bloco`, `limpar_nao_usados` (purge; `so_listar`), `listar_estilos`,
  `alterar_estilo_texto`, `padronizar_textos` (operações por entidade), `contar` (por bloco,
  bloco+atributo, camada, tipo ou cor; desenho, seleção, marcação ou região) e
  `contar_semelhantes` (formas repetidas que não são bloco, sem posição/rotação; devolve S).
  As de tabela geram OpScript (ver "Operações" acima).
- Esquemas enxutos (`ferramentas_cad/esquema.py`, base `Entrada`): sem `title`, sem `default`
  óbvio (null/0/false/vazio) e sem `anyOf [X, null]`. Descrição de 1 frase; campo descrito só
  quando o nome não basta.
- `cad_ia/eletrica/ferramentas.py` (elétrica): `classificar_simbolos`, `quantitativo`,
  `quadro_de_cargas`, `verificar_nbr5410`, `calcular_queda_tensao`, `dimensionar_condutor`,
  `ocupacao_eletroduto`, `numerar_circuitos` (edita: propõe alteração de atributos/textos).

## IA (`cad_ia.ia`), dono: agente de IA

- Orquestrador: recebe `NovoPedido`, cria `Pedido` + proposta rascunho, monta o contexto
  (PNG da região das marcações com as marcações desenhadas, entidades na região, camadas,
  blocos, unidades, histórico curto da conversa), roda o loop de ferramentas e, ao fim, passa a
  proposta para `pendente` (se tiver operações) com `previa` calculada.
- Região de contexto: caixa das marcações ampliada 40% (mínimo razoável); sem marcação, usa
  `regiao` (vista da tela).
- Provedores:
  - `claude`: `claude-agent-sdk` usando o Claude Code logado nesta máquina (assinatura), ferramentas
    via servidor MCP em processo (`create_sdk_mcp_server`), sem ferramentas de arquivo/shell
    (só as do registro). Modelo em `config.CLAUDE_MODELO`.
  - `local`: API OpenAI-compatível (`config.LOCAL_URL`, modelo `qwen4-35b`, com visão), tool calling
    padrão. Pode estar desligada (depende do modo do servidor): `disponivel=false`, nunca travar.
- Servidor MCP stdio (`cad-ia mcp --projeto ID`): expõe o registro para Claude Code/OpenCode;
  edições viram proposta pendente que aparece na interface.
- CLI `cad_ia/cli.py` (`cad-ia serve|mcp|importar|auditar`), dono: agente de IA (o subcomando
  `auditar` chama `cad_ia.conversao.auditar`).

## Frontend, dono: agente do frontend

- Vite + TypeScript, sem framework pesado (Preact ou vanilla). Visualizador: `dxf-viewer` (npm,
  WebGL). Camada de marcação e prévia num canvas/SVG por cima, sincronizado com a câmera.
- Telas: lista de projetos (upload arrastando arquivo), editor (planta + barra de ferramentas de
  marcação + painel de chat + propostas + versões + camadas), exportar.
- Entrada: caneta (`pointerType === "pen"`) desenha; dedo move/zoom (pinça); mouse desenha com a
  ferramenta ativa, rodinha dá zoom, botão do meio move. Rejeição de palma enquanto a caneta está ativa.
- Marcações em coordenadas do desenho (converter da tela usando a câmera do dxf-viewer, incluindo o
  `origin` que ele subtrai).
- Prévia: verde = adicionadas, vermelho tracejado = removidas, amarelo = modificadas (antes em
  cinza). Botões Aceitar / Rejeitar / "Pedir ajuste" (novo pedido com `proposta_id`).
- Telas de celular e tablet com caneta primeiro; desktop também.
