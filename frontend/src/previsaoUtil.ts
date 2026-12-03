import type {
  DiaPrevisao,
  EstadoPeriodoHoje,
  HoraPrevisao,
  ItemPrevisaoCapital,
  Mesorregiao,
  MetricaPrevisaoMapa,
  NomePeriodoHoje,
  PeriodoHoje,
  PrevisaoCapitaisPayload,
  PrevisaoCptecDia,
  PrevisaoHoje,
  PrevisaoSemana,
  RespostaPrevisaoMunicipio,
  ResultadoBuscaCidade,
} from "./tipos";
import { COR_SEM_DADO, corPorChuva, corPorTemperatura, formatarNumero } from "./util";

function ehObjeto(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function numOuNull(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function strOuNull(v: unknown): string | null {
  return typeof v === "string" && v.trim().length > 0 ? v.trim() : null;
}

function boolComPadrao(v: unknown, padrao: boolean): boolean {
  return typeof v === "boolean" ? v : padrao;
}

function boolOuNull(v: unknown): boolean | null {
  return typeof v === "boolean" ? v : null;
}

function validarCptecDia(raw: unknown): PrevisaoCptecDia | null {
  if (!ehObjeto(raw)) return null;
  const condicao = strOuNull(raw.condicao);
  const min = numOuNull(raw.min);
  const max = numOuNull(raw.max);
  if (condicao === null && min === null && max === null) return null;
  return { condicao, min, max };
}

function validarDia(raw: unknown): DiaPrevisao | null {
  if (!ehObjeto(raw)) return null;
  const data = strOuNull(raw.data);
  if (!data || !/^\d{4}-\d{2}-\d{2}$/.test(data)) return null;
  return {
    data,
    parcial: boolComPadrao(raw.parcial, false),
    resolucao_h: numOuNull(raw.resolucao_h),
    aproximado: boolComPadrao(raw.aproximado, false),
    min: numOuNull(raw.min),
    max: numOuNull(raw.max),
    chuva_mm: numOuNull(raw.chuva_mm),
    vento_max_kmh: numOuNull(raw.vento_max_kmh),
    umidade_media: numOuNull(raw.umidade_media),
    nuvens_pct: numOuNull(raw.nuvens_pct),
    condicao: strOuNull(raw.condicao),
    trovoada: boolOuNull(raw.trovoada),
    cptec: validarCptecDia(raw.cptec),
  };
}

function validarHora(raw: unknown): HoraPrevisao | null {
  if (!ehObjeto(raw)) return null;
  const hora = strOuNull(raw.hora);
  if (!hora) return null;
  return {
    hora,
    temperatura: numOuNull(raw.temperatura),
    chuva_mm: numOuNull(raw.chuva_mm),
    vento_kmh: numOuNull(raw.vento_kmh),
    direcao_graus: numOuNull(raw.direcao_graus),
    nuvens_pct: numOuNull(raw.nuvens_pct),
    condicao: strOuNull(raw.condicao),
  };
}

const ORDEM_PERIODOS_HOJE: readonly NomePeriodoHoje[] = [
  "madrugada",
  "manha",
  "tarde",
  "noite",
];

const ESTADOS_PERIODO_VALIDOS: ReadonlySet<string> = new Set([
  "passado",
  "atual",
  "futuro",
]);

function ehNomePeriodoValido(v: unknown): v is NomePeriodoHoje {
  return (
    v === "madrugada" || v === "manha" || v === "tarde" || v === "noite"
  );
}

function ehEstadoPeriodoValido(v: unknown): v is EstadoPeriodoHoje {
  return typeof v === "string" && ESTADOS_PERIODO_VALIDOS.has(v);
}

function intNoIntervalo(v: unknown, min: number, max: number): number | null {
  if (typeof v !== "number" || !Number.isInteger(v)) return null;
  if (v < min || v > max) return null;
  return v;
}

export function validarPeriodoHoje(raw: unknown): PeriodoHoje | null {
  if (!ehObjeto(raw)) return null;
  if (!ehNomePeriodoValido(raw.nome)) return null;
  if (!ehEstadoPeriodoValido(raw.estado)) return null;

  const inicio_h = intNoIntervalo(raw.inicio_h, 0, 23);
  const fim_h = intNoIntervalo(raw.fim_h, 1, 24);
  const cobertura_h = intNoIntervalo(raw.cobertura_h, 0, 6);
  if (inicio_h === null || fim_h === null || fim_h <= inicio_h || cobertura_h === null) {
    return null;
  }

  // Regra v3.6: com menos de 3 horas no período, os valores do período são null
  const semDadosSuficientes = cobertura_h < 3;

  return {
    nome: raw.nome,
    inicio_h,
    fim_h,
    estado: raw.estado,
    cobertura_h,
    min: semDadosSuficientes ? null : numOuNull(raw.min),
    max: semDadosSuficientes ? null : numOuNull(raw.max),
    chuva_mm: semDadosSuficientes ? null : numOuNull(raw.chuva_mm),
    vento_max_kmh: semDadosSuficientes ? null : numOuNull(raw.vento_max_kmh),
    condicao: semDadosSuficientes ? null : strOuNull(raw.condicao),
  };
}

/**
 * Valida o campo opcional `previsao.hoje` (v3.6) em tempo de execução.
 * Retorna `null` se ausente, inválido ou com cobertura_h <= 0, sem invalidar `PrevisaoSemana`.
 */
export function validarPrevisaoHoje(raw: unknown): PrevisaoHoje | null {
  if (!ehObjeto(raw)) return null;
  const data = strOuNull(raw.data);
  if (!data || parseDataCalendarioUtcMs(data) === null) return null;

  const cobertura_h = intNoIntervalo(raw.cobertura_h, 0, 24);
  if (cobertura_h === null || cobertura_h <= 0) return null;

  const completo =
    typeof raw.completo === "boolean"
      ? raw.completo && cobertura_h === 24
      : cobertura_h === 24;

  const porNome = new Map<NomePeriodoHoje, PeriodoHoje>();
  if (Array.isArray(raw.periodos)) {
    for (const item of raw.periodos) {
      const valido = validarPeriodoHoje(item);
      if (valido && !porNome.has(valido.nome)) {
        porNome.set(valido.nome, valido);
      }
    }
  }

  const periodos: PeriodoHoje[] = [];
  for (const nome of ORDEM_PERIODOS_HOJE) {
    const p = porNome.get(nome);
    if (p) periodos.push(p);
  }

  return {
    data,
    completo,
    cobertura_h,
    min: numOuNull(raw.min),
    max: numOuNull(raw.max),
    chuva_mm: numOuNull(raw.chuva_mm),
    chuva_restante_mm: numOuNull(raw.chuva_restante_mm),
    vento_max_kmh: numOuNull(raw.vento_max_kmh),
    condicao: strOuNull(raw.condicao),
    trovoada: boolOuNull(raw.trovoada),
    periodos,
  };
}

/**
 * Valida o objeto previsao (na raiz, conforme Detalhes fixados da v3.5;
 * também aceita aninhado em `.previsao` se vier de capitais.json).
 * Nunca inventa fuso, lat/lon ou trovoada por padrão.
 */
export function validarPrevisaoSemana(raw: unknown): PrevisaoSemana | null {
  if (!ehObjeto(raw)) return null;
  const alvo = ehObjeto(raw.previsao) ? raw.previsao : raw;
  if (!Array.isArray(alvo.dias)) return null;

  const dias: DiaPrevisao[] = [];
  for (const d of alvo.dias) {
    const valido = validarDia(d);
    if (valido) dias.push(valido);
  }
  if (dias.length === 0) return null;

  const horas: HoraPrevisao[] = [];
  if (Array.isArray(alvo.horas)) {
    for (const h of alvo.horas) {
      const valida = validarHora(h);
      if (valida) horas.push(valida);
    }
  }

  const fontes: string[] = [];
  if (Array.isArray(alvo.fontes)) {
    for (const f of alvo.fontes) {
      if (typeof f === "string" && f.trim().length > 0) {
        fontes.push(f.trim());
      }
    }
  }

  return {
    fuso: strOuNull(alvo.fuso),
    atualizado_em: strOuNull(alvo.atualizado_em),
    valido_ate: strOuNull(alvo.valido_ate),
    desatualizado: boolComPadrao(alvo.desatualizado, false),
    fontes,
    dias,
    horas,
    hoje: validarPrevisaoHoje(alvo.hoje),
  };
}

export function validarPrevisaoCapitais(
  raw: unknown
): PrevisaoCapitaisPayload | null {
  if (!ehObjeto(raw) || !Array.isArray(raw.itens)) return null;

  const itens: ItemPrevisaoCapital[] = [];
  for (const item of raw.itens) {
    if (!ehObjeto(item)) continue;
    const uf = strOuNull(item.uf);
    const nome = strOuNull(item.nome);
    if (!uf || !nome) continue;
    itens.push({
      uf: uf.toUpperCase(),
      nome,
      lat: numOuNull(item.lat),
      lon: numOuNull(item.lon),
      previsao: validarPrevisaoSemana(item.previsao),
    });
  }

  return {
    gerado_em: strOuNull(raw.gerado_em),
    itens,
  };
}

export function validarBuscaCidades(
  raw: unknown
): ResultadoBuscaCidade[] | null {
  if (!ehObjeto(raw) || !Array.isArray(raw.itens)) return null;
  const itens: ResultadoBuscaCidade[] = [];
  for (const item of raw.itens) {
    if (!ehObjeto(item)) continue;
    const id = strOuNull(item.id);
    const nome = strOuNull(item.nome);
    const uf = strOuNull(item.uf);
    if (!id || !nome || !uf) continue;
    itens.push({ id, nome, uf: uf.toUpperCase() });
  }
  return itens;
}

const REGEX_FUSO_ISO = /(?:Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Detalhes fixados v3.5: `valido_ate` em ISO 8601 com fuso explícito (como no Rust);
 * ausente, sem fuso ou ilegível = vencido.
 */
export function previsaoVencida(
  validoAte: string | null | undefined,
  agoraMs: number = Date.now()
): boolean {
  if (!validoAte) return true;
  const texto = validoAte.trim();
  if (!REGEX_FUSO_ISO.test(texto)) return true;
  const ms = Date.parse(texto);
  if (Number.isNaN(ms)) return true;
  return ms < agoraMs;
}

/**
 * Converte header Retry-After (segundos) para intervalo seguro entre 5 e 120 s.
 */
export function parseRetryAfterSeg(
  headerValue: string | null,
  padraoSeg = 30
): number {
  if (!headerValue) return padraoSeg;
  const num = Number.parseInt(headerValue.trim(), 10);
  if (!Number.isFinite(num) || num <= 0) return padraoSeg;
  return Math.max(5, Math.min(120, num));
}

const ROTULOS_FUSO: Record<string, string> = {
  "America/Sao_Paulo": "horário de Brasília",
  "America/Bahia": "horário de Brasília",
  "America/Fortaleza": "horário de Brasília",
  "America/Recife": "horário de Brasília",
  "America/Maceio": "horário de Brasília",
  "America/Belem": "horário de Brasília",
  "America/Araguaina": "horário de Brasília",
  "America/Santarem": "horário de Brasília",
  "America/Manaus": "horário de Manaus",
  "America/Cuiaba": "horário de Cuiabá",
  "America/Campo_Grande": "horário de Campo Grande",
  "America/Porto_Velho": "horário de Porto Velho",
  "America/Boa_Vista": "horário de Boa Vista",
  "America/Rio_Branco": "horário do Acre",
  "America/Eirunepe": "horário do Acre",
  "America/Noronha": "horário de Fernando de Noronha",
};

export function rotuloFusoHorario(fuso: string | null | undefined): string | null {
  if (!fuso) return null;
  const conhecido = ROTULOS_FUSO[fuso];
  if (conhecido) return conhecido;
  const ultimaParte = fuso.split("/").pop();
  if (!ultimaParte) return null;
  return `horário de ${ultimaParte.replace(/_/g, " ")}`;
}

const NOMES_DIAS_CURTOS = [
  "domingo",
  "segunda",
  "terça",
  "quarta",
  "quinta",
  "sexta",
  "sábado",
] as const;

const NOMES_DIAS_ABREV = [
  "Dom",
  "Seg",
  "Ter",
  "Qua",
  "Qui",
  "Sex",
  "Sáb",
] as const;

function indiceDiaSemana(dataIso: string): number | null {
  const partes = dataIso.split("-");
  if (partes.length !== 3) return null;
  const ano = Number(partes[0]);
  const mes = Number(partes[1]);
  const dia = Number(partes[2]);
  if (!Number.isInteger(ano) || !Number.isInteger(mes) || !Number.isInteger(dia)) {
    return null;
  }
  const dt = new Date(Date.UTC(ano, mes - 1, dia, 12, 0, 0));
  return Number.isNaN(dt.getTime()) ? null : dt.getUTCDay();
}

function nomeDiaPorExtenso(dataIso: string): string {
  const idx = indiceDiaSemana(dataIso);
  return idx !== null
    ? NOMES_DIAS_CURTOS[idx]
    : `${dataIso.slice(8, 10)}/${dataIso.slice(5, 7)}`;
}

export function formatarDiaSemanaCurto(
  dataIso: string,
  index: number,
  parcial: boolean
): string {
  if (index === 0 && parcial) return "Hoje";
  const idx = indiceDiaSemana(dataIso);
  const diaMes = `${dataIso.slice(8, 10)}/${dataIso.slice(5, 7)}`;
  if (idx === null) return diaMes;
  return `${NOMES_DIAS_ABREV[idx]}, ${diaMes}`;
}

export function formatarHoraCurta(iso: string): string {
  const m = /T(\d{2}:\d{2})/.exec(iso);
  if (m) return m[1];
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
}

export function horasDoDia(
  horas: readonly HoraPrevisao[],
  dataIso: string
): HoraPrevisao[] {
  return horas.filter((h) => h.hora.startsWith(dataIso));
}

const LIMIAR_CHUVA_FRASE_MM = 1;
const UM_DIA_MS = 24 * 60 * 60 * 1000;

function parseDataCalendarioUtcMs(dataIso: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dataIso);
  if (!m) return null;
  const ano = Number(m[1]);
  const mes = Number(m[2]);
  const dia = Number(m[3]);
  const ms = Date.UTC(ano, mes - 1, dia);
  const dt = new Date(ms);
  if (
    dt.getUTCFullYear() !== ano ||
    dt.getUTCMonth() !== mes - 1 ||
    dt.getUTCDate() !== dia
  ) {
    return null;
  }
  return ms;
}

export function diasCalendarioConsecutivos(
  dataA: string,
  dataB: string
): boolean {
  const msA = parseDataCalendarioUtcMs(dataA);
  const msB = parseDataCalendarioUtcMs(dataB);
  if (msA === null || msB === null) return false;
  return msB - msA === UM_DIA_MS;
}

function temChuvaNoDia(d: DiaPrevisao): boolean {
  return typeof d.chuva_mm === "number" && d.chuva_mm >= LIMIAR_CHUVA_FRASE_MM;
}

/**
 * Função pura: gera frase-resumo apenas a partir dos dados presentes.
 * Regras:
 * 1. Limiar de chuva = 1 mm (igual ao ícone).
 * 2. Escolhe o evento mais próximo cronologicamente (chuva amanhã não é escondida por trovoada no sábado).
 * 3. "a partir de" só se chover em dias consecutivos NO CALENDÁRIO e sem lacuna (chuva_mm === null ou dia pulado) antes.
 * 4. "Sem chuva significativa" para os próximos dias só se TODOS os dias exibidos forem consecutivos no calendário
 *    e tiverem chuva_mm < 1; se só um prefixo contínuo no calendário tiver dado < 1, informa "até <dia>".
 */
export function gerarFraseResumoSemana(
  dias: readonly DiaPrevisao[]
): string | null {
  if (dias.length === 0) return null;

  let houveLacunaAntes = false;

  for (let i = 0; i < dias.length; i++) {
    const d = dias[i];
    if (i > 0 && !diasCalendarioConsecutivos(dias[i - 1].data, d.data)) {
      houveLacunaAntes = true;
    }

    const ehTrovoada = d.trovoada === true;
    const ehChuva = temChuvaNoDia(d);

    if (ehTrovoada || ehChuva) {
      const proximo = dias[i + 1];
      const seguidoNoCalendario = Boolean(
        proximo &&
          diasCalendarioConsecutivos(d.data, proximo.data) &&
          (proximo.trovoada === true || temChuvaNoDia(proximo))
      );

      if (i === 0 && d.parcial) {
        if (ehTrovoada) {
          return "Previsão de trovoada ainda hoje";
        }
        return seguidoNoCalendario
          ? "Chuva prevista a partir de hoje"
          : "Chuva prevista ainda hoje";
      }

      const nome = nomeDiaPorExtenso(d.data);
      if (ehTrovoada) {
        return `Previsão de trovoada para ${nome}`;
      }
      if (seguidoNoCalendario && !houveLacunaAntes) {
        return `Chuva prevista a partir de ${nome}`;
      }
      return `Chuva prevista para ${nome}`;
    }

    if (typeof d.chuva_mm !== "number") {
      houveLacunaAntes = true;
    }
  }

  // Sem eventos de chuva/trovoada: verificar sequência contínua no calendário com chuva_mm < 1
  const todosConsecutivos =
    dias.length >= 2 &&
    dias.every(
      (d, idx) => idx === 0 || diasCalendarioConsecutivos(dias[idx - 1].data, d.data)
    );
  const todosSemChuva = dias.every(
    (d) => typeof d.chuva_mm === "number" && d.chuva_mm < LIMIAR_CHUVA_FRASE_MM
  );

  if (todosConsecutivos && todosSemChuva) {
    return "Sem chuva significativa prevista para os próximos dias";
  }

  // Prefixo inicial contínuo no calendário (>= 2 dias) com chuva_mm < 1
  let prefixoSeco = 0;
  for (let i = 0; i < dias.length; i++) {
    const d = dias[i];
    if (i > 0 && !diasCalendarioConsecutivos(dias[i - 1].data, d.data)) {
      break;
    }
    if (typeof d.chuva_mm === "number" && d.chuva_mm < LIMIAR_CHUVA_FRASE_MM) {
      prefixoSeco += 1;
    } else {
      break;
    }
  }
  if (prefixoSeco >= 2) {
    const ultimoSeco = dias[prefixoSeco - 1];
    return `Sem chuva significativa prevista até ${nomeDiaPorExtenso(ultimoSeco.data)}`;
  }

  const maximos = dias
    .map((d) => d.max)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (maximos.length > 0) {
    const maior = Math.max(...maximos);
    return `Máximas previstas de até ${formatarNumero(maior, 1)} °C na semana`;
  }

  return null;
}

export interface EscalaTempSemana {
  minSemana: number;
  maxSemana: number;
}

export function calcularEscalaSemana(
  dias: readonly DiaPrevisao[]
): EscalaTempSemana | null {
  let minSemana = Number.POSITIVE_INFINITY;
  let maxSemana = Number.NEGATIVE_INFINITY;

  for (const d of dias) {
    if (typeof d.min === "number" && Number.isFinite(d.min)) {
      if (d.min < minSemana) minSemana = d.min;
      if (d.min > maxSemana) maxSemana = d.min;
    }
    if (typeof d.max === "number" && Number.isFinite(d.max)) {
      if (d.max < minSemana) minSemana = d.max;
      if (d.max > maxSemana) maxSemana = d.max;
    }
  }

  if (!Number.isFinite(minSemana) || !Number.isFinite(maxSemana)) {
    return null;
  }
  return { minSemana, maxSemana };
}

/**
 * Só retorna barra quando min E max existem.
 * Sem largura mínima em % (usa min-width em px no CSS para não distorcer a escala).
 */
export function calcularPosicaoBarraTemp(
  min: number | null,
  max: number | null,
  escala: EscalaTempSemana | null
): { leftPct: number; widthPct: number } | null {
  if (!escala) return null;
  const temMin = typeof min === "number" && Number.isFinite(min);
  const temMax = typeof max === "number" && Number.isFinite(max);
  if (!temMin || !temMax) return null;

  const span = escala.maxSemana - escala.minSemana;
  if (span <= 0.01) {
    return { leftPct: 50, widthPct: 0 };
  }

  const lo = Math.min(min as number, max as number);
  const hi = Math.max(min as number, max as number);

  const leftPct = Math.max(0, Math.min(100, ((lo - escala.minSemana) / span) * 100));
  const rightPct = Math.max(0, Math.min(100, ((hi - escala.minSemana) / span) * 100));
  const widthPct = Math.max(0, rightPct - leftPct);

  return { leftPct, widthPct };
}

export type CategoriaIconeMet =
  | "trovoada"
  | "chuva"
  | "nublado"
  | "parcial"
  | "sol"
  | "indefinido";

export function categoriaIconeMet(
  condicao: string | null,
  trovoada: boolean | null
): CategoriaIconeMet {
  if (trovoada === true) return "trovoada";
  if (!condicao) return "indefinido";
  const c = condicao.toLowerCase();
  if (c.includes("thunder")) return "trovoada";
  if (c.includes("rain") || c.includes("sleet") || c.includes("snow")) {
    return "chuva";
  }
  if (c.includes("partlycloudy") || c.includes("fair")) {
    return "parcial";
  }
  if (c.includes("cloudy") || c.includes("fog")) {
    return "nublado";
  }
  if (c.includes("clearsky")) {
    return "sol";
  }
  return "indefinido";
}

export function rotuloCondicaoMet(
  condicao: string | null,
  trovoada: boolean | null
): string {
  if (trovoada === true) return "Trovoada";
  if (!condicao) return "Sem condição";
  const c = condicao.toLowerCase();
  if (c.includes("thunder")) return "Trovoada";
  if (c.includes("heavysleet")) return "Chuva forte com neve";
  if (c.includes("lightsleet")) return "Chuva fraca com neve";
  if (c.includes("sleet")) return "Chuva com neve";
  if (c.includes("heavysnow")) return "Neve forte";
  if (c.includes("lightsnow")) return "Neve fraca";
  if (c.includes("snow")) return "Neve";
  if (c.includes("heavyrainshowers")) return "Pancadas fortes de chuva";
  if (c.includes("lightrainshowers")) return "Pancadas leves de chuva";
  if (c.includes("rainshowers")) return "Pancadas de chuva";
  if (c.includes("heavyrain")) return "Chuva forte";
  if (c.includes("lightrain")) return "Chuva fraca";
  if (c.includes("rain")) return "Chuva";
  if (c.includes("fog")) return "Nevoeiro";
  if (c.includes("partlycloudy")) return "Parcialmente nublado";
  if (c.includes("fair")) return "Poucas nuvens";
  if (c.includes("cloudy")) return "Nublado";
  if (c.includes("clearsky")) return "Céu limpo";
  return "Condição indefinida";
}

export const LIMITE_COLETA_ATRASADA_MS = 30 * 60 * 1000;
export const LIMITE_MUNICIPIOS_ANTIGOS_MS = 30 * 60 * 1000;

/**
 * Retorna true quando `gerado_em` indica coleta mais antiga que o limite (padrão: 30 min).
 * Se `gerado_em` for ausente ou inválido, retorna false para não gerar falso alarme na carga inicial.
 */
export function dadosColetaAtrasados(
  geradoEm: string | null | undefined,
  agoraMs: number = Date.now(),
  limiteMs: number = LIMITE_COLETA_ATRASADA_MS
): boolean {
  if (!geradoEm) return false;
  const ts = Date.parse(geradoEm);
  if (Number.isNaN(ts)) return false;
  return agoraMs - ts > limiteMs;
}

/**
 * Retorna true quando o payload de municípios de um estado aberto tem `gerado_em`
 * igual ou superior ao limite (padrão: 30 min).
 */
export function municipiosEstaoAntigos(
  geradoEm: string | null | undefined,
  agoraMs: number = Date.now(),
  limiteMs: number = LIMITE_MUNICIPIOS_ANTIGOS_MS
): boolean {
  if (!geradoEm) return false;
  const ts = Date.parse(geradoEm);
  if (Number.isNaN(ts)) return false;
  return agoraMs - ts >= limiteMs;
}

export type PassoPolling202 =
  | { acao: "reagendar"; proximaTentativa: number }
  | { acao: "esgotado" };

/**
 * Regra pura de controle de retentativas 202 (usada em App.tsx e DetalheEstado.tsx).
 */
export function proximoPassoPolling202(
  tentativasAtuais: number,
  maxTentativas: number
): PassoPolling202 {
  if (tentativasAtuais < maxTentativas) {
    return { acao: "reagendar", proximaTentativa: tentativasAtuais + 1 };
  }
  return { acao: "esgotado" };
}

export interface ContextoRebuscaMunicipios {
  ufSelecionada: string | null;
  payloadUf: string | null;
  geradoEm: string | null | undefined;
  agoraMs: number;
  visivel: boolean;
  consultando: boolean;
  timerAtivo: boolean;
  ultimaRebuscaMs: number;
  cooldownMs: number;
}

/**
 * Decide se um estado aberto deve rebuscar municípios antigos (>= 30 min),
 * exigindo aba visível, sem requisição/timer em andamento e respeitando cooldown.
 */
export function deveRebuscarMunicipiosAntigos(
  ctx: ContextoRebuscaMunicipios
): boolean {
  if (!ctx.ufSelecionada || !ctx.payloadUf) return false;
  if (ctx.payloadUf.toUpperCase() !== ctx.ufSelecionada.toUpperCase()) return false;
  if (!ctx.visivel) return false;
  if (ctx.consultando || ctx.timerAtivo) return false;
  if (ctx.agoraMs - ctx.ultimaRebuscaMs < ctx.cooldownMs) return false;
  return municipiosEstaoAntigos(ctx.geradoEm, ctx.agoraMs);
}

export const INTERVALO_PREVISAO_202_MS = 3000;
export const MAX_TENTATIVAS_PREVISAO_202 = 20;
export const MAX_TENTATIVAS_PREVISAO_429 = 4;
export const INTERVALO_PREVISAO_VENCIDA_MS = 15000;
export const MAX_TENTATIVAS_PREVISAO_VENCIDA = 5;

export interface EstadoBuscaPrevisaoCidade {
  fase: "aguardando" | "pronto" | "desistiu" | "sem_previsao";
  previsao: PrevisaoSemana | null;
  mensagem: string | null;
  tentativas202: number;
  tentativas429: number;
  tentativasVencida: number;
  rebuscandoVencida: boolean;
  podeTentarNovamente: boolean;
}

export interface DecisaoPrevisaoCidade {
  estado: EstadoBuscaPrevisaoCidade;
  reagendarEmMs: number | null;
  exigeAbaVisivel: boolean;
}

export interface OpcoesDecisaoPrevisaoCidade {
  agoraMs?: number;
  max202?: number;
  intervalo202Ms?: number;
  max429?: number;
  maxVencida?: number;
  intervaloVencidaMs?: number;
}

export function estadoInicialPrevisaoCidade(): EstadoBuscaPrevisaoCidade {
  return {
    fase: "aguardando",
    previsao: null,
    mensagem: null,
    tentativas202: 0,
    tentativas429: 0,
    tentativasVencida: 0,
    rebuscandoVencida: false,
    podeTentarNovamente: false,
  };
}

/**
 * Máquina de estados pura para busca de previsão semanal por cidade/RA:
 * - 202: aguarda com spinner até max202; ao esgotar, entra em "desistiu" (sem spinner, com botão "Tentar de novo").
 * - 429: respeita Retry-After com spinner até max429; ao esgotar, entra em "desistiu" (sem spinner, com botão "Tentar de novo").
 * - 404 (nao_encontrado): "sem_previsao", sem retentativa e sem botão.
 * - erro (rede/5xx/JSON inválido): "desistiu" com botão "Tentar de novo" (se já houver dado vencido na tela, mantém o dado e encerra a rebusca).
 * - 200 vencido (desatualizado ou valido_ate vencido): mantém o dado na tela e agenda rebusca moderada (com aba visível) até maxVencida.
 */
export function decidirProximoEstadoPrevisaoCidade(
  anterior: EstadoBuscaPrevisaoCidade,
  resposta: RespostaPrevisaoMunicipio,
  opcoes: OpcoesDecisaoPrevisaoCidade = {}
): DecisaoPrevisaoCidade {
  const agoraMs = opcoes.agoraMs ?? Date.now();
  const max202 = opcoes.max202 ?? MAX_TENTATIVAS_PREVISAO_202;
  const intervalo202Ms = opcoes.intervalo202Ms ?? INTERVALO_PREVISAO_202_MS;
  const max429 = opcoes.max429 ?? MAX_TENTATIVAS_PREVISAO_429;
  const maxVencida = opcoes.maxVencida ?? MAX_TENTATIVAS_PREVISAO_VENCIDA;
  const intervaloVencidaMs =
    opcoes.intervaloVencidaMs ?? INTERVALO_PREVISAO_VENCIDA_MS;

  if (resposta.status === "pronto") {
    const vencida =
      resposta.previsao.desatualizado ||
      previsaoVencida(resposta.previsao.valido_ate, agoraMs);

    if (!vencida) {
      return {
        estado: {
          fase: "pronto",
          previsao: resposta.previsao,
          mensagem: null,
          tentativas202: 0,
          tentativas429: 0,
          tentativasVencida: 0,
          rebuscandoVencida: false,
          podeTentarNovamente: false,
        },
        reagendarEmMs: null,
        exigeAbaVisivel: false,
      };
    }

    const passoVencida = proximoPassoPolling202(
      anterior.tentativasVencida,
      maxVencida
    );
    if (passoVencida.acao === "reagendar") {
      return {
        estado: {
          fase: "pronto",
          previsao: resposta.previsao,
          mensagem: null,
          tentativas202: 0,
          tentativas429: 0,
          tentativasVencida: passoVencida.proximaTentativa,
          rebuscandoVencida: true,
          podeTentarNovamente: false,
        },
        reagendarEmMs: intervaloVencidaMs,
        exigeAbaVisivel: true,
      };
    }

    return {
      estado: {
        fase: "pronto",
        previsao: resposta.previsao,
        mensagem: null,
        tentativas202: 0,
        tentativas429: 0,
        tentativasVencida: anterior.tentativasVencida,
        rebuscandoVencida: false,
        podeTentarNovamente: false,
      },
      reagendarEmMs: null,
      exigeAbaVisivel: false,
    };
  }

  if (resposta.status === "coletando") {
    const passo = proximoPassoPolling202(anterior.tentativas202, max202);
    if (passo.acao === "reagendar") {
      return {
        estado: {
          fase: "aguardando",
          previsao: anterior.previsao,
          mensagem: "Coletando previsão da semana (atualizando a cada 3 s)...",
          tentativas202: passo.proximaTentativa,
          tentativas429: anterior.tentativas429,
          tentativasVencida: anterior.tentativasVencida,
          rebuscandoVencida: false,
          podeTentarNovamente: false,
        },
        reagendarEmMs: intervalo202Ms,
        exigeAbaVisivel: false,
      };
    }

    if (anterior.previsao) {
      return {
        estado: {
          ...anterior,
          fase: "pronto",
          mensagem: null,
          rebuscandoVencida: false,
          podeTentarNovamente: false,
        },
        reagendarEmMs: null,
        exigeAbaVisivel: false,
      };
    }

    return {
      estado: {
        ...anterior,
        fase: "desistiu",
        previsao: null,
        mensagem: "A coleta da previsão demorou mais do que o esperado.",
        rebuscandoVencida: false,
        podeTentarNovamente: true,
      },
      reagendarEmMs: null,
      exigeAbaVisivel: false,
    };
  }

  if (resposta.status === "fila_cheia") {
    const passo = proximoPassoPolling202(anterior.tentativas429, max429);
    if (passo.acao === "reagendar") {
      return {
        estado: {
          fase: "aguardando",
          previsao: anterior.previsao,
          mensagem: `Fila de previsões cheia — tentando novamente em ${resposta.retryAfterSeg} s...`,
          tentativas202: anterior.tentativas202,
          tentativas429: passo.proximaTentativa,
          tentativasVencida: anterior.tentativasVencida,
          rebuscandoVencida: false,
          podeTentarNovamente: false,
        },
        reagendarEmMs: resposta.retryAfterSeg * 1000,
        exigeAbaVisivel: false,
      };
    }

    if (anterior.previsao) {
      return {
        estado: {
          ...anterior,
          fase: "pronto",
          mensagem: null,
          rebuscandoVencida: false,
          podeTentarNovamente: false,
        },
        reagendarEmMs: null,
        exigeAbaVisivel: false,
      };
    }

    return {
      estado: {
        ...anterior,
        fase: "desistiu",
        previsao: null,
        mensagem: "Fila de previsões temporariamente cheia.",
        rebuscandoVencida: false,
        podeTentarNovamente: true,
      },
      reagendarEmMs: null,
      exigeAbaVisivel: false,
    };
  }

  if (resposta.status === "nao_encontrado") {
    return {
      estado: {
        fase: "sem_previsao",
        previsao: null,
        mensagem: null,
        tentativas202: 0,
        tentativas429: 0,
        tentativasVencida: 0,
        rebuscandoVencida: false,
        podeTentarNovamente: false,
      },
      reagendarEmMs: null,
      exigeAbaVisivel: false,
    };
  }

  // resposta.status === "erro" (falha de rede, timeout, 5xx ou JSON inválido)
  if (anterior.previsao) {
    return {
      estado: {
        ...anterior,
        fase: "pronto",
        mensagem: null,
        rebuscandoVencida: false,
        podeTentarNovamente: false,
      },
      reagendarEmMs: null,
      exigeAbaVisivel: false,
    };
  }

  return {
    estado: {
      ...anterior,
      fase: "desistiu",
      previsao: null,
      mensagem: "Não foi possível carregar a previsão desta cidade.",
      rebuscandoVencida: false,
      podeTentarNovamente: true,
    },
    reagendarEmMs: null,
    exigeAbaVisivel: false,
  };
}

export interface InfoVentoDia {
  rotulo: string;
  nota: string | null;
}

/**
 * Define o rótulo e a nota do vento máximo no detalhe do dia:
 * - Só diz "4 horários" se resolucao_h === 6 e NÃO houver horas horárias no dia.
 * - Em dia misto (resolucao_h === 6 com horas horárias), informa "parte hora a hora, parte a cada 6 h".
 */
export function infoVentoDia(
  resolucaoH: number | null,
  qtdHorasDia: number
): InfoVentoDia {
  if (resolucaoH === 6) {
    if (qtdHorasDia === 0) {
      return {
        rotulo: "Vento máx. (4 horários)",
        nota: "Em dias só com blocos de 6 h, o vento máximo é calculado sobre apenas 4 horários (a cada 6 h) e pode não refletir rajadas intermediárias.",
      };
    }
    return {
      rotulo: "Vento máx. (misto)",
      nota: "Dia misto: parte hora a hora, parte a cada 6 h — o vento máximo combina horários de 1 h e blocos de 6 h.",
    };
  }
  return { rotulo: "Vento máx.", nota: null };
}

export interface MaiorChuvaMesorregiao {
  nome: string;
  chuva_mm: number;
}

/**
 * Retorna a maior chuva do dia entre as mesorregiões de um estado (nunca soma mm de lugares diferentes).
 */
export function maiorChuvaMesorregiao(
  mesorregioes: readonly Mesorregiao[]
): MaiorChuvaMesorregiao | null {
  let melhor: MaiorChuvaMesorregiao | null = null;
  for (const m of mesorregioes) {
    const val = m.clima?.chuva_mm;
    if (typeof val === "number" && Number.isFinite(val)) {
      if (melhor === null || val > melhor.chuva_mm) {
        melhor = { nome: m.nome, chuva_mm: val };
      }
    }
  }
  return melhor;
}

// --- v3.6: Previsão de Hoje e Semana no mapa do Brasil ---

const FUSO_PADRAO_BRASIL = "America/Sao_Paulo";

/**
 * Calcula a data calendário (YYYY-MM-DD) e a hora inteira (0..23) de um instante
 * em um fuso IANA específico, sem nunca depender do fuso do navegador.
 */
export function dataEHoraNoFuso(
  fuso: string | null | undefined,
  agoraMs: number = Date.now()
): { data: string; hora: number } | null {
  if (!fuso || !Number.isFinite(agoraMs)) return null;
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: fuso,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      hour12: false,
    }).formatToParts(new Date(agoraMs));

    const mapa = new Map<string, string>();
    for (const p of parts) {
      if (p.type !== "literal") {
        mapa.set(p.type, p.value);
      }
    }
    const ano = mapa.get("year");
    const mes = mapa.get("month");
    const dia = mapa.get("day");
    const horaRaw = mapa.get("hour");
    if (!ano || !mes || !dia || !horaRaw) return null;

    const horaNum = Number.parseInt(horaRaw, 10);
    if (!Number.isInteger(horaNum)) return null;
    const hora = horaNum === 24 ? 0 : horaNum;
    if (hora < 0 || hora > 23) return null;

    const data = `${ano}-${mes}-${dia}`;
    if (parseDataCalendarioUtcMs(data) === null) return null;
    return { data, hora };
  } catch {
    return null;
  }
}

/**
 * Recalcula o estado (passado / atual / futuro) dos períodos de hoje
 * a partir da hora local atual no fuso da UF.
 */
export function recalcularEstadoPeriodosHoje(
  periodos: readonly PeriodoHoje[],
  horaLocal: number
): PeriodoHoje[] {
  return periodos.map((p) => {
    const estado: EstadoPeriodoHoje =
      horaLocal >= p.fim_h
        ? "passado"
        : horaLocal >= p.inicio_h
          ? "atual"
          : "futuro";
    return { ...p, estado };
  });
}

export interface HojeEfetivoResultado {
  hoje: PrevisaoHoje | null;
  dataHojeFuso: string | null;
  avisoOutroDia: string | null;
}

/**
 * Resolve o bloco "Hoje" efetivo para uma previsão no instante `agoraMs`:
 * - Calcula a data e hora atuais no fuso da UF (fallback: America/Sao_Paulo).
 * - Se `previsao.hoje.data` for diferente da data de hoje no fuso da UF, descarta `hoje`
 *   e devolve aviso de previsão de outro dia (nunca exibe ontem como "Hoje").
 * - Recalcula `estado` dos 4 períodos pela hora local atual.
 * - Sem `hoje`, se `dias[0].data` também não for a data de hoje no fuso da UF, avisa.
 */
export function resolverHojeEfetivo(
  previsao: PrevisaoSemana | null | undefined,
  agoraMs: number = Date.now()
): HojeEfetivoResultado {
  if (!previsao) {
    return { hoje: null, dataHojeFuso: null, avisoOutroDia: null };
  }
  const fuso = previsao.fuso ?? FUSO_PADRAO_BRASIL;
  const local =
    dataEHoraNoFuso(fuso, agoraMs) ??
    dataEHoraNoFuso(FUSO_PADRAO_BRASIL, agoraMs);

  const dataHojeFuso = local?.data ?? null;

  if (previsao.hoje) {
    if (local && previsao.hoje.data !== local.data) {
      const ddmm = `${previsao.hoje.data.slice(8, 10)}/${previsao.hoje.data.slice(5, 7)}`;
      return {
        hoje: null,
        dataHojeFuso,
        avisoOutroDia: `Previsão desatualizada: os dados de hoje são de outro dia (${ddmm}).`,
      };
    }
    const periodosAtualizados = local
      ? recalcularEstadoPeriodosHoje(previsao.hoje.periodos, local.hora)
      : previsao.hoje.periodos;
    return {
      hoje: { ...previsao.hoje, periodos: periodosAtualizados },
      dataHojeFuso,
      avisoOutroDia: null,
    };
  }

  if (
    dataHojeFuso &&
    previsao.dias.length > 0 &&
    previsao.dias[0].data !== dataHojeFuso
  ) {
    const ddmm = `${previsao.dias[0].data.slice(8, 10)}/${previsao.dias[0].data.slice(5, 7)}`;
    return {
      hoje: null,
      dataHojeFuso,
      avisoOutroDia: `Previsão de outro dia: a série começa em ${ddmm} (não cobre hoje no fuso local).`,
    };
  }

  return { hoje: null, dataHojeFuso, avisoOutroDia: null };
}

/**
 * Gera exatamente `qtd` datas consecutivas (YYYY-MM-DD) a partir de `dataInicialIso`.
 */
export function gerarDatasConsecutivas(
  dataInicialIso: string,
  qtd = 7
): string[] {
  const baseMs = parseDataCalendarioUtcMs(dataInicialIso);
  if (baseMs === null || qtd <= 0) return [];
  const res: string[] = [];
  for (let i = 0; i < qtd; i++) {
    const dt = new Date(baseMs + i * UM_DIA_MS);
    const ano = dt.getUTCFullYear();
    const mes = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dia = String(dt.getUTCDate()).padStart(2, "0");
    res.push(`${ano}-${mes}-${dia}`);
  }
  return res;
}

export interface SlotDiaPrevisao {
  data: string;
  ehHoje: boolean;
  dia: DiaPrevisao | null;
}

/**
 * Monta SEMPRE os próximos 7 dias contando hoje (hoje + 6 datas seguidas no fuso local),
 * casando por `dias[].data`. Dias passados não entram; data sem dado fica com `dia: null`
 * ("sem previsão") no lugar dela, sem pular nem encurtar. Hoje sempre primeiro, sem duplicar.
 */
export function montarSeteDiasPrevisao(
  dias: readonly DiaPrevisao[],
  hojeEfetivo: PrevisaoHoje | null,
  dataHojeFuso: string | null
): SlotDiaPrevisao[] {
  const dataBase = dataHojeFuso ?? hojeEfetivo?.data ?? dias[0]?.data ?? null;
  if (!dataBase) return [];

  const reconciliados = reconciliarDiasComHoje(dias, hojeEfetivo);
  const porData = new Map<string, DiaPrevisao>();
  for (const d of reconciliados) {
    if (!porData.has(d.data)) {
      porData.set(d.data, d);
    }
  }

  return gerarDatasConsecutivas(dataBase, 7).map((data, idx) => ({
    data,
    ehHoje: idx === 0,
    dia: porData.get(data) ?? null,
  }));
}

/**
 * Reconcilia a lista de dias da semana com o bloco `hoje` válido do dia atual,
 * evitando contradição entre o cartão "Hoje" e a primeira linha da semana,
 * além de alinhar a escala da semana e a frase-resumo.
 */
export function reconciliarDiasComHoje(
  dias: readonly DiaPrevisao[],
  hojeEfetivo: PrevisaoHoje | null
): DiaPrevisao[] {
  if (!hojeEfetivo) return [...dias];
  let encontrou = false;
  const lista = dias.map((d) => {
    if (d.data !== hojeEfetivo.data) return d;
    encontrou = true;
    return {
      ...d,
      parcial: !hojeEfetivo.completo,
      min: hojeEfetivo.min ?? d.min,
      max: hojeEfetivo.max ?? d.max,
      chuva_mm: hojeEfetivo.chuva_mm ?? d.chuva_mm,
      vento_max_kmh: hojeEfetivo.vento_max_kmh ?? d.vento_max_kmh,
      condicao: hojeEfetivo.condicao ?? d.condicao,
      trovoada: hojeEfetivo.trovoada ?? d.trovoada,
    };
  });
  if (!encontrou) {
    return [
      {
        data: hojeEfetivo.data,
        parcial: !hojeEfetivo.completo,
        resolucao_h: 1,
        aproximado: false,
        min: hojeEfetivo.min,
        max: hojeEfetivo.max,
        chuva_mm: hojeEfetivo.chuva_mm,
        vento_max_kmh: hojeEfetivo.vento_max_kmh,
        umidade_media: null,
        nuvens_pct: null,
        condicao: hojeEfetivo.condicao,
        trovoada: hojeEfetivo.trovoada,
        cptec: null,
      },
      ...lista,
    ];
  }
  return lista;
}

const ROTULOS_PERIODO_HOJE: Record<NomePeriodoHoje, string> = {
  madrugada: "Madrugada",
  manha: "Manhã",
  tarde: "Tarde",
  noite: "Noite",
};

const ROTULOS_ESTADO_PERIODO: Record<EstadoPeriodoHoje, string> = {
  passado: "Anterior",
  atual: "Agora",
  futuro: "Mais tarde",
};

export function rotuloPeriodoHoje(nome: NomePeriodoHoje): string {
  return ROTULOS_PERIODO_HOJE[nome];
}

export function faixaPeriodoHoje(
  periodo: Pick<PeriodoHoje, "inicio_h" | "fim_h">
): string {
  return `${periodo.inicio_h}h–${periodo.fim_h}h`;
}

export function rotuloEstadoPeriodo(estado: EstadoPeriodoHoje): string {
  return ROTULOS_ESTADO_PERIODO[estado];
}

export function periodoTemDado(periodo: PeriodoHoje): boolean {
  if (periodo.cobertura_h < 3) return false;
  return (
    periodo.min !== null ||
    periodo.max !== null ||
    periodo.condicao !== null ||
    periodo.chuva_mm !== null
  );
}

/**
 * Explica a cobertura parcial de `hoje` em poucas palavras, sem inventar horas:
 * - Se `completo === true`: retorna `null`.
 * - Se os 4 períodos formam um sufixo contínuo até 24h (ex.: 0, 5, 6, 6 -> 17 h),
 *   informa a hora exata de início ("Parte do dia: previsão desde as 7h (17 h de 24 h)").
 * - Caso contrário, informa apenas a quantidade de horas cobertas.
 */
export function textoCoberturaHoje(hoje: PrevisaoHoje): string | null {
  if (hoje.completo) return null;

  if (hoje.periodos.length === 4) {
    const primeiroComDadoIdx = hoje.periodos.findIndex((p) => p.cobertura_h > 0);
    if (primeiroComDadoIdx >= 0) {
      const todosAntesVazios = hoje.periodos
        .slice(0, primeiroComDadoIdx)
        .every((p) => p.cobertura_h === 0);
      const todosDepoisCheios = hoje.periodos
        .slice(primeiroComDadoIdx + 1)
        .every((p) => p.cobertura_h === p.fim_h - p.inicio_h);
      const somaPeriodos = hoje.periodos.reduce(
        (acc, p) => acc + p.cobertura_h,
        0
      );

      if (
        todosAntesVazios &&
        todosDepoisCheios &&
        somaPeriodos === hoje.cobertura_h
      ) {
        const pIni = hoje.periodos[primeiroComDadoIdx];
        const horaInicio = pIni.fim_h - pIni.cobertura_h;
        if (horaInicio > 0 && horaInicio < 24) {
          return `Parte do dia: previsão desde as ${horaInicio}h (${hoje.cobertura_h} h de 24 h)`;
        }
      }
    }
  }

  return `Parte do dia: previsão cobre ${hoje.cobertura_h} h de 24 h`;
}

/**
 * Seleciona apenas horas correntes ou futuras (>= hora corrente de `agoraMs`).
 * Nunca exibe horas já passadas como "próximas horas".
 */
export function selecionarProximasHoras(
  horas: readonly HoraPrevisao[],
  limite = 12,
  agoraMs: number = Date.now()
): HoraPrevisao[] {
  if (horas.length === 0 || limite <= 0 || !Number.isFinite(agoraMs)) return [];
  // Tolera até 59 min antes de agoraMs para incluir a hora corrente cheia (ex.: 15:00 às 15:40)
  const corte = agoraMs - 59 * 60 * 1000;
  const futuras: HoraPrevisao[] = [];
  for (const h of horas) {
    const ts = Date.parse(h.hora);
    if (!Number.isNaN(ts) && ts >= corte) {
      futuras.push(h);
      if (futuras.length >= limite) break;
    }
  }
  return futuras;
}

export interface OpcaoDiaMapaPrevisao {
  data: string;
  rotulo: string;
  rotuloCurto: string;
  ehHoje: boolean;
  ehAmanha: boolean;
}

/**
 * Calcula a data de "Hoje" de referência para o mapa do Brasil:
 * maioria das UFs no instante `agoraMs` (usando `previsao.fuso` de cada UF);
 * empate ou ausência de fusos -> data atual no horário de Brasília (America/Sao_Paulo).
 */
export function calcularDataHojeReferenciaMapa(
  previsaoCapitaisPorUf: ReadonlyMap<string, PrevisaoSemana>,
  agoraMs: number = Date.now()
): string | null {
  const contagem = new Map<string, number>();
  for (const prev of previsaoCapitaisPorUf.values()) {
    const local = dataEHoraNoFuso(prev.fuso ?? FUSO_PADRAO_BRASIL, agoraMs);
    if (local) {
      contagem.set(local.data, (contagem.get(local.data) ?? 0) + 1);
    }
  }

  const brasiliaHoje =
    dataEHoraNoFuso(FUSO_PADRAO_BRASIL, agoraMs)?.data ?? null;

  if (contagem.size === 0) return brasiliaHoje;

  let melhorData: string | null = null;
  let maiorContagem = -1;
  let empate = false;

  for (const [data, qtd] of contagem.entries()) {
    if (qtd > maiorContagem) {
      maiorContagem = qtd;
      melhorData = data;
      empate = false;
    } else if (qtd === maiorContagem) {
      empate = true;
    }
  }

  if (empate && brasiliaHoje) return brasiliaHoje;
  return melhorData ?? brasiliaHoje;
}

/**
 * Lista SEMPRE os próximos 7 dias contando hoje (hoje + 6 datas seguidas)
 * para o mapa do Brasil (modo Previsão), a partir da data local de hoje da maioria das UFs
 * (horário de Brasília no empate). Dias passados nunca aparecem; Hoje sempre primeiro, sem duplicar.
 */
export function listarDiasDisponiveisMapa(
  previsaoCapitaisPorUf: ReadonlyMap<string, PrevisaoSemana>,
  agoraMs: number = Date.now()
): OpcaoDiaMapaPrevisao[] {
  if (previsaoCapitaisPorUf.size === 0) return [];

  const dataHojeMapa = calcularDataHojeReferenciaMapa(
    previsaoCapitaisPorUf,
    agoraMs
  );
  if (!dataHojeMapa) return [];

  const seteDatas = gerarDatasConsecutivas(dataHojeMapa, 7);

  return seteDatas.map((data, i) => {
    const ehHoje = i === 0;
    const ehAmanha = i === 1;
    const diaMes = `${data.slice(8, 10)}/${data.slice(5, 7)}`;
    const idx = indiceDiaSemana(data);
    const abrev = idx !== null ? NOMES_DIAS_ABREV[idx] : diaMes;

    if (ehHoje) {
      return {
        data,
        rotulo: `Hoje (${diaMes})`,
        rotuloCurto: "Hoje",
        ehHoje: true,
        ehAmanha: false,
      };
    }
    if (ehAmanha) {
      return {
        data,
        rotulo: `Amanhã (${diaMes})`,
        rotuloCurto: "Amanhã",
        ehHoje: false,
        ehAmanha: true,
      };
    }
    return {
      data,
      rotulo: idx !== null ? `${abrev}, ${diaMes}` : diaMes,
      rotuloCurto: idx !== null ? `${abrev} ${diaMes}` : diaMes,
      ehHoje: false,
      ehAmanha: false,
    };
  });
}

export interface LeituraPrevisaoMapaUf {
  data: string;
  origem: "hoje" | "dia";
  parcial: boolean;
  aproximado: boolean;
  vencida: boolean;
  min: number | null;
  max: number | null;
  chuva_mm: number | null;
  chuva_restante_mm: number | null;
  vento_max_kmh: number | null;
  condicao: string | null;
  trovoada: boolean | null;
  fontes: string[];
  cobertura_h: number | null;
  completo: boolean | null;
  dataHojeLocalUf: string | null;
  fusoUf: string | null;
}

/**
 * Obtém a previsão de uma UF para uma data específica (`YYYY-MM-DD`),
 * casando sempre por `data` (nunca por índice da lista).
 * Só usa `previsao.hoje` quando `hoje.data` coincidir com `dataIso` E com a data atual no fuso da UF.
 * Se a UF não tiver essa data, retorna `null` ("sem previsão").
 */
export function obterPrevisaoUfNoDia(
  previsao: PrevisaoSemana | null | undefined,
  dataIso: string | null,
  agoraMs: number = Date.now()
): LeituraPrevisaoMapaUf | null {
  if (!previsao || !dataIso) return null;

  const fusoUf = previsao.fuso ?? FUSO_PADRAO_BRASIL;
  const localUf = dataEHoraNoFuso(fusoUf, agoraMs);
  const dataHojeLocalUf = localUf?.data ?? null;
  const vencida =
    previsao.desatualizado || previsaoVencida(previsao.valido_ate, agoraMs);

  if (
    previsao.hoje &&
    previsao.hoje.data === dataIso &&
    (!dataHojeLocalUf || previsao.hoje.data === dataHojeLocalUf)
  ) {
    return {
      data: previsao.hoje.data,
      origem: "hoje",
      parcial: !previsao.hoje.completo,
      aproximado: false,
      vencida,
      min: previsao.hoje.min,
      max: previsao.hoje.max,
      chuva_mm: previsao.hoje.chuva_mm,
      chuva_restante_mm: previsao.hoje.chuva_restante_mm,
      vento_max_kmh: previsao.hoje.vento_max_kmh,
      condicao: previsao.hoje.condicao,
      trovoada: previsao.hoje.trovoada,
      fontes: previsao.fontes,
      cobertura_h: previsao.hoje.cobertura_h,
      completo: previsao.hoje.completo,
      dataHojeLocalUf,
      fusoUf: previsao.fuso,
    };
  }

  const dia = previsao.dias.find((d) => d.data === dataIso);
  if (!dia) return null;

  return {
    data: dia.data,
    origem: "dia",
    parcial: dia.parcial,
    aproximado: dia.aproximado,
    vencida,
    min: dia.min,
    max: dia.max,
    chuva_mm: dia.chuva_mm,
    chuva_restante_mm: null,
    vento_max_kmh: dia.vento_max_kmh,
    condicao: dia.condicao,
    trovoada: dia.trovoada,
    fontes: previsao.fontes,
    cobertura_h: null,
    completo: null,
    dataHojeLocalUf,
    fusoUf: previsao.fuso,
  };
}

export function valorMetricaPrevisaoMapa(
  leitura: LeituraPrevisaoMapaUf | null,
  metrica: MetricaPrevisaoMapa
): number | null {
  if (!leitura) return null;
  if (metrica === "max") return leitura.max;
  if (metrica === "min") return leitura.min;
  return leitura.chuva_mm;
}

export function corMapaPrevisao(
  leitura: LeituraPrevisaoMapaUf | null,
  metrica: MetricaPrevisaoMapa
): string {
  const valor = valorMetricaPrevisaoMapa(leitura, metrica);
  if (valor === null) return COR_SEM_DADO;
  if (metrica === "chuva") return corPorChuva(valor, "dia");
  return corPorTemperatura(valor);
}

/**
 * Formatação curta e consistente para valores exibidos no mapa (Modo Previsão):
 * - Temperatura: "31°", "18°"
 * - Chuva: sempre com espaço antes de mm e 1 casa decimal abaixo de 10 mm ("0,0 mm", "0,2 mm", "4,4 mm", "12 mm")
 */
export function formatarValorCurtoMapaPrevisao(
  leitura: LeituraPrevisaoMapaUf | null,
  metrica: MetricaPrevisaoMapa
): string | null {
  const valor = valorMetricaPrevisaoMapa(leitura, metrica);
  if (valor === null) return null;
  if (metrica === "chuva") {
    return valor < 10
      ? `${formatarNumero(valor, 1)} mm`
      : `${Math.round(valor)} mm`;
  }
  return `${Math.round(valor)}°`;
}
