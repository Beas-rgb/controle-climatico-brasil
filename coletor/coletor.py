"""Ponto de entrada do coletor multi-provedor de dados reais (Contrato v3 / v3.2).

Uso:
    python coletor/coletor.py [--uma-vez] [--somente-cache] [--pasta-dados CAMINHO]

Em modo contínuo:
- uma thread dedicada vigia `dados/pedidos/*.pedido` a cada 2 s desde antes do ciclo inicial;
- o laço principal atualiza METAR a cada 10 min, MET Norway a cada 30 min, Open-Meteo a cada 60 min e CPTEC a cada 6 h;
- as camadas animadas (satélite, radar, vento, avisos) têm agenda e threads próprias em `camadas.py`.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PASTA_COLETOR = Path(__file__).resolve().parent
RAIZ_PROJETO = PASTA_COLETOR.parent
PASTA_DADOS = RAIZ_PROJETO / "dados"

if str(PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(PASTA_COLETOR))

from analise import montar_snapshot_v3  # noqa: E402
from camadas import VigiaCamadas  # noqa: E402
from clima import carregar_historico_real, combinar_clima_ponto, salvar_historico_real  # noqa: E402
from ibge import carregar_base_ibge  # noqa: E402
from io_atomico import agora_br, gravar_json_atomico  # noqa: E402
from municipios import VigiaPedidosMunicipios  # noqa: E402
from previsao_coleta import VigiaPrevisao  # noqa: E402
from prov_cptec import coletar_previsoes_cptec  # noqa: E402
from prov_met_norway import coletar_met_norway  # noqa: E402
from prov_metar import coletar_observacoes_metar  # noqa: E402
from prov_open_meteo import PRIORIDADE_BASE, coletar_open_meteo, ler_orcamento  # noqa: E402

INTERVALO_PEDIDOS_SEG = 2.0
INTERVALO_VERIFICACAO_BASE_SEG = 5.0
INTERVALO_METAR_SEG = 600.0        # 10 min
INTERVALO_MET_NORWAY_SEG = 1800.0  # 30 min
INTERVALO_OPEN_METEO_SEG = 3600.0  # 60 min
INTERVALO_CPTEC_SEG = 21600.0      # 6 h
# Quanto o ciclo aguarda a Open-Meteo antes de seguir; se ela estiver na fila do limite, termina à parte.
ESPERA_OM_NO_CICLO_SEG = 10.0


def _configurar_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


class EstadoColetaBase:
    """Mantém o estado em memória de cada provedor entre ciclos parciais do laço contínuo."""

    def __init__(
        self,
        pasta_dados: Path,
        *,
        somente_cache: bool = False,
        parada: threading.Event | None = None,
        previsao: VigiaPrevisao | None = None,
    ) -> None:
        self.previsao = previsao
        self.pasta_dados = pasta_dados
        self.pasta_cache = pasta_dados / "cache"
        self.somente_cache = somente_cache
        self.parada = parada

        self.base_ibge: dict[str, Any] = {}
        self.pontos_base: list[dict[str, Any]] = []
        self.capitais_por_uf: dict[str, str] = {}

        self.por_om: dict[str, dict[str, Any]] = {}
        self.por_met: dict[str, dict[str, Any]] = {}
        self._lock_obs = threading.Lock()
        self.obs_metar: list[dict[str, Any]] = []
        self._metar_carregado = False
        self.previsoes_cptec: dict[str, dict[str, Any] | None] = {}

        self.status_por_id: dict[str, dict[str, Any]] = {}
        self._thread_om: threading.Thread | None = None
        self._om_novo = threading.Event()

        self.ts_metar = 0.0
        self.ts_met = 0.0
        self.ts_om = 0.0
        self.ts_cptec = 0.0

    def obter_obs_metar(self) -> list[dict[str, Any]] | None:
        with self._lock_obs:
            if not self._metar_carregado:
                return None
            return list(self.obs_metar)

    def inicializar_geografia(self, agora: datetime) -> None:
        base, st_ibge, st_gdf = carregar_base_ibge(
            self.pasta_dados,
            agora,
            somente_cache=self.somente_cache,
        )
        self.base_ibge = base
        self.status_por_id["ibge"] = st_ibge
        self.status_por_id["gdf"] = st_gdf

        estados_info = base["estados"]
        mesos_por_uf = base["mesorregioes_por_uf"]
        self.capitais_por_uf = {uf: info["capital"] for uf, info in estados_info.items()}

        pontos: list[dict[str, Any]] = []
        for uf, info in estados_info.items():
            # `guardar_serie`: a resposta da MET desta capital também vira a previsão da semana.
            pontos.append({"chave": f"cap:{uf}", "uf": uf, "lat": info["lat"], "lon": info["lon"],
                           "guardar_serie": True})
            for m in mesos_por_uf[uf]:
                pontos.append({"chave": f"meso:{m['id']}", "uf": uf, "lat": m["lat"], "lon": m["lon"]})
        self.pontos_base = pontos
        if self.previsao is not None:
            self.previsao.definir_capitais([
                {"uf": uf, "nome": info["capital"], "lat": info["lat"], "lon": info["lon"]}
                for uf, info in estados_info.items()
            ])

    def _coletar_om(self, agora: datetime) -> None:
        try:
            por_om, st_om = coletar_open_meteo(
                self.pontos_base,
                self.pasta_cache,
                agora,
                prioridade=PRIORIDADE_BASE,
                ttl_seg=3300.0,
                somente_cache=self.somente_cache,
                parada=self.parada,
            )
        except Exception as exc:
            print(f"[coletor v3.2] erro na coleta-base Open-Meteo: {exc}", file=sys.stderr, flush=True)
            return
        if self.parada is not None and self.parada.is_set():
            return
        self.por_om = por_om
        self.status_por_id["open-meteo"] = st_om
        self._om_novo.set()

    def _atualizar_om(self, agora: datetime, *, vencido: bool, esperar_tudo: bool) -> bool:
        """Roda a coleta-base em thread própria, para a fila do limite não atrasar METAR e snapshot.

        Devolve `True` quando há um resultado novo (deste ciclo ou de um anterior que demorou).
        """
        ocupada = self._thread_om is not None and self._thread_om.is_alive()
        if vencido and not ocupada:
            self.ts_om = time.monotonic()
            self._thread_om = threading.Thread(
                target=self._coletar_om, args=(agora,), name="base-open-meteo", daemon=True
            )
            self._thread_om.start()
            limite = None if esperar_tudo else time.monotonic() + ESPERA_OM_NO_CICLO_SEG
            while self._thread_om.is_alive() and (limite is None or time.monotonic() < limite):
                self._thread_om.join(timeout=0.25)
            if self._thread_om.is_alive():
                self.status_por_id.setdefault("open-meteo", {
                    "id": "open-meteo", "nome": "Open-Meteo Forecast", "tipo": "modelo",
                    "url": "https://open-meteo.com", "ok": False, "atualizado_em": None, "pontos": 0,
                    "erro": "aguardando o limite por minuto ou por hora",
                })
        if self._om_novo.is_set():
            self._om_novo.clear()
            return True
        return False

    def atualizar_provedores_vencidos(
        self, *, forcar_todos: bool = False, esperar_om: bool = False
    ) -> bool:
        agora_mono = time.monotonic()
        agora = agora_br()
        mudou = False

        if not self.base_ibge:
            self.inicializar_geografia(agora)
            mudou = True

        if self.parada is not None and self.parada.is_set():
            return mudou

        if forcar_todos or (agora_mono - self.ts_metar >= INTERVALO_METAR_SEG):
            obs_novas, st_metar = coletar_observacoes_metar(
                self.pasta_cache,
                agora,
                ttl_seg=540.0,
                somente_cache=self.somente_cache,
            )
            with self._lock_obs:
                self.obs_metar = obs_novas
                self._metar_carregado = True
            self.status_por_id["metar"] = st_metar
            self.ts_metar = agora_mono
            mudou = True

        if self.parada is not None and self.parada.is_set():
            return mudou

        vencido_om = forcar_todos or (agora_mono - self.ts_om >= INTERVALO_OPEN_METEO_SEG)
        if self._atualizar_om(agora, vencido=vencido_om, esperar_tudo=esperar_om):
            mudou = True

        if self.parada is not None and self.parada.is_set():
            return mudou

        if forcar_todos or (agora_mono - self.ts_met >= INTERVALO_MET_NORWAY_SEG):
            self.por_met, st_met = coletar_met_norway(
                self.pontos_base,
                self.pasta_cache,
                agora,
                somente_cache=self.somente_cache,
            )
            self.status_por_id["met-norway"] = st_met
            self.ts_met = agora_mono
            mudou = True
            if self.previsao is not None:
                self.previsao.solicitar_capitais()

        if self.parada is not None and self.parada.is_set():
            return mudou

        if forcar_todos or (agora_mono - self.ts_cptec >= INTERVALO_CPTEC_SEG):
            self.previsoes_cptec, st_cptec = coletar_previsoes_cptec(
                self.capitais_por_uf,
                self.pasta_cache,
                agora,
                ttl_seg=21000.0,
                somente_cache=self.somente_cache,
            )
            self.status_por_id["cptec"] = st_cptec
            self.ts_cptec = agora_mono
            mudou = True

        return mudou

    def gravar_snapshot(self) -> dict[str, Any]:
        inicio = time.perf_counter()
        historico = carregar_historico_real(self.pasta_cache)
        obs_atuais = self.obter_obs_metar() or []
        por_om = self.por_om  # a thread da base pode trocar a referência durante a montagem

        leituras: dict[str, dict[str, Any]] = {}
        novos_hist: dict[str, dict[str, Any]] = {}
        observados = 0
        for p in self.pontos_base:
            clima_p = combinar_clima_ponto(
                p,
                por_om=por_om,
                por_met=self.por_met,
                observacoes_metar=obs_atuais,
                historico_real=historico,
            )
            if clima_p.get("observado"):
                observados += 1
            leituras[p["chave"]] = clima_p
            if not clima_p.get("desatualizado") and clima_p.get("fontes") and p["chave"] in historico:
                novos_hist[p["chave"]] = historico[p["chave"]]

        if novos_hist:
            salvar_historico_real(self.pasta_cache, novos_hist)

        ordem_fontes = ("metar", "open-meteo", "met-norway", "cptec", "ibge", "gdf")
        lista_fontes = [self.status_por_id[fid] for fid in ordem_fontes if fid in self.status_por_id]

        # `gerado_em` no exato momento da gravação atômica
        instante_gravacao = agora_br()
        snapshot = montar_snapshot_v3(
            self.base_ibge,
            leituras,
            self.previsoes_cptec,
            lista_fontes,
            gerado_em=instante_gravacao,
        )
        gravar_json_atomico(self.pasta_dados / "snapshot.json", snapshot, indent=2)

        orc = ler_orcamento(self.pasta_cache, instante_gravacao.strftime("%Y-%m-%d"))
        resumo_fontes = ", ".join(
            f"{f['id']}:{'ok' if f['ok'] else 'falha'}({f['pontos']})"
            for f in lista_fontes
        )
        dur = time.perf_counter() - inicio
        print(
            f"[coletor v3.2] {snapshot['gerado_em']} | pontos_base={len(self.pontos_base)} | "
            f"observados_metar={observados} | alertas={len(snapshot['alertas'])} | "
            f"orcamento_om={orc['usado']}/{orc['teto']} | gravacao={dur:.2f}s\n"
            f"  fontes: {resumo_fontes}",
            flush=True,
        )
        return snapshot


def _ler_argumentos(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Coletor multi-provedor de dados reais — Controle Climático Brasil v3.2")
    parser.add_argument(
        "--uma-vez",
        action="store_true",
        help="Executa a coleta completa uma vez, processa pedidos pendentes e sai com código 0.",
    )
    parser.add_argument(
        "--somente-cache",
        "--offline",
        dest="somente_cache",
        action="store_true",
        help="Não acessa a rede; reaproveita apenas respostas reais já presentes em dados/cache/.",
    )
    parser.add_argument(
        "--pasta-dados",
        type=Path,
        default=PASTA_DADOS,
        help="Diretório de dados a ler/gravar (padrão: dados/ na raiz do projeto).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    _configurar_utf8()
    args = _ler_argumentos(argv)
    pasta_dados = args.pasta_dados.resolve()
    pasta_dados.mkdir(parents=True, exist_ok=True)
    (pasta_dados / "pedidos").mkdir(parents=True, exist_ok=True)
    (pasta_dados / "municipios").mkdir(parents=True, exist_ok=True)

    parada = threading.Event()
    previsao = VigiaPrevisao(pasta_dados, somente_cache=args.somente_cache, parada=parada)
    estado = EstadoColetaBase(pasta_dados, somente_cache=args.somente_cache, parada=parada, previsao=previsao)
    camadas = VigiaCamadas(pasta_dados, somente_cache=args.somente_cache, parada=parada)
    vigia = VigiaPedidosMunicipios(
        pasta_dados,
        obter_obs_metar=estado.obter_obs_metar,
        somente_cache=args.somente_cache,
        intervalo_seg=INTERVALO_PEDIDOS_SEG,
        parada=parada,
    )

    try:
        inicio_total = time.perf_counter()
        # Thread de pedidos inicia ANTES do ciclo inicial dos provedores-base
        vigia.iniciar()
        previsao.iniciar()
        if not args.uma_vez:
            camadas.iniciar()

        estado.atualizar_provedores_vencidos(forcar_todos=True, esperar_om=args.uma_vez)
        estado.gravar_snapshot()

        if args.uma_vez:
            previsao.uma_volta()  # antes da drenagem, que sinaliza o encerramento
            camadas.uma_volta()
            vigia.drenar_e_encerrar()
            print(f"[coletor v3.2] ciclo inicial concluído em {time.perf_counter() - inicio_total:.2f}s", flush=True)
            return 0

        print(f"[coletor v3.2] ciclo inicial concluído em {time.perf_counter() - inicio_total:.2f}s", flush=True)

        while not parada.wait(timeout=INTERVALO_VERIFICACAO_BASE_SEG):
            try:
                if estado.atualizar_provedores_vencidos(forcar_todos=False):
                    estado.gravar_snapshot()
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                print(f"[coletor v3.2] erro no laço contínuo: {exc}", file=sys.stderr, flush=True)
        return 0
    except KeyboardInterrupt:
        parada.set()  # libera quem espera a janela antes de o interpretador juntar as threads
        print("\n[coletor v3.2] Encerrando limpo...", flush=True)
        return 0
    finally:
        vigia.encerrar()
        previsao.encerrar()
        camadas.encerrar()


if __name__ == "__main__":
    raise SystemExit(main())
