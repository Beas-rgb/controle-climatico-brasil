"""Provedor NOAA AviationWeather METAR (observações reais de aeroportos brasileiros, v3.2)."""
from __future__ import annotations

import math
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from geometria import distancia_km
from io_atomico import buscar_json_http, gravar_json_atomico, ler_json

ID_PROVEDOR = "metar"
NOME_PROVEDOR = "NOAA AviationWeather (METAR)"
URL_BASE = "https://aviationweather.gov"
URL_ESTACOES = "https://aviationweather.gov/api/data/stationinfo?bbox=-34,-74,6,-28&format=json"
URL_METAR_LOTE = "https://aviationweather.gov/api/data/metar?ids={ids}&format=json"

DISTANCIA_MAX_KM = 25.0
IDADE_MAX_OBS_SEG = 7200.0  # 2 horas
NOS_PARA_KMH = 1.852
PES_PARA_METROS = 0.3048

COBERTURAS_CAMADA_VALIDAS = {"FEW", "SCT", "BKN", "OVC"}
_CODIGOS_PRECIPITACAO = {"DZ", "RA", "SN", "SG", "IC", "PL", "GR", "GS", "UP", "SH"}
_DESCRITORES_NAO_PRECIP = {"DR", "BL"}
_MARCADORES_TENDENCIA_METAR = {"BECMG", "TEMPO", "PROB30", "PROB40", "RMK"}

_CHAVES_V32_METAR = (
    "rajada_kmh",
    "direcao_graus",
    "variavel",
    "chovendo",
    "fenomeno",
    "camadas_nuvens",
    "cavok",
)

_lock_metar = threading.RLock()


def umidade_magnus(temp_c: float, orvalho_c: float) -> int:
    """Calcula umidade relativa (%) a partir de temperatura e ponto de orvalho (fórmula de Magnus)."""
    alfa_td = (17.625 * orvalho_c) / (243.04 + orvalho_c)
    alfa_t = (17.625 * temp_c) / (243.04 + temp_c)
    rh = 100.0 * math.exp(alfa_td - alfa_t)
    return int(round(max(1.0, min(100.0, rh))))


def converter_pes_para_metros(base_pes: int | float | None) -> int | None:
    """Converte altura de base de nuvem de pés AGL para metros inteiros AGL (1 pé = 0,3048 m)."""
    if base_pes is None or isinstance(base_pes, bool):
        return None
    return max(0, int(round(float(base_pes) * PES_PARA_METROS)))


def interpretar_direcao_metar(wdir: Any, wspd: Any) -> tuple[int | None, bool]:
    """Interpreta `wdir` do METAR retornando `(direcao_graus, variavel)`.

    - `"VRB"` -> `(None, True)`
    - Vento calmo (`00000KT`: `wdir == 0` e `wspd == 0`) -> `(None, False)`
    - `1..360` -> `(graus % 360, False)` (`360` norte -> `0`)
    """
    if isinstance(wdir, str):
        limpo = wdir.strip().upper()
        if limpo == "VRB":
            return None, True
        if not limpo:
            return None, False
        try:
            ang = float(limpo)
        except ValueError:
            return None, False
    elif isinstance(wdir, (int, float)) and not isinstance(wdir, bool):
        ang = float(wdir)
    else:
        return None, False

    vel = float(wspd) if isinstance(wspd, (int, float)) and not isinstance(wspd, bool) else None
    if ang == 0.0 and (vel is None or vel == 0.0):
        return None, False
    return int(round(ang)) % 360, False


def interpretar_wx_metar(wx_bruto: Any) -> tuple[bool, str | None]:
    """Interpreta `wxString` do METAR retornando `(chovendo_na_estacao, fenomeno)`."""
    if wx_bruto is None:
        return False, None
    texto = " ".join(str(wx_bruto).strip().split())
    if not texto:
        return False, None

    chovendo = False
    for token_orig in texto.upper().split(" "):
        tok = token_orig.lstrip("+-")
        # VC = na vizinhança (8-16 km), não sobre a estação
        if tok.startswith("VC") or not tok:
            continue
        pares = [tok[i : i + 2] for i in range(0, len(tok), 2) if len(tok[i : i + 2]) == 2]
        if pares and pares[0] in _DESCRITORES_NAO_PRECIP:
            continue
        if any(par in _CODIGOS_PRECIPITACAO for par in pares):
            chovendo = True
            break

    return chovendo, texto


def detectar_cavok_metar(item: dict[str, Any]) -> bool:
    """Detecta condição CAVOK no boletim METAR atual (excluindo seções de tendência BECMG/TEMPO/RMK)."""
    if item.get("cavok") is True:
        return True
    if str(item.get("cover") or "").strip().upper() == "CAVOK":
        return True
    raw = str(item.get("rawOb") or "").upper()
    if raw:
        for tok in raw.split():
            if tok in _MARCADORES_TENDENCIA_METAR:
                break
            if tok == "CAVOK":
                return True
    return False


def extrair_nuvens_metar(item: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """Extrai camadas de nuvens observadas (`FEW`/`SCT`/`BKN`/`OVC`, pés -> m) e flag `cavok`."""
    cavok = detectar_cavok_metar(item)
    if cavok:
        return [], True

    camadas: list[dict[str, Any]] = []
    bruto_clouds = item.get("clouds")
    if isinstance(bruto_clouds, list):
        for c in bruto_clouds:
            if not isinstance(c, dict):
                continue
            cob = str(c.get("cover") or "").strip().upper()
            if cob not in COBERTURAS_CAMADA_VALIDAS:
                continue
            camadas.append({
                "cobertura": cob,
                "base_m": converter_pes_para_metros(c.get("base")),
            })
    camadas.sort(key=lambda x: (x["base_m"] is None, x["base_m"] or 0))
    return camadas, False


def _obs_tem_v32(obs: dict[str, Any]) -> bool:
    return all(ch in obs for ch in _CHAVES_V32_METAR)


def normalizar_obs_metar(obs: dict[str, Any]) -> dict[str, Any]:
    """Normaliza entrada antiga de cache METAR (pré-v3.2) sem inventar valores."""
    copia = dict(obs)
    copia.setdefault("rajada_kmh", None)
    copia.setdefault("direcao_graus", None)
    copia.setdefault("variavel", None)
    copia.setdefault("chovendo", None)
    copia.setdefault("fenomeno", None)
    copia.setdefault("camadas_nuvens", [])
    copia.setdefault("cavok", None)
    return copia


def _limpar_nome_estacao(nome_bruto: str, site_info: str | None) -> str:
    if site_info and site_info.strip():
        return site_info.strip()
    partes = [p.strip() for p in nome_bruto.split(",") if p.strip()]
    while partes and (partes[-1] == "BR" or len(partes[-1]) == 2):
        partes.pop()
    return ", ".join(partes) if partes else nome_bruto.strip()


def _carregar_estacoes_br(pasta_cache: Path, *, somente_cache: bool) -> dict[str, dict[str, Any]]:
    arq = pasta_cache / "metar_estacoes_br.json"
    if arq.exists():
        try:
            lido = ler_json(arq)
            if isinstance(lido, dict) and lido:
                return lido
        except Exception:
            pass
    if somente_cache:
        return {}

    bruto = buscar_json_http(URL_ESTACOES, timeout=22.0, tentativas=2)
    estacoes: dict[str, dict[str, Any]] = {}
    if isinstance(bruto, list):
        for item in bruto:
            if not isinstance(item, dict) or item.get("country") != "BR":
                continue
            icao = str(item.get("icaoId") or item.get("id") or "").strip().upper()
            lat = item.get("lat")
            lon = item.get("lon")
            if len(icao) == 4 and lat is not None and lon is not None:
                estacoes[icao] = {
                    "icao": icao,
                    "nome": str(item.get("site") or icao).strip(),
                    "uf": str(item.get("state") or "").strip().upper(),
                    "lat": float(lat),
                    "lon": float(lon),
                }
    if estacoes:
        gravar_json_atomico(arq, estacoes, indent=2)
    return estacoes


def coletar_observacoes_metar(
    pasta_cache: Path,
    agora: datetime,
    *,
    ttl_seg: float = 540.0,
    somente_cache: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Coleta observações METAR recentes (até 2 h) de todos os aeroportos brasileiros."""
    pasta_cache.mkdir(parents=True, exist_ok=True)
    arq_obs = pasta_cache / "metar_ultimas_obs.json"
    agora_ts = agora.timestamp()
    agora_iso = agora.isoformat(timespec="seconds")

    # Reaproveita cache se dentro da janela de frescor (10 min) e já no esquema v3.2, ou em somente_cache
    with _lock_metar:
        if arq_obs.exists():
            try:
                cache_obs = ler_json(arq_obs)
                if isinstance(cache_obs, dict) and isinstance(cache_obs.get("observacoes"), list):
                    idade_cache = agora_ts - float(cache_obs.get("ts", 0.0))
                    obs_filtradas = [
                        o for o in cache_obs["observacoes"]
                        if isinstance(o, dict) and (
                            (agora_ts - float(o.get("obs_ts", 0.0))) <= IDADE_MAX_OBS_SEG
                            or somente_cache
                        )
                    ]
                    tem_v32 = bool(obs_filtradas) and all(_obs_tem_v32(o) for o in obs_filtradas)
                    if obs_filtradas and (somente_cache or (-60.0 <= idade_cache < ttl_seg and tem_v32)):
                        obs_norm = [normalizar_obs_metar(o) for o in obs_filtradas]
                        return obs_norm, {
                            "id": ID_PROVEDOR,
                            "nome": NOME_PROVEDOR,
                            "tipo": "observacao",
                            "url": URL_BASE,
                            "ok": True,
                            "atualizado_em": str(cache_obs.get("atualizado_em") or agora_iso),
                            "pontos": len(obs_norm),
                            "erro": None,
                        }
            except Exception as exc:
                print(f"[metar] aviso ao ler cache METAR: {exc}", file=sys.stderr, flush=True)

    if somente_cache:
        return [], {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "observacao",
            "url": URL_BASE,
            "ok": False,
            "atualizado_em": None,
            "pontos": 0,
            "erro": "Sem cache METAR disponível",
        }

    try:
        estacoes = _carregar_estacoes_br(pasta_cache, somente_cache=False)
        icaos = sorted(estacoes.keys())
        if not icaos:
            raise RuntimeError("Nenhuma estação METAR brasileira encontrada")

        bruto_obs: list[dict[str, Any]] = []
        tamanho = 75
        for i in range(0, len(icaos), tamanho):
            ids_str = ",".join(icaos[i : i + tamanho])
            lote = buscar_json_http(URL_METAR_LOTE.format(ids=ids_str), timeout=22.0, tentativas=2)
            if isinstance(lote, list):
                bruto_obs.extend(lote)

        por_icao: dict[str, dict[str, Any]] = {}
        for item in bruto_obs:
            if not isinstance(item, dict):
                continue
            icao = str(item.get("icaoId") or "").strip().upper()
            if not icao:
                continue

            obs_ts: float | None = None
            if isinstance(item.get("obsTime"), (int, float)):
                obs_ts = float(item["obsTime"])
            elif isinstance(item.get("reportTime"), str):
                try:
                    obs_ts = datetime.fromisoformat(item["reportTime"].replace("Z", "+00:00")).timestamp()
                except ValueError:
                    obs_ts = None

            if obs_ts is None:
                continue
            idade = agora_ts - obs_ts
            if idade > IDADE_MAX_OBS_SEG or idade < -1800.0:
                continue

            temp = item.get("temp")
            dewp = item.get("dewp")
            wspd = item.get("wspd")
            wgst = item.get("wgst")
            wdir = item.get("wdir")
            if temp is None:
                continue

            info_est = estacoes.get(icao, {})
            lat = item.get("lat") if item.get("lat") is not None else info_est.get("lat")
            lon = item.get("lon") if item.get("lon") is not None else info_est.get("lon")
            if lat is None or lon is None:
                continue

            temp_f = round(float(temp), 1)
            umid_i = umidade_magnus(float(temp), float(dewp)) if dewp is not None else None
            vento_f = round(max(0.0, float(wspd) * NOS_PARA_KMH), 1) if wspd is not None else None
            rajada_f = round(max(0.0, float(wgst) * NOS_PARA_KMH), 1) if wgst is not None else None
            direcao_graus, variavel = interpretar_direcao_metar(wdir, wspd)
            chovendo, fenomeno = interpretar_wx_metar(item.get("wxString"))
            camadas_nuvens, cavok = extrair_nuvens_metar(item)
            dt_obs = datetime.fromtimestamp(obs_ts, tz=timezone.utc).astimezone(agora.tzinfo)

            # Se houver mais de um boletim da mesma estação, mantém o mais recente
            anterior = por_icao.get(icao)
            if anterior and float(anterior["obs_ts"]) >= obs_ts:
                continue

            por_icao[icao] = {
                "icao": icao,
                "nome": _limpar_nome_estacao(str(item.get("name") or icao), info_est.get("nome")),
                "lat": float(lat),
                "lon": float(lon),
                "obs_ts": obs_ts,
                "atualizado_em": dt_obs.isoformat(timespec="seconds"),
                "temperatura": temp_f,
                "umidade": umid_i,
                "chuva_mm": None,
                "vento_kmh": vento_f,
                "rajada_kmh": rajada_f,
                "direcao_graus": direcao_graus,
                "variavel": variavel,
                "chovendo": chovendo,
                "fenomeno": fenomeno,
                "camadas_nuvens": camadas_nuvens,
                "cavok": cavok,
            }

        observacoes = list(por_icao.values())
        with _lock_metar:
            gravar_json_atomico(
                arq_obs,
                {"ts": agora_ts, "atualizado_em": agora_iso, "observacoes": observacoes},
            )
        ok = len(observacoes) > 0
        return observacoes, {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "observacao",
            "url": URL_BASE,
            "ok": ok,
            "atualizado_em": agora_iso if ok else None,
            "pontos": len(observacoes),
            "erro": None if ok else "Nenhuma observação METAR recente (< 2h)",
        }
    except Exception as exc:
        print(f"[metar] erro ao coletar observações METAR: {exc}", file=sys.stderr, flush=True)
        return [], {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "observacao",
            "url": URL_BASE,
            "ok": False,
            "atualizado_em": None,
            "pontos": 0,
            "erro": str(exc),
        }


def buscar_metar_proximo(
    lat: float,
    lon: float,
    observacoes: list[dict[str, Any]],
    *,
    raio_max_km: float = DISTANCIA_MAX_KM,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Encontra a estação METAR válida mais próxima até `raio_max_km` (25 km)."""
    melhor: dict[str, Any] | None = None
    menor_dist = raio_max_km + 1.0

    # Pré-filtro rápido por caixa (~0.26 graus ~ 29 km) antes de Haversine
    for obs in observacoes:
        if abs(obs["lat"] - lat) > 0.26 or abs(obs["lon"] - lon) > 0.28:
            continue
        d = distancia_km(lat, lon, obs["lat"], obs["lon"])
        if d <= raio_max_km and d < menor_dist:
            menor_dist = d
            melhor = obs

    if melhor is None:
        return None

    obs_norm = normalizar_obs_metar(melhor)
    dados_fonte = {
        "temperatura": obs_norm["temperatura"],
        "umidade": obs_norm["umidade"],
        "chuva_mm": None,
        "vento_kmh": obs_norm["vento_kmh"],
        "rajada_kmh": obs_norm["rajada_kmh"],
        "direcao_graus": obs_norm["direcao_graus"],
        "variavel": obs_norm["variavel"],
        "chovendo": obs_norm["chovendo"],
        "fenomeno": obs_norm["fenomeno"],
        "camadas_nuvens": [dict(c) for c in (obs_norm.get("camadas_nuvens") or [])],
        "cavok": obs_norm["cavok"],
        "atualizado_em": obs_norm["atualizado_em"],
    }
    estacao_meta = {
        "icao": obs_norm["icao"],
        "nome": obs_norm["nome"],
        "distancia_km": round(menor_dist, 1),
    }
    return dados_fonte, estacao_meta
