import { memo, useCallback, useId, useMemo, useRef, useState } from "react";
import { geoMercator, geoPath } from "d3-geo";
import { AlertTriangle, Map as MapIcon, RefreshCw } from "lucide-react";
import {
  amostrarNuvensDesenho,
  avisoJaComecou,
  consultarPontoGradeMaisProximo,
  normalizarPoligonoAvisoParaD3,
  retanguloBbox3857NoMapa,
  type RetanguloMapa,
} from "../camadasUtil";
import {
  calcularDataHojeReferenciaMapa,
  corMapaPrevisao,
  formatarValorCurtoMapaPrevisao,
  listarDiasDisponiveisMapa,
  obterPrevisaoUfNoDia,
  type LeituraPrevisaoMapaUf,
} from "../previsaoUtil";
import type {
  BrasilFeature,
  BrasilGeoJson,
  CamadaAnimadaAtiva,
  CamadaTempo,
  EstadoResumo,
  JanelaChuva,
  MetricaPrevisaoMapa,
  ModoCor,
  PrevisaoSemana,
} from "../tipos";
import {
  corMapa,
  direcaoParaOndeVai,
  formatarMedida,
  normalizarGeoJsonParaD3,
} from "../util";
import { useCamadasTempo } from "../useCamadasTempo";
import { CamadaVentoCanvas } from "./CamadaVentoCanvas";
import { ControlesCamadaMapa } from "./ControlesCamadaMapa";
import { LegendaMapa } from "./LegendaMapa";
import { PainelCamadasTempo } from "./PainelCamadasTempo";
import { TooltipMapaBrasil } from "./TooltipMapaBrasil";

interface MapaBrasilProps {
  geoBrasil: BrasilGeoJson | null;
  estados: EstadoResumo[];
  estadosPorUf: ReadonlyMap<string, EstadoResumo>;
  previsaoCapitaisPorUf: ReadonlyMap<string, PrevisaoSemana>;
  erroPrevisaoCapitais?: boolean;
  ufSelecionada: string | null;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  carregando: boolean;
  onMudarModoCor: (modo: ModoCor) => void;
  onMudarCamadaTempo: (camada: CamadaTempo) => void;
  onMudarJanelaChuva: (janela: JanelaChuva) => void;
  onTentarPrevisaoCapitais?: () => void;
  onSelecionarUf: (uf: string) => void;
}

interface CaminhoUf {
  key: string;
  uf: string;
  d: string;
  cx: number;
  cy: number;
}

interface TooltipState {
  uf: string;
  x: number;
  y: number;
}

const LARGURA = 640;
const ALTURA = 600;
const GFS_CANVAS_LADO = 128;

// Estados costeiros estreitos onde empilhar valor dentro do polígono causaria sobreposição
const UFS_PEQUENAS_COSTA: ReadonlySet<string> = new Set([
  "RN",
  "PB",
  "PE",
  "AL",
  "SE",
  "ES",
  "RJ",
]);

const UFS_COMPACTAS_DESKTOP: readonly string[] = [
  "RN",
  "PB",
  "PE",
  "AL",
  "SE",
  "ES",
  "RJ",
  "DF",
];

function extrairUf(
  feature: BrasilFeature,
  porCodigoIbge: ReadonlyMap<string, EstadoResumo>
): string {
  const propUf = feature.properties?.uf;
  if (typeof propUf === "string" && propUf.trim().length > 0) {
    return propUf.trim().toUpperCase();
  }
  const cod = String(feature.properties?.codarea ?? "");
  return porCodigoIbge.get(cod)?.uf.toUpperCase() ?? "";
}

interface AvisoRenderizado {
  id: string;
  fonte: string;
  evento: string;
  severidade: string | null;
  d: string;
  cx: number;
  cy: number;
  movimentoGraus: number | null;
  /** Ainda não começou: desenhado tracejado e mais leve (não é um aviso ativo). */
  programado: boolean;
}

interface MapaBrasilSvgProps {
  caminhos: readonly CaminhoUf[];
  viewBox: string;
  viewBoxBounds: RetanguloMapa;
  clipId: string;
  estadosPorUf: ReadonlyMap<string, EstadoResumo>;
  ufSelecionada: string | null;
  ufHovered: string | null;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  metricaPrevisao: MetricaPrevisaoMapa;
  rotuloDiaPrevisao: string | null;
  leiturasPrevisaoPorUf: ReadonlyMap<string, LeituraPrevisaoMapaUf | null>;
  camadaAnimada: CamadaAnimadaAtiva;
  imagemUrl: string | null;
  imagemRect: RetanguloMapa | null;
  coberturaRadarUrl: string | null;
  coberturaRadarOk: boolean;
  onImagemCarregada: (url: string) => void;
  onImagemErro: () => void;
  nuvensGfsDataUrl: string | null;
  avisosRenderizados: readonly AvisoRenderizado[];
  avisoSelecionadoId: string | null;
  onSelecionarAviso: (id: string | null) => void;
  onEnter: (uf: string, clientX: number, clientY: number) => void;
  onMove: (uf: string, clientX: number, clientY: number) => void;
  onLeave: () => void;
  onClick: (uf: string) => void;
}

const MapaBrasilSvg = memo(function MapaBrasilSvg({
  caminhos,
  viewBox,
  viewBoxBounds,
  clipId,
  estadosPorUf,
  ufSelecionada,
  ufHovered,
  modoCor,
  camadaTempo,
  janelaChuva,
  metricaPrevisao,
  rotuloDiaPrevisao,
  leiturasPrevisaoPorUf,
  camadaAnimada,
  imagemUrl,
  imagemRect,
  coberturaRadarUrl,
  coberturaRadarOk,
  onImagemCarregada,
  onImagemErro,
  nuvensGfsDataUrl,
  avisosRenderizados,
  avisoSelecionadoId,
  onSelecionarAviso,
  onEnter,
  onMove,
  onLeave,
  onClick,
}: MapaBrasilSvgProps) {
  const mostrarSetasVento =
    modoCor === "tempo" && camadaTempo === "ventos" && camadaAnimada === "nenhuma";
  const patternSemRadarId = `${clipId}-sem-radar`;
  const maskSemRadarId = `${clipId}-mask-sem-radar`;

  // Moldura opaca fora de imagemRect (even-odd) para tratar área fora da imagem como sem cobertura
  const caminhoForaDaImagem = imagemRect
    ? `M ${viewBoxBounds.x} ${viewBoxBounds.y} H ${viewBoxBounds.x + viewBoxBounds.width} V ${viewBoxBounds.y + viewBoxBounds.height} H ${viewBoxBounds.x} Z M ${imagemRect.x} ${imagemRect.y} H ${imagemRect.x + imagemRect.width} V ${imagemRect.y + imagemRect.height} H ${imagemRect.x} Z`
    : "";

  return (
    <svg
      className="brazil-svg"
      viewBox={viewBox}
      preserveAspectRatio="xMidYMid meet"
      role="img"
      aria-label="Mapa interativo dos 27 estados do Brasil"
    >
      <defs>
        <clipPath id={clipId}>
          {caminhos.map((item) => (
            <path key={`clip-${item.key}`} d={item.d} />
          ))}
        </clipPath>
        <pattern
          id={patternSemRadarId}
          width="8"
          height="8"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <line
            x1="0"
            y1="0"
            x2="0"
            y2="8"
            stroke="rgba(100, 116, 139, 0.45)"
            strokeWidth="2"
          />
        </pattern>
        {camadaAnimada === "radar" && coberturaRadarOk && coberturaRadarUrl && imagemRect && (
          <mask
            id={maskSemRadarId}
            maskUnits="userSpaceOnUse"
            style={{ maskType: "alpha" }}
          >
            {/* Fora da imagem: opaco (alpha=1) -> hachurado como sem cobertura */}
            <path d={caminhoForaDaImagem} fill="black" fillRule="evenodd" />
            {/* Dentro da imagem: cobertura.png tem A=255 onde NÃO há radar e A=0 onde HÁ radar */}
            <image
              href={coberturaRadarUrl}
              x={imagemRect.x}
              y={imagemRect.y}
              width={imagemRect.width}
              height={imagemRect.height}
              preserveAspectRatio="none"
            />
          </mask>
        )}
      </defs>

      <g>
        {caminhos.map((item) => {
          const est = estadosPorUf.get(item.uf);
          const leituraPrev =
            modoCor === "previsao"
              ? leiturasPrevisaoPorUf.get(item.uf) ?? null
              : null;
          const fill =
            camadaAnimada !== "nenhuma"
              ? "var(--map-neutral-fill)"
              : modoCor === "previsao"
                ? corMapaPrevisao(leituraPrev, metricaPrevisao)
                : corMapa(
                    modoCor,
                    est?.clima,
                    est?.nivel_max ?? null,
                    camadaTempo,
                    janelaChuva
                  );
          const selecionado = ufSelecionada === item.uf;
          const hovered = ufHovered === item.uf;
          const ehDf = item.uf === "DF";
          const ariaLabelUf = (() => {
            if (!est) return item.uf;
            if (modoCor === "previsao") {
              const diaTxt = rotuloDiaPrevisao ? ` (${rotuloDiaPrevisao})` : "";
              if (!leituraPrev) {
                return `${est.nome} (${est.uf}), capital ${est.capital}: sem previsão${diaTxt}`;
              }
              const metricaTxt =
                metricaPrevisao === "chuva"
                  ? `chuva ${formatarMedida(leituraPrev.chuva_mm, 1, "mm")}`
                  : metricaPrevisao === "min"
                    ? `mínima ${formatarMedida(leituraPrev.min, 1, "°C")}`
                    : `máxima ${formatarMedida(leituraPrev.max, 1, "°C")}`;
              return `${est.nome} (${est.uf}), previsão na capital ${est.capital}${diaTxt}: ${metricaTxt}`;
            }
            return `${est.nome} (${est.uf}): ${formatarMedida(est.clima.temperatura, 1, "°C")}`;
          })();
          return (
            <g key={item.key}>
              {ehDf && (
                <path
                  d={item.d}
                  className={`df-halo${selecionado ? " selected" : ""}${hovered ? " hovered" : ""}`}
                  aria-hidden="true"
                />
              )}
              <path
                d={item.d}
                fill={fill}
                className={`map-region${ehDf ? " df-region" : ""}${selecionado ? " selected" : ""}${hovered ? " hovered" : ""}`}
                data-uf={item.uf}
                tabIndex={0}
                role="button"
                aria-pressed={selecionado}
                aria-label={ariaLabelUf}
                onMouseEnter={(e) => item.uf && onEnter(item.uf, e.clientX, e.clientY)}
                onMouseMove={(e) => item.uf && onMove(item.uf, e.clientX, e.clientY)}
                onMouseLeave={onLeave}
                onFocus={(e) => {
                  if (!item.uf) return;
                  const rect = e.currentTarget.getBoundingClientRect();
                  onEnter(
                    item.uf,
                    rect.left + rect.width / 2,
                    rect.top + rect.height / 2
                  );
                }}
                onBlur={onLeave}
                onClick={() => item.uf && onClick(item.uf)}
                onKeyDown={(e) => {
                  if ((e.key === "Enter" || e.key === " ") && item.uf) {
                    e.preventDefault();
                    onClick(item.uf);
                  }
                }}
              />
            </g>
          );
        })}
      </g>
      {mostrarSetasVento && (
        <g className="wind-arrows-layer" aria-hidden="true">
          {caminhos.map((item) => {
            if (!item.uf || item.cx <= 0) return null;
            const vento = estadosPorUf.get(item.uf)?.clima.vento;
            if (!vento) return null;
            const ax = item.uf === "DF" ? item.cx + 35 : item.cx;
            const ay = item.uf === "DF" ? item.cy - 15 : item.cy + 13;
            if (vento.variavel) {
              return (
                <circle
                  key={`wind-${item.key}`}
                  cx={ax}
                  cy={ay}
                  r={4.2}
                  className="wind-vrb-marker"
                  data-wind-uf={item.uf}
                  data-wind-vrb="true"
                />
              );
            }
            const rumo = direcaoParaOndeVai(vento.direcao_graus);
            if (rumo === null) return null;
            return (
              <g
                key={`wind-${item.key}`}
                transform={`translate(${ax.toFixed(1)}, ${ay.toFixed(1)}) rotate(${rumo.toFixed(1)})`}
                data-wind-uf={item.uf}
                data-wind-from={vento.direcao_graus}
                data-wind-to={rumo}
              >
                <path
                  d="M0 6.5 L0 -5.5 M-3.5 -2 L0 -6.2 L3.5 -2"
                  className="wind-arrow-halo"
                />
                <path
                  d="M0 6.5 L0 -5.5 M-3.5 -2 L0 -6.2 L3.5 -2"
                  className="wind-arrow-stroke"
                />
              </g>
            );
          })}
        </g>
      )}

      {/* v3.4: Satélite ou Radar recortados ao Brasil (troca de quadro sem fusão; hachura por alfa só fora da cobertura) */}
      {(camadaAnimada === "satelite" || camadaAnimada === "radar") &&
        imagemRect && (
          <g clipPath={`url(#${clipId})`} style={{ pointerEvents: "none" }}>
            {camadaAnimada === "radar" && coberturaRadarOk && coberturaRadarUrl && (
              <rect
                x={viewBoxBounds.x}
                y={viewBoxBounds.y}
                width={viewBoxBounds.width}
                height={viewBoxBounds.height}
                fill={`url(#${patternSemRadarId})`}
                mask={`url(#${maskSemRadarId})`}
              />
            )}
            {imagemUrl && (
              <image
                href={imagemUrl}
                x={imagemRect.x}
                y={imagemRect.y}
                width={imagemRect.width}
                height={imagemRect.height}
                preserveAspectRatio="none"
                className={
                  camadaAnimada === "satelite"
                    ? "satellite-layer-img"
                    : "radar-layer-img"
                }
                onLoad={() => onImagemCarregada(imagemUrl)}
                onError={onImagemErro}
              />
            )}
          </g>
        )}

      {/* v3.4/v3.6: Nuvens previstas GFS (campo suave interpolado no espaço só para desenho, recortado ao Brasil) */}
      {camadaAnimada === "nuvens_gfs" && nuvensGfsDataUrl && (
        <g clipPath={`url(#${clipId})`} style={{ pointerEvents: "none" }}>
          <image
            href={nuvensGfsDataUrl}
            x={viewBoxBounds.x}
            y={viewBoxBounds.y}
            width={viewBoxBounds.width}
            height={viewBoxBounds.height}
            preserveAspectRatio="none"
            className="gfs-clouds-layer-img"
          />
        </g>
      )}

      {/* v3.4: Avisos oficiais (SIGMET cor própria de aviação; INMET cor por severidade) */}
      {camadaAnimada === "avisos" && avisosRenderizados.length > 0 && (
        <g className="warnings-overlay-layer">
          {avisosRenderizados.map((av) => {
            const ativo = avisoSelecionadoId === av.id;
            const ehSigmet = av.fonte.toLowerCase() === "sigmet";
            const sev = (av.severidade ?? "").toLowerCase();
            const cor = ehSigmet
              ? "#7c3aed"
              : sev.includes("grande") || sev.includes("vermelho") || sev.includes("high")
                ? "#dc2626"
                : sev.includes("perigo") || sev.includes("laranja") || sev.includes("mod")
                  ? "#ea580c"
                  : "#ca8a04";
            return (
              <g key={av.id}>
                {/* Preenchimento sem capturar ponteiro: clicar no estado embaixo continua abrindo o estado */}
                <path
                  d={av.d}
                  fill={cor}
                  fillOpacity={ativo ? 0.36 : av.programado ? 0.08 : 0.18}
                  stroke="none"
                  className="warning-polygon"
                  style={{ pointerEvents: "none" }}
                />
                {/* Borda clicável para destacar o aviso sem bloquear o interior do estado */}
                <path
                  d={av.d}
                  fill="none"
                  stroke={cor}
                  strokeWidth={ativo ? 3 : 1.7}
                  strokeDasharray={av.programado ? "6 4" : undefined}
                  className="warning-polygon-border"
                  style={{ pointerEvents: "stroke" }}
                  onClick={(e) => {
                    e.stopPropagation();
                    onSelecionarAviso(ativo ? null : av.id);
                  }}
                >
                  <title>{av.evento}</title>
                </path>
                {av.movimentoGraus !== null && av.cx > -500 && av.cy > -500 && (
                  <g
                    transform={`translate(${av.cx.toFixed(1)}, ${av.cy.toFixed(1)}) rotate(${av.movimentoGraus.toFixed(1)})`}
                    style={{ pointerEvents: "none" }}
                  >
                    <path
                      d="M0 9 L0 -8 M-4 -4 L0 -9 L4 -4"
                      className="wind-arrow-halo"
                    />
                    <path
                      d="M0 9 L0 -8 M-4 -4 L0 -9 L4 -4"
                      className="wind-arrow-stroke"
                    />
                  </g>
                )}
              </g>
            );
          })}
        </g>
      )}

      {/* Divisas estaduais desenhadas POR CIMA das camadas de imagem/nuvens com contorno legível */}
      {camadaAnimada !== "nenhuma" && (
        <g className="map-borders-overlay" aria-hidden="true" style={{ pointerEvents: "none" }}>
          {caminhos.map((item) => (
            <g key={`bdr-${item.key}`}>
              <path d={item.d} className="map-border-halo" />
              <path d={item.d} className="map-border-line" />
            </g>
          ))}
        </g>
      )}

      {/* Siglas dos estados sempre POR CIMA de todas as camadas, com halo de contraste */}
      <g className="map-labels" aria-hidden="true">
        {caminhos.map((item) => {
          if (!item.uf || item.cx <= 0) return null;
          const valorPrevCurto =
            modoCor === "previsao" && camadaAnimada === "nenhuma"
              ? formatarValorCurtoMapaPrevisao(
                  leiturasPrevisaoPorUf.get(item.uf) ?? null,
                  metricaPrevisao
                )
              : null;
          if (item.uf === "DF") {
            const x1 = item.cx + 6.5;
            const y1 = item.cy - 3.5;
            const x2 = item.cx + 19;
            const y2 = item.cy - 14.5;
            const selecionado = ufSelecionada === "DF";
            const hovered = ufHovered === "DF";
            return (
              <g
                key={`lbl-${item.key}`}
                className={`map-df-callout${selecionado ? " selected" : ""}${hovered ? " hovered" : ""}`}
                onMouseEnter={(e) => onEnter("DF", e.clientX, e.clientY)}
                onMouseMove={(e) => onMove("DF", e.clientX, e.clientY)}
                onMouseLeave={onLeave}
                onClick={() => onClick("DF")}
              >
                <line
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  className="map-df-leader-halo"
                />
                <line
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  className="map-df-leader"
                />
                <text
                  x={x2 + 2.5}
                  y={y2 - 1}
                  className={`map-uf-label map-df-label${camadaAnimada !== "nenhuma" ? " over-layer" : ""}`}
                >
                  {modoCor === "previsao"
                    ? `DF ${valorPrevCurto ?? "—"}`
                    : "DF"}
                </text>
              </g>
            );
          }
          const ocultarValorInline = UFS_PEQUENAS_COSTA.has(item.uf);
          return (
            <g key={`lbl-${item.key}`}>
              <text
                x={item.cx}
                y={modoCor === "previsao" && !ocultarValorInline ? item.cy - 3 : item.cy}
                className={`map-uf-label${camadaAnimada !== "nenhuma" ? " over-layer" : ""}`}
              >
                {item.uf}
              </text>
              {modoCor === "previsao" &&
                camadaAnimada === "nenhuma" &&
                !ocultarValorInline && (
                  <text
                    x={item.cx}
                    y={item.cy + 8.5}
                    className="map-uf-value mono"
                    data-prev-uf={item.uf}
                  >
                    {valorPrevCurto ?? "—"}
                  </text>
                )}
            </g>
          );
        })}
      </g>
    </svg>
  );
});

export function MapaBrasil({
  geoBrasil,
  estados,
  estadosPorUf,
  previsaoCapitaisPorUf,
  erroPrevisaoCapitais = false,
  ufSelecionada,
  modoCor,
  camadaTempo,
  janelaChuva,
  carregando,
  onMudarModoCor,
  onMudarCamadaTempo,
  onMudarJanelaChuva,
  onTentarPrevisaoCapitais,
  onSelecionarUf,
}: MapaBrasilProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const clipId = useId();
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);

  // Estado v3.6 (modo Previsão no mapa do Brasil pelas capitais)
  const [metricaPrevisao, setMetricaPrevisao] =
    useState<MetricaPrevisaoMapa>("max");
  const [dataPrevisaoSelecionada, setDataPrevisaoSelecionada] = useState<
    string | null
  >(null);

  const dataHojeReferenciaMapa = useMemo(
    () => calcularDataHojeReferenciaMapa(previsaoCapitaisPorUf),
    [previsaoCapitaisPorUf]
  );

  const diasDisponiveisMapa = useMemo(
    () => listarDiasDisponiveisMapa(previsaoCapitaisPorUf),
    [previsaoCapitaisPorUf]
  );

  const diaPrevisaoAtivo = useMemo(() => {
    if (diasDisponiveisMapa.length === 0) return null;
    if (dataPrevisaoSelecionada) {
      const encontrado = diasDisponiveisMapa.find(
        (d) => d.data === dataPrevisaoSelecionada
      );
      if (encontrado) return encontrado;
    }
    const diaHoje = diasDisponiveisMapa.find((d) => d.ehHoje);
    return diaHoje ?? diasDisponiveisMapa[0];
  }, [diasDisponiveisMapa, dataPrevisaoSelecionada]);

  const dataPrevisaoAtiva = diaPrevisaoAtivo?.data ?? null;

  const { leiturasPrevisaoPorUf, previsaoTemParcial, previsaoTemVencida } =
    useMemo(() => {
      const mapa = new Map<string, LeituraPrevisaoMapaUf | null>();
      let temParcial = false;
      let temVencida = false;
      if (!dataPrevisaoAtiva) {
        return {
          leiturasPrevisaoPorUf: mapa,
          previsaoTemParcial: false,
          previsaoTemVencida: false,
        };
      }
      for (const [uf, prev] of previsaoCapitaisPorUf.entries()) {
        const leitura = obterPrevisaoUfNoDia(prev, dataPrevisaoAtiva);
        mapa.set(uf, leitura);
        if (leitura) {
          if (leitura.parcial) temParcial = true;
          if (leitura.vencida) temVencida = true;
        }
      }
      return {
        leiturasPrevisaoPorUf: mapa,
        previsaoTemParcial: temParcial,
        previsaoTemVencida: temVencida,
      };
    }, [previsaoCapitaisPorUf, dataPrevisaoAtiva]);

  const {
    avisoSelecionadoId,
    avisosVigentes,
    avisosAtualizadoEm,
    camadaAnimada,
    carregandoGrade,
    carregandoIndice,
    coberturaRadarOk,
    coberturaRadarUrl,
    erroGrade,
    erroImagem,
    erroRebuscaAvisos,
    erroRebuscaIndice,
    estadoAvisos,
    gradeVento,
    handleMudarCamadaAnimada,
    horarioImagemExibida,
    horarioSelecionadoRef,
    idxQuadroSeguro,
    imagemExibidaUrl,
    indiceCamadas,
    quadrosAtivos,
    reduzirMovimento,
    setAvisoSelecionadoId,
    setErroImagem,
    setIndiceQuadro,
    setTentativaAvisosSeq,
    setTocando,
    temaEscuro,
    tocando,
    leituraGradeHover,
    setLeituraGradeHover,
    tickRelogio,
  } = useCamadasTempo(modoCor, containerRef);

  const porCodigoIbge = useMemo(() => {
    const mapa = new Map<string, EstadoResumo>();
    for (const est of estados) {
      mapa.set(String(est.codigo_ibge), est);
    }
    return mapa;
  }, [estados]);

  const { caminhos, viewBox, viewBoxBounds, projecao, gerador } = useMemo<{
    caminhos: CaminhoUf[];
    viewBox: string;
    viewBoxBounds: RetanguloMapa;
    projecao: ReturnType<typeof geoMercator> | null;
    gerador: ReturnType<typeof geoPath> | null;
  }>(() => {
    const padraoBounds: RetanguloMapa = {
      x: -8,
      y: -8,
      width: LARGURA + 16,
      height: ALTURA + 16,
    };
    const padrao = `-8 -8 ${LARGURA + 16} ${ALTURA + 16}`;
    if (!geoBrasil || geoBrasil.features.length === 0) {
      return {
        caminhos: [],
        viewBox: padrao,
        viewBoxBounds: padraoBounds,
        projecao: null,
        gerador: null,
      };
    }
    const geoNormalizado = normalizarGeoJsonParaD3(geoBrasil);
    const proj = geoMercator().fitSize([LARGURA, ALTURA], geoNormalizado);
    const gen = geoPath(proj);
    const [[x0, y0], [x1, y1]] = gen.bounds(geoNormalizado);
    const pad = 8;
    const boundsValidos =
      Number.isFinite(x0) &&
      Number.isFinite(y0) &&
      Number.isFinite(x1) &&
      Number.isFinite(y1);
    const vbBounds: RetanguloMapa = boundsValidos
      ? {
          x: x0 - pad,
          y: y0 - pad,
          width: x1 - x0 + pad * 2,
          height: y1 - y0 + pad * 2,
        }
      : padraoBounds;
    const vb = `${vbBounds.x.toFixed(1)} ${vbBounds.y.toFixed(1)} ${vbBounds.width.toFixed(1)} ${vbBounds.height.toFixed(1)}`;

    const lista = geoNormalizado.features.map((feature, idx) => {
      const uf = extrairUf(feature, porCodigoIbge);
      const d = gen(feature) ?? "";
      const centroide = gen.centroid(feature);
      const cx = Number.isFinite(centroide[0]) ? centroide[0] : -999;
      const cy = Number.isFinite(centroide[1]) ? centroide[1] : -999;
      return {
        key: uf || String(feature.properties?.codarea ?? idx),
        uf,
        d,
        cx,
        cy,
      };
    });

    // Garante que o DF seja desenhado por último, sempre por cima de Goiás
    lista.sort((a, b) => (a.uf === "DF" ? 1 : b.uf === "DF" ? -1 : 0));

    return {
      caminhos: lista,
      viewBox: vb,
      viewBoxBounds: vbBounds,
      projecao: proj,
      gerador: gen,
    };
  }, [geoBrasil, porCodigoIbge]);

  const projetar = useCallback(
    (lonLat: [number, number]): [number, number] | null => {
      if (!projecao) return null;
      const res = projecao(lonLat);
      return res && Number.isFinite(res[0]) && Number.isFinite(res[1])
        ? [res[0], res[1]]
        : null;
    },
    [projecao]
  );

  const inverter = useCallback(
    (xy: [number, number]): [number, number] | null => {
      if (!projecao || !projecao.invert) return null;
      const res = projecao.invert(xy);
      return res && Number.isFinite(res[0]) && Number.isFinite(res[1])
        ? [res[0], res[1]]
        : null;
    },
    [projecao]
  );

  const imagemRect = useMemo(() => {
    if (camadaAnimada === "satelite") {
      return retanguloBbox3857NoMapa(
        indiceCamadas?.camadas.satelite?.bbox_3857,
        projetar
      );
    }
    if (camadaAnimada === "radar") {
      return retanguloBbox3857NoMapa(
        indiceCamadas?.camadas.radar?.bbox_3857,
        projetar
      );
    }
    return null;
  }, [camadaAnimada, indiceCamadas, projetar]);

  // Pré-computa a projeção inversa (lon, lat) uma única vez por geometria do mapa
  const gradeInversaGfs = useMemo<Float32Array | null>(() => {
    if (!projecao) return null;
    const total = GFS_CANVAS_LADO * GFS_CANVAS_LADO;
    const coords = new Float32Array(total * 2);
    for (let py = 0; py < GFS_CANVAS_LADO; py++) {
      const svgY =
        viewBoxBounds.y +
        ((py + 0.5) / GFS_CANVAS_LADO) * viewBoxBounds.height;
      for (let px = 0; px < GFS_CANVAS_LADO; px++) {
        const svgX =
          viewBoxBounds.x +
          ((px + 0.5) / GFS_CANVAS_LADO) * viewBoxBounds.width;
        const lonLat = inverter([svgX, svgY]);
        const idx = (py * GFS_CANVAS_LADO + px) * 2;
        if (lonLat) {
          coords[idx] = lonLat[0];
          coords[idx + 1] = lonLat[1];
        } else {
          coords[idx] = Number.NaN;
          coords[idx + 1] = Number.NaN;
        }
      }
    }
    return coords;
  }, [projecao, inverter, viewBoxBounds]);

  const canvasNuvensRef = useRef<{
    canvas: HTMLCanvasElement;
    ctx: CanvasRenderingContext2D;
    img: ImageData;
  } | null>(null);

  // Campo suave de nuvens previstas (grade GFS 0,5° interpolada bilinearmente no espaço só para desenho)
  const nuvensGfsDataUrl = useMemo<string | null>(() => {
    if (
      camadaAnimada !== "nuvens_gfs" ||
      !gradeVento ||
      gradeVento.nuvens.length === 0 ||
      !gradeInversaGfs ||
      typeof document === "undefined"
    ) {
      return null;
    }

    if (!canvasNuvensRef.current) {
      const canvas = document.createElement("canvas");
      canvas.width = GFS_CANVAS_LADO;
      canvas.height = GFS_CANVAS_LADO;
      const ctx = canvas.getContext("2d");
      if (!ctx) return null;
      const img = ctx.createImageData(GFS_CANVAS_LADO, GFS_CANVAS_LADO);
      canvasNuvensRef.current = { canvas, ctx, img };
    }

    const { canvas, ctx, img } = canvasNuvensRef.current;
    const data = img.data;
    const total = GFS_CANVAS_LADO * GFS_CANVAS_LADO;

    // Tom claro/neutro gradual com opacidade proporcional à cobertura (%) sem saturar em preto
    const rBase = temaEscuro ? 226 : 116;
    const gBase = temaEscuro ? 234 : 136;
    const bBase = temaEscuro ? 244 : 162;
    const alphaMax = temaEscuro ? 158 : 168;

    for (let i = 0; i < total; i++) {
      const off = i * 4;
      const lon = gradeInversaGfs[i * 2];
      const lat = gradeInversaGfs[i * 2 + 1];
      if (Number.isNaN(lon) || Number.isNaN(lat)) {
        data[off + 3] = 0;
        continue;
      }
      const pct = amostrarNuvensDesenho(gradeVento, lon, lat);
      if (pct === null || pct < 5) {
        data[off + 3] = 0;
        continue;
      }
      const t = Math.min(1, pct / 100);
      data[off] = rBase;
      data[off + 1] = gBase;
      data[off + 2] = bBase;
      data[off + 3] = Math.round(t * alphaMax);
    }

    ctx.putImageData(img, 0, 0);
    return canvas.toDataURL("image/png");
  }, [camadaAnimada, gradeVento, gradeInversaGfs, temaEscuro]);

  const avisosRenderizados = useMemo<AvisoRenderizado[]>(() => {
    if (camadaAnimada !== "avisos" || !gerador || avisosVigentes.length === 0) {
      return [];
    }
    const res: AvisoRenderizado[] = [];
    for (const av of avisosVigentes) {
      if (!av.poligono) continue;
      // Normaliza sentido dos anéis (CCW -> convenção D3) para não pintar o planeta inteiro
      const poligonoNormalizado = normalizarPoligonoAvisoParaD3(av.poligono);
      const d = gerador(poligonoNormalizado as never) ?? "";
      if (!d) continue;
      const c = gerador.centroid(poligonoNormalizado as never);
      res.push({
        id: av.id,
        fonte: av.fonte,
        evento: av.evento,
        severidade: av.severidade,
        d,
        cx: Number.isFinite(c[0]) ? c[0] : -999,
        cy: Number.isFinite(c[1]) ? c[1] : -999,
        movimentoGraus: av.movimento ? av.movimento.direcao_graus : null,
        programado: !avisoJaComecou(av),
      });
    }
    return res;
  }, [camadaAnimada, gerador, avisosVigentes]);

  const tooltipElRef = useRef<HTMLDivElement | null>(null);
  const ufTooltipRef = useRef<string | null>(null);

  const atualizarPosicaoTooltip = useCallback(
    (uf: string, clientX: number, clientY: number) => {
      const el = containerRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = Math.min(Math.max(clientX - rect.left + 14, 12), Math.max(12, rect.width - 285));
      const y = Math.min(Math.max(clientY - rect.top + 14, 12), Math.max(12, rect.height - 190));
      // Mesma UF: só move o tooltip no DOM (sem re-renderizar o mapa a cada movimento do mouse).
      const elTooltip = tooltipElRef.current;
      if (ufTooltipRef.current === uf && elTooltip) {
        elTooltip.style.left = `${x}px`;
        elTooltip.style.top = `${y}px`;
      } else {
        ufTooltipRef.current = uf;
        setTooltip({ uf, x, y });
      }

      // Lê o ponto de grade REAL mais próximo usando getScreenCTM().inverse() (respeita preserveAspectRatio="meet")
      if (
        (camadaAnimada === "vento" || camadaAnimada === "nuvens_gfs") &&
        gradeVento
      ) {
        const svgEl = el.querySelector<SVGSVGElement>("svg.brazil-svg");
        const ctm = svgEl?.getScreenCTM();
        if (svgEl && ctm) {
          const pt = svgEl.createSVGPoint();
          pt.x = clientX;
          pt.y = clientY;
          const svgPt = pt.matrixTransform(ctm.inverse());
          const lonLat = inverter([svgPt.x, svgPt.y]);
          setLeituraGradeHover(
            lonLat ? consultarPontoGradeMaisProximo(gradeVento, lonLat[0], lonLat[1]) : null
          );
        }
      } else {
        setLeituraGradeHover(null);
      }
    },
    [camadaAnimada, gradeVento, inverter]
  );

  const limparTooltip = useCallback(() => {
    ufTooltipRef.current = null;
    setTooltip(null);
    setLeituraGradeHover(null);
  }, []);

  const alternarTocar = useCallback(() => {
    if (!reduzirMovimento) setTocando((v) => !v);
  }, [reduzirMovimento, setTocando]);

  const mudarQuadro = useCallback(
    (idx: number) => {
      setTocando(false);
      setErroImagem(null);
      setIndiceQuadro(idx);
      horarioSelecionadoRef.current = quadrosAtivos[idx]?.horario ?? null;
    },
    [horarioSelecionadoRef, quadrosAtivos, setErroImagem, setIndiceQuadro, setTocando]
  );

  const tentarAvisosNovamente = useCallback(
    () => setTentativaAvisosSeq((n) => n + 1),
    [setTentativaAvisosSeq]
  );

  const estadoHover = tooltip ? estadosPorUf.get(tooltip.uf) ?? null : null;
  const leituraPrevHover =
    tooltip && modoCor === "previsao"
      ? leiturasPrevisaoPorUf.get(tooltip.uf) ?? null
      : null;

  return (
    <section className="panel map-panel" aria-labelledby="mapa-brasil-heading">
      <div className="panel-header">
        <div className="panel-title-group">
          <MapIcon size={18} className="section-icon" aria-hidden="true" />
          <h2 id="mapa-brasil-heading">Mapa Climático do Brasil</h2>
          <span className="panel-hint">
            {modoCor === "previsao"
              ? "Previsão na capital de cada estado • Toque ou passe o mouse para detalhes • Clique para abrir os municípios"
              : "Valores da capital de cada estado • Passe o mouse para detalhes • Clique para abrir os municípios"}
          </span>
        </div>

        <div className="map-controls">
          <ControlesCamadaMapa
            modoCor={modoCor}
            camadaTempo={camadaTempo}
            janelaChuva={janelaChuva}
            mostrarPrevisao
            onMudarModoCor={onMudarModoCor}
            onMudarCamadaTempo={onMudarCamadaTempo}
            onMudarJanelaChuva={onMudarJanelaChuva}
          />

          <label className="sr-only" htmlFor="selecionar-uf-rapido">
            Ir para estado
          </label>
          <select
            id="selecionar-uf-rapido"
            className="uf-select"
            value={ufSelecionada ?? ""}
            onChange={(e) => {
              if (e.target.value) {
                onSelecionarUf(e.target.value);
              }
            }}
          >
            <option value="">Selecionar UF...</option>
            {estados.map((est) => (
              <option key={est.uf} value={est.uf}>
                {est.nome} ({est.uf})
              </option>
            ))}
          </select>
        </div>
      </div>

      {modoCor === "previsao" && (
        <div className="forecast-map-bar" role="region" aria-label="Controles de previsão no mapa">
          {erroPrevisaoCapitais || diasDisponiveisMapa.length === 0 ? (
            <div className="timeout-banner forecast-map-error" role="alert" aria-live="polite">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>
                Previsão das capitais indisponível no momento. As UFs aparecem sem previsão.
              </span>
              {onTentarPrevisaoCapitais && (
                <button
                  type="button"
                  className="retry-inline-btn"
                  onClick={onTentarPrevisaoCapitais}
                >
                  <RefreshCw size={13} aria-hidden="true" />
                  Tentar de novo
                </button>
              )}
            </div>
          ) : (
            <div className="forecast-map-controls-row">
              <div
                className="mode-toggle mode-toggle-sub forecast-metric-toggle"
                role="group"
                aria-label="Métrica de previsão na capital"
              >
                <button
                  type="button"
                  className={`toggle-btn${metricaPrevisao === "max" ? " active" : ""}`}
                  aria-pressed={metricaPrevisao === "max"}
                  onClick={() => setMetricaPrevisao("max")}
                >
                  Máxima
                </button>
                <button
                  type="button"
                  className={`toggle-btn${metricaPrevisao === "min" ? " active" : ""}`}
                  aria-pressed={metricaPrevisao === "min"}
                  onClick={() => setMetricaPrevisao("min")}
                >
                  Mínima
                </button>
                <button
                  type="button"
                  className={`toggle-btn${metricaPrevisao === "chuva" ? " active" : ""}`}
                  aria-pressed={metricaPrevisao === "chuva"}
                  onClick={() => setMetricaPrevisao("chuva")}
                >
                  Chuva
                </button>
              </div>

              <div
                className="forecast-day-selector"
                role="group"
                aria-label="Escolher dia da previsão"
              >
                {diasDisponiveisMapa.map((d) => {
                  const ativo = diaPrevisaoAtivo?.data === d.data;
                  return (
                    <button
                      key={d.data}
                      type="button"
                      className={`forecast-day-chip${ativo ? " active" : ""}`}
                      aria-pressed={ativo}
                      aria-label={d.rotulo}
                      onClick={() => setDataPrevisaoSelecionada(d.data)}
                    >
                      {d.rotuloCurto}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {modoCor === "tempo" && (
        <PainelCamadasTempo
          indice={indiceCamadas}
          carregandoIndice={carregandoIndice}
          erroRebuscaIndice={erroRebuscaIndice}
          camadaAtiva={camadaAnimada}
          indiceQuadro={idxQuadroSeguro}
          horarioImagemExibida={horarioImagemExibida}
          tocando={tocando}
          reduzirMovimento={reduzirMovimento}
          gradeVento={gradeVento}
          carregandoGrade={carregandoGrade}
          erroGrade={erroGrade}
          erroImagem={erroImagem}
          coberturaRadarDesconhecida={camadaAnimada === "radar" && !coberturaRadarOk}
          avisosVigentes={avisosVigentes}
          estadoAvisos={estadoAvisos}
          erroRebuscaAvisos={erroRebuscaAvisos}
          avisosAtualizadoEm={avisosAtualizadoEm}
          avisoSelecionadoId={avisoSelecionadoId}
          onMudarCamada={handleMudarCamadaAnimada}
          onAlternarTocar={alternarTocar}
          onMudarQuadro={mudarQuadro}
          onSelecionarAviso={setAvisoSelecionadoId}
          onTentarAvisosNovamente={tentarAvisosNovamente}
          relogio={tickRelogio}
        />
      )}

      <div className="map-stage" ref={containerRef}>
        {!geoBrasil ? (
          <div className="map-placeholder">
            <p className="empty-state">
              {carregando
                ? "Carregando mapa do Brasil..."
                : "Mapa ainda indisponível. Aguardando dados do servidor."}
            </p>
          </div>
        ) : (
          <div
            className="map-layer-stack"
            style={{
              aspectRatio: `${viewBoxBounds.width} / ${viewBoxBounds.height}`,
              ["--map-aspect" as string]: String(
                viewBoxBounds.width / viewBoxBounds.height
              ),
            }}
            onTouchStart={(e) => {
              const t = e.touches[0];
              if (!t) return;
              const target = e.target as Element | null;
              const uf = target?.getAttribute("data-uf");
              if (uf) {
                atualizarPosicaoTooltip(uf, t.clientX, t.clientY);
              }
            }}
          >
            <MapaBrasilSvg
              caminhos={caminhos}
              viewBox={viewBox}
              viewBoxBounds={viewBoxBounds}
              clipId={clipId}
              estadosPorUf={estadosPorUf}
              ufSelecionada={ufSelecionada}
              ufHovered={tooltip?.uf ?? null}
              modoCor={modoCor}
              camadaTempo={camadaTempo}
              janelaChuva={janelaChuva}
              metricaPrevisao={metricaPrevisao}
              rotuloDiaPrevisao={diaPrevisaoAtivo?.rotulo ?? null}
              leiturasPrevisaoPorUf={leiturasPrevisaoPorUf}
              camadaAnimada={camadaAnimada}
              imagemUrl={imagemExibidaUrl}
              imagemRect={imagemRect}
              coberturaRadarUrl={coberturaRadarUrl}
              coberturaRadarOk={coberturaRadarOk}
              onImagemCarregada={() => {
                setErroImagem(null);
              }}
              onImagemErro={() =>
                setErroImagem("Não foi possível carregar a imagem deste quadro.")
              }
              nuvensGfsDataUrl={nuvensGfsDataUrl}
              avisosRenderizados={avisosRenderizados}
              avisoSelecionadoId={avisoSelecionadoId}
              onSelecionarAviso={setAvisoSelecionadoId}
              onEnter={atualizarPosicaoTooltip}
              onMove={atualizarPosicaoTooltip}
              onLeave={limparTooltip}
              onClick={onSelecionarUf}
            />
            {camadaAnimada === "vento" && gradeVento && (
              <CamadaVentoCanvas
                grade={gradeVento}
                viewBoxBounds={viewBoxBounds}
                tocando={tocando}
                reduzirMovimento={reduzirMovimento}
                projetar={projetar}
                inverter={inverter}
              />
            )}
          </div>
        )}

        {tooltip && estadoHover && (
          <TooltipMapaBrasil
            x={tooltip.x}
            y={tooltip.y}
            estadoHover={estadoHover}
            modoCor={modoCor}
            camadaTempo={camadaTempo}
            janelaChuva={janelaChuva}
            leituraPrevHover={leituraPrevHover}
            rotuloDiaPrevisao={diaPrevisaoAtivo?.rotulo ?? null}
            dataHojeReferenciaMapa={dataHojeReferenciaMapa}
            leituraGradeHover={leituraGradeHover}
            elementoRef={tooltipElRef}
          />
        )}
      </div>

      {modoCor === "previsao" &&
        camadaAnimada === "nenhuma" &&
        diasDisponiveisMapa.length > 0 && (
          <div
            className="forecast-map-values-strip"
            aria-label="Valores previstos por capital"
          >
            <div className="forecast-map-values-desktop">
              <span className="forecast-map-values-label">
                Costa leste e DF (previsão na capital):
              </span>
              <div className="forecast-map-chips">
                {UFS_COMPACTAS_DESKTOP.map((uf) => {
                  const leitura = leiturasPrevisaoPorUf.get(uf) ?? null;
                  const val = formatarValorCurtoMapaPrevisao(leitura, metricaPrevisao);
                  const cor = corMapaPrevisao(leitura, metricaPrevisao);
                  const est = estadosPorUf.get(uf);
                  return (
                    <button
                      key={`desk-${uf}`}
                      type="button"
                      className={`forecast-uf-chip${ufSelecionada === uf ? " selected" : ""}`}
                      onClick={() => onSelecionarUf(uf)}
                      aria-label={`${est?.nome ?? uf} (${uf}): ${val ?? "sem previsão"}`}
                    >
                      <i
                        className="swatch-dot"
                        style={{ background: cor }}
                        aria-hidden="true"
                      />
                      <span className="mono">{uf}</span>
                      <strong className="mono">{val ?? "sem prev."}</strong>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="forecast-map-values-mobile">
              <span className="forecast-map-values-label">
                Capitais ({diaPrevisaoAtivo?.rotulo ?? "Previsão"}):
              </span>
              <div className="forecast-map-chips">
                {estados.map((est) => {
                  const uf = est.uf.toUpperCase();
                  const leitura = leiturasPrevisaoPorUf.get(uf) ?? null;
                  const val = formatarValorCurtoMapaPrevisao(leitura, metricaPrevisao);
                  const cor = corMapaPrevisao(leitura, metricaPrevisao);
                  return (
                    <button
                      key={`mob-${uf}`}
                      type="button"
                      className={`forecast-uf-chip${ufSelecionada === uf ? " selected" : ""}`}
                      onClick={() => onSelecionarUf(uf)}
                      aria-label={`${est.nome} (${uf}): ${val ?? "sem previsão"}`}
                    >
                      <i
                        className="swatch-dot"
                        style={{ background: cor }}
                        aria-hidden="true"
                      />
                      <span className="mono">{uf}</span>
                      <strong className="mono">{val ?? "—"}</strong>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

      {camadaAnimada === "nenhuma" ? (
        <LegendaMapa
          modoCor={modoCor}
          camadaTempo={camadaTempo}
          janelaChuva={janelaChuva}
          metricaPrevisao={metricaPrevisao}
          rotuloDiaPrevisao={diaPrevisaoAtivo?.rotulo ?? null}
          previsaoTemParcial={previsaoTemParcial}
          previsaoTemVencida={previsaoTemVencida}
        />
      ) : (
        <div className="map-legend layer-map-legend" aria-label="Legenda da camada ativa">
          {camadaAnimada === "satelite" && (
            <div className="layer-legend-stack">
              <span className="legend-title">
                Satélite infravermelho (NASA GIBS · GOES-East Band 13): temperatura do
                topo das nuvens — <strong>não é medição de chuva nem alerta</strong>.
              </span>
              <div className="legend-swatches">
                <span className="legend-swatch">
                  <i className="swatch-dot" style={{ background: "#6b7280" }} />
                  Solo / nuvens baixas
                </span>
                <span className="legend-swatch">
                  <i className="swatch-dot" style={{ background: "#38bdf8" }} />
                  Nuvens médias
                </span>
                <span className="legend-swatch">
                  <i className="swatch-dot" style={{ background: "#22c55e" }} />
                  Topos frios
                </span>
                <span className="legend-swatch">
                  <i className="swatch-dot" style={{ background: "#facc15" }} />
                  Topos muito frios
                </span>
                <span className="legend-swatch">
                  <i className="swatch-dot" style={{ background: "#ef4444" }} />
                  Topos mais frios / altos
                </span>
              </div>
              <span className="legend-note">
                Cores oficiais da fonte com realce leve de contraste. Estados em base
                neutra.
              </span>
            </div>
          )}
          {camadaAnimada === "radar" && (
            <span>
              <strong>Radar de chuva:</strong> cores conforme a fonte; área hachurada
              indica sem cobertura de radar. Estados em base neutra.
            </span>
          )}
          {camadaAnimada === "vento" && (
            <span>
              <strong>Vento previsto (GFS 0,5°):</strong> setas e partículas apontam
              para onde o vento vai; comprimento indica intensidade. Estados em base
              neutra.
            </span>
          )}
          {camadaAnimada === "nuvens_gfs" && (
            <div className="layer-legend-stack">
              <span className="legend-title">
                Nuvens previstas (GFS 0,5°) — Cobertura total prevista (%)
              </span>
              <div className="legend-bar legend-gfs-cloud-bar" />
              <div className="legend-temp-ticks">
                <span>0%</span>
                <span>25%</span>
                <span>50%</span>
                <span>75%</span>
                <span>100%</span>
              </div>
              <span className="legend-note">
                Previsão interpolada e suavizada no espaço entre os pontos da grade
                apenas para desenho (valor real no toque/hover). Estados em base neutra.
              </span>
            </div>
          )}
          {camadaAnimada === "avisos" && (
            <span>
              <strong>Avisos oficiais:</strong> INMET usa cor por severidade; SIGMET
              (roxo) é <strong>aviso para aviação</strong> e não substitui os avisos do
              INMET; seta só quando a fonte informa movimento. Clique no interior para
              abrir o estado ou na borda/lista para destacar o aviso.
            </span>
          )}
        </div>
      )}
    </section>
  );
}
