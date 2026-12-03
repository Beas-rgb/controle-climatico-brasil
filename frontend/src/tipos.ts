import type { Feature, FeatureCollection, Geometry } from "geojson";

export type NivelAlerta = "amarelo" | "laranja" | "vermelho";

export type TipoAlerta = "calor" | "seca" | "chuva" | "vento";

export type ModoCor = "temperatura" | "alerta" | "tempo" | "previsao";

export type MetricaPrevisaoMapa = "max" | "min" | "chuva";

export type CamadaTempo = "ventos" | "chuva" | "nuvens";

export type JanelaChuva = "agora" | "prox_1h" | "dia";

export type SecaoNav = "visao-geral" | "mapa" | "alertas" | "fontes";

export interface EstacaoMetar {
  icao: string;
  nome: string;
  distancia_km: number;
}

export interface ClimaProvedor {
  temperatura: number | null;
  umidade: number | null;
  chuva_mm: number | null;
  vento_kmh: number | null;
}

export interface VentoDetalhe {
  velocidade_kmh: number | null;
  rajada_kmh: number | null;
  direcao_graus: number | null;
  variavel: boolean | null;
  fontes: string[];
  observado: boolean;
  horario: string | null;
}

export interface ChuvaDetalhe {
  agora_mm: number | null;
  janela_min: number | null;
  prox_1h_mm: number | null;
  dia_mm: number | null;
  chovendo: boolean | null;
  fenomeno: string | null;
  fontes: string[];
  observado: boolean;
  horario: string | null;
}

export interface CamadaNuvem {
  cobertura: string;
  base_m: number | null;
}

export interface NuvensDetalhe {
  cobertura_pct: number | null;
  baixas_pct: number | null;
  medias_pct: number | null;
  altas_pct: number | null;
  camadas: CamadaNuvem[];
  cavok: boolean | null;
  fontes: string[];
  observado: boolean;
  horario: string | null;
}

export interface Clima {
  temperatura: number | null;
  umidade: number | null;
  chuva_mm: number | null;
  vento_kmh: number | null;
  atualizado_em: string | null;
  fontes?: string[];
  observado?: boolean;
  estacao?: EstacaoMetar | null;
  desatualizado?: boolean;
  por_fonte?: Record<string, ClimaProvedor>;
  vento?: VentoDetalhe | null;
  chuva?: ChuvaDetalhe | null;
  nuvens?: NuvensDetalhe | null;
}

export interface PrevisaoCptec {
  data: string;
  condicao: string;
  min: number | null;
  max: number | null;
}

export interface PrevisaoCptecDia {
  condicao: string | null;
  min: number | null;
  max: number | null;
}

export interface DiaPrevisao {
  data: string;
  parcial: boolean;
  resolucao_h: number | null;
  aproximado: boolean;
  min: number | null;
  max: number | null;
  chuva_mm: number | null;
  vento_max_kmh: number | null;
  umidade_media: number | null;
  nuvens_pct: number | null;
  condicao: string | null;
  trovoada: boolean | null;
  cptec?: PrevisaoCptecDia | null;
}

export interface HoraPrevisao {
  hora: string;
  temperatura: number | null;
  chuva_mm: number | null;
  vento_kmh: number | null;
  direcao_graus: number | null;
  nuvens_pct: number | null;
  condicao: string | null;
}

export type NomePeriodoHoje = "madrugada" | "manha" | "tarde" | "noite";

export type EstadoPeriodoHoje = "passado" | "atual" | "futuro";

export interface PeriodoHoje {
  nome: NomePeriodoHoje;
  inicio_h: number;
  fim_h: number;
  estado: EstadoPeriodoHoje;
  cobertura_h: number;
  min: number | null;
  max: number | null;
  chuva_mm: number | null;
  vento_max_kmh: number | null;
  condicao: string | null;
}

export interface PrevisaoHoje {
  data: string;
  completo: boolean;
  cobertura_h: number;
  min: number | null;
  max: number | null;
  chuva_mm: number | null;
  chuva_restante_mm: number | null;
  vento_max_kmh: number | null;
  condicao: string | null;
  trovoada: boolean | null;
  periodos: PeriodoHoje[];
}

export interface PrevisaoSemana {
  fuso: string | null;
  atualizado_em: string | null;
  valido_ate: string | null;
  desatualizado: boolean;
  fontes: string[];
  dias: DiaPrevisao[];
  horas: HoraPrevisao[];
  hoje?: PrevisaoHoje | null;
}

export interface ItemPrevisaoCapital {
  uf: string;
  nome: string;
  lat: number | null;
  lon: number | null;
  previsao: PrevisaoSemana | null;
}

export interface PrevisaoCapitaisPayload {
  gerado_em: string | null;
  itens: ItemPrevisaoCapital[];
}

export type RespostaPrevisaoMunicipio =
  | { status: "pronto"; previsao: PrevisaoSemana }
  | { status: "coletando" }
  | { status: "fila_cheia"; retryAfterSeg: number }
  | { status: "nao_encontrado" }
  | { status: "erro" };

export interface ResultadoBuscaCidade {
  id: string;
  nome: string;
  uf: string;
}

export type RespostaBuscaCidades =
  | { status: "ok"; itens: ResultadoBuscaCidade[] }
  | { status: "indisponivel" };

// --- v3.4 Fase B: Camadas animadas (Satélite, Radar, Vento/Nuvens GFS, Avisos) ---

export type EstadoCamada = "ok" | "atrasado" | "indisponivel";

export interface QuadroCamada {
  horario: string;
  arquivo: string;
}

export interface CamadaBaseIndice {
  estado: EstadoCamada;
  motivo: string | null;
  fonte: string | null;
  credito: string | null;
  link: string | null;
  atualizado_em: string | null;
}

export interface CamadaSateliteIndice extends CamadaBaseIndice {
  bbox_3857: [number, number, number, number] | null;
  quadros: QuadroCamada[];
}

export interface CamadaRadarIndice extends CamadaBaseIndice {
  bbox_3857: [number, number, number, number] | null;
  cobertura: string | null;
  quadros: QuadroCamada[];
}

export interface CamadaVentoIndice extends CamadaBaseIndice {
  modelo: string | null;
  rodada: string | null;
  bbox_graus: [number, number, number, number] | null;
  quadros: QuadroCamada[];
}

export interface CamadaAvisosIndice extends CamadaBaseIndice {
  total: number | null;
}

export interface IndiceCamadas {
  gerado_em: string | null;
  camadas: {
    satelite?: CamadaSateliteIndice;
    radar?: CamadaRadarIndice;
    vento?: CamadaVentoIndice;
    avisos?: CamadaAvisosIndice;
  };
}

export interface GradeVento {
  validade: string;
  rodada: string | null;
  nx: number;
  ny: number;
  lon0: number;
  lat0: number;
  dlon: number;
  dlat: number;
  u10: Array<number | null>;
  v10: Array<number | null>;
  nuvens: Array<number | null>;
}

export interface MovimentoAviso {
  direcao_graus: number;
  velocidade_kmh: number;
}

export type PoligonoAvisoGeoJson =
  | { type: "Polygon"; coordinates: number[][][] }
  | { type: "MultiPolygon"; coordinates: number[][][][] };

export interface AvisoCamada {
  id: string;
  fonte: string;
  evento: string;
  severidade: string | null;
  inicio: string | null;
  fim: string | null;
  descricao: string | null;
  municipios: string[];
  poligono: PoligonoAvisoGeoJson | null;
  movimento: MovimentoAviso | null;
}

export interface AvisosCamadaPayload {
  gerado_em: string | null;
  itens: AvisoCamada[];
}

export type CamadaAnimadaAtiva =
  | "nenhuma"
  | "satelite"
  | "radar"
  | "vento"
  | "nuvens_gfs"
  | "avisos";

export interface Alerta {
  uf: string;
  mesorregiao: string | null;
  tipo: TipoAlerta;
  nivel: NivelAlerta;
  mensagem: string;
}

export interface DestaqueUf {
  uf: string;
  valor: number;
}

export interface ResumoBrasil {
  temp_media: number | null;
  maior_temp: DestaqueUf | null;
  menor_temp: DestaqueUf | null;
  maior_chuva: DestaqueUf | null;
  ufs_com_alerta: number;
}

export interface ResumoEstado {
  temp_min: number | null;
  temp_max: number | null;
  umidade_media: number | null;
  chuva_total: number | null;
  mesorregioes_com_alerta: number;
}

export interface Mesorregiao {
  id: number;
  nome: string;
  lat: number;
  lon: number;
  clima: Clima;
  nivel_max: NivelAlerta | null;
  alertas: Alerta[];
}

export interface EstadoResumo {
  uf: string;
  codigo_ibge: number;
  nome: string;
  regiao: string;
  capital: string;
  lat: number;
  lon: number;
  clima: Clima;
  nivel_max: NivelAlerta | null;
  alertas: Alerta[];
  resumo: ResumoEstado;
  previsao_cptec?: PrevisaoCptec | null;
}

export interface EstadoDetalhe extends EstadoResumo {
  mesorregioes: Mesorregiao[];
}

export interface Municipio {
  id: string;
  nome: string;
  mesorregiao: string | null;
  lat: number;
  lon: number;
  clima: Clima;
  nivel_max: NivelAlerta | null;
  alertas: Alerta[];
}

export interface MunicipiosEstadoPayload {
  uf: string;
  gerado_em: string;
  tipo: "municipio" | "regiao_administrativa";
  municipios: Municipio[];
}

export type RespostaMunicipios =
  | { status: "pronto"; dados: MunicipiosEstadoPayload }
  | { status: "coletando" };

export interface FonteStatus {
  id: string;
  nome: string;
  tipo: string;
  url: string;
  ok: boolean;
  atualizado_em: string | null;
  pontos: number;
  erro: string | null;
}

export interface SaudeApi {
  ok: boolean;
  gerado_em: string | null;
  carregado: boolean;
  fontes_ok?: number;
  fontes_total?: number;
}

export interface ErroApiPayload {
  erro?: string;
}

export interface BrasilFeatureProps {
  codarea: string | number;
  uf?: string;
  nome?: string;
}

export interface LocalFeatureProps {
  codarea: string | number;
  nome?: string;
}

export type BrasilFeature = Feature<Geometry, BrasilFeatureProps>;
export type BrasilGeoJson = FeatureCollection<Geometry, BrasilFeatureProps>;

export type LocalFeature = Feature<Geometry, LocalFeatureProps>;
export type EstadoGeoJson = FeatureCollection<Geometry, LocalFeatureProps>;
