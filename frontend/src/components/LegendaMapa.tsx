import { memo } from "react";
import type { CamadaTempo, JanelaChuva, MetricaPrevisaoMapa, ModoCor } from "../tipos";
import { COR_SEM_DADO } from "../util";

interface LegendaMapaProps {
  modoCor: ModoCor;
  camadaTempo?: CamadaTempo;
  janelaChuva?: JanelaChuva;
  metricaPrevisao?: MetricaPrevisaoMapa;
  rotuloDiaPrevisao?: string | null;
  previsaoTemParcial?: boolean;
  previsaoTemVencida?: boolean;
}

export const LegendaMapa = memo(function LegendaMapa({
  modoCor,
  camadaTempo = "ventos",
  janelaChuva = "agora",
  metricaPrevisao = "max",
  rotuloDiaPrevisao = null,
  previsaoTemParcial = false,
  previsaoTemVencida = false,
}: LegendaMapaProps) {
  if (modoCor === "previsao") {
    const sufixoDia = rotuloDiaPrevisao ? ` · ${rotuloDiaPrevisao}` : "";
    const notasEstado: string[] = [];
    if (previsaoTemParcial) {
      notasEstado.push("Inclui capitais com previsão parcial (parte do dia).");
    }
    if (previsaoTemVencida) {
      notasEstado.push("Inclui capitais com previsão vencida/desatualizada.");
    }

    if (metricaPrevisao === "chuva") {
      return (
        <div className="map-legend" aria-label="Legenda de previsão de chuva na capital">
          <span className="legend-title">
            Previsão na capital — Chuva acumulada no dia (mm){sufixoDia}
          </span>
          <div className="legend-bar legend-rain-bar" />
          <div className="legend-temp-ticks">
            <span>0</span>
            <span>0,5</span>
            <span>5</span>
            <span>15</span>
            <span>30</span>
            <span>50+ mm</span>
          </div>
          <div className="legend-swatches legend-extra-row">
            <span className="legend-swatch">
              <i className="swatch-dot" style={{ background: COR_SEM_DADO }} />
              Sem previsão
            </span>
          </div>
          {notasEstado.length > 0 && (
            <span className="legend-note">{notasEstado.join(" ")}</span>
          )}
        </div>
      );
    }

    const tituloTemp =
      metricaPrevisao === "min"
        ? `Previsão na capital — Temperatura mínima (°C)${sufixoDia}`
        : `Previsão na capital — Temperatura máxima (°C)${sufixoDia}`;

    return (
      <div className="map-legend" aria-label="Legenda de previsão de temperatura na capital">
        <span className="legend-title">{tituloTemp}</span>
        <div className="legend-temp-bar" />
        <div className="legend-temp-ticks">
          <span>14°</span>
          <span>20°</span>
          <span>25°</span>
          <span>29°</span>
          <span>33°</span>
          <span>37°</span>
          <span>41°+</span>
        </div>
        <div className="legend-swatches legend-extra-row">
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: COR_SEM_DADO }} />
            Sem previsão
          </span>
        </div>
        {notasEstado.length > 0 && (
          <span className="legend-note">{notasEstado.join(" ")}</span>
        )}
      </div>
    );
  }

  if (modoCor === "temperatura") {
    return (
      <div className="map-legend" aria-label="Legenda de temperatura">
        <span className="legend-title">Temperatura (°C)</span>
        <div className="legend-temp-bar" />
        <div className="legend-temp-ticks">
          <span>14°</span>
          <span>20°</span>
          <span>25°</span>
          <span>29°</span>
          <span>33°</span>
          <span>37°</span>
          <span>41°+</span>
        </div>
      </div>
    );
  }

  if (modoCor === "alerta") {
    return (
      <div className="map-legend" aria-label="Legenda de nível de alerta">
        <span className="legend-title">Nível de alerta</span>
        <div className="legend-swatches">
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: "#86efac" }} />
            Sem alerta
          </span>
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: "#facc15" }} />
            Amarelo
          </span>
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: "#f97316" }} />
            Laranja
          </span>
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: "#ef4444" }} />
            Vermelho
          </span>
        </div>
      </div>
    );
  }

  if (camadaTempo === "ventos") {
    return (
      <div className="map-legend" aria-label="Legenda de velocidade do vento">
        <span className="legend-title">
          Velocidade do vento (km/h) · seta aponta para onde o vento vai
        </span>
        <div className="legend-bar legend-wind-bar" />
        <div className="legend-temp-ticks">
          <span>0</span>
          <span>10</span>
          <span>20</span>
          <span>35</span>
          <span>50</span>
          <span>70+ km/h</span>
        </div>
        <div className="legend-swatches legend-extra-row">
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: COR_SEM_DADO }} />
            Sem dado
          </span>
          <span className="legend-swatch">
            <i className="legend-vrb-dot" aria-hidden="true" />
            Vento variável (VRB)
          </span>
        </div>
      </div>
    );
  }

  if (camadaTempo === "chuva") {
    const titulo =
      janelaChuva === "agora"
        ? "Chuva agora (mm · modelo, janela recente)"
        : janelaChuva === "prox_1h"
          ? "Chuva na próxima 1 h (mm · previsão)"
          : "Chuva no dia (mm · modelo, total do dia incluindo horas futuras)";

    const ticks =
      janelaChuva === "dia"
        ? ["0", "0,5", "5", "15", "30", "50+ mm"]
        : ["0", "0,2", "1,5", "5", "15", "30+ mm"];

    return (
      <div className="map-legend" aria-label="Legenda de chuva">
        <span className="legend-title">{titulo}</span>
        <div className="legend-bar legend-rain-bar" />
        <div className="legend-temp-ticks">
          {ticks.map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
        <div className="legend-swatches legend-extra-row">
          <span className="legend-swatch">
            <i className="swatch-dot" style={{ background: COR_SEM_DADO }} />
            Sem dado
          </span>
        </div>
      </div>
    );
  }

  return (
    <div className="map-legend" aria-label="Legenda de cobertura de nuvens">
      <span className="legend-title">Cobertura total de nuvens (% · modelo)</span>
      <div className="legend-bar legend-cloud-bar" />
      <div className="legend-temp-ticks">
        <span>0%</span>
        <span>25%</span>
        <span>50%</span>
        <span>75%</span>
        <span>100%</span>
      </div>
      <div className="legend-swatches legend-extra-row">
        <span className="legend-swatch">
          <i className="swatch-dot" style={{ background: COR_SEM_DADO }} />
          Sem dado
        </span>
      </div>
    </div>
  );
});
