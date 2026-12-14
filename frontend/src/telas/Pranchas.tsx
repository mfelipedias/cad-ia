// Aba "Pranchas" (paper space): lista os layouts, mostra o desenho da prancha (SVG ou PNG do núcleo)
// com pan/zoom e deixa editar os textos e atributos do carimbo. Cada edição vira uma proposta pelas
// ferramentas alterar_texto / alterar_atributos (as mesmas da IA); ao aplicar, a imagem recarrega.
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api } from "../api";
import { irPara } from "../App";
import { CartaoProposta } from "../componentes/Organizar";
import { Icone } from "../componentes/Icones";
import { lerEsquema } from "../planta/comandos";
import type { Entidade, FerramentaInfo, Layout, PapelLayout, Proposta, ResultadoFerramenta, Versao } from "../tipos";
import { avisar, msgErro, plural, usePersistente } from "../util";

interface Props {
  projetoId: string;
  nomeProjeto: string;
  versao: number;
  registro: FerramentaInfo[] | null;
  semPrevia: boolean;
  largo: boolean;
  /** aplicou (direto ou aceitando): o editor atualiza a revisão e oferece Desfazer */
  aoAplicar: (v: Versao, descricao: string) => Promise<void>;
  aoMudarPropostas: () => void;
}

type Edicao = { texto?: string; atributos?: Record<string, string> };

const papelDe = (l: Layout | null): PapelLayout | null => (l && l.papel && typeof l.papel === "object" ? l.papel : null);
function descreverPapel(l: Layout): string {
  const p = l.papel;
  if (!p) return "";
  if (typeof p === "string") return p;
  const fmt = (v?: number) => (v === undefined ? "?" : Math.round(v).toLocaleString("pt-BR"));
  return [p.nome, p.largura && p.altura ? `${fmt(p.largura)}×${fmt(p.altura)} ${p.unidade ?? ""}`.trim() : ""].filter(Boolean).join(" · ");
}
const nViewports = (l: Layout) => (Array.isArray(l.viewports) ? l.viewports.length : Number(l.viewports) || 0);
const ehTexto = (e: Entidade) => e.tipo === "TEXT" || e.tipo === "MTEXT" || e.tipo === "ATTRIB";
const temAtributos = (e: Entidade) => e.tipo === "INSERT" && !!e.bloco && Object.keys(e.bloco.atributos ?? {}).length > 0;

export function TelaPranchas(p: Props) {
  const [layouts, setLayouts] = useState<Layout[] | null>(null);
  const [erroLista, setErroLista] = useState<string | null>(null);
  const [atual, setAtual] = usePersistente<string | null>(`cad-ia:prancha:${p.projetoId}`, null);
  const [ents, setEnts] = useState<Entidade[] | null>(null);
  /** total de entidades da prancha (X-Total): pode passar do que veio */
  const [totalEnts, setTotalEnts] = useState(0);
  const [erroEnts, setErroEnts] = useState<string | null>(null);
  const [edicoes, setEdicoes] = useState<Record<string, Edicao>>({});
  const [foco, setFoco] = useState<string | null>(null);
  const [enviando, setEnviando] = useState<string | null>(null);
  const [proposta, setProposta] = useState<Proposta | null>(null);
  const [ocupado, setOcupado] = useState(false);
  const [painelAberto, setPainelAberto] = useState(false);
  const [busca, setBusca] = useState("");

  useEffect(() => {
    if (!p.versao) return; // projeto ainda carregando
    let vivo = true;
    setErroLista(null);
    api.layouts(p.projetoId)
      .then((l) => {
        if (!vivo) return;
        setLayouts(l);
        // começa pela primeira prancha com conteúdo (Layout1 vazio é comum)
        if (l.length && (!atual || !l.some((x) => x.nome === atual))) setAtual((l.find((x) => vazia(x) === false) ?? l[0]).nome);
      })
      .catch((e) => vivo && setErroLista(msgErro(e)));
    return () => { vivo = false; };
  }, [p.projetoId, p.versao]);

  const layout = layouts?.find((l) => l.nome === atual) ?? null;

  // entidades do paper space (textos, carimbo)
  useEffect(() => {
    if (!atual || !p.versao) return;
    let vivo = true;
    setErroEnts(null);
    api.entidadesLayout(p.projetoId, atual, p.versao)
      .then((r) => { if (vivo) { setEnts(r.entidades); setTotalEnts(r.total); } })
      .catch((e) => vivo && (setErroEnts(msgErro(e)), setEnts([]), setTotalEnts(0)));
    return () => { vivo = false; };
  }, [p.projetoId, atual, p.versao]);
  useEffect(() => { setEdicoes({}); setFoco(null); }, [atual]);

  const carimbos = useMemo(() => (ents ?? []).filter(temAtributos), [ents]);
  const textos = useMemo(() => (ents ?? []).filter(ehTexto).filter((e) => String(e.geometria?.texto ?? "").trim())
    .sort((a, b) => (b.geometria?.ponto?.[1] ?? 0) - (a.geometria?.ponto?.[1] ?? 0) || (a.geometria?.ponto?.[0] ?? 0) - (b.geometria?.ponto?.[0] ?? 0)), [ents]);
  const filtro = busca.trim().toLowerCase();
  const textosVisiveis = filtro ? textos.filter((e) => String(e.geometria.texto).toLowerCase().includes(filtro)) : textos;
  const carimbosVisiveis = filtro
    ? carimbos.filter((e) => Object.entries(e.bloco!.atributos).some(([k, v]) => `${k} ${v}`.toLowerCase().includes(filtro)) || e.bloco!.nome.toLowerCase().includes(filtro))
    : carimbos;

  // ------------------------------------------------------------------ edição

  const sujo = (e: Entidade) => {
    const ed = edicoes[e.handle];
    if (!ed) return false;
    if (ed.texto !== undefined && ed.texto !== String(e.geometria?.texto ?? "")) return true;
    return !!ed.atributos && Object.entries(ed.atributos).some(([k, v]) => v !== (e.bloco?.atributos?.[k] ?? ""));
  };
  const descartarEdicao = (h: string) => setEdicoes((x) => { const n = { ...x }; delete n[h]; return n; });

  const alterarTexto = p.registro?.find((f) => f.nome === "alterar_texto") ?? null;
  const alterarAtributos = p.registro?.find((f) => f.nome === "alterar_atributos") ?? null;

  const salvar = async (e: Entidade) => {
    const ed = edicoes[e.handle];
    if (!ed || !sujo(e) || enviando) return;
    let nome: string, argumentos: Record<string, any>;
    if (ed.atributos) {
      const mud = Object.fromEntries(Object.entries(ed.atributos).filter(([k, v]) => v !== (e.bloco?.atributos?.[k] ?? "")));
      nome = alterarAtributos?.nome ?? "alterar_atributos";
      const args = lerEsquema(alterarAtributos?.esquema);
      // o núcleo pode pedir "handles" (lista) ou "handle"
      const umHandle = !args.some((a) => a.nome === "handles") && args.some((a) => a.nome === "handle");
      argumentos = { ...(umHandle ? { handle: e.handle } : { handles: [e.handle] }), atributos: mud };
    } else {
      nome = alterarTexto?.nome ?? "alterar_texto";
      argumentos = { handle: e.handle, texto: ed.texto ?? "" };
    }
    setEnviando(e.handle);
    try {
      const r: ResultadoFerramenta = await api.ferramenta(p.projetoId, nome, { argumentos, versao: p.versao, aplicar: p.semPrevia });
      const prop = r.proposta ?? null;
      const versao = r.versao ?? (prop?.status === "aceita" && prop.versao_resultante
        ? { numero: prop.versao_resultante, criada_em: new Date().toISOString(), descricao: prop.descricao } : null);
      if (versao) {
        descartarEdicao(e.handle);
        setProposta(null);
        await p.aoAplicar(versao, prop?.descricao || "Texto da prancha alterado");
      } else if (prop) {
        setProposta(prop);
        if (!p.largo) setPainelAberto(true);
        p.aoMudarPropostas();
      } else {
        avisar(String(r.resultado?.feito ?? r.resultado?.mensagem ?? "Feito."));
      }
    } catch (err) {
      avisar(msgErro(err), "erro");
    } finally {
      setEnviando(null);
    }
  };

  const aceitar = async () => {
    if (!proposta || ocupado) return;
    setOcupado(true);
    try {
      const { proposta: pr, versao } = await api.aceitar(proposta.id);
      // as edições que viraram esta proposta saem da lista de pendentes
      const tocados = new Set((pr.previa?.modificadas ?? []).map((m) => m.antes.handle));
      setEdicoes((x) => Object.fromEntries(Object.entries(x).filter(([h]) => !tocados.has(h))));
      setProposta(null);
      await p.aoAplicar(versao, pr.descricao || "Prancha alterada");
    } catch (e) {
      avisar(`Não apliquei: ${msgErro(e)}`, "erro");
    } finally {
      setOcupado(false);
    }
  };
  const rejeitar = async () => {
    if (!proposta || ocupado) return;
    setOcupado(true);
    try { await api.rejeitar(proposta.id); setProposta(null); p.aoMudarPropostas(); } catch (e) { avisar(msgErro(e), "erro"); } finally { setOcupado(false); }
  };

  // ------------------------------------------------------------------ render

  const entFoco = foco ? (ents ?? []).find((e) => e.handle === foco) ?? null : null;
  const pendentes = (ents ?? []).filter(sujo).length;

  const campos = (
    <div class="pr-campos">
      {proposta && (
        <div class="pr-proposta">
          <CartaoProposta p={proposta} ocupado={ocupado} aceitar={aceitar} rejeitar={rejeitar} />
          <DiferencasTexto p={proposta} />
        </div>
      )}
      {(textos.length + carimbos.length > 8) && (
        <input class="og-busca" type="search" placeholder="Buscar texto ou atributo" value={busca} onInput={(e) => setBusca((e.target as HTMLInputElement).value)} />
      )}
      {ents === null && atual && <p class="og-nota">Carregando os textos da prancha…</p>}
      {erroEnts && <div class="bc-erro">Não li os textos da prancha: {erroEnts}</div>}
      {ents && totalEnts > ents.length && (
        <p class="og-nota">Esta prancha tem {totalEnts.toLocaleString("pt-BR")} objetos; vieram só os primeiros {ents.length.toLocaleString("pt-BR")}. Textos e carimbos além disso não aparecem aqui (peça à IA ou edite no CAD).</p>
      )}
      {carimbosVisiveis.map((e) => (
        <section key={e.handle} class={`pr-bloco${foco === e.handle ? " foco" : ""}`}>
          <h3><Icone.prancha /> Carimbo · {e.bloco!.nome}</h3>
          <div class="pr-atributos">
            {Object.entries(e.bloco!.atributos).map(([tag, valor]) => {
              const v = edicoes[e.handle]?.atributos?.[tag] ?? valor;
              return (
                <label key={tag} class={`pr-campo${v !== valor ? " mudou" : ""}`}>
                  <span>{tag}</span>
                  <input value={v} onFocus={() => setFoco(e.handle)}
                    onInput={(ev) => { const nv = (ev.target as HTMLInputElement).value; setEdicoes((x) => ({ ...x, [e.handle]: { atributos: { ...(x[e.handle]?.atributos ?? {}), [tag]: nv } } })); }}
                    onKeyDown={(ev) => { if (ev.key === "Enter") { ev.preventDefault(); void salvar(e); } if (ev.key === "Escape") descartarEdicao(e.handle); }} />
                </label>
              );
            })}
          </div>
          {sujo(e) && <BotoesSalvar enviando={enviando === e.handle} semPrevia={p.semPrevia} salvar={() => void salvar(e)} desfazer={() => descartarEdicao(e.handle)} />}
        </section>
      ))}
      {textosVisiveis.length > 0 && (
        <section class="pr-bloco">
          <h3><Icone.texto /> Textos da prancha <small>{textosVisiveis.length}</small></h3>
          <ul class="pr-textos">
            {textosVisiveis.map((e) => {
              const orig = String(e.geometria.texto ?? "");
              const v = edicoes[e.handle]?.texto ?? orig;
              const multi = e.tipo === "MTEXT" || orig.includes("\n") || orig.length > 60;
              const props = {
                value: v,
                onFocus: () => setFoco(e.handle),
                onInput: (ev: Event) => { const nv = (ev.target as HTMLInputElement).value; setEdicoes((x) => ({ ...x, [e.handle]: { texto: nv } })); },
                onKeyDown: (ev: KeyboardEvent) => {
                  if (ev.key === "Enter" && (!multi || ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); void salvar(e); }
                  if (ev.key === "Escape") descartarEdicao(e.handle);
                },
              };
              return (
                <li key={e.handle} class={`${foco === e.handle ? "foco" : ""}${v !== orig ? " mudou" : ""}`}>
                  <span class="pr-meta">{e.camada}{e.geometria?.altura ? ` · alt. ${Number(e.geometria.altura).toLocaleString("pt-BR")}` : ""}</span>
                  {multi ? <textarea rows={Math.min(5, Math.max(2, v.split("\n").length))} {...props} /> : <input {...props} />}
                  {sujo(e) && <BotoesSalvar enviando={enviando === e.handle} semPrevia={p.semPrevia} salvar={() => void salvar(e)} desfazer={() => descartarEdicao(e.handle)} />}
                </li>
              );
            })}
          </ul>
        </section>
      )}
      {ents && !textos.length && !carimbos.length && !erroEnts && <p class="og-nota">Esta prancha não tem textos nem carimbo com atributos.</p>}
    </div>
  );

  return (
    <div class={`tela-pranchas${p.largo ? " largo" : " estreito"}`}>
      <header class="pr-topo">
        <button class="botao-icone" onClick={() => irPara("/")} title="Projetos" aria-label="Voltar aos projetos"><Icone.voltar /></button>
        <span class="tp-nome">{p.nomeProjeto}</span>
        <AbasEditor projetoId={p.projetoId} aba="pranchas" />
      </header>

      <nav class="pr-lista" aria-label="Pranchas">
        {erroLista && <span class="bc-erro">Não li as pranchas: {erroLista}</span>}
        {layouts === null && !erroLista && <span class="og-nota">Carregando pranchas…</span>}
        {layouts?.length === 0 && <span class="og-nota">Este desenho não tem pranchas (layouts), só o model space.</span>}
        {layouts?.map((l) => (
          <button key={l.nome} class={`pr-item${l.nome === atual ? " ativo" : ""}`} onClick={() => setAtual(l.nome)} aria-pressed={l.nome === atual}>
            <b>{l.nome}</b>
            <small>{[descreverPapel(l), plural(l.total_entidades, "objeto", "objetos"), nViewports(l) ? plural(nViewports(l), "janela", "janelas") : ""].filter(Boolean).join(" · ")}</small>
          </button>
        ))}
      </nav>

      <div class="pr-corpo">
        {layout && p.versao > 0 ? (
          <VisorPrancha key={layout.nome} projetoId={p.projetoId} layout={layout} versao={p.versao} foco={entFoco}
            entidades={[...carimbos, ...textos]} aoTocar={(h) => { setFoco(h); if (!p.largo) setPainelAberto(true); requestAnimationFrame(() => document.querySelector<HTMLElement>(`.pr-campos .foco input, .pr-campos .foco textarea`)?.focus()); }} />
        ) : <div class="pr-vazio">{layouts?.length && !layout ? "Escolha uma prancha." : ""}</div>}

        {layout && (p.largo ? (
          <aside class="pr-painel" aria-label="Textos e carimbo">{campos}</aside>
        ) : (
          <aside class={`pr-folha${painelAberto ? " aberta" : ""}`} aria-label="Textos e carimbo">
            <button class="folha-alca" onClick={() => setPainelAberto(!painelAberto)} aria-expanded={painelAberto}>
              <span class="alca" />
              <span class="folha-resumo">
                {proposta ? "Prévia pronta: toque para aplicar" : `Carimbo e textos (${carimbos.length + textos.length})${pendentes ? ` · ${pendentes} por salvar` : ""}`}
              </span>
            </button>
            {painelAberto && campos}
          </aside>
        ))}
      </div>
    </div>
  );
}

function BotoesSalvar({ enviando, semPrevia, salvar, desfazer }: { enviando: boolean; semPrevia: boolean; salvar: () => void; desfazer: () => void }) {
  return (
    <div class="pr-salvar">
      <button class={`botao aceitar${enviando ? " girando" : ""}`} disabled={enviando} onClick={salvar}>{enviando ? "Enviando…" : semPrevia ? "Aplicar" : "Ver prévia"}</button>
      <button class="botao fantasma" disabled={enviando} onClick={desfazer}>Desfazer</button>
    </div>
  );
}

/** Antes → depois dos textos e atributos da proposta (a prévia da prancha não aparece na planta). */
function DiferencasTexto({ p }: { p: Proposta }) {
  const linhas: { k: string; antes: string; depois: string }[] = [];
  for (const m of p.previa?.modificadas ?? []) {
    const ta = m.antes.geometria?.texto, td = m.depois.geometria?.texto;
    if (ta !== td && (ta !== undefined || td !== undefined)) linhas.push({ k: m.antes.handle, antes: String(ta ?? ""), depois: String(td ?? "") });
    const aa = m.antes.bloco?.atributos ?? {}, ad = m.depois.bloco?.atributos ?? {};
    for (const tag of new Set([...Object.keys(aa), ...Object.keys(ad)])) {
      if (aa[tag] !== ad[tag]) linhas.push({ k: `${m.antes.handle}:${tag}`, antes: `${tag}: ${aa[tag] ?? ""}`, depois: `${tag}: ${ad[tag] ?? ""}` });
    }
  }
  if (!linhas.length) return null;
  return (
    <ul class="pr-difs">
      {linhas.slice(0, 20).map((l) => <li key={l.k}><s>{l.antes}</s><span>{l.depois}</span></li>)}
    </ul>
  );
}

/** Planta / Pranchas: as duas abas do editor. */
export function AbasEditor({ projetoId, aba }: { projetoId: string; aba: "planta" | "pranchas" }) {
  const id = encodeURIComponent(projetoId);
  return (
    <div class="abas-editor" role="tablist" aria-label="Espaço do desenho">
      <button role="tab" aria-selected={aba === "planta"} class={aba === "planta" ? "ativo" : ""} onClick={() => irPara(`/p/${id}`)} title="Model space">
        <Icone.planta /><span>Planta</span>
      </button>
      <button role="tab" aria-selected={aba === "pranchas"} class={aba === "pranchas" ? "ativo" : ""} onClick={() => irPara(`/p/${id}/pranchas`)} title="Pranchas (paper space)">
        <Icone.prancha /><span>Pranchas</span>
      </button>
    </div>
  );
}

// ------------------------------------------------------------------ visor com pan/zoom

interface PropsVisor {
  projetoId: string;
  layout: Layout;
  versao: number;
  foco: Entidade | null;
  entidades: Entidade[];
  aoTocar: (handle: string) => void;
}

/** true = prancha sem nada (nem objetos nem viewports); null = não dá para saber */
function vazia(l: Layout): boolean | null {
  const n = l.total_entidades;
  if (typeof n !== "number") return null;
  return n === 0 && !(Array.isArray(l.viewports) ? l.viewports.length : l.viewports || 0);
}

function VisorPrancha({ projetoId, layout, versao, foco, entidades, aoTocar }: PropsVisor) {
  const caixa = useRef<HTMLDivElement>(null);
  // celular: PNG (o SVG de uma prancha grande passa de 4 MB)
  const [formato, setFormato] = useState<"svg" | "png">(() => (matchMedia("(max-width: 760px), (pointer: coarse)").matches ? "png" : "svg"));
  const [estado, setEstado] = useState<"carregando" | "ok" | "erro" | "vazia">("carregando");
  const [motivo, setMotivo] = useState<string | null>(null);
  const [nat, setNat] = useState<{ w: number; h: number } | null>(null);
  const [v, setV] = useState({ x: 0, y: 0, k: 1 });
  const vRef = useRef(v);
  vRef.current = v;
  const ponteiros = useRef(new Map<number, { x: number; y: number }>());
  const gesto = useRef<{ tipo: "pan"; ultimo: { x: number; y: number }; inicio: { x: number; y: number }; moveu: boolean } | { tipo: "pinca"; d0: number; k0: number; mundo: { x: number; y: number } } | null>(null);
  const papel = papelDe(layout);
  // imagem via fetch: lê o X-Caixa-Papel (área de papel coberta) e só troca quando a nova chegou
  const [img, setImg] = useState<{ url: string; caixa: [number, number, number, number] | null } | null>(null);
  const [espera, setEspera] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    let vivo = true;
    const t0 = Date.now();
    setEspera(0);
    const relogio = setInterval(() => setEspera(Math.round((Date.now() - t0) / 1000)), 1000);
    const buscar = async (fmt: "svg" | "png"): Promise<void> => {
      const r = await fetch(api.urlLayoutImagem(projetoId, layout.nome, versao, fmt), { signal: ctl.signal });
      if (!r.ok) {
        const d = await r.json().catch(() => null);
        throw new Error(typeof d?.detail === "string" ? d.detail : String(r.status));
      }
      const cab = (r.headers.get("X-Caixa-Papel") ?? "").split(",").map(Number);
      const blob = await r.blob();
      if (!vivo) return;
      const nova = URL.createObjectURL(blob);
      setImg((velha) => { if (velha) setTimeout(() => URL.revokeObjectURL(velha.url), 2000); return { url: nova, caixa: cab.length === 4 && cab.every(Number.isFinite) ? cab as [number, number, number, number] : null }; });
      setFormato(fmt);
    };
    if (vazia(layout)) { setEstado("vazia"); clearInterval(relogio); return () => { vivo = false; }; }
    setEstado((e) => (e === "ok" ? e : "carregando"));
    buscar(formato)
      .catch((e) => { if (!vivo || e?.name === "AbortError") return; return buscar(formato === "svg" ? "png" : "svg"); })
      .catch((e) => { if (vivo) { setMotivo(e instanceof Error && !/^\d+$/.test(e.message) ? e.message : null); setEstado("erro"); } })
      .finally(() => clearInterval(relogio));
    return () => { vivo = false; ctl.abort(); clearInterval(relogio); };
    // o formato só muda pelo fallback; não refaz a busca por isso
  }, [projetoId, layout.nome, versao]);
  const imgRef = useRef(img);
  imgRef.current = img;
  useEffect(() => () => { if (imgRef.current) URL.revokeObjectURL(imgRef.current.url); }, []);

  /** tamanho-base do desenho (px com k = 1) */
  const base = useMemo(() => {
    if (nat && nat.w > 0 && !(nat.w === 300 && nat.h === 150)) return nat;
    if (papel?.largura && papel?.altura) return { w: 1200, h: (1200 * papel.altura) / papel.largura };
    return nat ?? { w: 1200, h: 850 };
  }, [nat, papel?.largura, papel?.altura]);

  const ajustar = () => {
    const el = caixa.current;
    if (!el) return;
    const W = el.clientWidth, H = el.clientHeight, m = 16;
    const k = Math.min((W - 2 * m) / base.w, (H - 2 * m) / base.h);
    setV({ k, x: (W - base.w * k) / 2, y: (H - base.h * k) / 2 });
  };
  useEffect(() => { if (estado === "ok") ajustar(); }, [estado, base.w, base.h]);
  useEffect(() => {
    const el = caixa.current;
    if (!el) return;
    const ro = new ResizeObserver(() => { if (estado === "ok") ajustar(); });
    ro.observe(el);
    return () => ro.disconnect();
  }, [estado, base.w, base.h]);

  const zoomEm = (fator: number, cx: number, cy: number) => {
    const { x, y, k } = vRef.current;
    const nk = Math.max(0.02, Math.min(k * fator, 60));
    const f = nk / k;
    setV({ k: nk, x: cx - (cx - x) * f, y: cy - (cy - y) * f });
  };
  const local = (e: { clientX: number; clientY: number }) => {
    const r = caixa.current!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  useEffect(() => {
    const el = caixa.current;
    if (!el) return;
    const roda = (e: WheelEvent) => {
      e.preventDefault();
      const p = local(e);
      zoomEm(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0018)), p.x, p.y);
    };
    el.addEventListener("wheel", roda, { passive: false });
    return () => el.removeEventListener("wheel", roda);
  }, []);

  // área de papel que a imagem cobre: X-Caixa-Papel do núcleo, senão os limites do papel
  const area = img?.caixa
    ? { x0: img.caixa[0], y0: img.caixa[1], w: img.caixa[2] - img.caixa[0], h: img.caixa[3] - img.caixa[1] }
    : papel?.largura && papel?.altura ? { x0: papel.x0 ?? 0, y0: papel.y0 ?? 0, w: papel.largura, h: papel.altura } : null;
  // papel → px do desenho (k = 1); o papel tem y para cima
  const doPapel = (x: number, y: number) => {
    const a = area ?? { x0: 0, y0: 0, w: 1, h: 1 };
    return { x: ((x - a.x0) / (a.w || 1)) * base.w, y: (1 - (y - a.y0) / (a.h || 1)) * base.h };
  };
  const paraPapel = (px: number, py: number) => {
    const a = area ?? { x0: 0, y0: 0, w: 1, h: 1 };
    return { x: a.x0 + (px / base.w) * (a.w || 1), y: a.y0 + (1 - py / base.h) * (a.h || 1) };
  };

  const tocar = (p: { x: number; y: number }) => {
    if (!area) return;
    const q = paraPapel((p.x - v.x) / v.k, (p.y - v.y) / v.k);
    const tol = (12 / v.k / base.w) * area.w;
    let melhor: Entidade | null = null, menor = Infinity;
    for (const e of entidades) {
      const c = e.caixa;
      if (!c) continue;
      if (q.x >= c.x0 - tol && q.x <= c.x1 + tol && q.y >= c.y0 - tol && q.y <= c.y1 + tol) {
        const a = (c.x1 - c.x0) * (c.y1 - c.y0);
        if (a < menor) { menor = a; melhor = e; }
      }
    }
    if (melhor) aoTocar(melhor.handle);
  };

  const aoDescer = (e: PointerEvent) => {
    const p = local(e);
    ponteiros.current.set(e.pointerId, p);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (ponteiros.current.size === 2) {
      const [a, b] = [...ponteiros.current.values()];
      const m = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      gesto.current = { tipo: "pinca", d0: Math.hypot(b.x - a.x, b.y - a.y) || 1, k0: vRef.current.k, mundo: { x: (m.x - vRef.current.x) / vRef.current.k, y: (m.y - vRef.current.y) / vRef.current.k } };
    } else if (ponteiros.current.size === 1) {
      gesto.current = { tipo: "pan", ultimo: p, inicio: p, moveu: false };
    }
  };
  const aoMover = (e: PointerEvent) => {
    if (!ponteiros.current.has(e.pointerId)) return;
    const p = local(e);
    ponteiros.current.set(e.pointerId, p);
    const g = gesto.current;
    if (!g) return;
    if (g.tipo === "pan") {
      if (Math.hypot(p.x - g.inicio.x, p.y - g.inicio.y) > 5) g.moveu = true;
      const dx = p.x - g.ultimo.x, dy = p.y - g.ultimo.y;
      g.ultimo = p;
      setV((s) => ({ ...s, x: s.x + dx, y: s.y + dy }));
    } else if (ponteiros.current.size >= 2) {
      const [a, b] = [...ponteiros.current.values()];
      const m = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const k = Math.max(0.02, Math.min(g.k0 * (Math.hypot(b.x - a.x, b.y - a.y) / g.d0), 60));
      setV({ k, x: m.x - g.mundo.x * k, y: m.y - g.mundo.y * k });
    }
  };
  const aoSubir = (e: PointerEvent) => {
    const g = gesto.current;
    ponteiros.current.delete(e.pointerId);
    if (g?.tipo === "pan" && !g.moveu && e.type === "pointerup") tocar(local(e));
    if (ponteiros.current.size === 1) {
      const [q] = [...ponteiros.current.values()];
      gesto.current = { tipo: "pan", ultimo: q, inicio: q, moveu: true };
    } else if (!ponteiros.current.size) gesto.current = null;
  };

  const realce = foco?.caixa && area ? (() => {
    const a = doPapel(foco.caixa!.x0, foco.caixa!.y1), b = doPapel(foco.caixa!.x1, foco.caixa!.y0);
    return { left: a.x * v.k + v.x - 4, top: a.y * v.k + v.y - 4, width: (b.x - a.x) * v.k + 8, height: (b.y - a.y) * v.k + 8 };
  })() : null;

  return (
    <div class="pr-visor" ref={caixa} onPointerDown={aoDescer} onPointerMove={aoMover} onPointerUp={aoSubir} onPointerCancel={aoSubir}
      onDblClick={ajustar}>
      {img && <img class="pr-imagem" src={img.url} alt={`Prancha ${layout.nome}`} draggable={false}
        style={{ transform: `translate(${v.x}px, ${v.y}px)`, width: `${base.w * v.k}px`, height: `${base.h * v.k}px`, visibility: estado === "ok" ? "visible" : "hidden" }}
        onLoad={(e) => { const im = e.target as HTMLImageElement; setNat({ w: im.naturalWidth, h: im.naturalHeight }); setEstado("ok"); }}
        onError={() => setEstado("erro")} />}
      {realce && <div class="pr-realce" style={{ left: `${realce.left}px`, top: `${realce.top}px`, width: `${realce.width}px`, height: `${realce.height}px` }} />}
      {estado === "carregando" && (
        <div class="carga-planta">
          <span>Gerando a prancha…{espera >= 3 ? ` ${espera} s` : ""}</span>
          <div class="barra indeterminada"><div /></div>
          {espera >= 8 && <small>A primeira vez de uma prancha grande leva cerca de 1 minuto; depois fica guardada.</small>}
        </div>
      )}
      {estado === "erro" && <div class="pr-vazio">Não consegui o desenho desta prancha{motivo ? `: ${motivo}` : " (nem SVG nem PNG)"}. Os textos ao lado continuam editáveis.</div>}
      {estado === "vazia" && <div class="pr-vazio">Esta prancha está vazia: sem objetos nem janelas para o model space.</div>}
      <div class="zoom pr-zoom" onPointerDown={(e) => e.stopPropagation()}>
        <button class="botao-icone" onClick={() => { const el = caixa.current!; zoomEm(1.4, el.clientWidth / 2, el.clientHeight / 2); }} aria-label="Aproximar"><Icone.mais /></button>
        <button class="botao-icone" onClick={() => { const el = caixa.current!; zoomEm(1 / 1.4, el.clientWidth / 2, el.clientHeight / 2); }} aria-label="Afastar"><Icone.menos /></button>
        <button class="botao-icone" onClick={ajustar} aria-label="Ver a prancha inteira"><Icone.ajustar /></button>
      </div>
    </div>
  );
}
