// Visualizador da planta: dxf-viewer (WebGL) + canvas 2D por cima com marcações e prévia.
//
// A câmera é controlada aqui (não pelos controles do dxf-viewer), para separar caneta, dedo e
// mouse. Estado da vista: centro (cx, cy) em coordenadas de CENA e k = px por unidade.
// Cena = desenho − origin (o dxf-viewer subtrai `origin` de tudo para manter precisão em float32).
import { DxfViewer } from "dxf-viewer";
import { Color } from "three";
import fonteNoto from "../fontes/NotoSans-Regular.ttf?url";
import type { Caixa, DefinicaoBloco, Entidade, Marcacao, ModoSelecao, Previa, TipoMarcacao } from "../tipos";
import {
  type Paleta, type Transformacao, caixaMarcacoes, desenharMarcacao, desenharPrevia, desenharSelecao,
  distanciaMarcacao, ehArea, tocaMarcacao,
} from "./desenho";
import { type P, novoId, perimetro, reamostrarFechado, simplificar } from "./geometria";

export type Ferramenta = "mao" | TipoMarcacao | "borracha";

export interface OpcoesPlanta {
  aoMudarMarcacoes?: (m: Marcacao[]) => void;
  aoMudarVista?: () => void;
  /** Pede o texto de uma nota na posição de tela; resolve null se o usuário desistir. */
  pedirTexto?: (tela: P) => Promise<string | null>;
  aoUsarCaneta?: () => void;
  /** Toque curto (sem arrastar) sobre uma marcação existente. */
  aoTocarMarcacao?: (m: Marcacao | null) => void;
  /** Marcação de área recém-desenhada. */
  aoCriarMarcacao?: (m: Marcacao) => void;
}

/** Zona do mapa do projeto desenhada por cima da planta (contorno e nome translúcidos). */
export interface ZonaVisual { id: string; nome: string; caixa: number[]; destaque?: boolean }

/** Comando de CAD ativo (ferramentas de edição): a caneta/mouse (e o dedo, com "dedo desenha")
 *  deixam de marcar e passam a apontar/clicar pontos. Dois dedos continuam movendo a planta. */
export interface ComandoPlanta {
  /** encostou (dedo, caneta ou botão do mouse): o comando pode já consultar o snap desse ponto */
  descer?(p: P, tela: P): void;
  /** ponteiro se movendo (pairando ou pressionado), em coordenadas do desenho e de tela */
  mirar(p: P, tela: P, pressionado: boolean): void;
  /** soltou: clique no ponto (com caneta/dedo vale o ponto onde soltou, depois de mirar) */
  clicar(p: P, tela: P): void;
  /** a etapa atual aceita arrastar uma caixa (seleção)? */
  aceitaArraste(): boolean;
  arrastar(a: P, b: P, final: boolean): void;
  desenhar(ctx: CanvasRenderingContext2D, T: Transformacao, pal: Paleta): void;
}

/** Captura de deslocamento (mover/copiar): o próximo arraste vai de um ponto base ao destino. */
export type AoDeslocar = (dx: number, dy: number, final: boolean) => void;

interface Ponteiro { x: number; y: number; tipo: string }

type Gesto =
  | { tipo: "nenhum" }
  | { tipo: "pan"; id: number; ultimo: P; inicio: P; moveu: boolean }
  | { tipo: "deslocar"; id: number; base: P }
  | { tipo: "comando"; id: number; inicio: P; moveu: boolean }
  | { tipo: "pinca"; mundo: P; k0: number; d0: number }
  | { tipo: "desenho"; id: number; ferramenta: Ferramenta; pontos: P[]; inicio: number; dedo: boolean }
  | { tipo: "borracha"; id: number };

const PALETAS: Record<"claro" | "escuro", Paleta & { fundo: string }> = {
  claro: {
    fundo: "#f6f7f4", caneta: "#2340c8", halo: "rgba(246,247,244,0.92)",
    adicionada: "#16884a", removida: "#d0302a", modificada: "#c98a00", antes: "#8a9198", rotulo: "#22272b",
    cruzando: "#1f8f3a", selecao: "#1d6fe0",
  },
  escuro: {
    fundo: "#1b2026", caneta: "#8da2ff", halo: "rgba(27,32,38,0.9)",
    adicionada: "#3fcf7f", removida: "#ff5f55", modificada: "#ffc02e", antes: "#7d8792", rotulo: "#dfe5ea",
    cruzando: "#56d77a", selecao: "#5aa9ff",
  },
};

export class Planta {
  readonly viewer: DxfViewer;
  private sob: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private W = 1;
  private H = 1;
  private cx = 0;
  private cy = 0;
  private k = 1;
  private origem: P = { x: 0, y: 0 };
  private carregada = false;
  private quadroPendente = 0;
  private cameraSuja = false;
  private aplicandoVista = false;
  private ponteiros = new Map<number, Ponteiro>();
  private gesto: Gesto = { tipo: "nenhum" };
  private canetaAbaixada = false;
  private canetaVistaEm = 0;
  private tema: "claro" | "escuro" = "claro";
  private marcs: Marcacao[] = [];
  private previa: Previa | null = null;
  private blocos = new Map<string, DefinicaoBloco>();
  private ro: ResizeObserver;
  private modos = new Map<string, ModoSelecao>();
  private selecao: Entidade[] | null = null;
  private zonas: ZonaVisual[] | null = null;
  private destacada: string | null = null;
  /** Marcações de pedidos já enviados: esmaecidas, sem toque, só referência visual. */
  private antigas: Marcacao[] = [];
  /** Marcações de uma mensagem tocada no chat: desenhadas por cima, em destaque. */
  private realce: Marcacao[] = [];
  private captura: AoDeslocar | null = null;
  private fantasma: { dx: number; dy: number } | null = null;
  private cmd: ComandoPlanta | null = null;
  ferramenta: Ferramenta = "retangulo";
  dedoDesenha = false;

  constructor(private recipiente: HTMLElement, private op: OpcoesPlanta = {}) {
    const base = document.createElement("div");
    base.className = "planta-webgl";
    recipiente.appendChild(base);
    this.viewer = new DxfViewer(base, {
      autoResize: true,
      clearColor: new Color(PALETAS.claro.fundo),
      antialias: true,
      colorCorrection: true,
      blackWhiteInversion: true,
      sceneOptions: { textOptions: { fallbackChar: "?" } } as any,
    });
    this.sob = document.createElement("canvas");
    this.sob.className = "planta-sobreposicao";
    recipiente.appendChild(this.sob);
    this.ctx = this.sob.getContext("2d")!;
    this.ro = new ResizeObserver(() => this.redimensionar());
    this.ro.observe(recipiente);
    this.redimensionar();
    this.viewer.Subscribe("viewChanged", () => {
      if (this.aplicandoVista) return;
      this.lerCamera();
      this.agendar();
    });
    this.viewer.Subscribe("resized", () => { this.lerCamera(); this.agendar(); });
    this.ligarEntrada();
  }

  // ------------------------------------------------------------------ carga

  async carregar(url: string, manterVista: boolean, progresso?: (fase: string, f: number | null) => void) {
    const vistaAntes = manterVista && this.carregada ? this.vistaDesenho() : null;
    this.carregada = false;
    await this.viewer.Load({
      url,
      fonts: [new URL(fonteNoto, location.href).href],
      progressCbk: (fase, feito, total) => progresso?.(fase, total ? feito / total : null),
      workerFactory: () => new Worker(new URL("./dxf-worker.ts", import.meta.url), { type: "module" }),
    });
    // Desligamos os controles do dxf-viewer: a entrada é toda nossa.
    const ctrl = (this.viewer as any).controls;
    if (ctrl) { ctrl.enabled = false; ctrl.dispose?.(); }
    const o = this.viewer.GetOrigin();
    this.origem = o ? { x: o.x, y: o.y } : { x: 0, y: 0 };
    this.carregada = true;
    if (vistaAntes) {
      this.k = this.W / vistaAntes.largura;
      this.cx = vistaAntes.cx - this.origem.x;
      this.cy = vistaAntes.cy - this.origem.y;
      this.aplicarCamera();
    } else {
      this.lerCamera();
    }
    this.agendar();
  }

  destruir() {
    this.ro.disconnect();
    cancelAnimationFrame(this.quadroPendente);
    this.viewer.Destroy();
    this.recipiente.innerHTML = "";
  }

  // ------------------------------------------------------------------ câmera

  private redimensionar() {
    const r = this.recipiente.getBoundingClientRect();
    const W = Math.max(1, Math.floor(r.width)), H = Math.max(1, Math.floor(r.height));
    const dpr = window.devicePixelRatio || 1;
    this.W = W; this.H = H;
    this.sob.width = Math.round(W * dpr);
    this.sob.height = Math.round(H * dpr);
    this.sob.style.width = W + "px";
    this.sob.style.height = H + "px";
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.agendar();
  }

  private lerCamera() {
    const cam = this.viewer.GetCamera();
    const largura = (cam.right - cam.left) / (cam.zoom || 1);
    const W = (this.viewer as any).canvasWidth || this.W;
    if (largura > 0) this.k = W / largura;
    this.cx = cam.position.x;
    this.cy = cam.position.y;
  }

  private aplicarCamera() {
    this.aplicandoVista = true;
    try {
      const W = (this.viewer as any).canvasWidth || this.W;
      this.viewer.SetView({ x: this.cx, y: this.cy, z: 0 } as any, W / this.k);
      this.viewer.Render();
    } finally {
      this.aplicandoVista = false;
    }
    this.op.aoMudarVista?.();
  }

  private agendar(camera = false) {
    if (camera) this.cameraSuja = true;
    if (this.quadroPendente) return;
    this.quadroPendente = requestAnimationFrame(() => {
      this.quadroPendente = 0;
      if (this.cameraSuja && this.carregada) { this.cameraSuja = false; this.aplicarCamera(); }
      this.desenhar();
    });
  }

  /** tela → desenho */
  telaParaDesenho(x: number, y: number): P {
    return { x: this.cx + (x - this.W / 2) / this.k + this.origem.x, y: this.cy - (y - this.H / 2) / this.k + this.origem.y };
  }

  private get T(): Transformacao {
    const { cx, cy, k, W, H, origem } = this;
    return { k, tela: (x, y) => ({ x: W / 2 + (x - origem.x - cx) * k, y: H / 2 - (y - origem.y - cy) * k }) };
  }

  /** Quantas unidades do desenho cabem em 1 px de tela (precisão útil de um arraste). */
  get unidadesPorPx() { return 1 / this.k; }
  get capturando() { return !!this.captura; }

  get comando() { return this.cmd; }
  set comando(c: ComandoPlanta | null) {
    this.cmd = c;
    if (this.gesto.tipo === "comando") this.gesto = { tipo: "nenhum" };
    this.sob.classList.toggle("com-comando", !!c);
    this.agendar();
  }
  /** redesenha a sobreposição (o comando chama ao mudar o que mostra) */
  redesenhar() { this.agendar(); }

  /** desenho → tela (px relativos à planta) */
  desenhoParaTela(x: number, y: number): P { return this.T.tela(x, y); }

  vistaDesenho() {
    return { cx: this.cx + this.origem.x, cy: this.cy + this.origem.y, largura: this.W / this.k };
  }

  /** Caixa visível em coordenadas do desenho (vai como `regiao` no pedido). */
  vistaAtual(): Caixa {
    const a = this.telaParaDesenho(0, this.H), b = this.telaParaDesenho(this.W, 0);
    return { x0: a.x, y0: a.y, x1: b.x, y1: b.y };
  }

  /** A caixa (desenho) já está inteira na tela? */
  caixaVisivel(c: Caixa): boolean {
    const v = this.vistaAtual();
    return c.x0 >= v.x0 && c.x1 <= v.x1 && c.y0 >= v.y0 && c.y1 <= v.y1;
  }

  private zoomEm(tela: P, fator: number) {
    const antes = this.telaParaDesenho(tela.x, tela.y);
    this.k = Math.min(1e7, Math.max(1e-7, this.k * fator));
    this.cx = antes.x - this.origem.x - (tela.x - this.W / 2) / this.k;
    this.cy = antes.y - this.origem.y + (tela.y - this.H / 2) / this.k;
    this.agendar(true);
  }

  /** Enquadra a caixa. `fracaoMin`: largura mínima como fração da extensão do desenho
   *  (uma tomada sozinha não vira tela cheia, em qualquer unidade). */
  zoomCaixa(c: Caixa, folga = 0.35, fracaoMin = 0) {
    const b = this.viewer.GetBounds();
    const larguraMin = b && fracaoMin ? Math.max(b.maxX - b.minX, b.maxY - b.minY) * fracaoMin : 0;
    let w = Math.max(c.x1 - c.x0, larguraMin), h = Math.max(c.y1 - c.y0, larguraMin * (this.H / this.W));
    if (w <= 0 && h <= 0) w = h = 1000;
    const kx = this.W / (w * (1 + folga)), ky = this.H / (h * (1 + folga));
    this.k = Math.min(kx, ky);
    this.cx = (c.x0 + c.x1) / 2 - this.origem.x;
    this.cy = (c.y0 + c.y1) / 2 - this.origem.y;
    this.agendar(true);
  }

  ajustarAoDesenho() {
    const b = this.viewer.GetBounds();
    if (!b) return;
    this.zoomCaixa({ x0: b.minX, y0: b.minY, x1: b.maxX, y1: b.maxY }, 0.08);
  }

  aproximar(fator: number) { this.zoomEm({ x: this.W / 2, y: this.H / 2 }, fator); }

  // ------------------------------------------------------------------ estado visual

  setTema(t: "claro" | "escuro") {
    this.tema = t;
    try { this.viewer.SetClearColor(PALETAS[t].fundo); } catch { /* sem WebGL */ }
    this.agendar();
  }

  get marcacoes() { return this.marcs; }

  setMarcacoes(m: Marcacao[]) { this.marcs = m; this.agendar(); }

  private mudouMarcacoes() { this.op.aoMudarMarcacoes?.(this.marcs.slice()); this.agendar(); }

  removerMarcacoes(ids: string[]) {
    const s = new Set(ids);
    this.marcs = this.marcs.filter((m) => !s.has(m.id));
    this.mudouMarcacoes();
  }

  adicionarMarcacao(m: Marcacao) {
    if (this.marcs.some((x) => x.id === m.id)) return;
    this.marcs = [...this.marcs, m];
    this.mudouMarcacoes();
  }

  desfazer() { if (this.marcs.length) { this.marcs = this.marcs.slice(0, -1); this.mudouMarcacoes(); } }

  limparMarcacoes() { this.marcs = []; this.mudouMarcacoes(); }

  caixaDasMarcacoes() { return caixaMarcacoes(this.marcs); }

  // ------------------------------------------------------------------ seleção e ações diretas

  /** Janela ou cruzando. Retângulo: da esquerda para a direita = janela (como no AutoCAD). */
  modoDe(m: Marcacao): ModoSelecao {
    const fixo = this.modos.get(m.id);
    if (fixo) return fixo;
    if (m.modo) return m.modo; // marcação já enviada guarda o modo que a tela mostrava
    if (m.tipo === "retangulo" && m.pontos.length >= 2) return m.pontos[1][0] >= m.pontos[0][0] ? "janela" : "cruzando";
    return "janela";
  }

  setModo(id: string, modo: ModoSelecao) { this.modos.set(id, modo); this.agendar(); }

  /** Marcação com borda reforçada (a que está com o menu aberto). */
  setDestacada(id: string | null) { this.destacada = id; this.agendar(); }

  setSelecao(ents: Entidade[] | null) { this.selecao = ents; this.agendar(); }

  /** Zonas do mapa do projeto por cima da planta (null apaga). */
  setZonas(z: ZonaVisual[] | null) { this.zonas = z && z.length ? z : null; this.agendar(); }
  get selecaoAtual() { return this.selecao; }

  /** Liga/desliga a captura de deslocamento (mover/copiar). */
  setCaptura(f: AoDeslocar | null) {
    this.captura = f;
    if (!f) this.fantasma = null;
    this.agendar();
  }

  setFantasma(dx: number, dy: number) { this.fantasma = { dx, dy }; this.agendar(); }

  /** Caixa da marcação em px de tela (para posicionar o menu). */
  caixaTela(m: Marcacao) {
    const c = caixaMarcacoes([m]);
    if (!c) return null;
    const T = this.T, a = T.tela(c.x0, c.y1), b = T.tela(c.x1, c.y0);
    return { x0: a.x, y0: a.y, x1: b.x, y1: b.y, W: this.W, H: this.H };
  }

  private marcacaoEm(p: P): Marcacao | null {
    const T = this.T;
    for (let i = this.marcs.length - 1; i >= 0; i--) if (tocaMarcacao(this.marcs[i], p, T)) return this.marcs[i];
    return null;
  }

  setAntigas(m: Marcacao[]) { this.antigas = m; this.agendar(); }
  setRealce(m: Marcacao[] | null) { this.realce = m ?? []; this.agendar(); }

  setPrevia(p: Previa | null) { this.previa = p; this.agendar(); }

  setBlocos(b: DefinicaoBloco[]) { this.blocos = new Map(b.map((x) => [x.nome, x])); this.agendar(); }

  camadas() { return Array.from(this.viewer.GetLayers(true)); }

  mostrarCamada(nome: string, sim: boolean) { this.viewer.ShowLayer(nome, sim); this.viewer.Render(); }

  // ------------------------------------------------------------------ desenho da sobreposição

  private desenhar() {
    const { ctx } = this;
    ctx.clearRect(0, 0, this.W, this.H);
    // Um pixel quase invisível força o Chrome a apresentar o quadro mesmo quando só houve
    // clearRect (sem isso, a camada podia ficar mostrando a marcação/prévia antiga).
    ctx.fillStyle = "rgba(128,128,128,0.004)";
    ctx.fillRect(0, 0, 1, 1);
    if (!this.carregada) return;
    const T = this.T, pal = PALETAS[this.tema];
    if (this.zonas) this.desenharZonas(ctx, T);
    if (this.previa) desenharPrevia(ctx, this.previa, T, pal, this.blocos);
    if (this.selecao?.length) desenharSelecao(ctx, this.selecao, T, pal.selecao);
    if (this.antigas.length) {
      const emRealce = new Set(this.realce.map((m) => m.id));
      ctx.save(); ctx.globalAlpha = 0.3;
      for (const m of this.antigas) if (!emRealce.has(m.id)) desenharMarcacao(ctx, m, T, pal, false, this.modoDe(m));
      ctx.restore();
    }
    for (const m of this.realce) desenharMarcacao(ctx, m, T, pal, false, this.modoDe(m), true);
    for (const m of this.marcs) desenharMarcacao(ctx, m, T, pal, false, this.modoDe(m), m.id === this.destacada);
    if (this.cmd) { ctx.save(); this.cmd.desenhar(ctx, T, pal); ctx.restore(); }
    const g = this.gesto;
    if (g.tipo === "desenho" && g.pontos.length) {
      const m = this.marcacaoDoGesto(g, true);
      if (m) desenharMarcacao(ctx, m, T, pal, true, this.modoDe(m));
    }
    const f = this.fantasma;
    if (f && (f.dx || f.dy)) {
      if (this.selecao?.length) desenharSelecao(ctx, this.selecao, T, pal.modificada, f.dx, f.dy, true);
      const m = this.marcs.find((x) => x.id === this.destacada);
      if (m) {
        const mov = { ...m, pontos: m.pontos.map(([x, y]) => [x + f.dx, y + f.dy] as [number, number]) };
        ctx.save(); ctx.globalAlpha = 0.6; desenharMarcacao(ctx, mov, T, { ...pal, caneta: pal.modificada, cruzando: pal.modificada }, true); ctx.restore();
        // vetor do deslocamento a partir do centro da marcação
        const c = caixaMarcacoes([m])!;
        const a = T.tela((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2), b = T.tela((c.x0 + c.x1) / 2 + f.dx, (c.y0 + c.y1) / 2 + f.dy);
        ctx.save(); ctx.strokeStyle = pal.modificada; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
        ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
        ctx.setLineDash([]); ctx.fillStyle = pal.modificada; ctx.beginPath(); ctx.arc(b.x, b.y, 4, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      }
    }
  }

  private desenharZonas(ctx: CanvasRenderingContext2D, T: Transformacao) {
    const claro = this.tema === "claro";
    ctx.save();
    ctx.font = "600 12px system-ui, sans-serif";
    ctx.textBaseline = "top";
    for (const z of [...this.zonas!].sort((a, b) => +!!a.destaque - +!!b.destaque)) {
      const a = T.tela(z.caixa[0], z.caixa[3]), b = T.tela(z.caixa[2], z.caixa[1]);
      const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y), w = Math.abs(b.x - a.x), h = Math.abs(b.y - a.y);
      if (x > this.W || y > this.H || x + w < 0 || y + h < 0 || (w < 3 && h < 3)) continue;
      const cor = z.destaque ? "217,119,6" : claro ? "37,99,235" : "96,165,250";
      ctx.fillStyle = `rgba(${cor},${z.destaque ? 0.22 : 0.08})`;
      ctx.strokeStyle = `rgba(${cor},${z.destaque ? 0.95 : 0.6})`;
      ctx.lineWidth = z.destaque ? 3 : 1.5;
      ctx.fillRect(x, y, w, h);
      ctx.strokeRect(x, y, w, h);
      if (w > 28 && h > 14) {
        ctx.save();
        ctx.beginPath(); ctx.rect(x, y, w, h); ctx.clip();
        const nome = z.nome;
        const tw = ctx.measureText(nome).width;
        ctx.fillStyle = claro ? "rgba(255,255,255,0.75)" : "rgba(0,0,0,0.6)";
        ctx.fillRect(x + 2, y + 2, Math.min(tw + 8, w - 4), 17);
        ctx.fillStyle = `rgb(${cor})`;
        ctx.fillText(nome, x + 6, y + 5);
        ctx.restore();
      }
    }
    ctx.restore();
  }

  // ------------------------------------------------------------------ entrada

  private ligarEntrada() {
    const el = this.sob;
    el.addEventListener("pointerdown", (e) => this.aoDescer(e));
    el.addEventListener("pointermove", (e) => this.aoMover(e));
    el.addEventListener("pointerup", (e) => this.aoSubir(e, false));
    el.addEventListener("pointercancel", (e) => this.aoSubir(e, true));
    el.addEventListener("pointerleave", (e) => { if (e.pointerType === "pen") this.canetaVistaEm = performance.now(); });
    el.addEventListener("wheel", (e) => this.aoRolar(e), { passive: false });
    el.addEventListener("contextmenu", (e) => e.preventDefault());
    // Safari (iPhone) dispara gesturestart na pinça além dos pointer events
    el.addEventListener("gesturestart", (e) => e.preventDefault());
  }

  private local(e: PointerEvent | WheelEvent): P {
    const r = this.sob.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  /** Rejeição de palma: toque ignorado com a caneta encostada ou usada há menos de 700 ms. */
  private palma(e: PointerEvent) {
    return e.pointerType === "touch" && (this.canetaAbaixada || performance.now() - this.canetaVistaEm < 700);
  }

  private aoDescer(e: PointerEvent) {
    if (!this.carregada) return;
    const p = this.local(e);
    if (e.pointerType === "pen") {
      this.canetaAbaixada = true;
      this.canetaVistaEm = performance.now();
      this.op.aoUsarCaneta?.();
      // a caneta encostou: descarta o que os dedos (palma) estavam fazendo
      for (const [id, pt] of this.ponteiros) if (pt.tipo === "touch") this.ponteiros.delete(id);
      if (this.gesto.tipo !== "nenhum") this.gesto = { tipo: "nenhum" };
    }
    if (this.palma(e)) return;
    e.preventDefault();
    this.ponteiros.set(e.pointerId, { x: p.x, y: p.y, tipo: e.pointerType });
    try { this.sob.setPointerCapture(e.pointerId); } catch { /* ok */ }

    if (this.cmd) {
      const toques = [...this.ponteiros.values()].filter((q) => q.tipo === "touch");
      const usa = e.pointerType === "pen" ? e.button !== 5
        : e.pointerType === "mouse" ? e.button === 0
        : this.dedoDesenha && toques.length === 1;
      if (usa) {
        this.gesto = { tipo: "comando", id: e.pointerId, inicio: p, moveu: false };
        const q = this.telaParaDesenho(p.x, p.y);
        this.cmd.descer?.(q, p);
        this.cmd.mirar(q, p, true);
        return;
      }
    }
    if (this.captura && (e.pointerType !== "mouse" || e.button === 0)) {
      const toques = [...this.ponteiros.values()].filter((q) => q.tipo === "touch");
      if (e.pointerType !== "touch" || toques.length === 1) {
        this.gesto = { tipo: "deslocar", id: e.pointerId, base: this.telaParaDesenho(p.x, p.y) };
        return;
      }
    }
    if (e.pointerType === "touch") {
      const toques = [...this.ponteiros.values()].filter((q) => q.tipo === "touch");
      if (toques.length >= 2) {
        // segundo dedo: vira pinça; descarta traço de dedo que tinha começado
        this.iniciarPinca();
        return;
      }
      if (this.dedoDesenha && this.ferramenta !== "mao") this.iniciarFerramenta(e.pointerId, p, true);
      else this.gesto = { tipo: "pan", id: e.pointerId, ultimo: p, inicio: p, moveu: false };
      this.agendar();
      return;
    }
    if (e.pointerType === "mouse" && e.button === 1) { this.gesto = { tipo: "pan", id: e.pointerId, ultimo: p, inicio: p, moveu: false }; return; }
    if (e.pointerType === "mouse" && e.button !== 0) return;
    if (this.ferramenta === "mao" || (e.pointerType === "pen" && e.button === 5)) {
      this.gesto = { tipo: "pan", id: e.pointerId, ultimo: p, inicio: p, moveu: false };
      return;
    }
    this.iniciarFerramenta(e.pointerId, p, false);
  }

  private iniciarFerramenta(id: number, p: P, dedo: boolean) {
    if (this.ferramenta === "borracha") {
      this.gesto = { tipo: "borracha", id };
      this.apagarEm(p);
      return;
    }
    this.gesto = { tipo: "desenho", id, ferramenta: this.ferramenta, pontos: [p], inicio: performance.now(), dedo };
    this.agendar();
  }

  private iniciarPinca() {
    const t = [...this.ponteiros.values()].filter((q) => q.tipo === "touch");
    if (t.length < 2) return;
    const m = { x: (t[0].x + t[1].x) / 2, y: (t[0].y + t[1].y) / 2 };
    const d = Math.max(1, Math.hypot(t[0].x - t[1].x, t[0].y - t[1].y));
    this.gesto = { tipo: "pinca", mundo: this.telaParaDesenho(m.x, m.y), k0: this.k, d0: d };
    this.agendar();
  }

  private aoMover(e: PointerEvent) {
    if (e.pointerType === "pen") this.canetaVistaEm = performance.now();
    const pt = this.ponteiros.get(e.pointerId);
    if (!pt) {
      // pairando (mouse ou caneta sem encostar): o comando acompanha para snap e prévia
      if (this.cmd && this.carregada && e.pointerType !== "touch") {
        const p = this.local(e);
        this.cmd.mirar(this.telaParaDesenho(p.x, p.y), p, false);
      }
      return;
    }
    const p = this.local(e);
    pt.x = p.x; pt.y = p.y;
    const g = this.gesto;
    if (g.tipo === "comando" && g.id === e.pointerId) {
      if (!g.moveu && Math.hypot(p.x - g.inicio.x, p.y - g.inicio.y) > 6) g.moveu = true;
      if (g.moveu && this.cmd?.aceitaArraste()) {
        this.cmd.arrastar(this.telaParaDesenho(g.inicio.x, g.inicio.y), this.telaParaDesenho(p.x, p.y), false);
      } else this.cmd?.mirar(this.telaParaDesenho(p.x, p.y), p, true);
      return;
    }
    if (g.tipo === "deslocar" && g.id === e.pointerId) {
      const q = this.telaParaDesenho(p.x, p.y);
      this.fantasma = { dx: q.x - g.base.x, dy: q.y - g.base.y };
      this.captura?.(this.fantasma.dx, this.fantasma.dy, false);
      this.agendar();
    } else if (g.tipo === "pan" && g.id === e.pointerId) {
      if (!g.moveu && Math.hypot(p.x - g.inicio.x, p.y - g.inicio.y) > 6) g.moveu = true;
      this.cx -= (p.x - g.ultimo.x) / this.k;
      this.cy += (p.y - g.ultimo.y) / this.k;
      g.ultimo = p;
      this.agendar(true);
    } else if (g.tipo === "pinca" && e.pointerType === "touch") {
      const t = [...this.ponteiros.values()].filter((q) => q.tipo === "touch");
      if (t.length < 2) return;
      const m = { x: (t[0].x + t[1].x) / 2, y: (t[0].y + t[1].y) / 2 };
      const d = Math.max(1, Math.hypot(t[0].x - t[1].x, t[0].y - t[1].y));
      this.k = g.k0 * (d / g.d0);
      this.cx = g.mundo.x - this.origem.x - (m.x - this.W / 2) / this.k;
      this.cy = g.mundo.y - this.origem.y + (m.y - this.H / 2) / this.k;
      this.agendar(true);
    } else if (g.tipo === "desenho" && g.id === e.pointerId) {
      const eventos = typeof e.getCoalescedEvents === "function" ? e.getCoalescedEvents() : [e];
      for (const ce of eventos.length ? eventos : [e]) {
        const q = this.local(ce);
        const ult = g.pontos[g.pontos.length - 1];
        if (Math.hypot(q.x - ult.x, q.y - ult.y) >= 1.5) g.pontos.push(q);
      }
      this.agendar();
    } else if (g.tipo === "borracha" && g.id === e.pointerId) {
      this.apagarEm(p);
    }
  }

  private aoSubir(e: PointerEvent, cancelado: boolean) {
    if (e.pointerType === "pen") { this.canetaAbaixada = false; this.canetaVistaEm = performance.now(); }
    if (!this.ponteiros.has(e.pointerId)) return;
    this.ponteiros.delete(e.pointerId);
    const g = this.gesto;
    if (g.tipo === "pinca") {
      // sobrou um dedo: continua como pan, sem salto
      const resto = [...this.ponteiros.entries()].find(([, q]) => q.tipo === "touch");
      this.gesto = resto ? { tipo: "pan", id: resto[0], ultimo: { x: resto[1].x, y: resto[1].y }, inicio: { x: resto[1].x, y: resto[1].y }, moveu: true } : { tipo: "nenhum" };
      return;
    }
    if (g.tipo === "desenho" && g.id === e.pointerId) {
      this.gesto = { tipo: "nenhum" };
      if (!cancelado) void this.concluirDesenho(g);
      this.agendar();
      return;
    }
    if (g.tipo === "comando" && g.id === e.pointerId) {
      this.gesto = { tipo: "nenhum" };
      if (cancelado || !this.cmd) return;
      const p = this.local(e);
      if (g.moveu && this.cmd.aceitaArraste()) this.cmd.arrastar(this.telaParaDesenho(g.inicio.x, g.inicio.y), this.telaParaDesenho(p.x, p.y), true);
      else this.cmd.clicar(this.telaParaDesenho(p.x, p.y), p);
      return;
    }
    if (g.tipo === "deslocar" && g.id === e.pointerId) {
      this.gesto = { tipo: "nenhum" };
      if (!cancelado && this.fantasma) this.captura?.(this.fantasma.dx, this.fantasma.dy, true);
      return;
    }
    if (g.tipo === "pan" && g.id === e.pointerId) {
      this.gesto = { tipo: "nenhum" };
      // toque curto com a mão (ou com o dedo que só move): abre o menu da marcação tocada
      if (!g.moveu && !cancelado && !this.cmd) this.op.aoTocarMarcacao?.(this.marcacaoEm(g.inicio));
      return;
    }
    if (g.tipo === "borracha" && g.id === e.pointerId) this.gesto = { tipo: "nenhum" };
  }

  private aoRolar(e: WheelEvent) {
    if (!this.carregada) return;
    e.preventDefault();
    let dy = e.deltaY;
    if (e.deltaMode === 1) dy *= 16;
    else if (e.deltaMode === 2) dy *= this.H;
    // ctrl+rodinha = pinça do touchpad: mais sensível
    const fator = Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.0018));
    this.zoomEm(this.local(e), fator);
  }

  private apagarEm(p: P) {
    const T = this.T;
    const antes = this.marcs.length;
    this.marcs = this.marcs.filter((m) => distanciaMarcacao(m, p, T) > 12);
    if (this.marcs.length !== antes) this.mudouMarcacoes();
  }

  /** Converte o gesto em marcação (em coordenadas do desenho). */
  private marcacaoDoGesto(g: Extract<Gesto, { tipo: "desenho" }>, rascunho: boolean): Marcacao | null {
    const d = (p: P): [number, number] => { const q = this.telaParaDesenho(p.x, p.y); return [q.x, q.y]; };
    const pts = g.pontos, a = pts[0], b = pts[pts.length - 1];
    const tipo = g.ferramenta as TipoMarcacao;
    switch (g.ferramenta) {
      case "retangulo": case "circulo": case "seta": case "elipse":
        return { id: "rascunho", tipo, pontos: [d(a), d(b)] };
      case "livre": {
        const s = rascunho ? pts : simplificar(pts, 0.8);
        return { id: "rascunho", tipo, pontos: s.map(d) };
      }
      case "nuvem": {
        if (rascunho) return { id: "rascunho", tipo, pontos: pts.map(d) };
        const s = simplificar(pts, 1.5);
        const per = perimetro(s, true);
        const n = Math.max(8, Math.round(per / 22));
        return { id: "rascunho", tipo, pontos: reamostrarFechado(s, n).map(d) };
      }
      case "texto":
        return null;
    }
    return null;
  }

  private async concluirDesenho(g: Extract<Gesto, { tipo: "desenho" }>) {
    const pts = g.pontos, a = pts[0], b = pts[pts.length - 1];
    const arraste = Math.hypot(b.x - a.x, b.y - a.y);
    let tam = 0;
    for (const p of pts) tam = Math.max(tam, Math.hypot(p.x - a.x, p.y - a.y));
    let m: Marcacao | null = null;
    // toque curto sobre uma marcação: menu de ações (em vez de criar outra)
    if (arraste < 6 && tam < 6) {
      const tocada = this.marcacaoEm(a);
      if (tocada || g.ferramenta !== "texto") { this.op.aoTocarMarcacao?.(tocada); return; }
    }
    if (g.ferramenta === "texto") {
      const texto = (await this.op.pedirTexto?.(b))?.trim();
      if (!texto) return;
      const q = this.telaParaDesenho(b.x, b.y);
      m = { id: "", tipo: "texto", pontos: [[q.x, q.y]], texto };
    } else {
      // toque sem arraste não cria marcação (evita pontinhos acidentais)
      if (g.ferramenta === "livre" ? tam < 4 : g.ferramenta === "nuvem" ? tam < 16 : arraste < 6) return;
      m = this.marcacaoDoGesto(g, false);
    }
    if (!m) return;
    m.id = novoId();
    m.pontos = m.pontos.map(([x, y]) => [Math.round(x * 1000) / 1000, Math.round(y * 1000) / 1000]);
    this.marcs = [...this.marcs, m];
    this.mudouMarcacoes();
    if (ehArea(m)) this.op.aoCriarMarcacao?.(m);
  }
}
