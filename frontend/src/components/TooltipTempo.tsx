import { memo } from "react";
import type { CamadaTempo, Clima, JanelaChuva } from "../tipos";
import {
  direcaoParaOndeVai,
  formatarCamadaNuvem,
  formatarDataHora,
  formatarListaFontes,
  formatarMedida,
  origemRajadaVento,
  pontoCardeal,
} from "../util";

interface TooltipTempoProps {
  clima: Clima;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
}

export const TooltipTempo = memo(function TooltipTempo({
  clima,
  camadaTempo,
  janelaChuva,
}: TooltipTempoProps) {
  if (camadaTempo === "ventos") {
    const v = clima.vento;
    if (!v) {
      return (
        <div className="tooltip-tempo-block">
          <div className="tooltip-tempo-empty">Sem dado detalhado de vento</div>
        </div>
      );
    }

    const origemVel = v.observado ? "medido" : "modelo";
    const origemRaj = origemRajadaVento(v);
    const rumoDestino = direcaoParaOndeVai(v.direcao_graus);

    let textoDirecao = "sem dado";
    if (v.variavel) {
      textoDirecao = "Variável (VRB)";
    } else if (typeof v.direcao_graus === "number" && rumoDestino !== null) {
      textoDirecao = `de ${Math.round(v.direcao_graus)}° (${pontoCardeal(v.direcao_graus)}) → para ${Math.round(rumoDestino)}° (${pontoCardeal(rumoDestino)})`;
    }

    return (
      <div className="tooltip-tempo-block">
        <div className="tooltip-tempo-rows">
          <div className="tooltip-tempo-row">
            <span>
              Velocidade <em className={`origin-tag ${origemVel}`}>{origemVel}</em>
            </span>
            <strong className="mono">
              {formatarMedida(v.velocidade_kmh, 1, "km/h")}
            </strong>
          </div>
          <div className="tooltip-tempo-row">
            <span>
              Rajada <em className={`origin-tag ${origemRaj}`}>{origemRaj}</em>
            </span>
            <strong className="mono">
              {formatarMedida(v.rajada_kmh, 1, "km/h")}
            </strong>
          </div>
          <div className="tooltip-tempo-row">
            <span>
              Direção <em className={`origin-tag ${origemVel}`}>{origemVel}</em>
            </span>
            <strong className="mono">{textoDirecao}</strong>
          </div>
        </div>
        <div className="tooltip-tempo-meta">
          <span>Fontes: {formatarListaFontes(v.fontes)}</span>
          <span>Horário: {formatarDataHora(v.horario)}</span>
        </div>
      </div>
    );
  }

  if (camadaTempo === "chuva") {
    const c = clima.chuva;
    if (!c) {
      return (
        <div className="tooltip-tempo-block">
          <div className="tooltip-tempo-empty">Sem dado detalhado de chuva</div>
        </div>
      );
    }

    const labelJanela =
      typeof c.janela_min === "number" ? `Agora (${c.janela_min} min)` : "Agora";
    const temCondicaoMedida =
      c.observado || c.chovendo !== null || Boolean(c.fenomeno);

    return (
      <div className="tooltip-tempo-block">
        <div className="tooltip-tempo-rows">
          <div className={`tooltip-tempo-row${janelaChuva === "agora" ? " active-row" : ""}`}>
            <span>
              {labelJanela} <em className="origin-tag modelo">modelo</em>
            </span>
            <strong className="mono">{formatarMedida(c.agora_mm, 1, "mm")}</strong>
          </div>
          <div className={`tooltip-tempo-row${janelaChuva === "prox_1h" ? " active-row" : ""}`}>
            <span>
              Próx. 1 h <em className="origin-tag previsao">previsão</em>
            </span>
            <strong className="mono">{formatarMedida(c.prox_1h_mm, 1, "mm")}</strong>
          </div>
          <div className={`tooltip-tempo-row${janelaChuva === "dia" ? " active-row" : ""}`}>
            <span>
              Dia (inclui futuras) <em className="origin-tag modelo">modelo</em>
            </span>
            <strong className="mono">{formatarMedida(c.dia_mm, 1, "mm")}</strong>
          </div>
          {temCondicaoMedida && (
            <div className="tooltip-tempo-row">
              <span>
                Condição <em className="origin-tag medido">medido</em>
              </span>
              <strong>
                {c.chovendo === true
                  ? `Chovendo${c.fenomeno ? ` (${c.fenomeno})` : ""}`
                  : c.chovendo === false
                    ? "Sem chuva na estação"
                    : c.fenomeno ?? "sem dado"}
              </strong>
            </div>
          )}
        </div>
        <div className="tooltip-tempo-meta">
          <span>Fontes: {formatarListaFontes(c.fontes)}</span>
          <span>Horário: {formatarDataHora(c.horario)}</span>
        </div>
      </div>
    );
  }

  const n = clima.nuvens;
  if (!n) {
    return (
      <div className="tooltip-tempo-block">
        <div className="tooltip-tempo-empty">Sem dado detalhado de nuvens</div>
      </div>
    );
  }

  const camadasTexto =
    n.camadas && n.camadas.length > 0
      ? n.camadas.map(formatarCamadaNuvem).join(", ")
      : null;

  return (
    <div className="tooltip-tempo-block">
      <div className="tooltip-tempo-rows">
        <div className="tooltip-tempo-row">
          <span>
            Cobertura total <em className="origin-tag modelo">modelo</em>
          </span>
          <strong className="mono">{formatarMedida(n.cobertura_pct, 0, "%")}</strong>
        </div>
        <div className="tooltip-tempo-row">
          <span>
            Baixas / Méd. / Altas <em className="origin-tag modelo">modelo</em>
          </span>
          <strong className="mono">
            {formatarMedida(n.baixas_pct, 0, "%")} ·{" "}
            {formatarMedida(n.medias_pct, 0, "%")} ·{" "}
            {formatarMedida(n.altas_pct, 0, "%")}
          </strong>
        </div>
        {(camadasTexto || n.cavok !== null) && (
          <div className="tooltip-tempo-row">
            <span>
              Camadas / base <em className="origin-tag medido">medido</em>
            </span>
            <strong className="mono">
              {n.cavok
                ? "CAVOK (céu/visib. claros)"
                : camadasTexto ?? "sem camadas reportadas"}
            </strong>
          </div>
        )}
      </div>
      <div className="tooltip-tempo-meta">
        <span>Fontes: {formatarListaFontes(n.fontes)}</span>
        <span>Horário: {formatarDataHora(n.horario)}</span>
      </div>
    </div>
  );
});
