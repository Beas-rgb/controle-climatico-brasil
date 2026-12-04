import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { obterTemaEscuroAtual, observarTemaEscuro } from "./tema";
import {
  obterAvisosCamada,
  obterGradeVento,
  obterIndiceCamadas,
  urlCoberturaRadar,
  urlQuadroCamada,
} from "./api";
import {
  escolherIndiceQuadroInicial,
  filtrarAvisosAtivos,
  reconciliarQuadroPorHorario,
  type LeituraPontoGradeVento,
} from "./camadasUtil";
import type { EstadoCarregamentoAvisos } from "./components/PainelCamadasTempo";
import type {
  AvisoCamada,
  CamadaAnimadaAtiva,
  GradeVento,
  IndiceCamadas,
  ModoCor,
} from "./tipos";

/**
 * Estado e carregamento das camadas animadas do modo "Tempo" (satélite, radar,
 * vento/nuvens GFS e avisos): índice, quadro atual, reprodução, grades, avisos e
 * preferências do sistema (movimento reduzido, tema escuro). Extraído do
 * MapaBrasil sem mudar o comportamento; `containerRef` é o palco do mapa
 * (a reprodução pausa quando ele sai da tela).
 */
export function useCamadasTempo(
  modoCor: ModoCor,
  containerRef: RefObject<HTMLDivElement | null>
) {
  const [leituraGradeHover, setLeituraGradeHover] =
    useState<LeituraPontoGradeVento | null>(null);

  // Estado v3.4 (camadas animadas — desligado por padrão)
  const [indiceCamadas, setIndiceCamadas] = useState<IndiceCamadas | null>(null);
  const indiceAnteriorRef = useRef<IndiceCamadas | null>(null);
  const [carregandoIndice, setCarregandoIndice] = useState(false);
  const [erroRebuscaIndice, setErroRebuscaIndice] = useState<string | null>(null);
  const [camadaAnimada, setCamadaAnimada] =
    useState<CamadaAnimadaAtiva>("nenhuma");
  const [indiceQuadro, setIndiceQuadro] = useState(0);
  const horarioSelecionadoRef = useRef<string | null>(null);
  const [tocando, setTocando] = useState(false);
  const [gradeVento, setGradeVento] = useState<GradeVento | null>(null);
  const [carregandoGrade, setCarregandoGrade] = useState(false);
  const [erroGrade, setErroGrade] = useState<string | null>(null);
  const cacheGradesRef = useRef<Map<string, GradeVento>>(new Map());
  const emVooGradesRef = useRef<Map<string, Promise<GradeVento | null>>>(new Map());
  const [imagemExibidaUrl, setImagemExibidaUrl] = useState<string | null>(null);
  const [horarioImagemExibida, setHorarioImagemExibida] = useState<string | null>(null);
  const [erroImagem, setErroImagem] = useState<string | null>(null);
  const [coberturaRadarOk, setCoberturaRadarOk] = useState(false);
  const [avisosBrutos, setAvisosBrutos] = useState<AvisoCamada[]>([]);
  const [avisosVigentes, setAvisosVigentes] = useState<AvisoCamada[]>([]);
  const [estadoAvisos, setEstadoAvisos] =
    useState<EstadoCarregamentoAvisos>("ocioso");
  const [avisosAtualizadoEm, setAvisosAtualizadoEm] = useState<string | null>(null);
  const [erroRebuscaAvisos, setErroRebuscaAvisos] = useState<string | null>(null);
  const avisosJaConfirmadosRef = useRef(false);
  const [tentativaAvisosSeq, setTentativaAvisosSeq] = useState(0);
  const [rebuscaAvisosSilenciosaSeq, setRebuscaAvisosSilenciosaSeq] = useState(0);
  const [avisoSelecionadoId, setAvisoSelecionadoId] = useState<string | null>(null);
  const [tickRelogio, setTickRelogio] = useState(0);
  const [reduzirMovimento, setReduzirMovimento] = useState<boolean>(() =>
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false
  );
  const [temaEscuro, setTemaEscuro] = useState<boolean>(() => obterTemaEscuroAtual());

  const camadaAnimadaRef = useRef<CamadaAnimadaAtiva>(camadaAnimada);
  camadaAnimadaRef.current = camadaAnimada;

  // Observa prefers-reduced-motion e o tema escolhido dinamicamente (sem reiniciar a animação)
  useEffect(() => {
    const pararTema = observarTemaEscuro(setTemaEscuro);
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return pararTema;
    }
    const mqMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onMotionChange = () => {
      setReduzirMovimento(mqMotion.matches);
      if (mqMotion.matches) setTocando(false);
    };
    mqMotion.addEventListener("change", onMotionChange);

    return () => {
      pararTema();
      mqMotion.removeEventListener("change", onMotionChange);
    };
  }, []);

  // Consulta /api/camadas ao entrar no modo Tempo e reatualiza a cada 5 min com aba visível
  useEffect(() => {
    if (modoCor !== "tempo") {
      setCarregandoIndice(false);
      setCamadaAnimada("nenhuma");
      setTocando(false);
      setLeituraGradeHover(null);
      return;
    }

    let cancelado = false;
    let controller = new AbortController();

    const buscarIndice = (silencioso: boolean) => {
      controller.abort();
      controller = new AbortController();
      if (!silencioso) {
        setCarregandoIndice(true);
      }
      void obterIndiceCamadas(controller.signal).then((resp) => {
        if (cancelado) return;
        setCarregandoIndice(false);
        if (!resp) {
          // Mantém o último índice válido em falha de reatualização; só zera se nunca houve um
          if (indiceAnteriorRef.current) {
            setErroRebuscaIndice(
              "Não foi possível atualizar a lista de camadas — exibindo última consulta."
            );
          } else {
            setIndiceCamadas(null);
            setErroRebuscaIndice(null);
          }
          return;
        }
        indiceAnteriorRef.current = resp;
        setIndiceCamadas(resp);
        setErroRebuscaIndice(null);

        // Reconcilia o quadro selecionado pelo horário se a lista atualizou/encolheu
        const ativa = camadaAnimadaRef.current;
        if (ativa === "satelite" || ativa === "radar" || ativa === "vento" || ativa === "nuvens_gfs") {
          const novosQuadros =
            ativa === "satelite"
              ? resp.camadas.satelite?.quadros ?? []
              : ativa === "radar"
                ? resp.camadas.radar?.quadros ?? []
                : resp.camadas.vento?.quadros ?? [];
          const tipo = ativa === "vento" || ativa === "nuvens_gfs" ? "previsao" : "observado";
          const rec = reconciliarQuadroPorHorario(
            novosQuadros,
            horarioSelecionadoRef.current,
            tipo
          );
          setIndiceQuadro(rec.indice);
          horarioSelecionadoRef.current = rec.horario;
        } else if (ativa === "avisos" && silencioso) {
          // Rebusca avisos junto com o índice (aba visível)
          setRebuscaAvisosSilenciosaSeq((n) => n + 1);
        }
      });
    };

    buscarIndice(false);

    const INTERVALO_INDICE_MS = 5 * 60 * 1000;
    const intervalId = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        buscarIndice(true);
      }
    }, INTERVALO_INDICE_MS);

    // Reavalia idade das camadas no cliente a cada 60 s (impede "ok" eterno se o índice parar)
    const tickId = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        setTickRelogio((t) => t + 1);
      }
    }, 60_000);

    return () => {
      cancelado = true;
      window.clearInterval(intervalId);
      window.clearInterval(tickId);
      controller.abort();
      setCarregandoIndice(false);
    };
  }, [modoCor]);

  const quadrosAtivos = useMemo(() => {
    if (!indiceCamadas) return [];
    if (camadaAnimada === "satelite") return indiceCamadas.camadas.satelite?.quadros ?? [];
    if (camadaAnimada === "radar") return indiceCamadas.camadas.radar?.quadros ?? [];
    if (camadaAnimada === "vento" || camadaAnimada === "nuvens_gfs") {
      return indiceCamadas.camadas.vento?.quadros ?? [];
    }
    return [];
  }, [indiceCamadas, camadaAnimada]);

  const idxQuadroSeguro =
    quadrosAtivos.length > 0
      ? Math.max(0, Math.min(quadrosAtivos.length - 1, indiceQuadro))
      : 0;
  const quadroAtual = quadrosAtivos.length > 0 ? quadrosAtivos[idxQuadroSeguro] : null;
  horarioSelecionadoRef.current = quadroAtual?.horario ?? null;

  const handleMudarCamadaAnimada = useCallback(
    (nova: CamadaAnimadaAtiva) => {
      setCamadaAnimada(nova);
      setTocando(false);
      setAvisoSelecionadoId(null);
      setLeituraGradeHover(null);
      setErroImagem(null);
      setErroGrade(null);
      if (!indiceCamadas) {
        setIndiceQuadro(0);
        horarioSelecionadoRef.current = null;
        return;
      }
      if (nova === "satelite") {
        const q = indiceCamadas.camadas.satelite?.quadros ?? [];
        const idx = Math.max(0, escolherIndiceQuadroInicial(q, "observado"));
        setIndiceQuadro(idx);
        horarioSelecionadoRef.current = q[idx]?.horario ?? null;
      } else if (nova === "radar") {
        const q = indiceCamadas.camadas.radar?.quadros ?? [];
        const idx = Math.max(0, escolherIndiceQuadroInicial(q, "observado"));
        setIndiceQuadro(idx);
        horarioSelecionadoRef.current = q[idx]?.horario ?? null;
      } else if (nova === "vento" || nova === "nuvens_gfs") {
        const q = indiceCamadas.camadas.vento?.quadros ?? [];
        const idx = Math.max(0, escolherIndiceQuadroInicial(q, "previsao"));
        setIndiceQuadro(idx);
        horarioSelecionadoRef.current = q[idx]?.horario ?? null;
      } else {
        setIndiceQuadro(0);
        horarioSelecionadoRef.current = null;
      }
    },
    [indiceCamadas]
  );

  const imagemUrl = useMemo(() => {
    if (camadaAnimada !== "satelite" && camadaAnimada !== "radar") return null;
    return quadroAtual ? urlQuadroCamada(camadaAnimada, quadroAtual.arquivo) : null;
  }, [camadaAnimada, quadroAtual]);

  const coberturaRadarUrl = useMemo(() => {
    if (camadaAnimada !== "radar") return null;
    return urlCoberturaRadar(indiceCamadas?.camadas.radar?.cobertura ?? null);
  }, [camadaAnimada, indiceCamadas]);

  // Verifica se cobertura.png carrega de fato antes de aplicar máscara hachurada
  useEffect(() => {
    if (camadaAnimada !== "radar" || !coberturaRadarUrl) {
      setCoberturaRadarOk(false);
      return;
    }
    let cancelado = false;
    const img = new Image();
    img.onload = () => {
      if (!cancelado) setCoberturaRadarOk(true);
    };
    img.onerror = () => {
      if (!cancelado) setCoberturaRadarOk(false);
    };
    img.src = coberturaRadarUrl;
    return () => {
      cancelado = true;
      img.onload = null;
      img.onerror = null;
    };
  }, [camadaAnimada, coberturaRadarUrl]);

  // Double buffer para imagens de satélite/radar: mantém a imagem anterior visível
  // até a nova imagem estar completamente decodificada (zero quadro em branco por pixel).
  useEffect(() => {
    if (camadaAnimada !== "satelite" && camadaAnimada !== "radar") {
      setImagemExibidaUrl(null);
      setHorarioImagemExibida(null);
      setErroImagem(null);
      return;
    }
    if (!imagemUrl) {
      return;
    }
    if (imagemExibidaUrl === imagemUrl) {
      setHorarioImagemExibida(quadroAtual?.horario ?? null);
      setErroImagem(null);
      return;
    }
    let cancelado = false;
    const img = new Image();
    const horarioAlvo = quadroAtual?.horario ?? null;
    const confirmar = () => {
      if (cancelado) return;
      setImagemExibidaUrl(imagemUrl);
      setHorarioImagemExibida(horarioAlvo);
      setErroImagem(null);
    };
    img.onload = () => {
      if (typeof img.decode === "function") {
        img.decode().then(confirmar, confirmar);
      } else {
        confirmar();
      }
    };
    img.onerror = () => {
      if (!cancelado) {
        setErroImagem("Não foi possível carregar a imagem deste quadro.");
      }
    };
    img.src = imagemUrl;
    return () => {
      cancelado = true;
      img.onload = null;
      img.onerror = null;
    };
  }, [camadaAnimada, imagemUrl, imagemExibidaUrl, quadroAtual?.horario]);

  // Avanço automático: só agenda o próximo quadro DEPOIS que o quadro atual está exibido/pronto,
  // com pausa curta extra no último quadro antes de voltar ao início.
  const quadroAtualPronto =
    camadaAnimada === "vento" || camadaAnimada === "nuvens_gfs"
      ? !carregandoGrade
      : camadaAnimada === "satelite" || camadaAnimada === "radar"
        ? !imagemUrl || imagemExibidaUrl === imagemUrl || erroImagem !== null
        : false;

  useEffect(() => {
    if (!tocando || reduzirMovimento || quadrosAtivos.length <= 1 || !quadroAtualPronto) {
      return;
    }
    if (camadaAnimada === "nenhuma" || camadaAnimada === "avisos") return;

    let mapaVisivel = true;
    let pendenteAvanco = false;

    const avancarQuadro = () => {
      pendenteAvanco = false;
      setIndiceQuadro((atual) => {
        const prox = (atual + 1) % quadrosAtivos.length;
        horarioSelecionadoRef.current = quadrosAtivos[prox]?.horario ?? null;
        return prox;
      });
    };

    const tentarRetomar = () => {
      if (pendenteAvanco && document.visibilityState === "visible" && mapaVisivel) {
        avancarQuadro();
      }
    };

    const observer =
      typeof IntersectionObserver !== "undefined" && containerRef.current
        ? new IntersectionObserver(
            (entries) => {
              mapaVisivel = entries[0]?.isIntersecting ?? true;
              tentarRetomar();
            },
            { threshold: 0.05 }
          )
        : null;

    if (observer && containerRef.current) {
      observer.observe(containerRef.current);
    }

    document.addEventListener("visibilitychange", tentarRetomar);

    const ehUltimoQuadro = idxQuadroSeguro === quadrosAtivos.length - 1;
    const baseMs =
      camadaAnimada === "vento" || camadaAnimada === "nuvens_gfs" ? 1800 : 900;
    const atrasoMs = ehUltimoQuadro ? baseMs + 700 : baseMs;

    const timer = window.setTimeout(() => {
      if (document.visibilityState !== "visible" || !mapaVisivel) {
        pendenteAvanco = true;
        return;
      }
      avancarQuadro();
    }, atrasoMs);

    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", tentarRetomar);
      observer?.disconnect();
    };
  }, [tocando, reduzirMovimento, quadrosAtivos, camadaAnimada, quadroAtualPronto, idxQuadroSeguro]);

  // Pré-carrega APENAS o próximo quadro de satélite/radar (sem cancelar com img.src = "")
  useEffect(() => {
    if (
      (camadaAnimada !== "satelite" && camadaAnimada !== "radar") ||
      quadrosAtivos.length <= 1
    ) {
      return;
    }
    const proximo = quadrosAtivos[(idxQuadroSeguro + 1) % quadrosAtivos.length];
    const urlProx = proximo ? urlQuadroCamada(camadaAnimada, proximo.arquivo) : null;
    if (!urlProx || urlProx === imagemExibidaUrl) return;
    const img = new Image();
    img.src = urlProx;
  }, [camadaAnimada, idxQuadroSeguro, quadrosAtivos, imagemExibidaUrl]);

  const versaoRodadaVento =
    indiceCamadas?.camadas.vento?.atualizado_em ??
    indiceCamadas?.camadas.vento?.rodada ??
    "";

  // Helper de busca com cache em memória (chave = arquivo + atualizado_em/rodada) e dedup em voo.
  // Falhas (null) nunca entram no cache.
  const buscarGradeComCache = useCallback(
    (arquivo: string, versao: string): Promise<GradeVento | null> => {
      const chave = `${arquivo}::${versao}`;
      const emCache = cacheGradesRef.current.get(chave);
      if (emCache) return Promise.resolve(emCache);

      const emVoo = emVooGradesRef.current.get(chave);
      if (emVoo) return emVoo;

      const promessa = obterGradeVento(arquivo).then((g) => {
        emVooGradesRef.current.delete(chave);
        if (g) {
          cacheGradesRef.current.set(chave, g);
        }
        return g;
      });
      emVooGradesRef.current.set(chave, promessa);
      return promessa;
    },
    []
  );

  // Limita o cache de grades à lista atual e descarta ao mudar de índice/rodada ou sair da camada
  useEffect(() => {
    if (camadaAnimada !== "vento" && camadaAnimada !== "nuvens_gfs") {
      cacheGradesRef.current.clear();
      emVooGradesRef.current.clear();
      return;
    }
    const chavesValidas = new Set(
      quadrosAtivos.map((q) => `${q.arquivo}::${versaoRodadaVento}`)
    );
    for (const chave of Array.from(cacheGradesRef.current.keys())) {
      if (!chavesValidas.has(chave)) {
        cacheGradesRef.current.delete(chave);
      }
    }
  }, [camadaAnimada, quadrosAtivos, versaoRodadaVento]);

  // Carrega grade GFS sob demanda (reutilizando cache/promessa em voo e mantendo grade anterior visível até a nova chegar)
  useEffect(() => {
    if (camadaAnimada !== "vento" && camadaAnimada !== "nuvens_gfs") {
      setGradeVento(null);
      setCarregandoGrade(false);
      setErroGrade(null);
      return;
    }
    if (!quadroAtual) {
      setGradeVento(null);
      setCarregandoGrade(false);
      setErroGrade("Nenhum quadro de previsão disponível.");
      return;
    }

    const chave = `${quadroAtual.arquivo}::${versaoRodadaVento}`;
    const emCache = cacheGradesRef.current.get(chave);
    if (emCache) {
      setGradeVento(emCache);
      setCarregandoGrade(false);
      setErroGrade(null);
      return;
    }

    let cancelado = false;
    setCarregandoGrade(true);
    setErroGrade(null);

    void buscarGradeComCache(quadroAtual.arquivo, versaoRodadaVento).then((g) => {
      if (cancelado) return;
      setCarregandoGrade(false);
      if (g) {
        setGradeVento(g);
        setErroGrade(null);
      } else {
        setErroGrade("Não foi possível carregar a grade de previsão deste horário.");
        // Falha no meio da animação: pausa, senão o próximo quadro apagaria o erro em segundos.
        setTocando(false);
      }
    });
    return () => {
      cancelado = true;
    };
  }, [camadaAnimada, quadroAtual, versaoRodadaVento, buscarGradeComCache]);

  // Pré-busca APENAS a próxima grade GFS (sem pedido duplicado, respeitando o cache da lista atual)
  useEffect(() => {
    if (
      (camadaAnimada !== "vento" && camadaAnimada !== "nuvens_gfs") ||
      quadrosAtivos.length <= 1 ||
      carregandoGrade
    ) {
      return;
    }
    const proximo = quadrosAtivos[(idxQuadroSeguro + 1) % quadrosAtivos.length];
    if (!proximo) return;
    void buscarGradeComCache(proximo.arquivo, versaoRodadaVento);
  }, [
    camadaAnimada,
    idxQuadroSeguro,
    quadrosAtivos,
    carregandoGrade,
    versaoRodadaVento,
    buscarGradeComCache,
  ]);

  // Carrega avisos oficiais (separa carregando / erro / lista vazia confirmada; mantém lista anterior em falha de rebusca)
  useEffect(() => {
    if (camadaAnimada !== "avisos") {
      setAvisosBrutos([]);
      setAvisosVigentes([]);
      setEstadoAvisos("ocioso");
      setErroRebuscaAvisos(null);
      setAvisosAtualizadoEm(null);
      avisosJaConfirmadosRef.current = false;
      return;
    }
    let cancelado = false;
    const controller = new AbortController();
    if (!avisosJaConfirmadosRef.current) {
      setEstadoAvisos("carregando");
    }

    void obterAvisosCamada(controller.signal).then((resp) => {
      if (cancelado) return;
      if (!resp) {
        if (avisosJaConfirmadosRef.current) {
          setErroRebuscaAvisos(
            "Não foi possível atualizar os avisos — exibindo lista anterior desatualizada."
          );
        } else {
          setEstadoAvisos("erro");
        }
        return;
      }
      avisosJaConfirmadosRef.current = true;
      setAvisosBrutos(resp.itens);
      setAvisosVigentes(filtrarAvisosAtivos(resp.itens));
      setAvisosAtualizadoEm(resp.gerado_em ?? new Date().toISOString());
      setErroRebuscaAvisos(null);
      setEstadoAvisos("pronto");
    });

    return () => {
      cancelado = true;
      controller.abort();
    };
  }, [camadaAnimada, tentativaAvisosSeq, rebuscaAvisosSilenciosaSeq]);

  // Reavalia avisos vencidos a cada 60 s enquanto a camada de avisos está aberta
  useEffect(() => {
    if (camadaAnimada !== "avisos" || avisosBrutos.length === 0) return;
    const id = window.setInterval(() => {
      setAvisosVigentes(filtrarAvisosAtivos(avisosBrutos));
    }, 60_000);
    return () => window.clearInterval(id);
  }, [camadaAnimada, avisosBrutos]);

  return {
    avisoSelecionadoId,
    avisosVigentes,
    avisosAtualizadoEm,
    camadaAnimada,
    carregandoGrade,
    carregandoIndice,
    coberturaRadarOk,
    coberturaRadarUrl,
    erroGrade,
    erroImagem,
    erroRebuscaAvisos,
    erroRebuscaIndice,
    estadoAvisos,
    gradeVento,
    handleMudarCamadaAnimada,
    horarioImagemExibida,
    horarioSelecionadoRef,
    idxQuadroSeguro,
    imagemExibidaUrl,
    imagemUrl,
    indiceCamadas,
    indiceQuadro,
    quadrosAtivos,
    reduzirMovimento,
    setAvisoSelecionadoId,
    setErroImagem,
    setIndiceQuadro,
    setTentativaAvisosSeq,
    setTocando,
    temaEscuro,
    tocando,
    leituraGradeHover,
    setLeituraGradeHover,
    tickRelogio,
  };
}
