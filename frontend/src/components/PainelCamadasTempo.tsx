import { useEffect, useRef, memo } from "react";
import {
  AlertTriangle,
  Cloud,
  CloudRain,
  ExternalLink,
  Layers,
  Pause,
  Play,
  Radio,
  RefreshCw,
  SkipBack,
  SkipForward,
  Wind,
} from "lucide-react";
import {
  avisosEstaoParciais,
  estadoEfetivoCamada,
  extrairLocalAviso,
  formatarHorarioBrasiliaEIdade,
  formatarMotivoCamada,
  formatarTituloAviso,
  resumoEstadoCamada,
  rotuloInicioAviso,
  separarAvisosPorInicio,
  totalAvisosExibido,
  traduzirQualificadorSigmet,
} from "../camadasUtil";
import { linkHttpsSeguro } from "../util";
import type {
  AvisoCamada,
  CamadaAnimadaAtiva,
  CamadaBaseIndice,
  GradeVento,
  IndiceCamadas,
  QuadroCamada,
} from "../tipos";

export type EstadoCarregamentoAvisos = "ocioso" | "carregando" | "pronto" | "erro";

interface PainelCamadasTempoProps {
  indice: IndiceCamadas | null;
  carregandoIndice: boolean;
  erroRebuscaIndice?: string | null;
  camadaAtiva: CamadaAnimadaAtiva;
  indiceQuadro: number;
  horarioImagemExibida?: string | null;
  tocando: boolean;
  reduzirMovimento: boolean;
  gradeVento: GradeVento | null;
  carregandoGrade: boolean;
  erroGrade: string | null;
  erroImagem: string | null;
  coberturaRadarDesconhecida: boolean;
  /** Avisos não vencidos; o painel separa os que já começaram dos programados. */
  avisosVigentes: readonly AvisoCamada[];
  estadoAvisos: EstadoCarregamentoAvisos;
  erroRebuscaAvisos?: string | null;
  avisosAtualizadoEm?: string | null;
  avisoSelecionadoId: string | null;
  onMudarCamada: (camada: CamadaAnimadaAtiva) => void;
  onAlternarTocar: () => void;
  onMudarQuadro: (novoIndice: number) => void;
  onSelecionarAviso: (id: string | null) => void;
  onTentarAvisosNovamente: () => void;
  /** Carimbo que muda a cada 60 s: como o painel é memoizado, é ele que reavalia idades e "ativo/programado". */
  relogio?: number;
}

export const PainelCamadasTempo = memo(function PainelCamadasTempo({
  indice,
  carregandoIndice,
  erroRebuscaIndice = null,
  camadaAtiva,
  indiceQuadro,
  horarioImagemExibida = null,
  tocando,
  reduzirMovimento,
  gradeVento,
  carregandoGrade,
  erroGrade,
  erroImagem,
  coberturaRadarDesconhecida,
  avisosVigentes,
  estadoAvisos,
  erroRebuscaAvisos = null,
  avisosAtualizadoEm = null,
  avisoSelecionadoId,
  onMudarCamada,
  onAlternarTocar,
  onMudarQuadro,
  onSelecionarAviso,
  onTentarAvisosNovamente,
}: PainelCamadasTempoProps) {
  const sat = indice?.camadas.satelite;
  const rad = indice?.camadas.radar;
  const ven = indice?.camadas.vento;
  const av = indice?.camadas.avisos;

  const estSat = resumoEstadoCamada(sat, Boolean(sat && sat.quadros.length > 0 && sat.bbox_3857));
  const estRad = resumoEstadoCamada(rad, Boolean(rad && rad.quadros.length > 0 && rad.bbox_3857));
  const estVen = resumoEstadoCamada(ven, Boolean(ven && ven.quadros.length > 0));
  const estAv = resumoEstadoCamada(av, Boolean(av && av.estado !== "indisponivel"));
  const avParcial = avisosEstaoParciais(av);
  const listaAvisosRef = useRef<HTMLUListElement | null>(null);

  // Sincroniza rolagem da lista quando um polígono é clicado no mapa
  useEffect(() => {
    if (!avisoSelecionadoId || !listaAvisosRef.current) return;
    const btn = listaAvisosRef.current.querySelector<HTMLButtonElement>(
      `button[data-aviso-id="${CSS.escape(avisoSelecionadoId)}"]`
    );
    btn?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [avisoSelecionadoId]);

  let metaAtiva: CamadaBaseIndice | undefined;
  let tipoAtiva: "satelite" | "radar" | "vento" | "avisos" | null = null;
  let quadrosAtivos: readonly QuadroCamada[] = [];
  let tipoRotulo: "OBSERVADO" | "PREVISÃO" | "AVISO OFICIAL" | null = null;
  let estadoEfetivoAtivo: { estado: string; motivo: string | null } = {
    estado: "ok",
    motivo: null,
  };

  if (camadaAtiva === "satelite") {
    metaAtiva = sat;
    tipoAtiva = "satelite";
    quadrosAtivos = sat?.quadros ?? [];
    tipoRotulo = "OBSERVADO";
    estadoEfetivoAtivo = estadoEfetivoCamada("satelite", sat);
  } else if (camadaAtiva === "radar") {
    metaAtiva = rad;
    tipoAtiva = "radar";
    quadrosAtivos = rad?.quadros ?? [];
    tipoRotulo = "OBSERVADO";
    estadoEfetivoAtivo = estadoEfetivoCamada("radar", rad);
  } else if (camadaAtiva === "vento" || camadaAtiva === "nuvens_gfs") {
    metaAtiva = ven;
    tipoAtiva = "vento";
    quadrosAtivos = ven?.quadros ?? [];
    tipoRotulo = "PREVISÃO";
    estadoEfetivoAtivo = estadoEfetivoCamada("vento", ven);
  } else if (camadaAtiva === "avisos") {
    metaAtiva = av;
    tipoAtiva = "avisos";
    tipoRotulo = "AVISO OFICIAL";
    estadoEfetivoAtivo = estadoEfetivoCamada("avisos", av);
  }

  const motivoAtivoFormatado = tipoAtiva
    ? formatarMotivoCamada(tipoAtiva, estadoEfetivoAtivo.motivo)
    : null;

  const idxSeguro =
    quadrosAtivos.length > 0
      ? Math.max(0, Math.min(quadrosAtivos.length - 1, indiceQuadro))
      : 0;
  const quadroAtual = quadrosAtivos.length > 0 ? quadrosAtivos[idxSeguro] : null;
  const horarioQuadroInfo = formatarHorarioBrasiliaEIdade(
    horarioImagemExibida ?? quadroAtual?.horario
  );

  // Legenda do vento/nuvens previstas usa validade e rodada da PRÓPRIA grade desenhada
  const horarioGradeInfo = formatarHorarioBrasiliaEIdade(gradeVento?.validade);
  const rodadaGradeInfo = formatarHorarioBrasiliaEIdade(gradeVento?.rodada);
  const linkSeguro = linkHttpsSeguro(metaAtiva?.link);

  // "Ativo" = já começou. Os que começam depois vêm em seguida, rotulados (nenhum é escondido).
  const contagemAvisos = separarAvisosPorInicio(avisosVigentes);
  const avisosOrdenados = [...contagemAvisos.ativos, ...contagemAvisos.programados];
  const totalBotaoAvisos = totalAvisosExibido(
    camadaAtiva,
    estadoAvisos,
    avisosVigentes.length,
    av?.total
  );

  // Contador reflete o quadro realmente desenhado para vento/nuvens (nunca contador novo com desenho velho)
  const idxExibidoContador = (() => {
    if (
      (camadaAtiva === "vento" || camadaAtiva === "nuvens_gfs") &&
      gradeVento &&
      quadrosAtivos.length > 0
    ) {
      const iGrade = quadrosAtivos.findIndex(
        (q) => q.horario === gradeVento.validade
      );
      if (iGrade >= 0) return iGrade;
    }
    if (
      (camadaAtiva === "satelite" || camadaAtiva === "radar") &&
      horarioImagemExibida &&
      quadrosAtivos.length > 0
    ) {
      const iImg = quadrosAtivos.findIndex(
        (q) => q.horario === horarioImagemExibida
      );
      if (iImg >= 0) return iImg;
    }
    return idxSeguro;
  })();

  // Motivos visíveis em texto (resumidos em português, com detalhes técnicos separados)
  const motivosIndisponiveis: Array<{ rotulo: string; resumo: string; detalhe: string | null }> = [];
  if (indice) {
    if (!estSat.disponivel) {
      const m = formatarMotivoCamada("satelite", estSat.motivo);
      motivosIndisponiveis.push({
        rotulo: "Satélite",
        resumo: m?.resumo ?? "indisponível",
        detalhe: m?.detalheTecnico ?? null,
      });
    }
    if (!estRad.disponivel) {
      const m = formatarMotivoCamada("radar", estRad.motivo);
      motivosIndisponiveis.push({
        rotulo: "Radar",
        resumo: m?.resumo ?? "indisponível",
        detalhe: m?.detalheTecnico ?? null,
      });
    }
    if (!estVen.disponivel) {
      const m = formatarMotivoCamada("vento", estVen.motivo);
      motivosIndisponiveis.push({
        rotulo: "Vento/Nuvens previstos",
        resumo: m?.resumo ?? "indisponível",
        detalhe: m?.detalheTecnico ?? null,
      });
    }
    if (!estAv.disponivel) {
      const m = formatarMotivoCamada("avisos", estAv.motivo);
      motivosIndisponiveis.push({
        rotulo: "Avisos",
        resumo: m?.resumo ?? "indisponível",
        detalhe: m?.detalheTecnico ?? null,
      });
    }
  }

  function handleTimelineKeyDown(e: React.KeyboardEvent<HTMLDivElement>) {
    // Só captura atalhos quando o foco estiver no próprio contêiner, sem roubar teclas de botões internos
    if (e.target !== e.currentTarget) return;
    if (quadrosAtivos.length === 0) return;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onMudarQuadro(idxSeguro > 0 ? idxSeguro - 1 : quadrosAtivos.length - 1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onMudarQuadro((idxSeguro + 1) % quadrosAtivos.length);
    } else if (e.key === " " && !reduzirMovimento) {
      e.preventDefault();
      onAlternarTocar();
    }
  }

  return (
    <div className="animated-layers-panel" aria-label="Camadas do mapa">
      <div className="animated-layers-bar">
        <span className="animated-layers-label">
          <Layers size={13} aria-hidden="true" />
          Camadas:
        </span>

        <div className="mode-toggle mode-toggle-sub" role="group" aria-label="Selecionar camada do mapa">
          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "nenhuma" ? " active" : ""}`}
            onClick={() => onMudarCamada("nenhuma")}
            aria-pressed={camadaAtiva === "nenhuma"}
          >
            Desligado
          </button>

          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "satelite" ? " active" : ""}`}
            disabled={!estSat.disponivel}
            title={!estSat.disponivel ? estSat.motivo ?? undefined : "Nuvens observadas por satélite"}
            onClick={() => onMudarCamada("satelite")}
            aria-pressed={camadaAtiva === "satelite"}
          >
            <Cloud size={13} aria-hidden="true" />
            Satélite
          </button>

          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "radar" ? " active" : ""}`}
            disabled={!estRad.disponivel}
            title={!estRad.disponivel ? estRad.motivo ?? undefined : "Chuva observada por radar"}
            onClick={() => onMudarCamada("radar")}
            aria-pressed={camadaAtiva === "radar"}
          >
            <CloudRain size={13} aria-hidden="true" />
            Radar
          </button>

          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "vento" ? " active" : ""}`}
            disabled={!estVen.disponivel}
            title={!estVen.disponivel ? estVen.motivo ?? undefined : "Partículas de vento previstas"}
            onClick={() => onMudarCamada("vento")}
            aria-pressed={camadaAtiva === "vento"}
          >
            <Wind size={13} aria-hidden="true" />
            Vento previsto
          </button>

          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "nuvens_gfs" ? " active" : ""}`}
            disabled={!estVen.disponivel}
            title={!estVen.disponivel ? estVen.motivo ?? undefined : "Cobertura de nuvens prevista (separada do satélite)"}
            onClick={() => onMudarCamada("nuvens_gfs")}
            aria-pressed={camadaAtiva === "nuvens_gfs"}
          >
            <Cloud size={13} aria-hidden="true" />
            Nuvens previstas
          </button>

          <button
            type="button"
            className={`toggle-btn${camadaAtiva === "avisos" ? " active" : ""}`}
            disabled={!estAv.disponivel}
            title={!estAv.disponivel ? estAv.motivo ?? undefined : "Avisos oficiais (INMET / SIGMET)"}
            onClick={() => onMudarCamada("avisos")}
            aria-pressed={camadaAtiva === "avisos"}
          >
            <AlertTriangle size={13} aria-hidden="true" />
            Avisos
            {av && estAv.disponivel && totalBotaoAvisos !== null
              ? avParcial
                ? ` (${totalBotaoAvisos}, parcial)`
                : ` (${totalBotaoAvisos})`
              : ""}
          </button>
        </div>

        {carregandoIndice && (
          <span className="layer-status-hint">Verificando camadas...</span>
        )}
        {!carregandoIndice && !indice && (
          <span className="layer-status-hint">
            Camadas animadas indisponíveis no momento.
          </span>
        )}
      </div>

      {erroRebuscaIndice && (
        <p className="layer-error-note" role="status">
          {erroRebuscaIndice}
        </p>
      )}

      {!carregandoIndice && motivosIndisponiveis.length > 0 && (
        <div className="layer-unavailable-block" role="status">
          <p className="layer-status-hint">
            Indisponível no momento —{" "}
            {motivosIndisponiveis.map((m) => `${m.rotulo}: ${m.resumo}`).join(" · ")}
          </p>
          {motivosIndisponiveis.some((m) => m.detalhe) && (
            <details className="layer-tech-details">
              <summary>Detalhes técnicos</summary>
              {motivosIndisponiveis
                .filter((m) => m.detalhe)
                .map((m) => (
                  <p key={m.rotulo} className="mono">
                    {m.rotulo}: {m.detalhe}
                  </p>
                ))}
            </details>
          )}
        </div>
      )}

      {camadaAtiva !== "nenhuma" && metaAtiva && (
        <div
          className="layer-timeline-box"
          tabIndex={quadrosAtivos.length > 0 ? 0 : undefined}
          onKeyDown={handleTimelineKeyDown}
          aria-label={`Controles da camada ${camadaAtiva}`}
        >
          <div className="layer-timeline-top">
            {tipoRotulo && (
              <span
                className={`origin-tag ${tipoRotulo === "PREVISÃO" ? "previsao" : "observado"}`}
              >
                <Radio size={11} aria-hidden="true" />
                {tipoRotulo}
              </span>
            )}

            {estadoEfetivoAtivo.estado === "atrasado" && (
              <span className="stale-pill">
                Atrasado
                {motivoAtivoFormatado ? ` · ${motivoAtivoFormatado.resumo}` : ""}
              </span>
            )}

            {quadrosAtivos.length > 0 && (
              <div className="timeline-controls" role="group" aria-label="Linha do tempo">
                <button
                  type="button"
                  className="timeline-btn"
                  aria-label="Quadro anterior"
                  onClick={() =>
                    onMudarQuadro(
                      idxSeguro > 0 ? idxSeguro - 1 : quadrosAtivos.length - 1
                    )
                  }
                >
                  <SkipBack size={13} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  className="timeline-btn"
                  disabled={reduzirMovimento}
                  title={
                    reduzirMovimento
                      ? "Animação desativada pela preferência de movimento reduzido do sistema"
                      : undefined
                  }
                  aria-label={tocando ? "Pausar animação" : "Tocar animação"}
                  onClick={onAlternarTocar}
                >
                  {tocando ? (
                    <Pause size={13} aria-hidden="true" />
                  ) : (
                    <Play size={13} aria-hidden="true" />
                  )}
                  <span>{tocando ? "Pausar" : "Tocar"}</span>
                </button>
                <button
                  type="button"
                  className="timeline-btn"
                  aria-label="Próximo quadro"
                  onClick={() =>
                    onMudarQuadro((idxSeguro + 1) % quadrosAtivos.length)
                  }
                >
                  <SkipForward size={13} aria-hidden="true" />
                </button>
                <span className="timeline-counter mono">
                  {idxExibidoContador + 1}/{quadrosAtivos.length}
                </span>
              </div>
            )}

            {(camadaAtiva === "satelite" || camadaAtiva === "radar") &&
              horarioQuadroInfo && (
                <span className="timeline-timestamp mono">
                  {horarioQuadroInfo.horarioBrt}
                  {horarioQuadroInfo.idadeTexto
                    ? ` · ${horarioQuadroInfo.idadeTexto}`
                    : ""}
                </span>
              )}

            {(camadaAtiva === "vento" || camadaAtiva === "nuvens_gfs") &&
              horarioGradeInfo && (
                <span className="timeline-timestamp mono">
                  {horarioGradeInfo.horarioBrt}
                  {horarioGradeInfo.idadeTexto
                    ? ` · ${horarioGradeInfo.idadeTexto}`
                    : ""}
                </span>
              )}
          </div>

          {/* Slot de altura reservada (zero layout-shift ao carregar ou exibir erro de quadro) */}
          {(camadaAtiva === "satelite" ||
            camadaAtiva === "radar" ||
            camadaAtiva === "vento" ||
            camadaAtiva === "nuvens_gfs") && (
            <div className="layer-feedback-slot">
              {(camadaAtiva === "satelite" || camadaAtiva === "radar") &&
                erroImagem && (
                  <p className="layer-error-note layer-feedback-floating" role="alert">
                    {erroImagem}
                  </p>
                )}

              {(camadaAtiva === "vento" || camadaAtiva === "nuvens_gfs") &&
                erroGrade && (
                  <p className="layer-error-note layer-feedback-floating" role="alert">
                    {erroGrade}
                  </p>
                )}

              {(camadaAtiva === "vento" || camadaAtiva === "nuvens_gfs") &&
                !erroGrade &&
                carregandoGrade && (
                  <p
                    className="layer-status-hint layer-feedback-inline"
                    role="status"
                    aria-live={tocando ? "off" : "polite"}
                  >
                    Carregando grade do quadro selecionado...
                  </p>
                )}
            </div>
          )}

          {camadaAtiva === "vento" && gradeVento && (
            <p className="layer-legend-note">
              Animação a partir do modelo {ven?.modelo ?? "GFS 0,5°"}, rodada{" "}
              {rodadaGradeInfo?.horarioBrt ?? gradeVento.rodada ?? "—"}, horário{" "}
              {horarioGradeInfo?.horarioBrt ?? gradeVento.validade}. Toque ou passe o
              mouse no mapa para ver o valor real do ponto de grade mais próximo (sem
              interpolar).
            </p>
          )}

          {camadaAtiva === "nuvens_gfs" && gradeVento && (
            <p className="layer-legend-note">
              Nuvens previstas pelo modelo {ven?.modelo ?? "GFS 0,5°"} (separadas do
              satélite observado), rodada{" "}
              {rodadaGradeInfo?.horarioBrt ?? gradeVento.rodada ?? "—"}, horário{" "}
              {horarioGradeInfo?.horarioBrt ?? gradeVento.validade}. Campo interpolado
              no espaço entre os pontos da grade 0,5° apenas para visualização (toque
              ou passe o mouse no mapa para o valor real do ponto mais próximo).
            </p>
          )}

          {camadaAtiva === "radar" && (
            <p className="layer-legend-note">
              {coberturaRadarDesconhecida ? (
                <>
                  <strong>Cobertura de radar desconhecida</strong> no momento (não é
                  possível distinguir áreas sem radar de áreas sem chuva).
                </>
              ) : (
                <>
                  Área hachurada no mapa indica <strong>sem radar</strong> (sem
                  cobertura), nunca &ldquo;sem chuva&rdquo;.
                </>
              )}
            </p>
          )}

          {reduzirMovimento && quadrosAtivos.length > 0 && (
            <p className="layer-legend-note">
              Movimento reduzido ativo: reprodução automática desabilitada (avance
              quadro a quadro com Anterior/Próximo).
            </p>
          )}

          <div className="layer-credit-row">
            <span>
              Fonte: <strong>{metaAtiva.credito ?? metaAtiva.fonte ?? "—"}</strong>
            </span>
            {linkSeguro && (
              <a
                href={linkSeguro}
                target="_blank"
                rel="noopener noreferrer"
                className="layer-credit-link"
              >
                <span>Referência da fonte</span>
                <ExternalLink size={12} aria-hidden="true" />
              </a>
            )}
          </div>

          {motivoAtivoFormatado?.detalheTecnico && (
            <details className="layer-tech-details">
              <summary>Detalhes técnicos da fonte</summary>
              <p className="mono">{motivoAtivoFormatado.detalheTecnico}</p>
            </details>
          )}

          {camadaAtiva === "avisos" && (
            <p className="layer-legend-note">
              SIGMET é <strong>aviso para aviação</strong>; não substitui os avisos do
              INMET.
            </p>
          )}

          {camadaAtiva === "avisos" && (
            <div className="layer-warnings-list" aria-label="Lista de avisos oficiais ativos">
              {erroRebuscaAvisos && (
                <p className="layer-error-note" role="status">
                  {erroRebuscaAvisos}
                  {avisosAtualizadoEm
                    ? ` (Última atualização: ${formatarHorarioBrasiliaEIdade(avisosAtualizadoEm)?.horarioBrt ?? avisosAtualizadoEm})`
                    : ""}
                </p>
              )}
              {estadoAvisos === "carregando" ? (
                <p className="layer-status-hint" role="status">
                  Carregando avisos oficiais...
                </p>
              ) : estadoAvisos === "erro" ? (
                <div className="timeout-banner" role="alert">
                  <AlertTriangle size={15} aria-hidden="true" />
                  <span>Não foi possível carregar os avisos oficiais.</span>
                  <button
                    type="button"
                    className="retry-inline-btn"
                    onClick={onTentarAvisosNovamente}
                  >
                    <RefreshCw size={13} aria-hidden="true" />
                    Tentar de novo
                  </button>
                </div>
              ) : avisosVigentes.length === 0 ? (
                <p className="layer-legend-note">
                  {estadoEfetivoAtivo.estado === "atrasado"
                    ? "A consulta de avisos está atrasada — não há avisos registrados na última atualização disponível."
                    : "Nenhum aviso oficial ativo no momento."}
                </p>
              ) : (
                <>
                  <div className="warnings-list-header">
                    <strong>
                      {contagemAvisos.ativos.length}{" "}
                      {contagemAvisos.ativos.length === 1 ? "aviso ativo" : "avisos ativos"}
                    </strong>
                    {contagemAvisos.programados.length > 0 && (
                      <span className="warnings-scroll-hint">
                        {contagemAvisos.programados.length}{" "}
                        {contagemAvisos.programados.length === 1
                          ? "aviso programado (ainda não começou)"
                          : "avisos programados (ainda não começaram)"}
                      </span>
                    )}
                    {avisosVigentes.length > 3 && (
                      <span className="warnings-scroll-hint">
                        Role a lista para ver todos · selecione para destacar no mapa
                      </span>
                    )}
                  </div>
                  <ul
                    ref={listaAvisosRef}
                    className="warnings-ul"
                    tabIndex={0}
                    aria-label={`Lista rolável com ${contagemAvisos.ativos.length} avisos ativos e ${contagemAvisos.programados.length} programados`}
                  >
                    {avisosOrdenados.map((item, pos) => {
                      const programado = pos >= contagemAvisos.ativos.length;
                      const primeiroProgramado =
                        programado && pos === contagemAvisos.ativos.length;
                      const selecionado = avisoSelecionadoId === item.id;
                      const ehSigmet = item.fonte.toLowerCase() === "sigmet";
                      const tituloLimpo = formatarTituloAviso(item);
                      const qualificador = ehSigmet
                        ? traduzirQualificadorSigmet(item.severidade)
                        : item.severidade;
                      const localTexto = extrairLocalAviso(item);
                      const inicioRotulo = rotuloInicioAviso(item.inicio);
                      const fim = formatarHorarioBrasiliaEIdade(item.fim)?.horarioBrt;
                      return (
                        <li key={item.id} className={programado ? "warning-scheduled" : undefined}>
                          {primeiroProgramado && (
                            <span className="warnings-group-label" role="presentation">
                              Programados — ainda não começaram
                            </span>
                          )}
                          <button
                            type="button"
                            data-aviso-id={item.id}
                            className={`warning-list-btn${selecionado ? " active" : ""}`}
                            aria-pressed={selecionado}
                            onClick={() =>
                              onSelecionarAviso(selecionado ? null : item.id)
                            }
                          >
                            <span className="warning-item-head">
                              <strong>{tituloLimpo}</strong>
                              {ehSigmet && (
                                <span className="warning-aviation-pill">
                                  Aviso para aviação
                                </span>
                              )}
                              {qualificador && (
                                <span className="warning-sev-pill">{qualificador}</span>
                              )}
                              <span className="warning-src-pill">
                                {item.fonte.toUpperCase()}
                              </span>
                            </span>
                            {localTexto && (
                              <span className="warning-item-local">{localTexto}</span>
                            )}
                            <span className="warning-item-meta mono">
                              {inicioRotulo} · {fim ? `Fim: ${fim}` : "Fim: —"}
                              {item.movimento
                                ? ` · Movimento: ${Math.round(item.movimento.direcao_graus)}° a ${Math.round(item.movimento.velocidade_kmh)} km/h`
                                : ""}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
