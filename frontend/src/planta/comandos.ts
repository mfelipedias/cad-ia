// Ferramentas de edição do usuário: o "modo de clique" de cada uma e a leitura do esquema.
//
// Os nomes, descrições e argumentos vêm de GET /api/ferramentas (o mesmo registro que a IA usa).
// Aqui fica só o que o esquema não diz: em que ordem clicar, o que cada clique significa, que
// campos mostrar de cara e como desenhar a prévia ao vivo. Num passo, `arg` pode ser o nome do
// argumento ou uma referência ao esquema, para aguentar nomes que o núcleo ainda vai fixar:
//   "@p0", "@p1"…  n-ésimo argumento do tipo ponto [x, y]
//   "@pts"         primeiro argumento lista de pontos
//   "@hs"          primeiro argumento lista de handles (com `acumula`, cada toque acrescenta um)
//   "@h0", "@h1"…  n-ésimo argumento texto que guarda um handle (handle, entidade, alvo…)
//   "_nome"        ponto auxiliar: não vai ao núcleo, só alimenta `derivar`
// Se uma referência não existir no esquema, a ferramenta cai no modo genérico (só pelo esquema).
import type { Entidade, FerramentaInfo, Ponto } from "../tipos";
import type { Paleta, Transformacao } from "./desenho";

export type GrupoCmd = "desenhar" | "modificar" | "anotar" | "medir" | "outras";
export const GRUPOS: { id: GrupoCmd; rotulo: string }[] = [
  { id: "desenhar", rotulo: "Desenhar" },
  { id: "modificar", rotulo: "Modificar" },
  { id: "anotar", rotulo: "Anotar" },
  { id: "medir", rotulo: "Medir" },
  { id: "outras", rotulo: "Outras" },
];

export type TipoPrevia =
  | "linha" | "polilinha" | "circulo" | "arco" | "deslocar" | "girar" | "escalar" | "espelhar"
  | "cota" | "hachura" | "medir" | "ponto" | "nenhuma";

export interface PassoDef {
  arg: string;
  dica: string;
  tipo?: "ponto" | "entidade" | "varios";
  /** num passo "entidade": onde guardar o ponto tocado (aparar: o lado que sai) */
  pontoEm?: string;
  /** o passo pode ser pulado se algum destes campos estiver preenchido */
  pulaSe?: string[];
  /** a ortogonal (Orto) parte do ponto deste argumento */
  base?: string;
  /** passo "entidade" que acrescenta o handle numa lista (e o ponto tocado em `pontoEm`, outra lista) */
  acumula?: boolean;
  /** o passo some quando o campo tem este valor (ex.: vértice "remover" não pede ponto novo) */
  pulaSeValor?: [string, string | string[]];
  /** o passo só existe quando o campo tem um destes valores (ex.: cota de raio pede o círculo) */
  soComValor?: [string, string[]];
}

export interface CampoVirtual { chave: string; rotulo: string; unidade?: string }

export interface ComandoDef {
  id: string;
  /** nomes aceitos no registro do núcleo, em ordem de preferência */
  nomes: string[];
  rotulo: string;
  grupo: GrupoCmd;
  icone: string;
  selecao?: boolean;
  passos: PassoDef[];
  /** argumentos mostrados de cara na barra (os demais escalares do esquema vão em "Mais opções") */
  campos?: string[];
  virtuais?: CampoVirtual[];
  /** argumentos calculados dos cliques; `ents` = objeto escolhido em cada passo "entidade" (por argumento) */
  derivar?: (p: Record<string, Ponto>, v: Record<string, any>, ents: Record<string, Entidade>) => Record<string, any>;
  previa: TipoPrevia;
  /** calculado aqui, sem chamar o núcleo */
  local?: boolean;
  /** preenche `camada` com a camada atual */
  usaCamada?: boolean;
  /** valores iniciais dos campos */
  iniciais?: Record<string, string | boolean>;
}

// ------------------------------------------------------------------ geometria

export const dist = (a: Ponto, b: Ponto) => Math.hypot(b[0] - a[0], b[1] - a[1]);
export const anguloDe = (a: Ponto, b: Ponto) => (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI;
export const polar = (a: Ponto, d: number, grausAng: number): Ponto => {
  const r = (grausAng * Math.PI) / 180;
  return [a[0] + d * Math.cos(r), a[1] + d * Math.sin(r)];
};
const norm360 = (g: number) => ((g % 360) + 360) % 360;
const arred = (v: number, casas = 4) => Math.round(v * 10 ** casas) / 10 ** casas;

export function girarPonto(p: Ponto, c: Ponto, graus: number): Ponto {
  const r = (graus * Math.PI) / 180, cs = Math.cos(r), sn = Math.sin(r);
  const x = p[0] - c[0], y = p[1] - c[1];
  return [c[0] + x * cs - y * sn, c[1] + x * sn + y * cs];
}
export function espelharPonto(p: Ponto, a: Ponto, b: Ponto): Ponto {
  const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy || 1;
  const t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L;
  const px = a[0] + t * dx, py = a[1] + t * dy;
  return [2 * px - p[0], 2 * py - p[1]];
}

/** Restringe à horizontal/vertical a partir de `base` (Orto). */
export function orto(base: Ponto, p: Ponto): Ponto {
  return Math.abs(p[0] - base[0]) >= Math.abs(p[1] - base[1]) ? [p[0], base[1]] : [base[0], p[1]];
}

/** Medidas de uma sequência de pontos: comprimento, último trecho, ângulo e área (≥ 3 pontos). */
export function medidas(pts: Ponto[]) {
  let total = 0;
  for (let i = 1; i < pts.length; i++) total += dist(pts[i - 1], pts[i]);
  const n = pts.length;
  const trecho = n >= 2 ? dist(pts[n - 2], pts[n - 1]) : 0;
  const ang = n >= 2 ? norm360(anguloDe(pts[n - 2], pts[n - 1])) : 0;
  const dx = n >= 2 ? pts[n - 1][0] - pts[n - 2][0] : 0, dy = n >= 2 ? pts[n - 1][1] - pts[n - 2][1] : 0;
  let area = 0;
  if (n >= 3) {
    for (let i = 0; i < n; i++) { const a = pts[i], b = pts[(i + 1) % n]; area += a[0] * b[1] - b[0] * a[1]; }
    area = Math.abs(area) / 2;
  }
  return { total, trecho, ang, dx, dy, area, perimetro: n >= 3 ? total + dist(pts[n - 1], pts[0]) : total };
}

// ------------------------------------------------------------------ o modo de clique de cada ferramenta

export const COMANDOS: ComandoDef[] = [
  // Desenhar
  {
    id: "linha", nomes: ["desenhar_linha"], rotulo: "Linha", grupo: "desenhar", icone: "linha", previa: "linha", usaCamada: true,
    passos: [
      { arg: "inicio", dica: "Clique o início da linha" },
      { arg: "fim", dica: "Clique o fim (ou digite comprimento e ângulo)", pulaSe: ["_comprimento"], base: "inicio" },
    ],
    virtuais: [{ chave: "_comprimento", rotulo: "Comprimento" }, { chave: "_angulo", rotulo: "Ângulo", unidade: "°" }],
    campos: [],
    derivar: (p, v) => {
      const c = num(v._comprimento);
      if (p.inicio && c) return { fim: polar(p.inicio, c, num(v._angulo) ?? 0) };
      return {};
    },
  },
  {
    id: "polilinha", nomes: ["desenhar_polilinha"], rotulo: "Polilinha", grupo: "desenhar", icone: "polilinha", previa: "polilinha", usaCamada: true,
    passos: [{ arg: "pontos", tipo: "varios", dica: "Clique os vértices; Concluir (ou Enter) termina" }],
    campos: ["fechada"],
  },
  {
    id: "circulo", nomes: ["desenhar_circulo"], rotulo: "Círculo", grupo: "desenhar", icone: "circuloCad", previa: "circulo", usaCamada: true,
    passos: [
      { arg: "centro", dica: "Clique o centro" },
      { arg: "_borda", dica: "Clique um ponto do círculo (ou digite o raio)", pulaSe: ["raio"], base: "centro" },
    ],
    campos: ["raio"],
    derivar: (p) => (p.centro && p._borda ? { raio: arred(dist(p.centro, p._borda)) } : {}),
  },
  {
    id: "arco", nomes: ["desenhar_arco"], rotulo: "Arco", grupo: "desenhar", icone: "arco", previa: "arco", usaCamada: true,
    passos: [
      { arg: "centro", dica: "Clique o centro do arco" },
      { arg: "_inicio", dica: "Clique o início do arco (define o raio)", base: "centro" },
      { arg: "_fim", dica: "Clique o fim do arco (sentido anti-horário)" },
    ],
    campos: [],
    derivar: (p) => {
      const o: Record<string, any> = {};
      if (p.centro && p._inicio) { o.raio = arred(dist(p.centro, p._inicio)); o.angulo_inicial = arred(norm360(anguloDe(p.centro, p._inicio)), 3); }
      if (p.centro && p._fim) o.angulo_final = arred(norm360(anguloDe(p.centro, p._fim)), 3);
      return o;
    },
  },
  {
    id: "bloco", nomes: ["inserir_bloco"], rotulo: "Bloco", grupo: "desenhar", icone: "bloco", previa: "ponto",
    passos: [{ arg: "ponto", dica: "Escolha o bloco e clique onde inserir" }],
    campos: ["bloco", "rotacao", "escala"],
  },
  // Modificar
  {
    id: "mover", nomes: ["mover"], rotulo: "Mover", grupo: "modificar", icone: "mover", selecao: true, previa: "deslocar",
    passos: [
      { arg: "de", dica: "Clique o ponto base (ou digite dx/dy)", pulaSe: ["dx", "dy"] },
      { arg: "para", dica: "Clique o destino (ou digite dx/dy)", pulaSe: ["dx", "dy"], base: "de" },
    ],
    campos: ["dx", "dy"],
  },
  {
    id: "copiar", nomes: ["copiar"], rotulo: "Copiar", grupo: "modificar", icone: "copiar", selecao: true, previa: "deslocar",
    passos: [
      { arg: "de", dica: "Clique o ponto base (ou digite dx/dy)", pulaSe: ["dx", "dy"] },
      { arg: "para", dica: "Clique o destino (ou digite dx/dy)", pulaSe: ["dx", "dy"], base: "de" },
    ],
    campos: ["dx", "dy", "vezes"],
  },
  {
    id: "girar", nomes: ["girar"], rotulo: "Girar", grupo: "modificar", icone: "girar", selecao: true, previa: "girar",
    passos: [
      { arg: "centro", dica: "Clique o centro da rotação" },
      { arg: "_ref", dica: "Clique para dar o ângulo (ou digite)", pulaSe: ["angulo"], base: "centro" },
    ],
    campos: ["angulo"],
    derivar: (p) => (p.centro && p._ref ? { angulo: arred(anguloDe(p.centro, p._ref), 2) } : {}),
  },
  {
    id: "espelhar", nomes: ["espelhar"], rotulo: "Espelhar", grupo: "modificar", icone: "espelhar", selecao: true, previa: "espelhar",
    passos: [
      { arg: "@p0", dica: "Clique o 1º ponto do eixo de espelho" },
      { arg: "@p1", dica: "Clique o 2º ponto do eixo", base: "@p0" },
    ],
    campos: ["manter_original"],
  },
  {
    id: "escalar", nomes: ["escalar"], rotulo: "Escalar", grupo: "modificar", icone: "escalar", selecao: true, previa: "escalar",
    passos: [{ arg: "@p0", dica: "Digite o fator e clique o ponto base" }],
  },
  {
    id: "offset", nomes: ["offset", "deslocar_paralelo", "equidistante"], rotulo: "Offset", grupo: "modificar", icone: "offset", previa: "nenhuma",
    passos: [
      { arg: "@h0", tipo: "entidade", dica: "Digite a distância e toque o objeto" },
      { arg: "@p0", dica: "Clique o lado do offset" },
    ],
  },
  {
    id: "aparar", nomes: ["aparar"], rotulo: "Aparar", grupo: "modificar", icone: "aparar", previa: "nenhuma",
    passos: [{ arg: "@h0", tipo: "entidade", pontoEm: "@p0", dica: "Toque a parte que vai sair (corta no cruzamento mais próximo)" }],
  },
  {
    id: "estender", nomes: ["estender"], rotulo: "Estender", grupo: "modificar", icone: "estender", previa: "nenhuma",
    passos: [{ arg: "@h0", tipo: "entidade", pontoEm: "@p0", dica: "Toque o objeto perto da ponta a estender" }],
  },
  {
    id: "concordar", nomes: ["concordar", "fillet"], rotulo: "Concordar", grupo: "modificar", icone: "concordar", previa: "nenhuma",
    passos: [
      { arg: "@hs", tipo: "entidade", acumula: true, pontoEm: "@pts", dica: "Digite o raio e toque a 1ª linha, do lado que fica" },
      { arg: "@hs", tipo: "entidade", acumula: true, pontoEm: "@pts", dica: "Toque a 2ª linha, do lado que fica" },
    ],
    campos: ["raio"],
  },
  {
    id: "vertices", nomes: ["editar_vertices"], rotulo: "Vértices", grupo: "modificar", icone: "vertices", previa: "nenhuma",
    passos: [
      { arg: "handle", tipo: "entidade", pontoEm: "perto", dica: "Escolha a ação e toque a polilinha perto do vértice" },
      { arg: "ponto", dica: "Clique a posição nova do vértice", pulaSeValor: ["acao", "remover"] },
    ],
    campos: ["acao"], iniciais: { acao: "mover" },
  },
  {
    id: "matriz", nomes: ["matriz_retangular", "matriz"], rotulo: "Matriz", grupo: "modificar", icone: "matriz", selecao: true, previa: "nenhuma",
    passos: [],
  },
  {
    id: "matriz-polar", nomes: ["matriz_polar"], rotulo: "Matriz polar", grupo: "modificar", icone: "matrizPolar", selecao: true, previa: "nenhuma",
    passos: [{ arg: "@p0", dica: "Digite a quantidade e clique o centro" }],
  },
  {
    id: "propriedades", nomes: ["alterar_propriedades"], rotulo: "Propriedades", grupo: "modificar", icone: "propriedades", selecao: true, previa: "nenhuma",
    passos: [], campos: ["camada", "cor"],
  },
  {
    id: "combinar", nomes: ["combinar_propriedades", "copiar_propriedades"], rotulo: "Combinar", grupo: "modificar", icone: "pincel", previa: "nenhuma",
    passos: [{ arg: "@h0", tipo: "entidade", dica: "Toque o objeto de origem" }], selecao: true,
  },
  {
    id: "apagar", nomes: ["apagar"], rotulo: "Apagar", grupo: "modificar", icone: "lixeira", selecao: true, previa: "nenhuma", passos: [],
  },
  // Anotar
  {
    id: "texto", nomes: ["escrever_texto"], rotulo: "Texto", grupo: "anotar", icone: "texto", previa: "ponto", usaCamada: true,
    passos: [{ arg: "ponto", dica: "Escreva o texto e clique onde ele fica" }],
    campos: ["texto", "altura", "rotacao"],
  },
  {
    // linear: 3 cliques (p1, p2, posição); raio/diâmetro: toca o círculo/arco e clica onde fica o texto
    id: "cota", nomes: ["cotar", "cotar_linear", "cota_alinhada", "desenhar_cota"], rotulo: "Cota", grupo: "anotar", icone: "cota", previa: "cota", usaCamada: true,
    passos: [
      { arg: "@p0", dica: "Clique o 1º ponto medido", pulaSeValor: ["tipo", ["raio", "diametro"]] },
      { arg: "@p1", dica: "Clique o 2º ponto medido", base: "@p0", pulaSeValor: ["tipo", ["raio", "diametro"]] },
      { arg: "@p2", dica: "Clique onde fica a linha de cota", pulaSeValor: ["tipo", ["raio", "diametro"]] },
      { arg: "@h0", tipo: "entidade", dica: "Toque o círculo ou arco a cotar", soComValor: ["tipo", ["raio", "diametro"]] },
      { arg: "_texto", dica: "Clique onde fica o texto da cota (ou digite o ângulo)", soComValor: ["tipo", ["raio", "diametro"]], pulaSe: ["angulo"] },
    ],
    campos: ["tipo"], iniciais: { tipo: "alinhada" },
    derivar: (p, v, ents) => {
      if (v.tipo !== "raio" && v.tipo !== "diametro") return {};
      const e = Object.values(ents).find((x) => x.tipo === "CIRCLE" || x.tipo === "ARC");
      const c = e ? P2(e.geometria?.centro) : null;
      return c && p._texto ? { angulo: arred(norm360(anguloDe(c, p._texto)), 2) } : {};
    },
  },
  {
    id: "hachura", nomes: ["hachurar", "hachura"], rotulo: "Hachura", grupo: "anotar", icone: "hachura", previa: "hachura", usaCamada: true,
    passos: [{ arg: "@pts", tipo: "varios", dica: "Clique os cantos do contorno; Concluir fecha" }],
    campos: ["padrao", "escala"],
  },
  {
    id: "hachura-dentro", nomes: ["hachurar"], rotulo: "Hachura (dentro)", grupo: "anotar", icone: "hachura", previa: "ponto", usaCamada: true,
    passos: [{ arg: "ponto_interno", dica: "Clique dentro da área fechada a hachurar" }],
    campos: ["padrao", "escala"],
  },
  // Medir
  {
    id: "medir", nomes: [], rotulo: "Medir", grupo: "medir", icone: "regua", previa: "medir", local: true,
    passos: [{ arg: "pontos", tipo: "varios", dica: "Clique os pontos: mostra distância, ângulo e área" }],
  },
];

// ------------------------------------------------------------------ leitura do esquema

export type TipoArg = "ponto" | "pontos" | "handles" | "handle" | "numero" | "inteiro" | "texto" | "bool" | "enum" | "outro";

export interface ArgEsquema {
  nome: string;
  tipo: TipoArg;
  titulo: string;
  descricao?: string;
  obrigatorio: boolean;
  padrao?: any;
  opcoes?: string[];
  min?: number;
  max?: number;
}

const NOMES_HANDLE = /^(handle|entidade|alvo|objeto|origem|referencia)\d*$|handle/;

function simples(p: any): any {
  if (!p) return {};
  if (Array.isArray(p.anyOf)) return p.anyOf.find((x: any) => x?.type !== "null") ?? {};
  if (Array.isArray(p.oneOf)) return p.oneOf.find((x: any) => x?.type !== "null") ?? {};
  return p;
}

const ROTULOS: Record<string, string> = {
  dx: "dx", dy: "dy", angulo: "Ângulo", raio: "Raio", escala: "Escala", fator: "Fator", rotacao: "Rotação",
  vezes: "Cópias", linhas: "Linhas", colunas: "Colunas", distancia: "Distância", quantidade: "Quantidade",
  altura: "Altura", texto: "Texto", camada: "Camada", cor: "Cor (ACI)", bloco: "Bloco", fechada: "Fechada",
  largura: "Largura", padrao: "Padrão", angulo_total: "Ângulo total", girar_itens: "Girar itens",
  manter_original: "Manter original", apagar_original: "Apagar original", dx_linhas: "dy entre linhas",
  acao: "Ação", tipo: "Tipo", estilo: "Estilo", fonte: "Fonte", altura_texto: "Altura do texto", alinhamento: "Alinhamento",
  multilinha: "Várias linhas", rotacao_texto: "Rotação", tipo_linha: "Tipo de linha", espessura: "Espessura",
  plotavel: "Plotável", desligada: "Desligada", congelada: "Congelada", travada: "Travada", lado: "Lado",
  para: "Para", de: "De", destino: "Destino", origens: "Origens", mover_para: "Mover objetos para",
  tipos: "Tipos", modo: "Modo", metodo: "Método", indice: "Índice", tag: "TAG", atributo: "Atributo",
  quantidade_max: "Máximo", limite: "Limite", tamanho_max: "Tamanho máximo", propriedades: "Propriedades",
};

export function lerEsquema(esquema: Record<string, any> | undefined): ArgEsquema[] {
  const props = esquema?.properties ?? {};
  const req = new Set<string>(esquema?.required ?? []);
  return Object.entries(props).map(([nome, bruto]: [string, any]) => {
    const p = simples(bruto);
    let tipo: TipoArg = "outro";
    if (p.type === "array") {
      const it = simples(p.items);
      if (it?.type === "number" || it?.type === "integer") tipo = "ponto";
      else if (it?.type === "array") tipo = "pontos";
      else if (it?.type === "string") tipo = "handles";
      else if (Array.isArray(p.prefixItems)) tipo = "ponto";
    } else if (Array.isArray(p.enum)) tipo = "enum";
    else if (p.type === "number") tipo = "numero";
    else if (p.type === "integer") tipo = "inteiro";
    else if (p.type === "boolean") tipo = "bool";
    else if (p.type === "string") tipo = NOMES_HANDLE.test(nome) ? "handle" : "texto";
    return {
      nome, tipo,
      titulo: ROTULOS[nome] ?? (bruto.title || nome).replace(/_/g, " "),
      descricao: bruto.description,
      obrigatorio: req.has(nome),
      padrao: bruto.default,
      opcoes: p.enum,
      min: p.minimum ?? p.exclusiveMinimum ?? bruto.minimum,
      max: p.maximum ?? bruto.maximum,
    };
  });
}

/** Ferramenta pronta para usar: definição + nome no núcleo + argumentos do esquema já resolvidos. */
export interface ComandoResolvido {
  def: ComandoDef;
  nome: string;
  info: FerramentaInfo | null;
  args: ArgEsquema[];
  passos: PassoDef[];
  /** argumento que recebe os handles da seleção */
  argHandles: string | null;
  /** começa pedindo a seleção de objetos */
  precisaSelecao: boolean;
  campos: ArgEsquema[];
  maisOpcoes: ArgEsquema[];
  virtuais: CampoVirtual[];
  disponivel: boolean;
}

function resolverRef(ref: string, args: ArgEsquema[]): string | null {
  const m = /^@(p|h)(\d+)$/.exec(ref);
  if (m) {
    const lista = args.filter((a) => (m[1] === "p" ? a.tipo === "ponto" : a.tipo === "handle"));
    return lista[Number(m[2])]?.nome ?? null;
  }
  if (ref === "@pts") return args.find((a) => a.tipo === "pontos")?.nome ?? null;
  if (ref === "@hs") return args.find((a) => a.tipo === "handles")?.nome ?? null;
  return ref;
}

/** Monta os passos só pelo esquema (ferramenta sem definição ou com nomes que não batem). */
function passosGenericos(args: ArgEsquema[]): PassoDef[] {
  const out: PassoDef[] = [];
  let anterior: string | undefined;
  for (const a of args) {
    if (a.tipo === "handle" && a.obrigatorio) out.push({ arg: a.nome, tipo: "entidade", dica: `Toque o objeto (${a.titulo.toLowerCase()})` });
    else if (a.tipo === "ponto" && a.obrigatorio) { out.push({ arg: a.nome, dica: `Clique: ${a.descricao || a.titulo}`, base: anterior }); anterior = a.nome; }
    else if (a.tipo === "pontos" && a.obrigatorio) out.push({ arg: a.nome, tipo: "varios", dica: `Clique os pontos (${a.titulo.toLowerCase()}); Concluir termina` });
  }
  return out;
}

const OCULTOS = new Set(["selecao", "bulges", "atributos", "layout", "estilo", "alinhamento", "multilinha"]);

export function resolverComando(def: ComandoDef, registro: FerramentaInfo[] | null): ComandoResolvido {
  const info = def.local ? null : (registro?.find((f) => def.nomes.includes(f.nome)) ?? null);
  const nome = info?.nome ?? def.nomes[0] ?? def.id;
  const args = lerEsquema(info?.esquema);
  let passos: PassoDef[] = [];
  let generico = false;
  for (const p of def.passos) {
    const arg = p.arg.startsWith("_") ? p.arg : resolverRef(p.arg, args);
    const pontoEm = p.pontoEm ? resolverRef(p.pontoEm, args) : undefined;
    if (!arg || (info && !p.arg.startsWith("_") && !args.some((a) => a.nome === arg))) { generico = true; break; }
    passos.push({ ...p, arg, pontoEm: pontoEm ?? undefined, base: p.base ? (resolverRef(p.base, args) ?? undefined) : undefined });

  }
  if (generico && info) passos = passosGenericos(args);
  // a lista de objetos selecionados: "handles" (ou outra lista obrigatória); "arestas" opcionais do aparar não contam
  const acumulados = new Set(passos.filter((p) => p.acumula).map((p) => p.arg));
  const argHandles = args.find((a) => a.tipo === "handles" && !acumulados.has(a.nome) && (a.nome === "handles" || a.obrigatorio))?.nome
    ?? (def.selecao && !info ? "handles" : null);
  const precisaSelecao = !!def.selecao || !!args.find((a) => a.nome === argHandles)?.obrigatorio;
  const usados = new Set<string>([...passos.map((p) => p.arg), ...passos.map((p) => p.pontoEm ?? "")]);
  if (argHandles) usados.add(argHandles);
  // argumentos que os cliques derivam (raio do círculo, ângulos do arco) não viram campo
  const derivados = def.derivar ? Object.keys(def.derivar(Object.fromEntries(passos.map((p) => [p.arg, [1, 1] as Ponto]).concat([["centro", [0, 0]]])), {}, {})) : [];
  const escalares = args.filter((a) => !usados.has(a.nome) && !OCULTOS.has(a.nome) && !(def.usaCamada && a.nome === "camada")
    && !(derivados.includes(a.nome) && !(def.campos ?? []).includes(a.nome))
    && ["numero", "inteiro", "texto", "bool", "enum"].includes(a.tipo));
  const listados = def.campos && !generico ? def.campos : escalares.filter((a) => a.obrigatorio || ["numero", "inteiro"].includes(a.tipo)).map((a) => a.nome);
  const campos = listados.map((n) => escalares.find((a) => a.nome === n)).filter(Boolean) as ArgEsquema[];
  const maisOpcoes = escalares.filter((a) => !campos.includes(a));
  return {
    def, nome, info, args, passos, argHandles, precisaSelecao, campos, maisOpcoes,
    virtuais: generico ? [] : (def.virtuais ?? []),
    disponivel: def.local || !!info,
  };
}

/** Ficam na gaveta Organizar (tabelas do desenho), não na paleta de cliques. */
export const FORA_DA_PALETA = [
  "renomear_camada", "mesclar_camadas", "unir_camadas", "propriedades_camada", "alterar_camada", "apagar_camada", "excluir_camada",
  "limpar_nao_usados", "limpar", "purgar", "renomear_bloco", "substituir_bloco", "trocar_bloco", "alterar_estilo_texto", "alterar_estilo",
  "padronizar_textos",
];

/** Ferramentas que editam e não têm definição aqui: entram em "Outras", só pelo esquema. */
export function comandosExtras(registro: FerramentaInfo[] | null): ComandoDef[] {
  if (!registro) return [];
  const conhecidos = new Set(COMANDOS.flatMap((c) => c.nomes).concat(["alterar_texto", "alterar_atributos", "selecionar", "desfazer_operacao", "executar_script"], FORA_DA_PALETA));
  return registro
    .filter((f) => f.edita && !conhecidos.has(f.nome))
    .map((f) => ({
      id: `x-${f.nome}`, nomes: [f.nome], rotulo: rotuloDeNome(f.nome), grupo: "outras" as GrupoCmd, icone: "ferramenta",
      selecao: lerEsquema(f.esquema).some((a) => a.tipo === "handles" && a.nome === "handles"), passos: [], previa: "nenhuma" as TipoPrevia,
    }))
    .map((d) => ({ ...d, passos: [] }));
}

/** Valores digitados (texto) → argumentos no tipo do esquema; vazios ficam de fora. */
export function converterValores(args: ArgEsquema[], valores: Record<string, string | boolean | undefined>): Record<string, any> {
  const out: Record<string, any> = {};
  for (const arg of args) {
    const v = valores[arg.nome];
    if (v === undefined || v === "") continue;
    if (arg.tipo === "numero") { const n = num(v); if (n !== undefined) out[arg.nome] = n; }
    else if (arg.tipo === "inteiro") { const n = num(v); if (n !== undefined) out[arg.nome] = Math.round(n); }
    else if (arg.tipo === "bool") out[arg.nome] = !!v;
    else out[arg.nome] = v;
  }
  return out;
}

export function rotuloDeNome(nome: string) {
  const s = nome.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function num(v: any): number | undefined {
  if (typeof v === "number") return isFinite(v) ? v : undefined;
  if (typeof v !== "string" || !v.trim()) return undefined;
  const n = parseFloat(v.replace(/\s/g, "").replace(",", "."));
  return isFinite(n) ? n : undefined;
}

// ------------------------------------------------------------------ escolher entidade por toque

const P2 = (v: any): Ponto | null => (Array.isArray(v) && v.length >= 2 && isFinite(v[0]) && isFinite(v[1]) ? [Number(v[0]), Number(v[1])] : null);

function distSeg(p: Ponto, a: Ponto, b: Ponto) {
  const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy;
  const t = L ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L)) : 0;
  return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
}

/** Polilinha achatada: os trechos com bulge viram arcos amostrados (a cada ~10°). */
export function achatarPolilinha(pts: Ponto[], bulges: any, fechada: boolean): Ponto[] {
  if (pts.length < 2) return pts.slice();
  const bs: number[] = Array.isArray(bulges) ? bulges.map((b) => Number(b) || 0) : [];
  const out: Ponto[] = [pts[0]];
  const n = pts.length, ultimo = fechada ? n : n - 1;
  for (let i = 0; i < ultimo; i++) {
    const a = pts[i], b = pts[(i + 1) % n], bu = bs[i] ?? 0;
    if (bu && isFinite(bu)) {
      const dx = b[0] - a[0], dy = b[1] - a[1], c = Math.hypot(dx, dy);
      if (c > 0) {
        // centro sobre a mediatriz da corda; bulge > 0 = anti-horário de a para b
        const t = (c * (bu * bu - 1)) / (4 * bu);
        const cx = (a[0] + b[0]) / 2 + (dy / c) * t, cy = (a[1] + b[1]) / 2 - (dx / c) * t;
        const R = Math.hypot(a[0] - cx, a[1] - cy);
        const a0 = Math.atan2(a[1] - cy, a[0] - cx), varre = 4 * Math.atan(bu);
        const k = Math.max(2, Math.ceil(Math.abs(varre) / (Math.PI / 18)));
        for (let j = 1; j < k; j++) { const ang = a0 + (varre * j) / k; out.push([cx + R * Math.cos(ang), cy + R * Math.sin(ang)]); }
      }
    }
    out.push(b);
  }
  return out;
}

function distPolilinha(p: Ponto, q: Ponto[]) {
  let d = Infinity;
  for (let i = 1; i < q.length; i++) d = Math.min(d, distSeg(p, q[i - 1], q[i]));
  return d;
}

/** Traços "de verdade" da entidade (linhas, arcos, polilinhas com bulge, elipse, spline), ou null. */
function tracos(e: Entidade): Ponto[][] | null {
  const g = e.geometria || {};
  switch (e.tipo) {
    case "LINE": { const a = P2(g.inicio), b = P2(g.fim); return a && b ? [[a, b]] : null; }
    case "LWPOLYLINE": case "POLYLINE": {
      const q = (g.pontos || []).map(P2).filter(Boolean) as Ponto[];
      if (q.length < 2) return null;
      const f = achatarPolilinha(q, g.bulges, !!g.fechada);
      return [f];
    }
    case "CIRCLE": case "ARC": {
      const c = P2(g.centro);
      if (!c || !(g.raio > 0)) return null;
      const a0 = e.tipo === "ARC" ? g.angulo_inicial ?? 0 : 0;
      let a1 = e.tipo === "ARC" ? g.angulo_final ?? 360 : 360;
      if (a1 <= a0) a1 += 360;
      const n = Math.max(8, Math.ceil((a1 - a0) / 10));
      return [Array.from({ length: n + 1 }, (_, i) => polar(c, g.raio, a0 + ((a1 - a0) * i) / n))];
    }
    case "ELLIPSE": {
      const c = P2(g.centro), M = P2(g.eixo_maior);
      const r = Number(g.razao);
      if (!c || !M || !(r > 0)) return null;
      const t0 = Number(g.param_inicial ?? 0) || 0;
      let t1 = Number(g.param_final ?? Math.PI * 2);
      if (!isFinite(t1)) t1 = Math.PI * 2;
      if (t1 <= t0) t1 += Math.PI * 2;
      const n = Math.max(12, Math.ceil(((t1 - t0) * 180) / Math.PI / 8));
      return [Array.from({ length: n + 1 }, (_, i) => {
        const t = t0 + ((t1 - t0) * i) / n, cs = Math.cos(t), sn = Math.sin(t);
        return [c[0] + M[0] * cs - M[1] * r * sn, c[1] + M[1] * cs + M[0] * r * sn] as Ponto;
      })];
    }
    case "SPLINE": {
      const q = ((g.pontos_ajuste?.length ? g.pontos_ajuste : g.pontos_controle) || []).map(P2).filter(Boolean) as Ponto[];
      if (q.length < 2) return null;
      return [g.fechada ? [...q, q[0]] : q];
    }
    case "POINT": { const a = P2(g.ponto); return a ? [[a, a]] : null; }
  }
  // traços explodidos que o núcleo venha a mandar (bloco/cota)
  const ex = g.tracos ?? g.segmentos;
  if (Array.isArray(ex) && ex.length) {
    const ls = ex.map((l: any) => (Array.isArray(l) ? l.map(P2).filter(Boolean) as Ponto[] : [])).filter((l: Ponto[]) => l.length >= 2);
    if (ls.length) return ls;
  }
  return null;
}

const TIPOS_TEXTO = new Set(["TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "LEADER", "MULTILEADER"]);

/**
 * "Distância" do toque à entidade, para escolher o objeto tocado. Traços reais (linha, arco,
 * polilinha com bulge, círculo, elipse) usam a distância à geometria. Textos e cotas usam a
 * caixa, mas com uma penalidade (uma linha perto ganha deles). Blocos e hachuras sem traços usam
 * a BORDA da caixa com penalidade; por dentro só valem como último recurso (sem nada mais perto).
 * `tol`: tolerância do toque em unidades do desenho (12 px na tela, normalmente).
 */
export function distanciaEntidade(e: Entidade, p: Ponto, tol = 0): number {
  const ls = tracos(e);
  if (ls) return Math.min(...ls.map((l) => distPolilinha(p, l)));
  const c = e.caixa;
  if (!c) return Infinity;
  const fora = Math.hypot(Math.max(c.x0 - p[0], 0, p[0] - c.x1), Math.max(c.y0 - p[1], 0, p[1] - c.y1));
  if (TIPOS_TEXTO.has(e.tipo)) {
    // cota: o ponto do texto também conta
    const tm = P2(e.geometria?.pontos?.text_midpoint);
    const d = tm ? Math.min(fora, dist(tm, p)) : fora;
    return d + tol * 0.4;
  }
  // INSERT, HATCH e o resto: borda da caixa
  const borda = fora > 0 ? fora : Math.min(p[0] - c.x0, c.x1 - p[0], p[1] - c.y0, c.y1 - p[1]);
  const pequeno = Math.max(c.x1 - c.x0, c.y1 - c.y0) <= tol * 3;
  if (fora > 0) return fora + tol * 0.5;
  // dentro: símbolo pequeno (tomada, interruptor) vale inteiro; grande, só perto da borda ou se nada mais
  if (pequeno) return tol * 0.6;
  return Math.min(borda + tol * 0.5, tol * 1.3);
}

// ------------------------------------------------------------------ contornos (prévia transformada)

/** A entidade como polilinhas em coordenadas do desenho, para desenhar girada/espelhada/escalada. */
export function contornos(e: Entidade): Ponto[][] {
  const ls = tracos(e);
  if (ls) return ls;
  const c = e.caixa;
  if (!c) return [];
  return [[[c.x0, c.y0], [c.x1, c.y0], [c.x1, c.y1], [c.x0, c.y1], [c.x0, c.y0]]];
}

export function desenharContornos(ctx: CanvasRenderingContext2D, linhas: Ponto[][], T: Transformacao, cor: string, f: (p: Ponto) => Ponto) {
  ctx.save();
  ctx.strokeStyle = cor;
  ctx.lineWidth = 1.4;
  ctx.globalAlpha = 0.85;
  ctx.setLineDash([5, 3]);
  ctx.beginPath();
  for (const l of linhas) {
    l.forEach((p, i) => { const q = f(p); const s = T.tela(q[0], q[1]); i ? ctx.lineTo(s.x, s.y) : ctx.moveTo(s.x, s.y); });
  }
  ctx.stroke();
  ctx.restore();
}

// ------------------------------------------------------------------ marcador de snap

export function desenharSnap(ctx: CanvasRenderingContext2D, x: number, y: number, tipo: string, cor: string) {
  const r = 7;
  ctx.save();
  ctx.strokeStyle = cor;
  ctx.lineWidth = 2;
  ctx.beginPath();
  switch (tipo) {
    case "fim": ctx.rect(x - r, y - r, 2 * r, 2 * r); break;
    case "meio": ctx.moveTo(x, y - r); ctx.lineTo(x + r, y + r * 0.8); ctx.lineTo(x - r, y + r * 0.8); ctx.closePath(); break;
    case "centro": ctx.arc(x, y, r, 0, Math.PI * 2); break;
    case "quadrante": ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); ctx.closePath(); break;
    case "insercao": ctx.rect(x - r, y - r, 2 * r, 2 * r); ctx.moveTo(x - r, y); ctx.lineTo(x + r, y); ctx.moveTo(x, y - r); ctx.lineTo(x, y + r); break;
    case "intersecao": ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y + r); ctx.moveTo(x + r, y - r); ctx.lineTo(x - r, y + r); break;
    case "perpendicular": ctx.moveTo(x - r, y - r); ctx.lineTo(x - r, y + r); ctx.lineTo(x + r, y + r); ctx.moveTo(x - r, y); ctx.lineTo(x, y); ctx.lineTo(x, y + r); break;
    default: ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y + r); ctx.lineTo(x + r, y - r); ctx.lineTo(x - r, y + r); ctx.closePath();
  }
  ctx.stroke();
  ctx.restore();
}

export const NOME_SNAP: Record<string, string> = {
  fim: "extremidade", meio: "meio", centro: "centro", quadrante: "quadrante", insercao: "inserção",
  intersecao: "interseção", perpendicular: "perpendicular", proximo: "próximo",
};

export type { Paleta };
