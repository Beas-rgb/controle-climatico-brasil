import {
  AlertTriangle,
  CloudRain,
  Flame,
  Snowflake,
  Thermometer,
} from "lucide-react";
import type { EstadoResumo, ResumoBrasil } from "../tipos";
import { formatarMedida } from "../util";

interface ResumoNacionalProps {
  brasil: ResumoBrasil | null;
  estadosPorUf: ReadonlyMap<string, EstadoResumo>;
  onSelecionarUf: (uf: string) => void;
}

export function ResumoNacional({
  brasil,
  estadosPorUf,
  onSelecionarUf,
}: ResumoNacionalProps) {
  function nomeComUf(uf: string | undefined): string {
    if (!uf) return "sem dado";
    const sigla = uf.toUpperCase();
    const est = estadosPorUf.get(sigla);
    return est ? `${est.nome} (${sigla})` : sigla;
  }

  return (
    <section className="kpi-grid" aria-label="Resumo nacional">
      <article className="kpi-card">
        <div className="kpi-head">
          <Thermometer size={15} className="kpi-icon" aria-hidden="true" />
          <span className="kpi-label">Temperatura média</span>
        </div>
        <strong className="kpi-value mono">
          {brasil ? formatarMedida(brasil.temp_media, 1, "°C") : "sem dado"}
        </strong>
        <span className="kpi-sub">Média das 27 capitais</span>
      </article>

      <button
        type="button"
        className="kpi-card kpi-clickable"
        disabled={!brasil?.maior_temp?.uf}
        onClick={() => brasil?.maior_temp?.uf && onSelecionarUf(brasil.maior_temp.uf)}
      >
        <div className="kpi-head">
          <Flame size={15} className="kpi-icon kpi-icon-hot" aria-hidden="true" />
          <span className="kpi-label">Maior temperatura</span>
        </div>
        <strong className="kpi-value mono">
          {brasil?.maior_temp
            ? formatarMedida(brasil.maior_temp.valor, 1, "°C")
            : "sem dado"}
        </strong>
        <span className="kpi-sub">{nomeComUf(brasil?.maior_temp?.uf)}</span>
      </button>

      <button
        type="button"
        className="kpi-card kpi-clickable"
        disabled={!brasil?.menor_temp?.uf}
        onClick={() => brasil?.menor_temp?.uf && onSelecionarUf(brasil.menor_temp.uf)}
      >
        <div className="kpi-head">
          <Snowflake size={15} className="kpi-icon kpi-icon-cool" aria-hidden="true" />
          <span className="kpi-label">Menor temperatura</span>
        </div>
        <strong className="kpi-value mono">
          {brasil?.menor_temp
            ? formatarMedida(brasil.menor_temp.valor, 1, "°C")
            : "sem dado"}
        </strong>
        <span className="kpi-sub">{nomeComUf(brasil?.menor_temp?.uf)}</span>
      </button>

      <button
        type="button"
        className="kpi-card kpi-clickable"
        disabled={!brasil?.maior_chuva?.uf}
        onClick={() => brasil?.maior_chuva?.uf && onSelecionarUf(brasil.maior_chuva.uf)}
      >
        <div className="kpi-head">
          <CloudRain size={15} className="kpi-icon kpi-icon-rain" aria-hidden="true" />
          <span className="kpi-label">Maior chuva (dia)</span>
        </div>
        <strong className="kpi-value mono">
          {brasil?.maior_chuva
            ? formatarMedida(brasil.maior_chuva.valor, 1, "mm")
            : "sem dado"}
        </strong>
        <span className="kpi-sub">{nomeComUf(brasil?.maior_chuva?.uf)}</span>
      </button>

      <article className="kpi-card">
        <div className="kpi-head">
          <AlertTriangle size={15} className="kpi-icon kpi-icon-warn" aria-hidden="true" />
          <span className="kpi-label">UFs com alerta</span>
        </div>
        <strong className="kpi-value mono">
          {brasil ? `${brasil.ufs_com_alerta} / 27` : "sem dado"}
        </strong>
        <span className="kpi-sub">Capitais e mesorregiões</span>
      </article>
    </section>
  );
}
