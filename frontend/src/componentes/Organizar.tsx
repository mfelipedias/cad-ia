// Gaveta "Organizar": camadas, blocos, estilos de texto e contagem.
// Tudo passa por POST /ferramentas/{nome} (o mesmo registro da IA). As que editam viram proposta
// com prévia (ou aplicam direto, se "aplicar direto" estiver ligado); as de consulta só respondem.
// Os nomes e argumentos vêm de GET /ferramentas: aqui só se diz qual argumento recebe o item tocado;
// o resto do formulário sai do esquema.
import { useEffect, useMemo, useState } from "preact/hooks";
import { api } from "../api";
import { type ArgEsquema, converterValores, lerEsquema } from "../planta/comandos";
import type { Camada, DefinicaoBloco, FerramentaInfo, Marcacao, Proposta, ResultadoFerramenta } from "../tipos";
import { msgErro, plural } from "../util";
import { Campo } from "./FerramentasCad";
import { Gaveta } from "./Gavetas";
import { Icone } from "./Icones";
import { Contagem } from "./Painel";

type Aba = "camadas" | "blocos" | "estilos" | "contar";
const ABAS: { id: Aba; rotulo: string }[] = [
  { id: "camadas", rotulo: "Camadas" },
  { id: "blocos", rotulo: "Blocos" },
  { id: "estilos", rotulo: "Estilos" },
  { id: "contar", rotulo: "Contar" },
];

/** nomes aceitos no núcleo, em ordem de preferência */
const NOMES = {
  renomearCamada: ["renomear_camada"],
  mesclarCamadas: ["mesclar_camadas", "unir_camadas"],
  propriedadesCamada: ["propriedades_camada", "alterar_camada"],
  apagarCamada: ["apagar_camada", "excluir_camada"],
  limpar: ["limpar_nao_usados", "limpar", "purgar"],
  renomearBloco: ["renomear_bloco"],
  substituirBloco: ["substituir_bloco", "trocar_bloco"],
  listarEstilos: ["listar_estilos", "listar_estilos_texto"],
  alterarEstilo: ["alterar_estilo_texto", "alterar_estilo"],
  padronizar: ["padronizar_textos"],
  contar: ["contar"],
  semelhantes: ["contar_semelhantes"],
};

export interface PropsOrganizar {
  projetoId: string;
  versao: number;
  registro: FerramentaInfo[] | null;
  camadas: Camada[];
  blocos: DefinicaoBloco[];
  marcacoes: Marcacao[];
  /** handles da seleção atual (menu da marcação), se houver */
  selecao: string[] | null;
  /** a marcação que gerou essa seleção (o núcleo pode contar por marcação em vez de handles) */
  marcacaoSelecao?: Marcacao | null;
  /** camadas ocultas na tela: as contagens por marcação as ignoram */
  camadasOcultas?: string[];
  semPrevia: boolean;
  /** proposta em prévia no editor (a gaveta mostra o cartão se foi ela que pediu) */
  proposta: Proposta | null;
  ocupado: boolean;
  /** ferramenta que edita: o editor trata a proposta/versão; erros sobem */
  executar: (nome: string, argumentos: Record<string, any>) => Promise<ResultadoFerramenta>;
  aceitar: () => void;
  rejeitar: () => void;
  fechar: () => void;
  aba?: Aba;
}

// ------------------------------------------------------------------ utilidades

const achar = (registro: FerramentaInfo[] | null, nomes: string[]) => registro?.find((f) => nomes.includes(f.nome)) ?? null;
const argPor = (args: ArgEsquema[], re: RegExp, tipos?: ArgEsquema["tipo"][], exceto?: RegExp) =>
  args.find((a) => re.test(a.nome) && (!tipos || tipos.includes(a.tipo)) && !(exceto && exceto.test(a.nome))) ?? null;
const ESCALARES = ["numero", "inteiro", "texto", "bool", "enum", "handle"];

/** Cor ACI → CSS (aproximação da paleta do AutoCAD). */
export function corAci(i?: number | null): string {
  if (i === null || i === undefined || i === 7 || i === 256 || i === 0) return "var(--tinta)";
  const fixas: Record<number, string> = { 1: "#ff0000", 2: "#ffff00", 3: "#00ff00", 4: "#00ffff", 5: "#0000ff", 6: "#ff00ff", 8: "#808080", 9: "#c0c0c0" };
  if (fixas[i]) return fixas[i];
  if (i >= 250) return `rgb(${[51, 91, 132, 173, 214, 255].map((v) => `${v},${v},${v}`)[i - 250]})`;
  const h = Math.floor((i - 10) / 10) * 15, sub = (i - 10) % 10;
  const luz = [50, 75, 40, 65, 30, 55, 22, 45, 13, 35][sub];
  return `hsl(${h} ${sub % 2 ? 60 : 100}% ${luz}%)`;
}

function copiarTexto(t: string): Promise<void> {
  if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(t);
  const ta = document.createElement("textarea");
  ta.value = t;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  document.execCommand("copy");
  ta.remove();
  return Promise.resolve();
}

/** Grupos da resposta de `contar`, tolerando formatos: lista de {chave, quantidade} ou dicionário. */
export function gruposDe(r: Record<string, any> | null | undefined): { chave: string; quantidade: number }[] {
  if (!r) return [];
  // contar_semelhantes com modelo: uma forma só
  if (r.forma !== undefined && r.qtd !== undefined && !r.grupos) return [{ chave: String(r.forma), quantidade: Number(r.qtd) }];
  const g = r.grupos ?? r.contagem ?? r.itens ?? r.por_grupo ?? r.resultado;
  const lista = (x: any[]) => x.map((y) => (Array.isArray(y)
    ? { chave: String(y[0]), quantidade: Number(y[1] ?? 0) }
    : {
      chave: String(y.chave ?? y.forma ?? y.nome ?? y.grupo ?? y.valor ?? y.bloco ?? y.camada ?? y.tipo ?? "?"),
      quantidade: Number(y.quantidade ?? y.qtd ?? y.total ?? y.n ?? 0),
    }));
  if (Array.isArray(g)) return lista(g);
  if (Array.isArray(r)) return lista(r);
  if (g && typeof g === "object") return Object.entries(g).filter(([, v]) => typeof v === "number").map(([chave, v]) => ({ chave, quantidade: v as number }));
  return [];
}

// ------------------------------------------------------------------ formulário de uma ferramenta

interface PropsForm {
  info: FerramentaInfo;
  /** argumentos que vêm do item tocado (não aparecem no formulário) */
  fixos: Record<string, any>;
  iniciais?: Record<string, string | boolean>;
  opcoesPara?: (a: ArgEsquema) => string[] | null;
  /** argumentos escondidos além dos fixos (ex.: handles de uma seleção) */
  ocultos?: string[];
  rotulo: string;
  semPrevia: boolean;
  enviar: (args: Record<string, any>) => Promise<void>;
  cancelar: () => void;
  perigo?: boolean;
  nota?: string;
  /** rótulos próprios por argumento (ex.: camada → "Camada de destino") */
  titulos?: Record<string, string>;
}

/** Progresso de espera longa: mudanças de tabela numa planta grande levam ~35 s na prévia e no aceite. */
export function Demora({ ativo, oque }: { ativo: boolean; oque: string }) {
  const [s, setS] = useState(0);
  useEffect(() => {
    if (!ativo) { setS(0); return; }
    const t0 = Date.now();
    const i = setInterval(() => setS(Math.round((Date.now() - t0) / 1000)), 1000);
    return () => clearInterval(i);
  }, [ativo]);
  if (!ativo || s < 2) return null;
  return (
    <div class="og-progresso" role="status">
      <span>{oque}… {s} s</span>
      <div class="barra indeterminada"><div /></div>
      {s >= 6 && <small>Mudanças de camada, bloco ou estilo regravam o desenho inteiro: numa planta grande leva uns 35 s.</small>}
    </div>
  );
}

function FormFerramenta(p: PropsForm) {
  const args = useMemo(() => lerEsquema(p.info.esquema), [p.info]);
  const visiveis = args.filter((a) => !(a.nome in p.fixos) && !p.ocultos?.includes(a.nome) && ESCALARES.includes(a.tipo) && a.nome !== "selecao");
  const [valores, setValores] = useState<Record<string, string | boolean>>(() => {
    const v: Record<string, string | boolean> = { ...(p.iniciais ?? {}) };
    for (const a of visiveis) if (a.tipo === "bool" && v[a.nome] === undefined && a.padrao !== undefined && a.padrao !== null) v[a.nome] = !!a.padrao;
    return v;
  });
  const [erro, setErro] = useState<string | null>(null);
  const [enviando, setEnviando] = useState(false);
  const ordenados = [...visiveis.filter((a) => a.obrigatorio), ...visiveis.filter((a) => !a.obrigatorio)];
  const enviar = async (e?: Event) => {
    e?.preventDefault();
    const a = { ...p.fixos, ...converterValores(visiveis, valores) };
    const falta = args.filter((x) => x.obrigatorio && (a[x.nome] === undefined || a[x.nome] === "")).map((x) => x.titulo.toLowerCase());
    if (falta.length) { setErro(`Preencha: ${falta.join(", ")}.`); return; }
    setEnviando(true);
    setErro(null);
    try { await p.enviar(a); } catch (err) { setErro(msgErro(err)); } finally { setEnviando(false); }
  };
  return (
    <form class="og-form" onSubmit={enviar}>
      {p.nota && <p class="og-nota">{p.nota}</p>}
      {ordenados.length > 0 && (
        <div class="og-campos">
          {ordenados.map((a) => (
            <Campo key={a.nome} a={p.titulos?.[a.nome] ? { ...a, titulo: p.titulos[a.nome] } : a} valor={valores[a.nome]} opcoes={p.opcoesPara?.(a) ?? null}
              mudar={(v) => { setValores((x) => ({ ...x, [a.nome]: v })); setErro(null); }} />
          ))}
        </div>
      )}
      {erro && <div class="bc-erro">{erro}</div>}
      <Demora ativo={enviando} oque={p.semPrevia ? "Aplicando" : "Preparando a prévia"} />
      <div class="og-form-acoes">
        <button type="submit" class={`botao ${p.perigo ? "perigo" : "aceitar"}${enviando ? " girando" : ""}`} disabled={enviando}>
          {enviando ? "Aguarde…" : `${p.rotulo}${p.semPrevia ? "" : ": ver prévia"}`}
        </button>
        <button type="button" class="botao fantasma" onClick={p.cancelar} disabled={enviando}>Cancelar</button>
      </div>
    </form>
  );
}

// ------------------------------------------------------------------ gaveta

export function GavetaOrganizar(p: PropsOrganizar) {
  const [aba, setAba] = useState<Aba>(() => p.aba ?? ((localStorage.getItem("cad-ia:organizar-aba") as Aba) || "camadas"));
  useEffect(() => { try { localStorage.setItem("cad-ia:organizar-aba", aba); } catch { /* ok */ } }, [aba]);
  /** propostas pedidas por esta gaveta (o cartão só aparece para elas) */
  const [minhas] = useState(() => new Set<string>());
  const [, forcar] = useState(0);

  const executar = async (nome: string, args: Record<string, any>) => {
    const r = await p.executar(nome, args);
    if (r.proposta?.id) { minhas.add(r.proposta.id); forcar((n) => n + 1); }
  };

  const prop = p.proposta && minhas.has(p.proposta.id) ? p.proposta : null;
  const nomesCamadas = useMemo(() => p.camadas.map((c) => c.nome).sort((a, b) => a.localeCompare(b, "pt-BR")), [p.camadas]);
  const nomesBlocos = useMemo(() => p.blocos.map((b) => b.nome).filter((n) => !n.startsWith("*")).sort((a, b) => a.localeCompare(b, "pt-BR")), [p.blocos]);
  const comum = { ...p, executar, nomesCamadas, nomesBlocos };

  return (
    <Gaveta titulo="Organizar" fechar={p.fechar}>
      <div class="og-abas" role="tablist">
        {ABAS.map((a) => (
          <button key={a.id} role="tab" aria-selected={aba === a.id} class={aba === a.id ? "ativo" : ""} onClick={() => setAba(a.id)}>{a.rotulo}</button>
        ))}
      </div>
      {prop && <CartaoProposta p={prop} ocupado={p.ocupado} aceitar={p.aceitar} rejeitar={p.rejeitar} />}
      {!p.registro && <p class="gaveta-nota">Carregando as ferramentas do núcleo…</p>}
      {p.registro && aba === "camadas" && <AbaCamadas {...comum} />}
      {p.registro && aba === "blocos" && <AbaBlocos {...comum} />}
      {p.registro && aba === "estilos" && <AbaEstilos {...comum} />}
      {p.registro && aba === "contar" && <AbaContar {...comum} />}
    </Gaveta>
  );
}

type PropsAba = Omit<PropsOrganizar, "executar"> & { executar: (nome: string, args: Record<string, any>) => Promise<void>; nomesCamadas: string[]; nomesBlocos: string[] };

export function CartaoProposta({ p, ocupado, aceitar, rejeitar }: { p: Proposta; ocupado: boolean; aceitar: () => void; rejeitar: () => void }) {
  const tabs = Array.isArray(p.previa?.tabelas) ? p.previa!.tabelas! : [];
  return (
    <div class={`og-proposta st-${p.status}`} role="region" aria-label="Prévia da alteração">
      <strong>{p.descricao || "Alteração"}</strong>
      <Contagem p={p} />
      {tabs.length > 0 && <ul class="og-tabelas">{tabs.slice(0, 12).map((t, i) => <li key={i}>{t}</li>)}{tabs.length > 12 && <li>e mais {tabs.length - 12}</li>}</ul>}
      {p.avisos?.length > 0 && <ul class="bp-avisos">{p.avisos.map((a, i) => <li key={i}>{a}</li>)}</ul>}
      <Demora ativo={ocupado} oque="Aplicando" />
      {p.status === "pendente" ? (
        <div class="og-form-acoes">
          <button class={`botao aceitar${ocupado ? " girando" : ""}`} onClick={aceitar} disabled={ocupado}>{ocupado ? "Aplicando…" : "Aplicar"}</button>
          <button class="botao" onClick={rejeitar} disabled={ocupado}>Descartar</button>
        </div>
      ) : (
        <span class="og-nota">{p.status === "aceita" ? `Aplicada (rev ${p.versao_resultante ?? "?"}).` : "Descartada."}</span>
      )}
    </div>
  );
}

/** limpar_nao_usados só de um tipo: lista `tipos` (núcleo) ou booleanos por tipo; "só listar" fica escondido. */
function formLimpar(info: FerramentaInfo, tipo: "camadas" | "blocos" | "estilos") {
  const args = lerEsquema(info.esquema);
  const lista = args.find((a) => /tipo/.test(a.nome) && a.tipo === "handles");
  const ocultos = args.filter((a) => /listar|simular/.test(a.nome)).map((a) => a.nome);
  if (lista) return { fixos: { [lista.nome]: [tipo] }, ocultos };
  return { fixos: {}, ocultos, iniciais: Object.fromEntries(args.filter((a) => a.tipo === "bool").map((a) => [a.nome, a.nome.startsWith(tipo.slice(0, 5))])) };
}

function Indisponivel({ nome }: { nome: string }) {
  return <p class="og-nota">A ferramenta <code>{nome}</code> ainda não existe no núcleo.</p>;
}

// ------------------------------------------------------------------ camadas

function AbaCamadas(p: PropsAba) {
  const [busca, setBusca] = useState("");
  const [aberta, setAberta] = useState<string | null>(null);
  const [acao, setAcao] = useState<"renomear" | "propriedades" | "apagar" | null>(null);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [mesclando, setMesclando] = useState(false);
  const [limpando, setLimpando] = useState(false);
  const f = {
    renomear: achar(p.registro, NOMES.renomearCamada),
    propriedades: achar(p.registro, NOMES.propriedadesCamada),
    apagar: achar(p.registro, NOMES.apagarCamada),
    mesclar: achar(p.registro, NOMES.mesclarCamadas),
    limpar: achar(p.registro, NOMES.limpar),
  };
  const lista = p.camadas.filter((c) => !busca || c.nome.toLowerCase().includes(busca.toLowerCase()))
    .sort((a, b) => a.nome.localeCompare(b.nome, "pt-BR"));
  const vazias = p.camadas.filter((c) => !c.quantidade && c.nome !== "0" && c.nome.toLowerCase() !== "defpoints").length;

  // o argumento que recebe a camada tocada: "camada", "nome", "origem"… (não o "novo_nome"/"destino")
  const argCamada = (info: FerramentaInfo) => argPor(lerEsquema(info.esquema), /^de$|camada|nome|origem|antig/, ["texto", "handle", "enum"], /nov|destino|para/)?.nome ?? "camada";
  const opcoesCamada = (a: ArgEsquema) => (/destino|para|camada/.test(a.nome) && a.tipo !== "bool" && !/tipo|linha/.test(a.nome) ? p.nomesCamadas : null);
  const alternarSel = (n: string) => setSel((s) => { const x = new Set(s); if (x.has(n)) x.delete(n); else x.add(n); return x; });
  const feito = async (nome: string, args: Record<string, any>) => { await p.executar(nome, args); setAcao(null); setMesclando(false); setLimpando(false); };

  return (
    <div class="og-aba">
      <div class="og-barra">
        <input class="og-busca" type="search" placeholder={`Buscar entre ${p.camadas.length} camadas`} value={busca} onInput={(e) => setBusca((e.target as HTMLInputElement).value)} />
        <button class="botao discreto" disabled={!f.limpar} onClick={() => setLimpando(!limpando)} title={f.limpar ? "Remove camadas sem objetos" : "Ainda não existe no núcleo"}>
          Limpar não usadas{vazias ? ` (${vazias})` : ""}
        </button>
      </div>
      {limpando && f.limpar && (
        <FormFerramenta info={f.limpar} rotulo="Limpar" semPrevia={p.semPrevia} cancelar={() => setLimpando(false)}
          {...formLimpar(f.limpar, "camadas")} nota="Remove as camadas sem nenhum objeto." enviar={(a) => feito(f.limpar!.nome, a)} />
      )}
      <ul class="og-lista">
        {lista.map((c) => {
          const ab = aberta === c.nome;
          return (
            <li key={c.nome} class={`og-item${ab ? " aberto" : ""}${sel.has(c.nome) ? " marcado" : ""}`}>
              <div class="og-linha">
                <label class="og-check" title="Selecionar para mesclar">
                  <input type="checkbox" checked={sel.has(c.nome)} onChange={() => alternarSel(c.nome)} aria-label={`Selecionar ${c.nome}`} />
                </label>
                <button class="og-principal" onClick={() => { setAberta(ab ? null : c.nome); setAcao(null); }} aria-expanded={ab}>
                  <span class="amostra-cor" style={{ background: corAci(c.cor) }} title={c.cor !== null && c.cor !== undefined ? `cor ${c.cor}` : undefined} />
                  <span class="og-nome">{c.nome}</span>
                  {c.tipo_linha && <span class="og-meta">{c.tipo_linha.toLowerCase()}</span>}
                  {(!c.ligada || c.congelada || c.travada) && <span class="og-meta">{[!c.ligada && "desligada", c.congelada && "congelada", c.travada && "travada"].filter(Boolean).join(", ")}</span>}
                  <span class={`og-qtd${c.quantidade ? "" : " zero"}`}>{c.quantidade.toLocaleString("pt-BR")}</span>
                </button>
              </div>
              {ab && (
                <div class="og-detalhe">
                  <div class="og-botoes">
                    <button class={`botao discreto${acao === "renomear" ? " ativo" : ""}`} disabled={!f.renomear} onClick={() => setAcao("renomear")}><Icone.lapis /> Renomear</button>
                    <button class={`botao discreto${acao === "propriedades" ? " ativo" : ""}`} disabled={!f.propriedades} onClick={() => setAcao("propriedades")}><Icone.propriedades /> Propriedades</button>
                    <button class={`botao discreto perigo${acao === "apagar" ? " ativo" : ""}`} disabled={!f.apagar} onClick={() => setAcao("apagar")}><Icone.lixeira /> Apagar</button>
                  </div>
                  {acao === "renomear" && (f.renomear ? (
                    <FormFerramenta key={`r${c.nome}`} info={f.renomear} rotulo="Renomear" semPrevia={p.semPrevia} cancelar={() => setAcao(null)}
                      fixos={{ [argCamada(f.renomear)]: c.nome }} iniciais={{ [argPor(lerEsquema(f.renomear.esquema), /nov|destino|para/)?.nome ?? "novo_nome"]: c.nome }}
                      enviar={(a) => feito(f.renomear!.nome, a)} />
                  ) : <Indisponivel nome="renomear_camada" />)}
                  {acao === "propriedades" && (f.propriedades ? (
                    <FormFerramenta key={`p${c.nome}`} info={f.propriedades} rotulo="Salvar" semPrevia={p.semPrevia} cancelar={() => setAcao(null)}
                      fixos={{ [argCamada(f.propriedades)]: c.nome }}
                      iniciais={{
                        ...(c.cor !== null && c.cor !== undefined ? { cor: String(c.cor) } : {}),
                        ...(c.tipo_linha ? { tipo_linha: c.tipo_linha } : {}),
                        ligada: c.ligada, desligada: !c.ligada, congelada: c.congelada, travada: c.travada,
                      }}
                      opcoesPara={(a) => (/tipo|linha/.test(a.nome) && a.tipo === "texto" ? ["CONTINUOUS", "DASHED", "HIDDEN", "CENTER", "DASHDOT", "PHANTOM", "DOT"] : null)}
                      enviar={(a) => feito(f.propriedades!.nome, a)} />
                  ) : <Indisponivel nome="propriedades_camada" />)}
                  {acao === "apagar" && (f.apagar ? (
                    <FormFerramenta key={`a${c.nome}`} info={f.apagar} rotulo="Apagar" perigo semPrevia={p.semPrevia} cancelar={() => setAcao(null)}
                      fixos={{ [argCamada(f.apagar)]: c.nome }} opcoesPara={opcoesCamada}
                      nota={c.quantidade ? `${plural(c.quantidade, "objeto está", "objetos estão")} nesta camada. Escolha para onde movê-los ou deixe em branco para apagá-los junto.` : "A camada está vazia."}
                      enviar={(a) => feito(f.apagar!.nome, a)} />
                  ) : <Indisponivel nome="apagar_camada" />)}
                </div>
              )}
            </li>
          );
        })}
        {!lista.length && <li class="og-vazio">Nenhuma camada{busca ? " com esse nome" : ""}.</li>}
      </ul>
      {sel.size > 0 && (
        <div class="og-rodape">
          <div class="og-rodape-linha">
            <span><b>{sel.size}</b> {sel.size === 1 ? "camada marcada" : "camadas marcadas"}</span>
            <button class="botao fantasma" onClick={() => { setSel(new Set()); setMesclando(false); }}>Desmarcar</button>
            <button class="botao aceitar" disabled={!f.mesclar} onClick={() => setMesclando(!mesclando)} title={f.mesclar ? "" : "Ainda não existe no núcleo"}>Mesclar em…</button>
          </div>
          {mesclando && f.mesclar && (() => {
            const args = lerEsquema(f.mesclar.esquema);
            const origem = argPor(args, /camadas|orige/, ["handles"])?.nome ?? "camadas";
            return (
              <FormFerramenta info={f.mesclar} rotulo="Mesclar" semPrevia={p.semPrevia} cancelar={() => setMesclando(false)}
                fixos={{ [origem]: [...sel] }} opcoesPara={opcoesCamada}
                nota={`Os objetos de ${[...sel].join(", ")} vão para a camada destino; as de origem somem.`}
                enviar={async (a) => { await feito(f.mesclar!.nome, a); setSel(new Set()); }} />
            );
          })()}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ blocos

function AbaBlocos(p: PropsAba) {
  const [busca, setBusca] = useState("");
  const [aberta, setAberta] = useState<string | null>(null);
  const [acao, setAcao] = useState<"renomear" | "substituir" | null>(null);
  const [limpando, setLimpando] = useState(false);
  const [internos, setInternos] = useState(false);
  const f = {
    renomear: achar(p.registro, NOMES.renomearBloco),
    substituir: achar(p.registro, NOMES.substituirBloco),
    limpar: achar(p.registro, NOMES.limpar),
  };
  const lista = p.blocos
    .filter((b) => !b.nome.startsWith("*") && (internos || !b.nome.startsWith("_")))
    .filter((b) => !busca || b.nome.toLowerCase().includes(busca.toLowerCase()))
    .sort((a, b) => b.quantidade - a.quantidade || a.nome.localeCompare(b.nome, "pt-BR"));
  const semUso = p.blocos.filter((b) => !b.quantidade && !b.nome.startsWith("*") && !b.nome.startsWith("_")).length;
  const argBloco = (info: FerramentaInfo) => argPor(lerEsquema(info.esquema), /^de$|bloco|nome|origem|antig/, ["texto", "handle", "enum"], /nov|destino|para/)?.nome ?? "bloco";
  const feito = async (nome: string, args: Record<string, any>) => { await p.executar(nome, args); setAcao(null); setLimpando(false); };
  return (
    <div class="og-aba">
      <div class="og-barra">
        <input class="og-busca" type="search" placeholder={`Buscar entre ${lista.length} blocos`} value={busca} onInput={(e) => setBusca((e.target as HTMLInputElement).value)} />
        <button class="botao discreto" disabled={!f.limpar} onClick={() => setLimpando(!limpando)}>Limpar{semUso ? ` (${semUso})` : ""}</button>
      </div>
      <label class="og-opcao"><input type="checkbox" checked={internos} onChange={() => setInternos(!internos)} /> Mostrar blocos internos (setas de cota, _…)</label>
      {limpando && f.limpar && (
        <FormFerramenta info={f.limpar} rotulo="Limpar" semPrevia={p.semPrevia} cancelar={() => setLimpando(false)}
          {...formLimpar(f.limpar, "blocos")} nota="Remove definições de bloco sem nenhuma inserção." enviar={(a) => feito(f.limpar!.nome, a)} />
      )}
      <ul class="og-lista">
        {lista.map((b) => {
          const ab = aberta === b.nome;
          return (
            <li key={b.nome} class={`og-item${ab ? " aberto" : ""}`}>
              <div class="og-linha">
                <button class="og-principal" onClick={() => { setAberta(ab ? null : b.nome); setAcao(null); }} aria-expanded={ab}>
                  <Icone.bloco2 />
                  <span class="og-nome">{b.nome}</span>
                  {b.atributos.length > 0 && <span class="og-meta" title={b.atributos.join(", ")}>{b.atributos.slice(0, 3).join(" · ")}{b.atributos.length > 3 ? "…" : ""}</span>}
                  <span class={`og-qtd${b.quantidade ? "" : " zero"}`}>{b.quantidade.toLocaleString("pt-BR")}</span>
                </button>
              </div>
              {ab && (
                <div class="og-detalhe">
                  <div class="og-botoes">
                    <button class={`botao discreto${acao === "renomear" ? " ativo" : ""}`} disabled={!f.renomear} onClick={() => setAcao("renomear")}><Icone.lapis /> Renomear</button>
                    <button class={`botao discreto${acao === "substituir" ? " ativo" : ""}`} disabled={!f.substituir || !b.quantidade} onClick={() => setAcao("substituir")}><Icone.bloco2 /> Substituir por…</button>
                  </div>
                  {acao === "renomear" && f.renomear && (
                    <FormFerramenta key={`r${b.nome}`} info={f.renomear} rotulo="Renomear" semPrevia={p.semPrevia} cancelar={() => setAcao(null)}
                      fixos={{ [argBloco(f.renomear)]: b.nome }} iniciais={{ [argPor(lerEsquema(f.renomear.esquema), /nov|destino|para/)?.nome ?? "novo_nome"]: b.nome }}
                      enviar={(a) => feito(f.renomear!.nome, a)} />
                  )}
                  {acao === "substituir" && f.substituir && (
                    <FormFerramenta key={`s${b.nome}`} info={f.substituir} rotulo="Substituir" semPrevia={p.semPrevia} cancelar={() => setAcao(null)}
                      fixos={{ [argBloco(f.substituir)]: b.nome }} ocultos={lerEsquema(f.substituir.esquema).filter((a) => a.tipo === "handles").map((a) => a.nome)}
                      opcoesPara={(a) => (/bloco|destino|para|nov/.test(a.nome) && a.tipo !== "bool" ? p.nomesBlocos.filter((n) => n !== b.nome && !n.startsWith("_")) : null)}
                      nota={`As ${plural(b.quantidade, "inserção", "inserções")} de ${b.nome} passam a ser do outro bloco (mesmo ponto, escala e rotação).`}
                      enviar={(a) => feito(f.substituir!.nome, a)} />
                  )}
                </div>
              )}
            </li>
          );
        })}
        {!lista.length && <li class="og-vazio">Nenhum bloco{busca ? " com esse nome" : ""}.</li>}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ estilos de texto

interface Estilo { nome: string; fonte?: string; altura?: number; fator_largura?: number; quantidade?: number }

function AbaEstilos(p: PropsAba) {
  const listar = achar(p.registro, NOMES.listarEstilos);
  const alterar = achar(p.registro, NOMES.alterarEstilo);
  const padronizar = achar(p.registro, NOMES.padronizar);
  const [estilos, setEstilos] = useState<Estilo[] | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [aberto, setAberto] = useState<string | null>(null);
  const [padronizando, setPadronizando] = useState(false);
  useEffect(() => {
    if (!listar) return;
    let vivo = true;
    setErro(null);
    api.ferramenta(p.projetoId, listar.nome, { argumentos: {}, versao: p.versao, aplicar: false })
      .then((r) => {
        if (!vivo) return;
        const x = r.resultado;
        const l = Array.isArray(x) ? x : x?.texto ?? x?.estilos ?? x?.itens ?? [];
        setEstilos((l as any[]).map((e) => ({
          nome: String(e.nome ?? e.name ?? "?"), fonte: e.fonte ?? e.font ?? e.arquivo, altura: e.altura ?? e.height ?? 0,
          fator_largura: e.fator_largura ?? e.largura, quantidade: e.usos ?? e.quantidade ?? e.qtd ?? e.textos,
        })));
      })
      .catch((e) => vivo && setErro(msgErro(e)));
    return () => { vivo = false; };
  }, [listar?.nome, p.versao]);
  const argEstilo = (info: FerramentaInfo) => argPor(lerEsquema(info.esquema), /estilo|nome/, ["texto", "enum"], /nov/)?.nome ?? "estilo";
  const nomes = (estilos ?? []).map((e) => e.nome);

  return (
    <div class="og-aba">
      <div class="og-barra">
        <span class="og-nota">{estilos ? plural(estilos.length, "estilo de texto", "estilos de texto") : ""}</span>
        <button class="botao discreto" disabled={!padronizar || !p.selecao?.length} onClick={() => setPadronizando(!padronizando)}
          title={!padronizar ? "Ainda não existe no núcleo" : p.selecao?.length ? "Um mesmo estilo, altura e/ou camada para os textos selecionados" : "Primeiro selecione os textos: marque uma área na planta e use o menu dela"}>Padronizar textos</button>
      </div>
      {padronizar && !p.selecao?.length && (
        <p class="og-nota">Para padronizar textos, marque uma área na planta (a seleção do menu dela vale aqui). Só os textos da seleção mudam.</p>
      )}
      {padronizando && padronizar && !!p.selecao?.length && (
        <FormFerramenta info={padronizar} rotulo="Padronizar" semPrevia={p.semPrevia} cancelar={() => setPadronizando(false)}
          fixos={{ handles: p.selecao }}
          opcoesPara={(a) => (a.nome === "estilo" ? nomes : /camada/.test(a.nome) ? p.nomesCamadas : null)}
          titulos={{ camada: "Mover para a camada" }}
          nota={`Vale para os textos entre os ${p.selecao.length} objetos selecionados. Deixe em branco o que não quer mudar; a camada é o DESTINO dos textos.`}
          enviar={async (a) => { await p.executar(padronizar.nome, a); setPadronizando(false); }} />
      )}
      {!listar && <Indisponivel nome="listar_estilos" />}
      {erro && <div class="bc-erro">{erro}</div>}
      {listar && !estilos && !erro && <p class="og-nota">Carregando…</p>}
      <ul class="og-lista">
        {(estilos ?? []).map((e) => {
          const ab = aberto === e.nome;
          return (
            <li key={e.nome} class={`og-item${ab ? " aberto" : ""}`}>
              <div class="og-linha">
                <button class="og-principal" onClick={() => setAberto(ab ? null : e.nome)} aria-expanded={ab}>
                  <Icone.estilo />
                  <span class="og-nome">{e.nome}</span>
                  <span class="og-meta">{e.fonte ?? "?"} · {e.altura ? `alt. ${e.altura.toLocaleString("pt-BR")}` : "alt. variável"}</span>
                  {e.quantidade !== undefined && <span class={`og-qtd${e.quantidade ? "" : " zero"}`}>{e.quantidade.toLocaleString("pt-BR")}</span>}
                </button>
              </div>
              {ab && (alterar ? (
                <div class="og-detalhe">
                  <FormFerramenta key={e.nome} info={alterar} rotulo="Salvar" semPrevia={p.semPrevia} cancelar={() => setAberto(null)}
                    fixos={{ [argEstilo(alterar)]: e.nome }}
                    iniciais={{ ...(e.fonte ? { fonte: e.fonte } : {}), ...(e.altura !== undefined ? { altura: String(e.altura) } : {}), ...(e.fator_largura !== undefined ? { fator_largura: String(e.fator_largura) } : {}) }}
                    nota="Altura 0 = cada texto usa a própria altura."
                    enviar={async (a) => { await p.executar(alterar.nome, a); setAberto(null); }} />
                </div>
              ) : <div class="og-detalhe"><Indisponivel nome="alterar_estilo_texto" /></div>)}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// ------------------------------------------------------------------ contar

type Escopo = "tudo" | "selecao" | "marcacao";
type Agrupar = "bloco" | "bloco_atributo" | "camada" | "tipo" | "cor";
const AGRUPAR: { id: Agrupar; rotulo: string }[] = [
  { id: "bloco", rotulo: "Bloco" },
  { id: "bloco_atributo", rotulo: "Bloco + atributo" },
  { id: "camada", rotulo: "Camada" },
  { id: "tipo", rotulo: "Tipo" },
  { id: "cor", rotulo: "Cor" },
];
/** valor do enum do núcleo para cada agrupamento (bloco_atributo pode se chamar só "atributo") */
function valorAgrupar(opcoes: string[] | undefined, id: Agrupar): string | null {
  if (!opcoes?.length) return id === "cor" ? null : id;
  if (opcoes.includes(id)) return id;
  if (id === "bloco_atributo") return opcoes.find((o) => /atrib|tag/.test(o)) ?? null;
  return opcoes.find((o) => o.includes(id)) ?? null;
}
const MARCAVEIS = ["retangulo", "circulo", "elipse", "livre", "nuvem"];
const NOME_MARC: Record<string, string> = { retangulo: "retângulo", circulo: "círculo", elipse: "elipse", livre: "caneta livre", nuvem: "nuvem" };

function AbaContar(p: PropsAba) {
  const contar = achar(p.registro, NOMES.contar);
  const semelhantes = achar(p.registro, NOMES.semelhantes);
  const marcs = p.marcacoes.filter((m) => MARCAVEIS.includes(m.tipo));
  const [escopo, setEscopo] = useState<Escopo>(p.selecao?.length ? "selecao" : "tudo");
  const [marcId, setMarcId] = useState<string>(marcs[marcs.length - 1]?.id ?? "");
  const [agrupar, setAgrupar] = useState<Agrupar>("bloco");
  const tags = useMemo(() => [...new Set(p.blocos.flatMap((b) => b.atributos))].sort(), [p.blocos]);
  const [tag, setTag] = useState<string>(() => tags.find((t) => /CIRC/i.test(t)) ?? tags[0] ?? "");
  const [res, setRes] = useState<{ grupos: { chave: string; quantidade: number }[]; total: number; titulo: string; outros?: { grupos: number; qtd: number }; nota?: string } | null>(null);
  const argsContar = useMemo(() => (contar ? lerEsquema(contar.esquema) : []), [contar]);
  const aAgr = argPor(argsContar, /agrup|^por$|chave/, ["enum", "texto"]);
  const agrupamentos = AGRUPAR.filter((a) => valorAgrupar(aAgr?.opcoes, a.id) !== null);
  const [erro, setErro] = useState<string | null>(null);
  const [contando, setContando] = useState(false);
  useEffect(() => { if (escopo === "selecao" && !p.selecao?.length) setEscopo("tudo"); }, [p.selecao]);
  useEffect(() => { if (!tag && tags.length) setTag(tags[0]); }, [tags]);

  // escopo: handles (se o núcleo aceitar), senão a marcação ("M1" + a marcação no corpo)
  const escopoArgs = (info: FerramentaInfo): { args: Record<string, any>; marcacoes?: Marcacao[]; selecoes?: Record<string, string[]> } => {
    const args = lerEsquema(info.esquema);
    const porMarcacao = (m: Marcacao) => ({ args: { [argPor(args, /marca/)?.nome ?? "marcacao"]: "M1" }, marcacoes: [m] });
    if (escopo === "selecao" && p.selecao?.length) {
      const aH = argPor(args, /^handles$|alvos/, ["handles"]);
      if (aH) return { args: { [aH.nome]: p.selecao } };
      // núcleo: seleção nomeada no corpo (selecoes) + argumento selecao = "S1"
      if (args.some((a) => a.nome === "selecao")) return { args: { selecao: "S1" }, selecoes: { S1: p.selecao } };
      if (p.marcacaoSelecao) return porMarcacao(p.marcacaoSelecao);
      throw new Error("Este contador do núcleo não aceita uma seleção; use a marcação.");
    }
    if (escopo === "marcacao") {
      const m = marcs.find((x) => x.id === marcId);
      if (!m) throw new Error("Escolha a marcação.");
      return porMarcacao(m);
    }
    return { args: {} };
  };

  const rodar = async (info: FerramentaInfo, extras: Record<string, any>, titulo: string) => {
    setContando(true);
    setErro(null);
    try {
      const e = escopoArgs(info);
      const r = await api.ferramenta(p.projetoId, info.nome, { argumentos: { ...e.args, ...extras }, versao: p.versao, marcacoes: e.marcacoes, selecoes: e.selecoes, aplicar: false,
        ...(p.camadasOcultas?.length ? { camadas_ocultas: p.camadasOcultas } : {}) });
      const grupos = gruposDe(r.resultado);
      const outros = r.resultado?.outros && typeof r.resultado.outros === "object" ? r.resultado.outros : undefined;
      const total = Number(r.resultado?.total ?? grupos.reduce((s, g) => s + g.quantidade, 0) + (outros?.qtd ?? 0));
      setRes({ grupos, total, titulo, outros, nota: r.resultado?.nota });
    } catch (err) {
      setErro(msgErro(err));
      setRes(null);
    } finally {
      setContando(false);
    }
  };

  const contarAgora = () => {
    if (!contar) return;
    const args = argsContar;
    const extras: Record<string, any> = { [aAgr?.nome ?? "agrupar_por"]: valorAgrupar(aAgr?.opcoes, agrupar) ?? agrupar };
    if (agrupar === "bloco_atributo") extras[argPor(args, /atrib|tag/, ["texto", "enum"], /agrup|^por$/)?.nome ?? "atributo"] = tag;
    const lim = argPor(args, /limite/, ["inteiro"]);
    if (lim) extras[lim.nome] = Math.min(lim.max ?? 300, 300);
    const onde = escopo === "tudo" ? "desenho todo" : escopo === "selecao" ? `seleção (${p.selecao?.length})` : "marcação";
    void rodar(contar, extras, `${AGRUPAR.find((a) => a.id === agrupar)!.rotulo}${agrupar === "bloco_atributo" ? ` ${tag}` : ""}, ${onde}`);
  };

  const csv = () => {
    if (!res) return;
    const esc = (s: string) => (/[;"\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
    const linhas = ["item;quantidade", ...res.grupos.map((g) => `${esc(g.chave)};${g.quantidade}`),
      ...(res.outros ? [`outros (${res.outros.grupos} grupos);${res.outros.qtd}`] : []), `total;${res.total}`];
    copiarTexto(linhas.join("\n")).then(() => setCopiado(true), (e) => setErro(`Não consegui copiar: ${msgErro(e)}`));
  };
  const [copiado, setCopiado] = useState(false);
  useEffect(() => { if (copiado) { const t = setTimeout(() => setCopiado(false), 1800); return () => clearTimeout(t); } }, [copiado]);
  useEffect(() => { setRes(null); }, [escopo, agrupar, tag, marcId]);

  if (!contar) return <div class="og-aba"><Indisponivel nome="contar" /></div>;
  return (
    <div class="og-aba">
      <fieldset class="og-grupo">
        <legend>Onde</legend>
        <div class="og-segmentos">
          <button class={escopo === "tudo" ? "ativo" : ""} onClick={() => setEscopo("tudo")}>Desenho todo</button>
          <button class={escopo === "selecao" ? "ativo" : ""} disabled={!p.selecao?.length} onClick={() => setEscopo("selecao")}
            title={p.selecao?.length ? "" : "Marque uma área e toque Selecionar, ou use uma marcação"}>Seleção{p.selecao?.length ? ` (${p.selecao.length})` : ""}</button>
          <button class={escopo === "marcacao" ? "ativo" : ""} disabled={!marcs.length} onClick={() => setEscopo("marcacao")}
            title={marcs.length ? "" : "Desenhe um retângulo, círculo ou nuvem na planta"}>Marcação</button>
        </div>
        {escopo === "marcacao" && marcs.length > 1 && (
          <select class="og-select" value={marcId} onChange={(e) => setMarcId((e.target as HTMLSelectElement).value)}>
            {marcs.map((m, i) => <option key={m.id} value={m.id}>{`Marcação ${i + 1} (${NOME_MARC[m.tipo] ?? m.tipo})`}</option>)}
          </select>
        )}
      </fieldset>
      <fieldset class="og-grupo">
        <legend>Agrupar por</legend>
        <div class="og-segmentos">
          {agrupamentos.map((a) => <button key={a.id} class={agrupar === a.id ? "ativo" : ""} onClick={() => setAgrupar(a.id)}>{a.rotulo}</button>)}
        </div>
        {agrupar === "bloco_atributo" && (
          tags.length
            ? <label class="og-rotulo">Atributo (TAG)
                <select class="og-select" value={tag} onChange={(e) => setTag((e.target as HTMLSelectElement).value)}>{tags.map((t) => <option key={t} value={t}>{t}</option>)}</select>
              </label>
            : <p class="og-nota">Nenhum bloco deste desenho tem atributos.</p>
        )}
      </fieldset>
      <div class="og-form-acoes">
        <button class={`botao aceitar${contando ? " girando" : ""}`} disabled={contando || (agrupar === "bloco_atributo" && !tag)} onClick={contarAgora}>Contar</button>
        {semelhantes && (
          <button class="botao" disabled={contando} title="Acha peças desenhadas iguais (mesma forma), mesmo sem serem blocos"
            onClick={() => {
              const aModelo = argPor(lerEsquema(semelhantes.esquema), /modelo|handle|referencia/, ["handle", "texto"]);
              const um = p.selecao?.length === 1 && escopo !== "selecao";
              void rodar(semelhantes, um ? { [aModelo?.nome ?? "modelo"]: p.selecao![0] } : {}, um ? "Iguais ao objeto selecionado" : "Formas repetidas");
            }}>
            {p.selecao?.length === 1 && escopo !== "selecao" ? "Iguais ao selecionado" : "Formas repetidas"}
          </button>
        )}
      </div>
      {erro && <div class="bc-erro">{erro}</div>}
      {res && (
        <div class="og-resultado">
          <div class="og-res-topo">
            <span>{res.grupos.length || !res.nota ? <><b>{res.total.toLocaleString("pt-BR")}</b> no total · </> : null}{res.titulo}</span>
            <button class="botao discreto" onClick={csv} disabled={!res.grupos.length}><Icone.copiar /> {copiado ? "Copiado" : "Copiar CSV"}</button>
          </div>
          {res.grupos.length ? (
            <table class="og-tabela">
              <thead><tr><th>Item</th><th>Qtd.</th></tr></thead>
              <tbody>{res.grupos.map((g) => <tr key={g.chave}><td>{g.chave}</td><td>{g.quantidade.toLocaleString("pt-BR")}</td></tr>)}</tbody>
            </table>
          ) : <p class="og-nota">{res.nota ?? "Nada encontrado."}</p>}
          {res.outros && <p class="og-nota">e mais {plural(res.outros.grupos, "grupo", "grupos")} ({res.outros.qtd.toLocaleString("pt-BR")} itens)</p>}
        </div>
      )}
    </div>
  );
}
