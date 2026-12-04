import { linkHttpsSeguro, normalizarGeometria } from "./util";

// Reexportado para quem já importava daqui; a implementação vive em util.ts.
export { linkHttpsSeguro };
import type {
  AvisoCamada,
  AvisosCamadaPayload,
  CamadaAvisosIndice,
  CamadaBaseIndice,
  CamadaRadarIndice,
  CamadaSateliteIndice,
  CamadaVentoIndice,
  EstadoCamada,
  GradeVento,
  IndiceCamadas,
  MovimentoAviso,
  PoligonoAvisoGeoJson,
  QuadroCamada,
} from "./tipos";

const EARTH_HALF_CIRCUMFERENCE_M = 20037508.342789244;
const REGEX_FUSO_ISO = /(?:Z|[+-]\d{2}:?\d{2})$/i;
const REGEX_ARQUIVO_SATELITE = /^\d{8}T\d{4}Z\.jpg$/;
const REGEX_ARQUIVO_RADAR = /^\d{8}T\d{4}Z\.png$/;
const REGEX_ARQUIVO_VENTO = /^\d{8}T\d{4}Z\.json$/;

function ehObjeto(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function strOuNull(v: unknown): string | null {
  return typeof v === "string" && v.trim().length > 0 ? v.trim() : null;
}

function numOuNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/**
 * Valida nome de arquivo segundo a v3.4 Fase B do contrato:
 * ^\d{8}T\d{4}Z\.(jpg|png|json)$ na extensão da camada, mais "cobertura.png" no radar.
 */
export function validarNomeArquivoCamada(
  camada: "satelite" | "radar" | "vento",
  arquivo: string
): boolean {
  if (!arquivo || arquivo.includes("/") || arquivo.includes("\\") || arquivo.includes("..")) {
    return false;
  }
  if (camada === "satelite") return REGEX_ARQUIVO_SATELITE.test(arquivo);
  if (camada === "radar") {
    return arquivo === "cobertura.png" || REGEX_ARQUIVO_RADAR.test(arquivo);
  }
  return REGEX_ARQUIVO_VENTO.test(arquivo);
}

/**
 * Converte coordenadas Web Mercator (EPSG:3857, em metros) para [lon, lat] em graus (EPSG:4326).
 */
export function converter3857ParaLonLat(
  x: number,
  y: number
): [number, number] {
  const lon = (x / EARTH_HALF_CIRCUMFERENCE_M) * 180;
  const latRad = Math.atan(
    Math.sinh((y / EARTH_HALF_CIRCUMFERENCE_M) * Math.PI)
  );
  const lat = (latRad * 180) / Math.PI;
  return [lon, lat];
}

export interface RetanguloMapa {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Encaixa uma imagem em EPSG:3857 ([xmin, ymin, xmax, ymax]) sobre a projeção geoMercator do mapa.
 */
export function retanguloBbox3857NoMapa(
  bbox3857: readonly [number, number, number, number] | null | undefined,
  projetar: (lonLat: [number, number]) => [number, number] | null
): RetanguloMapa | null {
  if (!bbox3857 || bbox3857.length !== 4) return null;
  const [xmin, ymin, xmax, ymax] = bbox3857;
  if (
    !Number.isFinite(xmin) ||
    !Number.isFinite(ymin) ||
    !Number.isFinite(xmax) ||
    !Number.isFinite(ymax) ||
    xmax <= xmin ||
    ymax <= ymin
  ) {
    return null;
  }

  const nw = converter3857ParaLonLat(xmin, ymax);
  const se = converter3857ParaLonLat(xmax, ymin);
  const pNw = projetar(nw);
  const pSe = projetar(se);
  if (!pNw || !pSe) return null;

  const x = Math.min(pNw[0], pSe[0]);
  const y = Math.min(pNw[1], pSe[1]);
  const width = Math.abs(pSe[0] - pNw[0]);
  const height = Math.abs(pSe[1] - pNw[1]);
  if (width <= 0 || height <= 0) return null;
  return { x, y, width, height };
}

function validarEstadoCamada(v: unknown): EstadoCamada | null {
  if (v === "ok" || v === "atrasado" || v === "indisponivel") return v;
  return null;
}

function validarBbox4(v: unknown): [number, number, number, number] | null {
  if (!Array.isArray(v) || v.length !== 4) return null;
  const nums = v.map((n) => numOuNull(n));
  if (nums.some((n) => n === null)) return null;
  return [nums[0] as number, nums[1] as number, nums[2] as number, nums[3] as number];
}

function validarBaseCamada(raw: Record<string, unknown>): CamadaBaseIndice | null {
  const estado = validarEstadoCamada(raw.estado);
  if (!estado) return null;
  return {
    estado,
    motivo: strOuNull(raw.motivo),
    fonte: strOuNull(raw.fonte),
    credito: strOuNull(raw.credito),
    link: linkHttpsSeguro(strOuNull(raw.link)),
    atualizado_em: strOuNull(raw.atualizado_em),
  };
}

function validarQuadros(
  rawQuadros: unknown,
  camada: "satelite" | "radar" | "vento"
): QuadroCamada[] {
  if (!Array.isArray(rawQuadros)) return [];
  const comTs: Array<{ quadro: QuadroCamada; ts: number }> = [];
  for (const q of rawQuadros) {
    if (!ehObjeto(q)) continue;
    const horario = strOuNull(q.horario);
    const arquivo = strOuNull(q.arquivo);
    if (!horario || !arquivo) continue;
    if (!REGEX_FUSO_ISO.test(horario)) continue;
    const ts = Date.parse(horario);
    if (Number.isNaN(ts)) continue;
    if (!validarNomeArquivoCamada(camada, arquivo)) continue;
    comTs.push({ quadro: { horario, arquivo }, ts });
  }
  comTs.sort((a, b) => a.ts - b.ts);
  return comTs.map((item) => item.quadro);
}

/**
 * Valida o índice de camadas retornado por GET /api/camadas.
 * Retorna null se o payload for estruturalmente inválido.
 */
export function validarIndiceCamadas(raw: unknown): IndiceCamadas | null {
  if (!ehObjeto(raw) || !ehObjeto(raw.camadas)) return null;
  const c = raw.camadas;
  const camadas: IndiceCamadas["camadas"] = {};

  if (ehObjeto(c.satelite)) {
    const base = validarBaseCamada(c.satelite);
    if (base) {
      const sat: CamadaSateliteIndice = {
        ...base,
        bbox_3857: validarBbox4(c.satelite.bbox_3857),
        quadros: validarQuadros(c.satelite.quadros, "satelite"),
      };
      camadas.satelite = sat;
    }
  }

  if (ehObjeto(c.radar)) {
    const base = validarBaseCamada(c.radar);
    if (base) {
      const cobRaw = strOuNull(c.radar.cobertura);
      const cobertura =
        cobRaw && validarNomeArquivoCamada("radar", cobRaw) ? cobRaw : null;
      const rad: CamadaRadarIndice = {
        ...base,
        bbox_3857: validarBbox4(c.radar.bbox_3857),
        cobertura,
        quadros: validarQuadros(c.radar.quadros, "radar"),
      };
      camadas.radar = rad;
    }
  }

  if (ehObjeto(c.vento)) {
    const base = validarBaseCamada(c.vento);
    if (base) {
      const ven: CamadaVentoIndice = {
        ...base,
        modelo: strOuNull(c.vento.modelo),
        rodada: strOuNull(c.vento.rodada),
        bbox_graus: validarBbox4(c.vento.bbox_graus),
        quadros: validarQuadros(c.vento.quadros, "vento"),
      };
      camadas.vento = ven;
    }
  }

  if (ehObjeto(c.avisos)) {
    const base = validarBaseCamada(c.avisos);
    if (base) {
      const total = numOuNull(c.avisos.total);
      const av: CamadaAvisosIndice = {
        ...base,
        total: total !== null && total >= 0 ? Math.trunc(total) : null,
      };
      camadas.avisos = av;
    }
  }

  return {
    gerado_em: strOuNull(raw.gerado_em),
    camadas,
  };
}

/**
 * Valida a grade real de vento/nuvens GFS (GET /api/camadas/vento/{arquivo}).
 */
export function validarGradeVento(raw: unknown): GradeVento | null {
  if (!ehObjeto(raw)) return null;
  const validade = strOuNull(raw.validade);
  const nx = numOuNull(raw.nx);
  const ny = numOuNull(raw.ny);
  const lon0 = numOuNull(raw.lon0);
  const lat0 = numOuNull(raw.lat0);
  const dlon = numOuNull(raw.dlon);
  const dlat = numOuNull(raw.dlat);

  if (
    !validade ||
    nx === null ||
    ny === null ||
    lon0 === null ||
    lat0 === null ||
    dlon === null ||
    dlat === null ||
    !Number.isInteger(nx) ||
    !Number.isInteger(ny) ||
    nx <= 0 ||
    ny <= 0 ||
    dlon === 0 ||
    dlat === 0
  ) {
    return null;
  }

  const total = nx * ny;
  if (!Array.isArray(raw.u10) || !Array.isArray(raw.v10)) return null;
  if (raw.u10.length !== total || raw.v10.length !== total) return null;

  const u10 = raw.u10.map((v) => numOuNull(v));
  const v10 = raw.v10.map((v) => numOuNull(v));
  const nuvens =
    Array.isArray(raw.nuvens) && raw.nuvens.length === total
      ? raw.nuvens.map((v) => numOuNull(v))
      : [];

  return {
    validade,
    rodada: strOuNull(raw.rodada),
    nx,
    ny,
    lon0,
    lat0,
    dlon,
    dlat,
    u10,
    v10,
    nuvens,
  };
}

function validarAnelCoordenadas(rawAnel: unknown): number[][] | null {
  if (!Array.isArray(rawAnel) || rawAnel.length < 4) return null;
  const pontos: number[][] = [];
  for (const pt of rawAnel) {
    if (!Array.isArray(pt) || pt.length < 2) return null;
    const lon = numOuNull(pt[0]);
    const lat = numOuNull(pt[1]);
    if (
      lon === null ||
      lat === null ||
      lon < -180 ||
      lon > 180 ||
      lat < -90 ||
      lat > 90
    ) {
      return null;
    }
    pontos.push([lon, lat]);
  }
  return pontos;
}

function validarPoligonoCoordenadas(rawPoly: unknown): number[][][] | null {
  if (!Array.isArray(rawPoly) || rawPoly.length === 0) return null;
  const aneis: number[][][] = [];
  for (const rawAnel of rawPoly) {
    const anel = validarAnelCoordenadas(rawAnel);
    if (!anel) return null;
    aneis.push(anel);
  }
  return aneis;
}

function validarPoligonoAviso(raw: unknown): PoligonoAvisoGeoJson | null {
  if (!ehObjeto(raw)) return null;
  if (raw.type === "Polygon") {
    const coords = validarPoligonoCoordenadas(raw.coordinates);
    return coords ? { type: "Polygon", coordinates: coords } : null;
  }
  if (raw.type === "MultiPolygon" && Array.isArray(raw.coordinates) && raw.coordinates.length > 0) {
    const polys: number[][][][] = [];
    for (const rawPoly of raw.coordinates) {
      const coords = validarPoligonoCoordenadas(rawPoly);
      if (!coords) return null;
      polys.push(coords);
    }
    return { type: "MultiPolygon", coordinates: polys };
  }
  return null;
}

/**
 * Normaliza o sentido dos anéis (RFC 7946 CCW -> convenção D3) para evitar pintar o planeta inteiro.
 */
export function normalizarPoligonoAvisoParaD3(
  poligono: PoligonoAvisoGeoJson
): PoligonoAvisoGeoJson {
  return normalizarGeometria(poligono) as PoligonoAvisoGeoJson;
}

function validarMovimentoAviso(raw: unknown): MovimentoAviso | null {
  if (!ehObjeto(raw)) return null;
  const direcao_graus = numOuNull(raw.direcao_graus);
  const velocidade_kmh = numOuNull(raw.velocidade_kmh);
  if (direcao_graus === null || velocidade_kmh === null) return null;
  return { direcao_graus, velocidade_kmh };
}

export function validarAvisosCamada(raw: unknown): AvisosCamadaPayload | null {
  if (!ehObjeto(raw) || !Array.isArray(raw.itens)) return null;
  const itens: AvisoCamada[] = [];
  for (const item of raw.itens) {
    if (!ehObjeto(item)) continue;
    const id = strOuNull(item.id);
    const fonte = strOuNull(item.fonte);
    if (!id || !fonte) continue;
    const evento = strOuNull(item.evento) ?? "Aviso sem título";
    const municipios: string[] = [];
    if (Array.isArray(item.municipios)) {
      for (const m of item.municipios) {
        const s = strOuNull(m);
        if (s) municipios.push(s);
      }
    }
    itens.push({
      id,
      fonte,
      evento,
      severidade: strOuNull(item.severidade),
      inicio: strOuNull(item.inicio),
      fim: strOuNull(item.fim),
      descricao: strOuNull(item.descricao),
      municipios,
      poligono: validarPoligonoAviso(item.poligono),
      movimento: validarMovimentoAviso(item.movimento),
    });
  }
  return {
    gerado_em: strOuNull(raw.gerado_em),
    itens,
  };
}

/**
 * Aviso vencido sai da exibição (contrato v3.4).
 * Se `fim` tiver ISO com fuso e estiver no passado, retorna true.
 */
export function avisoVencido(
  aviso: Pick<AvisoCamada, "fim">,
  agoraMs: number = Date.now()
): boolean {
  if (!aviso.fim) return false;
  const texto = aviso.fim.trim();
  if (!REGEX_FUSO_ISO.test(texto)) return true;
  const fimMs = Date.parse(texto);
  if (Number.isNaN(fimMs)) return true;
  return fimMs < agoraMs;
}

export function filtrarAvisosAtivos(
  itens: readonly AvisoCamada[],
  agoraMs: number = Date.now()
): AvisoCamada[] {
  return itens.filter((a) => !avisoVencido(a, agoraMs));
}

/**
 * Escolhe o índice inicial da linha do tempo:
 * - observado (satélite/radar): último quadro (mais recente).
 * - previsão (vento/nuvens GFS): quadro mais próximo de `agoraMs`.
 */
export function escolherIndiceQuadroInicial(
  quadros: readonly QuadroCamada[],
  tipo: "observado" | "previsao",
  agoraMs: number = Date.now()
): number {
  if (quadros.length === 0) return -1;
  if (tipo === "observado") {
    return quadros.length - 1;
  }

  let melhorIdx = 0;
  let menorDiff = Number.POSITIVE_INFINITY;
  for (let i = 0; i < quadros.length; i++) {
    const ts = Date.parse(quadros[i].horario);
    if (Number.isNaN(ts)) continue;
    const diff = Math.abs(ts - agoraMs);
    if (diff < menorDiff) {
      menorDiff = diff;
      melhorIdx = i;
    }
  }
  return melhorIdx;
}

/**
 * Formata horário do quadro em Brasília (America/Sao_Paulo) e calcula sua idade relativa.
 */
export function formatarHorarioBrasiliaEIdade(
  iso: string | null | undefined,
  agoraMs: number = Date.now()
): { horarioBrt: string; idadeTexto: string | null } | null {
  if (!iso) return null;
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return null;

  const dt = new Date(ts);
  let horarioBrt: string;
  try {
    horarioBrt = new Intl.DateTimeFormat("pt-BR", {
      timeZone: "America/Sao_Paulo",
      day: "2-digit",
      month: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).format(dt);
  } catch {
    horarioBrt = dt.toISOString().slice(0, 16).replace("T", " ");
  }

  const diffMin = Math.round((agoraMs - ts) / 60_000);
  let idadeTexto: string;
  if (Math.abs(diffMin) < 1) {
    idadeTexto = "agora";
  } else if (diffMin > 0) {
    if (diffMin < 60) {
      idadeTexto = `há ${diffMin} min`;
    } else {
      const h = Math.floor(diffMin / 60);
      const m = diffMin % 60;
      idadeTexto = m > 0 ? `há ${h} h ${m} min` : `há ${h} h`;
    }
  } else {
    const futuroMin = Math.abs(diffMin);
    if (futuroMin < 60) {
      idadeTexto = `em ${futuroMin} min`;
    } else {
      const h = Math.floor(futuroMin / 60);
      const m = futuroMin % 60;
      idadeTexto = m > 0 ? `em ${h} h ${m} min` : `em ${h} h`;
    }
  }

  return { horarioBrt: `${horarioBrt} (Brasília)`, idadeTexto };
}

/**
 * Converte componentes u (leste) e v (norte), em décimos de m/s, para vetor de tela:
 * - u > 0 (leste) -> dx > 0 (direita)
 * - v > 0 (norte) -> dy < 0 (para cima no canvas)
 */
export function vetorTelaVento(
  uDecimos: number,
  vDecimos: number
): { dx: number; dy: number; velocidadeKmh: number; direcaoParaGraus: number } {
  const uMs = uDecimos / 10;
  const vMs = vDecimos / 10;
  const speedMs = Math.hypot(uMs, vMs);
  const velocidadeKmh = speedMs * 3.6;
  // Azimute geográfico PARA ONDE o vento vai: 0° = Norte, 90° = Leste, 180° = Sul, 270° = Oeste
  const direcaoParaGraus = ((Math.atan2(uMs, vMs) * 180) / Math.PI + 360) % 360;
  return {
    dx: uMs,
    dy: vMs === 0 ? 0 : -vMs,
    velocidadeKmh,
    direcaoParaGraus,
  };
}

export interface LeituraPontoGradeVento {
  lon: number;
  lat: number;
  uMs: number | null;
  vMs: number | null;
  velocidadeKmh: number | null;
  direcaoParaGraus: number | null;
  nuvensPct: number | null;
}

/**
 * Consulta o ponto de grade REAL mais próximo (sem interpolar — Regra nº 1) para hover.
 */
export function consultarPontoGradeMaisProximo(
  grade: GradeVento,
  lon: number,
  lat: number
): LeituraPontoGradeVento | null {
  const ix = Math.round((lon - grade.lon0) / grade.dlon);
  const iy = Math.round((lat - grade.lat0) / grade.dlat);
  if (ix < 0 || ix >= grade.nx || iy < 0 || iy >= grade.ny) return null;

  const idx = iy * grade.nx + ix;
  const uDec = grade.u10[idx];
  const vDec = grade.v10[idx];
  const nuv = grade.nuvens.length > idx ? grade.nuvens[idx] : null;

  const pontoLon = grade.lon0 + ix * grade.dlon;
  const pontoLat = grade.lat0 + iy * grade.dlat;

  if (uDec === null || vDec === null) {
    return {
      lon: pontoLon,
      lat: pontoLat,
      uMs: uDec !== null ? uDec / 10 : null,
      vMs: vDec !== null ? vDec / 10 : null,
      velocidadeKmh: null,
      direcaoParaGraus: null,
      nuvensPct: nuv,
    };
  }

  const vet = vetorTelaVento(uDec, vDec);
  return {
    lon: pontoLon,
    lat: pontoLat,
    uMs: uDec / 10,
    vMs: vDec / 10,
    velocidadeKmh: vet.velocidadeKmh,
    direcaoParaGraus: vet.direcaoParaGraus,
    nuvensPct: nuv,
  };
}

/**
 * Interpolação bilinear EXCLUSIVA para desenho de partículas no canvas (exceção da v3.4).
 * Retorna vetor em coordenadas de tela: dx > 0 (direita/leste), dy < 0 (cima/norte).
 */
export function amostrarVentoDesenho(
  grade: GradeVento,
  lon: number,
  lat: number
): { dx: number; dy: number; speedMs: number } | null {
  const fx = (lon - grade.lon0) / grade.dlon;
  const fy = (lat - grade.lat0) / grade.dlat;
  const x0 = Math.floor(fx);
  const y0 = Math.floor(fy);
  const x1 = x0 + 1;
  const y1 = y0 + 1;

  if (x0 < 0 || x1 >= grade.nx || y0 < 0 || y1 >= grade.ny) return null;

  const i00 = y0 * grade.nx + x0;
  const i10 = y0 * grade.nx + x1;
  const i01 = y1 * grade.nx + x0;
  const i11 = y1 * grade.nx + x1;

  const u00 = grade.u10[i00];
  const u10 = grade.u10[i10];
  const u01 = grade.u10[i01];
  const u11 = grade.u10[i11];
  const v00 = grade.v10[i00];
  const v10 = grade.v10[i10];
  const v01 = grade.v10[i01];
  const v11 = grade.v10[i11];

  if (
    u00 === null ||
    u10 === null ||
    u01 === null ||
    u11 === null ||
    v00 === null ||
    v10 === null ||
    v01 === null ||
    v11 === null
  ) {
    return null;
  }

  const tx = fx - x0;
  const ty = fy - y0;
  const u =
    (u00 * (1 - tx) + u10 * tx) * (1 - ty) +
    (u01 * (1 - tx) + u11 * tx) * ty;
  const v =
    (v00 * (1 - tx) + v10 * tx) * (1 - ty) +
    (v01 * (1 - tx) + v11 * tx) * ty;

  const uMs = u / 10;
  const vMs = v / 10;
  return {
    dx: uMs,
    dy: vMs === 0 ? 0 : -vMs,
    speedMs: Math.hypot(uMs, vMs),
  };
}

/**
 * Interpolação bilinear EXCLUSIVA para desenho suave da cobertura de nuvens previstas GFS 0,5°.
 * Nunca usada em textos ou tooltips (que consultam o ponto real mais próximo via consultarPontoGradeMaisProximo).
 */
export function amostrarNuvensDesenho(
  grade: GradeVento,
  lon: number,
  lat: number
): number | null {
  if (grade.nuvens.length < grade.nx * grade.ny) return null;
  const fx = (lon - grade.lon0) / grade.dlon;
  const fy = (lat - grade.lat0) / grade.dlat;
  const x0 = Math.floor(fx);
  const y0 = Math.floor(fy);
  const x1 = x0 + 1;
  const y1 = y0 + 1;

  if (x0 < 0 || x1 >= grade.nx || y0 < 0 || y1 >= grade.ny) return null;

  const n00 = grade.nuvens[y0 * grade.nx + x0];
  const n10 = grade.nuvens[y0 * grade.nx + x1];
  const n01 = grade.nuvens[y1 * grade.nx + x0];
  const n11 = grade.nuvens[y1 * grade.nx + x1];

  if (n00 === null || n10 === null || n01 === null || n11 === null) {
    return null;
  }

  const tx = fx - x0;
  const ty = fy - y0;
  const val =
    (n00 * (1 - tx) + n10 * tx) * (1 - ty) +
    (n01 * (1 - tx) + n11 * tx) * ty;
  return Math.max(0, Math.min(100, val));
}

export interface ResumoEstadoCamada {
  disponivel: boolean;
  atrasada: boolean;
  motivo: string | null;
}

/**
 * Avalia se uma camada está disponível para ativação na tela.
 * Rota ausente, índice vazio, estado "indisponivel" ou zero quadros -> desligada com motivo.
 */
export function resumoEstadoCamada(
  camada: CamadaBaseIndice | undefined,
  temConteudo: boolean
): ResumoEstadoCamada {
  if (!camada) {
    return {
      disponivel: false,
      atrasada: false,
      motivo: "Camada ainda não disponível no servidor.",
    };
  }
  if (camada.estado === "indisponivel" || !temConteudo) {
    return {
      disponivel: false,
      atrasada: false,
      motivo: camada.motivo ?? "Sem quadros utilizáveis no momento.",
    };
  }
  return {
    disponivel: true,
    atrasada: camada.estado === "atrasado",
    motivo: camada.motivo,
  };
}

/**
 * Reconcilia o quadro selecionado pelo horário após atualização periódica do índice.
 * Mantém o mesmo horário se ainda existir; caso contrário escolhe o quadro inicial válido.
 */
export function reconciliarQuadroPorHorario(
  quadros: readonly QuadroCamada[],
  horarioAnterior: string | null,
  tipo: "observado" | "previsao",
  agoraMs: number = Date.now()
): { indice: number; horario: string | null } {
  if (quadros.length === 0) {
    return { indice: 0, horario: null };
  }
  if (horarioAnterior) {
    const idxEncontrado = quadros.findIndex((q) => q.horario === horarioAnterior);
    if (idxEncontrado >= 0) {
      return { indice: idxEncontrado, horario: quadros[idxEncontrado].horario };
    }
  }
  const idx = Math.max(0, escolherIndiceQuadroInicial(quadros, tipo, agoraMs));
  return { indice: idx, horario: quadros[idx]?.horario ?? null };
}

/**
 * Formata o rótulo de início do aviso: se ainda não começou, "Começa 02/12, 10:00"
 * (horário de Brasília); senão, "Início: ...".
 */
export function rotuloInicioAviso(
  inicioIso: string | null | undefined,
  agoraMs: number = Date.now()
): string {
  const fmt = formatarHorarioBrasiliaEIdade(inicioIso, agoraMs);
  if (!fmt || !inicioIso) return "Início: —";
  const ts = Date.parse(inicioIso);
  if (!Number.isNaN(ts) && ts > agoraMs) {
    return `Começa ${fmt.horarioBrt.replace(/^(\d{2}\/\d{2}),?\s+/, "$1, ")}`;
  }
  return `Início: ${fmt.horarioBrt}`;
}

/**
 * Um aviso só está ATIVO depois do início. Sem início informado (ou ilegível)
 * não há como afirmar que ainda vai começar, então conta como já começado.
 */
export function avisoJaComecou(
  aviso: Pick<AvisoCamada, "inicio">,
  agoraMs: number = Date.now()
): boolean {
  if (!aviso.inicio) return true;
  const ts = Date.parse(aviso.inicio);
  if (Number.isNaN(ts)) return true;
  return ts <= agoraMs;
}

/**
 * Separa avisos não vencidos em "ativos" (já começaram) e "programados" (começam
 * depois, ordenados pelo início). Nenhum aviso é descartado.
 */
export function separarAvisosPorInicio(
  avisos: readonly AvisoCamada[],
  agoraMs: number = Date.now()
): { ativos: AvisoCamada[]; programados: AvisoCamada[] } {
  const ativos: AvisoCamada[] = [];
  const programados: AvisoCamada[] = [];
  for (const a of avisos) {
    (avisoJaComecou(a, agoraMs) ? ativos : programados).push(a);
  }
  programados.sort((a, b) => Date.parse(a.inicio ?? "") - Date.parse(b.inicio ?? ""));
  return { ativos, programados };
}

/**
 * Contagem exibida no botão "Avisos (N)".
 * Depois que a lista real é carregada e filtrada por vencimento no cliente,
 * usa a contagem vigente para que o botão nunca contradiga o cabeçalho da lista
 * (por exemplo, quando SIGMETs vencem entre duas coletas do índice).
 */
export function totalAvisosExibido(
  camadaAtiva: string,
  estadoAvisos: "ocioso" | "carregando" | "pronto" | "erro",
  totalVigentes: number,
  totalIndice: number | null | undefined
): number | null {
  if (camadaAtiva === "avisos" && estadoAvisos === "pronto") {
    return totalVigentes;
  }
  return typeof totalIndice === "number" ? totalIndice : null;
}

/**
 * Converte coordenadas do viewBox do SVG para pixels no canvas alinhado ao mesmo viewBox.
 */
export function transformarSvgParaCanvas(
  xSvg: number,
  ySvg: number,
  viewBoxBounds: RetanguloMapa,
  canvasWidth: number,
  canvasHeight: number
): [number, number] {
  const sx = canvasWidth / viewBoxBounds.width;
  const sy = canvasHeight / viewBoxBounds.height;
  return [(xSvg - viewBoxBounds.x) * sx, (ySvg - viewBoxBounds.y) * sy];
}

/**
 * Converte pixels no canvas alinhado de volta para coordenadas do viewBox do SVG.
 */
export function transformarCanvasParaSvg(
  xCanvas: number,
  yCanvas: number,
  viewBoxBounds: RetanguloMapa,
  canvasWidth: number,
  canvasHeight: number
): [number, number] {
  const sx = viewBoxBounds.width / canvasWidth;
  const sy = viewBoxBounds.height / canvasHeight;
  return [viewBoxBounds.x + xCanvas * sx, viewBoxBounds.y + yCanvas * sy];
}

/**
 * Converte [lon, lat] em graus (EPSG:4326) para Web Mercator (EPSG:3857, metros).
 */
export function converterLonLatPara3857(
  lon: number,
  lat: number
): [number, number] {
  const x = (lon / 180) * EARTH_HALF_CIRCUMFERENCE_M;
  const latClamped = Math.max(-85.05112878, Math.min(85.05112878, lat));
  const y =
    (Math.log(Math.tan(((90 + latClamped) * Math.PI) / 360)) / Math.PI) *
    EARTH_HALF_CIRCUMFERENCE_M;
  return [x, y];
}

/**
 * Mapeia [lon, lat] para coordenadas de pixel [px, py] dentro de uma imagem em EPSG:3857.
 */
export function lonLatParaPixelBbox3857(
  lon: number,
  lat: number,
  bbox3857: readonly [number, number, number, number],
  larguraPx: number,
  alturaPx: number
): [number, number] | null {
  const [xmin, ymin, xmax, ymax] = bbox3857;
  if (xmax <= xmin || ymax <= ymin) return null;
  const [mx, my] = converterLonLatPara3857(lon, lat);
  const px = Math.round(((mx - xmin) / (xmax - xmin)) * (larguraPx - 1));
  const py = Math.round(((ymax - my) / (ymax - ymin)) * (alturaPx - 1));
  if (px < 0 || px >= larguraPx || py < 0 || py >= alturaPx) return null;
  return [px, py];
}

const LIMITE_ATRASO_SATELITE_MS = 60 * 60 * 1000;
const LIMITE_ATRASO_RADAR_MS = 30 * 60 * 1000;
const LIMITE_ATRASO_VENTO_MS = 11 * 60 * 60 * 1000;
const LIMITE_ATRASO_AVISOS_MS = 45 * 60 * 1000;

/**
 * Reavalia a idade da camada no cliente pelos limites do contrato v3.4:
 * satélite > 60 min, radar > 30 min, vento (rodada) > 11 h, avisos > 45 min.
 * Impede que um índice parado continue marcando "ok".
 */
export function estadoEfetivoCamada(
  tipo: "satelite" | "radar" | "vento" | "avisos",
  camada:
    | CamadaSateliteIndice
    | CamadaRadarIndice
    | CamadaVentoIndice
    | CamadaAvisosIndice
    | undefined,
  agoraMs: number = Date.now()
): { estado: EstadoCamada; motivo: string | null } {
  if (!camada) {
    return { estado: "indisponivel", motivo: "Camada indisponível no momento." };
  }
  if (camada.estado === "indisponivel") {
    return { estado: "indisponivel", motivo: camada.motivo };
  }

  let refIso: string | null = camada.atualizado_em;
  let limiteMs = LIMITE_ATRASO_AVISOS_MS;
  let rotulo = "Última atualização";

  if (tipo === "satelite") {
    const quadros = (camada as CamadaSateliteIndice).quadros;
    refIso = quadros.length > 0 ? quadros[quadros.length - 1].horario : camada.atualizado_em;
    limiteMs = LIMITE_ATRASO_SATELITE_MS;
    rotulo = "Último quadro";
  } else if (tipo === "radar") {
    const quadros = (camada as CamadaRadarIndice).quadros;
    refIso = quadros.length > 0 ? quadros[quadros.length - 1].horario : camada.atualizado_em;
    limiteMs = LIMITE_ATRASO_RADAR_MS;
    rotulo = "Último quadro";
  } else if (tipo === "vento") {
    refIso = (camada as CamadaVentoIndice).rodada ?? camada.atualizado_em;
    limiteMs = LIMITE_ATRASO_VENTO_MS;
    rotulo = "Rodada";
  }

  if (refIso && REGEX_FUSO_ISO.test(refIso.trim())) {
    const ts = Date.parse(refIso);
    if (!Number.isNaN(ts) && agoraMs - ts > limiteMs) {
      const min = Math.round((agoraMs - ts) / 60_000);
      const idade = min >= 60 ? `${Math.floor(min / 60)} h` : `${min} min`;
      return {
        estado: "atrasado",
        motivo: camada.motivo ?? `${rotulo} há ${idade}`,
      };
    }
  }

  return { estado: camada.estado, motivo: camada.motivo };
}

const QUALIFICADORES_SIGMET_OACI: Record<string, string> = {
  EMBD: "embutida em nuvens",
  FRQ: "frequente",
  ISOL: "isolada",
  OCNL: "ocasional",
  OBSC: "obscurecida",
  SEV: "severa",
};

/**
 * Traduz qualificadores meteorológicos OACI (Anexo 3) usados em SIGMETs.
 * Código desconhecido é retornado exatamente como veio.
 */
export function traduzirQualificadorSigmet(
  codigo: string | null | undefined
): string | null {
  if (!codigo) return null;
  const limpo = codigo.trim();
  if (!limpo) return null;
  return QUALIFICADORES_SIGMET_OACI[limpo.toUpperCase()] ?? limpo;
}

/**
 * Remove o sufixo entre colchetes do título de SIGMET (ex.: "Tempestade (TS) [EMBD]" -> "Tempestade (TS)").
 */
export function formatarTituloAviso(
  aviso: Pick<AvisoCamada, "fonte" | "evento">
): string {
  if (aviso.fonte.toLowerCase() === "sigmet") {
    const semColchete = aviso.evento.replace(/\s*\[[^\]]+\]\s*$/, "").trim();
    return semColchete || aviso.evento;
  }
  return aviso.evento;
}

function capitalizarNomeFir(bruto: string): string {
  const limpo = bruto.trim().replace(/\s+/g, " ");
  if (limpo.toUpperCase() === "AMAZONICA") return "Amazônica";
  if (limpo.toUpperCase() === "BRASILIA") return "Brasília";
  if (limpo.toUpperCase() === "ATLANTICO") return "Atlântico";
  return limpo
    .toLowerCase()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

/**
 * Extrai a região/FIR real do aviso a partir de `descricao` ou `id` (sem inventar).
 */
export function extrairLocalAviso(
  aviso: Pick<AvisoCamada, "id" | "fonte" | "descricao" | "municipios">
): string | null {
  if (aviso.fonte.toLowerCase() === "sigmet") {
    if (aviso.descricao) {
      const m = /\b(SB[A-Z]{2})\s+([A-ZÀ-Ú][A-ZÀ-Ú\s]{1,24}?)\s+FIR\b/.exec(
        aviso.descricao
      );
      if (m) {
        return `FIR ${capitalizarNomeFir(m[2])} (${m[1]})`;
      }
    }
    const mId = /^sigmet:([A-Z]{4}):/i.exec(aviso.id);
    if (mId) {
      return `FIR ${mId[1].toUpperCase()}`;
    }
    return null;
  }
  if (aviso.municipios.length > 0) {
    return `${aviso.municipios.length} município${aviso.municipios.length > 1 ? "s" : ""}`;
  }
  return null;
}

export interface MotivoCamadaFormatado {
  resumo: string;
  detalheTecnico: string | null;
}

const REGEX_MOTIVO_TECNICO =
  /https?:\/\/|remote end closed|timed out|timeout|urlerror|http\s+\d{3}|connection|exception|errno|socket|ssl|traceback/i;

const REGEX_AVISO_FALHA_INMET = /^falha no inmet\b/i;
const REGEX_AVISO_FALHA_SIGMET = /^falha no sigmet\b/i;
const REGEX_AVISO_AMBOS_INDISP =
  /^(?:última consulta há [^;]+;\s*)?inmet e sigmet indisponíveis\b/i;

/**
 * Separa motivos técnicos/em inglês (e falhas estruturadas de avisos) em uma mensagem curta em português
 * + detalhe técnico recolhível. Textos em português sem marca técnica (mesmo longos) e atrasos por idade
 * são preservados inteiros sem virar "falha temporária".
 */
export function formatarMotivoCamada(
  tipo: "satelite" | "radar" | "vento" | "avisos",
  motivo: string | null | undefined
): MotivoCamadaFormatado | null {
  if (!motivo || !motivo.trim()) return null;
  const limpo = motivo.trim();

  if (tipo === "avisos") {
    if (REGEX_AVISO_FALHA_INMET.test(limpo)) {
      if (/inmet ainda nunca foi consultado/i.test(limpo)) {
        return {
          resumo: "INMET sem resposta: mostrando só avisos para aviação",
          detalheTecnico: limpo,
        };
      }
      if (/mantidos\s+[1-9]\d*\s+do\s+inmet/i.test(limpo)) {
        return {
          resumo: "INMET sem resposta: avisos do INMET podem estar velhos",
          detalheTecnico: limpo,
        };
      }
      return {
        resumo: "INMET sem resposta: avisos do INMET podem estar velhos",
        detalheTecnico: limpo,
      };
    }

    if (REGEX_AVISO_FALHA_SIGMET.test(limpo)) {
      return {
        resumo: "SIGMET sem resposta: avisos do INMET atualizados",
        detalheTecnico: limpo,
      };
    }

    if (REGEX_AVISO_AMBOS_INDISP.test(limpo)) {
      const temHistorico = /mantidos vigentes anteriores/i.test(limpo);
      return {
        resumo: temHistorico
          ? "INMET e SIGMET sem resposta: avisos podem estar velhos"
          : "INMET e SIGMET sem resposta: sem avisos disponíveis para consulta",
        detalheTecnico: limpo,
      };
    }
  }

  const ehTecnico = REGEX_MOTIVO_TECNICO.test(limpo);
  if (!ehTecnico) {
    return { resumo: limpo, detalheTecnico: null };
  }

  if (tipo === "avisos") {
    return {
      resumo: "Consulta de avisos incompleta",
      detalheTecnico: limpo,
    };
  }

  return {
    resumo: "Falha temporária ao consultar a fonte",
    detalheTecnico: limpo,
  };
}

/**
 * Indica se a camada de avisos está parcial (ex.: INMET fora, apenas SIGMET).
 */
export function avisosEstaoParciais(
  camada: CamadaAvisosIndice | undefined
): boolean {
  if (!camada) return false;
  if (camada.estado !== "atrasado") return false;
  const low = (camada.motivo ?? "").toLowerCase();
  return low.includes("inmet") || low.includes("sigmet") || low.includes("parcial");
}
