// Painel de conversa com a IA + lista de propostas. Lateral no tablet/desktop, folha no celular.
import type { JSX } from "preact";
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import type { Marcacao, Proposta, Provedor, UsoPedido } from "../tipos";
import { dataCurta, hora, plural } from "../util";
import { Icone } from "./Icones";

export type Passo = { tipo: "status" | "ferramenta" | "pensamento"; texto: string; nome?: string; erro?: boolean };

export type Msg =
  | { k: "usuario"; id: string; texto: string; marcacoes: number; ajuste?: boolean; acao?: boolean; em?: string; pedidoId?: string; marcs?: Marcacao[] }
  | { k: "ia"; id: string; texto: string; passos: Passo[]; andamento: boolean; status?: string; erro?: string; fim?: string; pedidoId?: string; em?: string; quebra?: boolean; uso?: UsoPedido }
  | { k: "proposta"; id: string; propostaId: string; descricao?: string; em?: string };

const NOMES_FERRAMENTAS: Record<string, string> = {
  consultar_regiao: "Consultou a região",
  buscar: "Buscou no desenho",
  obter_entidade: "Leu uma entidade",
  listar_camadas: "Listou as camadas",
  listar_blocos: "Listou os blocos",
  pontos_notaveis: "Procurou pontos de encaixe",
  ver_regiao: "Olhou o recorte da planta",
  inserir_bloco: "Inseriu bloco",
  desenhar_linha: "Desenhou linha",
  desenhar_polilinha: "Desenhou polilinha",
  desenhar_circulo: "Desenhou círculo",
  desenhar_arco: "Desenhou arco",
  escrever_texto: "Escreveu texto",
  mover: "Moveu",
  copiar: "Copiou",
  girar: "Girou",
  apagar: "Apagou",
  alterar_propriedades: "Alterou propriedades",
  alterar_atributos: "Alterou atributos",
  alterar_texto: "Alterou texto",
  ver_rascunho: "Conferiu o rascunho",
  desfazer_operacao: "Desfez a última operação",
  classificar_simbolos: "Classificou os símbolos",
  quantitativo: "Calculou o quantitativo",
  quadro_de_cargas: "Montou o quadro de cargas",
  verificar_nbr5410: "Verificou a NBR 5410",
  calcular_queda_tensao: "Calculou a queda de tensão",
  dimensionar_condutor: "Dimensionou condutor",
  ocupacao_eletroduto: "Calculou a ocupação do eletroduto",
  numerar_circuitos: "Numerou circuitos",
};

export function nomeFerramenta(nome: string) {
  const n = nome.replace(/^mcp__[^_]+__/, "");
  return NOMES_FERRAMENTAS[n] ?? n.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

const STATUS_PROPOSTA: Record<string, string> = {
  rascunho: "Rascunho",
  pendente: "Aguardando você",
  aceita: "Aceita",
  rejeitada: "Rejeitada",
  obsoleta: "Desatualizada",
};

export function contagem(p: Proposta) {
  const pv = p.previa;
  const t = Array.isArray(pv?.tabelas) ? pv!.tabelas!.length : 0;
  return { a: pv?.adicionadas?.length ?? 0, r: pv?.removidas?.length ?? 0, m: pv?.modificadas?.length ?? 0, t };
}

export function Contagem({ p }: { p: Proposta }) {
  const { a, r, m, t } = contagem(p);
  return (
    <span class="contagem">
      {a > 0 && <span class="c-add">{plural(a, "nova", "novas")}</span>}
      {r > 0 && <span class="c-rem">{plural(r, "removida", "removidas")}</span>}
      {m > 0 && <span class="c-mod">{plural(m, "alterada", "alteradas")}</span>}
      {t > 0 && <span class="c-tab">{plural(t, "mudança de tabela", "mudanças de tabela")}</span>}
      {!a && !r && !m && !t && <span>sem alterações</span>}
    </span>
  );
}

interface Props {
  msgs: Msg[];
  propostas: Proposta[];
  propostaAtiva: Proposta | null;
  provedores: Provedor[];
  provedor: string | null;
  setProvedor: (id: string | null) => void;
  nMarcacoes: number;
  ajusteDe: Proposta | null;
  cancelarAjuste: () => void;
  trabalhando: boolean;
  enviar: (texto: string) => Promise<boolean>;
  cancelarPedido: () => void;
  verProposta: (pid: string) => void;
  limparMarcacoes: () => void;
  /** marcações de pedidos anteriores, esmaecidas na planta */
  nAntigas: number;
  limparAntigas: () => void;
  /** marcações do pedido original que vão junto num ajuste */
  nMarcacoesAjuste: number;
  verMarcacoes: (msgId: string) => void;
  realceMsg: string | null;
  folha: boolean;
  aberta: boolean;
  setAberta: (v: boolean) => void;
  focoComposer: number;
}

export function Painel(p: Props) {
  const [aba, setAba] = useState<"conversa" | "propostas">("conversa");
  const [texto, setTexto] = useState("");
  const lista = useRef<HTMLDivElement>(null);
  const caixa = useRef<HTMLTextAreaElement>(null);
  const pendentes = p.propostas.filter((x) => x.status === "pendente").length;
  const statusPorId = new Map(p.propostas.map((x) => [x.id, x]));

  useLayoutEffect(() => {
    const el = lista.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [p.msgs, aba, p.aberta]);

  useEffect(() => {
    if (p.focoComposer) { setAba("conversa"); caixa.current?.focus(); }
  }, [p.focoComposer]);

  useLayoutEffect(() => {
    const el = caixa.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 160) + "px";
  }, [texto]);

  const submeter = async (e?: Event) => {
    e?.preventDefault();
    const t = texto.trim();
    if (!t || p.trabalhando) return;
    if (await p.enviar(t)) setTexto("");
  };

  const tecla = (e: KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !matchMedia("(pointer: coarse)").matches) {
      e.preventDefault();
      void submeter();
    }
  };

  const ultima = [...p.msgs].reverse().find((m) => m.k === "ia") as Extract<Msg, { k: "ia" }> | undefined;
  const resumoRecolhido = ultima?.andamento
    ? ultima.status || "A IA está trabalhando…"
    : ultima?.erro || (ultima?.texto ? ultima.texto.split("\n")[0] : "Marque a planta e descreva a mudança.");

  return (
    <aside class={`painel${p.folha ? " folha" : ""}${p.folha && p.aberta ? " aberta" : ""}`} aria-label="Conversa com a IA">
      {p.folha && (
        <button class="folha-alca" onClick={() => p.setAberta(!p.aberta)} aria-expanded={p.aberta}
          aria-label={p.aberta ? "Recolher conversa" : "Abrir conversa"}>
          <span class="alca" />
          {!p.aberta && (
            <span class={`folha-resumo${ultima?.andamento ? " andamento" : ""}`}>
              {ultima?.andamento && <span class="pulso" aria-hidden="true" />}
              {resumoRecolhido}
            </span>
          )}
        </button>
      )}

      <div class="painel-cabeca">
        <div class="abas" role="tablist">
          <button role="tab" aria-selected={aba === "conversa"} class={aba === "conversa" ? "ativa" : ""} onClick={() => setAba("conversa")}>Conversa</button>
          <button role="tab" aria-selected={aba === "propostas"} class={aba === "propostas" ? "ativa" : ""} onClick={() => setAba("propostas")}>
            Propostas{pendentes > 0 && <span class="selo-num">{pendentes}</span>}
          </button>
        </div>
        {p.provedores.length > 0 && (
          <label class="seletor-provedor" title="Quem responde aos pedidos">
            <span class="sr">Provedor de IA</span>
            <select value={p.provedor ?? ""} onChange={(e) => p.setProvedor((e.target as HTMLSelectElement).value || null)}>
              <option value="">{(() => { const d = p.provedores.find((x) => x.padrao); return d ? `Padrão (${d.nome})` : "IA padrão"; })()}</option>
              {p.provedores.map((pv) => (
                <option value={pv.id} disabled={!pv.disponivel} title={pv.detalhe}>
                  {pv.nome}{!pv.disponivel ? " (indisponível)" : ""}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      {aba === "conversa" && (
        <div class="mensagens" ref={lista}>
          {p.msgs.length === 0 && (
            <div class="conversa-vazia">
              <p>Marque a planta como numa prancha impressa e escreva o que muda. Por exemplo:</p>
              <ul>
                <li>“Troca essas 3 tomadas pro circuito 5.”</li>
                <li>“Passa o eletroduto por aqui até o quadro.”</li>
                <li>“Coloca uma TUG de 600 VA nessa parede.”</li>
              </ul>
            </div>
          )}
          {p.msgs.map((m) => <Mensagem key={m.id} m={m} proposta={m.k === "proposta" ? statusPorId.get(m.propostaId) : undefined}
            ativa={m.k === "proposta" ? p.propostaAtiva?.id === m.propostaId : p.realceMsg === m.id}
            verProposta={p.verProposta} verMarcacoes={p.verMarcacoes} />)}
        </div>
      )}

      {aba === "propostas" && (
        <div class="mensagens lista-propostas">
          {p.propostas.length === 0 && <div class="conversa-vazia"><p>Nenhuma proposta neste projeto ainda.</p></div>}
          {p.propostas.map((x) => (
            <button key={x.id} class={`item-proposta st-${x.status}${p.propostaAtiva?.id === x.id ? " ativa" : ""}`} onClick={() => p.verProposta(x.id)}>
              <span class="ip-topo">
                <span class="ip-status">{STATUS_PROPOSTA[x.status] ?? x.status}{x.status === "aceita" && x.versao_resultante ? `, virou a rev ${x.versao_resultante}` : ""}</span>
                <span class="ip-data">{dataCurta(x.criada_em)}</span>
              </span>
              <span class="ip-desc">{x.descricao || "Proposta sem descrição"}</span>
              <Contagem p={x} />
            </button>
          ))}
        </div>
      )}

      <form class="composer" onSubmit={submeter}>
        {(p.nMarcacoes > 0 || p.ajusteDe || p.nAntigas > 0) && (
          <div class="composer-contexto">
            {p.nMarcacoes > 0 && (
              <span class="chip chip-marcacoes">
                {plural(p.nMarcacoes, "marcação vai junto", "marcações vão junto")}
                <button type="button" onClick={p.limparMarcacoes} title="Limpar marcações" aria-label="Limpar marcações"><Icone.fechar /></button>
              </span>
            )}
            {p.ajusteDe && (
              <span class="chip chip-ajuste">
                Ajustando: {p.ajusteDe.descricao || "proposta"}
                {p.nMarcacoesAjuste > 0 && ` (com ${plural(p.nMarcacoesAjuste, "marcação", "marcações")} do pedido)`}
                <button type="button" onClick={p.cancelarAjuste} title="Não ajustar" aria-label="Cancelar ajuste"><Icone.fechar /></button>
              </span>
            )}
            {p.nAntigas > 0 && (
              <span class="chip chip-antigas" title="Marcações de pedidos já enviados. Não vão no próximo pedido.">
                {plural(p.nAntigas, "antiga esmaecida", "antigas esmaecidas")}
                <button type="button" class="chip-texto" onClick={p.limparAntigas}>limpar antigas</button>
              </span>
            )}
          </div>
        )}
        <div class="composer-linha">
          <textarea ref={caixa} rows={1} value={texto} placeholder={p.ajusteDe ? "O que mudar na proposta?" : "Descreva a mudança…"}
            onInput={(e) => setTexto((e.target as HTMLTextAreaElement).value)} onKeyDown={tecla}
            onFocus={() => p.folha && !p.aberta && p.setAberta(true)} aria-label="Pedido para a IA" />
          {p.trabalhando
            ? <button type="button" class="botao-enviar parar" onClick={p.cancelarPedido} title="Parar a IA" aria-label="Parar"><Icone.parar /></button>
            : <button type="submit" class="botao-enviar" disabled={!texto.trim()} title="Enviar" aria-label="Enviar"><Icone.enviar /></button>}
        </div>
      </form>
    </aside>
  );
}

function Mensagem({ m, proposta, ativa, verProposta, verMarcacoes }: {
  m: Msg; proposta?: Proposta; ativa: boolean; verProposta: (id: string) => void; verMarcacoes: (msgId: string) => void;
}): JSX.Element {
  if (m.k === "usuario") {
    const comMarcas = !!m.marcs?.length;
    return (
      <div class={`msg msg-usuario${comMarcas ? " com-marcas" : ""}${ativa ? " realcada" : ""}`}>
        {comMarcas
          ? <button type="button" class="balao" onClick={() => verMarcacoes(m.id)} aria-pressed={ativa}
              title={ativa ? "Tirar o destaque das marcações" : "Mostrar na planta as marcações deste pedido"}>{m.texto}</button>
          : <div class="balao">{m.texto}</div>}
        <div class="msg-meta">
          {m.ajuste && <span>ajuste de proposta</span>}
          {m.acao && <span>ação direta, sem IA</span>}
          {m.marcacoes > 0 && <span class="meta-marc">{plural(m.marcacoes, "marcação", "marcações")}</span>}
          {m.em && <span>{hora(m.em)}</span>}
        </div>
      </div>
    );
  }
  if (m.k === "proposta") {
    return (
      <button class={`msg msg-proposta st-${proposta?.status ?? "pendente"}${ativa ? " ativa" : ""}`} onClick={() => verProposta(m.propostaId)}>
        <span class="mp-titulo">{proposta?.descricao || m.descricao || "Proposta"}</span>
        {proposta && <Contagem p={proposta} />}
        <span class="mp-acao">{ativa ? "Na planta agora" : "Ver na planta"}{proposta ? `  (${(STATUS_PROPOSTA[proposta.status] ?? proposta.status).toLowerCase()})` : ""}</span>
      </button>
    );
  }
  const ferramentas = m.passos.filter((x) => x.tipo === "ferramenta");
  return (
    <div class={`msg msg-ia${m.andamento ? " andamento" : ""}`}>
      {m.andamento && (
        <div class="ia-status">
          <span class="pulso" aria-hidden="true" />
          {m.status || "Pensando…"}
        </div>
      )}
      {m.passos.length > 0 && (m.andamento
        ? (
          <ol class="passos">
            {m.passos.filter((x) => x.tipo !== "status").slice(-4).map((x) => <Passo x={x} />)}
          </ol>
        )
        : (
          <details class="passos-fechados">
            <summary>{ferramentas.length ? plural(ferramentas.length, "ferramenta usada", "ferramentas usadas") : plural(m.passos.length, "passo", "passos")}</summary>
            <ol class="passos">{m.passos.map((x) => <Passo x={x} />)}</ol>
          </details>
        ))}
      {m.texto && <div class="ia-texto">{m.texto}</div>}
      {m.erro && <div class="ia-erro">{m.erro}</div>}
      {m.fim === "cancelado" && <div class="ia-nota">Pedido cancelado.</div>}
      {m.uso && !m.andamento && <RodapeUso u={m.uso} />}
    </div>
  );
}

const fmtNum = (n: number, casas = 0) => n.toLocaleString("pt-BR", { maximumFractionDigits: casas });

/** "59,7 mil tokens", "1,2 mi tokens", "842 tokens" */
export function tokensCurto(n: number): string {
  if (n >= 1e6) return `${fmtNum(n / 1e6, 1)} mi tokens`;
  if (n >= 1e3) return `${fmtNum(n / 1e3, 1)} mil tokens`;
  return plural(n, "token", "tokens");
}

/** Consumo do pedido, discreto: "59,7 mil tokens · 3 chamadas · US$ 0,07 (equiv.)" */
export function textoUso(u: UsoPedido): { curto: string; detalhe: string } {
  const cache = u.entrada_cache ?? 0;
  const total = (u.entrada ?? 0) + cache + (u.saida ?? 0);
  const partes = [tokensCurto(total), plural(u.chamadas_modelo ?? 0, "chamada", "chamadas")];
  if (u.custo_usd != null) {
    partes.push(`${u.custo_usd.toLocaleString("pt-BR", {
      style: "currency", currency: "USD", currencyDisplay: "symbol",
      minimumFractionDigits: 2, maximumFractionDigits: u.custo_usd < 0.01 ? 3 : 2,
    }).replace(/^US\$\s?|^\$\s?/, "US$ ")} (equiv.)`);
  }
  const detalhe = [`entrada ${fmtNum(u.entrada ?? 0)}`, cache ? `cache ${fmtNum(cache)}` : "", `saída ${fmtNum(u.saida ?? 0)} tokens`]
    .filter(Boolean).join(" · ") + (u.custo_usd != null ? ". Custo equivalente na API do Claude, não cobrado." : "");
  return { curto: partes.join(" · "), detalhe };
}

function RodapeUso({ u }: { u: UsoPedido }) {
  const t = textoUso(u);
  return <div class="ia-uso" title={t.detalhe}>{t.curto}</div>;
}

function Passo({ x }: { x: Passo }) {
  return (
    <li class={`passo passo-${x.tipo}${x.erro ? " passo-erro" : ""}`}>
      {x.tipo === "ferramenta" ? <Icone.ferramenta /> : x.tipo === "status" ? <Icone.certo /> : <span class="aspas">“</span>}
      <span>
        {x.tipo === "ferramenta" && x.nome && <strong>{nomeFerramenta(x.nome)}</strong>}
        {x.tipo === "ferramenta" && x.nome && x.texto ? ": " : ""}
        {x.texto}
      </span>
    </li>
  );
}
