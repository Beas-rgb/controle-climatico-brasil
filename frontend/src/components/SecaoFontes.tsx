import {
  CheckCircle2,
  Database,
  ExternalLink,
  XCircle,
} from "lucide-react";
import type { FonteStatus } from "../tipos";
import { formatarDataHora, linkHttpsSeguro, rotuloTipoFonte } from "../util";

interface SecaoFontesProps {
  fontes: FonteStatus[];
  carregando: boolean;
}

export function SecaoFontes({ fontes, carregando }: SecaoFontesProps) {
  const ativos = fontes.filter((f) => f.ok).length;

  return (
    <section className="panel" aria-labelledby="fontes-heading">
      <div className="panel-header">
        <div className="panel-title-group">
          <Database size={18} className="section-icon" aria-hidden="true" />
          <h2 id="fontes-heading">Fontes de dados</h2>
          {fontes.length > 0 && (
            <span className="badge-neutral mono">
              {ativos}/{fontes.length} operacionais
            </span>
          )}
        </div>
        <span className="panel-hint">
          Apenas dados reais de estações meteorológicas e modelos oficiais
        </span>
      </div>

      {carregando && fontes.length === 0 ? (
        <p className="empty-state">Carregando estado dos provedores...</p>
      ) : fontes.length === 0 ? (
        <p className="empty-state">
          Nenhuma informação de provedor disponível no momento.
        </p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Provedor</th>
                <th>Tipo</th>
                <th>Estado</th>
                <th className="num">Pontos</th>
                <th>Última atualização</th>
                <th>Observação</th>
              </tr>
            </thead>
            <tbody>
              {fontes.map((fonte) => (
                <tr key={fonte.id}>
                  <td>
                    <div className="provider-name-cell">
                      <strong>{fonte.nome}</strong>
                      {linkHttpsSeguro(fonte.url) && (
                        <a
                          href={linkHttpsSeguro(fonte.url) ?? undefined}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="provider-link"
                        >
                          {fonte.id}
                          <ExternalLink size={11} aria-hidden="true" />
                        </a>
                      )}
                    </div>
                  </td>
                  <td>{rotuloTipoFonte(fonte.tipo)}</td>
                  <td>
                    <span
                      className={`provider-status${fonte.ok ? " ok" : " fail"}`}
                    >
                      {fonte.ok ? (
                        <>
                          <CheckCircle2 size={13} aria-hidden="true" />
                          Operacional
                        </>
                      ) : (
                        <>
                          <XCircle size={13} aria-hidden="true" />
                          Indisponível
                        </>
                      )}
                    </span>
                  </td>
                  <td className="num mono">{fonte.pontos}</td>
                  <td className="mono">{formatarDataHora(fonte.atualizado_em)}</td>
                  <td>
                    {fonte.erro ? (
                      <span className="provider-error">{fonte.erro}</span>
                    ) : (
                      <span className="muted-dash">Coleta normal</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
