// Geometria 2D simples usada pela marcação e pela prévia.
export type P = { x: number; y: number };

export function dist(a: P, b: P): number {
  return Math.hypot(a.x - b.x, a.y - b.y);
}

export function distSegmento(p: P, a: P, b: P): number {
  const dx = b.x - a.x, dy = b.y - a.y;
  const l2 = dx * dx + dy * dy;
  if (l2 === 0) return dist(p, a);
  let t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / l2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

export function distPolilinha(p: P, pts: P[], fechada = false): number {
  if (pts.length === 1) return dist(p, pts[0]);
  let m = Infinity;
  for (let i = 0; i < pts.length - 1; i++) m = Math.min(m, distSegmento(p, pts[i], pts[i + 1]));
  if (fechada && pts.length > 2) m = Math.min(m, distSegmento(p, pts[pts.length - 1], pts[0]));
  return m;
}

/** Ramer–Douglas–Peucker. */
export function simplificar(pts: P[], tol: number): P[] {
  if (pts.length <= 2) return pts.slice();
  const manter = new Uint8Array(pts.length);
  manter[0] = manter[pts.length - 1] = 1;
  const pilha: [number, number][] = [[0, pts.length - 1]];
  while (pilha.length) {
    const [i, j] = pilha.pop()!;
    let maior = -1, idx = -1;
    for (let k = i + 1; k < j; k++) {
      const d = distSegmento(pts[k], pts[i], pts[j]);
      if (d > maior) { maior = d; idx = k; }
    }
    if (maior > tol && idx > 0) {
      manter[idx] = 1;
      pilha.push([i, idx], [idx, j]);
    }
  }
  return pts.filter((_, i) => manter[i]);
}

export function perimetro(pts: P[], fechada: boolean): number {
  let s = 0;
  for (let i = 0; i < pts.length - 1; i++) s += dist(pts[i], pts[i + 1]);
  if (fechada && pts.length > 2) s += dist(pts[pts.length - 1], pts[0]);
  return s;
}

/** Reamostra um caminho fechado em n pontos igualmente espaçados (vértices da nuvem). */
export function reamostrarFechado(pts: P[], n: number): P[] {
  const fech = [...pts, pts[0]];
  const total = perimetro(pts, true);
  if (total === 0 || n < 3) return pts.slice();
  const passo = total / n;
  const out: P[] = [];
  let seg = 0, acumulado = 0;
  for (let i = 0; i < n; i++) {
    const alvo = i * passo;
    while (seg < fech.length - 2 && acumulado + dist(fech[seg], fech[seg + 1]) < alvo) {
      acumulado += dist(fech[seg], fech[seg + 1]);
      seg++;
    }
    const a = fech[seg], b = fech[seg + 1];
    const l = dist(a, b) || 1;
    const t = Math.min(1, (alvo - acumulado) / l);
    out.push({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t });
  }
  return out;
}

/** Área com sinal (fórmula do laço). */
export function areaComSinal(pts: P[]): number {
  let s = 0;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[i], b = pts[(i + 1) % pts.length];
    s += a.x * b.y - b.x * a.y;
  }
  return s / 2;
}

/** Pontos de um arco de polilinha com bulge (DXF) entre a e b, em coordenadas do desenho. */
export function arcoBulge(a: P, b: P, bulge: number, passos = 12): P[] {
  const ang = 4 * Math.atan(bulge);
  const c = dist(a, b);
  if (c === 0 || Math.abs(bulge) < 1e-9) return [b];
  const r = c / (2 * Math.sin(Math.abs(ang) / 2));
  const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
  const h = Math.sqrt(Math.max(0, r * r - (c / 2) ** 2));
  const ux = (b.x - a.x) / c, uy = (b.y - a.y) / c;
  // centro à esquerda da corda para bulge > 0 com ângulo < 180°
  const lado = (bulge > 0 ? 1 : -1) * (Math.abs(ang) > Math.PI ? -1 : 1);
  const cx = mx - uy * h * lado, cy = my + ux * h * lado;
  const a0 = Math.atan2(a.y - cy, a.x - cx);
  const out: P[] = [];
  for (let i = 1; i <= passos; i++) {
    const t = a0 + (ang * i) / passos;
    out.push({ x: cx + r * Math.cos(t), y: cy + r * Math.sin(t) });
  }
  return out;
}

export function novoId(): string {
  const b = new Uint8Array(6);
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
}
