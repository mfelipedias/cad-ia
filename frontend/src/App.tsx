import { useEffect, useState } from "preact/hooks";
import { Projetos } from "./telas/Projetos";
import { fecharAviso, useAvisos, usePersistente } from "./util";

export type Tema = "claro" | "escuro";
/** Abas do editor: a planta (model space) e as pranchas (paper space), em #/p/<id> e #/p/<id>/pranchas. */
export type AbaEditor = "planta" | "pranchas";

function rotaAtual() {
  const h = location.hash.replace(/^#\/?/, "");
  const m = /^p\/([^/?]+)(?:\/(pranchas))?/.exec(h);
  return m
    ? { tela: "editor" as const, id: decodeURIComponent(m[1]), aba: (m[2] === "pranchas" ? "pranchas" : "planta") as AbaEditor }
    : { tela: "projetos" as const };
}

export function irPara(caminho: string) {
  location.hash = caminho;
}

// O editor traz three.js + dxf-viewer (~1,3 MB): carregado só quando abre uma planta.
type EditorTipo = typeof import("./telas/Editor").Editor;
let EditorCarregado: EditorTipo | null = null;

function EditorPreguicoso(props: { projetoId: string; aba: AbaEditor; tema: Tema; alternarTema: () => void }) {
  const [E, setE] = useState<EditorTipo | null>(() => EditorCarregado);
  const [erro, setErro] = useState<string | null>(null);
  useEffect(() => {
    if (E) return;
    import("./telas/Editor")
      .then((m) => { EditorCarregado = m.Editor; setE(() => m.Editor); })
      .catch(() => setErro("Não foi possível carregar o editor. Verifique a conexão e recarregue a página."));
  }, []);
  if (erro) return <div class="erro-planta"><p>{erro}</p></div>;
  if (!E) return <div class="carga-planta"><span>Abrindo o editor…</span><div class="barra indeterminada"><div /></div></div>;
  return <E {...props} />;
}

export function App() {
  const [rota, setRota] = useState(rotaAtual);
  const preferido: Tema = matchMedia("(prefers-color-scheme: dark)").matches ? "escuro" : "claro";
  const [tema, setTema] = usePersistente<Tema>("cad-ia:tema", preferido);
  const avisos = useAvisos();

  useEffect(() => {
    const f = () => setRota(rotaAtual());
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);

  useEffect(() => {
    document.documentElement.dataset.tema = tema;
    document.querySelectorAll('meta[name="theme-color"]').forEach((m) =>
      m.setAttribute("content", tema === "escuro" ? "#1b2026" : "#f6f7f4"));
  }, [tema]);

  const alternarTema = () => setTema(tema === "escuro" ? "claro" : "escuro");

  return (
    <>
      {rota.tela === "editor"
        ? <EditorPreguicoso key={rota.id} projetoId={rota.id} aba={rota.aba} tema={tema} alternarTema={alternarTema} />
        : <Projetos tema={tema} alternarTema={alternarTema} />}
      <div class="avisos" role="status" aria-live="polite">
        {avisos.map((a) => (
          <div key={a.id} class={`aviso aviso-${a.tipo}${a.acao || a.acoes?.length ? " com-acao" : ""}${a.acoes && a.acoes.length > 1 ? " varias-acoes" : ""}`}>
            <span>{a.texto}</span>
            {[...(a.acao ? [a.acao] : []), ...(a.acoes ?? [])].map((x) => (
              <button key={x.rotulo} onClick={() => { fecharAviso(a.id); x.fn(); }}>{x.rotulo}</button>
            ))}
          </div>
        ))}
      </div>
    </>
  );
}
