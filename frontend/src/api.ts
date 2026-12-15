// Cliente da API HTTP do CAD-IA (docs/contrato.md, seção "API HTTP").
import type {
  AcaoDireta, Caixa, Camada, ChamadaFerramenta, DefinicaoBloco, Entidade, FerramentaInfo, Layout, NovoPedido, PontoSnap, ResultadoFerramenta, PedidoSelecao, ResultadoAcao, ResultadoSelecao, Pedido, Projeto, Proposta, Provedor,
  RegistroConversa, TipoEvento, Versao, EstadoModelos, FatorPrograma, ModeloProjeto, OcorrenciasModelo, ConferenciaLegenda,
  EstadoMapa, ZonaMapa, ReferenciaMapa, ConvencaoMapa,
} from "./tipos";

const BASE = "/api";

export class ErroApi extends Error {
  constructor(public status: number, mensagem: string) {
    super(mensagem);
  }
}

async function lerErro(r: Response): Promise<string> {
  try {
    const j = await r.json();
    const d = j?.detail ?? j?.detalhe ?? j?.erro ?? j?.mensagem;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((x) => x?.msg ?? String(x)).join("; ");
    return JSON.stringify(j);
  } catch {
    return r.statusText || `erro ${r.status}`;
  }
}

async function req<T>(metodo: string, caminho: string, corpo?: unknown, sinal?: AbortSignal): Promise<T> {
  let r: Response;
  try {
    r = await fetch(BASE + caminho, {
      method: metodo,
      signal: sinal,
      headers: corpo !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: corpo !== undefined ? JSON.stringify(corpo) : undefined,
    });
  } catch (e) {
    if (sinal?.aborted) throw e;
    throw new ErroApi(0, "Sem conexão com o servidor do CAD-IA.");
  }
  if (!r.ok) throw new ErroApi(r.status, await lerErro(r));
  if (r.status === 204) return undefined as T;
  const tipo = r.headers.get("content-type") ?? "";
  if (tipo.includes("application/json")) return (await r.json()) as T;
  const texto = await r.text();
  return texto as unknown as T;
}

const q = (o: Record<string, string | number | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const api = {
  projetos: () => req<Projeto[]>("GET", "/projetos"),
  projeto: (id: string) => req<Projeto>("GET", `/projetos/${id}`),
  apagarProjeto: (id: string) => req<void>("DELETE", `/projetos/${id}`),
  urlDxf: (id: string, versao?: number) =>
    new URL(`${BASE}/projetos/${id}/dxf${q({ versao })}`, location.href).href,
  camadas: (id: string) => req<Camada[]>("GET", `/projetos/${id}/camadas`),
  blocos: (id: string) => req<DefinicaoBloco[]>("GET", `/projetos/${id}/blocos`),
  versoes: (id: string) => req<Versao[]>("GET", `/projetos/${id}/versoes`),
  restaurar: (id: string, n: number) => req<Versao>("POST", `/projetos/${id}/versoes/${n}/restaurar`),
  urlExportar: (id: string, formato: "dxf" | "dwg", versao?: number) =>
    `${BASE}/projetos/${id}/exportar${q({ formato, versao })}`,
  propostas: (id: string, status?: string) => req<Proposta[]>("GET", `/projetos/${id}/propostas${q({ status })}`),
  proposta: (pid: string) => req<Proposta>("GET", `/propostas/${pid}`),
  aceitar: (pid: string) => req<{ proposta: Proposta; versao: Versao }>("POST", `/propostas/${pid}/aceitar`),
  rejeitar: (pid: string) => req<Proposta>("POST", `/propostas/${pid}/rejeitar`),
  conversa: async (id: string): Promise<RegistroConversa[]> => {
    const r = await req<unknown>("GET", `/projetos/${id}/conversa`);
    if (Array.isArray(r)) return r as RegistroConversa[];
    // Tolerância: texto JSONL cru ou {registros: [...]}
    if (typeof r === "string") {
      return r.split("\n").filter((l) => l.trim()).flatMap((l) => {
        try { return [JSON.parse(l)]; } catch { return []; }
      });
    }
    const obj = r as Record<string, unknown>;
    for (const k of ["registros", "linhas", "conversa", "itens"]) if (Array.isArray(obj?.[k])) return obj[k] as RegistroConversa[];
    return [];
  },
  novoPedido: (id: string, p: NovoPedido) => req<Pedido>("POST", `/projetos/${id}/pedidos`, p),
  pedido: (pid: string) => req<Pedido>("GET", `/pedidos/${pid}`),
  cancelarPedido: (pid: string) => req<unknown>("POST", `/pedidos/${pid}/cancelar`),
  provedores: () => req<Provedor[]>("GET", `/ia/provedores`),
  // ações diretas de CAD (sem IA)
  selecao: (id: string, corpo: PedidoSelecao) => req<ResultadoSelecao>("POST", `/projetos/${id}/selecao`, corpo),
  acao: (id: string, corpo: AcaoDireta) => req<ResultadoAcao>("POST", `/projetos/${id}/acoes`, corpo),
  entidadesNaCaixa: (id: string, c: Caixa, limite = 20000) =>
    req<Entidade[]>("GET", `/projetos/${id}/entidades${q({ x0: c.x0, y0: c.y0, x1: c.x1, y1: c.y1, limite })}`),
  // ferramentas de edição do usuário (mesmo registro da IA)
  ferramentas: (grupo?: string) => req<FerramentaInfo[]>("GET", `/ferramentas${q({ grupo })}`),
  ferramenta: (id: string, nome: string, corpo: ChamadaFerramenta) =>
    req<ResultadoFerramenta>("POST", `/projetos/${id}/ferramentas/${encodeURIComponent(nome)}`, corpo),
  snap: (id: string, x: number, y: number, raio: number, versao?: number, sinal?: AbortSignal) =>
    req<PontoSnap[] | { pontos: PontoSnap[] }>("GET", `/projetos/${id}/snap${q({ x, y, raio, versao, limite: 8 })}`, undefined, sinal)
      .then((r) => (Array.isArray(r) ? r : r?.pontos ?? [])),
  // modelos do projeto
  modelos: (id: string, versao?: number) => req<EstadoModelos>("GET", `/projetos/${id}/modelos${q({ versao })}`),
  modeloDeSelecao: (id: string, corpo: { handles: string[]; tipo?: string | null; nome: string; descricao?: string }) =>
    req<ModeloProjeto>("POST", `/projetos/${id}/modelos`, corpo),
  modeloEditar: (id: string, mid: string, campos: Record<string, unknown>) => req<ModeloProjeto>("PUT", `/projetos/${id}/modelos/${mid}`, campos),
  modeloExcluir: (id: string, mid: string) => req<unknown>("DELETE", `/projetos/${id}/modelos/${mid}`),
  modeloConfirmar: (id: string, mid: string) => req<ModeloProjeto>("POST", `/projetos/${id}/modelos/${mid}/confirmar`),
  modelosSugerir: (id: string, restaurarDescartados = false) =>
    req<{ sugestoes: ModeloProjeto[] }>("POST", `/projetos/${id}/modelos/sugerir`, { restaurar_descartados: restaurarDescartados }),
  modeloOcorrencias: (id: string, mid: string) => req<OcorrenciasModelo>("GET", `/projetos/${id}/modelos/${mid}/ocorrencias`),
  modeloAtivo: (id: string, tipo: string, modelo: string | null) => req<unknown>("PUT", `/projetos/${id}/modelos/ativos`, { tipo, modelo }),
  modeloTrocar: (id: string, mid: string, corpo: { programa: string; camada: "manter" | "sugerida"; handles?: string[] | null }) =>
    req<{ proposta: Proposta; avisos: string[] }>("POST", `/projetos/${id}/modelos/${encodeURIComponent(mid)}/trocar`, corpo),
  fatorPrograma: (id: string, fator: number | null) => req<FatorPrograma>("PUT", `/projetos/${id}/modelos/programa/fator`, { fator }),
  /** URL da miniatura SVG de um modelo do programa (independe do desenho) */
  urlBiblioteca: (caminho: string) => `${BASE}${caminho.replace(/^\/api/, "")}`,
  legendaConferir: (id: string) => req<ConferenciaLegenda>("GET", `/projetos/${id}/modelos/legenda/conferir`),
  legendaGerar: (id: string, ponto: [number, number]) =>
    req<{ proposta: Proposta; avisos: string[] }>("POST", `/projetos/${id}/modelos/legenda/gerar`, { ponto }),
  urlMiniatura: (id: string, c: number[], versao?: number) =>
    `${BASE}/projetos/${id}/render.png${q({ x0: c[0], y0: c[1], x1: c[2], y1: c[3], largura: 160, versao })}`,
  // mapa do projeto (significado: zonas, referências, convenções)
  mapa: (id: string) => req<EstadoMapa>("GET", `/projetos/${id}/mapa`),
  mapaGerar: (id: string, soDeterministico = false) => req<EstadoMapa>("POST", `/projetos/${id}/mapa/gerar`, { so_deterministico: soDeterministico }),
  mapaCancelar: (id: string) => req<{ cancelando: boolean }>("POST", `/projetos/${id}/mapa/cancelar`),
  mapaZonaCriar: (id: string, corpo: { nome: string; caixa: number[]; tipo?: string; descricao?: string }) => req<ZonaMapa>("POST", `/projetos/${id}/mapa/zonas`, corpo),
  mapaZonaEditar: (id: string, zid: string, campos: Record<string, unknown>) => req<ZonaMapa>("PUT", `/projetos/${id}/mapa/zonas/${zid}`, campos),
  mapaZonaExcluir: (id: string, zid: string) => req<unknown>("DELETE", `/projetos/${id}/mapa/zonas/${zid}`),
  mapaRefEditar: (id: string, rid: string, campos: Record<string, unknown>) => req<ReferenciaMapa>("PUT", `/projetos/${id}/mapa/referencias/${rid}`, campos),
  mapaRefExcluir: (id: string, rid: string) => req<unknown>("DELETE", `/projetos/${id}/mapa/referencias/${rid}`),
  mapaConvCriar: (id: string, texto: string) => req<ConvencaoMapa>("POST", `/projetos/${id}/mapa/convencoes`, { texto }),
  mapaConvEditar: (id: string, cid: string, campos: Record<string, unknown>) => req<ConvencaoMapa>("PUT", `/projetos/${id}/mapa/convencoes/${cid}`, campos),
  mapaConvExcluir: (id: string, cid: string) => req<unknown>("DELETE", `/projetos/${id}/mapa/convencoes/${cid}`),
  // pranchas (paper space)
  layouts: (id: string) => req<Layout[]>("GET", `/projetos/${id}/layouts`),
  urlLayoutImagem: (id: string, nome: string, versao?: number, formato: "svg" | "png" = "svg") =>
    `${BASE}/projetos/${id}/layouts/${encodeURIComponent(nome)}/imagem.${formato}${q({ versao, largura: formato === "png" ? 4000 : undefined })}`,
  /** entidades da prancha; `total` vem do X-Total (pode ser maior que a lista, se passar do limite) */
  entidadesLayout: async (id: string, nome: string, versao?: number, limite = LIMITE_LAYOUT): Promise<{ entidades: Entidade[]; total: number }> => {
    const r = await abrir("GET", `/projetos/${id}/layouts/${encodeURIComponent(nome)}/entidades${q({ versao, limite })}`);
    const j = (await r.json()) as Entidade[] | { entidades: Entidade[] };
    const entidades = Array.isArray(j) ? j : j?.entidades ?? [];
    const total = Number(r.headers.get("X-Total"));
    return { entidades, total: Number.isFinite(total) && total > 0 ? total : entidades.length };
  },
  /**
   * Exportação por fetch (o <a download> nunca via os avisos). 409 = perda grave ou conversor pior:
   * ErroApi com a explicação; `forcar` exporta mesmo assim. `avisos` = cabeçalho X-Avisos, se houver.
   */
  exportar: async (id: string, formato: "dxf" | "dwg", versao?: number, forcar = false): Promise<{ blob: Blob; nome: string; avisos: string | null }> => {
    const r = await abrir("GET", `/projetos/${id}/exportar${q({ formato, versao, forcar: forcar ? "true" : undefined })}`);
    const blob = await r.blob();
    return { blob, nome: nomeDoArquivo(r.headers.get("Content-Disposition")) ?? `projeto.${formato}`, avisos: lerAvisos(r.headers.get("X-Avisos")) };
  },
};

/** limite de entidades por prancha (o núcleo aceita até 20000) */
export const LIMITE_LAYOUT = 20000;

/** fetch com os mesmos erros de req(), devolvendo a Response (para ler cabeçalhos ou blob) */
async function abrir(metodo: string, caminho: string): Promise<Response> {
  let r: Response;
  try {
    r = await fetch(BASE + caminho, { method: metodo });
  } catch {
    throw new ErroApi(0, "Sem conexão com o servidor do CAD-IA.");
  }
  if (!r.ok) throw new ErroApi(r.status, await lerErro(r));
  return r;
}

function nomeDoArquivo(cd: string | null): string | null {
  if (!cd) return null;
  const estrela = /filename\*\s*=\s*(?:UTF-8|utf-8)?''([^;]+)/.exec(cd);
  if (estrela) { try { return decodeURIComponent(estrela[1].trim().replace(/^"|"$/g, "")); } catch { /* segue */ } }
  const simples = /filename\s*=\s*"?([^";]+)"?/.exec(cd);
  return simples ? simples[1].trim() : null;
}

/** X-Avisos: texto, texto percent-encoded ou lista JSON */
function lerAvisos(h: string | null): string | null {
  if (!h) return null;
  let t = h;
  try { t = decodeURIComponent(h); } catch { /* não estava codificado */ }
  try {
    const j = JSON.parse(t);
    if (Array.isArray(j)) return j.map(String).join(" ") || null;
    if (typeof j === "string") return j;
  } catch { /* texto puro */ }
  return t.trim() || null;
}

/** Salva o blob como arquivo (funciona no Safari do iPhone: URL de blob + <a download>). */
export function salvarArquivo(blob: Blob, nome: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = nome;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

/** Upload com progresso (XHR: fetch não informa progresso de envio). */
export function enviarProjeto(
  arquivo: File,
  nome: string | undefined,
  aoProgresso: (fracao: number) => void,
): { promessa: Promise<Projeto>; cancelar: () => void } {
  const xhr = new XMLHttpRequest();
  const promessa = new Promise<Projeto>((ok, falha) => {
    const fd = new FormData();
    fd.append("arquivo", arquivo);
    if (nome) fd.append("nome", nome);
    xhr.open("POST", `${BASE}/projetos`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) aoProgresso(e.loaded / e.total); };
    xhr.upload.onload = () => aoProgresso(1);
    xhr.onload = () => {
      let corpo: any = null;
      try { corpo = JSON.parse(xhr.responseText); } catch { /* sem corpo */ }
      if (xhr.status >= 200 && xhr.status < 300) ok(corpo as Projeto);
      else {
        const d = corpo?.detail;
        falha(new ErroApi(xhr.status, typeof d === "string" ? d : `Falha ao importar (erro ${xhr.status}).`));
      }
    };
    xhr.onerror = () => falha(new ErroApi(0, "Sem conexão com o servidor do CAD-IA."));
    xhr.onabort = () => falha(new ErroApi(0, "Envio cancelado."));
    xhr.send(fd);
  });
  return { promessa, cancelar: () => xhr.abort() };
}

export interface EventoSSE {
  tipo: TipoEvento;
  dados: Record<string, any>;
}

/**
 * Assina o SSE de um pedido. O servidor reenvia os eventos já ocorridos a cada conexão;
 * na reconexão automática do EventSource pulamos os que já vimos (contagem).
 */
export function ouvirPedido(pid: string, aoEvento: (e: EventoSSE) => void, aoCair?: () => void): () => void {
  const fonte = new EventSource(`${BASE}/pedidos/${pid}/eventos`);
  let vistos = 0;
  let nestaConexao = 0;
  let encerrado = false;
  const tipos: TipoEvento[] = ["status", "pensamento", "ferramenta", "mensagem", "proposta", "erro", "fim"];
  const fechar = () => { encerrado = true; fonte.close(); };
  const idsVistos = new Set<string>();
  fonte.onopen = () => { nestaConexao = 0; };
  for (const tipo of tipos) {
    fonte.addEventListener(tipo, (ev) => {
      // Com `id:` no SSE o navegador reconecta mandando Last-Event-ID e o servidor só manda os
      // novos: deduplica por id. Sem id, o servidor reenvia tudo: pula pela contagem.
      const idEv = (ev as MessageEvent).lastEventId;
      if (idEv) {
        if (idsVistos.has(idEv)) return;
        idsVistos.add(idEv);
      } else {
        nestaConexao++;
        if (nestaConexao <= vistos) return;
        vistos = nestaConexao;
      }
      let dados: Record<string, any> = {};
      const bruto = (ev as MessageEvent).data;
      try { dados = bruto ? JSON.parse(bruto) : {}; } catch { dados = { texto: String(bruto) }; }
      // Tolerância: alguns servidores mandam o EventoPedido inteiro em data.
      if (dados && typeof dados === "object" && "tipo" in dados && "dados" in dados && dados.tipo === tipo) dados = dados.dados;
      aoEvento({ tipo, dados });
      if (tipo === "fim") fechar();
    });
  }
  fonte.onerror = () => {
    if (encerrado) return;
    // CLOSED = o navegador desistiu (ex.: 404). Em CONNECTING ele tenta de novo sozinho.
    if (fonte.readyState === EventSource.CLOSED) { fechar(); aoCair?.(); }
  };
  return fechar;
}
