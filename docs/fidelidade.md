# Fidelidade das rotas DWG⇄DXF

Gerado em 13/12/2026 18:48 por `uv run python -m cad_ia.conversao.fidelidade` (29 arquivo(s)). DWG exportado na versão 2018.

## Rotas

| rota | disponível | versão | observação |
|---|---|---|---|
| oda | sim | ODA File Converter 27.11.0.0 | ODA File Converter (gratuito, Teigha/ODA SDK), sem tela via Qt offscreen |
| cadcraft | sim | cadcraft-cli 0.21.0 (8c0f7658a3cadea9c9b303bd1cc80b5108328bc6) | CADCraft CLI (acadrust); descarta o que não entende |
| libredwg | sim | dwg2dxf 0.15 | GNU LibreDWG (dwg2dxf/dxf2dwg); gravação de DWG experimental |

## Como ler

- **Importação** (só DWG): DWG → DXF pela rota, aberto no ezdxf e comparado com a leitura de referência pela ODA. A linha da ODA é comparada com a leitura da LibreDWG (verificação cruzada; diferenças ali podem ser da LibreDWG).
- **Exportação**: o DXF é regravado pelo ezdxf (como cada versão do CAD-IA), convertido em DWG pela rota e relido pela ODA, que é o que o AutoCAD/nanoCAD do cliente vão abrir.
- Veredito: ✅ ok · ⚠️ perdas (leves: estilo, definição de bloco não usada, XDATA, pequenas mudanças) · ❌ graves (entidades, textos, atributos, inserções ou camadas sumiram, geometria alterada em mais de 1%, unidade mudou) · 💥 a rota falhou.
- `A→B` = entidades no model space antes → depois.

## Placar por rota

| rota | etapa | arquivos | ✅ ok | ⚠️ perdas | ❌ graves | 💥 falhas | tempo total |
|---|---|---|---|---|---|---|---|
| oda | importação | 22 | 22 | 0 | 0 | 0 | 11.1 s |
| cadcraft | importação | 22 | 12 | 3 | 7 | 0 | 3.3 s |
| libredwg | importação | 22 | 22 | 0 | 0 | 0 | 1.4 s |
| oda | exportação | 29 | 29 | 0 | 0 | 0 | 13.8 s |
| cadcraft | exportação | 29 | 18 | 3 | 8 | 0 | 5.7 s |
| libredwg | exportação | 29 | 11 | 1 | 2 | 15 | 3.6 s |

## Recomendação

- Importação (DWG→DXF): **oda**.
- Exportação (DXF→DWG): **oda**.
- Cadeia sugerida (importação + exportação somadas): `CAD_IA_ROTA_DWG=oda,cadcraft,libredwg` (a primeira que não der perdas graves vence; se todas derem, fica a melhor).
- Empate em fidelidade é decidido a favor da referência (ODA), não da mais rápida: a importação da ODA é conferida pela leitura da LibreDWG, e a das outras, pela da ODA.
- Rota mais segura sempre disponível: exportar DXF e salvar como DWG no nanoCAD/AutoCAD.

Como rodar e configurar:

- Relatório: `cd backend && uv run python -m cad_ia.conversao.fidelidade ../amostras/reais` (aceita arquivos e pastas; `--rotas oda,cadcraft` limita; `--json arquivo.json` grava os dados).
- Corpus usado aqui: `amostras/sintetica/` (gerada por `gerar.py`), `amostras/corpus/` (clone de storytold/cadcraft-corpus) e `amostras/corpus-libredwg/` (DWGs do AutoCAD 2000–2018 da suíte de testes da LibreDWG). Os dois últimos ficam fora do git.
- Variáveis: `CAD_IA_ROTA_DWG` (ordem das rotas), `CAD_IA_ROTA_DWG_EXPORTAR` (só exportação), `CAD_IA_VERSAO_DWG` (2000…2018, padrão 2018), `CAD_IA_ODA`, `CAD_IA_LIBREDWG`, `CAD_IA_TIMEOUT_CONVERSAO` (s, padrão 300), `CAD_IA_VERIFICAR_CONVERSAO=0` (pula a auditoria automática), `CAD_IA_LEITOR_AUDITORIA` (rota que relê o DWG na auditoria).

Observações da avaliação (Fase 0):

- **ODA File Converter** roda sem tela com `QT_QPA_PLATFORM=offscreen`: o pacote só traz o plugin xcb, então o `libqoffscreen.so` foi copiado do wheel PyQt6-Qt6 6.9.2 (mesma série Qt 6.9 do ODA) e o `libOpenGL.so.0` foi extraído do .deb `libopengl0` (sem instalar). Instalação (sem sudo): `bash backend/src/cad_ia/conversao/instalar_ferramentas.sh oda`.
- **CADCraft CLI** descarta o que não entende (ex.: MLEADER) e às vezes reescreve polilinhas; só grava DWG 2018.
- **LibreDWG 0.15** compilada de fonte (`ferramentas/libredwg/`); a gravação de DWG ainda é marcada como experimental pelo projeto.
- **acadrust com patches** (Limpar DWG) não foi avaliada: exige instalar Rust/cargo e a ODA já cobre as duas direções sem perdas nos testes.

## Resultados por arquivo

| arquivo | entidades | importação oda | importação cadcraft | importação libredwg | exportação oda | exportação cadcraft | exportação libredwg |
|---|---|---|---|---|---|---|---|
| `planta-eletrica.dwg` (DWG) | 259 | ✅ ok · 259→259 · 0.3 s | ✅ ok · 259→259 · 0.1 s | ✅ ok · 259→259 · 0.0 s | ✅ ok · 259→259 · 0.3 s | ✅ ok · 259→259 · 0.1 s | ✅ ok · 259→259 · 0.0 s |
| `planta-eletrica.dxf` (DXF) | 259 | DXF: ezdxf direto |  |  | ✅ ok · 259→259 · 0.3 s | ✅ ok · 259→259 · 0.1 s | ✅ ok · 259→259 · 0.0 s |
| `planta-grande.dxf` (DXF) | 20171 | DXF: ezdxf direto |  |  | ✅ ok · 20171→20171 · 1.6 s | ✅ ok · 20171→20171 · 1.7 s | ✅ ok · 20171→20171 · 1.4 s |
| `planta-recursos.dwg` (DWG) | 269 | ✅ ok · 269→269 · 0.3 s | ✅ ok · 269→269 · 0.1 s | ✅ ok · 269→269 · 0.0 s | ✅ ok · 269→269 · 0.4 s | ✅ ok · 269→269 · 0.1 s | 💥 falhou (0.0 s) |
| `planta-recursos.dxf` (DXF) | 269 | DXF: ezdxf direto |  |  | ✅ ok · 269→269 · 0.4 s | ✅ ok · 269→269 · 0.1 s | 💥 falhou (0.0 s) |
| `sample-bracket.dwg` (DWG) | 46 | ✅ ok · 46→46 · 0.3 s | ✅ ok · 46→46 · 0.1 s | ✅ ok · 46→46 · 0.0 s | ✅ ok · 46→46 · 0.4 s | ✅ ok · 46→46 · 0.1 s | ✅ ok · 46→46 · 0.0 s |
| `sample-bracket.dxf` (DXF) | 46 | DXF: ezdxf direto |  |  | ✅ ok · 46→46 · 0.4 s | ✅ ok · 46→46 · 0.1 s | ✅ ok · 46→46 · 0.0 s |
| `sample-floorplan.dwg` (DWG) | 16 | ✅ ok · 16→16 · 0.4 s | ✅ ok · 16→16 · 0.1 s | ✅ ok · 16→16 · 0.0 s | ✅ ok · 16→16 · 0.4 s | ✅ ok · 16→16 · 0.1 s | ✅ ok · 16→16 · 0.0 s |
| `sample-floorplan.dxf` (DXF) | 16 | DXF: ezdxf direto |  |  | ✅ ok · 16→16 · 0.4 s | ✅ ok · 16→16 · 0.1 s | ✅ ok · 16→16 · 0.0 s |
| `2000_PolyLine2D.dxf` (DXF) | 0 | DXF: ezdxf direto |  |  | ✅ ok · 0→0 · 0.4 s | ✅ ok · 0→0 · 0.1 s | 💥 falhou (0.0 s) |
| `2000_TS1.dwg` (DWG) | 33 | ✅ ok · 33→33 · 0.5 s | ❌ graves · 33→38 · 0.2 s | ✅ ok · 33→33 · 0.1 s | ✅ ok · 33→33 · 0.5 s | ❌ graves · 33→38 · 0.1 s | 💥 falhou (0.1 s) |
| `2004_material.dwg` (DWG) | 1 | ✅ ok · 1→1 · 0.7 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.4 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.0 s |
| `2007_ATMOS-DC22S.dwg` (DWG) | 60 | ✅ ok · 60→60 · 0.6 s | ⚠️ perdas · 60→60 · 0.2 s | ✅ ok · 60→60 · 0.1 s | ✅ ok · 60→60 · 0.5 s | ⚠️ perdas · 60→60 · 0.2 s | 💥 falhou (0.1 s) |
| `2010_Constraints.dwg` (DWG) | 2 | ✅ ok · 2→2 · 0.4 s | ✅ ok · 2→2 · 0.1 s | ✅ ok · 2→2 · 0.0 s | ✅ ok · 2→2 · 0.4 s | ✅ ok · 2→2 · 0.1 s | 💥 falhou (0.0 s) |
| `2010_Leader.dwg` (DWG) | 12 | ✅ ok · 12→12 · 0.5 s | ⚠️ perdas · 12→12 · 0.1 s | ✅ ok · 12→12 · 0.0 s | ✅ ok · 12→12 · 0.4 s | ⚠️ perdas · 12→12 · 0.1 s | ⚠️ perdas · 12→12 · 0.0 s |
| `2013_Multiline.dwg` (DWG) | 1 | ✅ ok · 1→1 · 0.4 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.0 s | ✅ ok · 1→1 · 0.3 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.0 s |
| `2013_Text.dwg` (DWG) | 1 | ✅ ok · 1→1 · 0.4 s | ✅ ok · 1→1 · 0.1 s | ✅ ok · 1→1 · 0.0 s | ✅ ok · 1→1 · 0.4 s | ✅ ok · 1→1 · 0.1 s | ❌ graves · 1→1 · 0.0 s |
| `2013_gh44-error.dwg` (DWG) | 196 | ✅ ok · 196→196 · 1.3 s | ⚠️ perdas · 196→196 · 0.7 s | ✅ ok · 196→196 · 0.3 s | ✅ ok · 196→196 · 1.2 s | ⚠️ perdas · 196→196 · 0.7 s | 💥 falhou (0.6 s) |
| `2018_Dynblocks.dwg` (DWG) | 117 | ✅ ok · 117→117 · 1.6 s | ✅ ok · 117→117 · 0.9 s | ✅ ok · 117→117 · 0.5 s | ✅ ok · 117→117 · 1.3 s | ✅ ok · 117→117 · 1.3 s | 💥 falhou (0.7 s) |
| `2018_Text.dwg` (DWG) | 1 | ✅ ok · 1→1 · 0.3 s | ✅ ok · 1→1 · 0.0 s | ✅ ok · 1→1 · 0.0 s | ✅ ok · 1→1 · 0.3 s | ✅ ok · 1→1 · 0.0 s | ❌ graves · 1→1 · 0.0 s |
| `2018_acad_proxy_entity.dxf` (DXF) | 1 | DXF: ezdxf direto |  |  | ✅ ok · 1→1 · 0.3 s | ❌ graves · 1→0 · 0.0 s | 💥 falhou (0.0 s) |
| `example_2000.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→69 · 0.1 s | ✅ ok · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `example_2004.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→69 · 0.1 s | ✅ ok · 68→68 · 0.0 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `example_2007.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `example_2010.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.0 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `example_2013.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.0 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `example_2018.dwg` (DWG) | 68 | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.1 s | ✅ ok · 68→68 · 0.4 s | ❌ graves · 68→68 · 0.1 s | 💥 falhou (0.1 s) |
| `sample_2000.dwg` (DWG) | 6 | ✅ ok · 6→6 · 0.3 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.3 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.0 s |
| `sample_2018.dwg` (DWG) | 6 | ✅ ok · 6→6 · 0.3 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.3 s | ✅ ok · 6→6 · 0.0 s | ✅ ok · 6→6 · 0.0 s |

## Detalhes das perdas

### `planta-recursos.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-1_26j8qs/entrada/desenho.dwg" : |   Object improperly read: <AcDbSpline> (2E8) |  Previous error: Object improperly read

### `planta-recursos.dxf`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): ODA Warning: Invalid Layer | AcDbViewport(302) | OdError thrown during readFile of drawing "/tmp/cadia-oda-156rsyhk/entrada/desenho.dwg" : |   Object improperly read

### `2000_PolyLine2D.dxf`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): AcDbLinetypeTableRecord(15) | OdError thrown during readFile of drawing "/tmp/cadia-oda-s7tekrn7/entrada/desenho.dwg" : |   Object improperly read: <CDocDataContainer> (366) |  Previous error: Object improperly read

### `2000_TS1.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (33 → 38 entidades no model space). 1 perda(s) grave(s): entidades LWPOLYLINE.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1015)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | entidades | LWPOLYLINE | 3 | 2 | 1 entidade(s) LWPOLYLINE sumiram |
| info | entidades | 3DFACE | 1 | 7 | 6 a mais |
| info | entidades | POLYLINE | 1 | 0 | convertido de/para LWPOLYLINE (equivalente) |
| info | xdata | ACAD | 6 | 5 | 1 entidade(s) perderam dados estendidos (XDATA) de ACAD |

### `2000_TS1.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (33 → 38 entidades no model space). 1 perda(s) grave(s): entidades LWPOLYLINE.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | entidades | LWPOLYLINE | 3 | 2 | 1 entidade(s) LWPOLYLINE sumiram |
| info | entidades | 3DFACE | 1 | 7 | 6 a mais |
| info | entidades | POLYLINE | 1 | 0 | convertido de/para LWPOLYLINE (equivalente) |
| info | xdata | ACAD | 6 | 4 | 2 entidade(s) perderam dados estendidos (XDATA) de ACAD |

### `2000_TS1.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): AcDb3dSolid(21D) | OdError thrown during readFile of drawing "/tmp/cadia-oda-ow0qomzp/entrada/desenho.dwg" : |   Object improperly read: <AcDbSpline> (225) |  Previous error: Object improperly read

### `2007_ATMOS-DC22S.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas**. Perdas (60 → 60 entidades no model space). 1 perda(s) leve(s).

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1021)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | extensao | model space | (1683.039, 70.000)–(1683.039, 467.000) | (1683.039, 70.000)–(1721.599, 467.000) | extensão mudou 9.7% da diagonal |

### `2007_ATMOS-DC22S.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas**. Perdas (60 → 60 entidades no model space). 1 perda(s) leve(s).

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | extensao | model space | (1683.039, 70.000)–(1683.039, 467.000) | (1683.039, 70.000)–(1721.599, 467.000) | extensão mudou 9.7% da diagonal |

### `2007_ATMOS-DC22S.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-r76jxcme/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (352) |  Previous error: Object improperly read

### `2010_Constraints.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-aadt5ev1/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (3E2) |  Previous error: Object improperly read

### `2010_Leader.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas**. Perdas (12 → 12 entidades no model space). 1 perda(s) leve(s).

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1024)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | xdata | ACADANNOTATIVE | 1 | 0 | 1 entidade(s) perderam dados estendidos (XDATA) de ACADANNOTATIVE |

### `2010_Leader.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas**. Perdas (12 → 12 entidades no model space). 1 perda(s) leve(s).

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | xdata | ACADANNOTATIVE | 1 | 0 | 1 entidade(s) perderam dados estendidos (XDATA) de ACADANNOTATIVE |

### `2010_Leader.dwg`: exportação por libredwg (comparado com relido por oda)

**Veredito: perdas**. Perdas (12 → 12 entidades no model space). 1 perda(s) leve(s).

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-libredwg.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | extensao | model space | (9.574, 2.198)–(33.066, 18.212) | (9.574, 2.198)–(33.066, 17.563) | extensão mudou 2.3% da diagonal |

### `2013_Text.dwg`: exportação por libredwg (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (1 → 1 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-libredwg.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 1 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: MTEXT 1 |
| info | extensao | model space | (7.333, 13.854)–(18.488, 14.116) | (-16.967, -2395.726)–(4564.104, 34.585) | extensão mudou 40737.9% da diagonal |

### `2013_gh44-error.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas**. Perdas (196 → 196 entidades no model space). 1 perda(s) leve(s).

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1027)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | xdata | ACADANNOTATIVE | 53 | 0 | 53 entidade(s) perderam dados estendidos (XDATA) de ACADANNOTATIVE |
| info | xdata | ACAD | 53 | 0 | 53 entidade(s) perderam dados estendidos (XDATA) de ACAD |

### `2013_gh44-error.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas**. Perdas (196 → 196 entidades no model space). 1 perda(s) leve(s).

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| perda | xdata | ACADANNOTATIVE | 53 | 0 | 53 entidade(s) perderam dados estendidos (XDATA) de ACADANNOTATIVE |

### `2013_gh44-error.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-wfxqhb68/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (7433) |  Previous error: Object improperly read

### `2018_Dynblocks.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-umtkw9ib/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (C567) |  Previous error: Object improperly read

### `2018_Text.dwg`: exportação por libredwg (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (1 → 1 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-libredwg.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 1 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: MTEXT 1 |
| info | extensao | model space | (7.333, 13.854)–(18.488, 14.116) | (-16.967, -2395.726)–(4564.104, 34.585) | extensão mudou 40737.9% da diagonal |

### `2018_acad_proxy_entity.dxf`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (1 → 0 entidades no model space). 2 perda(s) grave(s): entidades ACAD_PROXY_ENTITY; camadas 0.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1021)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | entidades | ACAD_PROXY_ENTITY | 1 | 0 | 1 entidade(s) ACAD_PROXY_ENTITY sumiram |
| grave | camadas | 0 | 1 | 0 | 1 entidade(s) a menos na camada |

### `2018_acad_proxy_entity.dxf`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-ufx82zde/entrada/desenho.dwg" : |   .dwg file needs recovery

### `example_2000.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 69 entidades no model space). 2 perda(s) grave(s): entidades MLEADER; geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1015)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | entidades | MLEADER | 1 | 0 | 1 entidade(s) MLEADER sumiram |
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |
| info | entidades | LEADER | 0 | 1 | 1 a mais |
| info | entidades | MTEXT | 1 | 2 | 1 a mais |
| info | entidades | MULTILEADER | 1 | 0 | convertido de/para MLEADER (equivalente) |

### `example_2000.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2000.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-_10rv8qn/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read

### `example_2004.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 69 entidades no model space). 2 perda(s) grave(s): entidades MLEADER; geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1018)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | entidades | MLEADER | 1 | 0 | 1 entidade(s) MLEADER sumiram |
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |
| info | entidades | LEADER | 0 | 1 | 1 a mais |
| info | entidades | MTEXT | 1 | 2 | 1 a mais |
| info | entidades | MULTILEADER | 1 | 0 | convertido de/para MLEADER (equivalente) |

### `example_2004.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2004.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-iyj6urmu/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read

### `example_2007.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1021)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2007.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2007.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-aoo49z1x/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read

### `example_2010.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1024)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2010.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2010.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-d_my2yuk/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read

### `example_2013.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1027)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2013.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2013.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-1ou5gq5g/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read

### `example_2018.dwg`: importação por cadcraft (comparado com oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `referencia.dxf` (lido por ezdxf via oda, AC1032)
- B: `imp-cadcraft.dxf` (lido por ezdxf, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2018.dwg`: exportação por cadcraft (comparado com relido por oda)

**Veredito: perdas graves**. Perdas graves (68 → 68 entidades no model space). 1 perda(s) grave(s): geometria entidades alteradas.

- A: `regravado-ezdxf.dxf` (lido por ezdxf, AC1032)
- B: `exp-cadcraft.dwg` (lido por ezdxf via oda, AC1032)

| gravidade | categoria | item | antes | depois | detalhe |
|---|---|---|---|---|---|
| grave | geometria | entidades alteradas | 68 | 1 | 1 entidade(s) com geometria, camada ou texto diferente: LWPOLYLINE 1 |

### `example_2018.dwg`: exportação por libredwg (comparado com relido por oda)

Falhou: DWG gerado, mas a oda não conseguiu lê-lo: ODA não gerou o arquivo (código 0): ODA (.err): OdError thrown during readFile of drawing "/tmp/cadia-oda-acbg9exg/entrada/desenho.dwg" : |   Object improperly read: <AcDbProxyObject> (2E0) |  Previous error: Object improperly read
