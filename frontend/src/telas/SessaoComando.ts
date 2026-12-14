// Estado de uma ferramenta de edição em uso: seleção → cliques → campos → envio ao núcleo.
// Fica fora do React (a planta chama direto a cada movimento do ponteiro); a barra de comando
// se redesenha pelo `mudou()`.
import { api, ErroApi } from "../api";
import {
  type ComandoResolvido, type PassoDef, NOME_SNAP, anguloDe, contornos, desenharContornos, desenharSnap, dist,
  distanciaEntidade, espelharPonto, girarPonto, medidas, num, orto, polar,
} from "../planta/comandos";
import type { Paleta, Transformacao } from "../planta/desenho";
import type { ComandoPlanta, Planta } from "../planta/Planta";
import type { Caixa, Entidade, ModoSelecao, PontoSnap, Ponto, ResultadoFerramenta } from "../tipos";
import { msgErro } from "../util";

type P = { x: number; y: number };

export interface DepsSessao {
  planta: () => Planta | null;
  projetoId: string;
  versao: () => number | undefined;
  camadaAtual: () => string | null;
  orto: () => boolean;
  snap: () => boolean;
  semPrevia: () => boolean;
  /** seleção já feita pelo menu da marcação (handles + entidades para o fantasma) */
  selecaoPronta: () => { handles: string[]; ents: Entidade[]; caixa?: Caixa | null } | null;
  /** camadas ocultas na tela: ficam fora da seleção e da escolha por toque */
  camadasOcultas: () => string[];
  aoResultado: (r: ResultadoFerramenta, c: ComandoResolvido) => Promise<void>;
  mudou: () => void;
}

const LIMITE_FANTASMA = 4000;
const RAIO_SNAP_PX = 14;

export class SessaoComando implements ComandoPlanta {
  c: ComandoResolvido;
  /** -1 = selecionando objetos; 0..n-1 = passo de clique; n = só faltam campos/enviar */
  etapa = 0;
  pontos: Record<string, Ponto> = {};
  varios: Ponto[] = [];
  handles: string[] = [];
  entsSel: Entidade[] = [];
  /** objeto tocado em cada passo "entidade" (índice do passo → handle e ponto do toque) */
  escolhidos: Record<number, { h: string; p: Ponto; e?: Entidade }> = {};
  valores: Record<string, string | boolean> = {};
  cursor: Ponto | null = null;
  cursorTela: P | null = null;
  snapAtual: PontoSnap | null = null;
  caixaSel: { a: P; b: P } | null = null;
  enviando = false;
  erro: string | null = null;
  encerrado = false;
  private snapTimer = 0;
  private snapAbort: AbortController | null = null;
  private seq = 0;
  /** escolha de objeto (ou seleção por toque) em andamento: toques novos são ignorados */
  private escolhendo = false;
  /** cliques de ponto em fila (cada um pode esperar o snap do toque) */
  private filaCliques: Promise<void> = Promise.resolve();
  /** consulta de snap disparada no toque (o dedo não passa por "pairar") */
  private snapToque: { x: number; y: number; promessa: Promise<PontoSnap | null> } | null = null;

  constructor(c: ComandoResolvido, private d: DepsSessao) {
    this.c = c;
    for (const a of [...c.campos, ...c.maisOpcoes]) {
      // só booleanos: padrão numérico fica de dica no campo (um dx=0 preenchido pularia o clique)
      if (a.tipo === "bool" && a.padrao !== undefined && a.padrao !== null) this.valores[a.nome] = !!a.padrao;
      if (c.def.iniciais?.[a.nome] !== undefined) this.valores[a.nome] = c.def.iniciais[a.nome];
    }
    if (c.precisaSelecao) {
      const pronta = d.selecaoPronta();
      if (pronta?.handles.length) {
        this.handles = pronta.handles;
        this.entsSel = pronta.ents;
        // a seleção veio do menu sem "Selecionar": busca as entidades para o fantasma da prévia
        if (!pronta.ents.length && pronta.caixa && pronta.handles.length <= LIMITE_FANTASMA) void this.carregarFantasma(pronta.caixa);
      }
      this.etapa = this.handles.length ? 0 : -1;
    }
    this.pularPassos();
  }

  // ------------------------------------------------------------------ estado

  get passo(): PassoDef | null { return this.etapa >= 0 ? this.c.passos[this.etapa] ?? null : null; }
  get selecionando() { return this.etapa === -1; }

  argumentos(): Record<string, any> {
    const c = this.c, a: Record<string, any> = {};
    for (const arg of [...c.campos, ...c.maisOpcoes]) {
      const v = this.valores[arg.nome];
      if (v === undefined || v === "") continue;
      if (arg.tipo === "numero") { const n = num(v); if (n !== undefined) a[arg.nome] = n; }
      else if (arg.tipo === "inteiro") { const n = num(v); if (n !== undefined) a[arg.nome] = Math.round(n); }
      else if (arg.tipo === "bool") a[arg.nome] = !!v;
      else a[arg.nome] = v;
    }
    const inativos = new Set(c.passos.filter((p) => !this.passoAtivo(p)).map((p) => p.arg));
    for (const [k, v] of Object.entries(this.pontos)) if (!k.startsWith("_") && !inativos.has(k)) a[k] = v;
    for (const p of c.passos) if (p.tipo === "varios" && this.varios.length) a[p.arg] = this.varios;
    c.passos.forEach((p, i) => {
      const e = this.escolhidos[i];
      if (!e || p.tipo !== "entidade" || !this.passoAtivo(p)) return;
      if (p.acumula) {
        (a[p.arg] ??= []).push(e.h);
        if (p.pontoEm) (a[p.pontoEm] ??= []).push(e.p);
      } else {
        a[p.arg] = e.h;
        if (p.pontoEm) a[p.pontoEm] = e.p;
      }
    });
    if (c.def.derivar) {
      const ents: Record<string, Entidade> = {};
      c.passos.forEach((p, i) => { const e = this.escolhidos[i]; if (e?.e && p.tipo === "entidade") ents[p.arg] = e.e; });
      const der = c.def.derivar(this.pontos, this.valores, ents);
      for (const [k, v] of Object.entries(der)) if (a[k] === undefined) a[k] = v;
    }
    if (c.argHandles && this.handles.length) a[c.argHandles] = this.handles;
    if (c.def.usaCamada && c.args.some((x) => x.nome === "camada") && a.camada === undefined) {
      const cam = this.d.camadaAtual();
      if (cam) a.camada = cam;
    }
    return a;
  }

  /** argumentos obrigatórios que ainda faltam (rótulos) */
  faltando(): string[] {
    if (this.c.def.local) return [];
    const a = this.argumentos();
    const falta = this.c.args.filter((x) => x.obrigatorio && (a[x.nome] === undefined || a[x.nome] === "")).map((x) => x.titulo.toLowerCase());
    if (this.c.precisaSelecao && !this.handles.length) falta.unshift("objetos");
    return falta;
  }

  podeEnviar() {
    if (this.enviando || this.selecionando) return false;
    if (this.c.def.local) return false;
    // ainda há passo de clique que não pode ser pulado
    for (let i = Math.max(0, this.etapa); i < this.c.passos.length; i++) {
      const p = this.c.passos[i];
      if (p.tipo === "varios") { if (this.varios.length < 2) return false; continue; }
      if (!this.passoSatisfeito(p, i)) return false;
    }
    return this.faltando().length === 0;
  }

  /** o passo vale com os valores atuais? (cota de raio não pede p1/p2; linear não pede o círculo) */
  private passoAtivo(p: PassoDef) {
    if (p.pulaSeValor) {
      const [k, v] = p.pulaSeValor, atual = String(this.valores[k] ?? "");
      if (Array.isArray(v) ? v.includes(atual) : atual === v) return false;
    }
    if (p.soComValor && !p.soComValor[1].includes(String(this.valores[p.soComValor[0]] ?? ""))) return false;
    return true;
  }

  private passoSatisfeito(p: PassoDef, i: number) {
    if (!this.passoAtivo(p)) return true;
    if (p.tipo === "entidade") return !!this.escolhidos[i];
    if (this.pontos[p.arg]) return true;
    return !!p.pulaSe?.some((k) => !!num(this.valores[k]));
  }

  dica(): string {
    if (this.enviando) return "Enviando ao núcleo…";
    if (this.selecionando) {
      return this.handles.length
        ? `${this.handles.length.toLocaleString("pt-BR")} objeto(s) selecionado(s). Selecione mais ou toque Pronto`
        : "Selecione os objetos: arraste uma janela (→ só o que está dentro, ← tudo o que toca) ou toque um objeto";
    }
    const p = this.passo;
    if (p) return p.dica;
    const falta = this.faltando();
    if (falta.length) return `Preencha: ${falta.join(", ")}`;
    return "Tudo pronto: confira os valores e envie";
  }

  medida() {
    if (this.c.def.previa !== "medir") return null;
    const pts = this.cursor && !this.encerrado ? [...this.varios, this.cursor] : this.varios;
    return pts.length >= 2 ? medidas(pts) : null;
  }

  // ------------------------------------------------------------------ entrada da planta

  aceitaArraste() { return this.selecionando; }

  /** dedo/caneta/mouse encostou: num passo de ponto já consulta o snap daquele ponto (o toque
   *  rápido não passa por "pairar", e o clique espera essa resposta por até ~150 ms) */
  descer(p: P) {
    const passo = this.passo;
    if (!this.d.snap() || this.selecionando || !passo || passo.tipo === "entidade" || this.enviando) return;
    this.snapToque = { x: p.x, y: p.y, promessa: this.consultarSnap(p.x, p.y) };
  }

  mirar(p: P, tela: P) {
    this.cursor = [p.x, p.y];
    this.cursorTela = tela;
    this.pedirSnap();
    this.d.planta()?.redesenhar();
    if (this.c.def.previa === "medir" && this.varios.length) this.d.mudou();
  }

  arrastar(a: P, b: P, final: boolean) {
    this.caixaSel = { a, b };
    this.d.planta()?.redesenhar();
    if (!final) return;
    this.caixaSel = null;
    const modo: ModoSelecao = b.x >= a.x ? "janela" : "cruzando";
    const caixa = { x0: Math.min(a.x, b.x), y0: Math.min(a.y, b.y), x1: Math.max(a.x, b.x), y1: Math.max(a.y, b.y) };
    void this.selecionarCaixa(caixa, modo);
  }

  clicar(p: P, tela: P) {
    if (this.enviando || this.escolhendo) return;
    this.cursorTela = tela;
    const q: Ponto = [p.x, p.y];
    if (this.selecionando) { void this.selecionarToque(q); return; }
    const passo = this.passo;
    if (!passo) return;
    if (passo.tipo === "entidade") { void this.escolherEntidade(q); return; }
    // pontos: em fila, cada um esperando (pouco) o snap do toque
    this.filaCliques = this.filaCliques.then(() => this.clicarPonto(q)).catch(() => {});
  }

  /** espera o snap do ponto tocado (no máximo `ms`) e deixa em snapAtual, se houver */
  private async esperarSnap(q: Ponto, ms: number) {
    if (!this.d.snap()) return;
    const ppx = this.d.planta()?.unidadesPorPx ?? 1;
    const raio = RAIO_SNAP_PX * 1.6 * ppx;
    if (this.snapAtual && dist([this.snapAtual.x, this.snapAtual.y], q) <= raio) return;
    let t = this.snapToque;
    this.snapToque = null;
    // o dedo andou desde que encostou: pergunta pelo ponto onde soltou
    if (!t || dist([t.x, t.y], q) > raio) t = { x: q[0], y: q[1], promessa: this.consultarSnap(q[0], q[1]) };
    const s = await Promise.race([t.promessa, new Promise<null>((ok) => setTimeout(() => ok(null), ms))]);
    if (s && dist([s.x, s.y], q) <= raio) this.snapAtual = s;
  }

  private async clicarPonto(q0: Ponto) {
    if (this.enviando) return;
    await this.esperarSnap(q0, 150);
    const passo = this.passo;
    if (!passo || passo.tipo === "entidade" || this.selecionando) return;
    const q = this.pontoFinal(q0);
    this.erro = null;
    if (passo.tipo === "varios") {
      // tocar de novo no primeiro ponto fecha (polilinha/hachura) e conclui
      const ppx = this.d.planta()?.unidadesPorPx ?? 1;
      if (this.varios.length >= 3 && dist(q, this.varios[0]) < 10 * ppx) {
        if (this.c.campos.some((a) => a.nome === "fechada")) this.valores.fechada = true;
        void this.concluir();
        return;
      }
      this.varios.push(q);
      this.d.mudou();
      this.d.planta()?.redesenhar();
      return;
    }
    this.pontos[passo.arg] = q;
    this.avancar();
  }

  /** aplica snap (se perto) ou Orto (a partir do ponto base do passo) */
  private pontoFinal(q: Ponto): Ponto {
    const ppx = this.d.planta()?.unidadesPorPx ?? 1;
    if (this.snapAtual && dist([this.snapAtual.x, this.snapAtual.y], q) <= RAIO_SNAP_PX * 1.6 * ppx) return [this.snapAtual.x, this.snapAtual.y];
    const base = this.pontoBase();
    if (base && this.d.orto()) return orto(base, q);
    return q;
  }

  private pontoBase(): Ponto | null {
    const p = this.passo;
    if (!p) return null;
    if (p.tipo === "varios") return this.varios[this.varios.length - 1] ?? null;
    if (p.base && this.pontos[p.base]) return this.pontos[p.base];
    return null;
  }

  private avancar() {
    this.etapa++;
    this.pularPassos();
    this.d.mudou();
    this.d.planta()?.redesenhar();
    if (this.etapa >= this.c.passos.length && this.podeEnviar()) void this.enviar();
  }

  private pularPassos() {
    while (this.etapa >= 0 && this.etapa < this.c.passos.length && this.passoSatisfeito(this.c.passos[this.etapa], this.etapa)) this.etapa++;
  }

  /** campo mudou: pode satisfazer um passo (raio digitado pula o 2º clique) */
  definirValor(chave: string, v: string | boolean) {
    this.valores[chave] = v;
    this.erro = null;
    if (!this.selecionando) {
      // um campo pode dispensar um clique (raio digitado) ou voltar a exigir (vértice: remover → mover)
      const i = this.c.passos.findIndex((p, k) => p.tipo !== "varios" && !this.passoSatisfeito(p, k));
      if (i >= 0 && i < this.etapa) this.etapa = i;
      this.pularPassos();
    }
    this.d.mudou();
    this.d.planta()?.redesenhar();
  }

  /** Enter / botão Concluir */
  async concluir() {
    const p = this.passo;
    if (this.selecionando) { if (this.handles.length) { this.etapa = 0; this.pularPassos(); this.d.mudou(); this.d.planta()?.redesenhar(); } return; }
    if (p?.tipo === "varios") {
      if (this.varios.length < 2) { this.erro = "Clique ao menos dois pontos."; this.d.mudou(); return; }
      if (this.c.def.local) { this.encerrado = true; this.etapa = this.c.passos.length; this.d.mudou(); this.d.planta()?.redesenhar(); return; }
      this.etapa++;
      this.pularPassos();
    }
    if (this.podeEnviar()) await this.enviar();
    else { this.d.mudou(); }
  }

  /** Backspace: volta um ponto/etapa */
  voltar() {
    if (this.enviando) return;
    const p = this.passo;
    if (p?.tipo === "varios" && this.varios.length) { this.varios.pop(); }
    else if (this.etapa > 0 && this.c.passos.slice(0, this.etapa).some((x) => this.passoAtivo(x))) {
      this.etapa--;
      while (this.etapa > 0 && !this.passoAtivo(this.c.passos[this.etapa])) this.etapa--;
      const ant = this.c.passos[this.etapa];
      delete this.pontos[ant.arg];
      const tirado = this.escolhidos[this.etapa];
      delete this.escolhidos[this.etapa];
      if (tirado) { this.entsSel = this.entsSel.filter((x) => x.handle !== tirado.h); this.d.planta()?.setSelecao(this.entsSel.length ? this.entsSel : null); }
    } else if (this.c.precisaSelecao && this.handles.length) { this.handles = []; this.entsSel = []; this.etapa = -1; this.d.planta()?.setSelecao(null); }
    this.encerrado = false;
    this.d.mudou();
    this.d.planta()?.redesenhar();
  }

  /** medir de novo, sem sair da ferramenta */
  recomecar() {
    this.varios = []; this.pontos = {}; this.encerrado = false; this.etapa = 0;
    this.d.mudou(); this.d.planta()?.redesenhar();
  }

  encerrar() {
    clearTimeout(this.snapTimer);
    this.snapAbort?.abort();
    this.snapAtual = null;
  }

  // ------------------------------------------------------------------ seleção e escolha de objeto

  private async carregarFantasma(caixa: Caixa) {
    try {
      const alvo = new Set(this.handles);
      const ents = (await api.entidadesNaCaixa(this.d.projetoId, caixa, 20000)).filter((e) => alvo.has(e.handle));
      if (this.encerrado || this.entsSel.length) return;
      this.entsSel = ents;
      this.d.planta()?.setSelecao(ents);
    } catch { /* sem fantasma: a prévia do núcleo ainda mostra o resultado */ }
  }

  private async selecionarCaixa(caixa: { x0: number; y0: number; x1: number; y1: number }, modo: ModoSelecao) {
    try {
      const ocultas = this.d.camadasOcultas();
      const r = await api.selecao(this.d.projetoId, { caixa, modo, ...(ocultas.length ? { excluir_camadas: ocultas } : {}) });
      const novos = r.handles.filter((h) => !this.handles.includes(h));
      this.handles = [...this.handles, ...novos];
      if (this.handles.length <= LIMITE_FANTASMA && novos.length) {
        const alvo = new Set(novos);
        const ents = (await api.entidadesNaCaixa(this.d.projetoId, caixa, 20000)).filter((e) => alvo.has(e.handle));
        this.entsSel = [...this.entsSel, ...ents];
      }
      this.d.planta()?.setSelecao(this.entsSel);
      this.erro = r.total ? null : "Nada nessa área.";
    } catch (e) {
      this.erro = msgErro(e);
    }
    this.d.mudou();
  }

  private async entidadeEm(q: Ponto): Promise<Entidade | null> {
    const ppx = this.d.planta()?.unidadesPorPx ?? 1;
    const r = 12 * ppx;
    const ocultas = new Set(this.d.camadasOcultas());
    const ents = (await api.entidadesNaCaixa(this.d.projetoId, { x0: q[0] - r, y0: q[1] - r, x1: q[0] + r, y1: q[1] + r }, 400))
      .filter((e) => !ocultas.has(e.camada));
    let melhor: Entidade | null = null, dm = Infinity;
    for (const e of ents) { const d = distanciaEntidade(e, q, r); if (d < dm) { dm = d; melhor = e; } }
    return melhor && dm <= r * 1.5 ? melhor : null;
  }

  private async selecionarToque(q: Ponto) {
    this.escolhendo = true;
    try {
      const e = await this.entidadeEm(q);
      if (!e) { this.erro = "Nenhum objeto aqui. Toque mais perto da linha ou arraste uma janela."; this.d.mudou(); return; }
      if (this.handles.includes(e.handle)) {
        this.handles = this.handles.filter((h) => h !== e.handle);
        this.entsSel = this.entsSel.filter((x) => x.handle !== e.handle);
      } else { this.handles = [...this.handles, e.handle]; this.entsSel = [...this.entsSel, e]; }
      this.erro = null;
      this.d.planta()?.setSelecao(this.entsSel);
    } catch (err) { this.erro = msgErro(err); }
    finally { this.escolhendo = false; }
    this.d.mudou();
  }

  private async escolherEntidade(q: Ponto) {
    // a etapa é a do toque: um 2º toque rápido não pode gravar na etapa já avançada
    const etapa = this.etapa;
    this.escolhendo = true;
    try {
      const e = await this.entidadeEm(q);
      if (this.encerrado || this.etapa !== etapa) return;
      if (!e) { this.erro = "Nenhum objeto aqui. Toque em cima da linha."; this.d.mudou(); return; }
      this.escolhidos[etapa] = { h: e.handle, p: q, e };
      this.entsSel = [...this.entsSel.filter((x) => x.handle !== e.handle), e];
      this.d.planta()?.setSelecao(this.entsSel);
      this.erro = null;
      this.avancar();
    } catch (err) { this.erro = msgErro(err); this.d.mudou(); }
    finally { this.escolhendo = false; }
  }

  // ------------------------------------------------------------------ snap

  private pedirSnap() {
    clearTimeout(this.snapTimer);
    const passo = this.passo;
    if (!this.d.snap() || !passo || passo.tipo === "entidade" || !this.cursor) {
      if (this.snapAtual) { this.snapAtual = null; this.d.planta()?.redesenhar(); }
      return;
    }
    const [x, y] = this.cursor;
    // o marcador antigo some se o ponteiro se afastou dele
    const ppx = this.d.planta()?.unidadesPorPx ?? 1;
    const raio = RAIO_SNAP_PX * ppx;
    if (this.snapAtual && dist([this.snapAtual.x, this.snapAtual.y], [x, y]) > raio * 1.6) this.snapAtual = null;
    this.snapTimer = window.setTimeout(async () => {
      this.snapAbort?.abort();
      const ab = new AbortController();
      this.snapAbort = ab;
      const n = ++this.seq;
      const melhor = await this.consultarSnap(x, y, ab.signal);
      if (n !== this.seq || this.encerrado || ab.signal.aborted) return;
      this.snapAtual = melhor;
      this.d.planta()?.redesenhar();
    }, 45);
  }

  /** o ponto de encaixe mais interessante perto de (x, y), ou null (snap é opcional: erros calam) */
  private async consultarSnap(x: number, y: number, sinal?: AbortSignal): Promise<PontoSnap | null> {
    const ppx = this.d.planta()?.unidadesPorPx ?? 1;
    const raio = RAIO_SNAP_PX * ppx;
    try {
      const pts = await api.snap(this.d.projetoId, x, y, raio, this.d.versao(), sinal);
      let melhor: PontoSnap | null = null, dm = Infinity;
      for (const s of pts) {
        // interseção e extremidade ganham dos demais quando quase empatam (como no CAD)
        const peso = s.tipo === "intersecao" || s.tipo === "fim" ? 0.8 : 1;
        const dd = dist([s.x, s.y], [x, y]) * peso;
        if (dd < dm) { dm = dd; melhor = s; }
      }
      return melhor && dist([melhor.x, melhor.y], [x, y]) <= raio ? melhor : null;
    } catch (e) {
      if (!(e instanceof DOMException) && !(e instanceof ErroApi && e.status === 0)) { /* snap é opcional: silêncio */ }
      return null;
    }
  }

  // ------------------------------------------------------------------ envio

  async enviar() {
    if (this.enviando || this.c.def.local) return;
    const falta = this.faltando();
    if (falta.length) { this.erro = `Falta: ${falta.join(", ")}.`; this.d.mudou(); return; }
    this.enviando = true;
    this.erro = null;
    this.d.mudou();
    try {
      const r = await api.ferramenta(this.d.projetoId, this.c.nome, {
        argumentos: this.argumentos(), versao: this.d.versao(), aplicar: this.d.semPrevia(),
        ...(this.d.camadasOcultas().length ? { camadas_ocultas: this.d.camadasOcultas() } : {}),
      });
      this.encerrado = true;
      await this.d.aoResultado(r, this.c);
    } catch (e) {
      this.erro = msgErro(e);
    } finally {
      this.enviando = false;
      this.d.mudou();
    }
  }

  // ------------------------------------------------------------------ desenho (prévia ao vivo)

  desenhar(ctx: CanvasRenderingContext2D, T: Transformacao, pal: Paleta) {
    const tela = (p: Ponto) => T.tela(p[0], p[1]);
    const cor = pal.caneta;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    if (this.caixaSel) {
      const { a, b } = this.caixaSel;
      const A = T.tela(a.x, a.y), B = T.tela(b.x, b.y);
      const cruz = b.x < a.x;
      ctx.save();
      ctx.strokeStyle = cruz ? pal.cruzando : pal.selecao;
      ctx.fillStyle = cruz ? "rgba(40,160,70,0.08)" : "rgba(30,110,220,0.08)";
      ctx.lineWidth = 1.5;
      if (cruz) ctx.setLineDash([8, 5]);
      ctx.fillRect(Math.min(A.x, B.x), Math.min(A.y, B.y), Math.abs(B.x - A.x), Math.abs(B.y - A.y));
      ctx.strokeRect(Math.min(A.x, B.x), Math.min(A.y, B.y), Math.abs(B.x - A.x), Math.abs(B.y - A.y));
      ctx.restore();
    }
    const cur = this.cursor && !this.encerrado && !this.selecionando ? this.pontoFinal(this.cursor) : null;
    const pts = this.pontos;
    const v = this.valores;
    const linha = (a: Ponto, b: Ponto, tracejado = false) => {
      const A = tela(a), B = tela(b);
      ctx.save(); ctx.strokeStyle = cor; ctx.lineWidth = 1.6; if (tracejado) ctx.setLineDash([6, 4]);
      ctx.beginPath(); ctx.moveTo(A.x, A.y); ctx.lineTo(B.x, B.y); ctx.stroke(); ctx.restore();
    };
    const pontoMarca = (p: Ponto) => { const s = tela(p); ctx.save(); ctx.fillStyle = cor; ctx.beginPath(); ctx.arc(s.x, s.y, 3.2, 0, Math.PI * 2); ctx.fill(); ctx.restore(); };
    const fant = (f: (p: Ponto) => Ponto) => {
      if (!this.entsSel.length) return;
      const ls = this.entsSel.slice(0, LIMITE_FANTASMA).flatMap(contornos);
      desenharContornos(ctx, ls, T, pal.modificada, f);
    };
    for (const p of Object.values(pts)) pontoMarca(p);

    switch (this.c.def.previa) {
      case "linha": {
        const a = pts.inicio;
        const fim = this.argumentos().fim as Ponto | undefined;
        if (a && (fim || cur)) linha(a, fim ?? cur!);
        break;
      }
      case "polilinha": case "hachura": case "medir": {
        const q = cur && this.passo?.tipo === "varios" ? [...this.varios, cur] : this.varios;
        if (q.length >= 2) {
          ctx.save(); ctx.strokeStyle = this.c.def.previa === "medir" ? pal.selecao : cor; ctx.lineWidth = 1.6;
          if (this.c.def.previa === "hachura") ctx.fillStyle = "rgba(35,64,200,0.12)";
          ctx.beginPath();
          q.forEach((p, i) => { const s = tela(p); i ? ctx.lineTo(s.x, s.y) : ctx.moveTo(s.x, s.y); });
          if (this.c.def.previa === "hachura" || v.fechada) ctx.closePath();
          if (this.c.def.previa === "hachura") ctx.fill();
          ctx.stroke(); ctx.restore();
        }
        this.varios.forEach(pontoMarca);
        // Medir: o resultado num balão junto do último ponto (não vira proposta)
        if (this.c.def.previa === "medir" && q.length >= 2) {
          const m = medidas(q);
          const s = tela(q[q.length - 1]);
          const linhas = [`${fmtMedida(m.total)}${q.length > 2 ? " total" : ""}`, `${fmtMedida(m.ang, 1)}°  dx ${fmtMedida(m.dx)}  dy ${fmtMedida(m.dy)}`];
          if (q.length > 2) linhas.splice(1, 0, `trecho ${fmtMedida(m.trecho)}`);
          if (m.area > 0) linhas.push(`área ${fmtMedida(m.area)}`);
          balao(ctx, s.x + 14, s.y + 14, linhas, pal);
        }
        break;
      }
      case "circulo": {
        const c = pts.centro;
        const r = num(v.raio) ?? (c && (pts._borda || cur) ? dist(c, pts._borda ?? cur!) : 0);
        if (c && r > 0) { const s = tela(c); ctx.save(); ctx.strokeStyle = cor; ctx.lineWidth = 1.6; ctx.beginPath(); ctx.arc(s.x, s.y, r * T.k, 0, Math.PI * 2); ctx.stroke(); ctx.restore(); if (cur && !num(v.raio)) linha(c, cur, true); }
        break;
      }
      case "arco": {
        const c = pts.centro;
        if (!c) break;
        const ini = pts._inicio ?? cur;
        if (!ini) break;
        const r = dist(c, ini);
        if (!pts._inicio) { linha(c, ini, true); break; }
        const fim = pts._fim ?? cur;
        if (!fim) break;
        const a0 = anguloDe(c, ini), a1 = anguloDe(c, fim);
        const s = tela(c);
        ctx.save(); ctx.strokeStyle = cor; ctx.lineWidth = 1.6; ctx.beginPath();
        ctx.arc(s.x, s.y, r * T.k, (-a0 * Math.PI) / 180, (-a1 * Math.PI) / 180, true);
        ctx.stroke(); ctx.restore();
        linha(c, fim, true);
        break;
      }
      case "deslocar": {
        const de = pts.de;
        let dx = num(v.dx), dy = num(v.dy);
        if (de && (pts.para || cur)) { const para = pts.para ?? cur!; dx = para[0] - de[0]; dy = para[1] - de[1]; linha(de, para, true); }
        if (dx !== undefined || dy !== undefined) {
          const vezes = Math.max(1, Math.min(10, Math.round(num(v.vezes) ?? 1)));
          for (let k = 1; k <= vezes; k++) fant((p) => [p[0] + (dx ?? 0) * k, p[1] + (dy ?? 0) * k]);
        }
        break;
      }
      case "girar": {
        const c = pts.centro;
        if (!c) break;
        let ang = num(v.angulo);
        if (ang === undefined && (pts._ref || cur)) { const r = pts._ref ?? cur!; ang = anguloDe(c, r); linha(c, r, true); linha(c, polar(c, dist(c, r), 0), true); }
        if (ang !== undefined) fant((p) => girarPonto(p, c, ang!));
        break;
      }
      case "espelhar": {
        const a = pts[this.c.passos[0]?.arg ?? ""];
        const b = pts[this.c.passos[1]?.arg ?? ""] ?? cur;
        if (a && b && dist(a, b) > 0) {
          linha(polar(a, -dist(a, b) * 3, anguloDe(a, b)), polar(a, dist(a, b) * 4, anguloDe(a, b)), true);
          fant((p) => espelharPonto(p, a, b));
        }
        break;
      }
      case "escalar": {
        const base = pts[this.c.passos[0]?.arg ?? ""] ?? cur;
        const chave = this.c.campos.concat(this.c.maisOpcoes).find((a) => /fator|escala/.test(a.nome))?.nome;
        const f = chave ? num(v[chave]) : undefined;
        if (base && f && f > 0) fant((p) => [base[0] + (p[0] - base[0]) * f, base[1] + (p[1] - base[1]) * f]);
        break;
      }
      case "cota": {
        if (v.tipo === "raio" || v.tipo === "diametro") {
          const e = Object.values(this.escolhidos).map((x) => x.e).find((x) => x && (x.tipo === "CIRCLE" || x.tipo === "ARC"));
          const c = e?.geometria?.centro as Ponto | undefined, r = Number(e?.geometria?.raio);
          const alvo = pts._texto ?? cur;
          if (c && r > 0 && alvo) {
            const ang = anguloDe(c, alvo), borda = polar(c, r, ang);
            if (v.tipo === "diametro") linha(polar(c, r, ang + 180), borda); else linha(c, borda);
            linha(borda, alvo, true);
            const s = tela(alvo);
            rotulo(ctx, s.x, s.y - 10, `${v.tipo === "raio" ? "R" : "Ø"} ${fmtMedida(v.tipo === "raio" ? r : 2 * r)}`, pal);
          }
          break;
        }
        const ps = this.c.passos.map((p) => pts[p.arg]);
        const a = ps[0], b = ps[1] ?? (a ? cur : null), pos = ps[2] ?? (a && ps[1] ? cur : null);
        if (a && b) {
          let o: Ponto = [0, 0];
          if (pos) {
            const dx = b[0] - a[0], dy = b[1] - a[1], L = Math.hypot(dx, dy) || 1;
            const nx = -dy / L, ny = dx / L;
            const d = (pos[0] - a[0]) * nx + (pos[1] - a[1]) * ny;
            o = [nx * d, ny * d];
          }
          const A2: Ponto = [a[0] + o[0], a[1] + o[1]], B2: Ponto = [b[0] + o[0], b[1] + o[1]];
          linha(a, A2, true); linha(b, B2, true); linha(A2, B2);
          const m = tela([(A2[0] + B2[0]) / 2, (A2[1] + B2[1]) / 2]);
          rotulo(ctx, m.x, m.y - 10, fmtMedida(dist(a, b)), pal);
        }
        break;
      }
      case "ponto": {
        if (cur) { const s = tela(cur); ctx.save(); ctx.strokeStyle = cor; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.moveTo(s.x - 9, s.y); ctx.lineTo(s.x + 9, s.y); ctx.moveTo(s.x, s.y - 9); ctx.lineTo(s.x, s.y + 9); ctx.stroke(); ctx.restore(); }
        break;
      }
    }
    // marcador de snap por cima de tudo
    if (this.snapAtual && !this.selecionando && !this.encerrado) {
      const s = T.tela(this.snapAtual.x, this.snapAtual.y);
      desenharSnap(ctx, s.x, s.y, this.snapAtual.tipo, pal.adicionada);
      rotulo(ctx, s.x + 12, s.y - 12, NOME_SNAP[this.snapAtual.tipo] ?? this.snapAtual.tipo, pal, true);
    }
  }
}

export function fmtMedida(v: number, casas = 2) {
  return v.toLocaleString("pt-BR", { minimumFractionDigits: 0, maximumFractionDigits: casas });
}

/** Balão de várias linhas (resultado do Medir), mantido dentro da tela. */
function balao(ctx: CanvasRenderingContext2D, x: number, y: number, linhas: string[], pal: Paleta) {
  ctx.save();
  const W = ctx.canvas.width / (window.devicePixelRatio || 1), H = ctx.canvas.height / (window.devicePixelRatio || 1);
  ctx.font = "600 14px Barlow, system-ui, sans-serif";
  const larg = Math.max(...linhas.map((t, i) => { ctx.font = `${i ? 500 : 600} ${i ? 12.5 : 15}px Barlow, system-ui, sans-serif`; return ctx.measureText(t).width; })) + 20;
  const alt = 12 + 19 + (linhas.length - 1) * 17;
  if (x + larg > W - 8) x = x - larg - 28;
  if (y + alt > H - 8) y = y - alt - 28;
  ctx.fillStyle = pal.halo;
  ctx.strokeStyle = pal.selecao;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  if ((ctx as any).roundRect) (ctx as any).roundRect(x, y, larg, alt, 8); else ctx.rect(x, y, larg, alt);
  ctx.globalAlpha = 0.96;
  ctx.fill();
  ctx.globalAlpha = 1;
  ctx.stroke();
  ctx.fillStyle = pal.rotulo;
  linhas.forEach((t, i) => {
    ctx.font = `${i ? 500 : 600} ${i ? 12.5 : 15}px Barlow, system-ui, sans-serif`;
    ctx.fillText(t, x + 10, y + 22 + (i ? 2 + i * 17 : 0));
  });
  ctx.restore();
}

function rotulo(ctx: CanvasRenderingContext2D, x: number, y: number, t: string, pal: Paleta, pequeno = false) {
  ctx.save();
  ctx.font = `${pequeno ? 500 : 600} ${pequeno ? 11 : 12.5}px Barlow, system-ui, sans-serif`;
  const w = ctx.measureText(t).width;
  ctx.fillStyle = pal.halo;
  ctx.fillRect(x - (pequeno ? 3 : w / 2 + 4), y - (pequeno ? 11 : 13), w + 8, pequeno ? 15 : 18);
  ctx.fillStyle = pal.rotulo;
  ctx.textAlign = pequeno ? "left" : "center";
  ctx.fillText(t, pequeno ? x + 1 : x, y);
  ctx.restore();
}
