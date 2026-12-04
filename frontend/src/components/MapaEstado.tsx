import { memo, useCallback, useMemo, useRef, useState } from "react";
import { geoMercator, geoPath } from "d3-geo";
import { Clock, Radio } from "lucide-react";
import type {
  CamadaTempo,
  EstadoGeoJson,
  JanelaChuva,
  ModoCor,
  Municipio,
} from "../tipos";
import {
  corMapa,
  direcaoParaOndeVai,
  formatarMedida,
  normalizarGeoJsonParaD3,
  resumoFontesClima,
  rotuloNivel,
  textoObservacao,
} from "../util";
import { TooltipTempo } from "./TooltipTempo";

interface MapaEstadoProps {
  nomeEstado: string;
  ehDf: boolean;
  geoEstado: EstadoGeoJson | null;
  municipiosPorId: ReadonlyMap<string, Municipio>;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  localDestacadoId: string | null;
  localSelecionadoId?: string | null;
  carregandoGeo: boolean;
  onDestacarLocal: (id: string | null) => void;
  onSelecionarLocal?: (id: string) => void;
}

interface CaminhoLocal {
  id: string;
  nomeFallback: string;
  d: string;
  cx: number;
  cy: number;
}

interface SetaVentoLocal {
  id: string;
  cx: number;
  cy: number;
  rumo: number | null;
  variavel: boolean;
  direcaoOrigem: number | null;
}

interface TooltipLocal {
  id: string;
  nomeFallback: string;
  x: number;
  y: number;
}

const LARGURA = 520;
const ALTURA = 460;

interface MapaEstadoSvgProps {
  nomeEstado: string;
  ehDf: boolean;
  caminhos: readonly CaminhoLocal[];
  viewBox: string;
  municipiosPorId: ReadonlyMap<string, Municipio>;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  setasVento: readonly SetaVentoLocal[];
  localDestacadoId: string | null;
  localSelecionadoId?: string | null;
  onEnter: (id: string, nomeFallback: string, clientX: number, clientY: number) => void;
  onMove: (id: string, nomeFallback: string, clientX: number, clientY: number) => void;
  onLeave: () => void;
  onClick?: (id: string) => void;
}

const MapaEstadoSvg = memo(function MapaEstadoSvg({
  nomeEstado,
  ehDf,
  caminhos,
  viewBox,
  municipiosPorId,
  modoCor,
  camadaTempo,
  janelaChuva,
  setasVento,
  localDestacadoId,
  localSelecionadoId,
  onEnter,
  onMove,
  onLeave,
  onClick,
}: MapaEstadoSvgProps) {
  const muitasFeicoes = caminhos.length > 120;

  return (
    <svg
      className={`state-svg${muitasFeicoes ? " dense-map" : ""}`}
      viewBox={viewBox}
      preserveAspectRatio="xMidYMid meet"
      role="img"
      aria-label={`Mapa de ${ehDf ? "Regiões Administrativas" : "municípios"} de ${nomeEstado}${
        muitasFeicoes
          ? ". Visualização complementar: para navegar pelo teclado, use a tabela com busca abaixo."
          : ""
      }`}
    >
      <g>
        {caminhos.map((item) => {
          const local = municipiosPorId.get(item.id);
          const fill = corMapa(
            modoCor,
            local?.clima,
            local?.nivel_max ?? null,
            camadaTempo,
            janelaChuva
          );
          const destacado =
            localDestacadoId === item.id || localSelecionadoId === item.id;
          return (
            <path
              key={item.id}
              d={item.d}
              fill={fill}
              data-local-id={item.id}
              tabIndex={muitasFeicoes ? undefined : 0}
              role={onClick && !muitasFeicoes ? "button" : undefined}
              aria-label={
                muitasFeicoes
                  ? undefined
                  : local
                    ? `${local.nome}: ${formatarMedida(local.clima.temperatura, 1, "°C")}`
                    : item.nomeFallback
              }
              className={`map-region local-region${destacado ? " highlighted" : ""}`}
              onMouseEnter={(e) =>
                onEnter(item.id, item.nomeFallback, e.clientX, e.clientY)
              }
              onMouseMove={(e) =>
                onMove(item.id, item.nomeFallback, e.clientX, e.clientY)
              }
              onMouseLeave={onLeave}
              onClick={onClick ? () => onClick(item.id) : undefined}
              onKeyDown={
                onClick
                  ? (e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onClick(item.id);
                      }
                    }
                  : undefined
              }
              onFocus={
                muitasFeicoes
                  ? undefined
                  : (e) => {
                      const rect = e.currentTarget.getBoundingClientRect();
                      onEnter(
                        item.id,
                        item.nomeFallback,
                        rect.left + rect.width / 2,
                        rect.top + rect.height / 2
                      );
                    }
              }
              onBlur={muitasFeicoes ? undefined : onLeave}
            />
          );
        })}
      </g>

      {setasVento.length > 0 && (
        <g className="wind-arrows-layer" aria-hidden="true">
          {setasVento.map((s) =>
            s.variavel ? (
              <circle
                key={`w-${s.id}`}
                cx={s.cx}
                cy={s.cy}
                r={3.5}
                className="wind-vrb-marker"
                data-wind-local={s.id}
                data-wind-vrb="true"
              />
            ) : s.rumo !== null ? (
              <g
                key={`w-${s.id}`}
                transform={`translate(${s.cx.toFixed(1)}, ${s.cy.toFixed(1)}) rotate(${s.rumo.toFixed(1)})`}
                data-wind-local={s.id}
                data-wind-from={s.direcaoOrigem ?? undefined}
                data-wind-to={s.rumo}
              >
                <path
                  d="M0 5.5 L0 -4.8 M-3 -1.6 L0 -5.4 L3 -1.6"
                  className="wind-arrow-halo"
                />
                <path
                  d="M0 5.5 L0 -4.8 M-3 -1.6 L0 -5.4 L3 -1.6"
                  className="wind-arrow-stroke"
                />
              </g>
            ) : null
          )}
        </g>
      )}
    </svg>
  );
});

export function MapaEstado({
  nomeEstado,
  ehDf,
  geoEstado,
  municipiosPorId,
  modoCor,
  camadaTempo,
  janelaChuva,
  localDestacadoId,
  localSelecionadoId,
  carregandoGeo,
  onDestacarLocal,
  onSelecionarLocal,
}: MapaEstadoProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const [tooltip, setTooltip] = useState<TooltipLocal | null>(null);

  const { caminhos, viewBox } = useMemo<{
    caminhos: CaminhoLocal[];
    viewBox: string;
  }>(() => {
    const padrao = `-8 -8 ${LARGURA + 16} ${ALTURA + 16}`;
    if (!geoEstado || geoEstado.features.length === 0) {
      return { caminhos: [], viewBox: padrao };
    }
    const geoNormalizado = normalizarGeoJsonParaD3(geoEstado);
    const projecao = geoMercator().fitSize([LARGURA, ALTURA], geoNormalizado);
    const gerador = geoPath(projecao);
    const [[x0, y0], [x1, y1]] = gerador.bounds(geoNormalizado);
    const pad = 8;
    const vb =
      Number.isFinite(x0) && Number.isFinite(y0) && Number.isFinite(x1) && Number.isFinite(y1)
        ? `${(x0 - pad).toFixed(1)} ${(y0 - pad).toFixed(1)} ${(x1 - x0 + pad * 2).toFixed(1)} ${(y1 - y0 + pad * 2).toFixed(1)}`
        : padrao;

    const lista = geoNormalizado.features.map((feature, idx) => {
      const id = String(feature.properties?.codarea ?? idx);
      const nomeFallback =
        typeof feature.properties?.nome === "string" && feature.properties.nome.trim()
          ? feature.properties.nome
          : `${ehDf ? "Região" : "Município"} ${id}`;
      const d = gerador(feature) ?? "";
      const centroide = gerador.centroid(feature);
      const cx = Number.isFinite(centroide[0]) ? centroide[0] : -999;
      const cy = Number.isFinite(centroide[1]) ? centroide[1] : -999;
      return { id, nomeFallback, d, cx, cy };
    });

    return { caminhos: lista, viewBox: vb };
  }, [geoEstado, ehDf]);

  const mostrarSetasVento = modoCor === "tempo" && camadaTempo === "ventos";

  const { setasVento, totalComVento } = useMemo<{
    setasVento: SetaVentoLocal[];
    totalComVento: number;
  }>(() => {
    if (!mostrarSetasVento || caminhos.length === 0) {
      return { setasVento: [], totalComVento: 0 };
    }

    const candidatas: Array<SetaVentoLocal & { velocidade: number }> = [];
    for (const item of caminhos) {
      if (item.cx <= -900 || item.cy <= -900) continue;
      const v = municipiosPorId.get(item.id)?.clima.vento;
      if (!v) continue;
      const variavel = Boolean(v.variavel);
      const rumo = variavel ? null : direcaoParaOndeVai(v.direcao_graus);
      if (!variavel && rumo === null) continue;
      candidatas.push({
        id: item.id,
        cx: item.cx,
        cy: item.cy,
        rumo,
        variavel,
        direcaoOrigem: v.direcao_graus,
        velocidade: typeof v.velocidade_kmh === "number" ? v.velocidade_kmh : -1,
      });
    }

    if (candidatas.length <= 40) {
      return { setasVento: candidatas, totalComVento: candidatas.length };
    }

    // Amostragem espacial em grade (34x34 no espaço SVG), priorizando maior velocidade por célula
    const celula = 34;
    const porCelula = new Map<string, (typeof candidatas)[number]>();
    for (const c of candidatas) {
      const gx = Math.floor(c.cx / celula);
      const gy = Math.floor(c.cy / celula);
      const chave = `${gx},${gy}`;
      const atual = porCelula.get(chave);
      if (!atual || c.velocidade > atual.velocidade) {
        porCelula.set(chave, c);
      }
    }

    return {
      setasVento: Array.from(porCelula.values()),
      totalComVento: candidatas.length,
    };
  }, [mostrarSetasVento, caminhos, municipiosPorId]);

  const posicionarTooltip = useCallback(
    (id: string, nomeFallback: string, clientX: number, clientY: number) => {
      const el = wrapRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = Math.min(Math.max(clientX - rect.left + 12, 10), Math.max(10, rect.width - 260));
      const y = Math.min(Math.max(clientY - rect.top + 12, 10), Math.max(10, rect.height - 230));
      setTooltip({ id, nomeFallback, x, y });
    },
    []
  );

  const handleEnter = useCallback(
    (id: string, nomeFallback: string, clientX: number, clientY: number) => {
      onDestacarLocal(id);
      posicionarTooltip(id, nomeFallback, clientX, clientY);
    },
    [onDestacarLocal, posicionarTooltip]
  );

  const handleLeave = useCallback(() => {
    onDestacarLocal(null);
    setTooltip(null);
  }, [onDestacarLocal]);

  const localHover = tooltip ? municipiosPorId.get(tooltip.id) ?? null : null;
  const obsHover = localHover ? textoObservacao(localHover.clima) : null;

  return (
    <div className="state-map-box" ref={wrapRef}>
      {carregandoGeo ? (
        <p className="empty-state">
          Carregando malha de {ehDf ? "Regiões Administrativas" : "municípios"}...
        </p>
      ) : !geoEstado || caminhos.length === 0 ? (
        <p className="empty-state">
          Mapa de {ehDf ? "Regiões Administrativas" : "municípios"} indisponível para
          este estado.
        </p>
      ) : (
        <MapaEstadoSvg
          nomeEstado={nomeEstado}
          ehDf={ehDf}
          caminhos={caminhos}
          viewBox={viewBox}
          municipiosPorId={municipiosPorId}
          modoCor={modoCor}
          camadaTempo={camadaTempo}
          janelaChuva={janelaChuva}
          setasVento={setasVento}
          localDestacadoId={localDestacadoId}
          localSelecionadoId={localSelecionadoId}
          onEnter={handleEnter}
          onMove={posicionarTooltip}
          onLeave={handleLeave}
          onClick={onSelecionarLocal}
        />
      )}

      {mostrarSetasVento && totalComVento > setasVento.length && (
        <div className="wind-sample-note" role="note">
          Setas de vento: exibindo {setasVento.length} de {totalComVento}{" "}
          {ehDf ? "regiões" : "cidades"} (amostragem visual; passe o mouse para
          ver cada {ehDf ? "região" : "cidade"}).
        </div>
      )}

      {tooltip && (
        <div
          className="map-tooltip map-tooltip-sm"
          style={{ left: `${tooltip.x}px`, top: `${tooltip.y}px` }}
          role="tooltip"
        >
          <div className="tooltip-head">
            <strong>{localHover?.nome ?? tooltip.nomeFallback}</strong>
            {localHover?.mesorregiao && (
              <span className="tooltip-sub">{localHover.mesorregiao}</span>
            )}
          </div>

          {localHover ? (
            <>
              {modoCor === "tempo" ? (
                <TooltipTempo
                  clima={localHover.clima}
                  camadaTempo={camadaTempo}
                  janelaChuva={janelaChuva}
                />
              ) : (
                <>
                  <div className="tooltip-metrics">
                    <div>
                      <span>Temp.</span>
                      <strong className="mono">
                        {formatarMedida(localHover.clima.temperatura, 1, "°C")}
                      </strong>
                    </div>
                    <div>
                      <span>Umidade</span>
                      <strong className="mono">
                        {formatarMedida(localHover.clima.umidade, 0, "%")}
                      </strong>
                    </div>
                    <div>
                      <span>Chuva</span>
                      <strong className="mono">
                        {formatarMedida(localHover.clima.chuva_mm, 1, "mm")}
                      </strong>
                    </div>
                    <div>
                      <span>Vento</span>
                      <strong className="mono">
                        {formatarMedida(localHover.clima.vento_kmh, 1, "km/h")}
                      </strong>
                    </div>
                  </div>

                  <div className="tooltip-provenance">
                    <div className="tooltip-sources">
                      Fontes: <strong>{resumoFontesClima(localHover.clima)}</strong>
                    </div>
                    {obsHover && (
                      <div className="tooltip-observed">
                        <Radio size={12} aria-hidden="true" />
                        <span>{obsHover}</span>
                      </div>
                    )}
                    {localHover.clima.desatualizado && (
                      <div className="tooltip-stale">
                        <Clock size={12} aria-hidden="true" />
                        <span>Dado desatualizado</span>
                      </div>
                    )}
                  </div>
                </>
              )}

              {localHover.nivel_max ? (
                <div className={`tooltip-level-tag ${localHover.nivel_max}`}>
                  Alerta {rotuloNivel(localHover.nivel_max)} ({localHover.alertas.length})
                </div>
              ) : (
                <div className="tooltip-ok">Sem alertas</div>
              )}
            </>
          ) : (
            <div className="tooltip-sub">sem dado</div>
          )}
        </div>
      )}
    </div>
  );
}
