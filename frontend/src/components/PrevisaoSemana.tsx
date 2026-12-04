import { useId, useMemo, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  ChevronDown,
  ChevronUp,
  Clock,
  Cloud,
  CloudLightning,
  CloudRain,
  CloudSun,
  Droplets,
  HelpCircle,
  Loader2,
  RefreshCw,
  Sun,
  X,
} from "lucide-react";
import type {
  NomePeriodoHoje,
  PeriodoHoje,
  PrevisaoSemana as PrevisaoSemanaTipo,
} from "../tipos";
import {
  calcularEscalaSemana,
  calcularPosicaoBarraTemp,
  categoriaIconeMet,
  faixaPeriodoHoje,
  formatarDiaSemanaCurto,
  formatarHoraCurta,
  gerarFraseResumoSemana,
  horasDoDia,
  infoVentoDia,
  montarSeteDiasPrevisao,
  periodoTemDado,
  previsaoVencida,
  resolverHojeEfetivo,
  rotuloCondicaoMet,
  rotuloEstadoPeriodo,
  rotuloFusoHorario,
  rotuloPeriodoHoje,
  selecionarProximasHoras,
  textoCoberturaHoje,
} from "../previsaoUtil";
import {
  formatarDataHora,
  formatarListaFontes,
  formatarMedida,
  formatarNumero,
} from "../util";

interface PrevisaoSemanaProps {
  titulo: string;
  subtitulo?: string;
  previsao: PrevisaoSemanaTipo | null;
  aguardando?: boolean;
  mensagemAguardando?: string | null;
  mensagemDesistencia?: string | null;
  onTentarNovamente?: () => void;
  onFechar?: () => void;
}

function IconeCondicao({
  condicao,
  trovoada,
  size = 18,
}: {
  condicao: string | null;
  trovoada: boolean | null;
  size?: number;
}) {
  const cat = categoriaIconeMet(condicao, trovoada);
  switch (cat) {
    case "trovoada":
      return <CloudLightning size={size} className="forecast-icon storm" aria-hidden="true" />;
    case "chuva":
      return <CloudRain size={size} className="forecast-icon rain" aria-hidden="true" />;
    case "nublado":
      return <Cloud size={size} className="forecast-icon cloud" aria-hidden="true" />;
    case "parcial":
      return <CloudSun size={size} className="forecast-icon partly" aria-hidden="true" />;
    case "sol":
      return <Sun size={size} className="forecast-icon sun" aria-hidden="true" />;
    default:
      return <HelpCircle size={size} className="forecast-icon muted" aria-hidden="true" />;
  }
}

const SLOTS_PERIODOS_HOJE: ReadonlyArray<{
  nome: NomePeriodoHoje;
  inicio_h: number;
  fim_h: number;
}> = [
  { nome: "madrugada", inicio_h: 0, fim_h: 6 },
  { nome: "manha", inicio_h: 6, fim_h: 12 },
  { nome: "tarde", inicio_h: 12, fim_h: 18 },
  { nome: "noite", inicio_h: 18, fim_h: 24 },
];

function formatarDiaMes(dataIso: string): string {
  return `${dataIso.slice(8, 10)}/${dataIso.slice(5, 7)}`;
}

export function PrevisaoSemana({
  titulo,
  subtitulo,
  previsao,
  aguardando = false,
  mensagemAguardando = null,
  mensagemDesistencia = null,
  onTentarNovamente,
  onFechar,
}: PrevisaoSemanaProps) {
  const [diaExpandido, setDiaExpandido] = useState<string | null>(null);
  const baseId = useId();

  const { hoje, dataHojeFuso, avisoOutroDia } = useMemo(
    () => resolverHojeEfetivo(previsao),
    [previsao]
  );

  const slotsSeteDias = useMemo(
    () =>
      previsao
        ? montarSeteDiasPrevisao(previsao.dias, hoje, dataHojeFuso)
        : [],
    [previsao, hoje, dataHojeFuso]
  );

  const diasPresentes = useMemo(
    () =>
      slotsSeteDias
        .map((s) => s.dia)
        .filter((d): d is NonNullable<typeof d> => d !== null),
    [slotsSeteDias]
  );

  const diaFallbackHoje =
    !hoje && slotsSeteDias.length > 0 && slotsSeteDias[0].ehHoje
      ? slotsSeteDias[0].dia
      : null;
  const diaHojeDaLista =
    slotsSeteDias.find((s) => s.ehHoje)?.dia ?? diaFallbackHoje;
  const mostrarBlocoHoje = Boolean(hoje || diaFallbackHoje);
  const slotsTabela = mostrarBlocoHoje
    ? slotsSeteDias.filter((s) => !s.ehHoje)
    : slotsSeteDias;
  const dataRefHoje = hoje?.data ?? diaFallbackHoje?.data ?? dataHojeFuso;

  const fraseResumo = useMemo(
    () => gerarFraseResumoSemana(diasPresentes),
    [diasPresentes]
  );
  const escala = useMemo(
    () => calcularEscalaSemana(diasPresentes),
    [diasPresentes]
  );
  const coberturaHojeTexto = useMemo(
    () => (hoje ? textoCoberturaHoje(hoje) : null),
    [hoje]
  );
  const proximasHoras = useMemo(
    () => (previsao ? selecionarProximasHoras(previsao.horas, 12) : []),
    [previsao]
  );
  const periodosPorNome = useMemo(() => {
    const mapa = new Map<NomePeriodoHoje, PeriodoHoje>();
    if (hoje) {
      for (const p of hoje.periodos) {
        mapa.set(p.nome, p);
      }
    }
    return mapa;
  }, [hoje]);

  const vencida = previsao
    ? previsao.desatualizado || previsaoVencida(previsao.valido_ate)
    : false;
  const fusoLegivel = rotuloFusoHorario(previsao?.fuso);

  return (
    <section className="forecast-block" aria-label={titulo}>
      <div className="forecast-header">
        <div className="forecast-title-wrap">
          <div className="forecast-title-row">
            <Calendar size={16} className="section-icon" aria-hidden="true" />
            <h3 className="forecast-title">{titulo}</h3>
            <span className="origin-tag previsao">Previsão</span>
            {vencida && (
              <span className="stale-pill">
                <Clock size={11} aria-hidden="true" />
                Desatualizado
              </span>
            )}
          </div>
          {subtitulo && <p className="forecast-subtitle">{subtitulo}</p>}
          {previsao && diasPresentes.length > 0 && fraseResumo && (
            <p className="forecast-summary">{fraseResumo}</p>
          )}
        </div>

        {onFechar && (
          <button
            type="button"
            className="forecast-close-btn"
            onClick={onFechar}
            aria-label="Fechar previsão da cidade"
          >
            <X size={16} aria-hidden="true" />
          </button>
        )}
      </div>

      {!previsao && aguardando ? (
        <div className="forecast-collecting" role="status" aria-live="polite">
          <Loader2 size={16} className="spin-icon" aria-hidden="true" />
          <span>
            {mensagemAguardando ??
              "Coletando previsão da semana (atualizando a cada 3 s)..."}
          </span>
        </div>
      ) : !previsao && mensagemDesistencia ? (
        <div className="timeout-banner" role="alert" aria-live="polite">
          <AlertTriangle size={16} aria-hidden="true" />
          <span>{mensagemDesistencia}</span>
          {onTentarNovamente && (
            <button
              type="button"
              className="retry-inline-btn"
              onClick={onTentarNovamente}
            >
              <RefreshCw size={13} aria-hidden="true" />
              Tentar de novo
            </button>
          )}
        </div>
      ) : !previsao || slotsSeteDias.length === 0 ? (
        <p className="forecast-empty">Sem previsão disponível no momento.</p>
      ) : (
        <>
          {avisoOutroDia && (
            <div className="timeout-banner forecast-other-day-banner" role="status">
              <Clock size={15} aria-hidden="true" />
              <span>{avisoOutroDia}</span>
            </div>
          )}

          {(hoje || diaFallbackHoje) && (
            <div className="forecast-today-card" aria-label="Previsão de hoje">
              <div className="forecast-today-head">
                <div className="forecast-today-title-row">
                  <h4 className="forecast-today-title">
                    Hoje{" "}
                    <span className="forecast-today-date mono">
                      ({formatarDiaMes(hoje ? hoje.data : diaFallbackHoje!.data)})
                    </span>
                  </h4>
                  {hoje ? (
                    hoje.completo ? (
                      <span className="forecast-mini-badge">24 h previstas</span>
                    ) : (
                      <span className="forecast-mini-badge">parte do dia</span>
                    )
                  ) : (
                    <span className="forecast-mini-badge">resto do dia</span>
                  )}
                </div>

                {hoje ? (
                  <p className="forecast-today-coverage">
                    {coberturaHojeTexto
                      ? `${coberturaHojeTexto}${fusoLegivel ? ` · ${fusoLegivel}` : ""}`
                      : `Previsão para o dia todo${fusoLegivel ? ` (${fusoLegivel})` : ""} · inclui horas anteriores previstas`}
                  </p>
                ) : (
                  <p className="forecast-today-coverage">
                    Resto do dia: previsão disponível apenas a partir das próximas horas
                    {fusoLegivel ? ` (${fusoLegivel})` : ""}.
                  </p>
                )}
              </div>

              <div className="forecast-today-metrics">
                <div className="forecast-today-metric">
                  <span>Condição (previsão)</span>
                  <strong className="forecast-today-cond-val">
                    <IconeCondicao
                      condicao={hoje ? hoje.condicao : diaFallbackHoje!.condicao}
                      trovoada={hoje ? hoje.trovoada : diaFallbackHoje!.trovoada}
                      size={16}
                    />
                    <span>
                      {rotuloCondicaoMet(
                        hoje ? hoje.condicao : diaFallbackHoje!.condicao,
                        hoje ? hoje.trovoada : diaFallbackHoje!.trovoada
                      )}
                    </span>
                  </strong>
                </div>

                <div className="forecast-today-metric">
                  <span>Mín. / Máx.</span>
                  <strong className="mono">
                    {formatarMedida(
                      hoje ? hoje.min : diaFallbackHoje!.min,
                      1,
                      "°C"
                    )}{" "}
                    /{" "}
                    {formatarMedida(
                      hoje ? hoje.max : diaFallbackHoje!.max,
                      1,
                      "°C"
                    )}
                  </strong>
                </div>

                <div className="forecast-today-metric">
                  <span>{hoje ? "Chuva do dia" : "Chuva (resto do dia)"}</span>
                  <strong className="mono">
                    {formatarMedida(
                      hoje ? hoje.chuva_mm : diaFallbackHoje!.chuva_mm,
                      1,
                      "mm"
                    )}
                  </strong>
                </div>

                {hoje ? (
                  <div className="forecast-today-metric">
                    <span>Chuva restante</span>
                    <strong className="mono">
                      {formatarMedida(hoje.chuva_restante_mm, 1, "mm")}
                    </strong>
                  </div>
                ) : (
                  <div className="forecast-today-metric">
                    <span>Vento máx.</span>
                    <strong className="mono">
                      {formatarMedida(diaFallbackHoje!.vento_max_kmh, 1, "km/h")}
                    </strong>
                  </div>
                )}
              </div>

              {diaHojeDaLista && (
                <div className="forecast-today-extra" aria-label="Dados complementares de hoje">
                  {typeof diaHojeDaLista.vento_max_kmh === "number" && (
                    <span>
                      Vento máx.:{" "}
                      <strong className="mono">
                        {formatarMedida(diaHojeDaLista.vento_max_kmh, 1, "km/h")}
                      </strong>
                    </span>
                  )}
                  {typeof diaHojeDaLista.umidade_media === "number" && (
                    <span>
                      Umidade média:{" "}
                      <strong className="mono">
                        {formatarMedida(diaHojeDaLista.umidade_media, 0, "%")}
                      </strong>
                    </span>
                  )}
                  {typeof diaHojeDaLista.nuvens_pct === "number" && (
                    <span>
                      Nuvens:{" "}
                      <strong className="mono">
                        {formatarMedida(diaHojeDaLista.nuvens_pct, 0, "%")}
                      </strong>
                    </span>
                  )}
                  {diaHojeDaLista.cptec && (
                    <span>
                      CPTEC/INPE:{" "}
                      {diaHojeDaLista.cptec.condicao && (
                        <strong>{diaHojeDaLista.cptec.condicao} </strong>
                      )}
                      <strong className="mono">
                        {formatarMedida(diaHojeDaLista.cptec.min, 0, "°C")} /{" "}
                        {formatarMedida(diaHojeDaLista.cptec.max, 0, "°C")}
                      </strong>
                    </span>
                  )}
                </div>
              )}

              {hoje && (
                <div className="forecast-periods-grid" aria-label="Períodos de hoje">
                  {SLOTS_PERIODOS_HOJE.map((slot) => {
                    const periodo = periodosPorNome.get(slot.nome) ?? null;
                    const comDado = periodo ? periodoTemDado(periodo) : false;
                    const estadoClasse = periodo ? ` is-${periodo.estado}` : "";

                    return (
                      <div
                        key={slot.nome}
                        className={`forecast-period-card${estadoClasse}${!comDado ? " no-data" : ""}`}
                      >
                        <div className="forecast-period-top">
                          <span className="forecast-period-name">
                            {rotuloPeriodoHoje(slot.nome)}
                          </span>
                          <span className="forecast-period-hours mono">
                            {faixaPeriodoHoje(periodo ?? slot)}
                          </span>
                        </div>

                        {periodo && (
                          <span className={`forecast-period-state is-${periodo.estado}`}>
                            {rotuloEstadoPeriodo(periodo.estado)}
                          </span>
                        )}

                        {periodo && comDado ? (
                          <div className="forecast-period-body">
                            <div className="forecast-period-main">
                              <IconeCondicao
                                condicao={periodo.condicao}
                                trovoada={
                                  periodo.condicao
                                    ? periodo.condicao.toLowerCase().includes("thunder")
                                    : null
                                }
                                size={16}
                              />
                              <strong className="mono">
                                {typeof periodo.min === "number" &&
                                typeof periodo.max === "number"
                                  ? `${formatarNumero(periodo.min, 0)}° – ${formatarNumero(periodo.max, 0)}°`
                                  : typeof periodo.max === "number"
                                    ? `${formatarNumero(periodo.max, 0)}°`
                                    : typeof periodo.min === "number"
                                      ? `${formatarNumero(periodo.min, 0)}°`
                                      : "sem dado"}
                              </strong>
                            </div>
                            <span className="forecast-period-rain mono">
                              <Droplets size={11} aria-hidden="true" />
                              {formatarMedida(periodo.chuva_mm, 1, "mm")}
                            </span>
                          </div>
                        ) : (
                          <p className="forecast-period-empty">sem dado</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              <div className="forecast-hours-wrap forecast-today-hours">
                <div className="forecast-hours-title">
                  Próximas horas (previsão)
                </div>
                {proximasHoras.length > 0 ? (
                  <div className="forecast-hours-strip">
                    {proximasHoras.map((h, idx) => {
                      const dataHora = h.hora.slice(0, 10);
                      const dataAnterior =
                        idx > 0 ? proximasHoras[idx - 1].hora.slice(0, 10) : dataRefHoje;
                      const virouDia = Boolean(dataAnterior && dataHora !== dataAnterior);
                      return (
                        <div key={h.hora} className="forecast-hour-card">
                          {virouDia && (
                            <span className="forecast-hour-day mono">
                              {formatarDiaMes(dataHora)}
                            </span>
                          )}
                          <span className="forecast-hour-time mono">
                            {formatarHoraCurta(h.hora)}
                          </span>
                          <IconeCondicao
                            condicao={h.condicao}
                            trovoada={
                              h.condicao
                                ? h.condicao.toLowerCase().includes("thunder")
                                : null
                            }
                            size={15}
                          />
                          <strong className="mono">
                            {formatarMedida(h.temperatura, 0, "°C")}
                          </strong>
                          <span className="forecast-hour-meta mono">
                            {typeof h.chuva_mm === "number"
                              ? formatarMedida(h.chuva_mm, 1, "mm")
                              : "—"}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="forecast-period-empty">
                    Sem próximas horas na previsão.
                  </p>
                )}
              </div>
            </div>
          )}

          <div className="forecast-days-list">
            {slotsTabela.map((slot) => {
              const labelDia = slot.ehHoje
                ? "Hoje"
                : formatarDiaSemanaCurto(slot.data, 1, false);
              const dia = slot.dia;

              if (!dia) {
                return (
                  <div key={slot.data} className="forecast-day-item forecast-day-missing">
                    <div
                      className="forecast-day-row forecast-day-row-empty"
                      aria-label={`${labelDia}: sem previsão`}
                    >
                      <span className="forecast-day-name">
                        <span>{labelDia}</span>
                      </span>
                      <span className="forecast-day-missing-text">sem previsão</span>
                    </div>
                  </div>
                );
              }

              const aberto = diaExpandido === dia.data;
              const detalheId = `${baseId}-dia-${dia.data}`;
              const labelCond = rotuloCondicaoMet(dia.condicao, dia.trovoada);
              const pos = calcularPosicaoBarraTemp(dia.min, dia.max, escala);
              const horasDia = aberto ? horasDoDia(previsao.horas, dia.data) : [];
              const ventoInfo = aberto
                ? infoVentoDia(dia.resolucao_h, horasDia.length)
                : { rotulo: "Vento máx.", nota: null };

              return (
                <div key={dia.data} className={`forecast-day-item${aberto ? " expanded" : ""}`}>
                  <button
                    type="button"
                    className="forecast-day-row"
                    aria-expanded={aberto}
                    aria-controls={aberto ? detalheId : undefined}
                    aria-label={`${labelDia}, ${labelCond}, mínima ${formatarMedida(dia.min, 0, "°C")}, máxima ${formatarMedida(dia.max, 0, "°C")}, chuva ${formatarMedida(dia.chuva_mm, 1, "mm")}`}
                    onClick={() =>
                      setDiaExpandido((atual) => (atual === dia.data ? null : dia.data))
                    }
                  >
                    <span className="forecast-day-name">
                      <span>{labelDia}</span>
                      {dia.parcial && (
                        <span className="forecast-mini-badge">parcial</span>
                      )}
                      {dia.aproximado && (
                        <span className="forecast-mini-badge" title="Bloco de 6 h que cruza a meia-noite">
                          aprox.
                        </span>
                      )}
                    </span>

                    <span className="forecast-day-cond">
                      <IconeCondicao condicao={dia.condicao} trovoada={dia.trovoada} />
                      <span className="sr-only">{labelCond}</span>
                    </span>

                    <span className="forecast-day-rain mono">
                      {typeof dia.chuva_mm === "number" ? (
                        <>
                          <Droplets size={12} aria-hidden="true" />
                          <span>{formatarMedida(dia.chuva_mm, 1, "mm")}</span>
                        </>
                      ) : (
                        <span className="muted-dash">—</span>
                      )}
                    </span>

                    <span className="forecast-day-range">
                      <span className="forecast-temp-min mono">
                        {typeof dia.min === "number"
                          ? `${formatarNumero(dia.min, 0)}°`
                          : "—"}
                      </span>
                      <span className="forecast-bar-track" aria-hidden="true">
                        {pos ? (
                          <span
                            className="forecast-bar-fill"
                            style={{
                              left: `${pos.leftPct.toFixed(1)}%`,
                              width: `${pos.widthPct.toFixed(1)}%`,
                            }}
                          />
                        ) : (
                          <span className="forecast-bar-empty" />
                        )}
                      </span>
                      <span className="forecast-temp-max mono">
                        {typeof dia.max === "number"
                          ? `${formatarNumero(dia.max, 0)}°`
                          : "—"}
                      </span>
                    </span>

                    <span className="forecast-chevron" aria-hidden="true">
                      {aberto ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                    </span>
                  </button>

                  {aberto && (
                    <div
                      id={detalheId}
                      className="forecast-day-detail"
                      role="region"
                      aria-label={`Detalhes da previsão de ${labelDia}`}
                    >
                      <div className="forecast-detail-grid">
                        <div>
                          <span>Condição (previsão)</span>
                          <strong>{labelCond}</strong>
                        </div>
                        <div>
                          <span>{ventoInfo.rotulo}</span>
                          <strong className="mono">
                            {formatarMedida(dia.vento_max_kmh, 1, "km/h")}
                          </strong>
                        </div>
                        <div>
                          <span>Umidade média</span>
                          <strong className="mono">
                            {formatarMedida(dia.umidade_media, 0, "%")}
                          </strong>
                        </div>
                        <div>
                          <span>Nuvens</span>
                          <strong className="mono">
                            {formatarMedida(dia.nuvens_pct, 0, "%")}
                          </strong>
                        </div>
                      </div>

                      {dia.parcial && (
                        <p className="forecast-note">
                          Previsão parcial: considera apenas o restante do dia de hoje
                          {fusoLegivel ? ` (${fusoLegivel})` : ""}.
                        </p>
                      )}

                      {dia.aproximado && (
                        <p className="forecast-note">
                          Valores aproximados:{" "}
                          {typeof dia.resolucao_h === "number"
                            ? `blocos de ${dia.resolucao_h} h que cruzam a meia-noite local (parte das horas é compartilhada com o dia vizinho).`
                            : "blocos multi-hora que cruzam a meia-noite local (parte das horas é compartilhada com o dia vizinho)."}
                        </p>
                      )}

                      {ventoInfo.nota && (
                        <p className="forecast-note">{ventoInfo.nota}</p>
                      )}

                      {dia.cptec && (
                        <div className="forecast-cptec-row">
                          <span className="forecast-cptec-label">
                            Previsão oficial CPTEC/INPE (separada):
                          </span>
                          {dia.cptec.condicao && <strong>{dia.cptec.condicao}</strong>}
                          <span className="mono">
                            Mín. {formatarMedida(dia.cptec.min, 0, "°C")} · Máx.{" "}
                            {formatarMedida(dia.cptec.max, 0, "°C")}
                          </span>
                        </div>
                      )}

                      {horasDia.length > 0 && (
                        <div className="forecast-hours-wrap">
                          <div className="forecast-hours-title">
                            Previsão hora a hora ({horasDia.length} h)
                          </div>
                          <div className="forecast-hours-strip">
                            {horasDia.map((h) => (
                              <div key={h.hora} className="forecast-hour-card">
                                <span className="forecast-hour-time mono">
                                  {formatarHoraCurta(h.hora)}
                                </span>
                                <IconeCondicao
                                  condicao={h.condicao}
                                  trovoada={
                                    h.condicao
                                      ? h.condicao.toLowerCase().includes("thunder")
                                      : null
                                  }
                                  size={15}
                                />
                                <strong className="mono">
                                  {formatarMedida(h.temperatura, 0, "°C")}
                                </strong>
                                <span className="forecast-hour-meta mono">
                                  {typeof h.chuva_mm === "number"
                                    ? formatarMedida(h.chuva_mm, 1, "mm")
                                    : "—"}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          <div className="forecast-footer-meta">
            <span>
              Previsão · Fontes: <strong>{formatarListaFontes(previsao.fontes)}</strong>
            </span>
            <span>
              Atualizado:{" "}
              <time className="mono">{formatarDataHora(previsao.atualizado_em)}</time>
            </span>
            {previsao.valido_ate && (
              <span>
                Válido até:{" "}
                <time className="mono">{formatarDataHora(previsao.valido_ate)}</time>
              </span>
            )}
          </div>
        </>
      )}
    </section>
  );
}
