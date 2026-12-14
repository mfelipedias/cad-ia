# Elétrica (Fase 3): catálogo, quantitativo, quadro de cargas e NBR 5410

Código: `backend/src/cad_ia/eletrica/`. Testes: `backend/tests/test_eletrica*.py`.

As contas são funções determinísticas. A IA só chama as ferramentas, e a interface usa as mesmas
funções pela API. Errar conta de norma é pior que não ter a função: o que não foi conferido com
segurança vem marcado com `conferir` no resultado e aparece na lista abaixo.

## Módulos

| arquivo | o quê |
|---|---|
| `texto.py` | normaliza nomes; lê potência (`100VA`, `1,5kW`, `2x40W`), circuito (`3`, `C-3`, `QD1-3`), fases (`A+B`, `RS`), tensão, seção e bitola |
| `unidades.py` | `$INSUNITS` → metros, com aviso quando o tamanho do desenho não parece uma planta |
| `geometria.py` | comprimento de LINE/LWPOLYLINE (com bulge)/ARC/SPLINE, ponto no polígono, grade espacial |
| `catalogo.py` + `catalogo_padrao.json` | catálogo de símbolos, ajustes por projeto, classificação dos INSERTs |
| `parametros.py` | `Parametros` (hipóteses de cálculo) e `AjustesProjeto` (`eletrica.json`) |
| `pontos.py` | `analisar(entidades, catalogo, ajustes, unidades, extensao)`: a análise base (função pura) |
| `quantitativo.py` | contagens, metragem de eletroduto, fiação estimada, CSV |
| `quadro.py` | circuitos, corrente, disjuntor/seção sugeridos, balanceamento de fases, totais e demanda |
| `nbr5410.py` | tabelas e funções da norma |
| `verificacoes.py` | lista de verificações ok/alerta/erro |
| `desenho.py` | operações de proposta: numerar circuitos e desenhar o quadro de cargas |
| `servico.py` | cola com o núcleo (`abrir_documento`), com cache das entidades serializadas |
| `ferramentas.py` | 9 ferramentas da IA (grupo `eletrica`) |
| `api.py` | rotas HTTP |

## Catálogo de símbolos

- Global: `<DADOS>/eletrica/catalogo.json`. Na primeira leitura é criado como cópia de
  `catalogo_padrao.json`. Edita-se por `GET/PUT /api/eletrica/catalogo`. Regex inválido dá 400.
- Os regex valem sobre o nome **normalizado**: maiúsculas, sem acento, com `_ - . / \` e espaços
  trocados por um espaço só (`Tomada_Média-2P+T` vira `TOMADA MEDIA 2P+T`). Assim `\bTOMADA\b` funciona
  com `TOMADA_BAIXA`.
- Categorias padrão: quadro, medição, interruptor+tomada, sensor, campainha, interruptor
  (simples, paralelo e intermediário), iluminação de emergência, arandela, ponto de luz no teto,
  chuveiro, ar-condicionado, equipamento, TUE, telefone/dados, TV/antena, caixa de passagem,
  eletroduto que sobe/desce, TUG, marcação de fiação e eletroduto (linhas, `linear: true`).
- Cada categoria tem `regex_bloco`, `regex_camada`, `tags_atributo`, `tipo_carga`
  (`iluminacao`/`tug`/`tue`/nenhum), `potencia_va` padrão, `unidade_potencia` suposta para valores
  sem unidade (VA, ou W nas TUE) e `tensao_v` típica (chuveiro: 220 V).
- Classificação de cada INSERT:
  - ajuste do projeto: confiança 1,0;
  - nome do bloco e camada: 0,95;
  - só o nome do bloco: 0,85;
  - só a camada: 0,5.

  As TAGs de atributo típicas da categoria somam 0,04. Se dois grupos diferentes empatam, a
  confiança cai 0,1 e o motivo cita o outro grupo. Entre candidatos, o nome do bloco pesa mais que a
  camada. Depois vale a `prioridade` da categoria (TUE > TUG, paralelo > simples...).
- Camadas ignoradas (`regex_camadas_ignoradas`): legenda, convenções, simbologia, carimbo, selo,
  quadro de cargas. Os blocos da legenda não entram na contagem.
- TUE genérica com atributo de descrição (`DESCRICAO=CHUVEIRO`) herda a tensão típica do equipamento.

### Ajustes por projeto: `<DADOS>/projetos/<id>/eletrica.json`

```json
{
  "blocos": {"BLK123": "tomada_tug", "SOFA": null},
  "parametros": {"tensao_fn": 127, "tensao_ff": 220, "fases_quadro": 2, "metodo_instalacao": "B1",
                 "circuitos_agrupados": 3, "unidades": "cm", "fator_demanda": {"iluminacao": 0.8, "tug": 0.4}},
  "circuitos": {"7": {"descricao": "Chuveiro", "tensao_v": 220, "comprimento_m": 12,
                      "disjuntor_a": 32, "secao_mm2": 6, "fases": ["A", "B"]}},
  "comodos": [{"nome": "Cozinha", "tipo": "cozinha", "contorno": [[0, 0], [4, 0], [4, 3], [0, 3]]}]
}
```
Bloco mapeado para `null` ou `""` não é elétrico e vai para `nao_eletricos`. Os parâmetros e os
padrões estão em `GET /api/eletrica/parametros`. Gravação: `PUT /api/projetos/{id}/eletrica/simbolos`,
com AjustesProjeto parcial: as chaves enviadas substituem as gravadas.

### Circuito, potência, fases e tensão de cada ponto

1. **Circuito:**
   - atributo, na ordem `CIRCUITO, CIRC, CKT, CIR, CIRCUIT, CTO, C, N, NUM, NUMERO` (só vale se o
     valor parecer circuito: `3`, `C3`, `C-3`, `Nº 3`, `QD1-3`, sendo que este último também dá o quadro);
   - na falta, o TEXT/MTEXT mais próximo dentro de `raio_texto_m` (padrão 0,6 m, convertido pelas
     unidades) que seja só um número de circuito. Em `3 - 300VA` a potência sai do texto. Letras de
     comando soltas (`a`) são ignoradas.

   Não contam como circuito: textos com dois números (`100/a/3`), grandezas (`20 A`, `220 V`, `#2,5`,
   `2,70 m`) e nomes de cômodos.
2. **Potência:**
   - atributo `POTENCIA, POT, VA, W, P, CARGA...`;
   - senão, um texto próximo com unidade (`300VA`, `1500 W`);
   - senão, o padrão da categoria (`origem_potencia: "catalogo"`).
3. **Fases:** atributo `FASE` (R/S/T = A/B/C, L1/L2/L3). **Tensão:** atributo `TENSAO`/`V`.
4. **Quadro:**
   - atributo `QUADRO` ou prefixo do circuito, ou o ajuste do circuito;
   - se houver um quadro só, ele;
   - senão, o mais próximo (com aviso).

   Quadros com o mesmo nome (apartamentos repetidos) viram `QDC (1)`, `QDC (2)`..., numerados de cima
   para baixo.

## Quantitativo

- Contagem por categoria, bloco e camada.
- Eletroduto: entidades LINE, LWPOLYLINE/POLYLINE (arcos por bulge), ARC e SPLINE (aproximada) em
  camadas da categoria `eletroduto`. O comprimento sai em metros pelo `$INSUNITS`.
  - Bitola: vem da camada (`ELETRODUTO-25`, `..._32MM`) ou do texto `Ø20`/`DN 25`/`Ø 3/4"` mais
    próximo de um vértice ou do meio de um segmento.
  - Agrupamento por (camada, bitola).
- Fiação estimada (opcional, **grosseira**): comprimento estimado do circuito × condutores (F+N+PE,
  F+F+PE, 3F+N+PE), somada por seção. Retornos de interruptor não entram.
- CSV para o Excel pt-BR: `;`, vírgula decimal, UTF-8 com BOM, CRLF.

## Quadro de cargas

Por circuito:
- **Tipo:** iluminação, TUG, TUE ou misto.
- **Pontos de carga:** interruptores e sensores do circuito entram no trajeto, não na carga.
- **Potência:** em VA e W. Valor em W vira VA dividido pelo fp do tipo; valor em VA vira W
  multiplicado pelo fp.
- **Tensão, esquema e fases:**
  - fases fixas (ajuste, ou atributo igual em todos os pontos) definem o esquema;
  - senão, a tensão decide: F-N dá F+N, F-F dá F+F.

  Num sistema 127/220, o chuveiro de 220 V fica F+F; num 220/380, fica F+N.
- **Ib:** F+N e F+F: S/V. 3F: S/(√3·V).
- **Disjuntor e seção** sugeridos por `dimensionar_condutor`.
- **Comprimento:** o informado no ajuste ou um **estimado**: caminho guloso em planta saindo do quadro
  e passando pelos pontos, × `folga_trajeto` (1,25), + `acrescimo_por_ponto_m` (1,5 m de
  descidas/subidas).
- **Queda de tensão** com esse comprimento. A carga é considerada toda na ponta, o que é conservador.

Fases:
- Número de fases do quadro: parâmetro `fases_quadro`, senão o atributo de alimentação do bloco
  (`2F+N+T`, `3F+N`, `F+N`, `MONOFÁSICO`), senão 3, com aviso.
- Balanceamento guloso: primeiro os circuitos de fase fixa; depois, do maior para o menor, cada
  circuito vai para a(s) fase(s) menos carregada(s).
- Carga por fase: F+N soma S; F+F soma S/2 em cada fase; 3F soma S/3.
- Desequilíbrio = (maior − menor) / maior. O alerta acima de 10% é critério de projeto, não da NBR 5410.
- Corrente por fase = soma aritmética das Ib (conservadora).

Demanda: só se `fator_demanda` por tipo for informado. A NBR 5410 não traz fatores de demanda: eles
vêm da norma da concessionária (CEMIG ND-5.1, Light RECON-BT, Enel...).

## NBR 5410: o que está coberto

Referência: ABNT NBR 5410:2004 (versão corrigida 2008). Os valores foram transcritos de memória da
norma e da IEC 60364-5-52, que ela reproduz. Os casos dos testes foram conferidos à mão. **Antes de
usar em projeto entregue, confira as tabelas com o seu exemplar da norma** (principalmente os itens
"média" e "baixa" abaixo).

| função | base | confiança |
|---|---|---|
| Capacidade de condução, cobre/PVC 70 °C, A1 A2 B1 B2 C, 1,5–120 mm², 2 ou 3 carregados | Tabela 36 | alta (mesmos valores da IEC 60364-5-52 B.52.2) |
| Idem, método D (enterrado) | Tabela 36, solo 2,5 K·m/W | **média**: vem com `conferir` |
| Fator de temperatura, PVC, ar e solo | Tabela 40 | alta. Entre dois valores usa o da temperatura maior |
| Fator de agrupamento, em feixe/conduto fechado | Tabela 42, linha 1 | alta. As outras linhas (camada única, bandeja) não estão implementadas |
| Condutores carregados | Tabela 46 | alta |
| Seção mínima: iluminação 1,5; força/tomadas 2,5; sinalização 0,5 mm² | 6.2.6.1.1, Tabela 47 | alta |
| Condutor de proteção | Tabela 58 | alta |
| Neutro | 6.2.6.2 | igual à fase (conservador). Redução da Tabela 48 não implementada (vem com `conferir` no 3F > 25 mm²) |
| Coordenação Ib ≤ In ≤ Iz (e I2 ≤ 1,45 Iz, automática com disjuntor NBR NM 60898) | 5.3.4.1 | alta |
| Queda de tensão: terminal 4%; total 7% (transformador próprio, da distribuidora, gerador) ou 5% (entrega em BT) | 6.2.7.1 a)–d), 6.2.7.2 | alta |
| Taxa de ocupação de eletroduto 53/31/40% | 6.2.11.1.6 | alta |
| Previsão de iluminação (100 VA até 6 m², +60 VA a cada 4 m² inteiros; ≥ 1 ponto no teto) | 9.5.2.1 | alta |
| Previsão de TUG (quantidade por cômodo; 600 VA até 3 pontos nas áreas molhadas) | 9.5.2.2 | alta. A alternativa "> 6 pontos → 600 VA até 2" é só citada |
| Equipamento > 10 A em circuito independente | 9.5.3.1 | alta |
| Tomadas de cozinha/serviço em circuitos exclusivos | 9.5.3.2 | alta (precisa do contorno do cômodo) |
| Iluminação + TUG em circuito comum na habitação (Ib ≤ 16 A) | 4.2.5.5 e exceção de 9.5.3 | regra alta; **numeração do subitem (9.5.3.3) conferida de memória** |

**Divergência do pedido:** o pedido citava "4% terminal / 7% total". A norma tem também **5% a partir do
ponto de entrega em BT** (6.2.7.1 c), que é o caso típico residencial. Esse é o padrão
(`origem_queda = "entrega_bt"`).

Fora da norma (dados de fabricante e hipóteses), sempre com `conferir` ou `hipoteses` no resultado:
- **Resistência dos condutores:** máxima a 20 °C da ABNT NBR NM 280 (IEC 60228), classes 2 e 5,
  corrigida para 70 °C com α = 0,00393/°C.
- **Fórmula da queda:** ΔV = k·I·L·(R cosφ + X senφ), com k = 2 (F+N e F+F) ou √3 (3F); X = 0,10 Ω/km
  (típico, não influi com cosφ = 1).
- **Diâmetro externo de cabo flexível 750 V** (1,5 → 3,0 mm; 2,5 → 3,7; 4 → 4,2; 6 → 4,8...): típico de
  catálogo, varia por fabricante.
- **Diâmetro interno de eletroduto rígido de PVC roscável** por DN: **aproximado (confiança baixa)**.
  Para resultado firme, informe `diametro_interno_mm` do catálogo.
- **Fator de potência padrão:** iluminação 1,0; TUG 0,8; TUE 1,0. É hipótese usual de projeto, não da
  norma, e é configurável.
- **Disjuntores padronizados:** 6 a 125 A (NBR NM 60898), lista configurável.
- **Agrupamento padrão:** 1 circuito por eletroduto, sempre com aviso. Informe `circuitos_agrupados`
  (trecho mais carregado) para ter a seção correta.

Não coberto: EPR/XLPE 90 °C (Tabela 37), alumínio, outras linhas da Tabela 42, fator de resistividade
do solo (Tabela 41), harmônicas (neutro em 3F), curto-circuito/integral de Joule, seletividade, DR e
DPS (só citados nas notas), demanda de concessionária.

## Ferramentas da IA (grupo `eletrica`)

| ferramenta | edita | retorno |
|---|---|---|
| `classificar_simbolos` | não | resumo por categoria, blocos classificados (confiança, motivo), não classificados |
| `quantitativo` | não | contagem por categoria, eletrodutos por camada/bitola (m), fiação opcional |
| `quadro_de_cargas` | não | tabela compacta (lista de linhas + colunas), totais, mensagens |
| `verificar_nbr5410` | não | resumo + itens não aprovados (status, título, detalhe, norma, handles) |
| `calcular_queda_tensao` | não | % e status frente ao limite |
| `dimensionar_condutor` | não | disjuntor, polos, seção, PE, Iz, critério determinante |
| `ocupacao_eletroduto` | não | taxa %, limite e menor DN que atende |
| `numerar_circuitos` | sim | `OpModificar` de atributo (TAG de circuito) ou de texto de origem; TEXT novo se o bloco não tem atributo |
| `inserir_quadro_de_cargas` | sim | `OpAdicionar` de LINEs e TEXTs da tabela, canto superior esquerdo no ponto dado |

A altura do texto da tabela é a altura no papel (2,5 mm) × a escala (1:50), convertida para as
unidades do desenho: 0,125 em metros, 12,5 em cm.

## API

Rotas do CONTRATO, todas com `?versao=N` opcional:
- `GET/PUT /api/eletrica/catalogo`;
- `GET/PUT /api/projetos/{id}/eletrica/simbolos`;
- `GET .../quantitativo?formato=json|csv&fiacao=true`;
- `GET .../quadro-cargas?quadro=&formato=json|csv`;
- `GET .../verificacoes`;
- `POST /api/eletrica/calcular/{queda-tensao|secao|ocupacao-eletroduto}`. O corpo é a mesma entrada
  das ferramentas `calcular_queda_tensao`, `dimensionar_condutor` e `ocupacao_eletroduto`.

Rota extra: `GET /api/eletrica/parametros`.

## Como testar

```bash
cd backend
uv run pytest -q tests/test_eletrica.py tests/test_eletrica_nbr5410.py
```

Os testes usam:
- entidades montadas à mão, em m e em cm;
- casos numéricos conferidos à mão, com as contas nos comentários;
- a amostra `amostras/sintetica/planta-eletrica.dxf`: 18 TUG, 8 pontos de luz, 7 interruptores,
  3 TUE e 1 QDC 2F+N; legenda ignorada; chuveiro 5400 W em 220 V F+F com 25 A e 4 mm²;
- o núcleo real, pela fixture `projeto` do conftest;
- a API com `TestClient`.

Na `planta-grande.dxf` (20 mil entidades, 132 quadros), a análise leva cerca de 1 s. A serialização
pelo núcleo leva de 7 a 12 s na primeira vez; depois fica em cache por versão.
