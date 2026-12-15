// Espelho TypeScript de backend/src/cad_ia/modelos.py (fonte da verdade dos formatos JSON).
// Coordenadas sempre do model space do desenho; ângulos em graus.

export type Ponto = [number, number];

export interface Caixa {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface BlocoInfo {
  nome: string;
  atributos: Record<string, string>;
  escala?: [number, number, number];
  rotacao?: number;
}

export interface Entidade {
  handle: string;
  tipo: string;
  camada: string;
  cor?: number | null;
  caixa?: Caixa | null;
  geometria: Record<string, any>;
  bloco?: BlocoInfo | null;
  /** null/ausente = model space; senão, nome da prancha (paper space) */
  layout?: string | null;
}

export type TipoMarcacao = "retangulo" | "circulo" | "elipse" | "seta" | "livre" | "texto" | "nuvem";

export interface Marcacao {
  id: string;
  tipo: TipoMarcacao;
  pontos: Ponto[];
  texto?: string | null;
  cor?: string | null;
  /** modo de seleção que a tela mostra (retângulo ← = cruzando, ou o escolhido no menu); null = regra do núcleo */
  modo?: "janela" | "cruzando" | null;
}

export interface ModificacaoPrevia {
  antes: Entidade;
  depois: Entidade;
}

export interface Previa {
  adicionadas: Entidade[];
  removidas: Entidade[];
  modificadas: ModificacaoPrevia[];
  caixa?: Caixa | null;
  /** mudanças em tabelas (camadas, blocos, estilos), em texto; pode não vir */
  tabelas?: string[] | null;
}

export type StatusProposta = "rascunho" | "pendente" | "aceita" | "rejeitada" | "obsoleta";

export interface Proposta {
  id: string;
  projeto_id: string;
  versao_base: number;
  descricao: string;
  status: StatusProposta;
  criada_em: string;
  operacoes: Record<string, any>[];
  previa?: Previa | null;
  avisos: string[];
  pedido_id?: string | null;
  versao_resultante?: number | null;
}

export interface Projeto {
  id: string;
  nome: string;
  criado_em: string;
  formato_original: "dwg" | "dxf";
  arquivo_original: string;
  versao_atual: number;
  unidades?: string | null;
  extensao?: Caixa | null;
  avisos_importacao: string[];
}

export interface Versao {
  numero: number;
  criada_em: string;
  descricao: string;
  proposta_id?: string | null;
}

export interface Camada {
  nome: string;
  cor?: number | null;
  ligada: boolean;
  congelada: boolean;
  travada: boolean;
  quantidade: number;
  /** aditivo (pode não vir): tipo de linha da camada */
  tipo_linha?: string | null;
}

export interface DefinicaoBloco {
  nome: string;
  atributos: string[];
  quantidade: number;
  caixa?: Caixa | null;
}

export type StatusPedido = "em_andamento" | "concluido" | "erro" | "cancelado";

export interface NovoPedido {
  texto: string;
  marcacoes: Marcacao[];
  regiao?: Caixa | null;
  provedor?: string | null;
  proposta_id?: string | null;
  /** camadas ocultas na tela: ficam fora da seleção da IA */
  camadas_ocultas?: string[];
}

export interface Pedido {
  id: string;
  projeto_id: string;
  versao_base: number;
  texto: string;
  marcacoes: Marcacao[];
  regiao?: Caixa | null;
  provedor: string;
  status: StatusPedido;
  criado_em: string;
  proposta_id?: string | null;
  resposta?: string | null;
  erro?: string | null;
  uso?: UsoPedido | null;
}

/** Consumo do modelo num pedido (GET /pedidos/{id} e evento SSE `fim`). */
export interface UsoPedido {
  entrada: number;
  entrada_cache?: number | null;
  saida: number;
  chamadas_modelo: number;
  custo_usd?: number | null;
}

export type TipoEvento = "status" | "pensamento" | "ferramenta" | "mensagem" | "proposta" | "erro" | "fim";

export interface Provedor {
  id: string;
  nome: string;
  disponivel: boolean;
  detalhe?: string;
  padrao?: boolean; // aditivo, informado pelo agente de IA
}

/** Linha de conversa.jsonl. O contrato não fixa o formato; a interface aceita variações (ver api.ts). */
export type RegistroConversa = Record<string, any>;

// ---------------------------------------------------------------- ações diretas (sem IA)

export type ModoSelecao = "janela" | "cruzando";

export interface PedidoSelecao {
  marcacao?: Marcacao;
  caixa?: Caixa;
  poligono?: Ponto[];
  modo: ModoSelecao;
  camadas?: string[];
  tipos?: string[];
  excluir_camadas?: string[];
}

export interface ResultadoSelecao {
  handles: string[];
  total: number;
  por_tipo: Record<string, number>;
  por_camada: Record<string, number>;
}

export type TipoAcao = "apagar" | "mover" | "copiar" | "camada" | "cor";

export interface AcaoDireta {
  acao: TipoAcao;
  selecao?: PedidoSelecao;
  handles?: string[];
  dx?: number;
  dy?: number;
  camada?: string;
  cor?: number;
  aplicar: boolean;
}

export interface ResultadoAcao {
  proposta: Proposta;
  versao: Versao | null;
  total: number;
}

// ---------------------------------------------------------------- ferramentas de edição do usuário

/** Item de GET /ferramentas: mesmo registro que a IA usa. `esquema` é o JSON Schema dos argumentos. */
export interface FerramentaInfo {
  nome: string;
  descricao: string;
  grupo: string;
  edita: boolean;
  esquema: Record<string, any>;
}

/** Corpo de POST /projetos/{id}/ferramentas/{nome}. */
export interface ChamadaFerramenta {
  argumentos: Record<string, any>;
  versao?: number;
  marcacoes?: Marcacao[];
  /** seleções nomeadas ("S1": handles) para argumentos `selecao` */
  selecoes?: Record<string, string[]>;
  /** camadas ocultas na tela: as seleções da ferramenta as ignoram */
  camadas_ocultas?: string[];
  aplicar: boolean;
}

export interface ResultadoFerramenta {
  resultado: Record<string, any>;
  proposta?: Proposta | null;
  /** quando `aplicar` virou revisão nova (o núcleo pode mandar só a proposta aceita) */
  versao?: Versao | null;
  /** seleções criadas pela ferramenta (selecionar, contar_semelhantes) */
  selecoes?: Record<string, string[]>;
}

export type TipoSnap = "fim" | "meio" | "centro" | "quadrante" | "insercao" | "intersecao" | "perpendicular" | "proximo";

export interface PontoSnap {
  x: number;
  y: number;
  tipo: TipoSnap;
  handle?: string;
}

// ---------------------------------------------------------------- pranchas (paper space)

export interface PapelLayout {
  largura?: number;
  altura?: number;
  unidade?: string;
  nome?: string;
  /** canto inferior esquerdo dos limites do papel (coordenadas de papel) */
  x0?: number;
  y0?: number;
}

export interface Layout {
  nome: string;
  /** tamanho do papel; o núcleo pode mandar texto ("A1") ou medidas */
  papel?: string | PapelLayout | null;
  total_entidades: number;
  viewports: number | unknown[];
}

// ---------------------------------------------------------------- Modelos do projeto (rotas aditivas, docs/notas-de-integracao.md)

export type OrigemModeloSugestao = "sugerido" | "confirmado" | "manual";

export interface AtributoModelo {
  exemplo: string;
  formato: string;
  unidade?: string | null;
  constante: boolean;
}

export interface LinhaPerfil {
  /** deslocamento = fator * largura / 2 (0 = eixo, ±1 = bordas) */
  fator: number;
  camada: string;
  tipo_linha: string;
  cor?: number | null;
}

interface ModeloBase {
  id: string;
  tipo: string;
  nome: string;
  descricao: string;
  ocorrencias: number;
  origem: OrigemModeloSugestao;
  origem_modelo: "projeto" | "programa";
  versao_definicao?: number | null;
  situacao: "ok" | "exemplar_ausente" | "bloco_ausente" | string;
  ativo: boolean;
  caixa_origem?: number[] | null;
  avisos: string[];
  /** só modelos do programa (biblioteca embutida) */
  biblioteca_id?: string | null;
  miniatura?: string | null;
  no_desenho?: boolean | null;
}

export interface ModeloSimbolo extends ModeloBase {
  classe: "simbolo";
  bloco: string;
  camada: string;
  escala: number[];
  rotacao: number;
  atributos: Record<string, AtributoModelo>;
  handle_origem?: string | null;
}

export interface ModeloPercurso extends ModeloBase {
  classe: "percurso";
  perfil: LinhaPerfil[];
  largura: number;
  variantes: Record<string, number>;
  tampa: "aberta" | "reta";
  cantos: "vivo" | "chanfrado" | "arco";
  anotacao?: { formato: string; exemplo: string } | null;
}

export type ModeloProjeto = ModeloSimbolo | ModeloPercurso;

export interface EstadoModelos {
  versao: number;
  modelos: ModeloProjeto[];
  sugestoes: ModeloProjeto[];
  tipos_simbolo: { id: string; nome: string }[];
  tipos_percurso: { id: string; nome: string }[];
  ativos: Record<string, string>;
  fator_programa?: FatorPrograma;
  aviso_biblioteca?: string;
}

/** Escala dos modelos do programa: tamanho no desenho = tamanho nominal (mm de papel) x fator. */
export interface FatorPrograma {
  estimado: number;
  fonte: string;
  ajustado: number | null;
  usado: number;
  unidade?: string | null;
  aviso_unidade?: string | null;
}

export interface OcorrenciasModelo {
  modelo: string;
  total: number;
  handles: string[];
  caixa: number[] | null;
}

export interface ConferenciaLegenda {
  legenda: { existe: boolean; caixa?: number[] | null };
  usados_sem_modelo: { bloco?: string; camada?: string; tipo: string; quantidade: number }[];
  modelos_sem_ocorrencia: { id: string; nome: string }[];
  na_legenda_nao_usados: { bloco: string }[];
  usados_fora_da_legenda: { bloco?: string; camada?: string; tipo: string; quantidade: number }[];
  mensagens: string[];
}

// ---------------------------------------------------------------- Mapa do projeto (rotas aditivas, docs/mapa-projeto.md)

export type OrigemMapa = "ia" | "deterministica" | "usuario";
export type EstadoLeitura = "pendente" | "gerando" | "pronto" | "so_deterministico" | "falhou" | "cancelado";

export interface ZonaMapa {
  id: string;
  nome: string;
  tipo: string;
  caixa: number[] | null;
  poligono?: number[][] | null;
  descricao: string;
  origem: OrigemMapa;
  confirmada: boolean;
  confianca: number;
  aproximada: boolean;
  verificar: boolean;
  nome_original?: string | null;
}

export interface CriterioMapa { camadas: string[]; cor: number | null; tipo_linha: string | null; tipos: string[]; caixa: number[] | null }

export interface ReferenciaMapa {
  id: string;
  nome: string;
  criterio: CriterioMapa;
  descricao: string;
  origem: OrigemMapa;
  confirmada: boolean;
  verificar: boolean;
  n: number;
  caixa: number[] | null;
  comprimento_m: number | null;
}

export interface ConvencaoMapa { id: string; texto: string; origem: OrigemMapa; confirmada: boolean }

export interface MapaProjeto {
  versao_origem: number | null;
  versao_validada: number | null;
  estado: EstadoLeitura;
  motivo: string;
  progresso: { feito: number; total: number };
  gerado_em: string | null;
  atualizado_em: string | null;
  unidade: string | null;
  fator_m: number | null;
  zonas: ZonaMapa[];
  referencias: ReferenciaMapa[];
  convencoes: ConvencaoMapa[];
  uso: { provedor: string; idas: number; tokens_entrada: number; tokens_saida: number; segundos: number; imagens: number; ladrilhos_ignorados: number };
  avisos: string[];
}

export interface EstadoMapa { mapa: MapaProjeto; em_execucao: boolean; versao_atual: number; defasado: boolean }
