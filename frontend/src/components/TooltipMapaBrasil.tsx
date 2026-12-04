import type { Ref } from "react";
import { Clock, Radio } from "lucide-react";
import type { LeituraPontoGradeVento } from "../camadasUtil";
import type { LeituraPrevisaoMapaUf } from "../previsaoUtil";
import { rotuloCondicaoMet, rotuloFusoHorario } from "../previsaoUtil";
import type { CamadaTempo, EstadoResumo, JanelaChuva, ModoCor } from "../tipos";
import {
  formatarListaFontes,
  formatarMedida,
  resumoFontesClima,
  rotuloNivel,
  rotuloTipo,
  textoObservacao,
} from "../util";
import { TooltipTempo } from "./TooltipTempo";

interface TooltipMapaBrasilProps {
  /** Posição em px dentro do palco do mapa. */
  x: number;
  y: number;
  estadoHover: EstadoResumo;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  leituraPrevHover: LeituraPrevisaoMapaUf | null;
  rotuloDiaPrevisao: string | null;
  dataHojeReferenciaMapa: string | null;
  leituraGradeHover: LeituraPontoGradeVento | null;
  /** Raiz do tooltip: o mapa move `left/top` direto no DOM enquanto a UF não muda. */
  elementoRef?: Ref<HTMLDivElement>;
}

/** Tooltip flutuante do mapa do Brasil (hover/foco/toque numa UF). */
export function TooltipMapaBrasil({
  x,
  y,
  estadoHover,
  modoCor,
  camadaTempo,
  janelaChuva,
  leituraPrevHover,
  rotuloDiaPrevisao,
  dataHojeReferenciaMapa,
  leituraGradeHover,
  elementoRef,
}: TooltipMapaBrasilProps) {
  const obsHover = textoObservacao(estadoHover.clima);

  return (
    <div
      ref={elementoRef}
      className="map-tooltip"
      style={{ left: `${x}px`, top: `${y}px` }}
      role="tooltip"
    >
      <div className="tooltip-head">
        <strong>
          {estadoHover.nome} ({estadoHover.uf})
        </strong>
        <span className="tooltip-sub">
          {modoCor === "previsao"
            ? `Previsão na capital: ${estadoHover.capital}${rotuloDiaPrevisao ? ` · ${rotuloDiaPrevisao}` : ""}`
            : `Valor da capital: ${estadoHover.capital} · ${estadoHover.regiao}`}
        </span>
      </div>

      {modoCor === "previsao" ? (
        leituraPrevHover ? (
          <>
            <div className="tooltip-metrics">
              <div>
                <span>Condição</span>
                <strong>
                  {rotuloCondicaoMet(
                    leituraPrevHover.condicao,
                    leituraPrevHover.trovoada
                  )}
                </strong>
              </div>
              <div>
                <span>Máx. / Mín.</span>
                <strong className="mono">
                  {formatarMedida(leituraPrevHover.max, 1, "°C")} /{" "}
                  {formatarMedida(leituraPrevHover.min, 1, "°C")}
                </strong>
              </div>
              <div>
                <span>Chuva (dia)</span>
                <strong className="mono">
                  {formatarMedida(leituraPrevHover.chuva_mm, 1, "mm")}
                </strong>
              </div>
              <div>
                <span>
                  {leituraPrevHover.origem === "hoje"
                    ? "Chuva restante"
                    : "Vento máx."}
                </span>
                <strong className="mono">
                  {leituraPrevHover.origem === "hoje"
                    ? formatarMedida(
                        leituraPrevHover.chuva_restante_mm,
                        1,
                        "mm"
                      )
                    : formatarMedida(
                        leituraPrevHover.vento_max_kmh,
                        1,
                        "km/h"
                      )}
                </strong>
              </div>
            </div>
            <div className="tooltip-provenance">
              <div className="tooltip-sources">
                Previsão · Fontes:{" "}
                <strong>{formatarListaFontes(leituraPrevHover.fontes)}</strong>
              </div>
              {leituraPrevHover.parcial && (
                <div className="tooltip-stale">
                  <Clock size={12} aria-hidden="true" />
                  <span>
                    {leituraPrevHover.origem === "hoje" &&
                    leituraPrevHover.cobertura_h !== null
                      ? `Parte do dia (${leituraPrevHover.cobertura_h} h de 24 h)`
                      : "Resto do dia (parcial)"}
                  </span>
                </div>
              )}
              {leituraPrevHover.aproximado && (
                <div className="tooltip-stale">
                  <span>Valores aproximados (blocos de 6 h)</span>
                </div>
              )}
              {leituraPrevHover.vencida && (
                <div className="tooltip-stale">
                  <Clock size={12} aria-hidden="true" />
                  <span>Previsão vencida/desatualizada</span>
                </div>
              )}
              {dataHojeReferenciaMapa &&
                leituraPrevHover.dataHojeLocalUf &&
                leituraPrevHover.dataHojeLocalUf !== dataHojeReferenciaMapa && (
                  <div className="tooltip-stale">
                    <span>
                      No fuso local (
                      {rotuloFusoHorario(leituraPrevHover.fusoUf) ??
                        leituraPrevHover.fusoUf ??
                        "local"}
                      ), hoje é{" "}
                      {leituraPrevHover.dataHojeLocalUf.slice(8, 10)}/
                      {leituraPrevHover.dataHojeLocalUf.slice(5, 7)}
                    </span>
                  </div>
                )}
            </div>
          </>
        ) : (
          <div className="tooltip-provenance">
            <div className="tooltip-sources">
              Sem previsão disponível para este dia na capital.
            </div>
          </div>
        )
      ) : modoCor === "tempo" ? (
        <>
          <TooltipTempo
            clima={estadoHover.clima}
            camadaTempo={camadaTempo}
            janelaChuva={janelaChuva}
          />
          {leituraGradeHover && (
            <div className="tooltip-grid-point mono">
              <span>
                Grade GFS ({leituraGradeHover.lat.toFixed(1)}°,{" "}
                {leituraGradeHover.lon.toFixed(1)}°):
              </span>
              {leituraGradeHover.velocidadeKmh !== null && (
                <span>
                  {" "}
                  Vento {leituraGradeHover.velocidadeKmh.toFixed(1)} km/h
                  {leituraGradeHover.direcaoParaGraus !== null
                    ? ` (${Math.round(leituraGradeHover.direcaoParaGraus)}°)`
                    : ""}
                </span>
              )}
              {leituraGradeHover.nuvensPct !== null && (
                <span> · Nuvens {Math.round(leituraGradeHover.nuvensPct)}%</span>
              )}
            </div>
          )}
        </>
      ) : (
        <>
          <div className="tooltip-metrics">
            <div>
              <span>Temp.</span>
              <strong className="mono">
                {formatarMedida(estadoHover.clima.temperatura, 1, "°C")}
              </strong>
            </div>
            <div>
              <span>Umidade</span>
              <strong className="mono">
                {formatarMedida(estadoHover.clima.umidade, 0, "%")}
              </strong>
            </div>
            <div>
              <span>Chuva</span>
              <strong className="mono">
                {formatarMedida(estadoHover.clima.chuva_mm, 1, "mm")}
              </strong>
            </div>
            <div>
              <span>Vento</span>
              <strong className="mono">
                {formatarMedida(estadoHover.clima.vento_kmh, 1, "km/h")}
              </strong>
            </div>
          </div>

          <div className="tooltip-provenance">
            <div className="tooltip-sources">
              Fontes: <strong>{resumoFontesClima(estadoHover.clima)}</strong>
            </div>
            {obsHover && (
              <div className="tooltip-observed">
                <Radio size={12} aria-hidden="true" />
                <span>{obsHover}</span>
              </div>
            )}
            {estadoHover.clima.desatualizado && (
              <div className="tooltip-stale">
                <Clock size={12} aria-hidden="true" />
                <span>Dado desatualizado</span>
              </div>
            )}
          </div>
        </>
      )}

      {estadoHover.alertas.length > 0 ? (
        <div className="tooltip-alerts">
          <span className="tooltip-alerts-title">
            Alertas ({estadoHover.alertas.length}):
          </span>
          <ul>
            {estadoHover.alertas.slice(0, 2).map((a, i) => (
              <li key={`${a.tipo}-${i}`} className={`t-alert-${a.nivel}`}>
                [{rotuloNivel(a.nivel)}] {rotuloTipo(a.tipo)} — {a.mensagem}
              </li>
            ))}
            {estadoHover.alertas.length > 2 && (
              <li className="t-alert-more">
                +{estadoHover.alertas.length - 2} alerta(s)
              </li>
            )}
          </ul>
        </div>
      ) : (
        <div className="tooltip-ok">Sem alertas ativos</div>
      )}
    </div>

  );
}
