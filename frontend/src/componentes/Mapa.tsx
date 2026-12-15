// Gaveta "Mapa": o significado do projeto (zonas, referências e convenções) que a IA usa para entender pedidos como
// "afaste a caixa do galpão". O servidor sugere (determinístico + leitura com IA, uma vez por projeto); o usuário confirma,
// renomeia, exclui ou cria zonas a partir da marcação. Rotas /projetos/{id}/mapa (docs/mapa-projeto.md).
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api } from "../api";
import type { ConvencaoMapa, EstadoMapa, ReferenciaMapa, ZonaMapa } from "../tipos";
import { avisar, dataCurta, msgErro, plural } from "../util";
import { Gaveta } from "./Gavetas";

export const TIPOS_ZONA = ["ambiente", "área externa", "estacionamento", "circulação", "edificação", "folha/vista", "tabela/legenda/carimbo", "outro"];

export interface PropsMapa {
  projetoId: string;
  ocupado: boolean;
  /** caixa [x0, y0, x1, y1] da marcação de área que o usuário desenhou (ou null) */
  caixaMarcacao: number[] | null;
  /** zoom na zona e contorno destacado; a gaveta fecha */
  mostrar: (z: ZonaMapa) => void;
  /** liga/desliga os contornos de todas as zonas na planta */
  zonasNaPlanta: "nenhuma" | "uma" | "todas";
  alternarZonas: (zonas: ZonaMapa[] | null) => void;
  fechar: () => void;
}

const ESTADOS: Record<string, string> = {
  pendente: "Ainda não lido",
  gerando: "Lendo o projeto…",
  pronto: "Leitura pronta",
  so_deterministico: "Só o básico, sem IA",
  falhou: "A leitura falhou",
  cancelado: "Leitura cancelada",
};

const selo = (z: { confirmada: boolean; origem: string }) =>
  z.confirmada || z.origem === "usuario" ? "confirmada" : "sugerida";

function Cartao({ z, projetoId, ocupado, recarregar, mostrar }: {
  z: ZonaMapa; projetoId: string; ocupado: boolean; recarregar: () => Promise<void>; mostrar: (z: ZonaMapa) => void;
}) {
  const [editando, setEditando] = useState(false);
  const [nome, setNome] = useState(z.nome);
  const [tipo, setTipo] = useState(z.tipo);
  const [desc, setDesc] = useState(z.descricao);
  const [livre, setLivre] = useState(true);
  const agir = async (f: () => Promise<unknown>) => {
    setLivre(false);
    try { await f(); await recarregar(); } catch (e) { avisar(msgErro(e), "erro"); } finally { setLivre(true); }
  };
  const s = selo(z);
  return (
    <li class={`md-item${s === "sugerida" ? " sugerido" : ""}`}>
      <div class="md-linha">
        <div class="md-texto">
          <b>{z.nome}</b>
          {z.descricao && <small>{z.descricao}</small>}
          <span class="md-meta">
            <span class={`md-selo${s === "confirmada" ? " ativo" : ""}`}>{s}</span>
            {z.verificar && <span class="md-selo aviso">verificar</span>}
            {z.aproximada && <span class="md-selo">contorno aproximado</span>}
            {z.origem === "ia" && <span class="md-selo">lida pela IA</span>}
          </span>
        </div>
      </div>
      {editando ? (
        <div class="md-form">
          <label class="md-rotulo">Nome<input value={nome} maxLength={60} onInput={(e) => setNome((e.target as HTMLInputElement).value)} /></label>
          <label class="md-rotulo">Tipo
            <select value={tipo} onChange={(e) => setTipo((e.target as HTMLSelectElement).value)}>
              {TIPOS_ZONA.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </label>
          <label class="md-rotulo">Descrição<input value={desc} maxLength={160} onInput={(e) => setDesc((e.target as HTMLInputElement).value)} /></label>
          <div class="md-acoes">
            <button class="botao primario" disabled={!livre || !nome.trim()} onClick={() => agir(async () => { await api.mapaZonaEditar(projetoId, z.id, { nome, tipo, descricao: desc }); setEditando(false); })}>Salvar</button>
            <button class="botao discreto" onClick={() => setEditando(false)}>Cancelar</button>
          </div>
        </div>
      ) : (
        <div class="md-acoes">
          {z.caixa && <button class="botao" onClick={() => mostrar(z)}>Mostrar na planta</button>}
          <button class="botao" disabled={ocupado || !livre} onClick={() => { setNome(z.nome); setTipo(z.tipo); setDesc(z.descricao); setEditando(true); }}>Editar</button>
          {(s === "sugerida" || z.verificar) && <button class="botao" disabled={!livre} onClick={() => agir(() => api.mapaZonaEditar(projetoId, z.id, { confirmada: true }))}>Confirmar</button>}
          <button class="botao discreto" disabled={!livre} onClick={() => { if (confirm(`Excluir a zona "${z.nome}"? A leitura não a sugere de novo.`)) void agir(() => api.mapaZonaExcluir(projetoId, z.id)); }}>Excluir</button>
        </div>
      )}
    </li>
  );
}

function NovaZona({ projetoId, caixa, recarregar }: { projetoId: string; caixa: number[] | null; recarregar: () => Promise<void> }) {
  const [aberta, setAberta] = useState(false);
  const [nome, setNome] = useState("");
  const [tipo, setTipo] = useState("ambiente");
  const [livre, setLivre] = useState(true);
  if (!caixa) {
    return <p class="gaveta-nota">Para criar uma zona, desenhe um retângulo (ou nuvem) sobre a área na planta e abra o Mapa de novo.</p>;
  }
  if (!aberta) return <button class="botao" onClick={() => setAberta(true)}>Nova zona a partir da marcação</button>;
  return (
    <div class="md-form">
      <label class="md-rotulo">Nome da zona (como você a chama)
        <input value={nome} maxLength={60} placeholder="ex.: Galpão manutenção" onInput={(e) => setNome((e.target as HTMLInputElement).value)} />
      </label>
      <label class="md-rotulo">Tipo
        <select value={tipo} onChange={(e) => setTipo((e.target as HTMLSelectElement).value)}>
          {TIPOS_ZONA.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
      </label>
      <div class="md-acoes">
        <button class="botao primario" disabled={!livre || !nome.trim()} onClick={async () => {
          setLivre(false);
          try { await api.mapaZonaCriar(projetoId, { nome: nome.trim(), caixa, tipo }); setNome(""); setAberta(false); await recarregar(); avisar("Zona criada e confirmada."); }
          catch (e) { avisar(msgErro(e), "erro"); } finally { setLivre(true); }
        }}>Criar zona</button>
        <button class="botao discreto" onClick={() => setAberta(false)}>Cancelar</button>
      </div>
    </div>
  );
}

function ItemSimples({ titulo, sub, selos, editar, confirmar, excluir }: {
  titulo: string; sub?: string; selos: preact.ComponentChildren; editar: (novo: string) => Promise<void>; confirmar?: () => Promise<void>; excluir: () => Promise<void>;
}) {
  const [editando, setEditando] = useState(false);
  const [v, setV] = useState(titulo);
  const [livre, setLivre] = useState(true);
  const agir = async (f: () => Promise<void>) => { setLivre(false); try { await f(); } catch (e) { avisar(msgErro(e), "erro"); } finally { setLivre(true); } };
  return (
    <li class="md-item">
      <div class="md-texto"><b>{titulo}</b>{sub && <small>{sub}</small>}<span class="md-meta">{selos}</span></div>
      {editando ? (
        <div class="md-form">
          <input value={v} maxLength={140} onInput={(e) => setV((e.target as HTMLInputElement).value)} aria-label="Texto" />
          <div class="md-acoes">
            <button class="botao primario" disabled={!livre || !v.trim()} onClick={() => agir(async () => { await editar(v.trim()); setEditando(false); })}>Salvar</button>
            <button class="botao discreto" onClick={() => setEditando(false)}>Cancelar</button>
          </div>
        </div>
      ) : (
        <div class="md-acoes">
          <button class="botao" disabled={!livre} onClick={() => { setV(titulo); setEditando(true); }}>Editar</button>
          {confirmar && <button class="botao" disabled={!livre} onClick={() => agir(confirmar)}>Confirmar</button>}
          <button class="botao discreto" disabled={!livre} onClick={() => agir(excluir)}>Excluir</button>
        </div>
      )}
    </li>
  );
}

export function GavetaMapa(p: PropsMapa) {
  const [est, setEst] = useState<EstadoMapa | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [novaConv, setNovaConv] = useState("");
  const alt = useRef(p.alternarZonas);
  alt.current = p.alternarZonas;
  const carregar = async () => {
    try { const e = await api.mapa(p.projetoId); setEst(e); setErro(null); if (p.zonasNaPlanta === "todas") alt.current(e.mapa.zonas); } catch (e) { setErro(msgErro(e)); }
  };
  useEffect(() => { setEst(null); void carregar(); }, [p.projetoId]);
  const gerando = !!est && (est.em_execucao || est.mapa.estado === "gerando");
  useEffect(() => {
    if (!gerando) return;
    const t = setInterval(() => void carregar(), 2500);
    return () => clearInterval(t);
  }, [gerando]);

  const grupos = useMemo(() => {
    const g = new Map<string, ZonaMapa[]>();
    for (const z of est?.mapa.zonas ?? []) g.set(z.tipo, [...(g.get(z.tipo) ?? []), z]);
    return TIPOS_ZONA.filter((t) => g.has(t)).map((t) => [t, g.get(t)!] as const)
      .concat([...g.keys()].filter((t) => !TIPOS_ZONA.includes(t)).map((t) => [t, g.get(t)!] as const));
  }, [est]);

  const gerar = async (soDet: boolean) => {
    try { setEst(await api.mapaGerar(p.projetoId, soDet)); } catch (e) { avisar(msgErro(e), "erro"); }
  };
  const m = est?.mapa;
  const releitura = () => {
    if (confirm("Ler o projeto de novo?\n\nA leitura usa IA (tempo e, no Claude, custo). O que você confirmou, criou ou editou NÃO é apagado nem sobrescrito; só as sugestões ainda não confirmadas são substituídas.")) void gerar(false);
  };

  return (
    <Gaveta titulo="Mapa do projeto" fechar={p.fechar}>
      <p class="gaveta-nota">O mapa diz à IA o que cada área é (galpão, vagas, calçada…) e como ler as cores. Ele é lido uma vez e só muda quando você muda o sentido de algo. As posições dos elementos continuam sendo calculadas a cada revisão.</p>
      {erro && <div class="md-erro" role="alert">{erro} <button class="botao" onClick={() => void carregar()}>Tentar de novo</button></div>}
      {!est && !erro && <p class="gaveta-nota">Carregando…</p>}
      {est && m && <>
        <section class="md-secao" aria-live="polite">
          <h3 class="md-titulo">{ESTADOS[m.estado] ?? m.estado}</h3>
          {gerando && <p class="gaveta-nota">{m.progresso.total ? `${m.progresso.feito} de ${plural(m.progresso.total, "região", "regiões")}` : "Preparando a leitura…"}</p>}
          {m.motivo && !gerando && <p class={m.estado === "falhou" ? "md-erro" : "gaveta-nota"}>{m.motivo}</p>}
          {!gerando && m.gerado_em && <p class="gaveta-nota">Lido por IA em {dataCurta(m.gerado_em)}
            {m.uso.idas ? ` · ${plural(m.uso.idas, "consulta", "consultas")}, ${plural(m.uso.imagens, "imagem", "imagens")}, ${Math.round(m.uso.segundos)} s` : ""}</p>}
          {est.defasado && !gerando && <p class="gaveta-nota">O desenho mudou depois da leitura: o mapa foi conferido por código e o que sumiu está marcado como "verificar".</p>}
          <div class="md-acoes">
            {gerando && <button class="botao" onClick={() => api.mapaCancelar(p.projetoId).then(carregar).catch((e) => avisar(msgErro(e), "erro"))}>Cancelar leitura</button>}
            {!gerando && (m.estado === "falhou" || m.estado === "cancelado" || m.estado === "so_deterministico" || m.estado === "pendente") &&
              <button class="botao primario" disabled={p.ocupado} onClick={() => void gerar(false)}>{m.estado === "falhou" ? "Tentar de novo" : "Ler o projeto com IA"}</button>}
            {!gerando && m.estado === "pronto" && <button class="botao" disabled={p.ocupado} onClick={releitura}>Ler o projeto de novo</button>}
            {p.zonasNaPlanta !== "todas" && !!m.zonas.length && <button class="botao discreto" onClick={() => p.alternarZonas(m.zonas)}>Mostrar zonas na planta</button>}
            {p.zonasNaPlanta !== "nenhuma" && <button class="botao discreto" onClick={() => p.alternarZonas(null)}>Ocultar contornos</button>}
          </div>
        </section>

        <section class="md-secao">
          <h3 class="md-titulo">Zonas ({m.zonas.length})</h3>
          <NovaZona projetoId={p.projetoId} caixa={p.caixaMarcacao} recarregar={carregar} />
          {!m.zonas.length && <p class="gaveta-nota">Nenhuma zona ainda. O servidor não encontrou rótulos de ambiente; crie as suas a partir de uma marcação.</p>}
          {grupos.map(([tipo, lista]) => (
            <div key={tipo}>
              <h4 class="md-grupo">{tipo}</h4>
              <ul class="md-lista">{lista.map((z) => <Cartao key={z.id} z={z} projetoId={p.projetoId} ocupado={p.ocupado} recarregar={carregar} mostrar={p.mostrar} />)}</ul>
            </div>
          ))}
        </section>

        <section class="md-secao">
          <h3 class="md-titulo">Referências ({m.referencias.length})</h3>
          <p class="gaveta-nota">Linhas que a IA usa para se orientar, com o nome que você usaria ("muro da divisa", "linha cinza da calçada").</p>
          <ul class="md-lista">
            {m.referencias.map((r: ReferenciaMapa) => (
              <ItemSimples key={r.id} titulo={r.nome}
                sub={[r.descricao, r.comprimento_m ? `${String(r.comprimento_m).replace(".", ",")} m` : "", `${r.n} ${r.n === 1 ? "elemento" : "elementos"}`].filter(Boolean).join(" · ")}
                selos={<><span class={`md-selo${r.confirmada || r.origem === "usuario" ? " ativo" : ""}`}>{selo(r)}</span>{r.verificar && <span class="md-selo aviso">verificar</span>}</>}
                editar={async (v) => { await api.mapaRefEditar(p.projetoId, r.id, { nome: v }); await carregar(); }}
                confirmar={selo(r) === "sugerida" ? async () => { await api.mapaRefEditar(p.projetoId, r.id, { confirmada: true }); await carregar(); } : undefined}
                excluir={async () => { await api.mapaRefExcluir(p.projetoId, r.id); await carregar(); }} />
            ))}
          </ul>
        </section>

        <section class="md-secao">
          <h3 class="md-titulo">Convenções ({m.convencoes.length})</h3>
          <ul class="md-lista">
            {m.convencoes.map((c: ConvencaoMapa) => (
              <ItemSimples key={c.id} titulo={c.texto}
                selos={<span class={`md-selo${c.confirmada || c.origem === "usuario" ? " ativo" : ""}`}>{selo(c)}</span>}
                editar={async (v) => { await api.mapaConvEditar(p.projetoId, c.id, { texto: v }); await carregar(); }}
                confirmar={selo(c) === "sugerida" ? async () => { await api.mapaConvEditar(p.projetoId, c.id, { confirmada: true }); await carregar(); } : undefined}
                excluir={async () => { await api.mapaConvExcluir(p.projetoId, c.id); await carregar(); }} />
            ))}
          </ul>
          <div class="md-form">
            <input value={novaConv} maxLength={140} placeholder='ex.: "tomadas em ELE-TOMADA"' aria-label="Nova convenção" onInput={(e) => setNovaConv((e.target as HTMLInputElement).value)} />
            <button class="botao" disabled={!novaConv.trim()} onClick={async () => {
              try { await api.mapaConvCriar(p.projetoId, novaConv.trim()); setNovaConv(""); await carregar(); } catch (e) { avisar(msgErro(e), "erro"); }
            }}>Adicionar convenção</button>
          </div>
        </section>
      </>}
    </Gaveta>
  );
}
