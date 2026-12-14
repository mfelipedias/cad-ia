// Desenho da camada sobreposta (canvas 2D): marcações do usuário e prévia de propostas.
// Tudo chega em coordenadas do desenho e é convertido para pixels de tela por `T`.
import type { Caixa, DefinicaoBloco, Entidade, Marcacao, ModoSelecao, Previa } from "../tipos";
import { type P, areaComSinal, arcoBulge } from "./geometria";

export interface Transformacao {
  /** desenho → tela (px CSS) */
  tela(x: number, y: number): P;
  /** px de tela por unidade do desenho */
  k: number;
}

export interface Paleta {
  caneta: string;
  halo: string;
  adicionada: string;
  removida: string;
  modificada: string;
  antes: string;
  rotulo: string;
  /** borda da área no modo "cruzando" (como no AutoCAD: verde tracejado) */
  cruzando: string;
  selecao: string;
}

const AREAS = new Set(["retangulo", "circulo", "elipse", "livre", "nuvem"]);
/** Marcações que delimitam uma área (servem para selecionar objetos). */
export const ehArea = (m: Marcacao) => AREAS.has(m.tipo);

const FONTE = '"Barlow", "Noto Sans", system-ui, sans-serif';

// ------------------------------------------------------------------ marcações

export function desenharMarcacao(ctx: CanvasRenderingContext2D, m: Marcacao, T: Transformacao, pal: Paleta, rascunho = false,
  modo: ModoSelecao = "janela", destacada = false) {
  const cruz = modo === "cruzando" && ehArea(m);
  const cor = cruz ? pal.cruzando : m.cor || pal.caneta;
  const pts = m.pontos.map(([x, y]) => T.tela(x, y));
  if (!pts.length) return;
  ctx.save();
  ctx.strokeStyle = cor;
  ctx.fillStyle = cor;
  ctx.lineWidth = destacada ? 3.25 : 2.25;
  if (cruz) ctx.setLineDash([9, 6]);
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  if (rascunho) ctx.globalAlpha = 0.85;
  switch (m.tipo) {
    case "retangulo": {
      if (pts.length < 2) break;
      const [a, b] = pts;
      ctx.beginPath();
      ctx.rect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y));
      ctx.stroke();
      break;
    }
    case "circulo": {
      if (pts.length < 2) break;
      const r = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      ctx.beginPath();
      ctx.arc(pts[0].x, pts[0].y, r, 0, Math.PI * 2);
      ctx.stroke();
      break;
    }
    case "elipse": {
      if (pts.length < 2) break;
      const [a, b] = pts;
      ctx.beginPath();
      ctx.ellipse((a.x + b.x) / 2, (a.y + b.y) / 2, Math.abs(b.x - a.x) / 2, Math.abs(b.y - a.y) / 2, 0, 0, Math.PI * 2);
      ctx.stroke();
      break;
    }
    case "seta": {
      if (pts.length < 2) break;
      const [a, b] = pts;
      const ang = Math.atan2(b.y - a.y, b.x - a.x);
      const tam = 15;
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.lineTo(b.x - Math.cos(ang) * tam * 0.6, b.y - Math.sin(ang) * tam * 0.6);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(b.x, b.y);
      ctx.lineTo(b.x - tam * Math.cos(ang - 0.42), b.y - tam * Math.sin(ang - 0.42));
      ctx.lineTo(b.x - tam * Math.cos(ang + 0.42), b.y - tam * Math.sin(ang + 0.42));
      ctx.closePath();
      ctx.fill();
      break;
    }
    case "livre": {
      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].y);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
      if (pts.length === 1) ctx.lineTo(pts[0].x + 0.1, pts[0].y);
      ctx.stroke();
      break;
    }
    case "nuvem": {
      if (rascunho) {
        ctx.setLineDash([4, 5]);
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pts[0].y);
        for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
        ctx.stroke();
        break;
      }
      desenharNuvem(ctx, pts);
      break;
    }
    case "texto": {
      const t = m.texto || "";
      ctx.font = `600 15px ${FONTE}`;
      ctx.textBaseline = "middle";
      ctx.lineWidth = 4;
      ctx.strokeStyle = pal.halo;
      const linhas = t.split("\n");
      linhas.forEach((l, i) => {
        ctx.strokeText(l, pts[0].x + 6, pts[0].y + i * 18);
        ctx.fillText(l, pts[0].x + 6, pts[0].y + i * 18);
      });
      ctx.beginPath();
      ctx.arc(pts[0].x, pts[0].y, 3, 0, Math.PI * 2);
      ctx.fill();
      break;
    }
  }
  ctx.restore();
}

function desenharNuvem(ctx: CanvasRenderingContext2D, pts: P[]) {
  if (pts.length < 3) return;
  const horaria = areaComSinal(pts) < 0; // em coordenadas de tela (y para baixo)
  ctx.beginPath();
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
    const r = Math.hypot(b.x - a.x, b.y - a.y) / 2;
    if (r < 0.2) continue;
    const th = Math.atan2(b.y - a.y, b.x - a.x);
    ctx.moveTo(a.x, a.y);
    ctx.arc(mx, my, r, th + Math.PI, th, horaria);
  }
  ctx.stroke();
}

/** Distância (px de tela) do ponto à marcação, para a borracha. */
export function distanciaMarcacao(m: Marcacao, p: P, T: Transformacao): number {
  const pts = m.pontos.map(([x, y]) => T.tela(x, y));
  if (!pts.length) return Infinity;
  const seg = (a: P, b: P) => {
    const dx = b.x - a.x, dy = b.y - a.y, l2 = dx * dx + dy * dy;
    let t = l2 ? ((p.x - a.x) * dx + (p.y - a.y) * dy) / l2 : 0;
    t = Math.max(0, Math.min(1, t));
    return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy);
  };
  const poli = (q: P[], fechada: boolean) => {
    let d = q.length === 1 ? Math.hypot(p.x - q[0].x, p.y - q[0].y) : Infinity;
    for (let i = 0; i < q.length - 1; i++) d = Math.min(d, seg(q[i], q[i + 1]));
    if (fechada && q.length > 2) d = Math.min(d, seg(q[q.length - 1], q[0]));
    return d;
  };
  switch (m.tipo) {
    case "retangulo": case "elipse": {
      if (pts.length < 2) return Infinity;
      const [a, b] = pts;
      return poli([a, { x: b.x, y: a.y }, b, { x: a.x, y: b.y }], true);
    }
    case "circulo": {
      if (pts.length < 2) return Infinity;
      const r = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      return Math.abs(Math.hypot(p.x - pts[0].x, p.y - pts[0].y) - r);
    }
    case "nuvem": return poli(pts, true);
    case "texto": {
      const larg = Math.max(...(m.texto || " ").split("\n").map((l) => l.length)) * 8 + 10;
      const alt = (m.texto || "").split("\n").length * 18;
      const a = pts[0];
      const dentro = p.x >= a.x - 6 && p.x <= a.x + larg && p.y >= a.y - 12 && p.y <= a.y + alt;
      return dentro ? 0 : Infinity;
    }
    default: return poli(pts, false);
  }
}

export function caixaMarcacoes(ms: Marcacao[]): Caixa | null {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const m of ms) {
    const pts = m.pontos;
    if (m.tipo === "circulo" && pts.length >= 2) {
      const r = Math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]);
      x0 = Math.min(x0, pts[0][0] - r); x1 = Math.max(x1, pts[0][0] + r);
      y0 = Math.min(y0, pts[0][1] - r); y1 = Math.max(y1, pts[0][1] + r);
      continue;
    }
    for (const [x, y] of pts) {
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    }
  }
  return isFinite(x0) ? { x0, y0, x1, y1 } : null;
}

// ------------------------------------------------------------------ prévia de proposta

type Estilo = "adicionada" | "removida" | "antes" | "depois";

function corEstilo(e: Estilo, pal: Paleta) {
  return e === "adicionada" ? pal.adicionada : e === "removida" ? pal.removida : e === "antes" ? pal.antes : pal.modificada;
}

const pt = (v: any): P | null =>
  Array.isArray(v) && v.length >= 2 && isFinite(v[0]) && isFinite(v[1]) ? { x: +v[0], y: +v[1] } : null;

function caixaInsert(e: Entidade, blocos: Map<string, DefinicaoBloco>): Caixa | null {
  if (e.caixa) return e.caixa;
  const p0 = pt(e.geometria?.ponto);
  const def = e.bloco ? blocos.get(e.bloco.nome) : undefined;
  if (!p0) return null;
  if (def?.caixa) {
    const sx = e.bloco?.escala?.[0] ?? 1, sy = e.bloco?.escala?.[1] ?? 1;
    const rot = ((e.bloco?.rotacao ?? 0) * Math.PI) / 180;
    const cs = [[def.caixa.x0, def.caixa.y0], [def.caixa.x1, def.caixa.y0], [def.caixa.x1, def.caixa.y1], [def.caixa.x0, def.caixa.y1]]
      .map(([x, y]) => {
        const X = x * sx, Y = y * sy;
        return { x: p0.x + X * Math.cos(rot) - Y * Math.sin(rot), y: p0.y + X * Math.sin(rot) + Y * Math.cos(rot) };
      });
    return {
      x0: Math.min(...cs.map((c) => c.x)), x1: Math.max(...cs.map((c) => c.x)),
      y0: Math.min(...cs.map((c) => c.y)), y1: Math.max(...cs.map((c) => c.y)),
    };
  }
  return null;
}

function rotulo(ctx: CanvasRenderingContext2D, texto: string, x: number, y: number, cor: string, pal: Paleta) {
  ctx.save();
  ctx.setLineDash([]);
  ctx.font = `600 12px ${FONTE}`;
  ctx.textBaseline = "bottom";
  const w = ctx.measureText(texto).width;
  ctx.fillStyle = pal.halo;
  ctx.globalAlpha = 0.88;
  ctx.fillRect(x - 2, y - 15, w + 6, 15);
  ctx.globalAlpha = 1;
  ctx.fillStyle = cor;
  ctx.fillText(texto, x + 1, y - 1);
  ctx.restore();
}

function caminhoEntidade(ctx: CanvasRenderingContext2D, e: Entidade, T: Transformacao, blocos: Map<string, DefinicaoBloco>): "linha" | "texto" | "caixa" | null {
  const g = e.geometria || {};
  const tela = (p: P) => T.tela(p.x, p.y);
  ctx.beginPath();
  switch (e.tipo) {
    case "LINE": {
      const a = pt(g.inicio), b = pt(g.fim);
      if (!a || !b) break;
      const A = tela(a), B = tela(b);
      ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y);
      return "linha";
    }
    case "LWPOLYLINE": case "POLYLINE": {
      const pts: P[] = (g.pontos || []).map(pt).filter(Boolean) as P[];
      if (pts.length < 2) break;
      const bulges: number[] = g.bulges || [];
      const n = pts.length, fim = g.fechada ? n : n - 1;
      const A0 = tela(pts[0]);
      ctx.moveTo(A0.x, A0.y);
      for (let i = 0; i < fim; i++) {
        const a = pts[i], b = pts[(i + 1) % n];
        const seg = bulges[i] ? arcoBulge(a, b, bulges[i]) : [b];
        for (const q of seg) { const Q = tela(q); ctx.lineTo(Q.x, Q.y); }
      }
      return "linha";
    }
    case "CIRCLE": {
      const c = pt(g.centro);
      if (!c || !(g.raio > 0)) break;
      const C = tela(c);
      ctx.arc(C.x, C.y, g.raio * T.k, 0, Math.PI * 2);
      return "linha";
    }
    case "ARC": {
      const c = pt(g.centro);
      if (!c || !(g.raio > 0)) break;
      const C = tela(c);
      const a0 = ((g.angulo_inicial ?? 0) * Math.PI) / 180, a1 = ((g.angulo_final ?? 360) * Math.PI) / 180;
      ctx.arc(C.x, C.y, g.raio * T.k, -a0, -a1, true);
      return "linha";
    }
    case "ELLIPSE": {
      const c = pt(g.centro), ax = pt(g.eixo_maior);
      if (!c || !ax) break;
      const r = g.razao ?? 1, t0 = g.param_inicial ?? 0, t1 = g.param_final ?? Math.PI * 2;
      const span = t1 > t0 ? t1 - t0 : t1 - t0 + Math.PI * 2;
      const vx = { x: -ax.y * r, y: ax.x * r };
      for (let i = 0; i <= 48; i++) {
        const t = t0 + (span * i) / 48;
        const Q = tela({ x: c.x + ax.x * Math.cos(t) + vx.x * Math.sin(t), y: c.y + ax.y * Math.cos(t) + vx.y * Math.sin(t) });
        i ? ctx.lineTo(Q.x, Q.y) : ctx.moveTo(Q.x, Q.y);
      }
      return "linha";
    }
    case "SPLINE": {
      const pts: P[] = ((g.pontos_ajuste?.length ? g.pontos_ajuste : g.pontos_controle) || []).map(pt).filter(Boolean) as P[];
      if (pts.length < 2) break;
      pts.forEach((q, i) => { const Q = tela(q); i ? ctx.lineTo(Q.x, Q.y) : ctx.moveTo(Q.x, Q.y); });
      return "linha";
    }
    case "POINT": {
      const p = pt(g.ponto);
      if (!p) break;
      const P0 = tela(p);
      ctx.moveTo(P0.x - 5, P0.y); ctx.lineTo(P0.x + 5, P0.y);
      ctx.moveTo(P0.x, P0.y - 5); ctx.lineTo(P0.x, P0.y + 5);
      return "linha";
    }
    case "TEXT": case "MTEXT": case "ATTRIB":
      return "texto";
    case "INSERT": {
      const cx = caixaInsert(e, blocos);
      if (cx) { retanguloCaixa(ctx, cx, T); return "caixa"; }
      const p = pt(g.ponto);
      if (!p) break;
      const P0 = tela(p);
      ctx.rect(P0.x - 9, P0.y - 9, 18, 18);
      return "caixa";
    }
  }
  if (e.caixa) { retanguloCaixa(ctx, e.caixa, T); return "caixa"; }
  return null;
}

function retanguloCaixa(ctx: CanvasRenderingContext2D, c: Caixa, T: Transformacao) {
  const a = T.tela(c.x0, c.y1), b = T.tela(c.x1, c.y0);
  // nunca menor que 10 px, senão some no zoom afastado
  const w = Math.max(10, b.x - a.x), h = Math.max(10, b.y - a.y);
  const cx = (a.x + b.x) / 2, cy = (a.y + b.y) / 2;
  ctx.rect(cx - w / 2, cy - h / 2, w, h);
}

function desenharEntidade(ctx: CanvasRenderingContext2D, e: Entidade, estilo: Estilo, T: Transformacao, pal: Paleta, blocos: Map<string, DefinicaoBloco>, extra?: string) {
  const cor = corEstilo(estilo, pal);
  ctx.save();
  ctx.strokeStyle = cor;
  ctx.fillStyle = cor;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  ctx.lineWidth = estilo === "antes" ? 1.25 : 2.5;
  if (estilo === "removida") ctx.setLineDash([7, 5]);
  if (estilo === "antes") ctx.setLineDash([3, 4]);
  const tipo = caminhoEntidade(ctx, e, T, blocos);
  if (tipo === "linha") ctx.stroke();
  else if (tipo === "caixa") {
    ctx.globalAlpha = estilo === "antes" ? 0.05 : 0.13;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.stroke();
    if (e.tipo === "INSERT" && e.bloco && estilo !== "antes") {
      const c = caixaInsert(e, blocos);
      const pos = c ? T.tela(c.x0, c.y1) : T.tela(e.geometria?.ponto?.[0] ?? 0, e.geometria?.ponto?.[1] ?? 0);
      rotulo(ctx, extra || e.bloco.nome, pos.x, pos.y - 3, cor, pal);
    }
  } else if (tipo === "texto") {
    desenharTexto(ctx, e, T, cor, pal);
  }
  ctx.restore();
}

function desenharTexto(ctx: CanvasRenderingContext2D, e: Entidade, T: Transformacao, cor: string, pal: Paleta) {
  const g = e.geometria || {};
  const p = pt(g.ponto);
  if (!p) return;
  const P0 = T.tela(p.x, p.y);
  const altura = Math.max(9, Math.min(64, (g.altura || 0) * T.k || 12));
  const rot = (-(g.rotacao || 0) * Math.PI) / 180;
  const texto = String(g.texto ?? "");
  ctx.save();
  ctx.translate(P0.x, P0.y);
  ctx.rotate(rot);
  ctx.font = `500 ${altura}px ${FONTE}`;
  ctx.textBaseline = e.tipo === "MTEXT" ? "top" : "alphabetic";
  ctx.setLineDash([]);
  ctx.lineWidth = 3;
  ctx.strokeStyle = pal.halo;
  texto.split("\n").forEach((l, i) => {
    ctx.strokeText(l, 0, i * altura * 1.35);
    ctx.fillStyle = cor;
    ctx.fillText(l, 0, i * altura * 1.35);
  });
  ctx.restore();
}

function diferencaAtributos(m: { antes: Entidade; depois: Entidade }): string {
  const a = m.antes.bloco?.atributos || {}, d = m.depois.bloco?.atributos || {};
  const mud: string[] = [];
  for (const k of new Set([...Object.keys(a), ...Object.keys(d)])) {
    if ((a[k] ?? "") !== (d[k] ?? "")) mud.push(`${k}: ${a[k] ?? "—"} → ${d[k] ?? "—"}`);
  }
  if (m.antes.camada !== m.depois.camada) mud.push(`camada: ${m.depois.camada}`);
  return mud.join("  ");
}

export function desenharPrevia(ctx: CanvasRenderingContext2D, pv: Previa, T: Transformacao, pal: Paleta, blocos: Map<string, DefinicaoBloco>) {
  for (const m of pv.modificadas || []) desenharEntidade(ctx, m.antes, "antes", T, pal, blocos);
  for (const e of pv.removidas || []) desenharEntidade(ctx, e, "removida", T, pal, blocos);
  for (const e of pv.adicionadas || []) desenharEntidade(ctx, e, "adicionada", T, pal, blocos);
  for (const m of pv.modificadas || []) {
    const dif = m.depois.tipo === "INSERT" ? diferencaAtributos(m) : "";
    desenharEntidade(ctx, m.depois, "depois", T, pal, blocos, dif);
  }
}

// ------------------------------------------------------------------ seleção (ações diretas)

/** O ponto (tela) está dentro da área da marcação ou perto da borda? */
export function tocaMarcacao(m: Marcacao, p: P, T: Transformacao): boolean {
  if (distanciaMarcacao(m, p, T) <= 14) return true;
  if (!ehArea(m)) return false;
  const pts = m.pontos.map(([x, y]) => T.tela(x, y));
  if (m.tipo === "retangulo" || m.tipo === "elipse") {
    if (pts.length < 2) return false;
    const [a, b] = pts;
    return p.x >= Math.min(a.x, b.x) && p.x <= Math.max(a.x, b.x) && p.y >= Math.min(a.y, b.y) && p.y <= Math.max(a.y, b.y);
  }
  if (m.tipo === "circulo") {
    if (pts.length < 2) return false;
    return Math.hypot(p.x - pts[0].x, p.y - pts[0].y) <= Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
  }
  // livre/nuvem: polígono fechado (regra par-ímpar)
  let dentro = false;
  for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
    const a = pts[i], b = pts[j];
    if ((a.y > p.y) !== (b.y > p.y) && p.x < ((b.x - a.x) * (p.y - a.y)) / (b.y - a.y || 1e-9) + a.x) dentro = !dentro;
  }
  return dentro;
}

/** Destaque rápido de muitas entidades: um único caminho, sem rótulos. dx/dy desloca (fantasma do mover). */
export function desenharSelecao(ctx: CanvasRenderingContext2D, ents: Entidade[], T: Transformacao, cor: string, dx = 0, dy = 0, fantasma = false) {
  const tela = (p: P) => T.tela(p.x + dx, p.y + dy);
  ctx.save();
  ctx.strokeStyle = cor;
  ctx.lineWidth = fantasma ? 1.25 : 2.5;
  ctx.globalAlpha = fantasma ? 0.75 : 0.55;
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  if (fantasma) ctx.setLineDash([4, 3]);
  ctx.beginPath();
  for (const e of ents) {
    const g = e.geometria || {};
    switch (e.tipo) {
      case "LINE": {
        const a = pt(g.inicio), b = pt(g.fim);
        if (a && b) { const A = tela(a), B = tela(b); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); continue; }
        break;
      }
      case "LWPOLYLINE": case "POLYLINE": {
        const q: P[] = (g.pontos || []).map(pt).filter(Boolean) as P[];
        if (q.length >= 2) {
          q.forEach((v, i) => { const V = tela(v); i ? ctx.lineTo(V.x, V.y) : ctx.moveTo(V.x, V.y); });
          if (g.fechada) { const V = tela(q[0]); ctx.lineTo(V.x, V.y); }
          continue;
        }
        break;
      }
      case "CIRCLE": case "ARC": {
        const c = pt(g.centro);
        if (c && g.raio > 0) {
          const C = tela(c), r = g.raio * T.k;
          const a0 = e.tipo === "ARC" ? ((g.angulo_inicial ?? 0) * Math.PI) / 180 : 0;
          const a1 = e.tipo === "ARC" ? ((g.angulo_final ?? 360) * Math.PI) / 180 : Math.PI * 2;
          ctx.moveTo(C.x + r * Math.cos(-a0), C.y + r * Math.sin(-a0));
          ctx.arc(C.x, C.y, r, -a0, -a1, true);
          continue;
        }
        break;
      }
    }
    const c = e.caixa;
    if (c) {
      const a = tela({ x: c.x0, y: c.y1 }), b = tela({ x: c.x1, y: c.y0 });
      ctx.rect(a.x, a.y, Math.max(2, b.x - a.x), Math.max(2, b.y - a.y));
    }
  }
  ctx.stroke();
  ctx.restore();
}
