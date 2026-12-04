import { memo } from "react";
import type { CamadaTempo, JanelaChuva, ModoCor } from "../tipos";

interface ControlesCamadaMapaProps {
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  mostrarPrevisao?: boolean;
  desabilitarProx1h?: boolean;
  motivoProx1hIndisponivel?: string;
  onMudarModoCor: (modo: ModoCor) => void;
  onMudarCamadaTempo: (camada: CamadaTempo) => void;
  onMudarJanelaChuva: (janela: JanelaChuva) => void;
}

export const ControlesCamadaMapa = memo(function ControlesCamadaMapa({
  modoCor,
  camadaTempo,
  janelaChuva,
  mostrarPrevisao = false,
  desabilitarProx1h = false,
  motivoProx1hIndisponivel,
  onMudarModoCor,
  onMudarCamadaTempo,
  onMudarJanelaChuva,
}: ControlesCamadaMapaProps) {
  const janelaAtiva: JanelaChuva =
    desabilitarProx1h && janelaChuva === "prox_1h" ? "agora" : janelaChuva;
  return (
    <div className="map-layer-controls">
      <div className="mode-toggle" role="group" aria-label="Colorir mapa por">
        <button
          type="button"
          className={`toggle-btn${modoCor === "temperatura" ? " active" : ""}`}
          aria-pressed={modoCor === "temperatura"}
          onClick={() => onMudarModoCor("temperatura")}
        >
          Temperatura
        </button>
        <button
          type="button"
          className={`toggle-btn${modoCor === "alerta" ? " active" : ""}`}
          aria-pressed={modoCor === "alerta"}
          onClick={() => onMudarModoCor("alerta")}
        >
          Nível de Alerta
        </button>
        <button
          type="button"
          className={`toggle-btn${modoCor === "tempo" ? " active" : ""}`}
          aria-pressed={modoCor === "tempo"}
          onClick={() => onMudarModoCor("tempo")}
        >
          Tempo
        </button>
        {mostrarPrevisao && (
          <button
            type="button"
            className={`toggle-btn${modoCor === "previsao" ? " active" : ""}`}
            aria-pressed={modoCor === "previsao"}
            onClick={() => onMudarModoCor("previsao")}
          >
            Previsão
          </button>
        )}
      </div>

      {modoCor === "tempo" && (
        <div className="tempo-subcontrols">
          <div className="mode-toggle mode-toggle-sub" role="group" aria-label="Camada de tempo">
            <button
              type="button"
              className={`toggle-btn${camadaTempo === "ventos" ? " active" : ""}`}
              aria-pressed={camadaTempo === "ventos"}
              onClick={() => onMudarCamadaTempo("ventos")}
            >
              Ventos
            </button>
            <button
              type="button"
              className={`toggle-btn${camadaTempo === "chuva" ? " active" : ""}`}
              aria-pressed={camadaTempo === "chuva"}
              onClick={() => onMudarCamadaTempo("chuva")}
            >
              Chuva
            </button>
            <button
              type="button"
              className={`toggle-btn${camadaTempo === "nuvens" ? " active" : ""}`}
              aria-pressed={camadaTempo === "nuvens"}
              onClick={() => onMudarCamadaTempo("nuvens")}
            >
              Nuvens
            </button>
          </div>

          {camadaTempo === "chuva" && (
            <div className="rain-window-group">
              <div className="mode-toggle mode-toggle-sub" role="group" aria-label="Janela de chuva">
                <button
                  type="button"
                  className={`toggle-btn${janelaAtiva === "agora" ? " active" : ""}`}
                  aria-pressed={janelaAtiva === "agora"}
                  onClick={() => onMudarJanelaChuva("agora")}
                >
                  Agora
                </button>
                <button
                  type="button"
                  className={`toggle-btn${janelaAtiva === "prox_1h" ? " active" : ""}`}
                  aria-pressed={janelaAtiva === "prox_1h"}
                  disabled={desabilitarProx1h}
                  title={desabilitarProx1h ? motivoProx1hIndisponivel : undefined}
                  onClick={() => {
                    if (!desabilitarProx1h) onMudarJanelaChuva("prox_1h");
                  }}
                >
                  Próx. 1 h
                </button>
                <button
                  type="button"
                  className={`toggle-btn${janelaAtiva === "dia" ? " active" : ""}`}
                  aria-pressed={janelaAtiva === "dia"}
                  onClick={() => onMudarJanelaChuva("dia")}
                >
                  Dia
                </button>
              </div>
              {desabilitarProx1h && motivoProx1hIndisponivel && (
                <span className="rain-unavailable-note" role="note">
                  {motivoProx1hIndisponivel}
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
