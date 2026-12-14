# CAD-IA

Editor de plantas elétricas em DWG/DXF assistido por IA. Você marca a região da planta (retângulo,
círculo, seta, caneta, nuvem), escreve o que precisa mudar, como faria numa prancha impressa para um
desenhista, e a IA devolve uma **proposta de alteração**, mostrada na própria planta em cores. Nada
entra no desenho sem você aceitar. Pensado para projetistas e instaladores elétricos que revisam
plantas no tablet com caneta ou no celular, e também usável no computador.

![Projetos](docs/img/tablet-1-projetos.png)

![Planta aberta no editor](docs/img/tablet-2-planta.png)

| Marcação e pedido | Proposta com prévia colorida |
|---|---|
| ![Marcação e pedido](docs/img/tablet-3-marcacao-pedido.png) | ![Proposta com prévia](docs/img/tablet-4-proposta.png) |

| Revisões (versões) | Modelos do projeto |
|---|---|
| ![Revisões](docs/img/tablet-5-versoes.png) | ![Modelos do projeto](docs/img/tablet-6-modelos.png) |

![Modelos do programa](docs/img/tablet-7-modelos-programa.png)

<img src="docs/img/celular-2-planta.png" alt="Planta no celular" width="260">

Todas as capturas usam a planta sintética `amostras/sintetica/planta-eletrica.dxf`.

## Como funciona

1. Você importa um DWG ou DXF. O arquivo original fica guardado como veio e **nunca é alterado**.
2. Marca a planta e escreve o pedido ("troca essas 3 tomadas pro circuito 5", "mova 30 cm para a direita").
3. O pedido é resolvido no menor nível possível (comando sem IA, plano rápido ou agente) e vira uma
   **proposta** com prévia: verde adiciona, vermelho remove, amarelo modifica.
4. Você aceita ou rejeita. Aceitar cria uma **revisão** nova; todas ficam no histórico e podem ser restauradas.
5. Exporta a revisão desejada em DXF ou DWG (com relatório de fidelidade da conversão).

## Recursos

- **Edição por IA em três níveis**: Nível 0, comandos sem IA (apagar, mover, copiar, girar, camada,
  circuito, legenda); Nível 1, plano rápido (uma chamada que devolve um programa curto, executado em
  sandbox); Nível 2, agente com ferramentas, só quando o plano não resolve. Veja `docs/ia.md`.
- **Modelos do projeto e biblioteca de símbolos**: o app sugere os símbolos e percursos do próprio
  desenho, você confirma, e a IA passa a criar elementos iguais a eles; há também uma biblioteca de
  símbolos do programa. Veja `docs/modelos-projeto.md`.
- **Legenda** gerada a partir dos modelos, com conferência.
- **Ferramentas elétricas**: quantitativo (CSV), quadro de cargas, balanceamento de fases e
  verificações da NBR 5410 (seção mínima, queda de tensão, ocupação de eletroduto). Veja `docs/eletrica.md`.
- **Conversão DWG ⇄ DXF** por rotas externas, com auditoria de fidelidade. Veja `docs/fidelidade.md`.
- **Servidor MCP** com as mesmas ferramentas, para usar o projeto pelo Claude Code ou outro cliente MCP. Veja `docs/mcp.md`.
- Índice semântico do desenho (folhas, grupos, referências como "muro") para a IA falar de objetos em vez de milhares de handles. Veja `docs/indice.md`.

## Arquitetura

```
Navegador (Preact + dxf-viewer, marcações em canvas)
        │ HTTP + SSE
Backend FastAPI (porta 18300 por padrão)
 ├─ núcleo: projetos, versões, propostas, exportação   ← ezdxf (edição, fonte da verdade)
 ├─ ia/: níveis 0/1/2, contexto, sessão, provedores    ← Claude (Agent SDK) | modelo local OpenAI-compatível
 ├─ script/: sandbox (bubblewrap + seccomp + AST)
 ├─ eletrica/, modelos_projeto/, conversao/, render/
 └─ servidor MCP (stdio)
dados/  (projetos, versões, propostas, conversas; fora do git)
```

## Requisitos

- Linux. Python 3.12 e [uv](https://docs.astral.sh/uv/). Node 22 e npm (para o frontend).
- **bubblewrap (`bwrap`) no PATH**: obrigatório para a IA executar programas. Sem ele a execução falha
  fechada (o app abre e edita, mas o plano e o script da IA não rodam).
- Opcionais:
  - **Conversão DWG**: sem uma rota, só DXF. `backend/src/cad_ia/conversao/instalar_ferramentas.sh`
    baixa e instala em `ferramentas/` (fora do git) o **ODA File Converter** (gratuito, mas com a
    licença própria da Open Design Alliance, não é código aberto: leia os termos antes de usar) e, se
    pedido, compila a **GNU LibreDWG** (GPL-3.0). O **CADCraft CLI** (renderização e rota alternativa;
    pacote com licenças MIT/Apache-2.0) é um binário externo que não vem neste repositório; sem ele, a
    renderização usa Pillow.
  - **Modelo local**: qualquer servidor OpenAI-compatível (por exemplo llama.cpp) em `CAD_IA_LOCAL_URL`.
  - **Claude**: via Claude Code / Claude Agent SDK, com sua própria assinatura ou chave. O projeto não inclui credenciais.

## Instalação e uso

```bash
git clone https://github.com/mfelipedias/cad-ia.git
cd cad-ia

# backend
cd backend
uv sync
uv run cad-ia serve              # http://127.0.0.1:18300 (padrão: só local)

# frontend: o build é servido pelo backend em /
cd ../frontend
npm install
npm run build                    # gera frontend/dist
```

Para desenvolver a interface: `npm run dev` (porta 18311, `/api` vai para `BACKEND_URL`) ou
`npm run dev:mock` (API simulada em memória, sem backend nem IA). Para testar rápido, importe
`amostras/sintetica/planta-eletrica.dxf`.

Configuração: variáveis de ambiente (modelo em `.env.example`; o app não lê `.env` sozinho).

| variável | padrão | para que serve |
|---|---|---|
| `CAD_IA_PORTA` | `18300` | porta do servidor (`cad-ia serve --porta`) |
| `CAD_IA_HOSTS` | `localhost,127.0.0.1,testserver` | hosts aceitos no cabeçalho `Host`; acrescente o nome de acesso remoto |
| `CAD_IA_DADOS` | `<repo>/dados` | onde ficam projetos e versões |
| `CAD_IA_FRONTEND_DIST` | `<repo>/frontend/dist` | frontend compilado servido em `/` |
| `CAD_IA_FERRAMENTAS` | `consolidadas` | forma das ferramentas da IA (`consolidadas` ou `detalhadas`) |
| `CAD_IA_PROVEDOR` | `claude` | provedor padrão: `claude`, `claude-rapido` ou `local` |
| `CAD_IA_MODO` | `auto` | `plano`, `agente` ou `auto` (plano e escala para o agente) |
| `CAD_IA_PROVEDOR_PLANO` / `CAD_IA_PROVEDOR_AGENTE` | vazio | provedor por nível |
| `CAD_IA_CLAUDE_MODELO` / `CAD_IA_CLAUDE_MODELO_RAPIDO` | `claude-opus-5-5` / `claude-haiku-5-5` | modelos do Claude |
| `CAD_IA_LOCAL_URL` / `CAD_IA_LOCAL_MODELO` | `http://127.0.0.1:18085/v1` / `qwen4-35b` | servidor e modelo locais |
| `CAD_IA_ROTA_DWG` | `oda,cadcraft` | ordem das rotas de conversão DWG |
| `CAD_IA_VERSAO_DWG` | `2018` | versão do DWG exportado |
| `CAD_IA_UPLOAD_MAX_MB` | `200` | tamanho máximo de upload |
| `CAD_IA_SCRIPT_TIMEOUT_S`, `CAD_IA_SCRIPT_MEMORIA_MB`, `CAD_IA_SCRIPT_SIMULTANEOS` | `120`, `2048`, `2` | limites do sandbox |

As demais variáveis estão nos módulos de `backend/src/cad_ia/` e em `docs/`.

## Provedores de IA e consumo medido

Medições em plantas sintéticas de teste (`amostras/sintetica/`), em 14/12/2026, banco de 18 pedidos
(`backend/tests/test_ia_real.py`), 3 rodadas no modelo local e 1 no Claude Haiku (`claude-rapido`).
O Opus não foi medido com o código atual. Detalhes e ressalvas em `docs/ia.md` ("Medição final").

| | antes da reestruturação | modelo local (Qwen4 35B) | Claude Haiku |
|---|---|---|---|
| acertos (18 pedidos) | 17/18 | 18, 17 e 18 | 17 |
| tokens de entrada | ~740 mil | ~40 mil | 30 novos + 75,8 mil de cache |
| tempo total | ~17 min | ~35 s | 58 s |
| pedidos resolvidos sem modelo (Nível 0) | 0 | 4 | 4 |

## Testes

```bash
cd backend
uv run pytest -q --ignore=tests/test_ia_real.py --ignore=tests/test_ia_real_validacao.py
cd ../frontend && npx tsc --noEmit
```

`test_ia_real*.py` usam provedores reais (modelo local ou Claude, gastam cota) e ficam fora da execução padrão.

## Segurança

O app **não tem autenticação**. Quem alcança a porta pode enviar pedidos, gastar a cota de IA
configurada e fazer a IA executar programas no sandbox. Rode em `127.0.0.1` ou atrás de VPN/proxy
com autenticação, e não exponha à internet. Resumo e orientações em [`SECURITY.md`](SECURITY.md).

## Estado do projeto e limitações

Projeto pessoal em desenvolvimento, ainda sem versão estável.

- A simbologia da biblioteca é a convenção usual de mercado, não certificação de conformidade com norma.
- As verificações da NBR 5410 são auxiliares. **Contas e decisões de engenharia devem ser conferidas por profissional habilitado.**
- A fidelidade de DWG depende da rota de conversão; use o relatório de fidelidade e confira o arquivo exportado no seu CAD.
- A IA erra: por isso a prévia é obrigatória e nada é aplicado sem aceite.
- Testado em Linux; o sandbox depende de bubblewrap.

## Documentação

O índice está em [`docs/README.md`](docs/README.md).

## Licença

Ainda sem licença definida: todos os direitos reservados ao autor. A fonte Noto Sans em
`frontend/src/fontes/` segue a SIL Open Font License 1.1.
