import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
} from "lucide-react";
import type { Alerta, EstadoResumo, NivelAlerta } from "../tipos";
import { rotuloNivel, rotuloTipo } from "../util";

interface PainelAlertasProps {
  alertas: Alerta[];
  estadosPorUf: ReadonlyMap<string, EstadoResumo>;
  carregandoInicial: boolean;
  onSelecionarUf: (uf: string) => void;
}

const LIMITE_INICIAL = 6;

/** Chave estável: campos do alerta; repetições idênticas ganham sufixo pela ordem de aparição. */
function chaveAlerta(alerta: Alerta): string {
  return [
    alerta.uf.toUpperCase(),
    alerta.mesorregiao ?? "cap",
    alerta.tipo,
    alerta.nivel,
    alerta.mensagem,
  ].join("|");
}

export function PainelAlertas({
  alertas,
  estadosPorUf,
  carregandoInicial,
  onSelecionarUf,
}: PainelAlertasProps) {
  const [expandido, setExpandido] = useState(false);

  const contadores: Record<NivelAlerta, number> = {
    vermelho: 0,
    laranja: 0,
    amarelo: 0,
  };
  for (const a of alertas) {
    contadores[a.nivel] = (contadores[a.nivel] ?? 0) + 1;
  }

  const visiveis = expandido ? alertas : alertas.slice(0, LIMITE_INICIAL);
  const repeticoes = new Map<string, number>();
  const chaves = visiveis.map((a) => {
    const base = chaveAlerta(a);
    const n = repeticoes.get(base) ?? 0;
    repeticoes.set(base, n + 1);
    return n === 0 ? base : `${base}#${n}`;
  });
  const temMais = alertas.length > LIMITE_INICIAL;

  return (
    <section className="panel" aria-labelledby="alertas-heading">
      <div className="panel-header">
        <div className="panel-title-group">
          <AlertTriangle size={18} className="section-icon" aria-hidden="true" />
          <h2 id="alertas-heading">Alertas Climáticos</h2>
          <div className="alert-counters" aria-label="Resumo de alertas por nível">
            {(["vermelho", "laranja", "amarelo"] as const).map((nivel) =>
              contadores[nivel] > 0 ? (
                <span key={nivel} className={`counter-chip ${nivel} mono`}>
                  {rotuloNivel(nivel)}: {contadores[nivel]}
                </span>
              ) : null
            )}
          </div>
        </div>
        <span className="panel-hint">Atualização automática a cada 30 s</span>
      </div>

      {carregandoInicial ? (
        <p className="empty-state">Carregando alertas...</p>
      ) : alertas.length === 0 ? (
        <p className="no-alerts">
          <CheckCircle2 size={16} aria-hidden="true" />
          Sem alertas ativos no momento
        </p>
      ) : (
        <>
          <div className="alerts-list">
            {visiveis.map((alerta, pos) => {
              const uf = alerta.uf.toUpperCase();
              const estado = estadosPorUf.get(uf);
              const titulo = estado ? `${estado.nome} (${uf})` : uf;
              return (
                <button
                  key={chaves[pos]}
                  type="button"
                  className={`alert-card ${alerta.nivel}`}
                  onClick={() => onSelecionarUf(uf)}
                >
                  <div className="alert-card-top">
                    <span className="alert-uf">{titulo}</span>
                    <span className="alert-badges">
                      <span className="alert-tag">{rotuloTipo(alerta.tipo)}</span>
                      <span className="alert-tag">{rotuloNivel(alerta.nivel)}</span>
                    </span>
                  </div>
                  <p className="alert-msg">{alerta.mensagem}</p>
                </button>
              );
            })}
          </div>

          {temMais && (
            <div className="alerts-footer">
              <button
                type="button"
                className="btn-secondary"
                aria-expanded={expandido}
                onClick={() => setExpandido((v) => !v)}
              >
                {expandido ? (
                  <>
                    <ChevronUp size={15} />
                    Mostrar menos alertas
                  </>
                ) : (
                  <>
                    <ChevronDown size={15} />
                    Ver todos os {alertas.length} alertas
                  </>
                )}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
