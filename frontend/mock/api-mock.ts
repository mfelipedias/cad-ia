// API simulada para `npm run dev:mock` (só desenvolvimento; nunca entra no build).
// Segue docs/contrato.md. Estado em memória; some ao reiniciar o Vite.
import { existsSync, readFileSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Plugin } from "vite";
import { ErroMock, FERRAMENTAS, type LayoutMock, type TabelasMock, chamarFerramenta, semearLayouts, semearTabelas, snap, svgLayout } from "./mock-cad.ts";

const AQUI = dirname(fileURLToPath(import.meta.url));
const AMOSTRA_OFICIAL = resolve(AQUI, "../../amostras/sintetica/planta-eletrica.dxf");
const AMOSTRA_GRANDE = resolve(AQUI, "../../amostras/sintetica/planta-grande.dxf");

type J = Record<string, any>;

interface ProjetoMock {
  projeto: J;
  dxf: Buffer;
  fixture: J | null;
  versoes: J[];
  propostas: Map<string, J>;
  conversa: J[];
  layouts?: LayoutMock[];
  tabelas?: TabelasMock;
  modelos?: { feitos: J[]; sugeridos: J[]; ativos: Record<string, string> };
  mapa?: { mapa: J; lendo: number };
}

const projetos = new Map<string, ProjetoMock>();
const propostas = new Map<string, J>(); // pid -> proposta (global)
const pedidos = new Map<string, { pedido: J; eventos: { tipo: string; dados: J }[]; ouvintes: Set<ServerResponse> }>();

const id = () => Math.random().toString(16).slice(2, 14).padEnd(12, "0");
const agora = () => new Date().toISOString();
const atraso = (ms: number) => new Promise((r) => setTimeout(r, ms));

function semear() {
  const dxf = readFileSync(resolve(AQUI, "planta-exemplo.dxf"));
  const fixture = JSON.parse(readFileSync(resolve(AQUI, "planta-exemplo.json"), "utf8"));
  const pid = "a1b2c3d4e5f6";
  const criado = new Date(Date.now() - 86400e3 * 3).toISOString();
  projetos.set(pid, {
    projeto: {
      id: pid, nome: "Residência Silva — elétrica", criado_em: criado, formato_original: "dwg",
      arquivo_original: "RES-SILVA-ELE-R02.dwg", versao_atual: 2, unidades: "mm", extensao: fixture.extensao,
      avisos_importacao: ["2 entidades PROXY descartadas na conversão (camada ARQ-MOBILIARIO)."],
    },
    dxf, fixture,
    versoes: [
      { numero: 1, criada_em: criado, descricao: "Importação de RES-SILVA-ELE-R02.dwg", proposta_id: null },
      { numero: 2, criada_em: new Date(Date.now() - 86400e3).toISOString(), descricao: "Tomadas da cozinha no circuito 4", proposta_id: "p0" },
    ],
    propostas: new Map(),
    conversa: [
      { tipo: "pedido", em: new Date(Date.now() - 86400e3 - 60e3).toISOString(), texto: "Passa as tomadas da cozinha pro circuito 4", marcacoes: 1 },
      { tipo: "resposta", em: new Date(Date.now() - 86400e3 - 30e3).toISOString(), texto: "Troquei o CIRCUITO de 3 tomadas TUG da cozinha para 4. A TUE do forno continua no 6." },
      { tipo: "proposta", em: new Date(Date.now() - 86400e3 - 29e3).toISOString(), proposta_id: "p0", descricao: "Tomadas da cozinha no circuito 4", status: "aceita" },
    ],
  });
  propostas.set("p0", {
    id: "p0", projeto_id: pid, versao_base: 1, descricao: "Tomadas da cozinha no circuito 4", status: "aceita",
    criada_em: new Date(Date.now() - 86400e3).toISOString(), operacoes: [], previa: { adicionadas: [], removidas: [], modificadas: [], caixa: null },
    avisos: [], pedido_id: null, versao_resultante: 2,
  });
  projetos.get(pid)!.propostas.set("p0", propostas.get("p0")!);
  if (existsSync(AMOSTRA_OFICIAL)) {
    const pid2 = "f6e5d4c3b2a1";
    projetos.set(pid2, {
      projeto: {
        id: pid2, nome: "Amostra sintética do backend", criado_em: agora(), formato_original: "dxf",
        arquivo_original: "planta-eletrica.dxf", versao_atual: 1, unidades: null, extensao: null, avisos_importacao: [],
      },
      dxf: readFileSync(AMOSTRA_OFICIAL), fixture: null,
      versoes: [{ numero: 1, criada_em: agora(), descricao: "Importação de planta-eletrica.dxf", proposta_id: null }],
      propostas: new Map(), conversa: [],
    });
  }
  if (existsSync(AMOSTRA_GRANDE)) {
    const pid3 = "0a0b0c0d0e0f";
    projetos.set(pid3, {
      projeto: {
        id: pid3, nome: "Planta grande (teste de desempenho)", criado_em: new Date(Date.now() - 3600e3).toISOString(),
        formato_original: "dxf", arquivo_original: "planta-grande.dxf", versao_atual: 1, unidades: "m", extensao: null, avisos_importacao: [],
      },
      dxf: readFileSync(AMOSTRA_GRANDE), fixture: null,
      versoes: [{ numero: 1, criada_em: agora(), descricao: "Importação de planta-grande.dxf", proposta_id: null }],
      propostas: new Map(), conversa: [],
    });
  }
}

function json(res: ServerResponse, corpo: unknown, status = 200) {
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.end(JSON.stringify(corpo));
}

function erro(res: ServerResponse, status: number, detail: string) {
  json(res, { detail }, status);
}

async function lerCorpo(req: IncomingMessage): Promise<Buffer> {
  const partes: Buffer[] = [];
  for await (const c of req) partes.push(c as Buffer);
  return Buffer.concat(partes);
}

function multipart(corpo: Buffer, tipo: string): Record<string, { nome?: string; dados: Buffer }> {
  const m = /boundary=(?:"([^"]+)"|([^;]+))/.exec(tipo);
  const out: Record<string, { nome?: string; dados: Buffer }> = {};
  if (!m) return out;
  const fronteira = Buffer.from("--" + (m[1] || m[2]));
  let i = corpo.indexOf(fronteira);
  while (i >= 0) {
    const ini = i + fronteira.length + 2;
    const prox = corpo.indexOf(fronteira, ini);
    if (prox < 0) break;
    const parte = corpo.subarray(ini, prox - 2);
    const sep = parte.indexOf("\r\n\r\n");
    const cab = parte.subarray(0, sep).toString("utf8");
    const nome = /name="([^"]+)"/.exec(cab)?.[1];
    const arq = /filename="([^"]*)"/.exec(cab)?.[1];
    if (nome) out[nome] = { nome: arq, dados: parte.subarray(sep + 4) };
    i = prox;
  }
  return out;
}

// ------------------------------------------------------------------ "IA" de mentira

function caixaDe(cs: (J | null | undefined)[]): J | null {
  const v = cs.filter(Boolean) as J[];
  if (!v.length) return null;
  return {
    x0: Math.min(...v.map((c) => c.x0)), y0: Math.min(...v.map((c) => c.y0)),
    x1: Math.max(...v.map((c) => c.x1)), y1: Math.max(...v.map((c) => c.y1)),
  };
}

function caixaMarcacoes(ms: J[]): J | null {
  const pts = ms.flatMap((m) => m.pontos as [number, number][]);
  if (!pts.length) return null;
  return {
    x0: Math.min(...pts.map((p) => p[0])), y0: Math.min(...pts.map((p) => p[1])),
    x1: Math.max(...pts.map((p) => p[0])), y1: Math.max(...pts.map((p) => p[1])),
  };
}

function montarProposta(pm: ProjetoMock, pedido: J): J {
  const texto: string = (pedido.texto || "").toLowerCase();
  const marcs: J[] = pedido.marcacoes || [];
  const regiao = caixaMarcacoes(marcs) || pedido.regiao;
  const adicionadas: J[] = [], removidas: J[] = [], modificadas: J[] = [];
  const ents: J[] = pm.fixture?.entidades || [];
  let inserts = ents.filter((e) => e.tipo === "INSERT" && e.bloco?.nome?.startsWith("TOMADA"));
  if (regiao) {
    const folga = Math.max(regiao.x1 - regiao.x0, regiao.y1 - regiao.y0) * 0.2 + 300;
    const dentro = inserts.filter((e) => {
      const [x, y] = e.geometria.ponto;
      return x >= regiao.x0 - folga && x <= regiao.x1 + folga && y >= regiao.y0 - folga && y <= regiao.y1 + folga;
    });
    if (dentro.length) inserts = dentro;
    else {
      const cx = (regiao.x0 + regiao.x1) / 2, cy = (regiao.y0 + regiao.y1) / 2;
      inserts = inserts.sort((a, b) => Math.hypot(a.geometria.ponto[0] - cx, a.geometria.ponto[1] - cy) - Math.hypot(b.geometria.ponto[0] - cx, b.geometria.ponto[1] - cy)).slice(0, 3);
    }
  } else inserts = inserts.slice(0, 3);

  const circ = /circuito\s*(\d+)/.exec(texto)?.[1] ?? "5";
  if (/remov|tira|apag|exclu/.test(texto)) {
    removidas.push(...inserts.slice(0, 2));
  } else if (inserts.length) {
    for (const e of inserts.slice(0, 4)) {
      modificadas.push({ antes: e, depois: { ...e, bloco: { ...e.bloco, atributos: { ...e.bloco.atributos, CIRCUITO: circ } } } });
    }
  }
  // seta/caneta viram eletroduto novo; nota de texto vira TEXT
  let n = 1;
  for (const m of marcs) {
    if ((m.tipo === "seta" || m.tipo === "livre") && m.pontos.length >= 2) {
      const pts = m.tipo === "seta" ? m.pontos : m.pontos.filter((_: unknown, i: number) => i % 3 === 0 || i === m.pontos.length - 1);
      adicionadas.push({
        handle: `novo-${n++}`, tipo: "LWPOLYLINE", camada: "ELE-ELETRODUTOS", cor: 256, caixa: caixaMarcacoes([m]),
        geometria: { pontos: pts, fechada: false }, bloco: null,
      });
    }
  }
  if (/eletroduto|passa/.test(texto) && !adicionadas.length && regiao) {
    adicionadas.push({
      handle: `novo-${n++}`, tipo: "LWPOLYLINE", camada: "ELE-ELETRODUTOS", cor: 256, caixa: regiao,
      geometria: { pontos: [[regiao.x0, regiao.y0], [regiao.x1, regiao.y0], [regiao.x1, regiao.y1]], fechada: false }, bloco: null,
    });
  }
  if (regiao && /tomada nova|adiciona|inclu|coloca/.test(texto)) {
    const p = [(regiao.x0 + regiao.x1) / 2, (regiao.y0 + regiao.y1) / 2];
    adicionadas.push({
      handle: `novo-${n++}`, tipo: "INSERT", camada: "ELE-TOMADAS", cor: 256,
      caixa: { x0: p[0] - 100, y0: p[1] - 60, x1: p[0] + 100, y1: p[1] + 170 },
      geometria: { ponto: p }, bloco: { nome: "TOMADA_TUG", atributos: { CIRCUITO: circ, POT: "100VA" }, escala: [1, 1, 1], rotacao: 0 },
    });
    const pt = [p[0] + 140, p[1] - 160];
    adicionadas.push({
      handle: `novo-${n++}`, tipo: "TEXT", camada: "ELE-TEXTOS", cor: 256, caixa: null,
      geometria: { ponto: pt, texto: `${circ} - 100VA`, altura: 90, rotacao: 0, estilo: "Standard" }, bloco: null,
    });
  }
  const caixa = caixaDe([...adicionadas.map((e) => e.caixa), ...removidas.map((e) => e.caixa), ...modificadas.map((m) => m.depois.caixa)]);
  const ops: J[] = [
    ...adicionadas.map((e) => ({ op: "adicionar", entidade: { tipo: e.tipo, camada: e.camada, geometria: e.geometria, bloco: e.bloco } })),
    ...removidas.map((e) => ({ op: "remover", handle: e.handle })),
    ...modificadas.map((m) => ({ op: "modificar", handle: m.antes.handle, alteracoes: { atributos: { CIRCUITO: circ } } })),
  ];
  const partes = [];
  if (modificadas.length) partes.push(`${modificadas.length} tomada(s) para o circuito ${circ}`);
  if (removidas.length) partes.push(`remove ${removidas.length} tomada(s)`);
  if (adicionadas.length) partes.push(`${adicionadas.length} entidade(s) nova(s)`);
  return {
    id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual,
    descricao: partes.join("; ") || "Nada a alterar", status: ops.length ? "pendente" : "rascunho",
    criada_em: agora(), operacoes: ops, previa: { adicionadas, removidas, modificadas, caixa },
    avisos: removidas.length ? ["Conferir o quadro de cargas: o circuito perde pontos."] : [],
    pedido_id: pedido.id, versao_resultante: null,
  };
}

function selecionarMock(pm: ProjetoMock, corpo: J): J[] | string {
  const mc = corpo.marcacao;
  if (mc && (mc.tipo === "seta" || mc.tipo === "texto")) return `a marcação '${mc.tipo}' não delimita uma área (use retângulo, círculo, caneta ou nuvem)`;
  let area = corpo.caixa ?? (mc ? caixaMarcacoes([mc]) : null);
  if (mc?.tipo === "circulo" && mc.pontos.length >= 2) {
    const [c, b] = mc.pontos, r = Math.hypot(b[0] - c[0], b[1] - c[1]);
    area = { x0: c[0] - r, y0: c[1] - r, x1: c[0] + r, y1: c[1] + r };
  }
  if (!area) return "informe a área: marcação, caixa ou polígono";
  const a = { x0: Math.min(area.x0, area.x1), y0: Math.min(area.y0, area.y1), x1: Math.max(area.x0, area.x1), y1: Math.max(area.y0, area.y1) };
  const janela = (corpo.modo ?? "janela") === "janela";
  return (pm.fixture?.entidades || []).filter((e: J) => {
    const c = e.caixa;
    if (!c) return false;
    return janela ? c.x0 >= a.x0 && c.x1 <= a.x1 && c.y0 >= a.y0 && c.y1 <= a.y1 : c.x1 >= a.x0 && c.x0 <= a.x1 && c.y1 >= a.y0 && c.y0 <= a.y1;
  });
}

function resumo(ents: J[]) {
  const por_tipo: Record<string, number> = {}, por_camada: Record<string, number> = {};
  for (const e of ents) { por_tipo[e.tipo] = (por_tipo[e.tipo] || 0) + 1; por_camada[e.camada] = (por_camada[e.camada] || 0) + 1; }
  return { handles: ents.map((e) => e.handle), total: ents.length, por_tipo, por_camada };
}

function emitir(pid: string, tipo: string, dados: J) {
  const p = pedidos.get(pid);
  if (!p) return;
  p.eventos.push({ tipo, dados });
  for (const r of p.ouvintes) r.write(`event: ${tipo}\ndata: ${JSON.stringify(dados)}\n\n`);
  if (tipo === "fim") for (const r of p.ouvintes) r.end();
}

async function rodarPedido(pm: ProjetoMock, pedidoId: string) {
  const reg = pedidos.get(pedidoId)!;
  const ped = reg.pedido;
  const cancelado = () => ped.status === "cancelado";
  const passos: [number, string, J][] = [
    [400, "status", { texto: "Lendo a região marcada" }],
    [700, "ferramenta", { nome: "consultar_regiao", argumentos: { x0: 0 }, resumo: "38 entidades na região (12 tomadas, 5 eletrodutos)" }],
    [600, "ferramenta", { nome: "ver_regiao", argumentos: {}, resumo: "recorte de 1600 px com as suas marcações" }],
    [500, "pensamento", { texto: "As tomadas marcadas estão no circuito 3; o pedido é mudar o atributo CIRCUITO." }],
    [700, "ferramenta", { nome: "alterar_atributos", argumentos: {}, resumo: "CIRCUITO alterado em 3 blocos TOMADA_TUG" }],
    [500, "ferramenta", { nome: "ver_rascunho", argumentos: {}, resumo: "3 modificações, nenhum conflito" }],
  ];
  for (const [ms, tipo, dados] of passos) {
    await atraso(ms);
    if (cancelado()) { emitir(pedidoId, "fim", { status: "cancelado" }); return; }
    emitir(pedidoId, tipo, dados);
  }
  if (/erro/.test(ped.texto.toLowerCase())) {
    ped.status = "erro"; ped.erro = "O provedor local não respondeu em 60 s.";
    emitir(pedidoId, "erro", { texto: ped.erro });
    emitir(pedidoId, "fim", { status: "erro" });
    return;
  }
  const prop = montarProposta(pm, ped);
  if (ped.proposta_id && propostas.get(ped.proposta_id)?.status === "pendente") {
    propostas.get(ped.proposta_id)!.status = "obsoleta";
  }
  propostas.set(prop.id, prop);
  pm.propostas.set(prop.id, prop);
  const resposta = prop.operacoes.length
    ? `Preparei a proposta: ${prop.descricao}. Confira na planta: verde entra, vermelho sai, amarelo muda.`
    : "Não encontrei o que alterar na região marcada. Pode marcar de novo, mais perto das tomadas?";
  for (const pedaco of resposta.match(/.{1,40}(\s|$)/g) || [resposta]) {
    await atraso(120);
    emitir(pedidoId, "mensagem", { texto: pedaco, parcial: true });
  }
  ped.resposta = resposta;
  ped.proposta_id = prop.operacoes.length ? prop.id : null;
  pm.conversa.push({ tipo: "resposta", em: agora(), pedido_id: ped.id, texto: resposta });
  if (prop.operacoes.length) {
    pm.conversa.push({ tipo: "proposta", em: agora(), pedido_id: ped.id, proposta_id: prop.id, descricao: prop.descricao });
    emitir(pedidoId, "proposta", { proposta_id: prop.id });
  }
  ped.status = "concluido";
  // consumo simulado, no formato do backend (custo só vem do Claude)
  ped.uso = { entrada: 41200 + Math.round(Math.random() * 9000), entrada_cache: 12800, saida: 1730, chamadas_modelo: 3,
    ...(String(ped.provedor || "").includes("claude") ? { custo_usd: 0.0712 } : {}) };
  emitir(pedidoId, "fim", { status: "concluido", uso: ped.uso });
}


function modeloBase(id_: string, classe: string, tipo: string, nome: string, origem: string, extra: J): J {
  return { classe, id: id_, tipo, nome, descricao: "", ocorrencias: 0, origem, origem_modelo: "projeto", versao_definicao: 2,
    situacao: "ok", ativo: false, caixa_origem: null, avisos: [], ...extra };
}

const PROGRAMA_MOCK: { id: string; tipo: string; nome: string; descricao: string; classe: string }[] = [
  { id: "prog:tomada_baixa", tipo: "tomada_tug", nome: "Tomada baixa (TUG)", classe: "simbolo", descricao: "Tomada de uso geral a baixa altura (cerca de 0,30 m do piso)." },
  { id: "prog:tomada_alta", tipo: "tomada_tug", nome: "Tomada alta (TUG)", classe: "simbolo", descricao: "Tomada de uso geral alta (cerca de 2,00 m)." },
  { id: "prog:quadro_distribuicao", tipo: "quadro", nome: "Quadro de distribuição", classe: "simbolo", descricao: "Quadro de distribuição de circuitos (retângulo cheio)." },
  { id: "prog:eletroduto_piso", tipo: "eletroduto", nome: "Eletroduto embutido no piso", classe: "percurso", descricao: "Eletroduto embutido no piso (linha tracejada)." },
];
const SVG_MOCK = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="-0.6 -0.6 1.2 1.2" width="96" height="96"><polygon points="-0.4,0.3 0.4,0.3 0,-0.39" fill="none" stroke="#1f2937" stroke-width="0.045"/><line x1="0" y1="0.3" x2="0" y2="0.5" stroke="#1f2937" stroke-width="0.045"/></svg>';

function modelosDoPrograma(st: NonNullable<ProjetoMock["modelos"]>): J[] {
  return PROGRAMA_MOCK.map((x) => modeloBase(x.id, x.classe, x.tipo, x.nome, "confirmado", {
    descricao: x.descricao, origem_modelo: "programa", biblioteca_id: x.id, miniatura: `/api/biblioteca/${x.id.slice(5)}/miniatura.svg`, no_desenho: false,
    ativo: st.ativos[x.tipo] === x.id, ...(x.classe === "simbolo"
      ? { bloco: "CADIA_X", camada: "ELE-TOMADAS", escala: [0.2, 0.2, 0.2], rotacao: 0, atributos: {} }
      : { largura: 0, variantes: {}, tampa: "aberta", cantos: "vivo", perfil: [{ fator: 0, camada: "ELE-ELETRODUTO-PISO", tipo_linha: "CADIA_TRACEJADA", cor: 6 }] }),
  }));
}

function semearModelos(): NonNullable<ProjetoMock["modelos"]> {
  return {
    feitos: [modeloBase("m1", "simbolo", "tomada_tug", "Tomada baixa 2P+T", "manual", {
      descricao: "Tomada de uso geral a 30 cm", ocorrencias: 18, bloco: "TOMADA_TUG", camada: "ELE-TOMADA", escala: [1, 1, 1], rotacao: 0,
      atributos: { CIRCUITO: { exemplo: "3", formato: "inteiro", constante: false }, POT: { exemplo: "100VA", formato: "numero_unidade", unidade: "VA", constante: true } },
    })],
    sugeridos: [
      modeloBase("s1", "simbolo", "interruptor_simples", "Interruptor simples", "sugerido", {
        ocorrencias: 7, bloco: "INTERRUPTOR", camada: "ELE-INTERRUPTOR", escala: [1, 1, 1], rotacao: 0, atributos: { COMANDO: { exemplo: "a", formato: "letra", constante: false } },
      }),
      modeloBase("p1", "percurso", "eletrocalha", "Eletrocalha", "sugerido", {
        ocorrencias: 6, largura: 200, variantes: { "Eletrocalha 100": 100, "Eletrocalha 200": 200 }, tampa: "reta", cantos: "vivo",
        perfil: [{ fator: -1, camada: "ELE-CALHA", tipo_linha: "DASHED", cor: 1 }, { fator: 1, camada: "ELE-CALHA", tipo_linha: "DASHED", cor: 1 }],
        avisos: ["largura inferida de pares paralelos (largura mais comum: 200)"],
      }),
      modeloBase("p2", "percurso", "eletroduto", "Eletroduto", "sugerido", {
        ocorrencias: 14, largura: 0, variantes: {}, tampa: "aberta", cantos: "vivo", perfil: [{ fator: 0, camada: "ELE-ELETRODUTO", tipo_linha: "Continuous", cor: null }],
      }),
    ],
    ativos: {},
  };
}

async function rotearModelos(pm: ProjetoMock, resto: string, m: string, req: IncomingMessage, res: ServerResponse): Promise<boolean> {
  const st = (pm.modelos ??= semearModelos());
  void SVG_MOCK;
  const corpo = async (): Promise<J> => { try { return JSON.parse((await lerCorpo(req)).toString("utf8") || "{}"); } catch { return {}; } };
  const achar = (mid: string) => st.feitos.find((x) => x.id === mid) ?? st.sugeridos.find((x) => x.id === mid);
  if (resto === "/modelos" && m === "GET") {
    const ativos = [...st.feitos.map((x) => ({ ...x, ativo: st.ativos[x.tipo] === x.id })), ...modelosDoPrograma(st)];
    return json(res, {
      fator_programa: { estimado: 0.04, fonte: "texto típico do desenho", ajustado: (st as J).fator ?? null, usado: (st as J).fator ?? 0.04, unidade: "m" },
      aviso_biblioteca: "Simbologia na convenção usual de mercado, não é certificação de conformidade com norma. Confira com o padrão exigido pelo cliente ou pela concessionária.",
      versao: pm.projeto.versao_atual, modelos: ativos, sugestoes: st.sugeridos,
      tipos_simbolo: [{ id: "tomada_tug", nome: "Tomada de uso geral (TUG)" }, { id: "interruptor_simples", nome: "Interruptor simples" }, { id: "quadro", nome: "Quadro de distribuição" }, { id: "outro", nome: "Outro símbolo" }],
      tipos_percurso: [{ id: "eletroduto", nome: "Eletroduto" }, { id: "eletrocalha", nome: "Eletrocalha" }, { id: "perfilado", nome: "Perfilado" }, { id: "fiacao", nome: "Fiação" }, { id: "outro", nome: "Outro percurso" }],
      ativos: st.ativos,
    }), true;
  }
  if (resto === "/modelos" && m === "POST") {
    const c = await corpo();
    if (!c.nome?.trim()) return erro(res, 400, "dê um nome ao modelo"), true;
    if (!c.handles?.length) return erro(res, 400, "nada selecionado: toque no símbolo (ou nas linhas) que serve de modelo"), true;
    const novo = modeloBase(id(), "simbolo", c.tipo || "outro", c.nome, "manual", { descricao: c.descricao ?? "", ocorrencias: c.handles.length, bloco: "BLOCO", camada: "0", escala: [1, 1, 1], rotacao: 0, atributos: {} });
    st.feitos.push(novo);
    return json(res, novo), true;
  }
  if (resto === "/modelos/sugerir" && m === "POST") return json(res, { sugestoes: st.sugeridos }), true;
  if (resto === "/modelos/ativos" && m === "PUT") { const c = await corpo(); st.ativos[c.tipo] = c.modelo; return json(res, { ativos: st.ativos }), true; }
  if (resto === "/modelos/programa/fator" && m === "PUT") {
    const c = await corpo();
    if (c.fator !== null && !(c.fator > 0)) return erro(res, 400, "o fator de escala precisa ser um número positivo"), true;
    (st as J).fator = c.fator;
    return json(res, { estimado: 0.04, fonte: "texto típico do desenho", ajustado: c.fator, usado: c.fator ?? 0.04 }), true;
  }
  const tr = /^\/modelos\/([^/]+)\/trocar$/.exec(resto);
  if (tr && m === "POST") {
    await corpo();
    const velho = achar(tr[1]);
    if (!velho) return erro(res, 404, `modelo do projeto não encontrado: ${tr[1]}`), true;
    const removidas = Array.from({ length: Math.min(velho.ocorrencias, 3) }, (_, i) => ({ handle: `A${i}`, tipo: "INSERT", camada: velho.camada ?? "0", cor: 256, caixa: { x0: i * 300, y0: 0, x1: i * 300 + 100, y1: 100 }, geometria: { ponto: [i * 300, 0] }, bloco: null }));
    const adicionadas = removidas.map((e, i) => ({ ...e, handle: `novo-${i + 1}` }));
    const prop = { id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual, descricao: "Trocar modelo do desenho pelo modelo do programa", status: "pendente", criada_em: agora(),
      operacoes: [], previa: { adicionadas, removidas, modificadas: [], caixa: null, tabelas: ["bloco CADIA_X criado"] }, avisos: ["Troca: isto MUDA o padrão de simbologia do desenho; confira a prévia antes de aceitar."] };
    propostas.set(prop.id, prop);
    pm.propostas.set(prop.id, prop);
    return json(res, { proposta: prop, avisos: prop.avisos }), true;
  }
  if (resto === "/modelos/legenda/conferir") {
    return json(res, {
      legenda: { existe: false }, usados_sem_modelo: [{ bloco: "INTERRUPTOR", tipo: "Interruptor simples", quantidade: 7 }], modelos_sem_ocorrencia: [],
      na_legenda_nao_usados: [], usados_fora_da_legenda: [],
      mensagens: ["Estes itens aparecem no desenho mas ainda não têm modelo confirmado: INTERRUPTOR.", "O desenho ainda não tem legenda. Use 'Gerar legenda' para propor uma."],
    }), true;
  }
  if (resto === "/modelos/legenda/gerar" && m === "POST") {
    const c = await corpo();
    const [x, y] = c.ponto ?? [0, 0];
    const adicionadas = [
      { handle: "novo-1", tipo: "TEXT", camada: "LEGENDA", cor: 256, caixa: { x0: x, y0: y - 400, x1: x + 1500, y1: y - 250 }, geometria: { ponto: [x + 100, y - 400], texto: "LEGENDA", altura: 150 }, bloco: null },
      { handle: "novo-2", tipo: "LWPOLYLINE", camada: "LEGENDA", cor: 256, caixa: { x0: x, y0: y - 1200, x1: x + 3000, y1: y }, geometria: { pontos: [[x, y], [x + 3000, y], [x + 3000, y - 1200], [x, y - 1200]], fechada: true }, bloco: null },
    ];
    const prop = { id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual, descricao: "Gerar legenda a partir dos modelos do projeto", status: "pendente", criada_em: agora(),
      operacoes: adicionadas.map((e) => ({ op: "adicionar", entidade: e })), previa: { adicionadas, removidas: [], modificadas: [], caixa: { x0: x, y0: y - 1200, x1: x + 3000, y1: y } }, avisos: [] };
    propostas.set(prop.id, prop);
    pm.propostas.set(prop.id, prop);
    return json(res, { proposta: prop, avisos: [] }), true;
  }
  const mm = /^\/modelos\/([^/]+)(\/confirmar|\/ocorrencias)?$/.exec(resto);
  if (!mm) return false;
  const mod = achar(mm[1]);
  if (!mod) return erro(res, 404, `modelo não encontrado: ${mm[1]}`), true;
  if (mm[2] === "/confirmar") {
    st.sugeridos = st.sugeridos.filter((x) => x.id !== mod.id);
    if (!st.feitos.includes(mod)) st.feitos.push(mod);
    mod.origem = "confirmado";
    return json(res, mod), true;
  }
  if (mm[2] === "/ocorrencias") return json(res, { modelo: mod.id, total: mod.ocorrencias, handles: [], caixa: null }), true;
  if (m === "PUT") {
    const c = await corpo();
    if (c.largura !== undefined && c.largura < 0) return erro(res, 400, "largura e variantes precisam ser positivas"), true;
    Object.assign(mod, c);
    if (!st.feitos.includes(mod)) { st.sugeridos = st.sugeridos.filter((x) => x.id !== mod.id); st.feitos.push(mod); }
    mod.origem = mod.origem === "manual" ? "manual" : "confirmado";
    return json(res, mod), true;
  }
  if (m === "DELETE") {
    st.feitos = st.feitos.filter((x) => x.id !== mod.id);
    st.sugeridos = st.sugeridos.filter((x) => x.id !== mod.id);
    return json(res, { ok: true }), true;
  }
  return false;
}

// ------------------------------------------------------------------ mapa do projeto

function semearMapa(pm: ProjetoMock): { mapa: J; lendo: number } {
  const e = pm.projeto.extensao ?? { x0: 0, y0: 0, x1: 100, y1: 60 };
  const w = e.x1 - e.x0, h = e.y1 - e.y0;
  const caixa = (a: number, b: number, c: number, d: number) => [e.x0 + w * a, e.y0 + h * b, e.x0 + w * c, e.y0 + h * d].map((v) => +v.toFixed(3));
  const z = (n: number, nome: string, tipo: string, cx: number[], extra: J = {}) => ({
    id: `Z${n}`, nome, tipo, caixa: cx, poligono: null, descricao: "", origem: "deterministica", confirmada: false, confianca: 0.7,
    aproximada: false, verificar: false, nome_original: null, ...extra,
  });
  return {
    lendo: 0,
    mapa: {
      versao_origem: pm.projeto.versao_atual, versao_validada: pm.projeto.versao_atual, estado: "so_deterministico", motivo: "leitura com IA ainda não feita",
      progresso: { feito: 0, total: 0 }, gerado_em: null, atualizado_em: agora(), unidade: "m", fator_m: 1,
      zonas: [
        z(1, "Sala / Jantar", "ambiente", caixa(0.05, 0.05, 0.5, 0.5)),
        z(2, "Cozinha", "ambiente", caixa(0.5, 0.05, 0.95, 0.4), { aproximada: true, descricao: "contorno estimado pela vizinhança dos rótulos" }),
        z(3, "Quadro de cargas", "tabela/legenda/carimbo", caixa(0.55, 0.5, 0.95, 0.95), { verificar: true }),
      ],
      referencias: [{ id: "R1", nome: "parede", criterio: { camadas: ["ARQ-PAREDE"], cor: null, tipo_linha: null, tipos: [], caixa: null }, descricao: "camada(s) ARQ-PAREDE", origem: "deterministica", confirmada: false, verificar: false, n: 25, caixa: caixa(0, 0, 1, 1), comprimento_m: 120.5 }],
      convencoes: [{ id: "C1", texto: "cor cinza (ACI 8): ARQ-PAREDE (parede)", origem: "deterministica", confirmada: false }],
      uso: { provedor: "", idas: 0, tokens_entrada: 0, tokens_saida: 0, segundos: 0, imagens: 0, ladrilhos_ignorados: 0 }, avisos: [],
    },
  };
}

async function rotearMapa(pm: ProjetoMock, resto: string, m: string, req: IncomingMessage, res: ServerResponse): Promise<boolean> {
  const st = (pm.mapa ??= semearMapa(pm));
  const corpo = async (): Promise<J> => { try { return JSON.parse((await lerCorpo(req)).toString("utf8") || "{}"); } catch { return {}; } };
  const mp = st.mapa;
  const estado = () => {
    if (st.lendo) {  // simula uma leitura de 3 regiões, uma a cada consulta
      st.lendo += 1;
      mp.progresso = { feito: Math.min(st.lendo - 1, 3), total: 3 };
      if (st.lendo > 4) {
        st.lendo = 0; mp.estado = "pronto"; mp.motivo = ""; mp.gerado_em = agora(); mp.progresso = { feito: 0, total: 0 };
        mp.uso = { provedor: "local", idas: 3, tokens_entrada: 3000, tokens_saida: 1500, segundos: 42, imagens: 3, ladrilhos_ignorados: 0 };
      }
    }
    return { mapa: mp, em_execucao: !!st.lendo, versao_atual: pm.projeto.versao_atual, defasado: false };
  };
  if (resto === "/mapa" && m === "GET") return json(res, estado()), true;
  if (resto === "/mapa/gerar" && m === "POST") {
    const c = await corpo();
    if (!c.so_deterministico) { st.lendo = 1; mp.estado = "gerando"; mp.motivo = ""; mp.progresso = { feito: 0, total: 3 }; }
    return json(res, estado()), true;
  }
  if (resto === "/mapa/cancelar" && m === "POST") { st.lendo = 0; mp.estado = "cancelado"; mp.motivo = "leitura cancelada"; return json(res, { cancelando: true }), true; }
  if (resto === "/mapa/zonas" && m === "POST") {
    const c = await corpo();
    const zn = { id: `Z${Date.now() % 100000}`, nome: c.nome, tipo: c.tipo ?? "outro", caixa: c.caixa, poligono: null, descricao: c.descricao ?? "", origem: "usuario", confirmada: true, confianca: 1, aproximada: false, verificar: false, nome_original: null };
    mp.zonas.push(zn);
    return json(res, zn), true;
  }
  const zm = /^\/mapa\/zonas\/([^/]+)$/.exec(resto);
  if (zm) {
    const i = mp.zonas.findIndex((x: J) => x.id === zm[1]);
    if (i < 0) return erro(res, 404, "zona não encontrada"), true;
    if (m === "DELETE") { mp.zonas.splice(i, 1); return json(res, { ok: true }), true; }
    if (m === "PUT") {
      const c = await corpo(); const zn = mp.zonas[i];
      const editou = ["nome", "tipo", "descricao"].some((k) => k in c && c[k] !== zn[k]);
      Object.assign(zn, c, editou ? { origem: "usuario", confirmada: true, verificar: false } : {});
      if (c.confirmada) zn.verificar = false;
      return json(res, zn), true;
    }
  }
  const lm = /^\/mapa\/(referencias|convencoes)(?:\/([^/]+))?$/.exec(resto);
  if (lm) {
    const lista: J[] = lm[1] === "referencias" ? mp.referencias : mp.convencoes;
    if (!lm[2] && m === "POST") {
      const c = await corpo(); const it = { id: `C${Date.now() % 100000}`, texto: c.texto, origem: "usuario", confirmada: true }; lista.push(it); return json(res, it), true;
    }
    const i = lista.findIndex((x) => x.id === lm[2]);
    if (i < 0) return erro(res, 404, "item não encontrado"), true;
    if (m === "DELETE") { lista.splice(i, 1); return json(res, { ok: true }), true; }
    if (m === "PUT") {
      const c = await corpo(); Object.assign(lista[i], c, ("nome" in c || "texto" in c) ? { origem: "usuario", confirmada: true } : {}); return json(res, lista[i]), true;
    }
  }
  return false;
}

// ------------------------------------------------------------------ rotas

async function rotear(req: IncomingMessage, res: ServerResponse): Promise<boolean> {
  const url = new URL(req.url || "/", "http://x");
  const c = url.pathname;
  const m = req.method || "GET";
  let r: RegExpExecArray | null;
  if (!c.startsWith("/api/")) return false;
  await atraso(80);

  if (c === "/api/saude") return json(res, { ok: true }), true;
  if (/^\/api\/biblioteca\/[^/]+\/miniatura\.svg$/.test(c)) { res.setHeader("Content-Type", "image/svg+xml"); res.end(SVG_MOCK); return true; }
  if (c === "/api/ia/provedores") {
    return json(res, [
      { id: "claude", nome: "Claude", disponivel: true, detalhe: "assinatura do Claude Code" },
      { id: "local", nome: "Qwen4 local", disponivel: false, detalhe: "modo programação desligado" },
    ]), true;
  }
  if (c === "/api/ferramentas" && m === "GET") {
    const g = url.searchParams.get("grupo");
    return json(res, g ? FERRAMENTAS.filter((f) => f.grupo === g) : FERRAMENTAS), true;
  }
  if (c === "/api/projetos" && m === "GET") {
    return json(res, [...projetos.values()].map((p) => p.projeto).sort((a, b) => b.criado_em.localeCompare(a.criado_em))), true;
  }
  if (c === "/api/projetos" && m === "POST") {
    const corpo = await lerCorpo(req);
    const partes = multipart(corpo, req.headers["content-type"] || "");
    const arq = partes.arquivo;
    if (!arq?.nome) return erro(res, 422, "Envie o arquivo no campo 'arquivo'."), true;
    const ext = arq.nome.toLowerCase().split(".").pop();
    if (ext !== "dxf" && ext !== "dwg") return erro(res, 415, "Formato não suportado: envie DWG ou DXF."), true;
    await atraso(900);
    const avisos: string[] = [];
    let dxf = arq.dados, fixture: J | null = null;
    if (ext === "dwg") {
      dxf = readFileSync(resolve(AQUI, "planta-exemplo.dxf"));
      fixture = JSON.parse(readFileSync(resolve(AQUI, "planta-exemplo.json"), "utf8"));
      avisos.push("Modo simulado: o DWG foi trocado pela planta de exemplo.");
      avisos.push("Fontes SHX substituídas na visualização (o texto do arquivo não muda).");
    }
    const pid = id();
    const nome = partes.nome?.dados.toString("utf8") || arq.nome.replace(/\.(dwg|dxf)$/i, "");
    projetos.set(pid, {
      projeto: {
        id: pid, nome, criado_em: agora(), formato_original: ext, arquivo_original: arq.nome, versao_atual: 1,
        unidades: fixture ? "mm" : null, extensao: fixture?.extensao ?? null, avisos_importacao: avisos,
      },
      dxf, fixture,
      versoes: [{ numero: 1, criada_em: agora(), descricao: `Importação de ${arq.nome}`, proposta_id: null }],
      propostas: new Map(), conversa: [],
    });
    return json(res, projetos.get(pid)!.projeto, 201), true;
  }
  if ((r = /^\/api\/projetos\/([^/]+)(\/.*)?$/.exec(c))) {
    const pm = projetos.get(r[1]);
    if (!pm) return erro(res, 404, "Projeto não encontrado."), true;
    const resto = r[2] || "";
    if (!resto && m === "GET") return json(res, pm.projeto), true;
    if (!resto && m === "DELETE") { projetos.delete(r[1]); res.statusCode = 204; res.end(); return true; }
    if (resto === "/dxf" || resto === "/exportar") {
      const fmt = url.searchParams.get("formato") || "dxf";
      if (resto === "/exportar" && fmt === "dwg") return erro(res, 501, "Exportação DWG indisponível no modo simulado."), true;
      res.setHeader("Content-Type", "application/dxf");
      if (resto === "/exportar") {
        const v = url.searchParams.get("versao") || pm.projeto.versao_atual;
        const base = pm.projeto.arquivo_original.replace(/\.(dwg|dxf)$/i, "");
        res.setHeader("Content-Disposition", `attachment; filename="${base}_rev${v}.dxf"`);
      }
      res.end(pm.dxf);
      return true;
    }
    if (resto === "/mapa" || resto.startsWith("/mapa/")) { if (await rotearMapa(pm, resto, m, req, res)) return true; }
    if (resto === "/modelos" || resto.startsWith("/modelos/")) { if (await rotearModelos(pm, resto, m, req, res)) return true; }
    if (resto === "/camadas") return json(res, (pm.tabelas ??= semearTabelas(pm.fixture)).camadas), true;
    if (resto === "/snap") {
      const n = (k: string) => parseFloat(url.searchParams.get(k) ?? "NaN");
      return json(res, snap(pm.fixture?.entidades ?? [], n("x"), n("y"), n("raio") || 100, n("limite") || 20)), true;
    }
    if (resto === "/layouts" || resto.startsWith("/layouts/")) {
      pm.layouts ??= semearLayouts(pm.projeto.nome);
      if (resto === "/layouts") {
        return json(res, pm.layouts.map((l) => ({ nome: l.nome, papel: l.papel, total_entidades: l.entidades.length, viewports: l.viewports }))), true;
      }
      const mm = /^\/layouts\/([^/]+)\/(imagem\.(svg|png)|entidades)$/.exec(resto);
      const l = mm && pm.layouts.find((x) => x.nome === decodeURIComponent(mm[1]));
      if (!mm || !l) return erro(res, 404, "Prancha não encontrada."), true;
      if (mm[2] === "entidades") {
        const lim = parseInt(url.searchParams.get("limite") ?? "2000", 10) || 2000;
        res.setHeader("X-Total", String(l.entidades.length));
        return json(res, l.entidades.slice(0, lim)), true;
      }
      if (mm[3] === "png") return erro(res, 404, "O modo simulado só gera SVG."), true;
      await atraso(900); // a 1ª renderização real é lenta; aqui só um pouco
      if (l.papel) res.setHeader("X-Caixa-Papel", [l.papel.x0 ?? 0, l.papel.y0 ?? 0, (l.papel.x0 ?? 0) + l.papel.largura, (l.papel.y0 ?? 0) + l.papel.altura].join(","));
      res.setHeader("Content-Type", "image/svg+xml; charset=utf-8");
      res.end(svgLayout(l, pm.fixture?.entidades ?? [], pm.fixture?.extensao ?? null, pm.projeto.versao_atual));
      return true;
    }
    if (resto.startsWith("/ferramentas/") && m === "POST") {
      const nome = decodeURIComponent(resto.slice("/ferramentas/".length));
      const corpo = JSON.parse((await lerCorpo(req)).toString("utf8") || "{}");
      pm.layouts ??= semearLayouts(pm.projeto.nome);
      const tabelas = (pm.tabelas ??= semearTabelas(pm.fixture));
      let r;
      try {
        r = chamarFerramenta(nome, corpo.argumentos ?? {}, {
          ents: pm.fixture?.entidades ?? [], blocos: tabelas.blocos, tabelas,
          layoutEnts: pm.layouts.flatMap((l) => l.entidades), marcacoes: corpo.marcacoes ?? [], selecoes: corpo.selecoes ?? {},
        });
      } catch (e) {
        if (e instanceof ErroMock) return erro(res, e.status, e.message), true;
        throw e;
      }
      await atraso(250);
      if (r.consulta) {
        const { __selecoes, ...resultado } = r.consulta;
        return json(res, { resultado, proposta: null, versao: null, ...(__selecoes ? { selecoes: __selecoes } : {}) }), true;
      }
      const todas = [...r.previa.adicionadas, ...r.previa.removidas, ...r.previa.modificadas.flatMap((x) => [x.antes, x.depois])];
      const prop: J = {
        id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual, descricao: r.descricao, status: "pendente",
        criada_em: agora(), operacoes: [{ op: nome, argumentos: corpo.argumentos }], previa: { ...r.previa, caixa: caixaDe(todas.filter((e) => !e.layout).map((e) => e.caixa)) },
        avisos: [], pedido_id: null, versao_resultante: null,
      };
      Object.defineProperty(prop, "_aplicar", { value: r.aplicar, enumerable: false });
      propostas.set(prop.id, prop);
      pm.propostas.set(prop.id, prop);
      pm.conversa.push({ tipo: "acao", papel: "usuario", texto: r.descricao, proposta_id: prop.id, em: agora() });
      if (!corpo.aplicar) return json(res, { resultado: { feito: r.descricao }, proposta: prop, versao: null }), true;
      await atraso(500);
      const v = { numero: pm.versoes.length + 1, criada_em: agora(), descricao: r.descricao, proposta_id: prop.id };
      pm.versoes.push(v);
      pm.projeto.versao_atual = v.numero;
      prop.status = "aceita";
      prop.versao_resultante = v.numero;
      r.aplicar?.();
      return json(res, { resultado: { feito: r.descricao }, proposta: prop, versao: v }), true;
    }
    if (resto === "/entidades") {
      const n = (k: string) => parseFloat(url.searchParams.get(k) ?? "NaN");
      const [x0, y0, x1, y1] = [n("x0"), n("y0"), n("x1"), n("y1")];
      const ents = (pm.fixture?.entidades || []).filter((e: J) => !e.caixa || isNaN(x0) ||
        (e.caixa.x1 >= x0 && e.caixa.x0 <= x1 && e.caixa.y1 >= y0 && e.caixa.y0 <= y1));
      return json(res, ents), true;
    }
    if (resto === "/blocos") return json(res, (pm.tabelas ??= semearTabelas(pm.fixture)).blocos), true;
    if (resto === "/versoes") return json(res, pm.versoes), true;
    if ((r = /^\/versoes\/(\d+)\/restaurar$/.exec(resto)) && m === "POST") {
      const n = +r[1];
      const v = { numero: pm.versoes.length + 1, criada_em: agora(), descricao: `Restaurada a revisão ${n}`, proposta_id: null };
      pm.versoes.push(v);
      pm.projeto.versao_atual = v.numero;
      for (const p of pm.propostas.values()) if (p.status === "pendente") p.status = "obsoleta";
      return json(res, v), true;
    }
    if (resto === "/propostas" && m === "GET") {
      const st = url.searchParams.get("status");
      return json(res, [...pm.propostas.values()].filter((p) => !st || p.status === st).sort((a, b) => b.criada_em.localeCompare(a.criada_em))), true;
    }
    if (resto === "/conversa") return json(res, pm.conversa), true;
    if (resto === "/selecao" && m === "POST") {
      const corpo = JSON.parse((await lerCorpo(req)).toString("utf8") || "{}");
      const r = selecionarMock(pm, corpo);
      if (typeof r === "string") return erro(res, 400, r), true;
      return json(res, resumo(r)), true;
    }
    if (resto === "/acoes" && m === "POST") {
      const corpo = JSON.parse((await lerCorpo(req)).toString("utf8") || "{}");
      const sel = corpo.selecao ? selecionarMock(pm, corpo.selecao) : [];
      if (typeof sel === "string") return erro(res, 400, sel), true;
      const ents = [...sel, ...(pm.fixture?.entidades || []).filter((e: J) => (corpo.handles || []).includes(e.handle))];
      if (!ents.length) return erro(res, 400, "nada selecionado nessa área"), true;
      const n = ents.length;
      const desloca = (e: J, dx: number, dy: number): J => {
        const g = JSON.parse(JSON.stringify(e.geometria || {}));
        const mv = (p: number[]) => [p[0] + dx, p[1] + dy];
        for (const k of ["inicio", "fim", "ponto", "centro"]) if (g[k]) g[k] = mv(g[k]);
        if (g.pontos) g.pontos = g.pontos.map(mv);
        const c = e.caixa && { x0: e.caixa.x0 + dx, y0: e.caixa.y0 + dy, x1: e.caixa.x1 + dx, y1: e.caixa.y1 + dy };
        return { ...e, geometria: g, caixa: c };
      };
      const previa: J = { adicionadas: [], removidas: [], modificadas: [], caixa: null };
      let desc = "";
      if (corpo.acao === "apagar") { previa.removidas = ents; desc = `Apagar ${n} objeto(s)`; }
      else if (corpo.acao === "mover" || corpo.acao === "copiar") {
        if (!corpo.dx && !corpo.dy) return erro(res, 400, "deslocamento zero"), true;
        if (corpo.acao === "mover") previa.modificadas = ents.map((e) => ({ antes: e, depois: desloca(e, corpo.dx, corpo.dy) }));
        else previa.adicionadas = ents.map((e, i) => ({ ...desloca(e, corpo.dx, corpo.dy), handle: `novo-${i + 1}` }));
        desc = `${corpo.acao === "mover" ? "Mover" : "Copiar"} ${n} objeto(s)`;
      } else if (corpo.acao === "camada") {
        if (!corpo.camada) return erro(res, 400, "informe a camada"), true;
        previa.modificadas = ents.map((e) => ({ antes: e, depois: { ...e, camada: corpo.camada } }));
        desc = `Mudar ${n} objeto(s) para a camada ${corpo.camada}`;
      } else return erro(res, 400, "ação desconhecida"), true;
      const todas = [...previa.adicionadas, ...previa.removidas, ...previa.modificadas.flatMap((x: J) => [x.antes, x.depois])];
      previa.caixa = caixaDe(todas.map((e: J) => e.caixa));
      const prop: J = {
        id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual, descricao: desc, status: "pendente",
        criada_em: agora(), operacoes: [{ op: corpo.acao }], previa, avisos: [], pedido_id: null, versao_resultante: null,
      };
      propostas.set(prop.id, prop);
      pm.propostas.set(prop.id, prop);
      pm.conversa.push({ tipo: "acao", papel: "usuario", texto: desc, proposta_id: prop.id, em: agora() });
      if (!corpo.aplicar) return json(res, { proposta: prop, versao: null, total: n }), true;
      await atraso(700);
      const v = { numero: pm.versoes.length + 1, criada_em: agora(), descricao: desc, proposta_id: prop.id };
      pm.versoes.push(v);
      pm.projeto.versao_atual = v.numero;
      prop.status = "aceita";
      prop.versao_resultante = v.numero;
      return json(res, { proposta: prop, versao: v, total: n }), true;
    }
    if (resto === "/pedidos" && m === "POST") {
      const corpo = JSON.parse((await lerCorpo(req)).toString("utf8") || "{}");
      if (!corpo.texto?.trim()) return erro(res, 422, "Escreva o pedido."), true;
      const ped = {
        id: id(), projeto_id: pm.projeto.id, versao_base: pm.projeto.versao_atual, texto: corpo.texto,
        marcacoes: corpo.marcacoes || [], regiao: corpo.regiao ?? null, provedor: corpo.provedor || "claude",
        status: "em_andamento", criado_em: agora(), proposta_id: corpo.proposta_id ?? null, resposta: null, erro: null,
      };
      pedidos.set(ped.id, { pedido: ped, eventos: [], ouvintes: new Set() });
      pm.conversa.push({ tipo: "pedido", em: agora(), pedido_id: ped.id, texto: ped.texto, marcacoes: ped.marcacoes, proposta_ajustada: ped.proposta_id });
      void rodarPedido(pm, ped.id);
      return json(res, ped, 201), true;
    }
    return erro(res, 404, `Rota simulada inexistente: ${m} ${c}`), true;
  }
  if ((r = /^\/api\/propostas\/([^/]+)(\/aceitar|\/rejeitar)?$/.exec(c))) {
    const p = propostas.get(r[1]);
    if (!p) return erro(res, 404, "Proposta não encontrada."), true;
    const pm = projetos.get(p.projeto_id)!;
    if (!r[2]) return json(res, p), true;
    if (p.status !== "pendente") return erro(res, 409, `A proposta está ${p.status}.`), true;
    if (r[2] === "/rejeitar") { p.status = "rejeitada"; return json(res, p), true; }
    if (p.versao_base !== pm.projeto.versao_atual) return erro(res, 409, "A planta mudou desde a proposta: peça de novo."), true;
    await atraso(500);
    const v = { numero: pm.versoes.length + 1, criada_em: agora(), descricao: p.descricao, proposta_id: p.id };
    pm.versoes.push(v);
    pm.projeto.versao_atual = v.numero;
    p.status = "aceita";
    p.versao_resultante = v.numero;
    p._aplicar?.();
    return json(res, { proposta: p, versao: v }), true;
  }
  if ((r = /^\/api\/pedidos\/([^/]+)(\/eventos|\/cancelar)?$/.exec(c))) {
    const reg = pedidos.get(r[1]);
    if (!reg) return erro(res, 404, "Pedido não encontrado."), true;
    if (!r[2]) return json(res, reg.pedido), true;
    if (r[2] === "/cancelar") { reg.pedido.status = "cancelado"; return json(res, reg.pedido), true; }
    res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive" });
    for (const e of reg.eventos) res.write(`event: ${e.tipo}\ndata: ${JSON.stringify(e.dados)}\n\n`);
    if (reg.eventos.some((e) => e.tipo === "fim")) { res.end(); return true; }
    reg.ouvintes.add(res);
    req.on("close", () => reg.ouvintes.delete(res));
    return true;
  }
  return erro(res, 404, `Rota simulada inexistente: ${m} ${c}`), true;
}

export function mockApi(): Plugin {
  return {
    name: "cad-ia-mock-api",
    configureServer(server) {
      semear();
      server.config.logger.info("  CAD-IA: API simulada ativa em /api (modo mock)");
      server.middlewares.use((req, res, next) => {
        rotear(req, res).then((tratou) => { if (!tratou) next(); }).catch((e) => {
          console.error(e);
          erro(res, 500, String(e));
        });
      });
    },
  };
}
