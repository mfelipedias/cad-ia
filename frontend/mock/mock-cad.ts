// Parte "CAD" da API simulada: registro de ferramentas, chamadas de ferramenta (viram proposta),
// snap e pranchas (paper space). Só desenvolvimento.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

type J = Record<string, any>;
type Pt = [number, number];
const AQUI = dirname(fileURLToPath(import.meta.url));

export const FERRAMENTAS: J[] = JSON.parse(readFileSync(resolve(AQUI, "ferramentas.json"), "utf8"));

// ------------------------------------------------------------------ geometria

const PONTOS = ["inicio", "fim", "ponto", "centro"];
const r2 = (v: number) => Math.round(v * 1000) / 1000;
const dist = (a: Pt, b: Pt) => Math.hypot(b[0] - a[0], b[1] - a[1]);

function caixaPts(pts: Pt[], folga = 0): J | null {
  if (!pts.length) return null;
  return {
    x0: Math.min(...pts.map((p) => p[0])) - folga, y0: Math.min(...pts.map((p) => p[1])) - folga,
    x1: Math.max(...pts.map((p) => p[0])) + folga, y1: Math.max(...pts.map((p) => p[1])) + folga,
  };
}

export function caixaGeo(tipo: string, g: J, extra: J | null = null): J | null {
  if (tipo === "CIRCLE" || tipo === "ARC") return caixaPts([g.centro], g.raio);
  if (tipo === "TEXT" || tipo === "MTEXT") {
    const h = g.altura ?? 200, w = String(g.texto ?? "").length * h * 0.62;
    return { x0: g.ponto[0], y0: g.ponto[1], x1: g.ponto[0] + w, y1: g.ponto[1] + h };
  }
  if (tipo === "INSERT") return extra ?? caixaPts([g.ponto], 300);
  const pts: Pt[] = [...PONTOS.map((k) => g[k]).filter(Boolean), ...(g.pontos ?? []), ...(g.contorno ?? [])];
  return caixaPts(pts);
}

/** Aplica f a todos os pontos da entidade (s = fator de escala para raio/altura; rot = graus somados). */
function transformar(e: J, f: (p: Pt) => Pt, s = 1, rot = 0): J {
  const g = JSON.parse(JSON.stringify(e.geometria || {}));
  for (const k of PONTOS) if (g[k]) g[k] = f(g[k]).map(r2);
  if (g.pontos) g.pontos = g.pontos.map((p: Pt) => f(p).map(r2));
  if (g.raio) g.raio = r2(g.raio * s);
  if (g.altura) g.altura = r2(g.altura * s);
  if (rot && g.angulo_inicial !== undefined) { g.angulo_inicial = r2(g.angulo_inicial + rot); g.angulo_final = r2(g.angulo_final + rot); }
  if (rot && g.rotacao !== undefined) g.rotacao = r2((g.rotacao ?? 0) + rot);
  const c = e.caixa;
  const caixa = c ? caixaPts([f([c.x0, c.y0]), f([c.x1, c.y0]), f([c.x1, c.y1]), f([c.x0, c.y1])]) : caixaGeo(e.tipo, g);
  const bloco = e.bloco ? { ...e.bloco, rotacao: (e.bloco.rotacao ?? 0) + rot } : e.bloco;
  return { ...e, geometria: g, caixa, bloco };
}
const girar = (c: Pt, graus: number) => (p: Pt): Pt => {
  const r = (graus * Math.PI) / 180, x = p[0] - c[0], y = p[1] - c[1];
  return [c[0] + x * Math.cos(r) - y * Math.sin(r), c[1] + x * Math.sin(r) + y * Math.cos(r)];
};
const espelho = (a: Pt, b: Pt) => (p: Pt): Pt => {
  const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy || 1;
  const t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L;
  return [2 * (a[0] + t * dx) - p[0], 2 * (a[1] + t * dy) - p[1]];
};
const centroDe = (ents: J[]): Pt => {
  const c = caixaPts(ents.flatMap((e) => (e.caixa ? [[e.caixa.x0, e.caixa.y0], [e.caixa.x1, e.caixa.y1]] as Pt[] : [])));
  return c ? [(c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2] : [0, 0];
};

// ------------------------------------------------------------------ ferramentas → prévia

export class ErroMock extends Error { constructor(public status: number, msg: string) { super(msg); } }

let seqNovo = 0;
const novo = (tipo: string, camada: string, g: J, extra: J = {}) =>
  ({ handle: `novo-${++seqNovo}`, tipo, camada: camada || "0", cor: 256, geometria: g, caixa: caixaGeo(tipo, g), bloco: null, ...extra });

export interface ResultadoMock {
  descricao: string;
  previa: { adicionadas: J[]; removidas: J[]; modificadas: { antes: J; depois: J }[]; tabelas?: string[] };
  /** efeito ao aceitar (texto/atributo de prancha, camadas e blocos mudam de verdade no mock) */
  aplicar?: () => void;
  /** ferramenta só de consulta: devolve isto em `resultado`, sem proposta */
  consulta?: J;
}

/** Tabelas do desenho que o mock deixa mudar (camadas, blocos, estilos de texto). */
export interface TabelasMock { camadas: J[]; blocos: J[]; estilos: J[] }

export function semearTabelas(fixture: J | null): TabelasMock {
  const ents: J[] = fixture?.entidades ?? [];
  const camadas = (fixture?.camadas ?? []).map((c: J) => ({
    ...c, tipo_linha: c.nome.includes("ELETRODUTO") || c.nome.includes("EIXO") ? "DASHED" : "CONTINUOUS",
  }));
  // duas camadas vazias para "limpar não usadas" ter o que fazer
  camadas.push({ nome: "ANTIGO-RASCUNHO", cor: 30, ligada: true, congelada: false, travada: false, quantidade: 0, tipo_linha: "CONTINUOUS" });
  camadas.push({ nome: "XREF-VIZINHO", cor: 252, ligada: false, congelada: true, travada: false, quantidade: 0, tipo_linha: "HIDDEN" });
  const blocos = (fixture?.blocos ?? []).map((b: J) => ({ ...b }));
  const nTxt = ents.filter((e) => e.tipo === "TEXT" || e.tipo === "MTEXT").length;
  const estilos = [
    { nome: "Standard", fonte: "txt.shx", altura: 0, fator_largura: 1, quantidade: Math.ceil(nTxt / 2) },
    { nome: "ROMANS", fonte: "romans.shx", altura: 0, fator_largura: 0.8, quantidade: Math.floor(nTxt / 2) },
    { nome: "TITULO", fonte: "arial.ttf", altura: 250, fator_largura: 1, quantidade: 0 },
  ];
  return { camadas, blocos, estilos };
}

export interface ContextoMock { ents: J[]; blocos: J[]; layoutEnts: J[]; tabelas: TabelasMock; marcacoes: J[]; selecoes?: Record<string, string[]> }

export function chamarFerramenta(nome: string, a: J, cx: ContextoMock): ResultadoMock {
  const { ents, blocos, layoutEnts, tabelas } = cx;
  const info = FERRAMENTAS.find((f) => f.nome === nome);
  if (!info) throw new ErroMock(404, `Ferramenta '${nome}' não existe.`);
  for (const r of info.esquema?.required ?? []) {
    if (a[r] === undefined || a[r] === null || a[r] === "") throw new ErroMock(400, `Falta o argumento '${r}'.`);
  }
  if (!info.edita) return { descricao: nome, previa: { adicionadas: [], removidas: [], modificadas: [] }, consulta: consultar(nome, a, cx) };
  const porHandle = new Map([...ents, ...layoutEnts].map((e) => [e.handle, e]));
  const alvos = (): J[] => {
    const hs: string[] = a.handles ?? [];
    if (!hs.length) throw new ErroMock(400, "Selecione ao menos um objeto.");
    const v = hs.map((h) => porHandle.get(h)).filter(Boolean) as J[];
    if (!v.length) throw new ErroMock(400, "Nenhum dos objetos existe nesta revisão.");
    return v;
  };
  const um = (h: string): J => { const e = porHandle.get(h); if (!e) throw new ErroMock(400, `Objeto ${h} não encontrado.`); return e; };
  const pv: ResultadoMock["previa"] = { adicionadas: [], removidas: [], modificadas: [] };
  const n = (v: J[]) => `${v.length} objeto(s)`;
  switch (nome) {
    case "desenhar_linha":
      pv.adicionadas.push(novo("LINE", a.camada, { inicio: a.inicio, fim: a.fim }));
      return { descricao: `Linha de ${Math.round(dist(a.inicio, a.fim))} na camada ${a.camada}`, previa: pv };
    case "desenhar_polilinha":
      pv.adicionadas.push(novo("LWPOLYLINE", a.camada, { pontos: a.pontos, fechada: !!a.fechada }));
      return { descricao: `Polilinha de ${a.pontos.length} vértices na camada ${a.camada}`, previa: pv };
    case "desenhar_circulo":
      pv.adicionadas.push(novo("CIRCLE", a.camada, { centro: a.centro, raio: a.raio }));
      return { descricao: `Círculo raio ${r2(a.raio)} na camada ${a.camada}`, previa: pv };
    case "desenhar_arco":
      pv.adicionadas.push(novo("ARC", a.camada, { centro: a.centro, raio: a.raio, angulo_inicial: a.angulo_inicial, angulo_final: a.angulo_final }));
      return { descricao: `Arco raio ${r2(a.raio)} na camada ${a.camada}`, previa: pv };
    case "escrever_texto":
      pv.adicionadas.push(novo(String(a.texto).includes("\n") ? "MTEXT" : "TEXT", a.camada, { ponto: a.ponto, texto: a.texto, altura: a.altura ?? 200, rotacao: a.rotacao ?? 0 }));
      return { descricao: `Texto "${String(a.texto).slice(0, 30)}"`, previa: pv };
    case "inserir_bloco": {
      const def = blocos.find((b) => b.nome === a.bloco);
      if (!def) throw new ErroMock(400, `Bloco '${a.bloco}' não existe no desenho.`);
      const s = a.escala ?? 1;
      const cx = def.caixa ? { x0: a.ponto[0] + def.caixa.x0 * s, y0: a.ponto[1] + def.caixa.y0 * s, x1: a.ponto[0] + def.caixa.x1 * s, y1: a.ponto[1] + def.caixa.y1 * s } : null;
      pv.adicionadas.push(novo("INSERT", a.camada || "ELE-PONTOS", { ponto: a.ponto }, {
        bloco: { nome: a.bloco, atributos: a.atributos ?? {}, escala: [s, s, s], rotacao: a.rotacao ?? 0 }, caixa: cx ?? caixaPts([a.ponto], 250),
      }));
      return { descricao: `Bloco ${a.bloco}`, previa: pv };
    }
    case "mover": case "copiar": {
      const v = alvos();
      const dx = a.de && a.para ? a.para[0] - a.de[0] : a.dx ?? 0, dy = a.de && a.para ? a.para[1] - a.de[1] : a.dy ?? 0;
      if (!dx && !dy) throw new ErroMock(400, "Deslocamento zero.");
      if (nome === "mover") pv.modificadas = v.map((e) => ({ antes: e, depois: transformar(e, (p) => [p[0] + dx, p[1] + dy]) }));
      else for (let k = 1; k <= (a.vezes ?? 1); k++) pv.adicionadas.push(...v.map((e) => ({ ...transformar(e, (p) => [p[0] + dx * k, p[1] + dy * k]), handle: `novo-${++seqNovo}` })));
      return { descricao: `${nome === "mover" ? "Mover" : "Copiar"} ${n(v)} (${r2(dx)}, ${r2(dy)})`, previa: pv };
    }
    case "girar": {
      const v = alvos(), c: Pt = a.centro ?? centroDe(v);
      pv.modificadas = v.map((e) => ({ antes: e, depois: transformar(e, girar(c, a.angulo), 1, a.angulo) }));
      return { descricao: `Girar ${n(v)} ${a.angulo}°`, previa: pv };
    }
    case "espelhar": {
      const v = alvos(), f = espelho(a.p1, a.p2);
      if (a.manter_original) pv.adicionadas = v.map((e) => ({ ...transformar(e, f), handle: `novo-${++seqNovo}` }));
      else pv.modificadas = v.map((e) => ({ antes: e, depois: transformar(e, f) }));
      return { descricao: `Espelhar ${n(v)}`, previa: pv };
    }
    case "escalar": {
      const v = alvos(), b: Pt = a.base ?? centroDe(v), s = a.fator;
      pv.modificadas = v.map((e) => ({ antes: e, depois: transformar(e, (p) => [b[0] + (p[0] - b[0]) * s, b[1] + (p[1] - b[1]) * s], s) }));
      return { descricao: `Escalar ${n(v)} × ${s}`, previa: pv };
    }
    case "offset": {
      const e = um(a.handle), g = e.geometria;
      let dx = 0, dy = 0;
      if (e.tipo === "LINE") {
        const ux = g.fim[0] - g.inicio[0], uy = g.fim[1] - g.inicio[1], L = Math.hypot(ux, uy) || 1;
        let nx = -uy / L, ny = ux / L;
        if ((a.lado[0] - g.inicio[0]) * nx + (a.lado[1] - g.inicio[1]) * ny < 0) { nx = -nx; ny = -ny; }
        dx = nx * a.distancia; dy = ny * a.distancia;
      } else if (e.tipo === "CIRCLE" || e.tipo === "ARC") {
        const fora = dist(g.centro, a.lado) > g.raio;
        pv.adicionadas.push(novo(e.tipo, e.camada, { ...g, raio: Math.max(1, g.raio + (fora ? 1 : -1) * a.distancia) }));
        return { descricao: `Offset de ${a.distancia}`, previa: pv };
      } else { dx = a.distancia; }
      pv.adicionadas.push({ ...transformar(e, (p) => [p[0] + dx, p[1] + dy]), handle: `novo-${++seqNovo}` });
      return { descricao: `Offset de ${a.distancia}`, previa: pv };
    }
    case "aparar": case "estender": {
      const e = um(a.handle);
      if (e.tipo !== "LINE") throw new ErroMock(400, "No modo simulado, só linhas.");
      const g = e.geometria, pertoIni = dist(a.ponto, g.inicio) < dist(a.ponto, g.fim);
      const g2 = { ...g };
      if (nome === "aparar") { if (pertoIni) g2.inicio = a.ponto; else g2.fim = a.ponto; }
      else {
        const [p, q] = pertoIni ? [g.inicio, g.fim] : [g.fim, g.inicio];
        const ext: Pt = [p[0] + (p[0] - q[0]) * 0.25, p[1] + (p[1] - q[1]) * 0.25];
        if (pertoIni) g2.inicio = ext; else g2.fim = ext;
      }
      pv.modificadas.push({ antes: e, depois: { ...e, geometria: g2, caixa: caixaGeo("LINE", g2) } });
      return { descricao: nome === "aparar" ? "Aparar linha" : "Estender linha", previa: pv };
    }
    case "concordar": {
      const v = alvos();
      if (v.length !== 2 && !(v.length === 1 && v[0].tipo === "LWPOLYLINE")) throw new ErroMock(400, "Escolha duas linhas (ou uma polilinha).");
      const p: Pt = a.pontos?.[0] ?? v[0].geometria.inicio ?? [0, 0];
      if (a.raio) pv.adicionadas.push(novo("ARC", v[0].camada, { centro: p, raio: a.raio, angulo_inicial: 0, angulo_final: 90 }));
      pv.modificadas = v.map((e) => ({ antes: e, depois: e }));
      return { descricao: a.raio ? `Concordar com raio ${a.raio}` : "Canto vivo", previa: pv };
    }
    case "editar_vertices": {
      const e = um(a.handle);
      if (e.tipo !== "LWPOLYLINE") throw new ErroMock(400, "Só polilinhas.");
      const pts: Pt[] = [...e.geometria.pontos];
      const ref: Pt = a.perto ?? pts[0];
      let i = a.indice ?? pts.reduce((m: number, q: Pt, k: number) => (dist(q, ref) < dist(pts[m], ref) ? k : m), 0);
      if (a.acao === "remover") { if (pts.length <= 2) throw new ErroMock(400, "A polilinha ficaria com menos de 2 vértices."); pts.splice(i, 1); }
      else if (!a.ponto) throw new ErroMock(400, `'${a.acao}' precisa de 'ponto'.`);
      else if (a.acao === "mover") pts[i] = a.ponto;
      else pts.splice(i + 1, 0, a.ponto);
      const g = { ...e.geometria, pontos: pts };
      pv.modificadas.push({ antes: e, depois: { ...e, geometria: g, caixa: caixaGeo("LWPOLYLINE", g) } });
      return { descricao: `Vértice: ${a.acao}`, previa: pv };
    }
    case "combinar_propriedades": {
      const o = um(a.origem), v = alvos();
      pv.modificadas = v.map((e) => ({ antes: e, depois: { ...e, camada: o.camada, cor: o.cor } }));
      return { descricao: `Propriedades de ${o.handle} em ${n(v)}`, previa: pv };
    }
    case "matriz_retangular": {
      const v = alvos();
      for (let i = 0; i < (a.linhas ?? 1); i++) for (let j = 0; j < (a.colunas ?? 1); j++) {
        if (!i && !j) continue;
        pv.adicionadas.push(...v.map((e) => ({ ...transformar(e, (p) => [p[0] + j * (a.dx ?? 0), p[1] + i * (a.dy ?? 0)]), handle: `novo-${++seqNovo}` })));
      }
      return { descricao: `Matriz ${a.linhas}×${a.colunas} de ${n(v)}`, previa: pv };
    }
    case "matriz_polar": {
      const v = alvos(), q = a.quantidade, tot = a.angulo_total ?? 360;
      const passo = tot >= 360 ? tot / q : tot / Math.max(1, q - 1);
      for (let k = 1; k < q; k++) pv.adicionadas.push(...v.map((e) => ({ ...transformar(e, girar(a.centro, passo * k), 1, a.girar_itens === false ? 0 : passo * k), handle: `novo-${++seqNovo}` })));
      return { descricao: `Matriz polar de ${q} cópias`, previa: pv };
    }
    case "cotar": {
      if (!a.p1 || !a.p2 || !a.posicao) throw new ErroMock(400, "Cota linear precisa de p1, p2 e posicao.");
      const m = a.tipo === "horizontal" ? Math.abs(a.p2[0] - a.p1[0]) : a.tipo === "vertical" ? Math.abs(a.p2[1] - a.p1[1]) : dist(a.p1, a.p2);
      pv.adicionadas.push(novo("DIMENSION", a.camada ?? "COTAS", { medida: m, texto: a.texto ?? "", pontos: [a.p1, a.p2, a.posicao] }));
      return { descricao: `Cota de ${r2(m)}`, previa: pv };
    }
    case "hachurar": {
      let contorno: Pt[] | null = a.pontos ?? null;
      if (!contorno && a.ponto_interno) {
        const q: Pt = a.ponto_interno;
        const fechada = ents.filter((e) => e.tipo === "LWPOLYLINE" && e.geometria.fechada && e.caixa && q[0] >= e.caixa.x0 && q[0] <= e.caixa.x1 && q[1] >= e.caixa.y0 && q[1] <= e.caixa.y1)
          .sort((x, y) => (x.caixa.x1 - x.caixa.x0) * (x.caixa.y1 - x.caixa.y0) - (y.caixa.x1 - y.caixa.x0) * (y.caixa.y1 - y.caixa.y0))[0];
        if (!fechada) throw new ErroMock(400, "Não achei um contorno fechado em volta desse ponto.");
        contorno = fechada.geometria.pontos;
      }
      if (!contorno) throw new ErroMock(400, "Informe pontos, ponto_interno ou handles.");
      pv.adicionadas.push(novo("HATCH", a.camada || "0", { padrao: a.padrao ?? "SOLID", solida: (a.padrao ?? "SOLID") === "SOLID", pontos: contorno }));
      return { descricao: `Hachura ${a.padrao ?? "SOLID"}`, previa: pv };
    }
    case "alterar_propriedades": {
      const v = alvos();
      if (!a.camada && a.cor === undefined) throw new ErroMock(400, "Informe camada e/ou cor.");
      pv.modificadas = v.map((e) => ({ antes: e, depois: { ...e, ...(a.camada ? { camada: a.camada } : {}), ...(a.cor !== undefined ? { cor: a.cor } : {}) } }));
      return { descricao: `Propriedades de ${n(v)}`, previa: pv };
    }
    case "apagar": {
      const v = alvos();
      pv.removidas = v;
      return { descricao: `Apagar ${n(v)}`, previa: pv };
    }
    case "alterar_texto": {
      const e = um(a.handle);
      const depois = { ...e, geometria: { ...e.geometria, texto: a.texto } };
      pv.modificadas.push({ antes: e, depois });
      return {
        descricao: `Texto "${String(e.geometria.texto ?? "").slice(0, 24)}" → "${String(a.texto).slice(0, 24)}"`, previa: pv,
        aplicar: () => { e.geometria = { ...e.geometria, texto: a.texto }; },
      };
    }
    case "alterar_atributos": {
      const v = alvos();
      pv.modificadas = v.map((e) => ({ antes: e, depois: { ...e, bloco: { ...e.bloco, atributos: { ...e.bloco?.atributos, ...a.atributos } } } }));
      return {
        descricao: `Atributos ${Object.entries(a.atributos).map(([k, x]) => `${k}=${x}`).join(", ")}`, previa: pv,
        aplicar: () => { for (const e of v) if (e.bloco) e.bloco.atributos = { ...e.bloco.atributos, ...a.atributos }; },
      };
    }
  }
  const tab = tabelasEditar(nome, a, tabelas, ents);
  if (tab) return { ...tab, previa: { ...pv, ...tab.previa } };
  throw new ErroMock(501, `'${nome}' não é simulada no modo de desenvolvimento.`);
}

// ------------------------------------------------------------------ camadas, blocos e estilos

const achar = (lista: J[], nome: string, oque: string) => {
  const x = lista.find((c) => c.nome.toLowerCase() === String(nome ?? "").toLowerCase());
  if (!x) throw new ErroMock(400, `${oque} '${nome}' não existe.`);
  return x;
};

function tabelasEditar(nome: string, a: J, t: TabelasMock, ents: J[]): ResultadoMock | null {
  const vazia = { adicionadas: [] as J[], removidas: [] as J[], modificadas: [] as { antes: J; depois: J }[] };
  const novoNome = (lista: J[], n: string, oque: string) => {
    const v = String(n ?? "").trim();
    if (!v) throw new ErroMock(400, "Informe o novo nome.");
    if (lista.some((c) => c.nome.toLowerCase() === v.toLowerCase())) throw new ErroMock(400, `Já existe ${oque} '${v}'.`);
    return v;
  };
  const mudarCamada = (de: string[], para: string) => {
    const alvo = new Set(de.map((x) => x.toLowerCase()));
    return ents.filter((e) => alvo.has(String(e.camada).toLowerCase())).map((e) => ({ antes: e, depois: { ...e, camada: para } }));
  };
  switch (nome) {
    case "renomear_camada": {
      const c = achar(t.camadas, a.de, "Camada"), n = novoNome(t.camadas, a.para, "camada");
      if (c.nome === "0") throw new ErroMock(400, "A camada 0 não pode ser renomeada.");
      return {
        descricao: `Renomear camada ${c.nome} → ${n}`,
        previa: { ...vazia, modificadas: mudarCamada([c.nome], n), tabelas: [`camada ${c.nome} → ${n} (${c.quantidade} objetos)`] },
        aplicar: () => { for (const e of ents) if (e.camada === c.nome) e.camada = n; c.nome = n; },
      };
    }
    case "mesclar_camadas": {
      const dest = achar(t.camadas, a.destino, "Camada");
      const orig = (a.origens as string[]).map((x) => achar(t.camadas, x, "Camada")).filter((c) => c !== dest);
      if (!orig.length) throw new ErroMock(400, "Escolha camadas diferentes do destino.");
      const n = orig.reduce((s, c) => s + (c.quantidade ?? 0), 0);
      return {
        descricao: `Mesclar ${orig.length} camada(s) em ${dest.nome}`,
        previa: { ...vazia, modificadas: mudarCamada(orig.map((c) => c.nome), dest.nome), tabelas: [...orig.map((c) => `camada ${c.nome} apagada (${c.quantidade} objetos → ${dest.nome})`), `camada ${dest.nome}: ${dest.quantidade} → ${dest.quantidade + n} objetos`] },
        aplicar: () => {
          const nomes = new Set(orig.map((c) => c.nome));
          for (const e of ents) if (nomes.has(e.camada)) e.camada = dest.nome;
          dest.quantidade += n;
          t.camadas = t.camadas.filter((c) => !nomes.has(c.nome));
        },
      };
    }
    case "propriedades_camada": {
      const c = achar(t.camadas, a.camada, "Camada");
      const mud: string[] = [];
      const atual: J = { ...c, desligada: !c.ligada };
      const CHAVES = ["cor", "tipo_linha", "espessura", "plotavel", "desligada", "congelada", "travada"];
      for (const k of CHAVES) if (a[k] !== undefined && a[k] !== null && a[k] !== atual[k]) mud.push(`${k.replace("_", " ")}: ${atual[k] ?? "?"} → ${a[k]}`);
      if (!mud.length) throw new ErroMock(400, "Nada mudou.");
      return {
        descricao: `Propriedades da camada ${c.nome}`, previa: { ...vazia, tabelas: mud.map((m) => `camada ${c.nome}, ${m}`) },
        aplicar: () => {
          for (const k of CHAVES) if (a[k] !== undefined && a[k] !== null) c[k] = a[k];
          if (a.desligada !== undefined && a.desligada !== null) c.ligada = !a.desligada;
        },
      };
    }
    case "apagar_camada": {
      const c = achar(t.camadas, a.camada, "Camada");
      if (c.nome === "0" || c.nome === "Defpoints") throw new ErroMock(400, `A camada ${c.nome} não pode ser apagada.`);
      const dentro = ents.filter((e) => e.camada === c.nome);
      if (a.mover_para) {
        const d = achar(t.camadas, a.mover_para, "Camada");
        return {
          descricao: `Apagar camada ${c.nome} (objetos para ${d.nome})`,
          previa: { ...vazia, modificadas: mudarCamada([c.nome], d.nome), tabelas: [`camada ${c.nome} apagada`, `${dentro.length} objetos → ${d.nome}`] },
          aplicar: () => { for (const e of dentro) e.camada = d.nome; d.quantidade += dentro.length; t.camadas = t.camadas.filter((x) => x !== c); },
        };
      }
      return {
        descricao: `Apagar camada ${c.nome}${dentro.length ? ` e ${dentro.length} objetos` : ""}`,
        previa: { ...vazia, removidas: dentro, tabelas: [`camada ${c.nome} apagada`] },
        aplicar: () => { t.camadas = t.camadas.filter((x) => x !== c); },
      };
    }
    case "limpar_nao_usados": {
      const tipos: string[] = a.tipos?.length ? a.tipos : ["blocos", "camadas", "estilos"];
      const cams = !tipos.includes("camadas") ? [] : t.camadas.filter((c) => !c.quantidade && c.nome !== "0" && c.nome !== "Defpoints");
      const blcs = !tipos.includes("blocos") ? [] : t.blocos.filter((b) => !b.quantidade && !b.nome.startsWith("_") && !b.nome.startsWith("*"));
      const ests = !tipos.includes("estilos") ? [] : t.estilos.filter((e) => !e.quantidade && e.nome !== "Standard");
      const tabs = [...cams.map((c) => `camada ${c.nome}`), ...blcs.map((b) => `bloco ${b.nome}`), ...ests.map((e) => `estilo ${e.nome}`)].map((x) => `${x} removido(a)`);
      if (!tabs.length) throw new ErroMock(400, "Não há nada sem uso para limpar.");
      return {
        descricao: `Limpar não usados (${tabs.length})`, previa: { ...vazia, tabelas: tabs },
        aplicar: () => {
          t.camadas = t.camadas.filter((c) => !cams.includes(c));
          t.blocos = t.blocos.filter((b) => !blcs.includes(b));
          t.estilos = t.estilos.filter((e) => !ests.includes(e));
        },
      };
    }
    case "renomear_bloco": {
      const b = achar(t.blocos, a.de, "Bloco"), n = novoNome(t.blocos, a.para, "bloco");
      const ins = ents.filter((e) => e.bloco?.nome === b.nome);
      return {
        descricao: `Renomear bloco ${b.nome} → ${n}`,
        previa: { ...vazia, modificadas: ins.map((e) => ({ antes: e, depois: { ...e, bloco: { ...e.bloco, nome: n } } })), tabelas: [`bloco ${b.nome} → ${n} (${ins.length} inserções)`] },
        aplicar: () => { for (const e of ins) e.bloco.nome = n; b.nome = n; },
      };
    }
    case "substituir_bloco": {
      const A = achar(t.blocos, a.de, "Bloco"), B = achar(t.blocos, a.para, "Bloco");
      if (A === B) throw new ErroMock(400, "Escolha blocos diferentes.");
      const so = a.handles?.length ? new Set(a.handles) : null;
      const ins = ents.filter((e) => e.bloco?.nome === A.nome && (!so || so.has(e.handle)));
      if (!ins.length) throw new ErroMock(400, `Nenhuma inserção de ${A.nome}.`);
      return {
        descricao: `Substituir ${ins.length} × ${A.nome} por ${B.nome}`,
        previa: { ...vazia, modificadas: ins.map((e) => ({ antes: e, depois: { ...e, bloco: { ...e.bloco, nome: B.nome } } })), tabelas: [`${A.nome}: ${A.quantidade} → ${A.quantidade - ins.length} inserções`, `${B.nome}: ${B.quantidade} → ${B.quantidade + ins.length} inserções`] },
        aplicar: () => { for (const e of ins) e.bloco.nome = B.nome; A.quantidade -= ins.length; B.quantidade += ins.length; },
      };
    }
    case "alterar_estilo_texto": {
      const e = achar(t.estilos, a.estilo, "Estilo");
      const mud: string[] = [];
      for (const k of ["fonte", "altura"]) if (a[k] !== undefined && a[k] !== null && a[k] !== "" && a[k] !== e[k]) mud.push(`${k}: ${e[k]} → ${a[k]}`);
      if (!mud.length) throw new ErroMock(400, "Nada mudou.");
      return {
        descricao: `Estilo de texto ${e.nome}`, previa: { ...vazia, tabelas: mud.map((m) => `estilo ${e.nome}, ${m}`) },
        aplicar: () => { for (const k of ["fonte", "altura"]) if (a[k] !== undefined && a[k] !== null && a[k] !== "") e[k] = a[k]; },
      };
    }
    case "padronizar_textos": {
      if (!a.handles?.length && !a.selecao) throw new ErroMock(400, "informe handles ou uma seleção (selecao='S1')");
      const so = new Set(a.handles ?? []);
      const txt = ents.filter((e) => (e.tipo === "TEXT" || e.tipo === "MTEXT") && so.has(e.handle));
      if (!txt.length) throw new ErroMock(400, "Nenhum texto nesse filtro.");
      return {
        descricao: `Padronizar ${txt.length} texto(s)`,
        previa: { ...vazia, modificadas: txt.map((e) => ({ antes: e, depois: { ...e, ...(a.camada ? { camada: a.camada } : {}), geometria: { ...e.geometria, ...(a.altura ? { altura: a.altura } : {}), ...(a.estilo ? { estilo: a.estilo } : {}) } } })) },
      };
    }
  }
  return null;
}

// ------------------------------------------------------------------ consultas (sem proposta)

function dentroDaMarcacao(e: J, m: J | undefined): boolean {
  if (!m || !e.caixa) return false;
  const pts: Pt[] = m.pontos ?? [];
  let c = caixaPts(pts);
  if (!c) return false;
  if (m.tipo === "circulo" && pts.length >= 2) { const r = dist(pts[0], pts[1]); c = caixaPts([pts[0]], r); }
  const x = (e.caixa.x0 + e.caixa.x1) / 2, y = (e.caixa.y0 + e.caixa.y1) / 2;
  return x >= c!.x0 && x <= c!.x1 && y >= c!.y0 && y <= c!.y1;
}

function consultar(nome: string, a: J, cx: ContextoMock): J {
  const { ents, tabelas } = cx;
  switch (nome) {
    case "listar_camadas": return { total: tabelas.camadas.length, camadas: tabelas.camadas };
    case "listar_blocos": return { total: tabelas.blocos.length, blocos: tabelas.blocos };
    case "listar_estilos": return {
      texto: tabelas.estilos.map((e) => ({ nome: e.nome, fonte: e.fonte, ...(e.altura ? { altura: e.altura } : {}), usos: e.quantidade })),
      cota: [{ nome: "Standard", altura_texto: 2.5, escala: 50, seta: 2.5, usos: 0 }], atual: { texto: "Standard", cota: "Standard" },
    };
    case "contar": case "contar_semelhantes": {
      let alvo = ents;
      if (a.selecao) {
        const hs = cx.selecoes?.[a.selecao];
        if (!hs) throw new ErroMock(400, `seleção ${a.selecao} não existe; use 'selecionar' antes`);
        const set = new Set(hs);
        alvo = alvo.filter((e) => set.has(e.handle));
      } else if (a.marcacao) {
        const i = parseInt(String(a.marcacao).replace(/\D/g, ""), 10) - 1;
        const m = cx.marcacoes[i];
        if (!m) throw new ErroMock(400, `marcação ${a.marcacao} não existe (há ${cx.marcacoes.length})`);
        alvo = alvo.filter((e) => dentroDaMarcacao(e, m));
      } else if (Array.isArray(a.regiao) && a.regiao.length === 4) {
        const [x0, y0, x1, y1] = a.regiao;
        alvo = alvo.filter((e) => dentroDaMarcacao(e, { tipo: "retangulo", pontos: [[x0, y0], [x1, y1]] }));
      }
      if (nome === "contar_semelhantes") {
        const forma = (e: J) => (e.bloco ? `bloco ${e.bloco.nome}` : `${e.tipo} em ${e.camada}`);
        if (a.modelo) {
          const ref = ents.find((e) => e.handle === a.modelo);
          if (!ref) throw new ErroMock(400, `${a.modelo} não encontrado`);
          const iguais = alvo.filter((e) => forma(e) === forma(ref));
          return { forma: forma(ref), qtd: iguais.length, selecao: "S1", exemplos: iguais.slice(0, 5).map((e) => e.handle), __selecoes: { S1: iguais.map((e) => e.handle) } };
        }
        const g = new Map<string, J[]>();
        for (const e of alvo) g.set(forma(e), [...(g.get(forma(e)) ?? []), e]);
        const grupos = [...g.entries()].filter(([, v]) => v.length >= 2).sort((x, y) => y[1].length - x[1].length)
          .slice(0, a.limite ?? 10).map(([f, v], i) => ({ forma: f, qtd: v.length, selecao: `S${i + 1}`, exemplos: v.slice(0, 3).map((e) => e.handle) }));
        const __selecoes = Object.fromEntries(grupos.map((gr) => [gr.selecao, g.get(gr.forma)!.map((e) => e.handle)]));
        return { grupos, analisadas: alvo.length, __selecoes, ...(grupos.length ? {} : { nota: "nenhuma forma repetida" }) };
      }
      const por = a.por ?? "bloco";
      if (por === "atributo" && !a.atributo) throw new ErroMock(400, "por=atributo precisa da TAG em 'atributo'");
      const cont = new Map<string, number>();
      for (const e of alvo) {
        let k: string | null;
        if (por === "camada") k = e.camada;
        else if (por === "tipo") k = e.tipo;
        else if (por === "cor") k = e.cor === 256 || e.cor === undefined ? "(da camada)" : String(e.cor);
        else if (!e.bloco) k = null;
        else if (por === "bloco") k = e.bloco.nome;
        else { const v = Object.entries(e.bloco.atributos ?? {}).find(([t]) => t.toLowerCase() === String(a.atributo).toLowerCase())?.[1]; k = `${e.bloco.nome} | ${v ?? "(sem atributo)"}`; }
        if (k === null) continue;
        cont.set(k, (cont.get(k) ?? 0) + 1);
      }
      const todos = [...cont.entries()].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]));
      const lim = a.limite ?? 40;
      const r: J = { total: todos.reduce((s2, x) => s2 + x[1], 0), grupos: todos.slice(0, lim) };
      if (todos.length > lim) r.outros = { grupos: todos.length - lim, qtd: todos.slice(lim).reduce((s2, x) => s2 + x[1], 0) };
      return r;
    }
    case "medir": return { nota: "no modo simulado o Medir é calculado na interface" };
  }
  throw new ErroMock(501, `'${nome}' não é simulada no modo de desenvolvimento.`);
}

// ------------------------------------------------------------------ snap

const PRIORIDADE_SNAP = ["fim", "intersecao", "centro", "insercao", "meio", "quadrante"];
export function snap(ents: J[], x: number, y: number, raio: number, limite = 20): J[] {
  const out: J[] = [];
  let h: string | undefined;
  const add = (p: Pt | undefined, tipo: string, handle = h) => { if (p && Math.hypot(p[0] - x, p[1] - y) <= raio) out.push({ x: r2(p[0]), y: r2(p[1]), tipo, handle }); };
  const segs: [Pt, Pt, string][] = [];
  for (const e of ents) {
    h = e.handle;
    const c = e.caixa;
    if (c && (c.x1 < x - raio * 4 || c.x0 > x + raio * 4 || c.y1 < y - raio * 4 || c.y0 > y + raio * 4) && e.tipo !== "LWPOLYLINE") continue;
    const g = e.geometria || {};
    if (e.tipo === "LINE") { segs.push([g.inicio, g.fim, e.handle]); }
    else if (e.tipo === "LWPOLYLINE") {
      const q: Pt[] = g.pontos || [];
      for (let i = 1; i < q.length; i++) segs.push([q[i - 1], q[i], e.handle]);
      if (g.fechada && q.length > 2) segs.push([q[q.length - 1], q[0], e.handle]);
    } else if (e.tipo === "CIRCLE" || e.tipo === "ARC") {
      add(g.centro, "centro");
      for (const ang of [0, 90, 180, 270]) add([g.centro[0] + g.raio * Math.cos((ang * Math.PI) / 180), g.centro[1] + g.raio * Math.sin((ang * Math.PI) / 180)], "quadrante");
    } else if (e.tipo === "INSERT" || e.tipo === "TEXT" || e.tipo === "MTEXT") add(g.ponto, "insercao");
  }
  for (const [a, b, hh] of segs) { add(a, "fim", hh); add(b, "fim", hh); add([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], "meio", hh); }
  for (let i = 0; i < segs.length; i++) for (let j = i + 1; j < segs.length; j++) {
    const p = intersecao([segs[i][0], segs[i][1]], [segs[j][0], segs[j][1]]);
    if (p) add(p, "intersecao", segs[i][2]);
  }
  const d = (p: J) => Math.round(Math.hypot(p.x - x, p.y - y) * 1000);
  return out.sort((p, q) => d(p) - d(q) || PRIORIDADE_SNAP.indexOf(p.tipo) - PRIORIDADE_SNAP.indexOf(q.tipo)).slice(0, limite);
}

function intersecao([a, b]: [Pt, Pt], [c, d]: [Pt, Pt]): Pt | null {
  const r = [b[0] - a[0], b[1] - a[1]], s = [d[0] - c[0], d[1] - c[1]];
  const den = r[0] * s[1] - r[1] * s[0];
  if (Math.abs(den) < 1e-9) return null;
  const t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den, u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den;
  if (t <= 1e-6 || t >= 1 - 1e-6 || u <= 1e-6 || u >= 1 - 1e-6) return null;
  return [a[0] + t * r[0], a[1] + t * r[1]];
}

// ------------------------------------------------------------------ pranchas

export interface LayoutMock { nome: string; papel: J; entidades: J[]; viewports: J[] }

export function semearLayouts(nomeProjeto: string): LayoutMock[] {
  const txt = (h: string, x: number, y: number, t: string, alt = 3.5, camada = "CARIMBO") =>
    ({ handle: h, tipo: "TEXT", camada, cor: 256, layout: "", geometria: { ponto: [x, y], texto: t, altura: alt, rotacao: 0 }, caixa: caixaGeo("TEXT", { ponto: [x, y], texto: t, altura: alt }) });
  const carimbo = (h: string, x: number, y: number, prancha: string) => ({
    handle: h, tipo: "INSERT", camada: "CARIMBO", cor: 256, layout: "",
    geometria: { ponto: [x, y] }, caixa: { x0: x, y0: y, x1: x + 180, y1: y + 70 },
    bloco: {
      nome: "CARIMBO-ENGMAFE", escala: [1, 1, 1], rotacao: 0,
      atributos: { PROJETO: nomeProjeto, CLIENTE: "Família Silva", PRANCHA: prancha, REVISAO: "R02", DATA: "18/11/2026", ESCALA: "1:50", RESPONSAVEL: "Eng. Responsável" },
    },
  });
  const l1: LayoutMock = {
    nome: "A1 - Planta baixa", papel: { nome: "A1", largura: 841, altura: 594, unidade: "mm" },
    viewports: [{ x0: 20, y0: 20, x1: 630, y1: 574, escala: "1:50" }],
    entidades: [
      carimbo("P10", 641, 20, "01/02"),
      txt("P11", 645, 120, "PLANTA BAIXA - INSTALAÇÕES ELÉTRICAS", 5),
      txt("P12", 645, 110, "Notas: eletrodutos embutidos em PVC flexível Ø20 mm salvo indicação.", 2.6, "NOTAS"),
      txt("P13", 645, 103, "Condutores de cobre, isolação PVC 750 V.", 2.6, "NOTAS"),
      txt("P14", 25, 578, "PAVIMENTO TÉRREO", 6, "TITULOS"),
    ],
  };
  const l2: LayoutMock = {
    nome: "A3 - Quadro de cargas", papel: { nome: "A3", largura: 420, altura: 297, unidade: "mm" },
    viewports: [{ x0: 15, y0: 95, x1: 405, y1: 282, escala: "1:20" }],
    entidades: [
      carimbo("P20", 225, 15, "02/02"),
      txt("P21", 20, 80, "QUADRO DE CARGAS - QDC-1", 5, "TITULOS"),
      txt("P22", 20, 70, "Disjuntor geral 50 A - DR 63 A / 30 mA", 3, "NOTAS"),
    ],
  };
  for (const l of [l1, l2]) for (const e of l.entidades) e.layout = l.nome;
  return [l1, l2];
}

const esc = (s: string) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export function svgLayout(l: LayoutMock, modelo: J[], extensao: J | null, versao: number): string {
  const W = l.papel.largura, H = l.papel.altura;
  const Y = (y: number) => H - y; // papel tem y para cima
  const partes: string[] = [];
  partes.push(`<rect x="0" y="0" width="${W}" height="${H}" fill="#fff"/>`);
  partes.push(`<rect x="10" y="10" width="${W - 20}" height="${H - 20}" fill="none" stroke="#111" stroke-width="0.7"/>`);
  for (const vp of l.viewports) {
    partes.push(`<rect x="${vp.x0}" y="${Y(vp.y1)}" width="${vp.x1 - vp.x0}" height="${vp.y1 - vp.y0}" fill="none" stroke="#999" stroke-width="0.25" stroke-dasharray="2 1"/>`);
    if (extensao) {
      const ew = extensao.x1 - extensao.x0, eh = extensao.y1 - extensao.y0;
      const k = Math.min((vp.x1 - vp.x0 - 10) / ew, (vp.y1 - vp.y0 - 10) / eh);
      const ox = vp.x0 + 5 + ((vp.x1 - vp.x0 - 10) - ew * k) / 2, oy = vp.y0 + 5 + ((vp.y1 - vp.y0 - 10) - eh * k) / 2;
      const P = (p: Pt) => `${r2(ox + (p[0] - extensao.x0) * k)},${r2(Y(oy + (p[1] - extensao.y0) * k))}`;
      for (const e of modelo) {
        const g = e.geometria || {};
        const cor = e.camada?.startsWith("ELE") ? "#c0392b" : "#222";
        if (e.tipo === "LINE") partes.push(`<polyline points="${P(g.inicio)} ${P(g.fim)}" fill="none" stroke="${cor}" stroke-width="0.3"/>`);
        else if (e.tipo === "LWPOLYLINE") partes.push(`<poly${g.fechada ? "gon" : "line"} points="${g.pontos.map(P).join(" ")}" fill="none" stroke="${cor}" stroke-width="${e.camada === "ARQ-PAREDES" ? 0.5 : 0.3}"/>`);
        else if (e.tipo === "CIRCLE") { const [cx, cy] = P(g.centro).split(","); partes.push(`<circle cx="${cx}" cy="${cy}" r="${r2(g.raio * k)}" fill="none" stroke="${cor}" stroke-width="0.3"/>`); }
        else if (e.tipo === "INSERT" && e.caixa) partes.push(`<rect x="${r2(ox + (e.caixa.x0 - extensao.x0) * k)}" y="${r2(Y(oy + (e.caixa.y1 - extensao.y0) * k))}" width="${r2((e.caixa.x1 - e.caixa.x0) * k)}" height="${r2((e.caixa.y1 - e.caixa.y0) * k)}" fill="none" stroke="${cor}" stroke-width="0.3"/>`);
        else if ((e.tipo === "TEXT" || e.tipo === "MTEXT") && g.ponto) { const [tx, ty] = P(g.ponto).split(","); partes.push(`<text x="${tx}" y="${ty}" font-size="${r2((g.altura ?? 200) * k)}" font-family="Barlow, sans-serif" fill="#333">${esc(g.texto ?? "")}</text>`); }
      }
    }
  }
  for (const e of l.entidades) {
    const g = e.geometria;
    if (e.tipo === "TEXT") {
      partes.push(`<text x="${g.ponto[0]}" y="${Y(g.ponto[1])}" font-size="${g.altura}" font-family="Barlow, sans-serif" fill="#111">${esc(g.texto)}</text>`);
    } else if (e.tipo === "INSERT" && e.bloco) {
      const [x, y] = g.ponto, A = e.bloco.atributos;
      partes.push(`<rect x="${x}" y="${Y(y + 70)}" width="180" height="70" fill="none" stroke="#111" stroke-width="0.5"/>`);
      const linhas: [string, string, number][] = [["PROJETO", A.PROJETO, 58], ["CLIENTE", A.CLIENTE, 46], ["RESPONSÁVEL", A.RESPONSAVEL, 34]];
      for (const [r, v, yy] of linhas) {
        partes.push(`<line x1="${x}" y1="${Y(y + yy - 4)}" x2="${x + 180}" y2="${Y(y + yy - 4)}" stroke="#111" stroke-width="0.25"/>`);
        partes.push(`<text x="${x + 2}" y="${Y(y + yy + 6)}" font-size="2.2" fill="#666" font-family="Barlow, sans-serif">${r}</text>`);
        partes.push(`<text x="${x + 2}" y="${Y(y + yy - 1)}" font-size="4" fill="#111" font-family="Barlow, sans-serif">${esc(v ?? "")}</text>`);
      }
      const cel: [string, string, number][] = [["PRANCHA", A.PRANCHA, 0], ["REVISÃO", A.REVISAO, 45], ["DATA", A.DATA, 90], ["ESCALA", A.ESCALA, 135]];
      for (const [r, v, xx] of cel) {
        partes.push(`<line x1="${x + xx}" y1="${Y(y + 26)}" x2="${x + xx}" y2="${Y(y)}" stroke="#111" stroke-width="0.25"/>`);
        partes.push(`<text x="${x + xx + 2}" y="${Y(y + 21)}" font-size="2.2" fill="#666" font-family="Barlow, sans-serif">${r}</text>`);
        partes.push(`<text x="${x + xx + 2}" y="${Y(y + 8)}" font-size="6" fill="#111" font-family="Barlow, sans-serif">${esc(v ?? "")}</text>`);
      }
    }
  }
  partes.push(`<text x="${W - 12}" y="${H - 4}" font-size="2.4" text-anchor="end" fill="#aaa" font-family="Barlow, sans-serif">rev ${versao} · simulado</text>`);
  return `<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}mm" height="${H}mm">${partes.join("")}</svg>`;
}
