import {
  AlertTriangle,
  ChevronRight,
  Clock,
  Database,
  RefreshCw,
  Wifi,
  WifiOff,
} from "lucide-react";
import { formatarDataHora } from "../util";
import { BuscaCidadeGlobal } from "./BuscaCidadeGlobal";

interface CabecalhoProps {
  online: boolean;
  coletaAtrasada?: boolean;
  carregando: boolean;
  geradoEm: string | null;
  fontesOk?: number;
  fontesTotal?: number;
  nomeEstadoSelecionado: string | null;
  onVoltarBrasil: () => void;
  onSelecionarCidade: (uf: string, cidadeId: string, nomeCidade?: string) => void;
  onAtualizar: () => void;
}

export function Cabecalho({
  online,
  coletaAtrasada = false,
  carregando,
  geradoEm,
  fontesOk,
  fontesTotal,
  nomeEstadoSelecionado,
  onVoltarBrasil,
  onSelecionarCidade,
  onAtualizar,
}: CabecalhoProps) {
  const temResumoFontes =
    typeof fontesOk === "number" && typeof fontesTotal === "number";

  const statusClasse = !online
    ? " offline"
    : coletaAtrasada
      ? " stale"
      : " online";

  return (
    <header className="macos-toolbar">
      <div className="toolbar-left">
        <nav className="breadcrumb" aria-label="Localização">
          <button
            type="button"
            className={`breadcrumb-link${!nomeEstadoSelecionado ? " current" : ""}`}
            onClick={onVoltarBrasil}
          >
            Brasil
          </button>
          {nomeEstadoSelecionado && (
            <>
              <ChevronRight size={13} className="breadcrumb-sep" aria-hidden="true" />
              <span className="breadcrumb-current">{nomeEstadoSelecionado}</span>
            </>
          )}
        </nav>
        <h1 className="page-title">Controle Climático Brasil</h1>
      </div>

      <div className="toolbar-right">
        <BuscaCidadeGlobal onSelecionarCidade={onSelecionarCidade} />

        <div className="page-meta-row">
          <span
            className={`status-badge${statusClasse}`}
            title={
              online && coletaAtrasada
                ? `Última coleta registrada em ${formatarDataHora(geradoEm)}`
                : undefined
            }
          >
            {!online ? (
              <WifiOff size={12} aria-hidden="true" />
            ) : coletaAtrasada ? (
              <AlertTriangle size={12} aria-hidden="true" />
            ) : (
              <Wifi size={12} aria-hidden="true" />
            )}
            {!online
              ? "Servidor offline"
              : coletaAtrasada
                ? "Coleta atrasada"
                : "Online"}
          </span>

          <span className="meta-entry">
            <Clock size={13} aria-hidden="true" />
            <span className="meta-label">Última coleta:</span>
            <time className="mono">{formatarDataHora(geradoEm)}</time>
          </span>

          {temResumoFontes && (
            <span className="meta-entry">
              <Database size={13} aria-hidden="true" />
              <span className="mono">
                {fontesOk}/{fontesTotal}
              </span>
              <span className="meta-label">provedores ativos</span>
            </span>
          )}
        </div>

        <button
          type="button"
          className={`btn-refresh${carregando ? " spinning" : ""}`}
          onClick={onAtualizar}
          aria-label="Atualizar dados agora"
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>Atualizar</span>
        </button>
      </div>
    </header>
  );
}
