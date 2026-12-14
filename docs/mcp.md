# Servidor MCP do CAD-IA

O comando `cad-ia mcp` abre um servidor MCP por stdio com as mesmas ferramentas que a IA interna
usa (consultar região, buscar, pontos notáveis, inserir bloco, mover, alterar atributos, ver
região, ferramentas elétricas…), apresentadas em poucas ferramentas (ver abaixo). Assim dá para trabalhar num projeto do CAD-IA direto pelo Claude
Code ou pelo OpenCode.

As edições **nunca** vão direto para o desenho: elas se acumulam num rascunho. Quando a IA chama
`finalizar_proposta(descricao)`, o rascunho vira uma proposta **pendente**, com prévia, que aparece
na interface web (aba Propostas) para você aceitar ou rejeitar, igual às propostas do chat.

## Ferramentas do desenho: consolidadas (operacao + dados)

Em vez de ~59 ferramentas (37 mil caracteres de definição a cada conexão), o servidor lista 8, cada uma
com `operacao` + `dados` (os campos da operação) e UMA linha por operação na descrição (`*` = campo
obrigatório); ~6 mil caracteres no total:

| ferramenta | operações (nomes de sempre) |
|---|---|
| `consultar` | consultar_regiao, buscar, obter_entidade, objetos_na_area, descrever_objeto, listar_camadas, listar_blocos, listar_estilos, pontos_notaveis, contar, contar_semelhantes, medir, ver_rascunho |
| `selecao` | selecionar, combinar_selecao |
| `editar` | apagar, mover, copiar, girar, alterar_propriedades, alterar_atributos, alterar_texto, espelhar, escalar, matrizes, offset, aparar, estender, concordar, editar_vertices, cotar, hachurar, camadas/blocos/estilos... |
| `geometria` | aproximar, alinhar, deslocar, distribuir, medir_distancia, grudar |
| `desenhar` | inserir_bloco, desenhar_linha/polilinha/circulo/arco, escrever_texto |
| `eletrica` | quantitativo, quadro_de_cargas, verificar_nbr5410, dimensionar_condutor, numerar_circuitos... |
| `script` | executar_script, consultar_com_script |
| `ver` | ver_regiao |

Exemplo: `editar` com `{"operacao": "alterar_atributos", "dados": {"selecao": "S1", "atributos": {"CIRCUITO": "5"}}}`.
`dados` é validado pelos modelos de sempre; em erro, a resposta lista os campos esperados. Campos soltos na
raiz (sem `dados`) também são aceitos. **Os nomes antigos continuam chamáveis** (`consultar_regiao`,
`inserir_bloco`...), só não são listados: `CAD_IA_MCP_FERRAMENTAS=todas` lista as antigas, `ambas` lista as duas.
A conexão não perdeu nada: a interface web e o registro seguem com os nomes antigos.

## Ferramentas extras (além do registro)

| ferramenta | o quê |
|---|---|
| `listar_projetos` | projetos do CAD-IA (id, nome, versão atual, unidades) |
| `abrir_projeto(projeto_id)` | escolhe o projeto da sessão |
| `finalizar_proposta(descricao)` | envia o rascunho como proposta pendente; começa um rascunho novo |
| `descartar_rascunho` | joga fora as operações acumuladas |

Com `--projeto ID` o projeto já começa aberto.

## Comando

O servidor precisa rodar no ambiente do backend (uv). Comando completo:

```bash
uv run --project <repo>/backend cad-ia mcp
# ou, com um projeto já aberto:
uv run --project <repo>/backend cad-ia mcp --projeto 1a2b3c4d5e6f
```

Os dados ficam em `<repo>/dados` (o mesmo diretório que o serviço web usa).
Para apontar para outro lugar, defina `CAD_IA_DADOS`.

## Claude Code

Registrar (escopo do usuário, vale em qualquer pasta):

```bash
claude mcp add --scope user cad-ia -- \
  uv run --project <repo>/backend cad-ia mcp
```

Só para um projeto do CAD-IA específico:

```bash
claude mcp add --scope user cad-ia-casa -- \
  uv run --project <repo>/backend cad-ia mcp --projeto 1a2b3c4d5e6f
```

Conferir: `claude mcp list` (deve aparecer `cad-ia ... ✓ Connected`). Remover:
`claude mcp remove cad-ia --scope user`.

Na conversa, as ferramentas aparecem como `mcp__cad-ia__consultar_regiao` etc. Um pedido típico:

> Abra o projeto "Casa Silva", mude as tomadas da cozinha para o circuito 5 e finalize a proposta.

## OpenCode

Em `~/.config/opencode/opencode.json` (ou no `opencode.json` de um projeto), dentro de `"mcp"`:

```json
{
  "mcp": {
    "cad-ia": {
      "type": "local",
      "command": [
        "uv", "run", "--project", "<repo>/backend",
        "cad-ia", "mcp"
      ],
      "enabled": true
    }
  }
}
```

Para fixar um projeto, acrescente `"--projeto", "1a2b3c4d5e6f"` ao fim de `command`.

## Teste rápido sem IA

```bash
cd <repo>/backend
uv run python - <<'EOF'
import anyio
from mcp.client.stdio import stdio_client, StdioServerParameters
from mcp.client.session import ClientSession

async def main():
    p = StdioServerParameters(command="uv", args=["run", "cad-ia", "mcp"])
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        print([t.name for t in (await s.list_tools()).tools])
        print((await s.call_tool("listar_projetos", {})).content[0].text)

anyio.run(main)
EOF
```

## Observações

- Imagens (`ver_regiao`, `ver_rascunho`) voltam como conteúdo de imagem MCP.
- O rascunho vive na memória do processo do servidor MCP; fechar o cliente sem `finalizar_proposta`
  descarta as operações.
- Se a versão do projeto mudar enquanto o rascunho está vazio (você aceitou outra proposta na
  interface), o rascunho passa a usar a versão nova. Se já tiver operações, a proposta é calculada
  sobre a versão em que começou; a interface avisa conflito ao aceitar, se houver.
