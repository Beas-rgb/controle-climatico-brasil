import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUp,
  Calendar,
  Clock,
  Loader2,
  MapPin,
  Radio,
  RefreshCw,
} from "lucide-react";
import { obterPrevisaoMunicipio } from "../api";
import {
  decidirProximoEstadoPrevisaoCidade,
  estadoInicialPrevisaoCidade,
  maiorChuvaMesorregiao,
  type EstadoBuscaPrevisaoCidade,
} from "../previsaoUtil";
import type {
  CamadaTempo,
  EstadoDetalhe,
  EstadoGeoJson,
  JanelaChuva,
  ModoCor,
  Municipio,
  MunicipiosEstadoPayload,
  PrevisaoSemana as PrevisaoSemanaTipo,
} from "../tipos";
import {
  formatarDataHora,
  formatarMedida,
  resumoFontesClima,
  textoObservacao,
} from "../util";
import { ControlesCamadaMapa } from "./ControlesCamadaMapa";
import { LegendaMapa } from "./LegendaMapa";
import { MapaEstado } from "./MapaEstado";
import { PrevisaoSemana } from "./PrevisaoSemana";
import { TabelaMunicipios } from "./TabelaMunicipios";

interface DetalheEstadoProps {
  ufSelecionada: string | null;
  cidadeInicialId?: string | null;
  cidadeInicialNome?: string | null;
  estado: EstadoDetalhe | null;
  previsaoCapital: PrevisaoSemanaTipo | null;
  geoEstado: EstadoGeoJson | null;
  municipiosPayload: MunicipiosEstadoPayload | null;
  coletandoMunicipios: boolean;
  erroMunicipiosTimeout?: string | null;
  modoCor: ModoCor;
  camadaTempo: CamadaTempo;
  janelaChuva: JanelaChuva;
  carregando: boolean;
  erro: string | null;
  onMudarModoCor: (modo: ModoCor) => void;
  onMudarCamadaTempo: (camada: CamadaTempo) => void;
  onMudarJanelaChuva: (janela: JanelaChuva) => void;
  onTentarMunicipiosNovamente?: () => void;
  onVoltarAoMapa: () => void;
}

export function DetalheEstado({
  ufSelecionada,
  cidadeInicialId = null,
  cidadeInicialNome = null,
  estado,
  previsaoCapital,
  geoEstado,
  municipiosPayload,
  coletandoMunicipios,
  erroMunicipiosTimeout = null,
  modoCor,
  camadaTempo,
  janelaChuva,
  carregando,
  erro,
  onMudarModoCor,
  onMudarCamadaTempo,
  onMudarJanelaChuva,
  onTentarMunicipiosNovamente,
  onVoltarAoMapa,
}: DetalheEstadoProps) {
  const [localDestacadoId, setLocalDestacadoId] = useState<string | null>(null);
  const [cidadeSelecionadaId, setCidadeSelecionadaId] = useState<string | null>(
    cidadeInicialId
  );
  const [tentativaManualSeq, setTentativaManualSeq] = useState(0);
  const [estadoPrevisaoCidade, setEstadoPrevisaoCidade] =
    useState<EstadoBuscaPrevisaoCidade>(() => estadoInicialPrevisaoCidade());
  const previsaoCidadeRef = useRef<HTMLDivElement | null>(null);

  const ehDf =
    ufSelecionada === "DF" ||
    municipiosPayload?.tipo === "regiao_administrativa";

  const municipiosPorId = useMemo(() => {
    const mapa = new Map<string, Municipio>();
    if (municipiosPayload) {
      for (const m of municipiosPayload.municipios) {
        mapa.set(String(m.id), m);
      }
    }
    return mapa;
  }, [municipiosPayload]);

  // Sincroniza cidade selecionada ao trocar de UF ou receber cidade da busca global
  useEffect(() => {
    setCidadeSelecionadaId(cidadeInicialId ?? null);
    setEstadoPrevisaoCidade(estadoInicialPrevisaoCidade());
  }, [ufSelecionada, cidadeInicialId]);

  // Busca sob demanda da previsão semanal da cidade/RA com máquina de estados pura:
  // 202 / 429 / erro de rede -> desistência sem spinner + botão "Tentar de novo";
  // 404 -> "sem previsão" sem botão;
  // 200 vencida -> mantém dado com etiqueta "Desatualizado" e rebusca com limite respeitando aba visível.
  useEffect(() => {
    if (!cidadeSelecionadaId) {
      setEstadoPrevisaoCidade(estadoInicialPrevisaoCidade());
      return;
    }

    let cancelado = false;
    let timerId: number | null = null;
    let pendenteAoFicarVisivel = false;
    let controller = new AbortController();
    let estadoAtual = estadoInicialPrevisaoCidade();

    setEstadoPrevisaoCidade(estadoAtual);

    const handleVisibilityChange = () => {
      if (
        !cancelado &&
        pendenteAoFicarVisivel &&
        document.visibilityState === "visible"
      ) {
        pendenteAoFicarVisivel = false;
        void buscar(cidadeSelecionadaId);
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);

    async function buscar(id: string) {
      controller = new AbortController();
      const resp = await obterPrevisaoMunicipio(id, controller.signal);
      if (cancelado) return;

      const decisao = decidirProximoEstadoPrevisaoCidade(estadoAtual, resp);
      estadoAtual = decisao.estado;
      setEstadoPrevisaoCidade(estadoAtual);

      if (decisao.reagendarEmMs !== null) {
        timerId = window.setTimeout(() => {
          timerId = null;
          if (cancelado) return;
          if (decisao.exigeAbaVisivel && document.visibilityState !== "visible") {
            pendenteAoFicarVisivel = true;
            return;
          }
          void buscar(id);
        }, decisao.reagendarEmMs);
      }
    }

    void buscar(cidadeSelecionadaId);

    return () => {
      cancelado = true;
      pendenteAoFicarVisivel = false;
      controller.abort();
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      if (timerId !== null) {
        window.clearTimeout(timerId);
      }
    };
  }, [cidadeSelecionadaId, tentativaManualSeq]);

  // Detecção dinâmica de Próx. 1 h no detalhe por cidade (sem regra fixa por UF)
  const temProx1hCidades = useMemo(() => {
    if (!municipiosPayload || municipiosPayload.municipios.length === 0) {
      return true;
    }
    return municipiosPayload.municipios.some(
      (m) => typeof m.clima.chuva?.prox_1h_mm === "number"
    );
  }, [municipiosPayload]);

  const janelaChuvaEstado: JanelaChuva =
    !temProx1hCidades && janelaChuva === "prox_1h" ? "agora" : janelaChuva;

  const modoCorEstado: ModoCor =
    modoCor === "previsao" ? "temperatura" : modoCor;

  const semanaCapitalComCptec = useMemo(() => {
    if (!previsaoCapital || previsaoCapital.dias.length === 0) return false;
    return previsaoCapital.dias.some((d) => Boolean(d.cptec));
  }, [previsaoCapital]);

  const cidadeSelecionada = cidadeSelecionadaId
    ? municipiosPorId.get(cidadeSelecionadaId) ?? null
    : null;

  const nomeCidadeExibida =
    cidadeSelecionada?.nome ??
    (cidadeSelecionadaId === cidadeInicialId ? cidadeInicialNome : null);

  function handleSelecionarCidade(id: string) {
    if (id === cidadeSelecionadaId) {
      setTentativaManualSeq((n) => n + 1);
    } else {
      setCidadeSelecionadaId(id);
    }
    window.requestAnimationFrame(() => {
      previsaoCidadeRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "nearest",
      });
    });
  }

  function handleTentarPrevisaoCidadeNovamente() {
    setTentativaManualSeq((n) => n + 1);
  }

  if (!ufSelecionada) {
    return (
      <section className="panel detail-empty-panel" aria-label="Detalhe do estado">
        <p className="empty-state">
          Clique em qualquer estado no mapa acima para visualizar o mapa por município
          (ou por Região Administrativa no DF) e a tabela completa com fontes de dados.
        </p>
      </section>
    );
  }

  const obsCapital = estado ? textoObservacao(estado.clima) : null;
  const maiorChuvaDia = estado
    ? maiorChuvaMesorregiao(estado.mesorregioes)
    : null;

  return (
    <section className="panel detail-panel" aria-labelledby="detalhe-estado-heading">
      <div className="panel-header detail-header-bar">
        <div className="detail-title-wrap">
          <span
            className={`uf-badge mono${estado?.nivel_max ? ` ${estado.nivel_max}` : ""}`}
          >
            {ufSelecionada}
          </span>
          <div>
            <h2 id="detalhe-estado-heading">
              {estado ? estado.nome : `Estado ${ufSelecionada}`}
            </h2>
            {estado && (
              <p className="detail-sub">
                <MapPin size={13} aria-hidden="true" />
                <span>
                  Capital: {estado.capital} · Região {estado.regiao}
                </span>
                <span className="sep">·</span>
                <span className="mono">
                  {formatarDataHora(estado.clima.atualizado_em)}
                </span>
              </p>
            )}
          </div>
        </div>

        <button type="button" className="btn-back-map" onClick={onVoltarAoMapa}>
          <ArrowUp size={15} aria-hidden="true" />
          Voltar ao mapa
        </button>
      </div>

      {erro ? (
        <div className="detail-error">{erro}</div>
      ) : carregando && !estado ? (
        <p className="empty-state">Carregando dados de {ufSelecionada}...</p>
      ) : estado ? (
        <>
          <div className={`state-summary-grid${semanaCapitalComCptec ? " cols-3" : ""}`}>
            <div className="summary-box">
              <span className="summary-label">Capital ({estado.capital})</span>
              <strong className="summary-value mono">
                {formatarMedida(estado.clima.temperatura, 1, "°C")}
              </strong>
              <span className="summary-meta">
                Umidade {formatarMedida(estado.clima.umidade, 0, "%")} · Vento{" "}
                {formatarMedida(estado.clima.vento_kmh, 1, "km/h")}
              </span>
              <div className="summary-provenance">
                <span>Fontes: {resumoFontesClima(estado.clima)}</span>
                {obsCapital && (
                  <span className="obs-pill">
                    <Radio size={11} aria-hidden="true" />
                    {obsCapital}
                  </span>
                )}
                {estado.clima.desatualizado && (
                  <span className="stale-pill">
                    <Clock size={11} aria-hidden="true" />
                    Desatualizado
                  </span>
                )}
              </div>
            </div>

            <div className="summary-box">
              <span className="summary-label">Faixa de temperatura</span>
              <strong className="summary-value mono">
                {formatarMedida(estado.resumo.temp_min, 1, "°C")} —{" "}
                {formatarMedida(estado.resumo.temp_max, 1, "°C")}
              </strong>
              <span className="summary-meta">Mínima e máxima no estado</span>
            </div>

            <div className="summary-box">
              <span className="summary-label">Umidade média / Maior chuva (dia)</span>
              <strong className="summary-value mono">
                {formatarMedida(estado.resumo.umidade_media, 0, "%")} ·{" "}
                {maiorChuvaDia
                  ? formatarMedida(maiorChuvaDia.chuva_mm, 1, "mm")
                  : "—"}
              </strong>
              <span className="summary-meta">
                {maiorChuvaDia ? `${maiorChuvaDia.nome} · ` : ""}
                {estado.resumo.mesorregioes_com_alerta} de {estado.mesorregioes.length}{" "}
                mesorregiões em alerta
              </span>
            </div>

            {!semanaCapitalComCptec && (
              <div className="summary-box">
                <span className="summary-label">
                  <Calendar size={12} className="inline-icon" aria-hidden="true" />
                  Previsão oficial CPTEC/INPE
                </span>
                {estado.previsao_cptec ? (
                  <>
                    <strong className="summary-value">
                      {estado.previsao_cptec.condicao}
                    </strong>
                    <span className="summary-meta mono">
                      Mín. {formatarMedida(estado.previsao_cptec.min, 0, "°C")} · Máx.{" "}
                      {formatarMedida(estado.previsao_cptec.max, 0, "°C")}
                    </span>
                  </>
                ) : (
                  <>
                    <strong className="summary-value muted">sem dado</strong>
                    <span className="summary-meta">Previsão CPTEC indisponível</span>
                  </>
                )}
              </div>
            )}
          </div>

          <PrevisaoSemana
            titulo={`Próximos 7 dias · ${estado.capital}`}
            subtitulo="Capital do estado — toque em um dia para detalhes e previsão hora a hora"
            previsao={previsaoCapital}
          />

          {coletandoMunicipios && (
            <div className="collecting-banner" role="status" aria-live="polite">
              <Loader2 size={16} className="spin-icon" aria-hidden="true" />
              <span>
                Coletando dados das{" "}
                {ehDf ? "Regiões Administrativas do DF" : "cidades"} em tempo real
                (atualizando a cada 3 s)...
              </span>
            </div>
          )}

          {erroMunicipiosTimeout && !coletandoMunicipios && (
            <div className="timeout-banner" role="alert" aria-live="polite">
              <AlertTriangle size={16} aria-hidden="true" />
              <span>{erroMunicipiosTimeout}</span>
              {onTentarMunicipiosNovamente && (
                <button
                  type="button"
                  className="retry-inline-btn"
                  onClick={onTentarMunicipiosNovamente}
                >
                  <RefreshCw size={13} aria-hidden="true" />
                  Tentar de novo
                </button>
              )}
            </div>
          )}

          <div className="detail-map-block">
            <div className="detail-map-header">
              <h3 className="subsection-title">
                Mapa por {ehDf ? "Região Administrativa" : "Município"}
                {municipiosPayload
                  ? ` (${municipiosPayload.municipios.length})`
                  : ""}
              </h3>
              <ControlesCamadaMapa
                modoCor={modoCorEstado}
                camadaTempo={camadaTempo}
                janelaChuva={janelaChuvaEstado}
                desabilitarProx1h={!temProx1hCidades}
                motivoProx1hIndisponivel="Previsão de 1 h indisponível para estas cidades (exibindo Agora)"
                onMudarModoCor={onMudarModoCor}
                onMudarCamadaTempo={onMudarCamadaTempo}
                onMudarJanelaChuva={onMudarJanelaChuva}
              />
            </div>
            <MapaEstado
              nomeEstado={estado.nome}
              ehDf={ehDf}
              geoEstado={geoEstado}
              municipiosPorId={municipiosPorId}
              modoCor={modoCorEstado}
              camadaTempo={camadaTempo}
              janelaChuva={janelaChuvaEstado}
              localDestacadoId={localDestacadoId}
              localSelecionadoId={cidadeSelecionadaId}
              carregandoGeo={carregando && !geoEstado}
              onDestacarLocal={setLocalDestacadoId}
              onSelecionarLocal={handleSelecionarCidade}
            />
            <LegendaMapa
              modoCor={modoCorEstado}
              camadaTempo={camadaTempo}
              janelaChuva={janelaChuvaEstado}
            />
          </div>

          {cidadeSelecionadaId &&
            (nomeCidadeExibida ||
              estadoPrevisaoCidade.fase === "aguardando" ||
              estadoPrevisaoCidade.fase === "desistiu" ||
              estadoPrevisaoCidade.fase === "pronto") && (
              <div ref={previsaoCidadeRef} className="city-forecast-anchor">
                <PrevisaoSemana
                  titulo={
                    nomeCidadeExibida
                      ? `Próximos 7 dias · ${nomeCidadeExibida}`
                      : "Próximos 7 dias · Cidade selecionada"
                  }
                  subtitulo={
                    cidadeSelecionada?.mesorregiao
                      ? `${cidadeSelecionada.mesorregiao} · ${estado.uf}`
                      : estado.nome
                  }
                  previsao={estadoPrevisaoCidade.previsao}
                  aguardando={estadoPrevisaoCidade.fase === "aguardando"}
                  mensagemAguardando={
                    estadoPrevisaoCidade.fase === "aguardando"
                      ? estadoPrevisaoCidade.mensagem
                      : null
                  }
                  mensagemDesistencia={
                    estadoPrevisaoCidade.fase === "desistiu"
                      ? estadoPrevisaoCidade.mensagem
                      : null
                  }
                  onTentarNovamente={
                    estadoPrevisaoCidade.podeTentarNovamente
                      ? handleTentarPrevisaoCidadeNovamente
                      : undefined
                  }
                  onFechar={() => setCidadeSelecionadaId(null)}
                />
              </div>
            )}

          {municipiosPayload && municipiosPayload.municipios.length > 0 && (
            <TabelaMunicipios
              municipios={municipiosPayload.municipios}
              ehDf={ehDf}
              localDestacadoId={localDestacadoId}
              localSelecionadoId={cidadeSelecionadaId}
              onDestacarLocal={setLocalDestacadoId}
              onSelecionarLocal={handleSelecionarCidade}
            />
          )}
        </>
      ) : null}
    </section>
  );
}
