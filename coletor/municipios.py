"""Coleta sob demanda de municípios (e 37 RAs do DF) com gravação parcial imediata e complemento em 2º plano."""
from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed, wait
from datetime import datetime
from pathlib import Path
from typing import Any

from analise import chave_alfabetica_pt, montar_municipios_uf
from clima import carregar_historico_real, combinar_clima_ponto, salvar_historico_real
from ibge import CAPITAIS_UF, carregar_municipios_uf
from io_atomico import agora_br, gravar_json_atomico
from prov_met_norway import coletar_met_norway
from prov_metar import buscar_metar_proximo, coletar_observacoes_metar
from prov_open_meteo import (
    PRAZO_PEDIDO_SEM_DADOS_SEG,
    PRIORIDADE_COMPLEMENTO,
    PRIORIDADE_PEDIDO,
    TIMEOUT_LOTE_SEG,
    coletar_open_meteo,
    ler_orcamento,
    pontos_frescos_em_cache,
)

TTL_MUNICIPIOS_OM_SEG = 1750.0
# Cada tentativa espera a janela por minuto (e o Retry-After) o quanto for preciso.
MAX_TENTATIVAS_COMPLEMENTO = 5
ESPERAS_COMPLEMENTO_SEG: tuple[float, ...] = (2.0, 5.0, 15.0, 30.0, 60.0)
TIMEOUT_DRENAGEM_SEG = 300.0
MAX_UFS_SIMULTANEAS = 2
# Falha na coleta de uma UF: o servidor recria o marcador em segundos; só se tenta de novo após o recuo.
RECUO_FALHA_BASE_SEG = 10.0
RECUO_FALHA_MAX_SEG = 120.0

_lock_travas_uf = threading.Lock()
_travas_saida_uf: dict[str, threading.RLock] = {}
# (pasta_dados, uf) -> (falhas seguidas, instante monotônico a partir do qual tentar)
_recuo_falhas_uf: dict[tuple[Path, str], tuple[int, float]] = {}


def limpar_recuo_falhas_uf() -> None:
    with _lock_travas_uf:
        _recuo_falhas_uf.clear()


def _ordenar_pontos(
    uf_norm: str,
    itens_mun: list[dict[str, Any]],
    observacoes_metar: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Ordem de coleta: capital, cidades com estação METAR perto, depois as demais.

    Só muda quem vai na 1ª janela do limite; a ordem no arquivo continua a de `itens_mun`.
    """
    capital = chave_alfabetica_pt(str(CAPITAIS_UF.get(uf_norm, {}).get("capital") or ""))

    def grupo(m: dict[str, Any]) -> int:
        nome = chave_alfabetica_pt(str(m.get("nome") or ""))
        if nome == capital or (uf_norm == "DF" and "plano piloto" in nome):
            return 0
        if observacoes_metar and buscar_metar_proximo(float(m["lat"]), float(m["lon"]), observacoes_metar):
            return 1
        return 2

    return [
        {"chave": f"mun:{uf_norm}:{m['id']}", "uf": uf_norm, "lat": m["lat"], "lon": m["lon"]}
        for m in sorted(itens_mun, key=grupo)
    ]


def _trava_saida_uf(uf: str) -> threading.RLock:
    with _lock_travas_uf:
        trava = _travas_saida_uf.get(uf)
        if trava is None:
            trava = threading.RLock()
            _travas_saida_uf[uf] = trava
        return trava


class ColetaInterrompida(Exception):
    """O coletor está encerrando: não gravar um arquivo pela metade nem apagar o pedido."""


def _esperar_ou_parar(segundos: float, parada: threading.Event | None) -> bool:
    if segundos <= 0:
        return not (parada is not None and parada.is_set())
    if parada is not None:
        return not parada.wait(timeout=segundos)
    time.sleep(segundos)
    return True


def _montar_e_gravar_uf(
    uf_norm: str,
    itens_mun: list[dict[str, Any]],
    pontos: list[dict[str, Any]],
    por_om: dict[str, dict[str, Any]],
    por_met: dict[str, dict[str, Any]],
    observacoes_metar: list[dict[str, Any]],
    pasta_dados: Path,
) -> dict[str, Any]:
    pasta_cache = pasta_dados / "cache"
    pasta_mun = pasta_dados / "municipios"
    pasta_mun.mkdir(parents=True, exist_ok=True)
    # Junta o que outra coleta da mesma UF obteve enquanto esta esperava a janela.
    por_om = {**pontos_frescos_em_cache(pontos, pasta_cache, TTL_MUNICIPIOS_OM_SEG), **por_om}

    historico = carregar_historico_real(pasta_cache)
    leituras_mun: dict[str, dict[str, Any]] = {}
    novos_hist: dict[str, dict[str, Any]] = {}
    for p in pontos:
        comb = combinar_clima_ponto(
            p,
            por_om=por_om,
            por_met=por_met,
            observacoes_metar=observacoes_metar,
            historico_real=historico,
        )
        leituras_mun[p["chave"]] = comb
        # Só dado novo volta ao histórico: regravar o antigo podia apagar o de outra coleta.
        if not comb.get("desatualizado") and comb.get("fontes") and p["chave"] in historico:
            novos_hist[p["chave"]] = historico[p["chave"]]
    if novos_hist:
        salvar_historico_real(pasta_cache, novos_hist)

    # `gerado_em` registrado no exato momento da gravação atômica
    instante_gravacao = agora_br()
    pacote = montar_municipios_uf(uf_norm, itens_mun, leituras_mun, gerado_em=instante_gravacao)
    gravar_json_atomico(pasta_mun / f"{uf_norm}.json", pacote)
    return pacote


def completar_estado_parcial(
    uf: str,
    pasta_dados: Path,
    *,
    obter_obs_metar: Callable[[], list[dict[str, Any]] | None] | None = None,
    observacoes_metar: list[dict[str, Any]] | None = None,
    max_tentativas: int = MAX_TENTATIVAS_COMPLEMENTO,
    esperas_seg: tuple[float, ...] = ESPERAS_COMPLEMENTO_SEG,
    timeout_om_seg: float = TIMEOUT_LOTE_SEG,
    parada: threading.Event | None = None,
    consultor_lote_om: Callable[[list[dict[str, Any]], str], dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    """Completa em segundo plano coordenadas faltantes de `{UF}.json` e regrava de forma atômica."""
    uf_norm = uf.strip().upper()
    pasta_cache = pasta_dados / "cache"
    ultimo_pacote: dict[str, Any] | None = None

    for rodada in range(max(0, max_tentativas)):
        espera = esperas_seg[rodada] if rodada < len(esperas_seg) else esperas_seg[-1] * (rodada + 1)
        if not _esperar_ou_parar(espera, parada):
            break

        agora = agora_br()
        itens_mun = carregar_municipios_uf(uf_norm, pasta_dados, agora, somente_cache=False)
        obs_agora = obter_obs_metar() if obter_obs_metar is not None else observacoes_metar
        pontos = _ordenar_pontos(uf_norm, itens_mun, obs_agora)
        if not pontos:
            break

        # Os pontos já obtidos estão frescos em open_meteo_pontos.json: só os faltantes são pedidos
        # e debitados. Sem a trava da UF aqui: a espera pela janela pode durar minutos.
        informe: dict[str, Any] = {}
        por_om, _ = coletar_open_meteo(
            pontos,
            pasta_cache,
            agora,
            prioridade=PRIORIDADE_COMPLEMENTO,
            ttl_seg=TTL_MUNICIPIOS_OM_SEG,
            timeout_seg=timeout_om_seg,
            max_retentativas_seletivas=0,
            parada=parada,
            consultor_lote=consultor_lote_om,
            informe=informe,
        )
        if parada is not None and parada.is_set():
            break

        por_met: dict[str, dict[str, Any]] = {}
        if uf_norm == "DF":
            por_met, _ = coletar_met_norway(pontos, pasta_cache, agora, somente_cache=False)

        obs_atuais = obter_obs_metar() if obter_obs_metar is not None else None
        if obs_atuais is None:
            obs_atuais = observacoes_metar
        if obs_atuais is None:
            obs_atuais, _ = coletar_observacoes_metar(pasta_cache, agora, somente_cache=False)

        with _trava_saida_uf(uf_norm):
            ultimo_pacote = _montar_e_gravar_uf(
                uf_norm, itens_mun, pontos, por_om, por_met, obs_atuais, pasta_dados
            )
        com_om = sum(1 for m in ultimo_pacote["municipios"] if "open-meteo" in m["clima"]["por_fonte"])
        faltantes = len(pontos) - com_om
        orc = ler_orcamento(pasta_cache, agora_br().strftime("%Y-%m-%d"))

        if faltantes == 0:
            print(
                f"[municipios] complemento concluído UF={uf_norm} na tentativa {rodada + 1}/{max_tentativas} "
                f"({com_om}/{len(pontos)} coords, orcamento={orc['usado']}/{orc['teto']})",
                flush=True,
            )
            break

        desistencia = ""
        if informe["sem_orcamento"]:
            desistencia = "; orçamento diário esgotado, desistindo"
        elif rodada + 1 >= max_tentativas:
            desistencia = "; limite de tentativas atingido, desistindo"
        print(
            f"[municipios] complemento parcial UF={uf_norm} tentativa {rodada + 1}/{max_tentativas}: "
            f"ainda faltam {faltantes}/{len(pontos)} coordenadas Open-Meteo "
            f"(orcamento={orc['usado']}/{orc['teto']}){desistencia}",
            file=sys.stderr,
            flush=True,
        )
        if informe["sem_orcamento"]:
            break

    return ultimo_pacote


def coletar_estado_sob_demanda(
    uf: str,
    pasta_dados: Path,
    *,
    observacoes_metar: list[dict[str, Any]] | None = None,
    somente_cache: bool = False,
    silencioso: bool = False,
    timeout_om_seg: float = TIMEOUT_LOTE_SEG,
    parada: threading.Event | None = None,
    consultor_lote_om: Callable[[list[dict[str, Any]], str], dict[str, dict[str, Any]]] | None = None,
    agendar_complemento: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Coleta municípios da UF (ou 37 RAs do DF), grava imediatamente e agenda complemento se parcial."""
    inicio = time.perf_counter()
    uf_norm = uf.strip().upper()
    if uf_norm not in CAPITAIS_UF:
        raise ValueError(f"UF inválida no pedido: {uf}")

    agora = agora_br()
    pasta_cache = pasta_dados / "cache"

    itens_mun = carregar_municipios_uf(uf_norm, pasta_dados, agora, somente_cache=somente_cache)
    obs_ordem = observacoes_metar
    if obs_ordem is None:
        obs_ordem, _ = coletar_observacoes_metar(pasta_cache, agora, somente_cache=True)
    pontos = _ordenar_pontos(uf_norm, itens_mun, obs_ordem)

    # 1ª passada: prioridade máxima, sem retentativa; envia o que cabe agora no limite por minuto,
    # grava o parcial para tirar o frontend do 202 e completa o restante em segundo plano.
    por_om, _ = coletar_open_meteo(
        pontos,
        pasta_cache,
        agora,
        prioridade=PRIORIDADE_PEDIDO,
        prazo_sem_dados_seg=PRAZO_PEDIDO_SEM_DADOS_SEG,
        ttl_seg=TTL_MUNICIPIOS_OM_SEG,
        somente_cache=somente_cache,
        timeout_seg=timeout_om_seg,
        max_retentativas_seletivas=0,
        parada=parada,
        consultor_lote=consultor_lote_om,
    )
    if parada is not None and parada.is_set():
        raise ColetaInterrompida(uf_norm)

    por_met: dict[str, dict[str, Any]] = {}
    if uf_norm == "DF" and pontos:
        por_met, _ = coletar_met_norway(pontos, pasta_cache, agora, somente_cache=somente_cache)

    if observacoes_metar is None:
        observacoes_metar, _ = coletar_observacoes_metar(
            pasta_cache,
            agora,
            somente_cache=somente_cache,
        )

    with _trava_saida_uf(uf_norm):
        pacote = _montar_e_gravar_uf(
            uf_norm,
            itens_mun,
            pontos,
            por_om,
            por_met,
            observacoes_metar,
            pasta_dados,
        )

    faltantes_om = sum(1 for m in pacote["municipios"] if "open-meteo" not in m["clima"]["por_fonte"])
    orc = ler_orcamento(pasta_cache, agora_br().strftime("%Y-%m-%d"))
    obs_cnt = sum(1 for m in pacote["municipios"] if m["clima"].get("observado"))
    duracao = time.perf_counter() - inicio
    msg_log = (
        f"[municipios] UF={uf_norm} ({pacote['tipo']}) | itens={len(pacote['municipios'])} | "
        f"om={len(pontos) - faltantes_om}/{len(pontos)} | observados_metar={obs_cnt} | "
        f"orcamento={orc['usado']}/{orc['teto']} | tempo={duracao:.2f}s"
    )
    if silencioso:
        pacote["_log"] = msg_log
    else:
        print(msg_log, flush=True)

    if faltantes_om > 0 and not somente_cache:
        print(
            f"[municipios] aviso UF={uf_norm}: arquivo gravado parcial "
            f"({len(pontos) - faltantes_om}/{len(pontos)} coords Open-Meteo); completando {faltantes_om} em segundo plano",
            file=sys.stderr,
            flush=True,
        )
        if agendar_complemento is not None:
            agendar_complemento(uf_norm)
        else:
            # Chamada avulsa sem vigia: dispara thread própria de complemento em segundo plano
            threading.Thread(
                target=completar_estado_parcial,
                args=(uf_norm, pasta_dados),
                kwargs={
                    "observacoes_metar": observacoes_metar,
                    "timeout_om_seg": timeout_om_seg,
                    "parada": parada,
                    "consultor_lote_om": consultor_lote_om,
                },
                name=f"complemento-{uf_norm}",
                daemon=True,
            ).start()

    return pacote


def processar_pedidos_pendentes(
    pasta_dados: Path,
    *,
    observacoes_metar: list[dict[str, Any]] | None = None,
    obter_obs_metar: Callable[[], list[dict[str, Any]] | None] | None = None,
    somente_cache: bool = False,
    timeout_om_seg: float = TIMEOUT_LOTE_SEG,
    parada: threading.Event | None = None,
    consultor_lote_om: Callable[[list[dict[str, Any]], str], dict[str, dict[str, Any]]] | None = None,
    agendar_complemento: Callable[[str], None] | None = None,
    relogio_mono: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Verifica `dados/pedidos/*.pedido`, processa até 2 UFs simultâneas e remove os marcadores.

    UF que falhou fica em recuo (10 s, dobrando até 120 s): o marcador recriado espera na pasta.
    """
    pasta_pedidos = pasta_dados / "pedidos"
    pasta_pedidos.mkdir(parents=True, exist_ok=True)

    arquivos = sorted(pasta_pedidos.glob("*.pedido"))
    validos: list[tuple[str, Path]] = []
    for arq in arquivos:
        uf_cand = arq.stem.strip().upper()
        if uf_cand not in CAPITAIS_UF:
            try:
                arq.unlink()
            except OSError:
                pass
            continue
        with _lock_travas_uf:
            recuo = _recuo_falhas_uf.get((pasta_dados.resolve(), uf_cand))
        if recuo is not None and relogio_mono() < recuo[1]:
            continue
        validos.append((uf_cand, arq))

    if not validos:
        return []

    def _atender_um(uf_cand: str, arq: Path) -> tuple[str | None, str | None]:
        obs_uso = obter_obs_metar() if obter_obs_metar is not None else None
        if obs_uso is None:
            obs_uso = observacoes_metar
        interrompido = False
        try:
            pacote = coletar_estado_sob_demanda(
                uf_cand,
                pasta_dados,
                observacoes_metar=obs_uso,
                somente_cache=somente_cache,
                silencioso=True,
                timeout_om_seg=timeout_om_seg,
                parada=parada,
                consultor_lote_om=consultor_lote_om,
                agendar_complemento=agendar_complemento,
            )
            with _lock_travas_uf:
                _recuo_falhas_uf.pop((pasta_dados.resolve(), uf_cand), None)
            log_str = pacote.pop("_log", None)
            return uf_cand, log_str
        except ColetaInterrompida:
            interrompido = True  # o marcador fica: o pedido é atendido na próxima execução
            return None, None
        except Exception as exc:
            chave = (pasta_dados.resolve(), uf_cand)
            with _lock_travas_uf:
                falhas = _recuo_falhas_uf.get(chave, (0, 0.0))[0] + 1
                atraso = min(RECUO_FALHA_MAX_SEG, RECUO_FALHA_BASE_SEG * 2 ** min(falhas - 1, 10))
                _recuo_falhas_uf[chave] = (falhas, relogio_mono() + atraso)
            print(
                f"[municipios] erro ao coletar {uf_cand} (falha {falhas}, nova tentativa em {atraso:.0f} s): {exc}",
                file=sys.stderr,
                flush=True,
            )
            return None, None
        finally:
            try:
                if not interrompido and arq.exists():
                    arq.unlink()
            except OSError:
                pass

    processados: list[str] = []
    if len(validos) == 1:
        uf_ok, log_s = _atender_um(*validos[0])
        if log_s:
            print(log_s, flush=True)
        if uf_ok:
            processados.append(uf_ok)
        return processados

    with ThreadPoolExecutor(max_workers=min(MAX_UFS_SIMULTANEAS, len(validos))) as pool:
        futuros = [pool.submit(_atender_um, uf_c, arq_c) for uf_c, arq_c in validos]
        for fut in as_completed(futuros):
            uf_ok, log_s = fut.result()
            if log_s:
                print(log_s, flush=True)
            if uf_ok:
                processados.append(uf_ok)

    return sorted(processados)


class VigiaPedidosMunicipios:
    """Thread dedicada para atender `dados/pedidos/*.pedido` e completar arquivos parciais sem bloquear."""

    def __init__(
        self,
        pasta_dados: Path,
        *,
        obter_obs_metar: Callable[[], list[dict[str, Any]] | None] | None = None,
        somente_cache: bool = False,
        intervalo_seg: float = 2.0,
        timeout_om_seg: float = TIMEOUT_LOTE_SEG,
        esperas_complemento: tuple[float, ...] = ESPERAS_COMPLEMENTO_SEG,
        parada: threading.Event | None = None,
        consultor_lote_om: Callable[[list[dict[str, Any]], str], dict[str, dict[str, Any]]] | None = None,
    ) -> None:
        self.pasta_dados = pasta_dados
        self.obter_obs_metar = obter_obs_metar
        self.somente_cache = somente_cache
        self.intervalo_seg = intervalo_seg
        self.timeout_om_seg = timeout_om_seg
        self.esperas_complemento = esperas_complemento
        self.parada = parada or threading.Event()
        self.consultor_lote_om = consultor_lote_om

        self._lock = threading.Lock()
        # Impede que a drenagem do --uma-vez atenda o mesmo pedido que a thread de vigia.
        self._lock_varredura = threading.Lock()
        self._ufs_em_complemento: set[str] = set()
        self._futuros_complemento: list[Future[Any]] = []
        self._pool_complemento = ThreadPoolExecutor(
            max_workers=MAX_UFS_SIMULTANEAS,
            thread_name_prefix="complemento-mun",
        )
        self._encerrado = False
        self._thread: threading.Thread | None = None

    def agendar_complemento(self, uf: str) -> None:
        uf_norm = uf.strip().upper()
        with self._lock:
            if self._encerrado or self.parada.is_set() or uf_norm in self._ufs_em_complemento:
                return
            self._ufs_em_complemento.add(uf_norm)
            fut = self._pool_complemento.submit(self._executar_complemento, uf_norm)
            self._futuros_complemento.append(fut)

    def _executar_complemento(self, uf_norm: str) -> None:
        try:
            completar_estado_parcial(
                uf_norm,
                self.pasta_dados,
                obter_obs_metar=self.obter_obs_metar,
                esperas_seg=self.esperas_complemento,
                timeout_om_seg=self.timeout_om_seg,
                parada=self.parada,
                consultor_lote_om=self.consultor_lote_om,
            )
        except Exception as exc:
            print(
                f"[municipios] erro no complemento em segundo plano de {uf_norm}: {exc}",
                file=sys.stderr,
                flush=True,
            )
        finally:
            with self._lock:
                self._ufs_em_complemento.discard(uf_norm)

    def varrer_uma_vez(self) -> list[str]:
        with self._lock_varredura:
            return processar_pedidos_pendentes(
                self.pasta_dados,
                obter_obs_metar=self.obter_obs_metar,
                somente_cache=self.somente_cache,
                timeout_om_seg=self.timeout_om_seg,
                parada=self.parada,
                consultor_lote_om=self.consultor_lote_om,
                agendar_complemento=self.agendar_complemento,
            )

    def _laco(self) -> None:
        while not self.parada.is_set():
            try:
                self.varrer_uma_vez()
            except Exception as exc:
                print(f"[municipios] aviso na thread de pedidos: {exc}", file=sys.stderr, flush=True)
            if self.parada.wait(timeout=self.intervalo_seg):
                break

    def iniciar(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._laco,
            name="vigia-pedidos-municipios",
            daemon=True,
        )
        self._thread.start()

    def aguardar_complementos(self, timeout: float | None = None) -> None:
        inicio = time.monotonic()
        while True:
            with self._lock:
                pendentes = [f for f in self._futuros_complemento if not f.done()]
                self._futuros_complemento = pendentes
            if not pendentes:
                return
            for fut in pendentes:
                # Fatias curtas para o Ctrl+C ser atendido durante a espera.
                while not fut.done() and (timeout is None or time.monotonic() - inicio < timeout):
                    wait([fut], timeout=0.5)
                if timeout is not None and (time.monotonic() - inicio) >= timeout:
                    return

    def drenar_e_encerrar(self, *, timeout_complementos: float = TIMEOUT_DRENAGEM_SEG) -> None:
        """Usado em `--uma-vez`: garante atendimento de pedidos residuais e conclusão dos complementos."""
        try:
            self.varrer_uma_vez()
        except Exception as exc:
            print(f"[municipios] aviso na drenagem final: {exc}", file=sys.stderr, flush=True)
        self.aguardar_complementos(timeout=timeout_complementos)
        self.encerrar()

    def encerrar(self) -> None:
        self.parada.set()
        with self._lock:
            self._encerrado = True
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._pool_complemento.shutdown(wait=True, cancel_futures=True)
