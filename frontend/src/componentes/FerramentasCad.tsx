// Paleta de ferramentas de edição (Desenhar / Modificar / Anotar / Medir) e a barra do comando ativo.
import { useEffect, useRef, useState } from "preact/hooks";
import { type ArgEsquema, type ComandoResolvido, type GrupoCmd, GRUPOS } from "../planta/comandos";
import { type SessaoComando, fmtMedida } from "../telas/SessaoComando";
import { Icone } from "./Icones";

const ic = (nome: string) => (Icone as Record<string, () => any>)[nome] ?? Icone.ferramenta;

interface PropsPaleta {
  comandos: ComandoResolvido[];
  ativo: string | null;
  escolher: (c: ComandoResolvido) => void;
  camadas: string[];
  camadaAtual: string | null;
  setCamada: (c: string) => void;
  orto: boolean;
  setOrto: (v: boolean) => void;
  snap: boolean;
  setSnap: (v: boolean) => void;
  fechar: () => void;
  docada: boolean;
  carregando: boolean;
  /** o núcleo não respondeu GET /ferramentas */
  semRegistro?: boolean;
}

export function PaletaCad(p: PropsPaleta) {
  const [grupo, setGrupo] = useState<GrupoCmd>(() => (localStorage.getItem("cad-ia:grupo-cad") as GrupoCmd) || "desenhar");
  useEffect(() => { localStorage.setItem("cad-ia:grupo-cad", grupo); }, [grupo]);
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === "Escape") p.fechar(); };
    addEventListener("keydown", f);
    return () => removeEventListener("keydown", f);
  }, [p.fechar]);
  const grupos = GRUPOS.filter((g) => p.comandos.some((c) => c.def.grupo === g.id));
  const lista = p.comandos.filter((c) => c.def.grupo === grupo);
  return (
    <div class={`paleta-cad${p.docada ? " docada" : ""}`} role="dialog" aria-label="Ferramentas de edição" onPointerDown={(e) => e.stopPropagation()}>
      <div class="pc-topo">
        <div class="pc-grupos" role="tablist">
          {grupos.map((g) => (
            <button key={g.id} role="tab" aria-selected={grupo === g.id} class={grupo === g.id ? "ativo" : ""} onClick={() => setGrupo(g.id)}>{g.rotulo}</button>
          ))}
        </div>
        <button class="botao-icone pc-x" onClick={p.fechar} aria-label="Fechar ferramentas" title="Fechar"><Icone.fechar /></button>
      </div>
      <div class="pc-lista">
        {lista.map((c) => {
          const I = ic(c.def.icone);
          return (
            <button key={c.def.id} class={`pc-ferr${p.ativo === c.def.id ? " ativo" : ""}`} disabled={!c.disponivel}
              title={c.disponivel ? (c.info?.descricao ?? c.def.rotulo) : "Ainda não disponível no núcleo"} onClick={() => p.escolher(c)}>
              <I />
              <span>{c.def.rotulo}</span>
              {!c.disponivel && <small>em breve</small>}
            </button>
          );
        })}
        {p.carregando && !lista.length && <p class="pc-vazio">Carregando ferramentas…</p>}
        {p.semRegistro && <p class="pc-vazio">O servidor ainda não oferece as ferramentas de edição; por enquanto só o Medir funciona.</p>}
      </div>
      <div class="pc-rodape">
        <label class="pc-camada">
          <span>Camada</span>
          <select value={p.camadaAtual ?? ""} onChange={(e) => p.setCamada((e.target as HTMLSelectElement).value)}>
            {!p.camadaAtual && <option value="">(escolha)</option>}
            {p.camadas.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <button class={`pc-alterna${p.snap ? " ligado" : ""}`} aria-pressed={p.snap} onClick={() => p.setSnap(!p.snap)} title="Encaixar em extremidades, meios, centros, interseções"><Icone.snap /> Snap</button>
        <button class={`pc-alterna${p.orto ? " ligado" : ""}`} aria-pressed={p.orto} onClick={() => p.setOrto(!p.orto)} title="Só horizontal e vertical (F8)"><Icone.orto /> Orto</button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ barra do comando ativo

interface PropsBarra {
  s: SessaoComando;
  tick: number;
  camadas: string[];
  blocos: string[];
  camadaAtual: string | null;
  semPrevia: boolean;
  unidades?: string | null;
  cancelar: () => void;
  docada: boolean;
}

export function BarraComando({ s, camadas, blocos, camadaAtual, semPrevia, unidades, cancelar, docada }: PropsBarra) {
  const [mais, setMais] = useState(false);
  const primeiro = useRef<HTMLElement | null>(null);
  const c = s.c;
  const I = ic(c.def.icone);
  // texto do comando Texto: foca o campo logo de cara
  useEffect(() => { if (c.campos[0]?.tipo === "texto") setTimeout(() => primeiro.current?.focus(), 50); }, [c.def.id]);
  const med = s.medida();
  const passo = s.passo;
  const usaCamada = c.def.usaCamada && c.args.some((a) => a.nome === "camada");
  const campo = (a: ArgEsquema, i: number) => (
    <Campo key={a.nome} a={a} valor={s.valores[a.nome]} mudar={(v) => s.definirValor(a.nome, v)} camadas={camadas} blocos={blocos}
      unidades={unidades} refPrimeiro={i === 0 ? primeiro : undefined} />
  );
  return (
    <div class={`barra-comando${docada ? " docada" : ""}`} role="dialog" aria-label={`Ferramenta ${c.def.rotulo}`} onPointerDown={(e) => e.stopPropagation()}>
      <div class="bc-cabeca">
        <span class="bc-icone"><I /></span>
        <div class="bc-texto">
          <strong>{c.def.rotulo}{usaCamada && camadaAtual ? <small> · camada {camadaAtual}</small> : null}</strong>
          <span class="bc-dica" aria-live="polite">{s.dica()}</span>
        </div>
      </div>
      {s.erro && <div class="bc-erro">{s.erro}</div>}
      {med && (
        <div class="bc-medida" aria-live="polite">
          <span><b>{fmtMedida(med.total)}</b> {unidades ?? ""} total</span>
          {s.varios.length >= 1 && <span>trecho {fmtMedida(med.trecho)} · {fmtMedida(med.ang, 1)}° · dx {fmtMedida(med.dx)} · dy {fmtMedida(med.dy)}</span>}
          {med.area > 0 && <span>área {fmtMedida(med.area)} {unidades ? `${unidades}²` : ""} · perímetro {fmtMedida(med.perimetro)}</span>}
        </div>
      )}
      {(c.campos.length > 0 || c.virtuais.length > 0) && (
        <div class="bc-campos">
          {c.virtuais.map((v, i) => (
            <label key={v.chave} class="bc-campo">
              <span>{v.rotulo}{v.unidade ? ` (${v.unidade})` : ""}</span>
              <input inputMode="decimal" value={String(s.valores[v.chave] ?? "")} ref={i === 0 && !c.campos.length ? (primeiro as any) : undefined}
                onInput={(e) => s.definirValor(v.chave, (e.target as HTMLInputElement).value)} />
            </label>
          ))}
          {c.campos.map(campo)}
        </div>
      )}
      {mais && c.maisOpcoes.length > 0 && <div class="bc-campos bc-mais">{c.maisOpcoes.map((a, i) => campo(a, i + 99))}</div>}
      <div class="bc-acoes">
        {s.selecionando && (
          <button class="botao aceitar" disabled={!s.handles.length} onClick={() => void s.concluir()}>Pronto</button>
        )}
        {passo?.tipo === "varios" && !s.encerrado && (
          <button class="botao aceitar" disabled={s.varios.length < 2} onClick={() => void s.concluir()}>Concluir</button>
        )}
        {!c.def.local && !s.selecionando && passo?.tipo !== "varios" && (
          <button class={`botao aceitar grande${s.enviando ? " girando" : ""}`} disabled={!s.podeEnviar()} onClick={() => void s.enviar()}>
            {s.enviando ? "Enviando…" : semPrevia ? "Aplicar" : "Ver prévia"}
          </button>
        )}
        {c.def.local && s.encerrado && <button class="botao" onClick={() => s.recomecar()}>Medir de novo</button>}
        {(s.varios.length > 0 || s.etapa > 0 || Object.keys(s.pontos).length > 0) && !s.enviando && (
          <button class="botao" onClick={() => s.voltar()} title="Desfaz o último ponto (Backspace)">Voltar</button>
        )}
        {c.maisOpcoes.length > 0 && (
          <button class="botao fantasma" aria-expanded={mais} onClick={() => setMais(!mais)}>{mais ? "Menos opções" : "Mais opções"}</button>
        )}
        <button class="botao bc-cancelar" onClick={cancelar} title="Esc">Cancelar</button>
      </div>
    </div>
  );
}

/** Campo de formulário gerado do JSON Schema de um argumento (número, texto, booleano, lista).
 *  `opcoes` força uma lista de escolha (camadas para "destino", blocos para "novo_bloco"…). */
export function Campo({ a, valor, mudar, camadas = [], blocos = [], unidades, refPrimeiro, opcoes: forcadas }: {
  a: ArgEsquema; valor: string | boolean | undefined; mudar: (v: string | boolean) => void;
  camadas?: string[]; blocos?: string[]; unidades?: string | null; refPrimeiro?: { current: HTMLElement | null };
  opcoes?: string[] | null;
}) {
  const titulo = a.descricao ? `${a.titulo}: ${a.descricao}` : a.titulo;
  if (a.tipo === "bool") {
    return (
      <label class="bc-campo bc-bool" title={titulo}>
        <input type="checkbox" checked={!!valor} onChange={(e) => mudar((e.target as HTMLInputElement).checked)} />
        <span>{a.titulo}</span>
      </label>
    );
  }
  const opcoes = forcadas ?? (a.tipo === "enum" ? a.opcoes ?? [] : a.nome === "camada" ? camadas : a.nome === "bloco" ? blocos : null);
  if (opcoes) {
    return (
      <label class="bc-campo bc-lista" title={titulo}>
        <span>{a.titulo}{a.obrigatorio ? " *" : ""}</span>
        <select value={String(valor ?? "")} ref={refPrimeiro as any} onChange={(e) => mudar((e.target as HTMLSelectElement).value)}>
          <option value="">{a.obrigatorio ? "(escolha)" : "(padrão)"}</option>
          {opcoes.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      </label>
    );
  }
  const numerico = a.tipo === "numero" || a.tipo === "inteiro";
  const sufixo = /angulo|rotacao/.test(a.nome) ? "°" : numerico && /^(dx|dy|raio|distancia|altura|largura|dx_|dy_)/.test(a.nome) && unidades ? unidades : "";
  return (
    <label class={`bc-campo${a.tipo === "texto" ? " bc-largo" : ""}`} title={titulo}>
      <span>{a.titulo}{sufixo ? ` (${sufixo})` : ""}{a.obrigatorio ? " *" : ""}</span>
      <input inputMode={numerico ? "decimal" : "text"} value={String(valor ?? "")} ref={refPrimeiro as any}
        placeholder={a.padrao !== undefined && a.padrao !== null ? String(a.padrao) : ""}
        onInput={(e) => mudar((e.target as HTMLInputElement).value)} />
    </label>
  );
}
