import { geoArea } from "d3-geo";
import type { Feature, FeatureCollection, Geometry, Position } from "geojson";
import type {
  CamadaNuvem,
  CamadaTempo,
  Clima,
  JanelaChuva,
  ModoCor,
  NivelAlerta,
  TipoAlerta,
  VentoDetalhe,
} from "./tipos";

const MEIA_ESFERA = 2 * Math.PI;

function normalizarAnel(anel: Position[], ehExterno: boolean): Position[] {
  const area = geoArea({ type: "Polygon", coordinates: [anel] });
  const precisaInverter = ehExterno ? area > MEIA_ESFERA : area < MEIA_ESFERA;
  return precisaInverter ? [...anel].reverse() : anel;
}

export function normalizarGeometria(geom: Geometry): Geometry {
  if (geom.type === "Polygon") {
    return {
      ...geom,
      coordinates: geom.coordinates.map((anel, i) => normalizarAnel(anel, i === 0)),
    };
  }
  if (geom.type === "MultiPolygon") {
    return {
      ...geom,
      coordinates: geom.coordinates.map((poly) =>
        poly.map((anel, i) => normalizarAnel(anel, i === 0))
      ),
    };
  }
  return geom;
}

export function normalizarGeoJsonParaD3<P>(
  fc: FeatureCollection<Geometry, P>
): FeatureCollection<Geometry, P> {
  return {
    ...fc,
    features: fc.features.map((f): Feature<Geometry, P> => ({
      ...f,
      geometry: normalizarGeometria(f.geometry),
    })),
  };
}

const ROTULOS_TIPO: Record<TipoAlerta, string> = {
  calor: "Calor",
  seca: "Seca",
  chuva: "Chuva",
  vento: "Vento",
};

const ROTULOS_NIVEL: Record<NivelAlerta, string> = {
  vermelho: "Vermelho",
  laranja: "Laranja",
  amarelo: "Amarelo",
};

const ROTULOS_PROVEDOR: Record<string, string> = {
  metar: "METAR",
  "open-meteo": "Open-Meteo",
  "met-norway": "MET Norway",
  cptec: "CPTEC/INPE",
  ibge: "IBGE",
  gdf: "Geoportal DF",
};

const ROTULOS_TIPO_FONTE: Record<string, string> = {
  observacao: "Observação em estação",
  modelo: "Modelo meteorológico",
  previsao: "Previsão oficial",
  geografia: "Base geográfica",
};

export function rotuloTipo(tipo: TipoAlerta): string {
  return ROTULOS_TIPO[tipo] ?? tipo;
}

export function rotuloNivel(nivel: NivelAlerta): string {
  return ROTULOS_NIVEL[nivel] ?? nivel;
}

export function rotuloProvedor(id: string): string {
  return ROTULOS_PROVEDOR[id.toLowerCase()] ?? id;
}

export function rotuloTipoFonte(tipo: string): string {
  return ROTULOS_TIPO_FONTE[tipo.toLowerCase()] ?? tipo;
}

/**
 * Aceita apenas links https:// válidos; rejeita http:, javascript:, relativos ou inválidos.
 */
export function linkHttpsSeguro(link: string | null | undefined): string | null {
  if (!link) return null;
  const limpo = link.trim();
  if (!limpo) return null;
  try {
    const parsed = new URL(limpo);
    if (parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch {
    return null;
  }
}

export function normalizarBusca(texto: string): string {
  return texto
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

export function formatarNumero(
  valor: number | null | undefined,
  casas: number
): string {
  if (typeof valor !== "number" || Number.isNaN(valor)) {
    return "sem dado";
  }
  return valor.toLocaleString("pt-BR", {
    minimumFractionDigits: casas,
    maximumFractionDigits: casas,
  });
}

export function formatarMedida(
  valor: number | null | undefined,
  casas: number,
  sufixo: string
): string {
  if (typeof valor !== "number" || Number.isNaN(valor)) {
    return "sem dado";
  }
  const num = valor.toLocaleString("pt-BR", {
    minimumFractionDigits: casas,
    maximumFractionDigits: casas,
  });
  return sufixo.startsWith("%") ? `${num}${sufixo}` : `${num} ${sufixo}`;
}

export function formatarDataHora(iso: string | null | undefined): string {
  if (!iso) return "sem dado";
  const data = new Date(iso);
  if (Number.isNaN(data.getTime())) {
    return iso;
  }
  return data.toLocaleString("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function resumoFontesClima(clima: Clima | null | undefined): string {
  if (!clima || !clima.fontes || clima.fontes.length === 0) {
    return "sem dado";
  }
  return clima.fontes.map(rotuloProvedor).join(", ");
}

export function textoObservacao(clima: Clima | null | undefined): string | null {
  if (!clima?.observado) return null;
  if (clima.estacao) {
    const dist = formatarNumero(clima.estacao.distancia_km, 1);
    return `Observado · ${clima.estacao.icao} (${dist} km)`;
  }
  return "Observado (METAR)";
}

export const COR_SEM_DADO = "#9ca3af";

interface ParadaEscala {
  valor: number;
  r: number;
  g: number;
  b: number;
}

const ESCALA_TEMP: readonly ParadaEscala[] = [
  { valor: 14, r: 59, g: 130, b: 246 },
  { valor: 20, r: 56, g: 189, b: 248 },
  { valor: 25, r: 52, g: 211, b: 153 },
  { valor: 29, r: 250, g: 204, b: 21 },
  { valor: 33, r: 251, g: 146, b: 60 },
  { valor: 37, r: 239, g: 68, b: 68 },
  { valor: 41, r: 153, g: 27, b: 27 },
];

const ESCALA_VENTO: readonly ParadaEscala[] = [
  { valor: 0, r: 224, g: 242, b: 254 },
  { valor: 10, r: 125, g: 211, b: 252 },
  { valor: 20, r: 45, g: 212, b: 191 },
  { valor: 35, r: 250, g: 204, b: 21 },
  { valor: 50, r: 251, g: 146, b: 60 },
  { valor: 70, r: 220, g: 38, b: 38 },
];

const ESCALA_CHUVA_CURTA: readonly ParadaEscala[] = [
  { valor: 0, r: 226, g: 232, b: 240 },
  { valor: 0.2, r: 186, g: 230, b: 253 },
  { valor: 1.5, r: 56, g: 189, b: 248 },
  { valor: 5, r: 37, g: 99, b: 235 },
  { valor: 15, r: 79, g: 70, b: 229 },
  { valor: 30, r: 109, g: 40, b: 217 },
];

const ESCALA_CHUVA_DIA: readonly ParadaEscala[] = [
  { valor: 0, r: 226, g: 232, b: 240 },
  { valor: 0.5, r: 186, g: 230, b: 253 },
  { valor: 5, r: 56, g: 189, b: 248 },
  { valor: 15, r: 37, g: 99, b: 235 },
  { valor: 30, r: 79, g: 70, b: 229 },
  { valor: 50, r: 109, g: 40, b: 217 },
];

const ESCALA_NUVENS: readonly ParadaEscala[] = [
  { valor: 0, r: 56, g: 189, b: 248 },
  { valor: 25, r: 96, g: 165, b: 250 },
  { valor: 50, r: 99, g: 102, b: 241 },
  { valor: 75, r: 67, g: 56, b: 202 },
  { valor: 100, r: 30, g: 27, b: 75 },
];

function interpolarEscala(
  valor: number | null | undefined,
  escala: readonly ParadaEscala[]
): string {
  if (typeof valor !== "number" || Number.isNaN(valor)) {
    return COR_SEM_DADO;
  }
  if (valor <= escala[0].valor) {
    const p = escala[0];
    return `rgb(${p.r}, ${p.g}, ${p.b})`;
  }
  const ultima = escala[escala.length - 1];
  if (valor >= ultima.valor) {
    return `rgb(${ultima.r}, ${ultima.g}, ${ultima.b})`;
  }
  for (let i = 0; i < escala.length - 1; i++) {
    const a = escala[i];
    const b = escala[i + 1];
    if (valor >= a.valor && valor <= b.valor) {
      const t = (valor - a.valor) / (b.valor - a.valor);
      const r = Math.round(a.r + (b.r - a.r) * t);
      const g = Math.round(a.g + (b.g - a.g) * t);
      const bl = Math.round(a.b + (b.b - a.b) * t);
      return `rgb(${r}, ${g}, ${bl})`;
    }
  }
  return COR_SEM_DADO;
}

export function corPorTemperatura(temp: number | null | undefined): string {
  return interpolarEscala(temp, ESCALA_TEMP);
}

export function corPorVento(velocidadeKmh: number | null | undefined): string {
  return interpolarEscala(velocidadeKmh, ESCALA_VENTO);
}

export function corPorChuva(
  mm: number | null | undefined,
  janela: JanelaChuva
): string {
  return interpolarEscala(
    mm,
    janela === "dia" ? ESCALA_CHUVA_DIA : ESCALA_CHUVA_CURTA
  );
}

export function corPorNuvens(coberturaPct: number | null | undefined): string {
  return interpolarEscala(coberturaPct, ESCALA_NUVENS);
}

export function corPorNivel(nivel: NivelAlerta | null | undefined): string {
  switch (nivel) {
    case "vermelho":
      return "#DC2626";
    case "laranja":
      return "#EA580C";
    case "amarelo":
      return "#EAB308";
    default:
      return "#86EFAC";
  }
}

export function corMapa(
  modo: ModoCor,
  clima: Clima | null | undefined,
  nivel: NivelAlerta | null | undefined,
  camadaTempo: CamadaTempo = "ventos",
  janelaChuva: JanelaChuva = "agora"
): string {
  if (modo === "temperatura" || modo === "previsao") {
    return corPorTemperatura(clima?.temperatura);
  }
  if (modo === "alerta") {
    return corPorNivel(nivel);
  }
  if (!clima) {
    return COR_SEM_DADO;
  }
  if (camadaTempo === "ventos") {
    return corPorVento(clima.vento?.velocidade_kmh);
  }
  if (camadaTempo === "chuva") {
    const chuva = clima.chuva;
    if (!chuva) return COR_SEM_DADO;
    if (janelaChuva === "agora") return corPorChuva(chuva.agora_mm, "agora");
    if (janelaChuva === "prox_1h") return corPorChuva(chuva.prox_1h_mm, "prox_1h");
    return corPorChuva(chuva.dia_mm, "dia");
  }
  return corPorNuvens(clima.nuvens?.cobertura_pct);
}

/** Converte direção meteorológica (de onde vem) para rumo de destino (+180°, para onde vai). */
export function direcaoParaOndeVai(graus: number | null | undefined): number | null {
  if (typeof graus !== "number" || Number.isNaN(graus)) {
    return null;
  }
  return ((graus % 360) + 540) % 360;
}

const CARDEAIS = ["N", "NE", "L", "SE", "S", "SO", "O", "NO"] as const;

export function pontoCardeal(graus: number): string {
  const norm = ((graus % 360) + 360) % 360;
  return CARDEAIS[Math.round(norm / 45) % 8];
}

export function formatarListaFontes(fontes: readonly string[] | null | undefined): string {
  if (!fontes || fontes.length === 0) return "sem dado";
  return fontes.map(rotuloProvedor).join(", ");
}

/** Regra v3.2: em vento, rajada é do modelo quando fontes inclui open-meteo ou met-norway. */
export function origemRajadaVento(vento: VentoDetalhe): "medido" | "modelo" {
  const temModelo = vento.fontes.some((f) => {
    const id = f.toLowerCase();
    return id === "open-meteo" || id === "met-norway";
  });
  if (temModelo) return "modelo";
  return vento.observado ? "medido" : "modelo";
}

export function formatarCamadaNuvem(c: CamadaNuvem): string {
  if (typeof c.base_m === "number" && !Number.isNaN(c.base_m)) {
    return `${c.cobertura} ${Math.round(c.base_m)} m`;
  }
  return c.cobertura;
}
