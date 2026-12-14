# CAD-IA: projetos elétricos e as-built com IA

Sistema para editar plantas DWG/DXF de clientes conversando com uma IA. Você marca a planta
(retângulo, círculo, seta, caneta, nuvem), escreve o que precisa mudar, como faria numa prancha
impressa para um desenhista, e a IA devolve uma **proposta de alteração**. A proposta aparece
na planta em outra cor e você aceita ou rejeita.

Porta padrão: **18300** (`CAD_IA_PORTA`); sem autenticação, veja `SECURITY.md`

## Princípios

1. **O original do cliente nunca é alterado.** Cada projeto guarda o arquivo de origem
   somente-leitura. Cada proposta aceita vira uma versão nova, e dá para voltar a qualquer versão.
2. **A IA nunca edita direto.** Ela monta uma proposta com operações (adicionar, remover,
   modificar, mover). Só você aplica.
3. **A IA trabalha com dados, não só com imagem.** Ela recebe o recorte da planta com a sua
   marcação desenhada **e** a lista das entidades dentro da região (camada, bloco, atributos,
   coordenadas). Para posicionar, usa pontos notáveis da geometria existente.
4. **Conta de engenharia é código, não IA.** Quadro de cargas, quantitativo e verificações da
   NBR 5410 são funções determinísticas. A IA só chama essas funções.
5. **Fidelidade é medida, não presumida.** Toda importação e exportação passa por uma
   auditoria que compara o desenho antes e depois (entidades por tipo, camadas, blocos). Se
   algo sumir, aparece um aviso.

## Arquitetura

```
 Navegador / tablet com S Pen
 ┌───────────────────────────────────────────────┐
 │ Visualizador DXF (WebGL) + camada de marcação │
 │ Chat · Propostas (prévia colorida) · Versões  │
 └───────────────▲───────────────────────────────┘
                 │ HTTP + SSE (/api)
 ┌───────────────┴───────────────────────────────┐
 │ Backend Python (FastAPI) · porta 18300        │
 │  conversao/  DWG⇄DXF + auditoria de fidelidade│
 │  documento/  leitura, índice espacial, JSON   │
 │  alteracoes/ propostas, aplicar, versões      │
 │  render/     PNG de região (+ marcação)       │
 │  ferramentas_cad/ ferramentas da IA (registro)│
 │  eletrica/   catálogo, quantitativo, quadro   │
 │  ia/         orquestrador + provedores        │
 └──────┬────────────────────┬───────────────────┘
        │                    │
  ezdxf (edição,       CADCraft CLI (DWG⇄DXF,
  fonte da verdade)    render PNG, auditoria)
        │
  IA: Claude (assinatura, via Agent SDK) ou Qwen4 local (servidor OpenAI-compatível, `CAD_IA_LOCAL_URL`)
  + servidor MCP (stdio) para usar o mesmo projeto pelo Claude Code/OpenCode
```

**Por que ezdxf edita e o CADCraft não:** o CADCraft descarta, ao salvar, as entidades que ainda
não entende. O ezdxf preserva no DXF tudo o que não modifica. Então o CADCraft fica com o que faz
bem (abrir DWG, gerar imagem, auditar) e as edições passam pelo ezdxf.

**Entrega ao cliente:** a exportação em DWG vem da melhor rota que a Fase 0 apontar. A rota mais
segura sempre disponível é exportar DXF e salvar como DWG no nanoCAD/AutoCAD.

## Fases

### Fase 0: fidelidade (decide o caminho do DWG)
- Instalar e comparar rotas de importação/exportação: CADCraft CLI (acadrust), LibreDWG,
  ODA File Converter e a acadrust com patches do Limpar DWG (que preserva entidades desconhecidas).
- Script de auditoria: abre, converte, reabre e compara. Gera um relatório por arquivo.
- Planta elétrica **sintética** para testes (paredes, blocos de tomada/interruptor/luminária com
  atributos, circuitos, eletrodutos, quadro, textos em fonte SHX).
- Para testar com DWGs próprios: colocá-los em `amostras/reais/` (pasta ignorada pelo git).

### Fase 1: núcleo + interface
- Projetos (upload DWG/DXF), versões, propostas, exportação.
- Visualizador no navegador com marcação, otimizado para tablet com caneta: caneta desenha,
  dedo move e dá zoom.
- Chat ligado à marcação; prévia da proposta em cores (verde adiciona, vermelho remove,
  amarelo modifica); aceitar e rejeitar; histórico de versões.

### Fase 2: IA
- Contexto: recorte PNG com a marcação + entidades da região + camadas e blocos disponíveis.
- Ferramentas da IA: consultar região, buscar texto/bloco, pontos notáveis, inserir bloco,
  desenhar, mover/copiar/girar, apagar, alterar camada/atributo/texto, ver prévia renderizada.
- Provedores: Claude (padrão) e Qwen4 local (quando o modo programação estiver ligado).
- Servidor MCP com as mesmas ferramentas.

### Fase 3: ferramentas elétricas
- Catálogo de símbolos configurável (nome do bloco → tomada TUG/TUE, interruptor, ponto de luz,
  quadro...), com detecção automática e ajuste na interface.
- Quantitativo (contagem de blocos, metragem de eletroduto por camada) exportável em CSV.
- Quadro de cargas e balanceamento de fases a partir dos atributos/textos de circuito.
- Verificações NBR 5410: seção mínima, queda de tensão, ocupação de eletroduto.

### Fase 4 (depois): as-built
- Foto da prancha riscada → a IA transforma os riscos em marcações/pedidos sobre o DXF.

## Riscos conhecidos
- DWG: fidelidade de leitura depende da biblioteca; a Fase 0 mede isso nos arquivos reais.
- Fontes SHX não são lidas pelo CADCraft (texto aparece com outra fonte só na imagem; o dado não muda).
- Plantas grandes (dezenas de MB): o visualizador e o índice espacial precisam aguentar; consumo de RAM.
- A IA erra geometria: por isso a prévia obrigatória e as ferramentas que "grudam" em pontos existentes.

Contrato técnico entre as partes: `contrato.md`.
