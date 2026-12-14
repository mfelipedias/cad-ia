// Gaveta "Modelos": o que o usuário confirmou como padrão do projeto (símbolos e percursos), as sugestões
// do servidor, "usar seleção como modelo" e a conferência/geração da legenda. Tudo pelas rotas
// /projetos/{id}/modelos (docs/notas-de-integracao.md). A legenda gerada vira proposta no fluxo normal.
import { useEffect, useMemo, useState } from "preact/hooks";
import { api } from "../api";
import type { ConferenciaLegenda, EstadoModelos, ModeloPercurso, ModeloProjeto, Proposta } from "../tipos";
import { avisar, msgErro, plural } from "../util";
import { Gaveta } from "./Gavetas";
import { Icone } from "./Icones";
import { corAci } from "./Organizar";

export interface PropsModelos {
  projetoId: string;
  versao: number;
  /** handles da seleção atual da planta (menu da marcação), se houver */
  selecao: string[] | null;
  ocupado: boolean;
  /** realça as ocorrências na planta e fecha a gaveta */
  mostrar: (mid: string) => Promise<void>;
  /** o usuário toca na planta para escolher o canto da legenda; o editor cria a proposta */
  gerarLegenda: () => void;
  /** uma troca pelo modelo do programa virou proposta: o editor mostra a prévia */
  propostaCriada: (p: Proposta) => Promise<void>;
  fechar: () => void;
}

const rotuloTipo = (e: EstadoModelos, m: ModeloProjeto) =>
  (m.classe === "percurso" ? e.tipos_percurso : e.tipos_simbolo).find((t) => t.id === m.tipo)?.nome ?? m.tipo;

const num = (v: string) => { const n = parseFloat(v.replace(",", ".")); return isFinite(n) ? n : NaN; };
const fmt = (n: number) => String(Number(n.toPrecision(6))).replace(".", ",");

/** Miniatura do perfil transversal de um percurso (eletroduto: uma linha; eletrocalha: bordas, centro, tampa). */
export function PerfilSvg({ m }: { m: ModeloPercurso }) {
  const meia = 14;
  return (
    <svg class="md-perfil" viewBox="0 0 120 44" role="img" aria-label={`Perfil de ${m.nome}`}>
      {m.tampa === "reta" && m.largura > 0 && <>
        <line x1="10" x2="10" y1={22 - meia} y2={22 + meia} stroke="var(--tinta-2)" stroke-width="1.4" />
        <line x1="110" x2="110" y1={22 - meia} y2={22 + meia} stroke="var(--tinta-2)" stroke-width="1.4" />
      </>}
      {m.perfil.map((p, i) => (
        <line key={i} x1="10" x2="110" y1={22 + p.fator * meia} y2={22 + p.fator * meia} stroke={corAci(p.cor)} stroke-width="2"
          stroke-dasharray={/continuous|bylayer/i.test(p.tipo_linha) ? undefined : "6 4"} />
      ))}
    </svg>
  );
}

function Miniatura({ projetoId, versao, m }: { projetoId: string; versao: number; m: ModeloProjeto }) {
  if (m.classe === "percurso") return <PerfilSvg m={m} />;
  const c = m.caixa_origem;
  const [falhou, setFalhou] = useState(false);
  if (!c || falhou) return <div class="md-sem-miniatura" aria-hidden="true"><Icone.bloco /></div>;
  const w = Math.max(c[2] - c[0], 1e-6), h = Math.max(c[3] - c[1], 1e-6), p = Math.max(w, h) * 0.45;
  return <img class="md-miniatura" alt={`Miniatura de ${m.nome}`} loading="lazy" onError={() => setFalhou(true)}
    src={api.urlMiniatura(projetoId, [c[0] - p, c[1] - p, c[2] + p, c[3] + p], versao)} />;
}

function Detalhe({ m }: { m: ModeloProjeto }) {
  if (m.classe === "simbolo") {
    const attrs = Object.entries(m.atributos).map(([t, a]) => `${t}: ${a.exemplo || "(vazio)"}`).join(" · ");
    return <small>Bloco {m.bloco}, camada {m.camada}{attrs ? `. ${attrs}` : ""}</small>;
  }
  const vars = Object.entries(m.variantes).map(([n, v]) => `${n} (${fmt(v)})`).join(", ");
  return <small>{m.largura > 0 ? `Largura padrão ${fmt(m.largura)}` : "Linha simples"}, camada {m.perfil[0]?.camada}{vars ? `. Variantes: ${vars}` : ""}</small>;
}

// ------------------------------------------------------------------ edição

function FormEditar({ est, m, salvar, cancelar, ocupado }: {
  est: EstadoModelos; m: ModeloProjeto; ocupado: boolean; cancelar: () => void;
  salvar: (campos: Record<string, unknown>) => Promise<void>;
}) {
  const tipos = m.classe === "percurso" ? est.tipos_percurso : est.tipos_simbolo;
  const [tipo, setTipo] = useState(m.tipo);
  const [nome, setNome] = useState(m.nome);
  const [desc, setDesc] = useState(m.descricao);
  const [largura, setLargura] = useState(m.classe === "percurso" ? fmt(m.largura) : "");
  const [tampa, setTampa] = useState(m.classe === "percurso" ? m.tampa : "aberta");
  const [vars, setVars] = useState<[string, string][]>(m.classe === "percurso" ? Object.entries(m.variantes).map(([n, v]) => [n, fmt(v)]) : []);
  const [erro, setErro] = useState<string | null>(null);
  const enviar = async (e: Event) => {
    e.preventDefault();
    const campos: Record<string, unknown> = { tipo, nome, descricao: desc };
    if (m.classe === "percurso") {
      const l = num(largura);
      if (isNaN(l) || l < 0) { setErro("A largura padrão precisa ser um número."); return; }
      const v: Record<string, number> = {};
      for (const [n, x] of vars) {
        if (!n.trim() && !x.trim()) continue;
        const w = num(x);
        if (!n.trim() || isNaN(w) || w <= 0) { setErro("Cada variante precisa de um nome e de uma largura maior que zero."); return; }
        v[n.trim()] = w;
      }
      Object.assign(campos, { largura: l, variantes: v, tampa });
    }
    setErro(null);
    try { await salvar(campos); } catch (x) { setErro(msgErro(x)); }
  };
  return (
    <form class="md-form" onSubmit={enviar}>
      <label class="bc-campo bc-lista"><span>Tipo</span>
        <select value={tipo} onChange={(e) => setTipo((e.target as HTMLSelectElement).value)}>
          {tipos.map((t) => <option key={t.id} value={t.id}>{t.nome}</option>)}
        </select></label>
      <label class="bc-campo"><span>Nome</span>
        <input value={nome} onInput={(e) => setNome((e.target as HTMLInputElement).value)} required /></label>
      <label class="bc-campo"><span>Descrição curta (vai para a legenda)</span>
        <input value={desc} onInput={(e) => setDesc((e.target as HTMLInputElement).value)} /></label>
      {m.classe === "percurso" && <>
        <label class="bc-campo"><span>Largura padrão (unidade do desenho; 0 = linha simples)</span>
          <input inputMode="decimal" value={largura} onInput={(e) => setLargura((e.target as HTMLInputElement).value)} /></label>
        <label class="bc-campo bc-lista"><span>Pontas</span>
          <select value={tampa} onChange={(e) => setTampa((e.target as HTMLSelectElement).value as "aberta" | "reta")}>
            <option value="aberta">Abertas</option><option value="reta">Tampa reta</option>
          </select></label>
        <div class="md-variantes">
          <span class="md-rotulo">Variantes de largura</span>
          {vars.map(([n, x], i) => (
            <div class="md-variante" key={i}>
              <input aria-label="Nome da variante" placeholder="Ex.: Eletrocalha 200" value={n}
                onInput={(e) => setVars(vars.map((v, j) => (j === i ? [(e.target as HTMLInputElement).value, v[1]] : v)))} />
              <input aria-label="Largura" inputMode="decimal" placeholder="Largura" value={x}
                onInput={(e) => setVars(vars.map((v, j) => (j === i ? [v[0], (e.target as HTMLInputElement).value] : v)))} />
              <button type="button" class="botao-icone" aria-label="Remover variante" onClick={() => setVars(vars.filter((_, j) => j !== i))}><Icone.lixeira /></button>
            </div>
          ))}
          <button type="button" class="botao discreto" onClick={() => setVars([...vars, ["", ""]])}><Icone.mais /> Variante</button>
        </div>
      </>}
      {erro && <p class="md-erro" role="alert">{erro}</p>}
      <div class="md-acoes">
        <button class="botao primario" type="submit" disabled={ocupado}>Salvar</button>
        <button class="botao" type="button" onClick={cancelar}>Cancelar</button>
      </div>
    </form>
  );
}

function Cartao({ projetoId, versao, est, m, ocupado, recarregar, mostrar }: {
  projetoId: string; versao: number; est: EstadoModelos; m: ModeloProjeto; ocupado: boolean;
  recarregar: () => Promise<void>; mostrar: (mid: string) => Promise<void>;
}) {
  const [editando, setEditando] = useState(false);
  const [busy, setBusy] = useState(false);
  const sugerido = m.origem === "sugerido";
  const rodar = async (f: () => Promise<unknown>, ok?: string) => {
    setBusy(true);
    try { await f(); await recarregar(); if (ok) avisar(ok); } catch (e) { avisar(msgErro(e), "erro"); } finally { setBusy(false); }
  };
  return (
    <li class={`md-item${sugerido ? " sugerido" : ""}`}>
      <div class="md-linha">
        <Miniatura projetoId={projetoId} versao={versao} m={m} />
        <div class="md-texto">
          <strong>{m.nome}</strong>
          <span class="md-meta">
            {rotuloTipo(est, m)} · {plural(m.ocorrencias, "ocorrência", "ocorrências")}
            {sugerido && <span class="md-selo">sugerido</span>}
            {m.ativo && <span class="md-selo ativo">ativo</span>}
            {m.situacao !== "ok" && <span class="md-selo aviso">{m.situacao === "bloco_ausente" ? "não existe nesta revisão" : "símbolo de origem sumiu"}</span>}
          </span>
          {m.descricao && <small>{m.descricao}</small>}
          <Detalhe m={m} />
          {m.avisos.map((a, i) => <small key={i} class="md-aviso">{a.replace(/^versão: /, "")}</small>)}
        </div>
      </div>
      {editando ? (
        <FormEditar est={est} m={m} ocupado={busy || ocupado} cancelar={() => setEditando(false)}
          salvar={async (campos) => { await api.modeloEditar(projetoId, m.id, campos); setEditando(false); await recarregar(); }} />
      ) : (
        <div class="md-acoes">
          {sugerido && <button class="botao aceitar" disabled={busy || ocupado} onClick={() => rodar(() => api.modeloConfirmar(projetoId, m.id), "Modelo confirmado.")}>Confirmar</button>}
          <button class="botao" disabled={busy || ocupado} onClick={() => setEditando(true)}>Editar</button>
          <button class="botao" disabled={busy || ocupado || m.ocorrencias === 0} onClick={() => mostrar(m.id).catch((e) => avisar(msgErro(e), "erro"))}>Mostrar na planta</button>
          {!sugerido && !m.ativo && <button class="botao discreto" disabled={busy || ocupado} title="Usar este modelo quando só se disser o tipo"
            onClick={() => rodar(() => api.modeloAtivo(projetoId, m.tipo, m.id), "Modelo ativo trocado.")}>Tornar ativo</button>}
          <button class="botao discreto perigo" disabled={busy || ocupado} onClick={() => {
            if (sugerido || confirm(`Excluir o modelo "${m.nome}"? Os objetos do desenho não mudam.`)) void rodar(() => api.modeloExcluir(projetoId, m.id));
          }}>{sugerido ? "Descartar" : "Excluir"}</button>
        </div>
      )}
    </li>
  );
}

// ------------------------------------------------------------------ seleção como modelo

function UsarSelecao({ projetoId, est, selecao, recarregar, ocupado }: {
  projetoId: string; est: EstadoModelos; selecao: string[] | null; ocupado: boolean; recarregar: () => Promise<void>;
}) {
  const [aberto, setAberto] = useState(false);
  const [tipo, setTipo] = useState("");
  const [nome, setNome] = useState("");
  const [desc, setDesc] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const enviar = async (e: Event) => {
    e.preventDefault();
    if (!selecao?.length) return;
    setBusy(true); setErro(null);
    try {
      await api.modeloDeSelecao(projetoId, { handles: selecao, tipo: tipo || null, nome, descricao: desc });
      avisar("Modelo guardado.");
      setAberto(false); setNome(""); setDesc(""); setTipo("");
      await recarregar();
    } catch (x) { setErro(msgErro(x)); } finally { setBusy(false); }
  };
  return (
    <section class="md-secao">
      <button class="botao primario grande" disabled={!selecao?.length || ocupado} onClick={() => setAberto(!aberto)} aria-expanded={aberto}>
        Usar seleção como modelo
      </button>
      <p class="gaveta-nota">{selecao?.length
        ? `${plural(selecao.length, "objeto selecionado", "objetos selecionados")}: um símbolo (bloco) ou as linhas de um percurso.`
        : "Marque na planta o símbolo ou as linhas que servem de padrão e abra o menu da marcação."}</p>
      {aberto && selecao?.length ? (
        <form class="md-form" onSubmit={enviar}>
          <label class="bc-campo bc-lista"><span>Tipo</span>
            <select value={tipo} onChange={(e) => setTipo((e.target as HTMLSelectElement).value)}>
              <option value="">(deixar o servidor reconhecer)</option>
              <optgroup label="Símbolo">{est.tipos_simbolo.map((t) => <option key={t.id} value={t.id}>{t.nome}</option>)}</optgroup>
              <optgroup label="Percurso">{est.tipos_percurso.map((t) => <option key={t.id} value={t.id}>{t.nome}</option>)}</optgroup>
            </select></label>
          <label class="bc-campo"><span>Nome</span>
            <input value={nome} required placeholder="Ex.: Tomada baixa 2P+T" onInput={(e) => setNome((e.target as HTMLInputElement).value)} /></label>
          <label class="bc-campo"><span>Descrição curta (vai para a legenda)</span>
            <input value={desc} onInput={(e) => setDesc((e.target as HTMLInputElement).value)} /></label>
          {erro && <p class="md-erro" role="alert">{erro}</p>}
          <div class="md-acoes">
            <button class="botao primario" type="submit" disabled={busy || !nome.trim()}>Guardar modelo</button>
            <button class="botao" type="button" onClick={() => setAberto(false)}>Cancelar</button>
          </div>
        </form>
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------ legenda

function Legenda({ projetoId, ocupado, gerarLegenda, fechar }: { projetoId: string; ocupado: boolean; gerarLegenda: () => void; fechar: () => void }) {
  const [c, setC] = useState<ConferenciaLegenda | null>(null);
  const [busy, setBusy] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const conferir = async () => {
    setBusy(true); setErro(null);
    try { setC(await api.legendaConferir(projetoId)); } catch (e) { setErro(msgErro(e)); } finally { setBusy(false); }
  };
  return (
    <section class="md-secao">
      <h3 class="md-titulo">Legenda</h3>
      <div class="md-acoes">
        <button class="botao" disabled={busy || ocupado} onClick={conferir}>{busy ? "Conferindo…" : "Conferir"}</button>
        <button class="botao" disabled={busy || ocupado} onClick={() => { fechar(); gerarLegenda(); }}>Gerar legenda</button>
      </div>
      <p class="gaveta-nota">Gerar: você toca na planta no canto superior esquerdo; a legenda chega como proposta, com prévia, para aceitar ou rejeitar.</p>
      {erro && <p class="md-erro" role="alert">{erro}</p>}
      {c && (
        <ul class="md-conferencia" aria-live="polite">
          {c.mensagens.map((m, i) => <li key={i}>{m}</li>)}
        </ul>
      )}
    </section>
  );
}


// ------------------------------------------------------------------ modelos do programa

const fmtFator = (n: number) => String(Number(n.toPrecision(4))).replace(".", ",");

function CartaoPrograma({ projetoId, est, m, doProjeto, selecao, ocupado, recarregar, propostaCriada }: {
  projetoId: string; est: EstadoModelos; m: ModeloProjeto; doProjeto: ModeloProjeto[]; selecao: string[] | null; ocupado: boolean;
  recarregar: () => Promise<void>; propostaCriada: (p: Proposta) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [trocando, setTrocando] = useState(false);
  const [alvo, setAlvo] = useState(doProjeto[0]?.id ?? "");
  const [soSelecao, setSoSelecao] = useState(false);
  const [camada, setCamada] = useState<"manter" | "sugerida">("manter");
  const [erro, setErro] = useState<string | null>(null);
  const [semImg, setSemImg] = useState(false);
  const ativar = async () => {
    setBusy(true);
    try { await api.modeloAtivo(projetoId, m.tipo, m.id); await recarregar(); avisar("Modelo do programa definido como ativo."); }
    catch (e) { avisar(msgErro(e), "erro"); } finally { setBusy(false); }
  };
  const trocar = async (e: Event) => {
    e.preventDefault();
    setBusy(true); setErro(null);
    try {
      const r = await api.modeloTrocar(projetoId, alvo, { programa: m.id, camada, handles: soSelecao && selecao?.length ? selecao : null });
      avisar(r.avisos[0] ?? "Troca proposta: confira a prévia.");
      setTrocando(false);
      await propostaCriada(r.proposta);
    } catch (x) { setErro(msgErro(x)); } finally { setBusy(false); }
  };
  return (
    <li class="md-item programa">
      <div class="md-linha">
        {m.miniatura && !semImg
          ? <img class="md-miniatura programa" alt={`Miniatura de ${m.nome}`} loading="lazy" onError={() => setSemImg(true)} src={api.urlBiblioteca(m.miniatura)} />
          : <div class="md-sem-miniatura" aria-hidden="true"><Icone.bloco /></div>}
        <div class="md-texto">
          <strong>{m.nome}</strong>
          <span class="md-meta">
            {rotuloTipo(est, m)}
            {m.ativo && <span class="md-selo ativo">ativo</span>}
            {m.no_desenho && <span class="md-selo">já no desenho</span>}
          </span>
          {m.descricao && <small>{m.descricao}</small>}
        </div>
      </div>
      {trocando ? (
        <form class="md-form" onSubmit={trocar}>
          <p class="md-aviso-troca">Isto cria uma <strong>proposta com prévia</strong>: nada muda no desenho até você aceitar. Trocar a
            simbologia <strong>muda o padrão do desenho</strong>; em planta de cliente, confirme que pode.</p>
          {doProjeto.length > 1 && (
            <label class="bc-campo bc-lista"><span>Trocar as ocorrências de</span>
              <select value={alvo} onChange={(e) => setAlvo((e.target as HTMLSelectElement).value)}>
                {doProjeto.map((x) => <option key={x.id} value={x.id}>{x.nome} ({x.ocorrencias})</option>)}
              </select></label>
          )}
          {doProjeto.length === 1 && <p class="gaveta-nota">Troca as ocorrências de "{doProjeto[0].nome}" ({doProjeto[0].ocorrencias}).</p>}
          <label class="md-opcao"><input type="checkbox" checked={soSelecao} disabled={!selecao?.length} onChange={(e) => setSoSelecao((e.target as HTMLInputElement).checked)} />
            <span>{selecao?.length ? `Só nos ${plural(selecao.length, "objeto selecionado", "objetos selecionados")} na planta` : "Só na área selecionada (marque objetos na planta antes)"}</span></label>
          <label class="bc-campo bc-lista"><span>Camada dos símbolos novos</span>
            <select value={camada} onChange={(e) => setCamada((e.target as HTMLSelectElement).value as "manter" | "sugerida")}>
              <option value="manter">Manter a camada do desenho</option>
              <option value="sugerida">Usar a camada sugerida do programa</option>
            </select></label>
          {erro && <p class="md-erro" role="alert">{erro}</p>}
          <div class="md-acoes">
            <button class="botao primario" type="submit" disabled={busy || ocupado || !alvo}>{busy ? "Preparando…" : "Criar proposta de troca"}</button>
            <button class="botao" type="button" onClick={() => setTrocando(false)}>Cancelar</button>
          </div>
        </form>
      ) : (
        <div class="md-acoes">
          <button class="botao" disabled={busy || ocupado || m.ativo} onClick={ativar}>{m.ativo ? "É o ativo" : "Usar este como ativo"}</button>
          {doProjeto.length > 0 && <button class="botao" disabled={busy || ocupado} onClick={() => setTrocando(true)}>Trocar no desenho…</button>}
        </div>
      )}
    </li>
  );
}

function FatorEscala({ projetoId, est, recarregar }: { projetoId: string; est: EstadoModelos; recarregar: () => Promise<void> }) {
  const f = est.fator_programa;
  const [txt, setTxt] = useState(f ? fmtFator(f.usado) : "");
  const [busy, setBusy] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  useEffect(() => { if (f) setTxt(fmtFator(f.usado)); }, [f?.usado]);
  if (!f) return null;
  const gravar = async (valor: number | null) => {
    setBusy(true); setErro(null);
    try { await api.fatorPrograma(projetoId, valor); await recarregar(); avisar(valor === null ? "Voltei à escala estimada." : "Escala ajustada."); }
    catch (x) { setErro(msgErro(x)); } finally { setBusy(false); }
  };
  const n = num(txt);
  return (
    <div class="md-form md-fator">
      <span class="md-rotulo">Escala dos símbolos do programa</span>
      <p class="gaveta-nota">Tamanho no desenho = tamanho nominal em mm de papel x fator ({fmtFator(f.usado)} unidades do desenho por mm). Estimado
        pelos {f.fonte}: {fmtFator(f.estimado)}.{f.ajustado ? " Ajustado por você." : ""}</p>
      {f.aviso_unidade && <p class="md-aviso">{f.aviso_unidade}</p>}
      <div class="md-variante">
        <input aria-label="Fator de escala" inputMode="decimal" value={txt} onInput={(e) => setTxt((e.target as HTMLInputElement).value)} />
        <button class="botao" disabled={busy || isNaN(n) || n <= 0} onClick={() => void gravar(n)}>Ajustar</button>
        <button class="botao discreto" disabled={busy || f.ajustado == null} onClick={() => void gravar(null)}>Estimado</button>
      </div>
      {erro && <p class="md-erro" role="alert">{erro}</p>}
    </div>
  );
}

function SecaoPrograma({ projetoId, est, selecao, ocupado, recarregar, propostaCriada }: {
  projetoId: string; est: EstadoModelos; selecao: string[] | null; ocupado: boolean;
  recarregar: () => Promise<void>; propostaCriada: (p: Proposta) => Promise<void>;
}) {
  const prog = est.modelos.filter((m) => m.origem_modelo === "programa");
  const proj = est.modelos.filter((m) => m.origem_modelo !== "programa");
  const grupos = new Map<string, ModeloProjeto[]>();
  for (const m of prog) { const n = rotuloTipo(est, m); grupos.set(n, [...(grupos.get(n) ?? []), m]); }
  if (!prog.length) return null;
  return (
    <details class="md-secao md-programa">
      <summary class="md-titulo">Modelos do programa ({prog.length})</summary>
      <p class="gaveta-nota">Biblioteca própria do programa, para quando você não quer usar os modelos do desenho. Escolha qual é o ativo de cada
        tipo; se quiser, troque o que já está desenhado (sempre como proposta).</p>
      <p class="gaveta-nota md-aviso-norma">{est.aviso_biblioteca ?? "Simbologia na convenção usual de mercado, não certificação de conformidade com norma: confira com o padrão do cliente ou da concessionária."}</p>
      <FatorEscala projetoId={projetoId} est={est} recarregar={recarregar} />
      {[...grupos.entries()].sort((a, b) => a[0].localeCompare(b[0], "pt-BR")).map(([nome, lista]) => (
        <div key={nome}>
          <h4 class="md-grupo">{nome}</h4>
          <ul class="md-lista">
            {lista.map((m) => <CartaoPrograma key={m.id} projetoId={projetoId} est={est} m={m} selecao={selecao} ocupado={ocupado}
              doProjeto={proj.filter((x) => x.tipo === m.tipo && x.classe === m.classe && x.ocorrencias > 0)} recarregar={recarregar} propostaCriada={propostaCriada} />)}
          </ul>
        </div>
      ))}
    </details>
  );
}

// ------------------------------------------------------------------ gaveta

export function GavetaModelos(p: PropsModelos) {
  const [est, setEst] = useState<EstadoModelos | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const carregar = async () => {
    try { setEst(await api.modelos(p.projetoId, p.versao)); setErro(null); } catch (e) { setErro(msgErro(e)); }
  };
  useEffect(() => { setEst(null); void carregar(); }, [p.projetoId, p.versao]);

  const grupos = useMemo(() => {
    const g = new Map<string, ModeloProjeto[]>();
    for (const m of (est?.modelos ?? []).filter((x) => x.origem_modelo !== "programa")) {
      const nome = rotuloTipo(est!, m);
      g.set(nome, [...(g.get(nome) ?? []), m]);
    }
    return [...g.entries()].sort((a, b) => a[0].localeCompare(b[0], "pt-BR"));
  }, [est]);

  return (
    <Gaveta titulo="Modelos do projeto" fechar={p.fechar}>
      <p class="gaveta-nota">Os modelos são o padrão do projeto: a IA e as ferramentas criam elementos iguais a eles e montam a legenda com eles.</p>
      {erro && (
        <div class="md-erro" role="alert">{erro} <button class="botao" onClick={() => void carregar()}>Tentar de novo</button></div>
      )}
      {!est && !erro && <p class="gaveta-nota">Carregando…</p>}
      {est && <>
        <UsarSelecao projetoId={p.projetoId} est={est} selecao={p.selecao} recarregar={carregar} ocupado={p.ocupado} />
        <section class="md-secao">
          <h3 class="md-titulo">Do seu projeto</h3>
          {!est.modelos.some((m) => m.origem_modelo !== "programa") && <p class="gaveta-nota">Ainda não há modelos confirmados. Confirme as sugestões abaixo ou use uma seleção da planta.</p>}
          {grupos.map(([nome, lista]) => (
            <div key={nome}>
              <h4 class="md-grupo">{nome}</h4>
              <ul class="md-lista">
                {lista.map((m) => <Cartao key={m.id} projetoId={p.projetoId} versao={p.versao} est={est} m={m} ocupado={p.ocupado} recarregar={carregar} mostrar={p.mostrar} />)}
              </ul>
            </div>
          ))}
        </section>
        <section class="md-secao">
          <h3 class="md-titulo">Sugeridos pelo servidor ({est.sugestoes.length})</h3>
          {!est.sugestoes.length && <p class="gaveta-nota">Nenhuma sugestão pendente: o servidor não reconheceu símbolos nem percursos novos.</p>}
          <ul class="md-lista">
            {est.sugestoes.map((m) => <Cartao key={m.id} projetoId={p.projetoId} versao={p.versao} est={est} m={m} ocupado={p.ocupado} recarregar={carregar} mostrar={p.mostrar} />)}
          </ul>
          {!!est.sugestoes.length && <button class="botao discreto" onClick={() => api.modelosSugerir(p.projetoId, true).then(carregar).catch((e) => avisar(msgErro(e), "erro"))}>Rever sugestões descartadas</button>}
        </section>
        <SecaoPrograma projetoId={p.projetoId} est={est} selecao={p.selecao} ocupado={p.ocupado} recarregar={carregar} propostaCriada={p.propostaCriada} />
        <Legenda projetoId={p.projetoId} ocupado={p.ocupado} gerarLegenda={p.gerarLegenda} fechar={p.fechar} />
      </>}
    </Gaveta>
  );
}
