// Utilidades pequenas de formatação e estado.
import { useEffect, useState } from "preact/hooks";

const fmtData = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "short", year: "numeric" });
const fmtHora = new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" });

export function dataCurta(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(+d)) return "";
  const hoje = new Date();
  if (d.toDateString() === hoje.toDateString()) return `hoje, ${fmtHora.format(d)}`;
  const ontem = new Date(hoje.getTime() - 86400e3);
  if (d.toDateString() === ontem.toDateString()) return `ontem, ${fmtHora.format(d)}`;
  return fmtData.format(d).replace(".", "");
}

export function hora(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(+d) ? "" : fmtHora.format(d);
}

export function plural(n: number, um: string, varios: string) {
  return `${n} ${n === 1 ? um : varios}`;
}

export function usePersistente<T>(chave: string, inicial: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try {
      const s = localStorage.getItem(chave);
      return s !== null ? (JSON.parse(s) as T) : inicial;
    } catch {
      return inicial;
    }
  });
  const salvar = (nv: T) => {
    setV(nv);
    try { localStorage.setItem(chave, JSON.stringify(nv)); } catch { /* cheio ou privado */ }
  };
  return [v, salvar];
}

export function useMidia(consulta: string): boolean {
  const [ok, setOk] = useState(() => matchMedia(consulta).matches);
  useEffect(() => {
    const m = matchMedia(consulta);
    const f = () => setOk(m.matches);
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, [consulta]);
  return ok;
}

// ---- avisos rápidos (toasts), opcionalmente com botões de ação ("Desfazer", "Exportar mesmo assim")
export type AcaoAviso = { rotulo: string; fn: () => void };
export type Aviso = { id: number; texto: string; tipo: "erro" | "info"; acao?: AcaoAviso; acoes?: AcaoAviso[] };
let ouvinte: ((a: Aviso[]) => void) | null = null;
let avisos: Aviso[] = [];
let seq = 0;
export function fecharAviso(id: number) {
  avisos = avisos.filter((x) => x.id !== id);
  ouvinte?.(avisos);
}
export function avisar(texto: string, tipo: Aviso["tipo"] = "info", opcoes: { acao?: AcaoAviso; acoes?: AcaoAviso[]; ms?: number } = {}) {
  const a: Aviso = { id: ++seq, texto, tipo, acao: opcoes.acao, acoes: opcoes.acoes };
  avisos = [...avisos, a];
  ouvinte?.(avisos);
  setTimeout(() => fecharAviso(a.id), opcoes.ms ?? (tipo === "erro" ? 7000 : 3500));
  return a.id;
}
export function useAvisos() {
  const [v, setV] = useState<Aviso[]>(avisos);
  useEffect(() => { ouvinte = setV; return () => { ouvinte = null; }; }, []);
  return v;
}
export function msgErro(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}
