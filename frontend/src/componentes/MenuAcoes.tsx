// Menu de ações diretas sobre uma marcação de área (sem IA): selecionar, apagar, mover, copiar,
// mudar camada ou perguntar à IA. Pensado para dedo e caneta: alvos de 44 px, poucas palavras.
import { useEffect, useRef, useState } from "preact/hooks";
import type { ModoSelecao, ResultadoSelecao } from "../tipos";
import { Icone } from "./Icones";

const NOMES_TIPO: Record<string, [string, string]> = {
  LINE: ["linha", "linhas"],
  LWPOLYLINE: ["polilinha", "polilinhas"],
  POLYLINE: ["polilinha", "polilinhas"],
  INSERT: ["bloco", "blocos"],
  TEXT: ["texto", "textos"],
  MTEXT: ["texto multilinha", "textos multilinha"],
  CIRCLE: ["círculo", "círculos"],
  ARC: ["arco", "arcos"],
  ELLIPSE: ["elipse", "elipses"],
  SPLINE: ["spline", "splines"],
  HATCH: ["hachura", "hachuras"],
  SOLID: ["sólido", "sólidos"],
  DIMENSION: ["cota", "cotas"],
  LEADER: ["chamada", "chamadas"],
  MLEADER: ["chamada", "chamadas"],
  POINT: ["ponto", "pontos"],
};

const fmt = new Intl.NumberFormat("pt-BR");

export function resumoSelecao(r: ResultadoSelecao, maxTipos = 3): string {
  if (!r.total) return "Nada nessa área";
  const tipos = Object.entries(r.por_tipo).sort((a, b) => b[1] - a[1]);
  const partes = tipos.slice(0, maxTipos).map(([t, n]) => {
    const nome = NOMES_TIPO[t] ?? [t.toLowerCase(), t.toLowerCase()];
    return `${fmt.format(n)} ${n === 1 ? nome[0] : nome[1]}`;
  });
  const resto = tipos.length > maxTipos ? ", …" : "";
  return `${fmt.format(r.total)} ${r.total === 1 ? "objeto" : "objetos"}: ${partes.join(", ")}${resto}`;
}

export type EstadoContagem =
  | { estado: "carregando" }
  | { estado: "ok"; r: ResultadoSelecao }
  | { estado: "erro"; msg: string };

export type AcaoMenu = "selecionar" | "apagar" | "mover" | "copiar" | "camada" | "ia";

interface Props {
  modo: ModoSelecao;
  setModo: (m: ModoSelecao) => void;
  contagem: EstadoContagem;
  selecionado: boolean;
  emCurso: AcaoMenu | null;
  camadas: string[];
  semPrevia: boolean;
  setSemPrevia: (v: boolean) => void;
  agir: (a: AcaoMenu, camada?: string) => void;
  removerMarcacao: () => void;
  fechar: () => void;
  estilo: Record<string, string>;
  docado: boolean;
}

export function MenuAcoes(p: Props) {
  const [listaCamadas, setListaCamadas] = useState(false);
  const [filtro, setFiltro] = useState("");
  const busca = useRef<HTMLInputElement>(null);
  const vazio = p.contagem.estado === "ok" && p.contagem.r.total === 0;
  const semAlvo = vazio || p.contagem.estado === "erro";
  const ocupado = !!p.emCurso;

  useEffect(() => { if (listaCamadas) setTimeout(() => busca.current?.focus(), 30); }, [listaCamadas]);
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === "Escape") p.fechar(); };
    addEventListener("keydown", f);
    return () => removeEventListener("keydown", f);
  }, [p.fechar]);

  const botao = (a: AcaoMenu, rotulo: string, Ic: () => any, desativar = semAlvo, classe = "") => (
    <button class={`ma-acao ${classe}${p.emCurso === a ? " girando" : ""}`} disabled={ocupado || desativar}
      onClick={() => (a === "camada" ? setListaCamadas(!listaCamadas) : p.agir(a))} aria-pressed={a === "camada" ? listaCamadas : undefined}>
      <Ic />
      <span>{rotulo}</span>
    </button>
  );

  const camadasFiltradas = p.camadas.filter((c) => c.toLowerCase().includes(filtro.trim().toLowerCase()));

  return (
    <div class={`menu-acoes${p.docado ? " docado" : ""}`} style={p.estilo} role="dialog" aria-label="Ações sobre a marcação"
      onPointerDown={(e) => e.stopPropagation()}>
      <div class="ma-topo">
        <div class="ma-modo" role="radiogroup" aria-label="Modo de seleção">
          <button role="radio" aria-checked={p.modo === "janela"} class={p.modo === "janela" ? "ativo janela" : ""}
            onClick={() => p.setModo("janela")} title="Só o que está inteiro dentro (arraste da esquerda para a direita)">Janela</button>
          <button role="radio" aria-checked={p.modo === "cruzando"} class={p.modo === "cruzando" ? "ativo cruzando" : ""}
            onClick={() => p.setModo("cruzando")} title="Tudo o que a área toca (arraste da direita para a esquerda)">Cruzando</button>
        </div>
        <button class="botao-icone ma-x" onClick={p.removerMarcacao} title="Apagar esta marcação (não mexe no desenho)" aria-label="Apagar marcação"><Icone.borracha /></button>
        <button class="botao-icone ma-x" onClick={p.fechar} title="Fechar" aria-label="Fechar"><Icone.fechar /></button>
      </div>
      <div class={`ma-contagem${p.contagem.estado === "erro" ? " erro" : ""}`} aria-live="polite">
        {p.contagem.estado === "carregando" && <><span class="pulso" aria-hidden="true" /> Contando o que está na área…</>}
        {p.contagem.estado === "ok" && resumoSelecao(p.contagem.r)}
        {p.contagem.estado === "erro" && p.contagem.msg}
      </div>
      <div class="ma-acoes">
        {botao("selecionar", p.selecionado ? "Destacado" : "Selecionar", Icone.selecionar)}
        {botao("apagar", "Apagar", Icone.lixeira, semAlvo, "perigo")}
        {botao("mover", "Mover", Icone.mover)}
        {botao("copiar", "Copiar", Icone.copiar)}
        {botao("camada", "Camada", Icone.camadas)}
        {botao("ia", "Perguntar à IA", Icone.conversa, false, "ia")}
      </div>
      {listaCamadas && (
        <div class="ma-camadas">
          <input ref={busca} value={filtro} placeholder="Procurar camada" onInput={(e) => setFiltro((e.target as HTMLInputElement).value)} aria-label="Procurar camada" />
          <ul>
            {camadasFiltradas.slice(0, 200).map((c) => (
              <li key={c}><button disabled={ocupado} class={p.emCurso === "camada" ? "girando" : ""} onClick={() => p.agir("camada", c)}>{c}</button></li>
            ))}
            {!camadasFiltradas.length && <li class="ma-nada">Nenhuma camada com esse nome.</li>}
          </ul>
        </div>
      )}
      <label class="ma-sem-previa">
        <input type="checkbox" checked={p.semPrevia} onChange={(e) => p.setSemPrevia((e.target as HTMLInputElement).checked)} />
        Aplicar direto, sem prévia
      </label>
    </div>
  );
}
