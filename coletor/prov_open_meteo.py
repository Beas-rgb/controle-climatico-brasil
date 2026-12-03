"""Provedor Open-Meteo com limitador global 60 s, prioridade, Retry-After global e reserva diária (v3.2)."""
from __future__ import annotations

import bisect
import math
import sys
import threading
import time
import urllib.error
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from io_atomico import agora_br, buscar_json_http, extrair_retry_after_seg, gravar_json_atomico, ler_json

ID_PROVEDOR = "open-meteo"
NOME_PROVEDOR = "Open-Meteo Forecast"
URL_BASE = "https://open-meteo.com"
URL_FORECAST = "https://api.open-meteo.com/v1/forecast"

TETO_ORCAMENTO_DIARIO = 9000
LIMITE_PUBLICADO_POR_MINUTO = 600.0
# Folga sob os 600/min publicados: 550 chamadas equivalentes/60s (= 500 coordenadas/min a peso 1,1)
TETO_PESO_POR_MINUTO = 550.0
JANELA_MINUTO_SEG = 60.0
# Publicado: 5 000/h. Mesma folga proporcional do limite por minuto (cerca de 10%).
TETO_PESO_POR_HORA = 4500.0
JANELA_HORA_SEG = 3600.0
RETRY_AFTER_PADRAO_429_SEG = 60.0
RETRY_AFTER_MAXIMO_SEG = 3600.0   # limite horário/diário: espera-se o que o servidor pedir, até 1 h
# Quanto a 1ª passada de um pedido do usuário aguarda a primeira resposta antes de gravar sem Open-Meteo.
PRAZO_PEDIDO_SEM_DADOS_SEG = 75.0

PONTOS_BASE_PADRAO = 164          # 27 capitais + 137 mesorregiões
INTERVALO_BASE_OM_SEG = 3600.0    # coleta-base a cada 60 min

PRIORIDADE_PEDIDO = 0             # 1ª passada de pedido direto do usuário (.pedido)
PRIORIDADE_COMPLEMENTO = 1        # complemento em 2º plano de pedido do usuário
PRIORIDADE_BASE = 2               # atualização periódica da coleta-base

TAMANHO_LOTE = 50
MAX_PARALELO = 2
TIMEOUT_LOTE_SEG = 8.0
ESPERAS_RETENTATIVA_SEG: tuple[float, ...] = (1.5, 3.5)

VARIAVEIS_CURRENT: tuple[str, ...] = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "cloud_cover",
    "cloud_cover_low",
    "cloud_cover_mid",
    "cloud_cover_high",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
)
VARIAVEIS_DAILY: tuple[str, ...] = ("precipitation_sum",)
DIAS_PREVISAO = 1
TOTAL_VARIAVEIS = len(VARIAVEIS_CURRENT) + len(VARIAVEIS_DAILY)

_CHAVES_V32_OM = (
    "agora_mm",
    "janela_min",
    "rajada_kmh",
    "direcao_graus",
    "nuvens_cobertura_pct",
    "nuvens_baixas_pct",
    "nuvens_medias_pct",
    "nuvens_altas_pct",
)

_lock_orcamento = threading.RLock()
_lock_cache_om = threading.Lock()


def peso_por_coordenada_om(
    num_variaveis: int = TOTAL_VARIAVEIS,
    dias: int = DIAS_PREVISAO,
) -> float:
    """Peso oficial da Open-Meteo por coordenada: max(1, dias/14) * max(1, variaveis/10)."""
    return max(1.0, dias / 14.0) * max(1.0, num_variaveis / 10.0)


def calcular_custo_orcamento(
    num_coordenadas: int,
    *,
    num_variaveis: int = TOTAL_VARIAVEIS,
    dias: int = DIAS_PREVISAO,
) -> int:
    """Converte o nº de coordenadas no peso inteiro debitado contra o teto diário."""
    if num_coordenadas <= 0:
        return 0
    return int(math.ceil(num_coordenadas * peso_por_coordenada_om(num_variaveis, dias) - 1e-9))


def calcular_reserva_base_diaria(
    agora: datetime,
    *,
    pontos_base: int = PONTOS_BASE_PADRAO,
    intervalo_base_seg: float = INTERVALO_BASE_OM_SEG,
) -> int:
    """Calcula a reserva protegida no orçamento diário para os ciclos da coleta-base até 24:00."""
    prox_meia_noite = agora.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    seg_restantes = max(0.0, (prox_meia_noite - agora).total_seconds())
    ciclos_restantes = max(1, int(math.ceil(seg_restantes / intervalo_base_seg)))
    return ciclos_restantes * calcular_custo_orcamento(pontos_base)


class LimitadorOpenMeteo:
    """Porteiro único das chamadas à Open-Meteo.

    Uma chamada só sai quando, ao mesmo tempo: não há bloqueio `Retry-After`, há vaga entre as
    `max_em_voo` conexões e o peso cabe na janela deslizante. A fila é por prioridade e há um só
    ponto de espera, então quem tem menor prioridade nunca segura vaga enquanto espera a janela.

    A janela conta a partir do FIM de cada chamada, e chamada em andamento não expira. O envio de
    verdade acontece entre `adquirir` e `concluir`, em um instante que o porteiro não conhece (o
    débito em disco ou o agendador podem atrasá-lo). Como uma chamada só deixa de contar 60 s depois
    de terminar, e outra só sai depois de reservar, dois envios que não couberam juntos ficam sempre
    a 60 s ou mais um do outro, qualquer que seja o atraso.
    Usa relógio monotônico: acertar o relógio do sistema não abre nem fecha a janela.
    """

    def __init__(
        self,
        *,
        teto_peso_minuto: float = TETO_PESO_POR_MINUTO,
        janela_seg: float = JANELA_MINUTO_SEG,
        teto_peso_hora: float = TETO_PESO_POR_HORA,
        janela_hora_seg: float = JANELA_HORA_SEG,
        max_em_voo: int = MAX_PARALELO,
        relogio_mono: Callable[[], float] = time.monotonic,
        aguardar_cond: Callable[[threading.Condition, float], None] | None = None,
    ) -> None:
        self.teto_peso_minuto = float(teto_peso_minuto)
        self.janela_seg = float(janela_seg)
        self.teto_peso_hora = float(teto_peso_hora)
        self.janela_hora_seg = float(janela_hora_seg)
        self.max_em_voo = max_em_voo
        self.agora = relogio_mono
        self._aguardar_cond = aguardar_cond or (lambda cond, seg: cond.wait(timeout=seg))
        self._cond = threading.Condition()
        self._historico: list[list[Any]] = []  # [id_reg, fim_mono ou None se em andamento, peso]
        self._id_reg = 0
        self._em_voo = 0
        self._bloqueado_ate = 0.0
        self._seq_espera = 0
        self._fila: list[tuple[int, int]] = []  # (prioridade, ordem de chegada)

    def _janelas(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """(duração, teto) de cada janela deslizante."""
        return (self.janela_seg, self.teto_peso_minuto), (self.janela_hora_seg, self.teto_peso_hora)

    def _peso_em_uso(self, agora: float, janela_seg: float) -> float:
        maior = max(self.janela_seg, self.janela_hora_seg)
        self._historico = [item for item in self._historico if item[1] is None or agora - item[1] < maior]
        return sum(item[2] for item in self._historico if item[1] is None or agora - item[1] < janela_seg)

    def peso_em_uso(self) -> float:
        with self._cond:
            return self._peso_em_uso(self.agora(), self.janela_seg)

    def peso_em_uso_hora(self) -> float:
        with self._cond:
            return self._peso_em_uso(self.agora(), self.janela_hora_seg)

    def bloqueio_restante_seg(self) -> float:
        with self._cond:
            return max(0.0, self._bloqueado_ate - self.agora())

    def registrar_retry_after(self, segundos: float | None) -> float:
        """Bloqueia TODAS as chamadas até o fim do prazo (60 s se o 429 vier sem `Retry-After`)."""
        espera = max(1.0, float(segundos if segundos is not None else RETRY_AFTER_PADRAO_429_SEG))
        with self._cond:
            agora = self.agora()
            self._bloqueado_ate = max(self._bloqueado_ate, agora + espera)
            restante = self._bloqueado_ate - agora
            self._cond.notify_all()
        origem = "Retry-After" if segundos is not None else "429 sem Retry-After"
        print(f"[open-meteo] bloqueio global ({origem}) por {restante:.1f}s", file=sys.stderr, flush=True)
        return restante

    def adquirir(
        self,
        coords: int,
        *,
        prioridade: int,
        parada: threading.Event | None = None,
        desistir: Callable[[], bool] | None = None,
    ) -> int | None:
        """Espera a vez e reserva o peso de `coords` nas janelas de 60 s e 1 h. Devolve o registro, ou `None`.

        `None` quando `parada` é sinalizada, ou quando a janela/`Retry-After` impede o envio e
        `desistir()` responde verdadeiro (esperar só uma vaga de conexão não conta).
        Todo registro devolvido precisa passar por `concluir`.
        """
        peso = min(coords * peso_por_coordenada_om(), self.teto_peso_minuto, self.teto_peso_hora)
        with self._cond:
            self._seq_espera += 1
            ticket = (prioridade, self._seq_espera)
            bisect.insort(self._fila, ticket)
            try:
                while True:
                    if parada is not None and parada.is_set():
                        return None
                    agora = self.agora()
                    bloqueio = self._bloqueado_ate - agora
                    cheias = [
                        duracao for duracao, teto in self._janelas()
                        if self._peso_em_uso(agora, duracao) + peso > teto + 1e-6
                    ]
                    cabe = not cheias
                    if bloqueio <= 0 and cabe and self._fila[0] == ticket and self._em_voo < self.max_em_voo:
                        self._id_reg += 1
                        self._em_voo += 1
                        self._historico.append([self._id_reg, None, peso])
                        return self._id_reg

                    espera = 0.25  # fatia curta: reavalia `parada` e `desistir`
                    if bloqueio > 0 or not cabe:
                        if desistir is not None and desistir():
                            return None
                        livre_em = bloqueio
                        for duracao in cheias:
                            fins = [
                                item[1] for item in self._historico
                                if item[1] is not None and agora - item[1] < duracao
                            ]
                            if fins:  # só chamadas em andamento: `concluir` acorda
                                livre_em = max(livre_em, min(fins) + duracao - agora)
                        espera = min(espera, max(0.001, livre_em))
                    self._aguardar_cond(self._cond, espera)
            finally:
                self._fila.remove(ticket)
                self._cond.notify_all()

    def concluir(self, id_reg: int, coords_enviadas: int) -> None:
        """Libera a vaga, acerta o peso com o que foi enviado e começa a contar os 60 s do registro."""
        with self._cond:
            self._em_voo -= 1
            for item in self._historico:
                if item[0] == id_reg:
                    if coords_enviadas > 0:
                        item[1] = self.agora()
                        item[2] = min(item[2], coords_enviadas * peso_por_coordenada_om())
                    else:
                        self._historico.remove(item)
                    break
            self._cond.notify_all()


LIMITADOR_GLOBAL_OM = LimitadorOpenMeteo()


def _mesmo_dia_ou_relogio_voltou(gravado: Any, hoje_str: str) -> bool:
    """Zera só quando o dia avança. Um relógio que voltou até 1 dia não devolve o orçamento."""
    try:
        diferenca = (date.fromisoformat(str(gravado)) - date.fromisoformat(hoje_str)).days
    except ValueError:
        return False
    return diferenca in (0, 1)


def ler_orcamento(pasta_cache: Path, hoje_str: str) -> dict[str, Any]:
    caminho = pasta_cache / "orcamento.json"
    with _lock_orcamento:
        if caminho.exists():
            try:
                atual = ler_json(caminho)
                if isinstance(atual, dict) and _mesmo_dia_ou_relogio_voltou(atual.get("data"), hoje_str):
                    return {
                        "data": atual["data"],
                        "usado": int(atual.get("usado", 0)),
                        "teto": TETO_ORCAMENTO_DIARIO,
                    }
            except Exception as exc:
                print(f"[open-meteo] aviso ao ler orcamento.json: {exc}", file=sys.stderr, flush=True)
        novo = {"data": hoje_str, "usado": 0, "teto": TETO_ORCAMENTO_DIARIO}
        gravar_json_atomico(caminho, novo, indent=2)
        return novo


def _reservar_orcamento(
    pasta_cache: Path,
    agora: datetime,
    desejado_coords: int,
    *,
    eh_base: bool = False,
) -> int:
    """Debita até `desejado_coords` no momento do envio, preservando a reserva diária da coleta-base.

    `agora` tem de ser o instante do envio (e não o início do ciclo), por causa da virada do dia.
    """
    hoje_str = agora.strftime("%Y-%m-%d")
    peso = peso_por_coordenada_om()
    reserva_base = 0 if eh_base else calcular_reserva_base_diaria(agora)
    teto_permitido = max(0, TETO_ORCAMENTO_DIARIO - reserva_base)
    with _lock_orcamento:
        orc = ler_orcamento(pasta_cache, hoje_str)
        disponivel = max(0, teto_permitido - orc["usado"])
        max_coords = int((disponivel + 1e-9) // peso)
        concedido = min(max(0, desejado_coords), max_coords)
        while concedido > 0 and calcular_custo_orcamento(concedido) > disponivel:
            concedido -= 1
        if concedido > 0:
            orc["usado"] += calcular_custo_orcamento(concedido)
            orc["ultima_atualizacao"] = agora.isoformat(timespec="seconds")
            gravar_json_atomico(pasta_cache / "orcamento.json", orc, indent=2)
        return concedido


def _ler_cache_pontos(caminho: Path) -> dict[str, Any]:
    with _lock_cache_om:
        if not caminho.exists():
            return {}
        try:
            bruto = ler_json(caminho)
            return dict(bruto) if isinstance(bruto, dict) else {}
        except Exception as exc:
            print(f"[open-meteo] aviso ao ler cache de pontos: {exc}", file=sys.stderr, flush=True)
            return {}


def _mesclar_cache_pontos(caminho: Path, novos: dict[str, dict[str, Any]]) -> None:
    if not novos:
        return
    with _lock_cache_om:
        atual: dict[str, Any] = {}
        if caminho.exists():
            try:
                lido = ler_json(caminho)
                if isinstance(lido, dict):
                    atual = lido
            except Exception as exc:
                print(f"[open-meteo] aviso ao reabrir cache para mescla: {exc}", file=sys.stderr, flush=True)
        atual.update(novos)
        gravar_json_atomico(caminho, atual)


def _sufixo_offset_segundos(offset_seg: Any, padrao: str) -> str:
    if not isinstance(offset_seg, (int, float)) or isinstance(offset_seg, bool):
        return padrao
    total_min = int(round(float(offset_seg) / 60.0))
    sinal = "+" if total_min >= 0 else "-"
    abs_min = abs(total_min)
    return f"{sinal}{abs_min // 60:02d}:{abs_min % 60:02d}"


def _normalizar_horario(tempo_om: Any, sufixo_tz: str) -> str | None:
    if not isinstance(tempo_om, str) or "T" not in tempo_om:
        return None
    texto = tempo_om.strip()
    parte_hora = texto.split("T", 1)[1]
    tem_tz = texto.endswith("Z") or "+" in parte_hora or "-" in parte_hora
    relogio = parte_hora.split("+")[0].split("-")[0].rstrip("Z")
    if relogio.count(":") == 1:
        if tem_tz:
            idx = len("YYYY-MM-DDTHH:MM")
            texto = f"{texto[:idx]}:00{texto[idx:]}"
        else:
            texto = f"{texto}:00"
    if texto.endswith("Z"):
        texto = f"{texto[:-1]}+00:00"
    elif not tem_tz:
        texto = f"{texto}{sufixo_tz}"
    return texto


def _normalizar_pct(valor: Any) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    return round(min(100.0, max(0.0, float(valor))), 1)


def _cache_om_tem_v32(dados: dict[str, Any]) -> bool:
    return all(ch in dados for ch in _CHAVES_V32_OM)


def normalizar_dados_om(dados: dict[str, Any]) -> dict[str, Any]:
    """Garante que entradas antigas de cache (pré-v3.2) tenham todas as chaves novas como `None`."""
    copia = dict(dados)
    for ch in _CHAVES_V32_OM:
        copia.setdefault(ch, None)
    return copia


def _cache_fresco(item: Any, agora_ts: float, ttl_seg: float) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("dados"), dict):
        return False
    idade = agora_ts - float(item.get("ts", 0.0))
    # Idade muito negativa = o relógio voltou; sem o piso o valor ficaria "fresco" por horas.
    return -60.0 <= idade < ttl_seg and _cache_om_tem_v32(item["dados"])


def pontos_frescos_em_cache(
    pontos: list[dict[str, Any]], pasta_cache: Path, ttl_seg: float
) -> dict[str, dict[str, Any]]:
    """O que outra coleta já gravou para estes pontos (para não regravar um arquivo com menos dados)."""
    cache = _ler_cache_pontos(pasta_cache / "open_meteo_pontos.json")
    agora_ts = time.time()
    return {
        p["chave"]: normalizar_dados_om(cache[p["chave"]]["dados"])
        for p in pontos
        if _cache_fresco(cache.get(p["chave"]), agora_ts, ttl_seg)
    }


def _extrair_item(item: dict[str, Any], sufixo_tz: str) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    atual = item.get("current")
    diario = item.get("daily")
    if not isinstance(atual, dict):
        return None

    tz_item = _sufixo_offset_segundos(item.get("utc_offset_seconds"), sufixo_tz)

    temp = atual.get("temperature_2m")
    umid = atual.get("relative_humidity_2m")
    vento = atual.get("wind_speed_10m")
    rajada = atual.get("wind_gusts_10m")
    direcao = atual.get("wind_direction_10m")
    precip_agora = atual.get("precipitation")
    intervalo_seg = atual.get("interval")

    cob_total = _normalizar_pct(atual.get("cloud_cover"))
    cob_baixa = _normalizar_pct(atual.get("cloud_cover_low"))
    cob_media = _normalizar_pct(atual.get("cloud_cover_mid"))
    cob_alta = _normalizar_pct(atual.get("cloud_cover_high"))

    chuva: float | None = None
    if isinstance(diario, dict):
        lista_chuva = diario.get("precipitation_sum")
        if isinstance(lista_chuva, list) and lista_chuva and lista_chuva[0] is not None:
            chuva = round(max(0.0, float(lista_chuva[0])), 1)

    if (
        temp is None
        and umid is None
        and vento is None
        and chuva is None
        and precip_agora is None
        and cob_total is None
    ):
        return None

    agora_mm = round(max(0.0, float(precip_agora)), 1) if precip_agora is not None else None
    janela_min: int | None = None
    if agora_mm is not None and intervalo_seg is not None and not isinstance(intervalo_seg, bool):
        minutos = int(round(float(intervalo_seg) / 60.0))
        janela_min = minutos if minutos > 0 else None

    dir_graus: int | None = None
    if direcao is not None and not isinstance(direcao, bool):
        dir_graus = int(round(float(direcao))) % 360

    return {
        "temperatura": round(float(temp), 1) if temp is not None else None,
        "umidade": int(round(float(umid))) if umid is not None else None,
        "chuva_mm": chuva,
        "vento_kmh": round(max(0.0, float(vento)), 1) if vento is not None else None,
        "agora_mm": agora_mm,
        "janela_min": janela_min,
        "rajada_kmh": round(max(0.0, float(rajada)), 1) if rajada is not None else None,
        "direcao_graus": dir_graus,
        "nuvens_cobertura_pct": cob_total,
        "nuvens_baixas_pct": cob_baixa,
        "nuvens_medias_pct": cob_media,
        "nuvens_altas_pct": cob_alta,
        "atualizado_em": _normalizar_horario(atual.get("time"), tz_item),
    }


def _consultar_lote(
    lote: list[dict[str, Any]],
    sufixo_tz: str,
    *,
    timeout_seg: float = TIMEOUT_LOTE_SEG,
) -> dict[str, dict[str, Any]]:
    lats = ",".join(f"{p['lat']:.4f}" for p in lote)
    lons = ",".join(f"{p['lon']:.4f}" for p in lote)
    vars_cur = ",".join(VARIAVEIS_CURRENT)
    vars_day = ",".join(VARIAVEIS_DAILY)
    url = (
        f"{URL_FORECAST}?latitude={lats}&longitude={lons}"
        f"&current={vars_cur}"
        f"&daily={vars_day}&forecast_days={DIAS_PREVISAO}&timezone=America%2FSao_Paulo"
    )
    resposta = buscar_json_http(url, timeout=timeout_seg, tentativas=1)
    itens = resposta if isinstance(resposta, list) else [resposta]
    if len(itens) != len(lote):
        raise RuntimeError(f"Open-Meteo retornou {len(itens)} itens para lote de {len(lote)}")

    saida: dict[str, dict[str, Any]] = {}
    for ponto, item in zip(lote, itens):
        lido = _extrair_item(item, sufixo_tz)
        if lido is not None:
            saida[ponto["chave"]] = lido
    return saida


def _esperar_com_parada(segundos: float, parada: threading.Event | None) -> bool:
    """Aguarda `segundos`; retorna `False` se `parada` foi sinalizada."""
    if segundos <= 0:
        return not (parada is not None and parada.is_set())
    if parada is not None:
        return not parada.wait(timeout=segundos)
    time.sleep(segundos)
    return True


def coletar_open_meteo(
    pontos: list[dict[str, Any]],
    pasta_cache: Path,
    agora: datetime,
    *,
    prioridade: int = PRIORIDADE_PEDIDO,
    prazo_sem_dados_seg: float | None = None,
    ttl_seg: float = 3300.0,
    somente_cache: bool = False,
    timeout_seg: float = TIMEOUT_LOTE_SEG,
    max_retentativas_seletivas: int = 2,
    esperas_retentativa: tuple[float, ...] = ESPERAS_RETENTATIVA_SEG,
    parada: threading.Event | None = None,
    consultor_lote: Callable[[list[dict[str, Any]], str], dict[str, dict[str, Any]]] | None = None,
    limitador: LimitadorOpenMeteo | None = None,
    relogio_parede: Callable[[], datetime] | None = None,
    informe: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Coleta em lotes de 50 pelo limitador global, com retentativa seletiva das coordenadas faltantes.

    `prioridade=PRIORIDADE_BASE` pode gastar a reserva diária; as outras não.
    Com `prazo_sem_dados_seg=None` cada lote espera a janela o quanto precisar. Com um prazo (1ª passada
    de um pedido), assim que há algum dado, ou vencido o prazo, o que não cabe agora fica para depois.
    `informe["sem_orcamento"]` indica que o teto diário cortou a coleta.
    """
    limitador = limitador or LIMITADOR_GLOBAL_OM
    relogio_parede = relogio_parede or agora_br
    informe = informe if informe is not None else {}
    informe["sem_orcamento"] = False
    eh_base = prioridade == PRIORIDADE_BASE

    pasta_cache.mkdir(parents=True, exist_ok=True)
    caminho_cache_pts = pasta_cache / "open_meteo_pontos.json"
    agora_ts = agora.timestamp()
    sufixo_tz = agora.isoformat(timespec="seconds")[19:] or "-03:00"

    # Garante criação de orcamento.json mesmo quando tudo vier do cache
    ler_orcamento(pasta_cache, relogio_parede().strftime("%Y-%m-%d"))

    cache_pts = _ler_cache_pontos(caminho_cache_pts)
    resultado: dict[str, dict[str, Any]] = {}
    pendentes: list[dict[str, Any]] = []
    for p in pontos:
        chave = p["chave"]
        item_cache = cache_pts.get(chave)
        if somente_cache:
            if isinstance(item_cache, dict) and isinstance(item_cache.get("dados"), dict):
                resultado[chave] = normalizar_dados_om(item_cache["dados"])
        elif _cache_fresco(item_cache, agora_ts, ttl_seg):
            resultado[chave] = normalizar_dados_om(item_cache["dados"])
        else:
            pendentes.append(p)

    erros: list[str] = []
    fn_lote = consultor_lote or (lambda lt, tz: _consultar_lote(lt, tz, timeout_seg=timeout_seg))
    obteve = threading.Event()
    if resultado:
        obteve.set()
    desistir: Callable[[], bool] | None = None
    if prazo_sem_dados_seg is not None:
        limite = limitador.agora() + prazo_sem_dados_seg
        desistir = lambda: obteve.is_set() or limitador.agora() >= limite

    def _enviar(lote: list[dict[str, Any]]) -> tuple[str, dict[str, dict[str, Any]]]:
        registro = limitador.adquirir(len(lote), prioridade=prioridade, parada=parada, desistir=desistir)
        if registro is None:
            return "adiado", {}
        enviados = 0
        try:
            # Debita só agora, na hora de enviar: o que não sai não é cobrado.
            concedido = _reservar_orcamento(pasta_cache, relogio_parede(), len(lote), eh_base=eh_base)
            if concedido < len(lote):
                informe["sem_orcamento"] = True
            if concedido == 0:
                return "sem_orcamento", {}
            enviados = concedido
            try:
                parcial = fn_lote(lote[:concedido], sufixo_tz)
            except urllib.error.HTTPError as exc:
                retry_after = extrair_retry_after_seg(exc, maximo=RETRY_AFTER_MAXIMO_SEG)
                # Antes de liberar a vaga, para ninguém sair no intervalo.
                if exc.code == 429 or (exc.code == 503 and retry_after is not None):
                    limitador.registrar_retry_after(retry_after)
                raise
            if parcial:
                obteve.set()
            return "enviado", parcial
        finally:
            limitador.concluir(registro, enviados)

    restantes = list(pendentes)
    total_rodadas = 1 + max(0, max_retentativas_seletivas)
    for rodada in range(total_rodadas):
        if not restantes or (parada is not None and parada.is_set()):
            break

        lotes = [restantes[i : i + TAMANHO_LOTE] for i in range(0, len(restantes), TAMANHO_LOTE)]
        novos_cache: dict[str, dict[str, Any]] = {}
        adiadas = 0
        with ThreadPoolExecutor(max_workers=min(MAX_PARALELO, len(lotes))) as pool:
            futuros = {pool.submit(_enviar, lote): (idx_l, lote) for idx_l, lote in enumerate(lotes)}
            for fut in as_completed(futuros):
                idx_l, lote = futuros[fut]
                rotulo = f"lote {idx_l + 1}/{len(lotes)} (rodada {rodada + 1}/{total_rodadas})"
                try:
                    situacao, parcial = fut.result()
                except Exception as exc:
                    erros.append(f"falha no {rotulo}, {len(lote)} coords: {exc}")
                    print(f"[open-meteo] erro: {erros[-1]}", file=sys.stderr, flush=True)
                    continue
                if situacao == "adiado":
                    adiadas += len(lote)
                    continue
                ts_grav = time.time()
                for ch, d in parcial.items():
                    resultado[ch] = d
                    novos_cache[ch] = {"ts": ts_grav, "dados": d}
                if situacao == "enviado" and len(parcial) < len(lote) and not informe["sem_orcamento"]:
                    erros.append(f"{rotulo} retornou {len(parcial)}/{len(lote)} coordenadas")
                    print(f"[open-meteo] aviso: {erros[-1]}", file=sys.stderr, flush=True)

        if novos_cache:
            _mesclar_cache_pontos(caminho_cache_pts, novos_cache)
        restantes = [p for p in restantes if p["chave"] not in resultado]

        if informe["sem_orcamento"]:
            erros.insert(0, f"Teto diário de {TETO_ORCAMENTO_DIARIO} chamadas equivalentes atingido"
                         + ("" if eh_base else " (descontada a reserva da coleta-base)"))
            print(f"[open-meteo] {erros[0]}", file=sys.stderr, flush=True)
            break
        if adiadas:
            erros.append(f"{adiadas} coordenadas aguardam o limite por minuto ou por hora")
            break
        if restantes and rodada + 1 < total_rodadas:
            # O `Retry-After` é imposto pelo limitador; aqui é só um respiro entre rodadas.
            espera = esperas_retentativa[min(rodada, len(esperas_retentativa) - 1)]
            print(
                f"[open-meteo] retentativa seletiva {rodada + 1}/{max_retentativas_seletivas} "
                f"para {len(restantes)} coordenadas faltantes após {espera:.2f}s",
                file=sys.stderr,
                flush=True,
            )
            if not _esperar_com_parada(espera, parada):
                break

    ok = len(resultado) > 0 and (not erros or len(resultado) >= len(pontos) // 2)
    status = {
        "id": ID_PROVEDOR,
        "nome": NOME_PROVEDOR,
        "tipo": "modelo",
        "url": URL_BASE,
        "ok": ok,
        "atualizado_em": relogio_parede().isoformat(timespec="seconds") if len(resultado) > 0 else None,
        "pontos": len(resultado),
        "erro": "; ".join(erros[:2]) if erros else None,
    }
    return resultado, status
