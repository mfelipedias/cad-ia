// Editor: planta em tela cheia, marcação, conversa com a IA e prévia de propostas.
import { useCallback, useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, ErroApi, ouvirPedido, salvarArquivo } from "../api";
import { type AbaEditor, irPara, type Tema } from "../App";
import { type CamadaVisivel, GavetaCamadas, GavetaVersoes, mesclarCamadas } from "../componentes/Gavetas";
import { BarraComando, PaletaCad } from "../componentes/FerramentasCad";
import { Icone } from "../componentes/Icones";
import { type AcaoMenu, type EstadoContagem, MenuAcoes, resumoSelecao } from "../componentes/MenuAcoes";
import { GavetaMapa } from "../componentes/Mapa";
import { GavetaModelos } from "../componentes/Modelos";
import { GavetaOrganizar, Demora } from "../componentes/Organizar";
import { Contagem, type Msg, Painel } from "../componentes/Painel";
import { COMANDOS, type ComandoResolvido, comandosExtras, resolverComando } from "../planta/comandos";
import { caixaMarcacoes, ehArea } from "../planta/desenho";
import { type Ferramenta, Planta } from "../planta/Planta";
import { AbasEditor, TelaPranchas } from "./Pranchas";
import { SessaoComando } from "./SessaoComando";
import type { AcaoDireta, Camada, PedidoSelecao, DefinicaoBloco, Entidade, FerramentaInfo, ResultadoFerramenta, Marcacao, ModoSelecao, Projeto, Proposta, Provedor, RegistroConversa, UsoPedido, Versao, ZonaMapa } from "../tipos";
import { avisar, fecharAviso, msgErro, plural, useMidia, usePersistente } from "../util";

const FERRAMENTAS: { id: Ferramenta; nome: string; tecla: string; Ic: () => any }[] = [
  { id: "mao", nome: "Mover a planta", tecla: "H", Ic: Icone.mao },
  { id: "retangulo", nome: "Retângulo", tecla: "R", Ic: Icone.retangulo },
  { id: "circulo", nome: "Círculo", tecla: "C", Ic: Icone.circulo },
  { id: "seta", nome: "Seta", tecla: "A", Ic: Icone.seta },
  { id: "livre", nome: "Caneta livre", tecla: "L", Ic: Icone.livre },
  { id: "nuvem", nome: "Nuvem de revisão", tecla: "N", Ic: Icone.nuvem },
  { id: "texto", nome: "Nota de texto", tecla: "T", Ic: Icone.texto },
  { id: "borracha", nome: "Borracha", tecla: "E", Ic: Icone.borracha },
];

const FASES: Record<string, string> = { font: "Preparando fontes", fetch: "Baixando a planta", parse: "Lendo o DXF", prepare: "Montando o desenho" };

/** Marcações de um pedido já enviado: ficam esmaecidas até a proposta dele ser aceita/rejeitada. */
interface GrupoAntigo { pedidoId: string; marcs: Marcacao[]; propostaId?: string | null }

let seqMsg = 0;
const idMsg = () => `m${++seqMsg}`;

/** Converte linhas do conversa.jsonl em mensagens. O contrato não fixa o formato: aceitamos variações. */
function msgsDaConversa(regs: RegistroConversa[]): Msg[] {
  const out: Msg[] = [];
  for (const r of regs) {
    const tipo = String(r.tipo ?? r.papel ?? r.role ?? r.autor ?? "").toLowerCase();
    const texto = String(r.texto ?? r.mensagem ?? r.conteudo ?? r.resposta ?? r.content ?? "");
    const em = r.em ?? r.criado_em ?? r.data ?? r.quando;
    const nm = Array.isArray(r.marcacoes) ? r.marcacoes.length : typeof r.marcacoes === "number" ? r.marcacoes : 0;
    // eventos de status (proposta_aceita, proposta_rejeitada, versao_restaurada…): o cartão da proposta
    // já mostra o estado; transformá-los em cartão repetia a mesma proposta na conversa
    if (tipo.startsWith("proposta_") || tipo.startsWith("versao_")) continue;
    if (tipo === "acao") {
      // ação direta de CAD (sem IA), registrada pelo núcleo
      out.push({ k: "usuario", id: idMsg(), texto, marcacoes: 0, acao: true, em });
      if (r.proposta_id) out.push({ k: "proposta", id: idMsg(), propostaId: r.proposta_id, descricao: r.descricao ?? texto, em });
    } else if (["pedido", "usuario", "user", "humano"].includes(tipo)) {
      const marcs = Array.isArray(r.marcacoes) ? (r.marcacoes as Marcacao[]).filter((m) => m && Array.isArray(m.pontos)) : undefined;
      out.push({ k: "usuario", id: idMsg(), texto, marcacoes: nm, ajuste: !!(r.proposta_ajustada ?? r.proposta_id), em,
        pedidoId: r.pedido_id ?? undefined, marcs: marcs?.length ? marcs : undefined });
    } else if (tipo === "proposta" || (r.proposta_id && !texto)) {
      if (r.proposta_id) out.push({ k: "proposta", id: idMsg(), propostaId: r.proposta_id, descricao: r.descricao, em });
    } else if (texto || r.erro) {
      // a resposta de um pedido que falhou/cancelou guarda a explicação em `texto`, com status
      const st = String(r.status ?? "").toLowerCase();
      const falhou = st === "erro" || st === "error" || st === "falha";
      const cancelado = st === "cancelado";
      out.push({ k: "ia", id: idMsg(), texto: falhou || cancelado ? "" : texto, passos: [], andamento: false,
        erro: r.erro ?? (falhou ? texto || "A IA encontrou um erro." : undefined), fim: st || undefined, em,
        pedidoId: r.pedido_id ?? undefined, uso: (r.uso as UsoPedido | undefined) ?? undefined });
      if (r.proposta_id) out.push({ k: "proposta", id: idMsg(), propostaId: r.proposta_id, descricao: r.descricao, em });
    }
  }
  // um cartão por proposta (o primeiro, que fica junto da mensagem que a originou)
  const vistas = new Set<string>();
  return out.filter((m) => m.k !== "proposta" || (!vistas.has(m.propostaId) && !!vistas.add(m.propostaId)));
}

export function Editor({ projetoId, aba = "planta", tema, alternarTema }: { projetoId: string; aba?: AbaEditor; tema: Tema; alternarTema: () => void }) {
  const largo = useMidia("(min-width: 900px)");
  const recipiente = useRef<HTMLDivElement>(null);
  const planta = useRef<Planta | null>(null);
  const [projeto, setProjeto] = useState<Projeto | null>(null);
  const [erroCarga, setErroCarga] = useState<string | null>(null);
  const [carga, setCarga] = useState<{ fase: string; fracao: number | null } | null>({ fase: "Abrindo projeto", fracao: null });
  const [ferramenta, setFerramentaReact] = useState<Ferramenta>("retangulo");
  // aplica na planta na hora (não espera o efeito): o traço seguinte já usa a ferramenta nova
  const setFerramentaEstado = (f: Ferramenta) => { if (planta.current) planta.current.ferramenta = f; setFerramentaReact(f); };
  const [dedoDesenha, setDedoDesenha] = usePersistente<boolean>("cad-ia:dedo-desenha",
    matchMedia("(pointer: coarse)").matches && !matchMedia("(min-width: 700px)").matches);
  const toque = useMidia("(pointer: coarse)");
  const [marcacoes, setMarcacoes] = useState<Marcacao[]>([]);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [propostas, setPropostas] = useState<Proposta[]>([]);
  const [ativa, setAtiva] = useState<Proposta | null>(null);
  const [ajusteDe, setAjusteDe] = useState<Proposta | null>(null);
  const [provedores, setProvedores] = useState<Provedor[]>([]);
  const [provedor, setProvedor] = usePersistente<string | null>("cad-ia:provedor", null);
  const [pedidoAtivo, setPedidoAtivoEstado] = useState<string | null>(null);
  // ref junto do estado: o envio e a retomada consultam na hora (sem esperar o render)
  const pedidoAtivoRef = useRef<string | null>(null);
  const setPedidoAtivo = (v: string | null) => { pedidoAtivoRef.current = v; setPedidoAtivoEstado(v); };
  const [gaveta, setGaveta] = useState<null | "versoes" | "camadas" | "organizar" | "modelos" | "mapa">(null);
  /** Mapa do projeto: zonas desenhadas por cima da planta (contornos e nomes) e a que está em destaque */
  const [zonasNaPlanta, setZonasNaPlanta] = useState<ZonaMapa[] | null>(null);
  const [zonaDestaque, setZonaDestaque] = useState<ZonaMapa | null>(null);
  const [versoes, setVersoes] = useState<Versao[] | null>(null);
  const [camadasApi, setCamadasApi] = useState<Camada[]>([]);
  const [camadas, setCamadas] = useState<CamadaVisivel[]>([]);
  /** camadas ocultas na tela: ficam fora das seleções, das ações e dos pedidos à IA */
  const camadasOcultas = useMemo(() => camadas.filter((c) => !c.visivel).map((c) => c.nome), [camadas]);
  const abaRef = useRef(aba);
  abaRef.current = aba;
  const [menuExportar, setMenuExportar] = useState(false);
  const [folhaAberta, setFolhaAberta] = useState(false);
  const [notaTexto, setNotaTexto] = useState<{ x: number; y: number; resolver: (t: string | null) => void } | null>(null);
  const [focoComposer, setFocoComposer] = useState(0);
  const [ocupado, setOcupado] = useState(false);
  const pararSSE = useRef<(() => void) | null>(null);
  // ações diretas sobre marcação (sem IA)
  const [menuId, setMenuId] = useState<string | null>(null);
  const [modos, setModos] = useState<Record<string, ModoSelecao>>({});
  const [contagem, setContagem] = useState<EstadoContagem>({ estado: "carregando" });
  const [selecionado, setSelecionado] = useState(false);
  const [emCurso, setEmCurso] = useState<AcaoMenu | null>(null);
  const [semPrevia, setSemPrevia] = usePersistente<boolean>("cad-ia:aplicar-sem-previa", false);
  const [deslocamento, setDeslocamento] = useState<{ acao: "mover" | "copiar"; marcacao: Marcacao; dx: string; dy: string } | null>(null);
  const [, setVistaTick] = useState(0);
  /** proposta de ação direta → marcação que a originou (para limpar ao aplicar) */
  // proposta feita sem IA (menu da marcação ou ferramenta de edição) → marcação que a originou
  const propostasDiretas = useRef(new Map<string, Marcacao | null>());
  // ferramentas de edição do usuário
  const [registro, setRegistro] = useState<FerramentaInfo[] | null>(null);
  const [registroEstado, setRegistroEstado] = useState<"carregando" | "ok" | "erro">("carregando");
  const [paletaAberta, setPaletaAberta] = useState(false);
  const [cmd, setCmd] = useState<SessaoComando | null>(null);
  const [cmdTick, setCmdTick] = useState(0);
  const [camadaAtual, setCamadaAtual] = usePersistente<string | null>(`cad-ia:camada-atual:${projetoId}`, null);
  const [orto, setOrto] = usePersistente<boolean>("cad-ia:orto", false);
  const [snapLigado, setSnapLigado] = usePersistente<boolean>("cad-ia:snap", true);
  const [blocosApi, setBlocosApi] = useState<DefinicaoBloco[]>([]);
  const nomesBlocos = useMemo(() => blocosApi.map((x) => x.nome).filter((n) => !n.startsWith("*")).sort((a, z) => a.localeCompare(z, "pt-BR")), [blocosApi]);
  const estado = useRef<Record<string, any>>({});
  const chaveMarc = `cad-ia:marcacoes:${projetoId}`;
  // marcações já enviadas (esmaecidas) e a mensagem cujas marcações estão realçadas na planta
  const chaveAntigas = `cad-ia:marcacoes-antigas:${projetoId}`;
  const [antigas, setAntigasEstado] = useState<GrupoAntigo[]>([]);
  const [realceMsg, setRealceMsg] = useState<string | null>(null);
  const mudarAntigas = (f: (g: GrupoAntigo[]) => GrupoAntigo[]) => setAntigasEstado((g) => {
    const n = f(g);
    if (n !== g) try { localStorage.setItem(chaveAntigas, JSON.stringify(n)); } catch { /* ok */ }
    return n;
  });

  // ------------------------------------------------------------------ planta

  useEffect(() => {
    const el = recipiente.current!;
    let pl: Planta;
    try {
      pl = new Planta(el, {
        aoMudarMarcacoes: (m) => {
          setMarcacoes(m);
          tirarRealce();
          try { localStorage.setItem(chaveMarc, JSON.stringify(m)); } catch { /* ok */ }
        },
        pedirTexto: (p) => new Promise((resolver) => setNotaTexto({ x: p.x, y: p.y, resolver })),
        aoUsarCaneta: () => setDedoDesenha(false),
        aoTocarMarcacao: (m) => setMenuId(m && m.tipo !== "seta" && m.tipo !== "texto" ? m.id : null),
        aoCriarMarcacao: (m) => setMenuId(m.id),
        aoMudarVista: () => setVistaTick((n) => (n + 1) % 1e6),
      });
    } catch (e) {
      setErroCarga("Este navegador não conseguiu abrir o WebGL para desenhar a planta. " + msgErro(e));
      return;
    }
    planta.current = pl;
    if (import.meta.env.DEV) (window as any).__planta = pl; // depuração e capturas
    try {
      const salvas = JSON.parse(localStorage.getItem(chaveMarc) || "[]") as Marcacao[];
      if (Array.isArray(salvas) && salvas.length) { pl.setMarcacoes(salvas); setMarcacoes(salvas); }
    } catch { /* ok */ }
    try {
      const g = JSON.parse(localStorage.getItem(chaveAntigas) || "[]") as GrupoAntigo[];
      setAntigasEstado(Array.isArray(g) ? g.filter((x) => x && Array.isArray(x.marcs)) : []);
    } catch { setAntigasEstado([]); }
    return () => { pararSSE.current?.(); pl.destruir(); planta.current = null; };
  }, [projetoId]);

  useEffect(() => { planta.current?.setTema(tema); }, [tema, planta.current]);
  useEffect(() => { planta.current?.setAntigas(antigas.flatMap((g) => g.marcs)); }, [antigas]);

  // Liga cada grupo à proposta do seu pedido e descarta os grupos cuja proposta já foi decidida
  // (aceita, rejeitada ou substituída por um ajuste). Vale também para decisões feitas noutra aba.
  useEffect(() => {
    if (!propostas.length) return;
    mudarAntigas((gs) => {
      let mudou = false;
      const out: GrupoAntigo[] = [];
      for (const g of gs) {
        const p = propostas.find((x) => x.id === g.propostaId) ?? propostas.find((x) => x.pedido_id === g.pedidoId);
        if (p && (p.status === "aceita" || p.status === "rejeitada" || p.status === "obsoleta")) { mudou = true; continue; }
        if (p && g.propostaId !== p.id) { mudou = true; out.push({ ...g, propostaId: p.id }); } else out.push(g);
      }
      return mudou ? out : gs;
    });
  }, [propostas]);

  const tirarRealce = () => { setRealceMsg(null); planta.current?.setRealce(null); };

  /** Tocar numa mensagem do chat: realça as marcações daquele pedido e leva a vista até elas. */
  const verMarcacoes = (msgId: string) => {
    const m = msgs.find((x) => x.id === msgId);
    if (!m || m.k !== "usuario" || !m.marcs?.length) return;
    if (realceMsg === msgId) { tirarRealce(); return; }
    setRealceMsg(msgId);
    planta.current?.setRealce(m.marcs);
    const c = caixaMarcacoes(m.marcs);
    if (c) planta.current?.zoomCaixa(c, 0.8, 0.12);
    if (!largo) setFolhaAberta(false);
  };

  const limparAntigas = () => { mudarAntigas(() => []); tirarRealce(); };
  useEffect(() => { if (planta.current) planta.current.ferramenta = ferramenta; }, [ferramenta]);
  useEffect(() => { if (planta.current) planta.current.dedoDesenha = dedoDesenha; }, [dedoDesenha]);

  const carregarDxf = useCallback(async (versao: number | undefined, manterVista: boolean) => {
    const pl = planta.current;
    if (!pl) return;
    setCarga({ fase: "Baixando a planta", fracao: null });
    try {
      await pl.carregar(api.urlDxf(projetoId, versao), manterVista, (fase, f) => setCarga({ fase: FASES[fase] ?? fase, fracao: f }));
      setCarga(null);
      setCamadas(mesclarCamadas(pl.camadas(), camadasApi));
    } catch (e) {
      setCarga(null);
      setErroCarga(`Não foi possível desenhar a planta: ${msgErro(e)}`);
    }
  }, [projetoId, camadasApi]);

  // ------------------------------------------------------------------ dados iniciais

  /** camadas e blocos do núcleo (contagens, atributos); de novo a cada revisão nova */
  const recarregarTabelas = (vivo: () => boolean = () => true) => {
    api.camadas(projetoId).then((c) => { if (!vivo()) return; setCamadasApi(c); if (planta.current) setCamadas(mesclarCamadas(planta.current.camadas(), c)); }).catch(() => {});
    api.blocos(projetoId).then((b) => { if (!vivo()) return; planta.current?.setBlocos(b); setBlocosApi(b); }).catch(() => {});
  };

  const recarregarPropostas = useCallback(async () => {
    try { setPropostas(await api.propostas(projetoId)); } catch { /* lista fica como estava */ }
  }, [projetoId]);

  useEffect(() => {
    let vivo = true;
    (async () => {
      try {
        const p = await api.projeto(projetoId);
        if (!vivo) return;
        setProjeto(p);
        document.title = `${p.nome} | CAD-IA`;
        await carregarDxf(undefined, false);
      } catch (e) {
        setCarga(null);
        setErroCarga(e instanceof ErroApi && e.status === 404 ? "Projeto não encontrado. Ele pode ter sido apagado." : msgErro(e));
        return;
      }
      api.provedores().then((l) => vivo && setProvedores(l)).catch(() => {});
      recarregarTabelas(() => vivo);
      api.ferramentas().then((f) => { if (vivo) { setRegistro(f); setRegistroEstado("ok"); } }).catch(() => { if (vivo) { setRegistro([]); setRegistroEstado("erro"); } });
      api.conversa(projetoId).then((r) => {
        if (!vivo) return;
        const ms = msgsDaConversa(r);
        setMsgs(ms);
        void carregarUsos(ms, () => vivo);
        void retomarPedidos(r, () => vivo);
      }).catch(() => {});
      try {
        const ps = await api.propostas(projetoId);
        if (!vivo) return;
        setPropostas(ps);
        const pend = ps.filter((x) => x.status === "pendente").sort((a, b) => b.criada_em.localeCompare(a.criada_em))[0];
        if (pend) mostrarProposta(pend.id, true);
      } catch { /* sem propostas */ }
    })();
    return () => { vivo = false; document.title = "CAD-IA"; };
  }, [projetoId]);

  /**
   * Recarregou a página com um pedido rodando: os pedidos da conversa sem resposta são consultados
   * (GET /pedidos/{id}); o que ainda estiver em andamento volta a ser acompanhado pelo SSE (que
   * reenvia os passos já feitos). Enquanto isso, um 2º pedido fica bloqueado.
   */
  const retomarPedidos = async (regs: RegistroConversa[], vivo: () => boolean) => {
    const respondidos = new Set(regs.filter((r) => String(r.tipo ?? "") === "resposta" && r.pedido_id).map((r) => String(r.pedido_id)));
    const abertos = regs.filter((r) => String(r.tipo ?? "") === "pedido" && r.pedido_id && !respondidos.has(String(r.pedido_id)))
      .map((r) => String(r.pedido_id)).slice(-3).reverse();
    for (const pid of abertos) {
      let ped;
      try { ped = await api.pedido(pid); } catch { continue; }
      if (!vivo()) return;
      const iaId = idMsg();
      // a mensagem da IA entra logo depois da do usuário desse pedido
      const inserir = (m: Extract<Msg, { k: "ia" }>) => setMsgs((ms) => {
        if (ms.some((x) => x.k === "ia" && x.pedidoId === pid)) return ms;
        const i = ms.findIndex((x) => x.k === "usuario" && x.pedidoId === pid);
        return i < 0 ? [...ms, m] : [...ms.slice(0, i + 1), m, ...ms.slice(i + 1)];
      });
      if (ped.status === "em_andamento") {
        if (pedidoAtivoRef.current) continue; // só um por vez
        inserir({ k: "ia", id: iaId, texto: "", passos: [], andamento: true, status: "Retomando o acompanhamento", pedidoId: pid });
        pedidoAtivoRef.current = pid;
        setPedidoAtivo(pid);
        acompanhar(pid, iaId);
      } else {
        inserir({ k: "ia", id: iaId, texto: ped.status === "concluido" ? ped.resposta ?? "" : "", passos: [], andamento: false,
          erro: ped.erro ?? undefined, fim: ped.status, pedidoId: pid, uso: ped.uso ?? undefined });
      }
    }
  };

  /** O conversa.jsonl não guarda o consumo; busca no pedido (só os mais recentes, poucos por vez). */
  const carregarUsos = async (ms: Msg[], vivo: () => boolean) => {
    const fila = ms.filter((m): m is Extract<Msg, { k: "ia" }> => m.k === "ia" && !!m.pedidoId && !m.uso).slice(-30);
    const proxima = async (): Promise<void> => {
      const m = fila.shift();
      if (!m || !vivo()) return;
      try {
        const p = await api.pedido(m.pedidoId!);
        if (p.uso && vivo()) atualizarIa(m.id, (x) => ({ ...x, uso: p.uso ?? undefined }));
      } catch { /* sem consumo para este */ }
      return proxima();
    };
    await Promise.all([proxima(), proxima(), proxima()]);
  };

  // ------------------------------------------------------------------ propostas

  const mostrarProposta = useCallback(async (pid: string, zoom = true) => {
    try {
      const p = await api.proposta(pid);
      setAtiva(p);
      planta.current?.setPrevia(p.previa ?? null);
      if (zoom && p.previa?.caixa) planta.current?.zoomCaixa(p.previa.caixa, 0.8, 0.12);
      if (!largo) setFolhaAberta(false);
    } catch (e) {
      avisar(`Não abri a proposta: ${msgErro(e)}`, "erro");
    }
  }, [largo]);

  const fecharPrevia = () => { setAtiva(null); planta.current?.setPrevia(null); };

  /** Marcações do pedido que gerou a proposta: do grupo esmaecido, senão do próprio pedido. */
  const marcacoesDaProposta = async (p: Proposta): Promise<Marcacao[]> => {
    const g = antigas.find((x) => x.propostaId === p.id) ?? antigas.find((x) => !!p.pedido_id && x.pedidoId === p.pedido_id);
    if (g) return g.marcs;
    if (!p.pedido_id) return [];
    try { return (await api.pedido(p.pedido_id)).marcacoes ?? []; } catch { return []; }
  };

  const marcacoesDoPedido = async (p: Proposta): Promise<string[]> => {
    if (!p.pedido_id) return [];
    try { return (await api.pedido(p.pedido_id)).marcacoes.map((m) => m.id); } catch { return []; }
  };

  const aceitar = async () => {
    if (!ativa || ocupado) return;
    setOcupado(true);
    try {
      const semIa = propostasDiretas.current.has(ativa.id);
      const direta = propostasDiretas.current.get(ativa.id) ?? null;
      const usadas = direta ? [direta.id] : semIa ? [] : await marcacoesDoPedido(ativa);
      const { proposta, versao } = await api.aceitar(ativa.id);
      mudarAntigas((gs) => gs.filter((g) => g.propostaId !== proposta.id && (!proposta.pedido_id || g.pedidoId !== proposta.pedido_id)));
      if (ajusteDe?.id === proposta.id) setAjusteDe(null);
      await depoisDeAplicar(versao, direta ? [direta] : planta.current?.marcacoes.filter((m) => usadas.includes(m.id)) ?? [],
        semIa ? proposta.descricao || "Alteração aplicada" : "Proposta aceita");
    } catch (e) {
      avisar(e instanceof ErroApi && e.status === 409
        ? `A proposta não pode ser aplicada: ${e.message}`
        : `Falha ao aceitar: ${msgErro(e)}`, "erro");
      recarregarPropostas();
    } finally {
      setOcupado(false);
    }
  };

  const rejeitar = async () => {
    if (!ativa || ocupado) return;
    setOcupado(true);
    try {
      await api.rejeitar(ativa.id);
      const rej = ativa;
      mudarAntigas((gs) => gs.filter((g) => g.propostaId !== rej.id && (!rej.pedido_id || g.pedidoId !== rej.pedido_id)));
      propostasDiretas.current.delete(ativa.id);
      if (ajusteDe?.id === ativa.id) setAjusteDe(null);
      fecharPrevia();
      avisar("Proposta rejeitada. A planta não mudou.");
      recarregarPropostas();
    } catch (e) {
      avisar(`Falha ao rejeitar: ${msgErro(e)}`, "erro");
    } finally {
      setOcupado(false);
    }
  };

  const pedirAjuste = () => {
    if (!ativa) return;
    setAjusteDe(ativa);
    setFolhaAberta(true);
    setFocoComposer((n) => n + 1);
  };

  // ------------------------------------------------------------------ ações diretas (sem IA)

  const marcMenu = menuId ? marcacoes.find((m) => m.id === menuId) ?? null : null;
  const modoDe = (m: Marcacao): ModoSelecao => modos[m.id] ?? planta.current?.modoDe(m) ?? m.modo ?? "janela";
  /** a marcação com o modo que a tela mostra (janela/cruzando), para a IA e as ferramentas */
  const comModo = (m: Marcacao): Marcacao => (ehArea(m) ? { ...m, modo: modoDe(m) } : m);
  /** seleção por marcação: modo da tela e sem as camadas ocultas */
  const selecaoDe = (m: Marcacao): PedidoSelecao => {
    const ocultas = camadasOcultas;
    return { marcacao: comModo(m), modo: modoDe(m), ...(ocultas.length ? { excluir_camadas: ocultas } : {}) };
  };

  const fecharMenu = useCallback(() => {
    setMenuId(null);
    setSelecionado(false);
    planta.current?.setSelecao(null);
  }, []);

  // marcação apagada (borracha, limpar): fecha o menu
  useEffect(() => { if (menuId && !marcMenu && !deslocamento) fecharMenu(); }, [marcacoes, menuId]);

  useEffect(() => {
    planta.current?.setDestacada(menuId ?? deslocamento?.marcacao.id ?? null);
    if (deslocamento) return; // o destaque vira o fantasma do mover/copiar
    if (planta.current?.comando) return; // a seleção passou para a ferramenta de edição
    planta.current?.setSelecao(null);
    setSelecionado(false);
  }, [menuId]);

  // contagem do que está na área ("982 objetos: 444 linhas, …")
  useEffect(() => {
    if (!marcMenu) return;
    let vivo = true;
    setContagem({ estado: "carregando" });
    api.selecao(projetoId, selecaoDe(marcMenu))
      .then((r) => vivo && setContagem({ estado: "ok", r }))
      .catch((e) => vivo && setContagem({ estado: "erro", msg: msgErro(e) }));
    return () => { vivo = false; };
  }, [menuId, marcMenu && modoDe(marcMenu), marcMenu?.pontos, projeto?.versao_atual, camadasOcultas.join("\u0000")]);

  const trocarModo = (modo: ModoSelecao) => {
    if (!marcMenu) return;
    planta.current?.setModo(marcMenu.id, modo);
    setModos((m) => ({ ...m, [marcMenu.id]: modo }));
    setSelecionado(false);
    planta.current?.setSelecao(null);
  };

  const LIMITE_DESTAQUE = 8000;
  const selecionar = async (m: Marcacao, silencioso = false) => {
    if (contagem.estado !== "ok") return;
    const { r } = contagem;
    if (r.total > LIMITE_DESTAQUE) {
      if (silencioso) return;
      avisar(`${resumoSelecao(r, 2)}. Para não travar o navegador, o destaque vai só até ${LIMITE_DESTAQUE.toLocaleString("pt-BR")} objetos; as ações valem para todos.`);
      return;
    }
    if (!silencioso) setEmCurso("selecionar");
    try {
      const c = caixaMarcacoes([m]) ?? projeto?.extensao;
      if (!c) return;
      const alvo = new Set(r.handles);
      const ents: Entidade[] = (await api.entidadesNaCaixa(projetoId, c)).filter((e) => alvo.has(e.handle));
      if (silencioso && !planta.current?.capturando) return; // mover/copiar cancelado no meio
      planta.current?.setSelecao(ents);
      setSelecionado(true);
    } catch (e) {
      if (!silencioso) avisar(`Não consegui destacar: ${msgErro(e)}`, "erro");
    } finally {
      if (!silencioso) setEmCurso(null);
    }
  };

  /** Recarrega a versão nova mantendo a câmera, limpa o que foi usado e oferece Desfazer por 10 s. */
  const depoisDeAplicar = async (versao: Versao, usadas: Marcacao[], descricao: string) => {
    setProjeto((pj) => pj && { ...pj, versao_atual: versao.numero });
    fecharPrevia();
    fecharMenu();
    if (usadas.length) planta.current?.removerMarcacoes(usadas.map((m) => m.id));
    await carregarDxf(versao.numero, true);
    recarregarPropostas();
    recarregarTabelas();
    setVersoes(null);
    // cada aplicação cria a rev seguinte: a anterior a ESTA é a n−1 (não a anterior à atual)
    const anterior = versao.numero - 1;
    avisar(`${descricao}. A planta agora está na rev ${versao.numero}.`, "info", {
      ms: 10000,
      acao: { rotulo: "Desfazer", fn: () => void desfazerAplicacao(versao.numero, anterior, usadas, descricao) },
    });
  };

  /** revisões já desfeitas pelo aviso (um 2º toque no mesmo Desfazer não repete) */
  const desfeitas = useRef(new Set<number>());

  /**
   * Desfaz a aplicação que criou a rev `n`, voltando à `anterior`. Só restaura direto se a atual
   * ainda for a `n`; se houve alterações depois, pergunta antes (desfazer leva junto as posteriores).
   */
  const desfazerAplicacao = async (n: number, anterior: number, marcs: Marcacao[], descricao: string, confirmado = false) => {
    if (anterior < 1) return;
    if (desfeitas.current.has(n)) { avisar(`“${descricao}” já foi desfeita.`); return; }
    try {
      const atual = (await api.projeto(projetoId)).versao_atual;
      if (atual !== n && !confirmado) {
        let depois = "";
        try {
          const vs = (await api.versoes(projetoId)).filter((v) => v.numero > n).sort((a, b) => a.numero - b.numero);
          depois = vs.slice(0, 3).map((v) => `rev ${v.numero}${v.descricao ? ` (${v.descricao})` : ""}`).join(", ") + (vs.length > 3 ? ` e mais ${vs.length - 3}` : "");
        } catch { /* sem a lista: avisa sem detalhes */ }
        avisar(`Há alterações posteriores${depois ? `: ${depois}` : ""}. Desfazer “${descricao}” volta à rev ${anterior} e desfaz também essas. Continuar?`, "info", {
          ms: 20000,
          acoes: [
            { rotulo: "Desfazer tudo isso", fn: () => void desfazerAplicacao(n, anterior, marcs, descricao, true) },
            { rotulo: "Cancelar", fn: () => {} },
          ],
        });
        return;
      }
      const v = await api.restaurar(projetoId, anterior);
      desfeitas.current.add(n);
      setProjeto((pj) => pj && { ...pj, versao_atual: v.numero });
      for (const m of marcs) planta.current?.adicionarMarcacao(m);
      fecharPrevia();
      setVersoes(null);
      await carregarDxf(v.numero, true);
      recarregarPropostas();
      recarregarTabelas();
      avisar(`Desfeito. A rev ${anterior} voltou como rev ${v.numero}.`);
    } catch (e) {
      avisar(`Não consegui desfazer: ${msgErro(e)}`, "erro");
    }
  };

  const executar = async (m: Marcacao, acao: AcaoDireta["acao"], extra: Partial<AcaoDireta> = {}, rotulo: AcaoMenu = acao as AcaoMenu) => {
    if (emCurso) return false;
    setEmCurso(rotulo);
    try {
      const r = await api.acao(projetoId, { acao, selecao: selecaoDe(m), aplicar: semPrevia, ...extra });
      if (r.versao) {
        await depoisDeAplicar(r.versao, [m], r.proposta.descricao || "Alteração aplicada");
      } else {
        propostasDiretas.current.set(r.proposta.id, m);
        setAtiva(r.proposta);
        planta.current?.setPrevia(r.proposta.previa ?? null);
        planta.current?.setSelecao(null);
        setSelecionado(false);
        setMenuId(null);
        if (!largo) setFolhaAberta(false);
        recarregarPropostas();
      }
      return true;
    } catch (e) {
      avisar(`${msgErro(e)}`, "erro");
      return false;
    } finally {
      setEmCurso(null);
    }
  };

  const agir = (a: AcaoMenu, camada?: string) => {
    const m = marcMenu;
    if (!m) return;
    if (a === "selecionar") void selecionar(m);
    else if (a === "apagar") void executar(m, "apagar");
    else if (a === "camada" && camada) void executar(m, "camada", { camada });
    else if (a === "mover" || a === "copiar") {
      setDeslocamento({ acao: a, marcacao: m, dx: "", dy: "" });
      setMenuId(null);
      planta.current?.setDestacada(m.id);
      // O fantasma mostra os objetos andando junto; sem destaque prévio, carrega em silêncio.
      if (!selecionado) void selecionar(m, true);
      planta.current?.setCaptura((dx, dy) => {
        // Arredonda na precisão de 1 px da vista atual: nada de "249,444" vindo de um arraste.
        const casas = Math.max(0, Math.min(4, -Math.floor(Math.log10(planta.current?.unidadesPorPx || 1))));
        const r = (v: number) => String(Number(v.toFixed(casas)));
        setDeslocamento((d) => d && { ...d, dx: r(dx), dy: r(dy) });
      });
    } else if (a === "ia") {
      fecharMenu();
      setFolhaAberta(true);
      setFocoComposer((n) => n + 1);
    }
  };

  const numero = (v: string) => { const n = parseFloat(v.replace(",", ".")); return isFinite(n) ? n : 0; };

  const cancelarDeslocamento = () => {
    planta.current?.setCaptura(null);
    planta.current?.setDestacada(null);
    planta.current?.setSelecao(null);
    setSelecionado(false);
    setDeslocamento(null);
  };

  /**
   * Escolher uma ferramenta de marcação (botão ou tecla) encerra o comando de edição ativo e o
   * mover/copiar do menu: senão os traços seguintes viravam pontos do comando (ponto base, destino…).
   */
  const escolherFerramenta = (f: Ferramenta) => {
    if (planta.current?.comando) encerrarComando();
    if (planta.current?.capturando) cancelarDeslocamento();
    setFerramentaEstado(f);
  };

  const confirmarDeslocamento = async () => {
    if (!deslocamento) return;
    const dx = numero(deslocamento.dx), dy = numero(deslocamento.dy);
    if (!dx && !dy) { avisar("Arraste do ponto base ao destino ou digite o deslocamento."); return; }
    const ok = await executar(deslocamento.marcacao, deslocamento.acao, { dx, dy });
    if (ok) cancelarDeslocamento();
  };

  // digitar dx/dy atualiza o fantasma na planta
  useEffect(() => {
    if (deslocamento) planta.current?.setFantasma(numero(deslocamento.dx), numero(deslocamento.dy));
  }, [deslocamento?.dx, deslocamento?.dy]);

  /** Posição do menu: perto da marcação, sem sair da tela. No celular fica docado embaixo. */
  const estiloMenu = (m: Marcacao): Record<string, string> => {
    if (!largo) return {};
    const c = planta.current?.caixaTela(m);
    if (!c) return {};
    const L = 344, A = 196, folga = 14;
    let top = c.y1 + folga;
    if (top + A > c.H - 10) top = c.y0 - A - folga;
    top = Math.max(60, Math.min(top, c.H - A - 10));
    const left = Math.max(70, Math.min((c.x0 + c.x1) / 2 - L / 2, c.W - L - 10));
    return { left: `${left}px`, top: `${top}px` };
  };

  // ------------------------------------------------------------------ pedidos à IA

  const atualizarIa = (id: string, f: (m: Extract<Msg, { k: "ia" }>) => Extract<Msg, { k: "ia" }>) =>
    setMsgs((ms) => ms.map((m) => (m.id === id && m.k === "ia" ? f(m) : m)));

  const acompanhar = (pedidoId: string, msgId: string) => {
    pararSSE.current?.();
    let terminou = false;
    const finalizar = (status: string, uso?: UsoPedido | null) => {
      terminou = true;
      setPedidoAtivo(null);
      atualizarIa(msgId, (m) => ({ ...m, andamento: false, fim: status, uso: uso ?? m.uso }));
      recarregarPropostas();
    };
    const aoProposta = (pid: string) => {
      mudarAntigas((gs) => gs.map((g) => (g.pedidoId === pedidoId ? { ...g, propostaId: pid } : g)));
      setMsgs((ms) => ms.some((m) => m.k === "proposta" && m.propostaId === pid) ? ms : [...ms, { k: "proposta", id: idMsg(), propostaId: pid }]);
      recarregarPropostas();
      mostrarProposta(pid, true);
    };
    pararSSE.current = ouvirPedido(pedidoId, ({ tipo, dados }) => {
      switch (tipo) {
        case "status":
          atualizarIa(msgId, (m) => ({ ...m, status: dados.texto, passos: [...m.passos, { tipo: "status", texto: dados.texto }] }));
          break;
        case "pensamento":
          if (dados.texto) atualizarIa(msgId, (m) => ({ ...m, passos: [...m.passos, { tipo: "pensamento", texto: dados.texto }] }));
          break;
        case "ferramenta":
          atualizarIa(msgId, (m) => ({
            ...m, quebra: true, status: dados.resumo || m.status,
            passos: [...m.passos, { tipo: "ferramenta", nome: dados.nome, texto: dados.resumo || "", erro: !!dados.erro }],
          }));
          break;
        case "mensagem": {
          const t: string = dados.texto ?? "";
          // Aceita tanto texto acumulado quanto pedaços: se o novo começa com o atual, substitui.
          atualizarIa(msgId, (m) => ({
            ...m, quebra: false,
            texto: !m.texto ? t : t.startsWith(m.texto) ? t : m.quebra ? `${m.texto}\n\n${t}` : m.texto + t,
          }));
          break;
        }
        case "proposta":
          if (dados.proposta_id) aoProposta(dados.proposta_id);
          break;
        case "erro":
          atualizarIa(msgId, (m) => ({ ...m, erro: dados.texto || "A IA encontrou um erro." }));
          break;
        case "fim":
          finalizar(dados.status ?? "concluido", dados.uso);
          break;
      }
    }, () => {
      // SSE caiu de vez: acompanha por consulta simples
      const consultar = async () => {
        if (terminou) return;
        try {
          const p = await api.pedido(pedidoId);
          if (p.status === "em_andamento") { setTimeout(consultar, 2000); return; }
          atualizarIa(msgId, (m) => ({ ...m, texto: m.texto || p.resposta || "", erro: p.erro ?? m.erro }));
          if (p.proposta_id) aoProposta(p.proposta_id);
          finalizar(p.status, p.uso);
        } catch {
          setTimeout(consultar, 4000);
        }
      };
      void consultar();
    });
  };

  const enviar = async (texto: string): Promise<boolean> => {
    const pl = planta.current;
    if (!pl) return false;
    if (pedidoAtivoRef.current) { avisar("Já há um pedido em andamento. Espere terminar ou cancele."); return false; }
    // Vão só as marcações ativas (desenhadas depois do último pedido). Num ajuste, as do pedido
    // original vão junto, para a IA continuar olhando para a mesma região.
    const ativas = pl.marcacoes;
    const herdadas = ajusteDe ? await marcacoesDaProposta(ajusteDe) : [];
    const ids = new Set(ativas.map((m) => m.id));
    const marcs = [...herdadas.filter((m) => !ids.has(m.id)), ...ativas].map(comModo);
    const uid = idMsg(), iaId = idMsg();
    setMsgs((ms) => [...ms,
      { k: "usuario", id: uid, texto, marcacoes: marcs.length, ajuste: !!ajusteDe, em: new Date().toISOString(), marcs: marcs.length ? marcs : undefined },
      { k: "ia", id: iaId, texto: "", passos: [], andamento: true, status: "Enviando o pedido" }]);
    pedidoAtivoRef.current = "enviando";
    try {
      const ped = await api.novoPedido(projetoId, {
        texto, marcacoes: marcs, regiao: pl.vistaAtual(), provedor, proposta_id: ajusteDe?.id ?? null,
        camadas_ocultas: camadasOcultas,
      });
      // enviadas deixam de ser ativas: viram o grupo esmaecido deste pedido
      if (marcs.length) {
        const deAjuste = ajusteDe?.id;
        mudarAntigas((gs) => [...gs.filter((g) => !deAjuste || g.propostaId !== deAjuste), { pedidoId: ped.id, marcs }]);
      }
      if (ativas.length) { setMenuId(null); pl.limparMarcacoes(); }
      tirarRealce();
      setMsgs((ms) => ms.map((m) => (m.id === uid && m.k === "usuario" ? { ...m, pedidoId: ped.id } : m)));
      setPedidoAtivo(ped.id);
      atualizarIa(iaId, (m) => ({ ...m, pedidoId: ped.id, status: "A IA recebeu o pedido" }));
      setAjusteDe(null);
      acompanhar(ped.id, iaId);
      return true;
    } catch (e) {
      if (pedidoAtivoRef.current === "enviando") pedidoAtivoRef.current = null;
      atualizarIa(iaId, (m) => ({ ...m, andamento: false, erro: `O pedido não foi enviado: ${msgErro(e)}` }));
      return false;
    }
  };

  const cancelarPedido = async () => {
    if (!pedidoAtivo || pedidoAtivo === "enviando") return;
    try { await api.cancelarPedido(pedidoAtivo); } catch (e) { avisar(msgErro(e), "erro"); }
  };

  // ------------------------------------------------------------------ exportar

  const [exportando, setExportando] = useState<"dxf" | "dwg" | null>(null);
  /**
   * Exporta por fetch para ver os avisos: 200 baixa (e mostra X-Avisos, se vier); 409 = perda grave
   * ou conversor pior: explica e oferece "Exportar mesmo assim" (forcar=true).
   */
  const exportar = async (formato: "dxf" | "dwg", forcar = false) => {
    if (exportando) return;
    setExportando(formato);
    const id = avisar(`Preparando o ${formato.toUpperCase()}…`, "info", { ms: 60000 });
    try {
      const r = await api.exportar(projetoId, formato, undefined, forcar);
      salvarArquivo(r.blob, r.nome);
      if (r.avisos) avisar(`${formato.toUpperCase()} exportado, com avisos: ${r.avisos}`, "info", { ms: 12000 });
    } catch (e) {
      if (e instanceof ErroApi && e.status === 409 && !forcar) {
        avisar(`${e.message || `O ${formato.toUpperCase()} sairia com perdas.`}`, "erro", {
          ms: 60000,
          acoes: [
            { rotulo: "Exportar mesmo assim", fn: () => void exportar(formato, true) },
            { rotulo: "Cancelar", fn: () => {} },
          ],
        });
      } else avisar(`Não exportei: ${msgErro(e)}`, "erro");
    } finally {
      fecharAviso(id);
      setExportando(null);
    }
  };

  // ------------------------------------------------------------------ versões, camadas, atalhos

  useEffect(() => {
    if (gaveta === "versoes" && versoes === null) api.versoes(projetoId).then(setVersoes).catch((e) => avisar(msgErro(e), "erro"));
    if (gaveta === "camadas" && planta.current) setCamadas(mesclarCamadas(planta.current.camadas(), camadasApi));
  }, [gaveta, versoes]);

  const restaurar = async (n: number) => {
    if (!confirm(`Restaurar a rev ${n}? Isso cria uma revisão nova igual a ela; as outras continuam guardadas.`)) return;
    try {
      const v = await api.restaurar(projetoId, n);
      setProjeto((pj) => pj && { ...pj, versao_atual: v.numero });
      setVersoes(null);
      fecharPrevia();
      setGaveta(null);
      avisar(`Rev ${n} restaurada como rev ${v.numero}.`);
      await carregarDxf(v.numero, true);
      recarregarPropostas();
      recarregarTabelas();
    } catch (e) {
      avisar(`Falha ao restaurar: ${msgErro(e)}`, "erro");
    }
  };

  const alternarCamada = (nome: string) => {
    setCamadas((cs) => cs.map((c) => {
      if (c.nome !== nome) return c;
      planta.current?.mostrarCamada(nome, !c.visivel);
      return { ...c, visivel: !c.visivel };
    }));
  };
  const todasCamadas = (sim: boolean) => {
    setCamadas((cs) => cs.map((c) => { planta.current?.mostrarCamada(c.nome, sim); return { ...c, visivel: sim }; }));
  };

  const limparMarcacoes = () => {
    if (marcacoes.length > 3 && !confirm(`Apagar as ${marcacoes.length} marcações?`)) return;
    planta.current?.limparMarcacoes();
  };

  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      const alvo = e.target as HTMLElement;
      if (alvo.closest("input, textarea, select, [contenteditable]")) return;
      // aba Pranchas aberta: a planta fica escondida por baixo e não recebe atalhos
      if (abaRef.current === "pranchas") return;
      const comando = planta.current?.comando as SessaoComando | null | undefined;
      if (comando && (e.key === "Escape" || e.key === "Enter" || e.key === "Backspace")) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        // durante um comando, Ctrl+Z volta o último ponto dele (como o Backspace), não a marcação
        if (comando) comando.voltar(); else planta.current?.desfazer();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const fer = FERRAMENTAS.find((x) => x.tecla === e.key.toUpperCase());
      if (fer) { escolherFerramenta(fer.id); return; }
      if (e.key === "+" || e.key === "=") planta.current?.aproximar(1.4);
      else if (e.key === "-") planta.current?.aproximar(1 / 1.4);
      else if (e.key === "0") planta.current?.ajustarAoDesenho();
      else if (e.key === "Escape") {
        if (ativa && ativa.status !== "pendente") fecharPrevia();
        setMenuExportar(false);
        if (deslocamento) cancelarDeslocamento();
        tirarRealce();
      }
    };
    addEventListener("keydown", f);
    return () => removeEventListener("keydown", f);
  }, [ativa, deslocamento]);

  // ------------------------------------------------------------------ ferramentas de edição

  const nomesCamadas = useMemo(() => camadas.map((c) => c.nome).sort((a, z) => a.localeCompare(z, "pt-BR")), [camadas]);
  useEffect(() => {
    if (!nomesCamadas.length) return;
    if (!camadaAtual || !nomesCamadas.includes(camadaAtual)) setCamadaAtual(nomesCamadas.includes("0") ? "0" : nomesCamadas[0]);
  }, [nomesCamadas]);

  const comandos = useMemo<ComandoResolvido[]>(
    () => [...COMANDOS, ...comandosExtras(registro)].map((d) => resolverComando(d, registro)), [registro]);

  estado.current = { projeto, camadaAtual, orto, snapLigado, semPrevia, marcMenu, contagem, camadasOcultas };

  const encerrarComando = useCallback(() => {
    const s = planta.current?.comando as SessaoComando | null;
    s?.encerrar();
    if (planta.current) { planta.current.comando = null; planta.current.setSelecao(null); }
    setCmd(null);
  }, []);

  /** Resposta de POST /ferramentas/{nome}: aplicada (revisão nova), proposta em prévia ou só um resultado. */
  const tratarResultado = async (r: ResultadoFerramenta, rotulo: string) => {
    const prop = r.proposta ?? null;
    const versao = r.versao ?? (prop?.status === "aceita" && prop.versao_resultante
      ? { numero: prop.versao_resultante, criada_em: new Date().toISOString(), descricao: prop.descricao } : null);
    if (versao) {
      await depoisDeAplicar(versao, [], prop?.descricao || rotulo);
    } else if (prop) {
      propostasDiretas.current.set(prop.id, null);
      setAtiva(prop);
      planta.current?.setPrevia(prop.previa ?? null);
      if (prop.previa?.caixa && (prop.previa.adicionadas.length || prop.previa.removidas.length || prop.previa.modificadas.length)
        && !planta.current?.caixaVisivel(prop.previa.caixa)) planta.current?.zoomCaixa(prop.previa.caixa, 0.8, 0.12);
      recarregarPropostas();
    } else {
      const res = r.resultado ?? {};
      avisar(String(res.feito ?? res.mensagem ?? res.nota ?? res.aviso ?? res.erro ?? `${rotulo}: feito.`), res.erro ? "erro" : "info");
    }
  };

  const resultadoFerramenta = async (r: ResultadoFerramenta, c: ComandoResolvido) => {
    encerrarComando();
    await tratarResultado(r, c.def.rotulo);
  };

  /** ferramentas da gaveta Organizar (camadas, blocos, estilos) */
  const executarOrganizar = async (nome: string, argumentos: Record<string, any>) => {
    const ocultas: string[] = estado.current.camadasOcultas ?? [];
    const r = await api.ferramenta(projetoId, nome, { argumentos, versao: estado.current.projeto?.versao_atual, aplicar: !!estado.current.semPrevia,
      ...(ocultas.length ? { camadas_ocultas: ocultas } : {}) });
    await tratarResultado(r, nome.replace(/_/g, " "));
    return r;
  };

  /** Modelos: realça as ocorrências de um modelo na planta (e aproxima). */
  const mostrarModelo = async (mid: string) => {
    const r = await api.modeloOcorrencias(projetoId, mid);
    if (!r.total || !r.caixa) { avisar("Esse modelo não aparece na planta."); return; }
    setGaveta(null);
    const c = { x0: r.caixa[0], y0: r.caixa[1], x1: r.caixa[2], y1: r.caixa[3] };
    if (r.total > 8000) { planta.current?.zoomCaixa(c, 0.8, 0.12); avisar(`${plural(r.total, "ocorrência", "ocorrências")}: são demais para destacar de uma vez.`); return; }
    const alvo = new Set(r.handles);
    const ents: Entidade[] = (await api.entidadesNaCaixa(projetoId, c)).filter((e) => alvo.has(e.handle));
    planta.current?.setSelecao(ents);
    planta.current?.zoomCaixa(c, 0.8, 0.12);
    avisar(`${plural(r.total, "ocorrência destacada", "ocorrências destacadas")}.`);
  };

  useEffect(() => {
    const base = zonasNaPlanta ?? (zonaDestaque ? [zonaDestaque] : []);
    const vis = base.filter((z) => z.caixa).map((z) => ({ id: z.id, nome: z.nome, caixa: z.caixa!, destaque: z.id === zonaDestaque?.id }));
    planta.current?.setZonas(vis.length ? vis : null);
  }, [zonasNaPlanta, zonaDestaque]);

  /** Mapa: aproxima a zona e deixa o contorno em destaque (a gaveta fecha). */
  const mostrarZona = (z: ZonaMapa) => {
    if (!z.caixa) return;
    setGaveta(null);
    setZonaDestaque(z);
    planta.current?.zoomCaixa({ x0: z.caixa[0], y0: z.caixa[1], x1: z.caixa[2], y1: z.caixa[3] }, 0.4);
    avisar(`${z.nome}: contorno destacado. Em Mapa, "Ocultar contornos" limpa.`);
  };

  /** Modelos: o usuário toca na planta e a legenda chega como proposta (prévia, aceitar, rejeitar). */
  const escolherPontoDaLegenda = () => {
    const pl = planta.current;
    if (!pl) return;
    let atual: { x: number; y: number } | null = null;
    const sair = () => { pl.comando = null; pl.setSelecao(null); };
    pl.comando = {
      mirar: (p) => { atual = p; pl.setSelecao(null); },
      clicar: async (p) => {
        sair();
        try {
          const r = await api.legendaGerar(projetoId, [p.x, p.y]);
          avisar(r.avisos[0] ?? "Legenda proposta: confira a prévia.");
          await tratarResultado({ resultado: {}, proposta: r.proposta }, "gerar legenda");
        } catch (e) { avisar(`Não consegui gerar a legenda: ${msgErro(e)}`, "erro"); }
      },
      aceitaArraste: () => false,
      arrastar: () => {},
      desenhar: (ctx, T) => {
        if (!atual) return;
        const q = T.tela(atual.x, atual.y);
        ctx.strokeStyle = "#d97706"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(q.x - 12, q.y); ctx.lineTo(q.x + 12, q.y); ctx.moveTo(q.x, q.y - 12); ctx.lineTo(q.x, q.y + 12); ctx.stroke();
      },
    };
    avisar("Toque na planta no canto superior esquerdo da legenda.", "info", { ms: 8000, acao: { rotulo: "Cancelar", fn: sair } });
  };

  // aba Pranchas: nada de ferramenta de planta pendurada por baixo
  useEffect(() => {
    if (aba !== "pranchas") return;
    encerrarComando();
    setPaletaAberta(false);
    setGaveta(null);
    setMenuExportar(false);
  }, [aba]);

  const iniciarComando = (c: ComandoResolvido) => {
    const pl = planta.current;
    if (!pl || !c.disponivel) return;
    (pl.comando as SessaoComando | null)?.encerrar();
    // a seleção do menu da marcação (se houver) vira a seleção da ferramenta
    const st = estado.current;
    const pronta = st.marcMenu && st.contagem?.estado === "ok" && st.contagem.r.total > 0
      ? { handles: st.contagem.r.handles as string[], ents: pl.selecaoAtual ?? [], caixa: caixaMarcacoes([st.marcMenu]) } : null;
    if (deslocamento) cancelarDeslocamento();
    setMenuId(null);
    const s = new SessaoComando(c, {
      planta: () => planta.current,
      projetoId,
      versao: () => estado.current.projeto?.versao_atual,
      camadaAtual: () => estado.current.camadaAtual,
      orto: () => !!estado.current.orto,
      snap: () => !!estado.current.snapLigado,
      semPrevia: () => !!estado.current.semPrevia,
      selecaoPronta: () => pronta,
      camadasOcultas: () => estado.current.camadasOcultas ?? [],
      aoResultado: resultadoFerramenta,
      mudou: () => setCmdTick((n) => (n + 1) % 1e9),
    });
    pl.comando = s;
    pl.setSelecao(s.entsSel.length ? s.entsSel : null);
    setCmd(s);
    if (!largo) { setPaletaAberta(false); setFolhaAberta(false); }
    else setPaletaAberta(false);
  };

  // Esc cancela, Enter conclui, Backspace volta um ponto, F8 liga o Orto
  useEffect(() => {
    if (!cmd) return;
    const f = (e: KeyboardEvent) => {
      const alvo = e.target as HTMLElement;
      const emCampo = !!alvo.closest("input, textarea, select, [contenteditable]");
      if (e.key === "Escape") { e.preventDefault(); encerrarComando(); return; }
      if (e.key === "Enter" && (!emCampo || alvo.closest(".barra-comando")) && !(alvo instanceof HTMLTextAreaElement)) { e.preventDefault(); void cmd.concluir(); return; }
      if (e.key === "F8") { e.preventDefault(); setOrto(!estado.current.orto); return; }
      if (e.key === "Backspace" && !emCampo) { e.preventDefault(); cmd.voltar(); }
    };
    addEventListener("keydown", f, true);
    return () => removeEventListener("keydown", f, true);
  }, [cmd]);

  // ------------------------------------------------------------------ render

  const rev = projeto?.versao_atual ?? 0;

  return (
    <div class={`editor${largo ? " largo" : " estreito"}${folhaAberta ? " folha-aberta" : ""}`}>
      <div class="area-planta">
        <header class={`barra-topo${menuExportar ? " com-menu" : ""}`}>
          <button class="botao-icone" onClick={() => irPara("/")} title="Projetos" aria-label="Voltar aos projetos"><Icone.voltar /></button>
          <div class="titulo-projeto">
            <span class="tp-nome">{projeto?.nome ?? "…"}</span>
            {!largo && projeto && <span class="tp-rev">rev {rev}</span>}
          </div>
          <div class="barra-topo-acoes">
            <AbasEditor projetoId={projetoId} aba="planta" />
            <button class="botao-topo" onClick={() => setGaveta("organizar")} title="Organizar camadas, blocos, estilos; contar"><Icone.organizar /><span>Organizar</span></button>
            <button class="botao-topo" onClick={() => setGaveta("modelos")} title="Modelos do projeto: símbolos, percursos e legenda"><Icone.bloco /><span>Modelos</span></button>
            <button class="botao-topo" onClick={() => setGaveta("mapa")} title="Mapa do projeto: o que é cada área (galpão, vagas, calçada…) e as convenções"><Icone.mapa /><span>Mapa</span></button>
            {largo ? (
              <>
                <button class="botao-topo" onClick={() => setGaveta("camadas")} title="Mostrar/ocultar camadas"><Icone.camadas /><span>Camadas</span></button>
                <button class="botao-topo" onClick={() => setGaveta("versoes")} title="Revisões"><Icone.versoes /><span>Revisões</span></button>
                <div class="menu-ancora">
                  <button class="botao-topo" onClick={() => setMenuExportar(!menuExportar)} aria-expanded={menuExportar} title="Exportar"><Icone.exportar /><span>Exportar</span></button>
                  {menuExportar && (
                    <div class="menu" onClick={() => setMenuExportar(false)}>
                      <button onClick={() => void exportar("dxf")}>DXF da rev {rev}</button>
                      <button onClick={() => void exportar("dwg")}>DWG da rev {rev}</button>
                      <span class="menu-nota">O original do cliente nunca é alterado.</span>
                    </div>
                  )}
                </div>
                <button class="botao-icone" onClick={alternarTema} title={tema === "escuro" ? "Tema claro" : "Tema escuro"}>
                  {tema === "escuro" ? <Icone.sol /> : <Icone.lua />}
                </button>
              </>
            ) : (
              // celular: o resto num menu só, para o nome do projeto caber
              <div class="menu-ancora">
                <button class="botao-topo" onClick={() => setMenuExportar(!menuExportar)} aria-expanded={menuExportar} title="Mais" aria-label="Mais opções"><Icone.mais3 /></button>
                {menuExportar && (
                  <div class="menu" onClick={() => setMenuExportar(false)}>
                    <button onClick={() => setGaveta("camadas")}><Icone.camadas /> Mostrar/ocultar camadas</button>
                    <button onClick={() => setGaveta("versoes")}><Icone.versoes /> Revisões</button>
                    <button onClick={() => void exportar("dxf")}><Icone.exportar /> DXF da rev {rev}</button>
                    <button onClick={() => void exportar("dwg")}><Icone.exportar /> DWG da rev {rev}</button>
                    <button onClick={alternarTema}>{tema === "escuro" ? <Icone.sol /> : <Icone.lua />} {tema === "escuro" ? "Tema claro" : "Tema escuro"}</button>
                    <span class="menu-nota">O original do cliente nunca é alterado.</span>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        <div class={`planta ferramenta-${ferramenta}`} ref={recipiente} />

        {carga && (
          <div class="carga-planta">
            <span>{carga.fase}{carga.fracao !== null ? ` ${Math.round(carga.fracao * 100)}%` : "…"}</span>
            <div class={`barra${carga.fracao === null ? " indeterminada" : ""}`}><div style={carga.fracao !== null ? { width: `${carga.fracao * 100}%` } : undefined} /></div>
          </div>
        )}
        {erroCarga && (
          <div class="erro-planta">
            <p>{erroCarga}</p>
            <button class="botao" onClick={() => irPara("/")}>Voltar aos projetos</button>
          </div>
        )}

        <nav class="ferramentas" aria-label="Ferramentas de marcação">
          {FERRAMENTAS.map((f) => (
            <button key={f.id} class={`ferr${ferramenta === f.id && !cmd ? " ativa" : ""}`} onClick={() => escolherFerramenta(f.id)}
              title={`${f.nome} (${f.tecla})`} aria-label={f.nome} aria-pressed={ferramenta === f.id && !cmd}>
              <f.Ic />
            </button>
          ))}
          <span class="separador" />
          <button class={`ferr ferr-cad${paletaAberta || cmd ? " ativa" : ""}`} onClick={() => setPaletaAberta(!paletaAberta)} aria-expanded={paletaAberta}
            title="Ferramentas de edição (linha, mover, girar, cota, medir…)" aria-label="Ferramentas de edição"><Icone.cad /></button>
          {toque && (
            <button class={`ferr${dedoDesenha ? " ativa" : ""}`} onClick={() => setDedoDesenha(!dedoDesenha)} aria-pressed={dedoDesenha}
              title={dedoDesenha ? "O dedo desenha (dois dedos movem)" : "O dedo só move a planta"} aria-label="Desenhar com o dedo">
              <Icone.dedo />
            </button>
          )}
          <button class="ferr" onClick={() => planta.current?.desfazer()} disabled={!marcacoes.length} title="Desfazer marcação (Ctrl+Z)" aria-label="Desfazer marcação"><Icone.desfazer /></button>
          <button class="ferr" onClick={limparMarcacoes} disabled={!marcacoes.length} title="Limpar marcações" aria-label="Limpar marcações"><Icone.limpar /></button>
        </nav>

        <div class="zoom">
          <button class="botao-icone" onClick={() => planta.current?.aproximar(1.4)} title="Aproximar (+)" aria-label="Aproximar"><Icone.mais /></button>
          <button class="botao-icone" onClick={() => planta.current?.aproximar(1 / 1.4)} title="Afastar (−)" aria-label="Afastar"><Icone.menos /></button>
          <button class="botao-icone" onClick={() => planta.current?.ajustarAoDesenho()} title="Ver a planta inteira (0)" aria-label="Ver a planta inteira"><Icone.ajustar /></button>
        </div>

        {largo && projeto && (
          <button class="carimbo" onClick={() => setGaveta("versoes")} title="Abrir revisões">
            <span class="cb-nome">{projeto.nome}</span>
            <span class="cb-celula"><small>Revisão</small><b>{String(rev).padStart(2, "0")}</b></span>
            <span class="cb-celula"><small>Unidade</small><b>{projeto.unidades ?? "?"}</b></span>
            <span class="cb-celula"><small>Original</small><b>{projeto.formato_original.toUpperCase()}</b></span>
            <span class="cb-celula"><small>Marcações</small><b>{marcacoes.length}</b></span>
            <span class="cb-nota">Model space. Pranchas (paper space) ficam na aba Pranchas.</span>
          </button>
        )}

        {ativa && (
          <div class={`barra-proposta st-${ativa.status}`} role="region" aria-label="Proposta em prévia">
            <div class="bp-texto">
              <span class="bp-desc">{ativa.descricao || "Proposta da IA"}</span>
              <span class="bp-linha">
                <Contagem p={ativa} />
                {ativa.status !== "pendente" && <span class="bp-status">{ativa.status === "aceita" ? `aceita, rev ${ativa.versao_resultante ?? "?"}` : ativa.status === "obsoleta" ? "desatualizada" : ativa.status}</span>}
              </span>
              {Array.isArray(ativa.previa?.tabelas) && ativa.previa!.tabelas!.length > 0 && (
                <ul class="bp-tabelas">
                  {ativa.previa!.tabelas!.slice(0, 4).map((t, i) => <li key={i}>{t}</li>)}
                  {ativa.previa!.tabelas!.length > 4 && <li>e mais {ativa.previa!.tabelas!.length - 4}</li>}
                </ul>
              )}
              {ativa.avisos?.length > 0 && <ul class="bp-avisos">{ativa.avisos.map((a) => <li>{a}</li>)}</ul>}
              <Demora ativo={ocupado && !!ativa.previa?.tabelas?.length} oque="Aplicando" />
            </div>
            <div class="bp-acoes">
              {ativa.status === "pendente" ? (
                <>
                  {propostasDiretas.current.has(ativa.id)
                    ? <button class={`botao aceitar grande${ocupado ? " girando" : ""}`} onClick={aceitar} disabled={ocupado}>{ocupado ? "Aplicando…" : "Aplicar"}</button>
                    : <button class={`botao aceitar${ocupado ? " girando" : ""}`} onClick={aceitar} disabled={ocupado}>Aceitar</button>}
                  <button class="botao" onClick={rejeitar} disabled={ocupado}>Rejeitar</button>
                  {!propostasDiretas.current.has(ativa.id) && <button class="botao discreto" onClick={pedirAjuste} disabled={ocupado || !!pedidoAtivo}>Pedir ajuste</button>}
                </>
              ) : (
                <button class="botao" onClick={fecharPrevia}>Fechar prévia</button>
              )}
            </div>
          </div>
        )}

        {paletaAberta && (
          <PaletaCad comandos={comandos} ativo={cmd?.c.def.id ?? null} escolher={iniciarComando} camadas={nomesCamadas}
            camadaAtual={camadaAtual} setCamada={setCamadaAtual} orto={orto} setOrto={setOrto} snap={snapLigado} setSnap={setSnapLigado}
            fechar={() => setPaletaAberta(false)} docada={!largo} carregando={registroEstado === "carregando"} semRegistro={registroEstado === "erro"} />
        )}

        {cmd && (
          <BarraComando s={cmd} tick={cmdTick} camadas={nomesCamadas} blocos={nomesBlocos} camadaAtual={camadaAtual}
            semPrevia={semPrevia} unidades={projeto?.unidades} cancelar={encerrarComando} docada={!largo} />
        )}

        {marcMenu && !deslocamento && !cmd && (
          <MenuAcoes
            modo={modoDe(marcMenu)} setModo={trocarModo} contagem={contagem} selecionado={selecionado} emCurso={emCurso}
            camadas={(camadasApi.length ? camadasApi.map((c) => c.nome) : camadas.map((c) => c.nome)).sort((a, b) => a.localeCompare(b, "pt-BR"))}
            semPrevia={semPrevia} setSemPrevia={setSemPrevia} agir={agir} fechar={fecharMenu}
            removerMarcacao={() => { planta.current?.removerMarcacoes([marcMenu.id]); fecharMenu(); }}
            estilo={estiloMenu(marcMenu)} docado={!largo}
          />
        )}

        {deslocamento && (
          <div class="barra-deslocamento" role="dialog" aria-label={deslocamento.acao === "mover" ? "Mover" : "Copiar"}>
            <div class="bd-texto">
              <strong>{deslocamento.acao === "mover" ? "Mover" : "Copiar"}</strong>
              <span>Arraste do ponto base até o destino, ou digite o deslocamento{projeto?.unidades ? ` (${projeto.unidades})` : ""}.</span>
            </div>
            <div class="bd-campos">
              <label>dx<input inputMode="decimal" value={deslocamento.dx} placeholder="0"
                onInput={(e) => setDeslocamento({ ...deslocamento, dx: (e.target as HTMLInputElement).value })} /></label>
              <label>dy<input inputMode="decimal" value={deslocamento.dy} placeholder="0"
                onInput={(e) => setDeslocamento({ ...deslocamento, dy: (e.target as HTMLInputElement).value })} /></label>
            </div>
            <div class="bd-acoes">
              <button class={`botao aceitar grande${emCurso ? " girando" : ""}`} disabled={!!emCurso || (!numero(deslocamento.dx) && !numero(deslocamento.dy))}
                onClick={confirmarDeslocamento}>{emCurso ? "Aguarde…" : semPrevia ? "Aplicar" : "Ver prévia"}</button>
              <button class="botao" onClick={cancelarDeslocamento} disabled={!!emCurso}>Cancelar</button>
            </div>
          </div>
        )}

        {notaTexto && (
          <NotaTexto x={notaTexto.x} y={notaTexto.y} concluir={(t) => { notaTexto.resolver(t); setNotaTexto(null); }} />
        )}
      </div>

      <Painel
        msgs={msgs} propostas={propostas} propostaAtiva={ativa} provedores={provedores} provedor={provedor}
        setProvedor={setProvedor} nMarcacoes={marcacoes.length} ajusteDe={ajusteDe} cancelarAjuste={() => setAjusteDe(null)}
        nAntigas={antigas.reduce((n, g) => n + g.marcs.length, 0)} limparAntigas={limparAntigas}
        nMarcacoesAjuste={ajusteDe ? (antigas.find((g) => g.propostaId === ajusteDe.id)?.marcs.length ?? 0) : 0}
        verMarcacoes={verMarcacoes} realceMsg={realceMsg}
        trabalhando={!!pedidoAtivo} enviar={enviar} cancelarPedido={cancelarPedido} verProposta={(id) => mostrarProposta(id, true)}
        limparMarcacoes={limparMarcacoes} folha={!largo} aberta={folhaAberta} setAberta={setFolhaAberta} focoComposer={focoComposer}
      />

      {gaveta === "versoes" && (
        <GavetaVersoes projetoId={projetoId} versoes={versoes} atual={rev} restaurar={restaurar} fechar={() => setGaveta(null)} />
      )}
      {gaveta === "camadas" && (
        <GavetaCamadas camadas={camadas} alternar={alternarCamada} todas={todasCamadas} fechar={() => setGaveta(null)} />
      )}
      {gaveta === "organizar" && (
        <GavetaOrganizar projetoId={projetoId} versao={rev} registro={registro} camadas={camadasApi} blocos={blocosApi} marcacoes={marcacoes.map(comModo)}
          selecao={marcMenu && contagem.estado === "ok" && contagem.r.total ? contagem.r.handles : null} marcacaoSelecao={marcMenu && comModo(marcMenu)} camadasOcultas={camadasOcultas}
          semPrevia={semPrevia} proposta={ativa} ocupado={ocupado} executar={executarOrganizar} aceitar={aceitar} rejeitar={rejeitar}
          fechar={() => setGaveta(null)} />
      )}
      {gaveta === "mapa" && (
        <GavetaMapa projetoId={projetoId} ocupado={ocupado} mostrar={mostrarZona} zonasNaPlanta={zonasNaPlanta !== null ? "todas" : zonaDestaque ? "uma" : "nenhuma"}
          caixaMarcacao={(() => { const m = [...marcacoes].reverse().find((x) => ehArea(x)); const c = m ? caixaMarcacoes([m]) : null; return c ? [c.x0, c.y0, c.x1, c.y1] : null; })()}
          alternarZonas={(z) => { setZonasNaPlanta(z); if (!z) setZonaDestaque(null); }} fechar={() => setGaveta(null)} />
      )}
      {gaveta === "modelos" && (
        <GavetaModelos projetoId={projetoId} versao={rev} ocupado={ocupado} mostrar={mostrarModelo} gerarLegenda={escolherPontoDaLegenda}
          propostaCriada={async (pr) => { setGaveta(null); await tratarResultado({ resultado: {}, proposta: pr }, "trocar modelo"); }}
          selecao={marcMenu && contagem.estado === "ok" && contagem.r.total ? contagem.r.handles : null} fechar={() => setGaveta(null)} />
      )}
      {aba === "pranchas" && (
        <TelaPranchas projetoId={projetoId} nomeProjeto={projeto?.nome ?? "…"} versao={rev} registro={registro} semPrevia={semPrevia} largo={largo}
          aoAplicar={(v, d) => depoisDeAplicar(v, [], d)} aoMudarPropostas={recarregarPropostas} />
      )}
      {!largo && marcacoes.length > 0 && !folhaAberta && <span class="sr" aria-live="polite">{plural(marcacoes.length, "marcação", "marcações")}</span>}
    </div>
  );
}

function NotaTexto({ x, y, concluir }: { x: number; y: number; concluir: (t: string | null) => void }) {
  const [v, setV] = useState("");
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { setTimeout(() => ref.current?.focus(), 30); }, []);
  return (
    <form class="nota-texto" style={{ left: `${x}px`, top: `${y}px` }} onSubmit={(e) => { e.preventDefault(); concluir(v); }}>
      <input ref={ref} value={v} placeholder="Nota na planta" onInput={(e) => setV((e.target as HTMLInputElement).value)}
        onKeyDown={(e) => { if (e.key === "Escape") concluir(null); }} onBlur={() => concluir(v || null)} aria-label="Texto da nota" />
    </form>
  );
}
