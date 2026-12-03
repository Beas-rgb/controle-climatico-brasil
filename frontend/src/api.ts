import type {
  Alerta,
  AvisosCamadaPayload,
  BrasilGeoJson,
  ErroApiPayload,
  EstadoDetalhe,
  EstadoGeoJson,
  EstadoResumo,
  FonteStatus,
  GradeVento,
  IndiceCamadas,
  MunicipiosEstadoPayload,
  PrevisaoCapitaisPayload,
  RespostaBuscaCidades,
  RespostaMunicipios,
  RespostaPrevisaoMunicipio,
  ResumoBrasil,
  SaudeApi,
} from "./tipos";
import {
  validarAvisosCamada,
  validarGradeVento,
  validarIndiceCamadas,
  validarNomeArquivoCamada,
} from "./camadasUtil";
import {
  parseRetryAfterSeg,
  validarBuscaCidades,
  validarPrevisaoCapitais,
  validarPrevisaoSemana,
} from "./previsaoUtil";

export const FETCH_TIMEOUT_MS = 12000;

export class ApiError extends Error {
  readonly status: number;
  readonly erro?: string;

  constructor(status: number, message: string, erro?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.erro = erro;
  }
}

/**
 * Executa fetch e leitura do corpo (ex.: response.json()) sob o mesmo timeout
 * e o mesmo AbortSignal, evitando travamentos durante a leitura do body.
 */
export async function fetchComTimeoutCorpo<T>(
  url: string,
  lerResposta: (response: Response) => Promise<T>,
  signal?: AbortSignal,
  timeoutMs: number = FETCH_TIMEOUT_MS
): Promise<T> {
  const controller = new AbortController();
  const timeoutId = globalThis.setTimeout(() => controller.abort(), timeoutMs);

  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener("abort", onAbort, { once: true });
    }
  }

  try {
    const response = await fetch(url, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    return await lerResposta(response);
  } finally {
    globalThis.clearTimeout(timeoutId);
    if (signal) {
      signal.removeEventListener("abort", onAbort);
    }
  }
}

async function extrairErro(response: Response): Promise<ApiError> {
  let erroMsg: string | undefined;
  try {
    const body = (await response.json()) as ErroApiPayload;
    if (typeof body?.erro === "string") {
      erroMsg = body.erro;
    }
  } catch {
    // resposta de erro sem JSON válido
  }
  return new ApiError(
    response.status,
    erroMsg ?? `Erro HTTP ${response.status}`,
    erroMsg
  );
}

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  return fetchComTimeoutCorpo(
    url,
    async (response) => {
      if (!response.ok) {
        throw await extrairErro(response);
      }
      return (await response.json()) as T;
    },
    signal
  );
}

export function obterSaude(signal?: AbortSignal): Promise<SaudeApi> {
  return fetchJson<SaudeApi>("/api/saude", signal);
}

export function obterBrasil(signal?: AbortSignal): Promise<ResumoBrasil> {
  return fetchJson<ResumoBrasil>("/api/brasil", signal);
}

export function obterAlertas(signal?: AbortSignal): Promise<Alerta[]> {
  return fetchJson<Alerta[]>("/api/alertas", signal);
}

export function obterEstados(signal?: AbortSignal): Promise<EstadoResumo[]> {
  return fetchJson<EstadoResumo[]>("/api/estados", signal);
}

export function obterFontes(signal?: AbortSignal): Promise<FonteStatus[]> {
  return fetchJson<FonteStatus[]>("/api/fontes", signal);
}

export function obterEstadoDetalhe(
  uf: string,
  signal?: AbortSignal
): Promise<EstadoDetalhe> {
  return fetchJson<EstadoDetalhe>(
    `/api/estados/${encodeURIComponent(uf.toUpperCase())}`,
    signal
  );
}

export async function obterMunicipiosEstado(
  uf: string,
  signal?: AbortSignal
): Promise<RespostaMunicipios> {
  return fetchComTimeoutCorpo<RespostaMunicipios>(
    `/api/estados/${encodeURIComponent(uf.toUpperCase())}/municipios`,
    async (response) => {
      if (response.status === 202) {
        return { status: "coletando" };
      }
      if (!response.ok) {
        throw await extrairErro(response);
      }
      const dados = (await response.json()) as MunicipiosEstadoPayload;
      return { status: "pronto", dados };
    },
    signal
  );
}

export function obterGeoBrasil(signal?: AbortSignal): Promise<BrasilGeoJson> {
  return fetchJson<BrasilGeoJson>("/api/geo/brasil", signal);
}

export function obterGeoEstado(
  uf: string,
  signal?: AbortSignal
): Promise<EstadoGeoJson> {
  return fetchJson<EstadoGeoJson>(
    `/api/geo/${encodeURIComponent(uf.toUpperCase())}`,
    signal
  );
}

/**
 * Rota v3.5 (capitais). Retorna ausente em 404/erro/JSON fora do formato,
 * sem lançar exceção para não quebrar a tela atual.
 */
export async function obterPrevisaoCapitais(
  signal?: AbortSignal
): Promise<{ status: "ok"; dados: PrevisaoCapitaisPayload } | { status: "ausente" }> {
  try {
    return await fetchComTimeoutCorpo(
      "/api/previsao/capitais",
      async (response) => {
        if (!response.ok) {
          return { status: "ausente" as const };
        }
        const raw: unknown = await response.json();
        const validado = validarPrevisaoCapitais(raw);
        if (!validado) {
          return { status: "ausente" as const };
        }
        return { status: "ok" as const, dados: validado };
      },
      signal
    );
  } catch {
    return { status: "ausente" };
  }
}

/**
 * Rota v3.5 (cidade/RA sob demanda).
 * 202 -> coletando; 429 -> fila_cheia (com Retry-After);
 * 404 -> nao_encontrado (sem previsão); erro de rede/5xx/JSON inválido -> erro.
 */
export async function obterPrevisaoMunicipio(
  id: string,
  signal?: AbortSignal
): Promise<RespostaPrevisaoMunicipio> {
  try {
    return await fetchComTimeoutCorpo<RespostaPrevisaoMunicipio>(
      `/api/municipios/${encodeURIComponent(id)}/previsao`,
      async (response) => {
        if (response.status === 202) {
          return { status: "coletando" };
        }
        if (response.status === 429) {
          const retryAfterSeg = parseRetryAfterSeg(
            response.headers.get("Retry-After")
          );
          return { status: "fila_cheia", retryAfterSeg };
        }
        if (response.status === 404) {
          return { status: "nao_encontrado" };
        }
        if (!response.ok) {
          return { status: "erro" };
        }
        const raw: unknown = await response.json();
        const previsao = validarPrevisaoSemana(raw);
        if (!previsao) {
          return { status: "erro" };
        }
        return { status: "pronto", previsao };
      },
      signal
    );
  } catch {
    return { status: "erro" };
  }
}

/**
 * Rota v3.5 (busca de cidade/RA no país inteiro).
 * Aceita consulta de 2 a 60 caracteres; 404/erro/JSON inválido -> indisponivel (sem lançar exceção).
 */
export async function buscarCidades(
  consulta: string,
  signal?: AbortSignal
): Promise<RespostaBuscaCidades> {
  const termo = consulta.trim();
  if (termo.length < 2 || termo.length > 60) {
    return { status: "ok", itens: [] };
  }

  try {
    return await fetchComTimeoutCorpo<RespostaBuscaCidades>(
      `/api/cidades?q=${encodeURIComponent(termo)}`,
      async (response) => {
        if (!response.ok) {
          return { status: "indisponivel" };
        }
        const raw: unknown = await response.json();
        const itens = validarBuscaCidades(raw);
        if (!itens) {
          return { status: "indisponivel" };
        }
        return { status: "ok", itens };
      },
      signal
    );
  } catch {
    return { status: "indisponivel" };
  }
}

/**
 * Rota v3.4 (índice de camadas animadas).
 * 404/erro/JSON inválido -> null sem lançar exceção, preservando a tela atual.
 */
export async function obterIndiceCamadas(
  signal?: AbortSignal
): Promise<IndiceCamadas | null> {
  try {
    return await fetchComTimeoutCorpo<IndiceCamadas | null>(
      "/api/camadas",
      async (response) => {
        if (!response.ok) return null;
        const raw: unknown = await response.json();
        return validarIndiceCamadas(raw);
      },
      signal
    );
  } catch {
    return null;
  }
}

/**
 * Rota v3.4 (grade real de vento/nuvens GFS).
 */
export async function obterGradeVento(
  arquivo: string,
  signal?: AbortSignal
): Promise<GradeVento | null> {
  if (!validarNomeArquivoCamada("vento", arquivo)) return null;
  try {
    return await fetchComTimeoutCorpo<GradeVento | null>(
      `/api/camadas/vento/${encodeURIComponent(arquivo)}`,
      async (response) => {
        if (!response.ok) return null;
        const raw: unknown = await response.json();
        return validarGradeVento(raw);
      },
      signal
    );
  } catch {
    return null;
  }
}

/**
 * Rota v3.4 (avisos INMET/SIGMET com polígonos).
 */
export async function obterAvisosCamada(
  signal?: AbortSignal
): Promise<AvisosCamadaPayload | null> {
  try {
    return await fetchComTimeoutCorpo<AvisosCamadaPayload | null>(
      "/api/camadas/avisos",
      async (response) => {
        if (!response.ok) return null;
        const raw: unknown = await response.json();
        return validarAvisosCamada(raw);
      },
      signal
    );
  } catch {
    return null;
  }
}

export function urlQuadroCamada(
  tipo: "satelite" | "radar",
  arquivo: string
): string | null {
  if (!validarNomeArquivoCamada(tipo, arquivo)) return null;
  return `/api/camadas/${tipo}/${encodeURIComponent(arquivo)}`;
}

export function urlCoberturaRadar(arquivo: string | null): string | null {
  if (!arquivo || !validarNomeArquivoCamada("radar", arquivo)) return null;
  return `/api/camadas/radar/${encodeURIComponent(arquivo)}`;
}
