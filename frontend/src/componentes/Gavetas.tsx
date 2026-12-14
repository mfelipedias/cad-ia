// Gavetas de versões (revisões) e de camadas (só visualização).
import type { ComponentChildren } from "preact";
import { useEffect } from "preact/hooks";
import { api } from "../api";
import type { Camada, Versao } from "../tipos";
import { dataCurta } from "../util";
import { Icone } from "./Icones";

export function Gaveta({ titulo, fechar, children }: { titulo: string; fechar: () => void; children: ComponentChildren }) {
  useEffect(() => {
    const f = (e: KeyboardEvent) => { if (e.key === "Escape") fechar(); };
    addEventListener("keydown", f);
    return () => removeEventListener("keydown", f);
  }, [fechar]);
  return (
    <>
      <div class="gaveta-fundo" onClick={fechar} />
      <section class="gaveta" role="dialog" aria-label={titulo}>
        <header class="gaveta-cabeca">
          <h2>{titulo}</h2>
          <button class="botao-icone" onClick={fechar} aria-label="Fechar"><Icone.fechar /></button>
        </header>
        <div class="gaveta-corpo">{children}</div>
      </section>
    </>
  );
}

export function GavetaVersoes({ projetoId, versoes, atual, restaurar, fechar }: {
  projetoId: string; versoes: Versao[] | null; atual: number; restaurar: (n: number) => void; fechar: () => void;
}) {
  const ordenadas = [...(versoes ?? [])].sort((a, b) => b.numero - a.numero);
  return (
    <Gaveta titulo="Revisões" fechar={fechar}>
      <p class="gaveta-nota">Restaurar cria uma revisão nova igual à escolhida. Nada é apagado.</p>
      {versoes === null && <p class="gaveta-nota">Carregando…</p>}
      <ol class="lista-versoes">
        {ordenadas.map((v) => (
          <li key={v.numero} class={v.numero === atual ? "atual" : ""}>
            <span class="v-num">rev {v.numero}</span>
            <span class="v-desc">{v.descricao || "Sem descrição"}</span>
            <span class="v-data">{dataCurta(v.criada_em)}{v.numero === atual ? ", atual" : ""}</span>
            <span class="v-acoes">
              <a class="botao discreto" href={api.urlExportar(projetoId, "dxf", v.numero)} download>DXF</a>
              {v.numero !== atual && <button class="botao" onClick={() => restaurar(v.numero)}>Restaurar</button>}
            </span>
          </li>
        ))}
      </ol>
    </Gaveta>
  );
}

export interface CamadaVisivel {
  nome: string;
  cor: number;
  visivel: boolean;
  quantidade?: number;
}

export function GavetaCamadas({ camadas, alternar, todas, fechar }: {
  camadas: CamadaVisivel[]; alternar: (nome: string) => void; todas: (sim: boolean) => void; fechar: () => void;
}) {
  return (
    <Gaveta titulo="Camadas" fechar={fechar}>
      <p class="gaveta-nota">Só muda o que você vê; o arquivo continua com todas as camadas. As ocultas ficam fora das seleções, das ações e dos pedidos à IA.</p>
      <div class="camadas-acoes">
        <button class="botao discreto" onClick={() => todas(true)}>Mostrar todas</button>
        <button class="botao discreto" onClick={() => todas(false)}>Ocultar todas</button>
      </div>
      <ul class="lista-camadas">
        {camadas.map((c) => (
          <li key={c.nome}>
            <button class={`camada${c.visivel ? "" : " oculta"}`} onClick={() => alternar(c.nome)} aria-pressed={c.visivel}>
              <span class="amostra-cor" style={{ background: `#${c.cor.toString(16).padStart(6, "0")}` }} />
              <span class="c-nome">{c.nome}</span>
              {c.quantidade !== undefined && <span class="c-qtd">{c.quantidade}</span>}
              {c.visivel ? <Icone.olho /> : <Icone.olhoFechado />}
            </button>
          </li>
        ))}
      </ul>
    </Gaveta>
  );
}

export function mesclarCamadas(dxf: { name: string; color: number; visible: boolean }[], api: Camada[]): CamadaVisivel[] {
  const qtd = new Map(api.map((c) => [c.nome, c.quantidade]));
  return dxf.map((l) => ({ nome: l.name, cor: l.color, visivel: l.visible, quantidade: qtd.get(l.name) }))
    .sort((a, b) => a.nome.localeCompare(b.nome, "pt-BR"));
}
