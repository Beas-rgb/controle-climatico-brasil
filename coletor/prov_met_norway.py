"""Provedor MET Norway (api.met.no) endpoint `complete` com <= 10 req/s e Expires/If-Modified-Since (v3.2)."""
from __future__ import annotations

import email.utils
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from io_atomico import USER_AGENT_PADRAO, buscar_http_completo, gravar_json_atomico, ler_json

ID_PROVEDOR = "met-norway"
NOME_PROVEDOR = "MET Norway Locationforecast"
URL_BASE = "https://api.met.no"
URL_COMPLETE = "https://api.met.no/weatherapi/locationforecast/2.0/complete?lat={lat:.4f}&lon={lon:.4f}"

# Espaçamento mínimo de 0.11s entre disparos garante <= 9.09 req/s (< 10 req/s exigidos pelo MET Norway)
INTERVALO_MIN_REQ_SEG = 0.11
MAX_PARALELO = 6
# `Expires` mais distante que isto é relógio errado, não cache válido.
VALIDADE_MAXIMA_SEG = 4 * 3600.0

_CHAVES_V32_MET = (
    "rajada_kmh",
    "direcao_graus",
    "prox_1h_mm",
    "nuvens_cobertura_pct",
    "nuvens_baixas_pct",
    "nuvens_medias_pct",
    "nuvens_altas_pct",
)

_lock_taxa = threading.Lock()
_lock_cache_met = threading.Lock()
_ultimo_disparo_mono = 0.0


def _aguardar_janela_taxa() -> None:
    global _ultimo_disparo_mono
    with _lock_taxa:
        agora = time.monotonic()
        espera = (_ultimo_disparo_mono + INTERVALO_MIN_REQ_SEG) - agora
        if espera > 0:
            time.sleep(espera)
            _ultimo_disparo_mono = time.monotonic()
        else:
            _ultimo_disparo_mono = agora


def _parse_http_date(valor: str | None) -> float | None:
    if not valor:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(valor)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _chave_coord(lat: float, lon: float) -> str:
    return f"{lat:.4f}_{lon:.4f}".replace("-", "m").replace(".", "p")


def _normalizar_pct(valor: Any) -> float | None:
    if valor is None or isinstance(valor, bool):
        return None
    return round(min(100.0, max(0.0, float(valor))), 1)


def _cache_met_tem_v32(dados: dict[str, Any]) -> bool:
    return all(ch in dados for ch in _CHAVES_V32_MET)


def normalizar_dados_met(dados: dict[str, Any]) -> dict[str, Any]:
    """Garante que caches antigos do endpoint `compact` (pré-v3.2) tenham as chaves novas como `None`."""
    copia = dict(dados)
    for ch in _CHAVES_V32_MET:
        copia.setdefault(ch, None)
    return copia


def _extrair_complete(corpo: dict[str, Any], agora: datetime) -> dict[str, Any] | None:
    try:
        series = corpo["properties"]["timeseries"]
    except (KeyError, TypeError):
        return None
    if not isinstance(series, list) or not series:
        return None

    agora_utc_ts = agora.timestamp()
    melhor_item = series[0]
    menor_diff = float("inf")
    for item in series[:6]:
        tempo_str = item.get("time")
        if isinstance(tempo_str, str):
            try:
                ts_item = datetime.fromisoformat(tempo_str.replace("Z", "+00:00")).timestamp()
                diff = abs(ts_item - agora_utc_ts)
                if diff < menor_diff:
                    menor_diff = diff
                    melhor_item = item
            except ValueError:
                continue

    dados_bloco = melhor_item.get("data") or {}
    detalhes = ((dados_bloco.get("instant") or {}).get("details")) or {}
    prox_1h = ((dados_bloco.get("next_1_hours") or {}).get("details")) or {}

    temp = detalhes.get("air_temperature")
    umid = detalhes.get("relative_humidity")
    vento_ms = detalhes.get("wind_speed")
    rajada_ms = detalhes.get("wind_speed_of_gust")
    direcao = detalhes.get("wind_from_direction")

    cob_total = _normalizar_pct(detalhes.get("cloud_area_fraction"))
    cob_baixa = _normalizar_pct(detalhes.get("cloud_area_fraction_low"))
    cob_media = _normalizar_pct(detalhes.get("cloud_area_fraction_medium"))
    cob_alta = _normalizar_pct(detalhes.get("cloud_area_fraction_high"))

    precip_1h = prox_1h.get("precipitation_amount")

    if (
        temp is None
        and umid is None
        and vento_ms is None
        and cob_total is None
        and precip_1h is None
    ):
        return None

    tempo_iso: str | None = None
    tempo_bruto = melhor_item.get("time")
    if isinstance(tempo_bruto, str):
        try:
            dt_obs = datetime.fromisoformat(tempo_bruto.replace("Z", "+00:00")).astimezone(agora.tzinfo)
            tempo_iso = dt_obs.isoformat(timespec="seconds")
        except ValueError:
            tempo_iso = None

    dir_graus: int | None = None
    if direcao is not None and not isinstance(direcao, bool):
        dir_graus = int(round(float(direcao))) % 360

    return {
        "temperatura": round(float(temp), 1) if temp is not None else None,
        "umidade": int(round(float(umid))) if umid is not None else None,
        "chuva_mm": None,
        "vento_kmh": round(max(0.0, float(vento_ms) * 3.6), 1) if vento_ms is not None else None,
        "rajada_kmh": round(max(0.0, float(rajada_ms) * 3.6), 1) if rajada_ms is not None else None,
        "direcao_graus": dir_graus,
        "prox_1h_mm": round(max(0.0, float(precip_1h)), 1) if precip_1h is not None else None,
        "nuvens_cobertura_pct": cob_total,
        "nuvens_baixas_pct": cob_baixa,
        "nuvens_medias_pct": cob_media,
        "nuvens_altas_pct": cob_alta,
        "atualizado_em": tempo_iso,
    }


def _arquivo_serie(pasta_cache: Path, lat: float, lon: float) -> Path:
    return pasta_cache / "previsao_met" / f"{_chave_coord(lat, lon)}.json"


def ler_serie_met(pasta_cache: Path, lat: float, lon: float) -> dict[str, Any] | None:
    """Série completa guardada: `{"updated_at", "expires_ts", "timeseries"}`, ou `None`."""
    arquivo = _arquivo_serie(pasta_cache, float(lat), float(lon))
    with _lock_cache_met:
        if not arquivo.is_file():
            return None
        try:
            lido = ler_json(arquivo)
        except (OSError, ValueError) as exc:
            print(f"[met-norway] aviso ao ler série {arquivo.name}: {exc}", file=sys.stderr, flush=True)
            return None
    if not isinstance(lido, dict) or not isinstance(lido.get("timeseries"), list):
        return None
    return lido


def _guardar_serie(arquivo: Path, expira_ts: float, corpo: dict[str, Any] | None) -> None:
    """Grava a série (resposta 200) ou só renova a validade (304). Falha não derruba a coleta."""
    try:
        with _lock_cache_met:
            if corpo is None:
                registro = ler_json(arquivo)
                registro["expires_ts"] = expira_ts
            else:
                propriedades = corpo["properties"]
                registro = {
                    "updated_at": (propriedades.get("meta") or {}).get("updated_at"),
                    "expires_ts": expira_ts,
                    "timeseries": propriedades["timeseries"],
                }
            gravar_json_atomico(arquivo, registro)
    except Exception as exc:
        print(f"[met-norway] aviso: série {arquivo.name} não gravada: {exc}", file=sys.stderr, flush=True)


def obter_serie_met(
    lat: float, lon: float, pasta_cache: Path, agora: datetime
) -> tuple[dict[str, Any] | None, str | None]:
    """Série para a previsão de um ponto avulso, com o mesmo cache, `Expires` e 304 da coleta-base.

    Devolve `(série ou None, erro ou None)`; com erro, a série (se houver) é a anterior.
    """
    pasta_met = pasta_cache / "met_norway"
    pasta_met.mkdir(parents=True, exist_ok=True)
    ponto = {"chave": f"previsao:{lat:.4f},{lon:.4f}", "lat": lat, "lon": lon, "guardar_serie": True}
    _, _, erro = _obter_ponto_met(ponto, pasta_met, agora, somente_cache=False)
    return ler_serie_met(pasta_cache, lat, lon), erro


def _obter_ponto_met(
    ponto: dict[str, Any],
    pasta_met: Path,
    agora: datetime,
    *,
    somente_cache: bool,
) -> tuple[str, dict[str, Any] | None, str | None]:
    chave = ponto["chave"]
    lat = float(ponto["lat"])
    lon = float(ponto["lon"])
    arq_cache = pasta_met / f"{_chave_coord(lat, lon)}.json"
    agora_ts = agora.timestamp()
    # Pontos usados pela previsão guardam a série inteira; sem ela o cache resumido não basta.
    arq_serie = _arquivo_serie(pasta_met.parent, lat, lon) if ponto.get("guardar_serie") else None
    falta_serie = arq_serie is not None and not arq_serie.is_file()

    entrada_antiga: dict[str, Any] | None = None
    cache_ja_v32 = False
    with _lock_cache_met:
        if arq_cache.exists():
            try:
                lido = ler_json(arq_cache)
                if isinstance(lido, dict) and isinstance(lido.get("dados"), dict):
                    entrada_antiga = lido
                    cache_ja_v32 = _cache_met_tem_v32(lido["dados"]) and lido.get("endpoint") == "complete"
                    exp_ts = float(lido.get("expires_ts", 0.0))
                    if somente_cache:
                        return chave, normalizar_dados_met(lido["dados"]), None
                    if cache_ja_v32 and not falta_serie and 0.0 < exp_ts - agora_ts <= VALIDADE_MAXIMA_SEG:
                        return chave, normalizar_dados_met(lido["dados"]), None
            except Exception as exc:
                print(f"[met-norway] aviso ao ler cache {arq_cache.name}: {exc}", file=sys.stderr, flush=True)
                entrada_antiga = None
                cache_ja_v32 = False

    if somente_cache:
        return chave, None, None

    headers_extra = {"User-Agent": USER_AGENT_PADRAO}
    # Só envia If-Modified-Since quando o cache anterior já veio do endpoint `complete`;
    # caso contrário um 304 manteria os dados incompletos do antigo endpoint `compact`.
    # Sem a série também não: um 304 não traz o corpo.
    if cache_ja_v32 and not falta_serie and entrada_antiga and entrada_antiga.get("last_modified"):
        headers_extra["If-Modified-Since"] = str(entrada_antiga["last_modified"])

    _aguardar_janela_taxa()
    url = URL_COMPLETE.format(lat=lat, lon=lon)
    try:
        codigo, corpo, hdrs = buscar_http_completo(
            url,
            headers_extra=headers_extra,
            timeout=20.0,
            tentativas=2,
        )
    except Exception as exc:
        print(f"[met-norway] erro em {chave} ({lat:.4f},{lon:.4f}): {exc}", file=sys.stderr, flush=True)
        return chave, None, str(exc)

    exp_novo = _parse_http_date(hdrs.get("expires")) or (agora_ts + 1800.0)
    lm_novo = hdrs.get("last-modified") or (
        entrada_antiga.get("last_modified") if (cache_ja_v32 and entrada_antiga) else None
    )

    if codigo == 304 and cache_ja_v32 and entrada_antiga:
        entrada_antiga["expires_ts"] = max(exp_novo, agora_ts + 300.0)
        with _lock_cache_met:
            gravar_json_atomico(arq_cache, entrada_antiga)
        if arq_serie is not None:
            _guardar_serie(arq_serie, entrada_antiga["expires_ts"], None)
        return chave, normalizar_dados_met(entrada_antiga["dados"]), None

    if isinstance(corpo, dict):
        extraido = _extrair_complete(corpo, agora)
        if extraido is not None:
            registro = {
                "endpoint": "complete",
                "expires_ts": max(exp_novo, agora_ts + 300.0),
                "last_modified": lm_novo,
                "dados": extraido,
            }
            with _lock_cache_met:
                gravar_json_atomico(arq_cache, registro)
            if arq_serie is not None:
                _guardar_serie(arq_serie, registro["expires_ts"], corpo)
            return chave, extraido, None

    msg_vazio = f"Resposta vazia do MET Norway para {chave}"
    print(f"[met-norway] erro: {msg_vazio}", file=sys.stderr, flush=True)
    return chave, None, msg_vazio


def coletar_met_norway(
    pontos: list[dict[str, Any]],
    pasta_cache: Path,
    agora: datetime,
    *,
    somente_cache: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Coleta previsões completas do MET Norway (`locationforecast/2.0/complete`) para os pontos solicitados."""
    pasta_met = pasta_cache / "met_norway"
    pasta_met.mkdir(parents=True, exist_ok=True)
    agora_iso = agora.isoformat(timespec="seconds")

    resultado: dict[str, dict[str, Any]] = {}
    erros: list[str] = []

    if pontos:
        with ThreadPoolExecutor(max_workers=MAX_PARALELO) as pool:
            futuros = [
                pool.submit(_obter_ponto_met, p, pasta_met, agora, somente_cache=somente_cache)
                for p in pontos
            ]
            for fut in as_completed(futuros):
                chave, dados, erro = fut.result()
                if dados is not None:
                    resultado[chave] = dados
                elif erro:
                    erros.append(erro)

    ok = len(resultado) > 0
    status = {
        "id": ID_PROVEDOR,
        "nome": NOME_PROVEDOR,
        "tipo": "modelo",
        "url": URL_BASE,
        "ok": ok,
        "atualizado_em": agora_iso if ok else None,
        "pontos": len(resultado),
        "erro": "; ".join(erros[:2]) if erros else None,
    }
    return resultado, status
