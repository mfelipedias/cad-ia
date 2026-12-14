// Tela de projetos: lista + envio de DWG/DXF com progresso e avisos de importação.
import { useEffect, useRef, useState } from "preact/hooks";
import { api, enviarProjeto } from "../api";
import { irPara, type Tema } from "../App";
import { Icone } from "../componentes/Icones";
import type { Projeto } from "../tipos";
import { avisar, dataCurta, msgErro } from "../util";

type Envio =
  | { fase: "parado" }
  | { fase: "enviando"; arquivo: string; fracao: number; cancelar: () => void }
  | { fase: "convertendo"; arquivo: string }
  | { fase: "pronto"; projeto: Projeto }
  | { fase: "erro"; arquivo: string; mensagem: string };

const EXT_OK = /\.(dwg|dxf)$/i;

export function Projetos({ tema, alternarTema }: { tema: Tema; alternarTema: () => void }) {
  const [lista, setLista] = useState<Projeto[] | null>(null);
  const [erroLista, setErroLista] = useState<string | null>(null);
  const [envio, setEnvio] = useState<Envio>({ fase: "parado" });
  const [arrastando, setArrastando] = useState(false);
  const entrada = useRef<HTMLInputElement>(null);

  const carregar = () => {
    api.projetos().then((l) => { setLista(l); setErroLista(null); }).catch((e) => setErroLista(msgErro(e)));
  };
  useEffect(carregar, []);

  const enviar = (f: File) => {
    if (!EXT_OK.test(f.name)) {
      setEnvio({ fase: "erro", arquivo: f.name, mensagem: "Esse arquivo não é DWG nem DXF." });
      return;
    }
    const { promessa, cancelar } = enviarProjeto(f, undefined, (fracao) => {
      setEnvio(fracao >= 1 ? { fase: "convertendo", arquivo: f.name } : { fase: "enviando", arquivo: f.name, fracao, cancelar });
    });
    setEnvio({ fase: "enviando", arquivo: f.name, fracao: 0, cancelar });
    promessa
      .then((p) => {
        carregar();
        if (p.avisos_importacao?.length) setEnvio({ fase: "pronto", projeto: p });
        else { setEnvio({ fase: "parado" }); irPara(`/p/${p.id}`); }
      })
      .catch((e) => setEnvio({ fase: "erro", arquivo: f.name, mensagem: msgErro(e) }));
  };

  const soltar = (e: DragEvent) => {
    e.preventDefault();
    setArrastando(false);
    const f = e.dataTransfer?.files?.[0];
    if (f) enviar(f);
  };

  const apagar = async (p: Projeto) => {
    if (!confirm(`Apagar o projeto "${p.nome}" com todas as revisões? O arquivo original enviado também some.`)) return;
    try { await api.apagarProjeto(p.id); avisar("Projeto apagado."); carregar(); } catch (e) { avisar(msgErro(e), "erro"); }
  };

  const ocupado = envio.fase === "enviando" || envio.fase === "convertendo";

  return (
    <div class="tela-projetos">
      <header class="cabecalho-projetos">
        <div class="marca">
          <span class="marca-simbolo" aria-hidden="true" />
          CAD-IA
        </div>
        <button class="botao-icone" onClick={alternarTema} title={tema === "escuro" ? "Tema claro" : "Tema escuro"}>
          {tema === "escuro" ? <Icone.sol /> : <Icone.lua />}
        </button>
      </header>

      <main class="projetos-corpo">
        <section
          class={`prancha-envio${arrastando ? " arrastando" : ""}${ocupado ? " ocupada" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setArrastando(true); }}
          onDragLeave={() => setArrastando(false)}
          onDrop={soltar}
        >
          <span class="cantos" aria-hidden="true"><i /><i /><i /><i /></span>
          {envio.fase === "parado" && (
            <>
              <h1>Solte aqui a planta do cliente</h1>
              <p>DWG ou DXF. O arquivo original fica guardado como veio; cada alteração aceita vira uma revisão nova.</p>
              <button class="botao primario" onClick={() => entrada.current?.click()}>
                <Icone.arquivo /> Escolher arquivo
              </button>
            </>
          )}
          {envio.fase === "enviando" && (
            <div class="envio-andamento">
              <strong>{envio.arquivo}</strong>
              <div class="barra"><div style={{ width: `${Math.round(envio.fracao * 100)}%` }} /></div>
              <span>Enviando… {Math.round(envio.fracao * 100)}%</span>
              <button class="botao discreto" onClick={envio.cancelar}>Cancelar envio</button>
            </div>
          )}
          {envio.fase === "convertendo" && (
            <div class="envio-andamento">
              <strong>{envio.arquivo}</strong>
              <div class="barra indeterminada"><div /></div>
              <span>Convertendo e conferindo a fidelidade do desenho…</span>
            </div>
          )}
          {envio.fase === "pronto" && (
            <div class="envio-resultado">
              <h2>{envio.projeto.nome} foi importado</h2>
              <p>A importação deixou {envio.projeto.avisos_importacao.length === 1 ? "um aviso" : `${envio.projeto.avisos_importacao.length} avisos`}. Confira antes de editar:</p>
              <ul class="lista-avisos">
                {envio.projeto.avisos_importacao.map((a) => <li>{a}</li>)}
              </ul>
              <div class="acoes">
                <button class="botao primario" onClick={() => irPara(`/p/${(envio as { projeto: Projeto }).projeto.id}`)}>Abrir planta</button>
                <button class="botao" onClick={() => setEnvio({ fase: "parado" })}>Enviar outra</button>
              </div>
            </div>
          )}
          {envio.fase === "erro" && (
            <div class="envio-resultado erro">
              <h2>Não deu para importar {envio.arquivo}</h2>
              <p>{envio.mensagem}</p>
              <div class="acoes">
                <button class="botao primario" onClick={() => entrada.current?.click()}>Escolher outro arquivo</button>
                <button class="botao" onClick={() => setEnvio({ fase: "parado" })}>Voltar</button>
              </div>
            </div>
          )}
          <input ref={entrada} type="file" accept=".dwg,.dxf,application/acad,image/vnd.dwg,application/dxf" hidden
            onChange={(e) => { const f = (e.target as HTMLInputElement).files?.[0]; if (f) enviar(f); (e.target as HTMLInputElement).value = ""; }} />
        </section>

        <section class="lista-projetos" aria-label="Projetos">
          <h2 class="titulo-secao">Projetos</h2>
          {erroLista && (
            <div class="vazio">
              <p>{erroLista}</p>
              <button class="botao" onClick={carregar}>Tentar de novo</button>
            </div>
          )}
          {!erroLista && lista === null && <div class="vazio"><p>Carregando projetos…</p></div>}
          {lista?.length === 0 && <div class="vazio"><p>Nenhum projeto ainda. Envie a primeira planta acima.</p></div>}
          {!!lista?.length && (
            <ul class="tabela-projetos">
              {lista.map((p) => (
                <li key={p.id}>
                  <a href={`#/p/${p.id}`} class="linha-projeto">
                    <span class="nome">{p.nome}</span>
                    <span class="origem">{p.arquivo_original}</span>
                    <span class="data">{dataCurta(p.criado_em)}</span>
                    <span class="rev" title={`Revisão atual: ${p.versao_atual}`}>rev {p.versao_atual}</span>
                  </a>
                  <button class="botao-icone apagar" title={`Apagar ${p.nome}`} onClick={() => apagar(p)}><Icone.lixeira /></button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </main>
    </div>
  );
}
