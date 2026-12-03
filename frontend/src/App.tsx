import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, WifiOff } from "lucide-react";
import {
  ApiError,
  obterAlertas,
  obterBrasil,
  obterEstadoDetalhe,
  obterEstados,
  obterFontes,
  obterGeoBrasil,
  obterGeoEstado,
  obterMunicipiosEstado,
  obterPrevisaoCapitais,
  obterSaude,
} from "./api";
import { BarraNavegacao } from "./components/BarraNavegacao";
import { Cabecalho } from "./components/Cabecalho";
import { DetalheEstado } from "./components/DetalheEstado";
import { MapaBrasil } from "./components/MapaBrasil";
import { PainelAlertas } from "./components/PainelAlertas";
import { ResumoNacional } from "./components/ResumoNacional";
import { SecaoFontes } from "./components/SecaoFontes";
import {
  dadosColetaAtrasados,
  deveRebuscarMunicipiosAntigos,
  proximoPassoPolling202,
} from "./previsaoUtil";
import type {
  Alerta,
  BrasilGeoJson,
  CamadaTempo,
  EstadoDetalhe,
  EstadoGeoJson,
  EstadoResumo,
  FonteStatus,
  JanelaChuva,
  ModoCor,
  MunicipiosEstadoPayload,
  PrevisaoSemana,
  ResumoBrasil,
  SaudeApi,
  SecaoNav,
} from "./tipos";
import { formatarDataHora } from "./util";

const INTERVALO_ATUALIZACAO_MS = 30000;
const INTERVALO_MUNICIPIOS_MS = 3000;
const INTERVALO_PARCIAL_MS = 15000;
const MAX_TENTATIVAS_PARCIAIS = 20;
const MAX_TENTATIVAS_202_MUNICIPIOS = 25;
const COOLDOWN_REBUSCA_MUNICIPIOS_MS = 60000;

function municipiosEstaoParciais(payload: MunicipiosEstadoPayload): boolean {
  if (payload.municipios.length === 0) return true;
  return payload.municipios.some(
    (m) =>
      Boolean(m.clima.desatualizado) ||
      m.clima.temperatura === null ||
      !m.clima.vento ||
      !m.clima.chuva ||
      !m.clima.nuvens
  );
}

export function App() {
  const [saude, setSaude] = useState<SaudeApi | null>(null);
  const [brasil, setBrasil] = useState<ResumoBrasil | null>(null);
  const [alertas, setAlertas] = useState<Alerta[]>([]);
  const [estados, setEstados] = useState<EstadoResumo[]>([]);
  const [fontes, setFontes] = useState<FonteStatus[]>([]);
  const [geoBrasil, setGeoBrasil] = useState<BrasilGeoJson | null>(null);
  const [previsaoCapitaisPorUf, setPrevisaoCapitaisPorUf] = useState<
    ReadonlyMap<string, PrevisaoSemana>
  >(() => new Map());
  const [erroPrevisaoCapitais, setErroPrevisaoCapitais] = useState(false);

  const [online, setOnline] = useState(true);
  const [aguardandoColeta, setAguardandoColeta] = useState(false);
  const [carregandoGeral, setCarregandoGeral] = useState(true);

  const [modoCor, setModoCor] = useState<ModoCor>("temperatura");
  const [camadaTempo, setCamadaTempo] = useState<CamadaTempo>("ventos");
  const [janelaChuva, setJanelaChuva] = useState<JanelaChuva>("agora");
  const [secaoAtiva, setSecaoAtiva] = useState<SecaoNav>("visao-geral");
  const [menuAberto, setMenuAberto] = useState(false);

  const [ufSelecionada, setUfSelecionada] = useState<string | null>(null);
  const [cidadeInicialId, setCidadeInicialId] = useState<string | null>(null);
  const [cidadeInicialNome, setCidadeInicialNome] = useState<string | null>(null);
  const [estadoDetalhe, setEstadoDetalhe] = useState<EstadoDetalhe | null>(null);
  const [geoEstadoAtual, setGeoEstadoAtual] = useState<EstadoGeoJson | null>(null);
  const [municipiosAtual, setMunicipiosAtual] =
    useState<MunicipiosEstadoPayload | null>(null);
  const [coletandoMunicipios, setColetandoMunicipios] = useState(false);
  const [erroMunicipiosTimeout, setErroMunicipiosTimeout] = useState<string | null>(null);
  const [carregandoDetalhe, setCarregandoDetalhe] = useState(false);
  const [erroDetalhe, setErroDetalhe] = useState<string | null>(null);

  const geoBrasilRef = useRef<BrasilGeoJson | null>(null);
  const cacheGeoEstadosRef = useRef<Map<string, EstadoGeoJson>>(new Map());
  const ufSelecionadaRef = useRef<string | null>(null);
  const municipiosAtualRef = useRef<MunicipiosEstadoPayload | null>(null);
  const timerMunicipiosRef = useRef<number | null>(null);
  const abortMunicipiosRef = useRef<AbortController | null>(null);
  const abortDetalheRef = useRef<AbortController | null>(null);
  const consultandoMunicipiosRef = useRef<boolean>(false);
  const ultimaRebuscaStaleMsRef = useRef<number>(0);
  const tentativasParciaisRef = useRef<number>(0);
  const tentativas202Ref = useRef<number>(0);
  const rotaPrevisaoCapitaisAtivaRef = useRef<boolean>(true);

  const visaoGeralRef = useRef<HTMLDivElement | null>(null);
  const mapaSectionRef = useRef<HTMLDivElement | null>(null);
  const detalheSectionRef = useRef<HTMLDivElement | null>(null);
  const alertasSectionRef = useRef<HTMLDivElement | null>(null);
  const fontesSectionRef = useRef<HTMLDivElement | null>(null);

  ufSelecionadaRef.current = ufSelecionada;
  municipiosAtualRef.current = municipiosAtual;

  const limparTimerMunicipios = useCallback(() => {
    if (timerMunicipiosRef.current !== null) {
      window.clearTimeout(timerMunicipiosRef.current);
      timerMunicipiosRef.current = null;
    }
  }, []);

  const abortarMunicipios = useCallback(() => {
    if (abortMunicipiosRef.current) {
      abortMunicipiosRef.current.abort();
      abortMunicipiosRef.current = null;
    }
    consultandoMunicipiosRef.current = false;
  }, []);

  const abortarDetalhe = useCallback(() => {
    if (abortDetalheRef.current) {
      abortDetalheRef.current.abort();
      abortDetalheRef.current = null;
    }
  }, []);

  const estadosPorUf = useMemo(() => {
    const mapa = new Map<string, EstadoResumo>();
    for (const est of estados) {
      mapa.set(est.uf.toUpperCase(), est);
    }
    return mapa;
  }, [estados]);

  const consultarMunicipios = useCallback(
    async (ufRaw: string) => {
      const uf = ufRaw.toUpperCase();
      limparTimerMunicipios();
      abortarMunicipios();

      const controller = new AbortController();
      abortMunicipiosRef.current = controller;
      consultandoMunicipiosRef.current = true;

      try {
        const resp = await obterMunicipiosEstado(uf, controller.signal);
        if (controller.signal.aborted || ufSelecionadaRef.current !== uf) return;
        consultandoMunicipiosRef.current = false;

        if (resp.status === "coletando") {
          const passo = proximoPassoPolling202(
            tentativas202Ref.current,
            MAX_TENTATIVAS_202_MUNICIPIOS
          );
          if (passo.acao === "reagendar") {
            tentativas202Ref.current = passo.proximaTentativa;
            setErroMunicipiosTimeout(null);
            setColetandoMunicipios(true);
            timerMunicipiosRef.current = window.setTimeout(() => {
              timerMunicipiosRef.current = null;
              if (ufSelecionadaRef.current === uf) {
                void consultarMunicipios(uf);
              }
            }, INTERVALO_MUNICIPIOS_MS);
          } else {
            setColetandoMunicipios(false);
            setErroMunicipiosTimeout(
              "A coleta dos municípios demorou mais do que o esperado. Tente novamente em instantes."
            );
          }
          return;
        }

        tentativas202Ref.current = 0;
        setErroMunicipiosTimeout(null);
        setColetandoMunicipios(false);
        setMunicipiosAtual(resp.dados);
        municipiosAtualRef.current = resp.dados;

        // Se o arquivo vier parcial (desatualizado, sem dado ou sem grupos v3.2),
        // rebusca automaticamente em intervalo moderado até completar ou atingir o limite.
        if (municipiosEstaoParciais(resp.dados)) {
          if (tentativasParciaisRef.current < MAX_TENTATIVAS_PARCIAIS) {
            tentativasParciaisRef.current += 1;
            timerMunicipiosRef.current = window.setTimeout(() => {
              timerMunicipiosRef.current = null;
              if (ufSelecionadaRef.current === uf) {
                void consultarMunicipios(uf);
              }
            }, INTERVALO_PARCIAL_MS);
          }
        } else {
          tentativasParciaisRef.current = 0;
        }
      } catch (err) {
        if (controller.signal.aborted || ufSelecionadaRef.current !== uf) return;
        consultandoMunicipiosRef.current = false;
        setColetandoMunicipios(false);
        if (err instanceof ApiError && err.status === 404) {
          // endpoint ainda não disponível ou UF inválida
          return;
        }
        if (!(err instanceof ApiError)) {
          setOnline(false);
        }
        // Reagenda após falha passageira sem ultrapassar o limite de tentativas
        if (tentativasParciaisRef.current < MAX_TENTATIVAS_PARCIAIS) {
          tentativasParciaisRef.current += 1;
          timerMunicipiosRef.current = window.setTimeout(() => {
            timerMunicipiosRef.current = null;
            if (ufSelecionadaRef.current === uf) {
              void consultarMunicipios(uf);
            }
          }, INTERVALO_PARCIAL_MS);
        }
      } finally {
        if (abortMunicipiosRef.current === controller) {
          abortMunicipiosRef.current = null;
          consultandoMunicipiosRef.current = false;
        }
      }
    },
    [abortarMunicipios, limparTimerMunicipios]
  );

  const tentarRebuscarMunicipiosSeAntigos = useCallback(() => {
    const uf = ufSelecionadaRef.current;
    const payload = municipiosAtualRef.current;
    const agoraMs = Date.now();
    if (
      deveRebuscarMunicipiosAntigos({
        ufSelecionada: uf,
        payloadUf: payload?.uf ?? null,
        geradoEm: payload?.gerado_em,
        agoraMs,
        visivel: document.visibilityState === "visible",
        consultando: consultandoMunicipiosRef.current,
        timerAtivo: timerMunicipiosRef.current !== null,
        ultimaRebuscaMs: ultimaRebuscaStaleMsRef.current,
        cooldownMs: COOLDOWN_REBUSCA_MUNICIPIOS_MS,
      }) &&
      uf
    ) {
      ultimaRebuscaStaleMsRef.current = agoraMs;
      tentativas202Ref.current = 0;
      tentativasParciaisRef.current = 0;
      void consultarMunicipios(uf);
    }
  }, [consultarMunicipios]);

  const carregarDetalhe = useCallback(
    async (ufRaw: string, silencioso: boolean) => {
      const uf = ufRaw.toUpperCase();
      abortarDetalhe();
      const controller = new AbortController();
      abortDetalheRef.current = controller;

      if (!silencioso) {
        tentativasParciaisRef.current = 0;
        tentativas202Ref.current = 0;
        setErroMunicipiosTimeout(null);
        setCarregandoDetalhe(true);
        setErroDetalhe(null);
        setMunicipiosAtual(null);
        municipiosAtualRef.current = null;
        setColetandoMunicipios(false);
      }

      const geoEmCache = cacheGeoEstadosRef.current.get(uf) ?? null;
      if (geoEmCache) {
        setGeoEstadoAtual(geoEmCache);
      } else if (!silencioso) {
        setGeoEstadoAtual(null);
      }

      try {
        const [detalhe, geo] = await Promise.all([
          obterEstadoDetalhe(uf, controller.signal),
          geoEmCache
            ? Promise.resolve(geoEmCache)
            : obterGeoEstado(uf, controller.signal).catch(() => null),
        ]);

        if (controller.signal.aborted || ufSelecionadaRef.current !== uf) return;
        setEstadoDetalhe(detalhe);
        if (geo) {
          cacheGeoEstadosRef.current.set(uf, geo);
          setGeoEstadoAtual(geo);
        }
        setErroDetalhe(null);

        if (!silencioso) {
          void consultarMunicipios(uf);
        }
      } catch (err) {
        if (controller.signal.aborted || ufSelecionadaRef.current !== uf) return;
        if (err instanceof ApiError && err.status === 404) {
          setErroDetalhe(err.erro ?? "UF não encontrada.");
        } else if (err instanceof ApiError && err.status === 503) {
          setErroDetalhe("Dados ainda não coletados. Tentando novamente em breve...");
        } else {
          setOnline(false);
          setErroDetalhe(
            "Não foi possível carregar os detalhes do estado (servidor offline)."
          );
        }
      } finally {
        if (abortDetalheRef.current === controller) {
          abortDetalheRef.current = null;
        }
        if (
          !controller.signal.aborted &&
          ufSelecionadaRef.current === uf &&
          !silencioso
        ) {
          setCarregandoDetalhe(false);
        }
      }
    },
    [abortarDetalhe, consultarMunicipios]
  );

  const carregarTudo = useCallback(
    async (forcarPrevisao = false) => {
      setCarregandoGeral(true);
      if (forcarPrevisao) {
        rotaPrevisaoCapitaisAtivaRef.current = true;
      }
      try {
        const saudeResp = await obterSaude();
        setSaude(saudeResp);
        setOnline(true);

        if (!saudeResp.carregado) {
          setAguardandoColeta(true);
          return;
        }

        const precisaGeoBrasil = geoBrasilRef.current === null;
        const consultarPrevisao = rotaPrevisaoCapitaisAtivaRef.current;
        const [brasilResp, alertasResp, estadosResp, fontesResp, geoResp, prevCapResp] =
          await Promise.all([
            obterBrasil(),
            obterAlertas(),
            obterEstados(),
            obterFontes().catch(() => [] as FonteStatus[]),
            precisaGeoBrasil
              ? obterGeoBrasil()
              : Promise.resolve(geoBrasilRef.current),
            consultarPrevisao ? obterPrevisaoCapitais() : Promise.resolve(null),
          ]);

        setBrasil(brasilResp);
        setAlertas(alertasResp);
        setEstados(estadosResp);
        setFontes(fontesResp);
        if (geoResp) {
          geoBrasilRef.current = geoResp;
          setGeoBrasil(geoResp);
        }
        if (prevCapResp) {
          if (prevCapResp.status === "ok") {
            const mapaPrev = new Map<string, PrevisaoSemana>();
            for (const item of prevCapResp.dados.itens) {
              if (item.previsao) {
                mapaPrev.set(item.uf.toUpperCase(), item.previsao);
              }
            }
            setPrevisaoCapitaisPorUf(mapaPrev);
            setErroPrevisaoCapitais(false);
          } else {
            // Rota ainda ausente (404/erro/formato inválido): não repetir a cada 30 s
            rotaPrevisaoCapitaisAtivaRef.current = false;
            setErroPrevisaoCapitais(true);
          }
        }
        setAguardandoColeta(false);

        if (ufSelecionadaRef.current) {
          void carregarDetalhe(ufSelecionadaRef.current, true);
          tentarRebuscarMunicipiosSeAntigos();
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 503) {
          setOnline(true);
          setAguardandoColeta(true);
        } else {
          setOnline(false);
        }
      } finally {
        setCarregandoGeral(false);
      }
    },
    [carregarDetalhe, tentarRebuscarMunicipiosSeAntigos]
  );

  useEffect(() => {
    void carregarTudo();
    const id = window.setInterval(() => {
      void carregarTudo();
    }, INTERVALO_ATUALIZACAO_MS);

    function handleVisibilityChange() {
      if (document.visibilityState === "visible") {
        tentarRebuscarMunicipiosSeAntigos();
      }
    }

    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      limparTimerMunicipios();
      abortarMunicipios();
      abortarDetalhe();
    };
  }, [
    abortarDetalhe,
    abortarMunicipios,
    carregarTudo,
    limparTimerMunicipios,
    tentarRebuscarMunicipiosSeAntigos,
  ]);

  // Destaca item ativo na barra lateral conforme a rolagem
  useEffect(() => {
    const secoes: Array<{ id: SecaoNav; el: HTMLDivElement | null }> = [
      { id: "visao-geral", el: visaoGeralRef.current },
      { id: "mapa", el: mapaSectionRef.current },
      { id: "alertas", el: alertasSectionRef.current },
      { id: "fontes", el: fontesSectionRef.current },
    ];

    function atualizarSecaoAtiva() {
      const offset = window.scrollY + 140;
      let atual: SecaoNav = "visao-geral";
      for (const s of secoes) {
        if (s.el && s.el.offsetTop <= offset) {
          atual = s.id;
        }
      }
      setSecaoAtiva(atual);
    }

    window.addEventListener("scroll", atualizarSecaoAtiva, { passive: true });
    atualizarSecaoAtiva();
    return () => window.removeEventListener("scroll", atualizarSecaoAtiva);
  }, []);

  const navegarParaSecao = useCallback((secao: SecaoNav) => {
    setSecaoAtiva(secao);
    const mapaRefs: Record<SecaoNav, HTMLDivElement | null> = {
      "visao-geral": visaoGeralRef.current,
      mapa: mapaSectionRef.current,
      alertas: alertasSectionRef.current,
      fontes: fontesSectionRef.current,
    };
    mapaRefs[secao]?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  const abrirEstado = useCallback(
    (ufRaw: string, cidadeId: string | null, nomeCidade: string | null = null) => {
      const uf = ufRaw.toUpperCase();
      setCidadeInicialId(cidadeId);
      setCidadeInicialNome(nomeCidade);

      if (uf === ufSelecionadaRef.current && cidadeId) {
        window.requestAnimationFrame(() => {
          detalheSectionRef.current?.scrollIntoView({
            behavior: "smooth",
            block: "start",
          });
        });
        return;
      }

      limparTimerMunicipios();
      abortarMunicipios();
      tentativasParciaisRef.current = 0;
      tentativas202Ref.current = 0;
      setErroMunicipiosTimeout(null);
      setUfSelecionada(uf);
      ufSelecionadaRef.current = uf;
      setEstadoDetalhe((atual) => (atual?.uf.toUpperCase() === uf ? atual : null));
      void carregarDetalhe(uf, false);

      window.requestAnimationFrame(() => {
        detalheSectionRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      });
    },
    [abortarMunicipios, carregarDetalhe, limparTimerMunicipios]
  );

  const selecionarUf = useCallback(
    (ufRaw: string) => {
      abrirEstado(ufRaw, null);
    },
    [abrirEstado]
  );

  const selecionarCidadeGlobal = useCallback(
    (ufRaw: string, cidadeId: string, nomeCidade?: string) => {
      abrirEstado(ufRaw, cidadeId, nomeCidade ?? null);
    },
    [abrirEstado]
  );

  const tentarMunicipiosNovamente = useCallback(() => {
    const uf = ufSelecionadaRef.current;
    if (!uf) return;
    tentativas202Ref.current = 0;
    tentativasParciaisRef.current = 0;
    setErroMunicipiosTimeout(null);
    void consultarMunicipios(uf);
  }, [consultarMunicipios]);

  const voltarAoMapa = useCallback(() => {
    mapaSectionRef.current?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  }, []);

  const nomeEstadoSelecionado = ufSelecionada
    ? estadosPorUf.get(ufSelecionada)?.nome ?? ufSelecionada
    : null;

  const coletaAtrasada = useMemo(
    () =>
      online &&
      !aguardandoColeta &&
      dadosColetaAtrasados(saude?.gerado_em ?? null),
    [online, aguardandoColeta, saude?.gerado_em]
  );

  return (
    <div className="macos-desktop-stage">
      <div className="app-layout macos-window">
        <BarraNavegacao
          secaoAtiva={secaoAtiva}
          menuAberto={menuAberto}
          online={online}
          totalAlertas={alertas.length}
          onNavegar={navegarParaSecao}
          onAlternarMenu={() => setMenuAberto((v) => !v)}
          onFecharMenu={() => setMenuAberto(false)}
        />

        <div className="app-workspace">
          {!online && (
            <div className="offline-banner" role="alert" aria-live="assertive">
              <WifiOff size={15} aria-hidden="true" />
              <span>
                <strong>Servidor offline</strong> — tentando reconectar automaticamente a
                cada 30 s...
              </span>
            </div>
          )}

          {online && aguardandoColeta && (
            <div className="info-banner" role="status" aria-live="polite">
              Aguardando a primeira coleta de dados climáticos pelo servidor...
            </div>
          )}

          {coletaAtrasada && (
            <div className="stale-banner" role="status" aria-live="polite">
              <AlertTriangle size={15} aria-hidden="true" />
              <span>
                <strong>Coleta atrasada</strong> — última atualização registrada em{" "}
                <time className="mono">{formatarDataHora(saude?.gerado_em ?? null)}</time>.
              </span>
            </div>
          )}

          <Cabecalho
            online={online}
            coletaAtrasada={coletaAtrasada}
            carregando={carregandoGeral}
            geradoEm={saude?.gerado_em ?? null}
            fontesOk={saude?.fontes_ok}
            fontesTotal={saude?.fontes_total}
            nomeEstadoSelecionado={nomeEstadoSelecionado}
            onVoltarBrasil={voltarAoMapa}
            onSelecionarCidade={selecionarCidadeGlobal}
            onAtualizar={() => void carregarTudo(true)}
          />

          <main className="main-container">
            <div id="visao-geral" ref={visaoGeralRef} className="scroll-anchor">
              <ResumoNacional
                brasil={brasil}
                estadosPorUf={estadosPorUf}
                onSelecionarUf={selecionarUf}
              />
            </div>

            <div id="mapa" ref={mapaSectionRef} className="scroll-anchor section-stack">
              <MapaBrasil
                geoBrasil={geoBrasil}
                estados={estados}
                estadosPorUf={estadosPorUf}
                previsaoCapitaisPorUf={previsaoCapitaisPorUf}
                erroPrevisaoCapitais={erroPrevisaoCapitais}
                ufSelecionada={ufSelecionada}
                modoCor={modoCor}
                camadaTempo={camadaTempo}
                janelaChuva={janelaChuva}
                carregando={carregandoGeral}
                onMudarModoCor={setModoCor}
                onMudarCamadaTempo={setCamadaTempo}
                onMudarJanelaChuva={setJanelaChuva}
                onTentarPrevisaoCapitais={() => void carregarTudo(true)}
                onSelecionarUf={selecionarUf}
              />

              <div ref={detalheSectionRef} className="scroll-anchor">
                <DetalheEstado
                  ufSelecionada={ufSelecionada}
                  cidadeInicialId={cidadeInicialId}
                  cidadeInicialNome={cidadeInicialNome}
                  estado={estadoDetalhe}
                  previsaoCapital={
                    ufSelecionada
                      ? previsaoCapitaisPorUf.get(ufSelecionada) ?? null
                      : null
                  }
                  geoEstado={geoEstadoAtual}
                  municipiosPayload={municipiosAtual}
                  coletandoMunicipios={coletandoMunicipios}
                  erroMunicipiosTimeout={erroMunicipiosTimeout}
                  modoCor={modoCor}
                  camadaTempo={camadaTempo}
                  janelaChuva={janelaChuva}
                  carregando={carregandoDetalhe}
                  erro={erroDetalhe}
                  onMudarModoCor={setModoCor}
                  onMudarCamadaTempo={setCamadaTempo}
                  onMudarJanelaChuva={setJanelaChuva}
                  onTentarMunicipiosNovamente={tentarMunicipiosNovamente}
                  onVoltarAoMapa={voltarAoMapa}
                />
              </div>
            </div>

            <div id="alertas" ref={alertasSectionRef} className="scroll-anchor">
              <PainelAlertas
                alertas={alertas}
                estadosPorUf={estadosPorUf}
                carregandoInicial={carregandoGeral && estados.length === 0}
                onSelecionarUf={selecionarUf}
              />
            </div>

            <div id="fontes" ref={fontesSectionRef} className="scroll-anchor">
              <SecaoFontes fontes={fontes} carregando={carregandoGeral} />
            </div>
          </main>

          <footer className="footer">
            <p>
              Controle Climático Brasil — Dados meteorológicos reais (NOAA METAR,
              Open-Meteo, MET Norway, CPTEC/INPE) e malhas oficiais (IBGE, Geoportal DF).
            </p>
          </footer>
        </div>
      </div>
    </div>
  );
}
