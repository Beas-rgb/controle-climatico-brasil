"""Provedor IBGE para estados, mesorregiões, municípios, malhas GeoJSON e centroides."""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from geometria import centroide_poligono
from io_atomico import buscar_json_http, gravar_json_atomico, ler_json
from prov_gdf import carregar_ras_df

ID_PROVEDOR = "ibge"
NOME_PROVEDOR = "IBGE Localidades e Malhas"
URL_BASE = "https://servicodados.ibge.gov.br"

MAX_PARALELO_IBGE = 6
_lock_mapa_uf = threading.Lock()
_locks_por_uf: dict[str, threading.Lock] = {}


def _trava_uf(uf: str) -> threading.Lock:
    with _lock_mapa_uf:
        trava = _locks_por_uf.get(uf)
        if trava is None:
            trava = threading.Lock()
            _locks_por_uf[uf] = trava
        return trava

URL_ESTADOS = "https://servicodados.ibge.gov.br/api/v1/localidades/estados"
URL_MESORREGIOES_UF = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/mesorregioes"
URL_MUNICIPIOS_UF = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
URL_MALHA_BRASIL = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR"
    "?formato=application/vnd.geo%2Bjson&intrarregiao=UF&qualidade=minima"
)
URL_MALHA_MESO_UF = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf}"
    "?formato=application/vnd.geo%2Bjson&intrarregiao=mesorregiao&qualidade=minima"
)
URL_MALHA_MUN_UF = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf}"
    "?formato=application/vnd.geo%2Bjson&intrarregiao=municipio&qualidade=minima"
)
URL_METADADOS_BR_MESO = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR/metadados?intrarregiao=mesorregiao"
)

CAPITAIS_UF: dict[str, dict[str, Any]] = {
    "AC": {"codigo_ibge": 12, "nome": "Acre", "regiao": "Norte", "capital": "Rio Branco", "lat": -9.97, "lon": -67.81},
    "AL": {"codigo_ibge": 27, "nome": "Alagoas", "regiao": "Nordeste", "capital": "Maceió", "lat": -9.67, "lon": -35.74},
    "AM": {"codigo_ibge": 13, "nome": "Amazonas", "regiao": "Norte", "capital": "Manaus", "lat": -3.12, "lon": -60.02},
    "AP": {"codigo_ibge": 16, "nome": "Amapá", "regiao": "Norte", "capital": "Macapá", "lat": 0.03, "lon": -51.07},
    "BA": {"codigo_ibge": 29, "nome": "Bahia", "regiao": "Nordeste", "capital": "Salvador", "lat": -12.97, "lon": -38.50},
    "CE": {"codigo_ibge": 23, "nome": "Ceará", "regiao": "Nordeste", "capital": "Fortaleza", "lat": -3.72, "lon": -38.54},
    "DF": {"codigo_ibge": 53, "nome": "Distrito Federal", "regiao": "Centro-Oeste", "capital": "Brasília", "lat": -15.78, "lon": -47.93},
    "ES": {"codigo_ibge": 32, "nome": "Espírito Santo", "regiao": "Sudeste", "capital": "Vitória", "lat": -20.32, "lon": -40.34},
    "GO": {"codigo_ibge": 52, "nome": "Goiás", "regiao": "Centro-Oeste", "capital": "Goiânia", "lat": -16.69, "lon": -49.25},
    "MA": {"codigo_ibge": 21, "nome": "Maranhão", "regiao": "Nordeste", "capital": "São Luís", "lat": -2.53, "lon": -44.30},
    "MG": {"codigo_ibge": 31, "nome": "Minas Gerais", "regiao": "Sudeste", "capital": "Belo Horizonte", "lat": -19.92, "lon": -43.94},
    "MS": {"codigo_ibge": 50, "nome": "Mato Grosso do Sul", "regiao": "Centro-Oeste", "capital": "Campo Grande", "lat": -20.44, "lon": -54.65},
    "MT": {"codigo_ibge": 51, "nome": "Mato Grosso", "regiao": "Centro-Oeste", "capital": "Cuiabá", "lat": -15.60, "lon": -56.10},
    "PA": {"codigo_ibge": 15, "nome": "Pará", "regiao": "Norte", "capital": "Belém", "lat": -1.46, "lon": -48.50},
    "PB": {"codigo_ibge": 25, "nome": "Paraíba", "regiao": "Nordeste", "capital": "João Pessoa", "lat": -7.12, "lon": -34.86},
    "PE": {"codigo_ibge": 26, "nome": "Pernambuco", "regiao": "Nordeste", "capital": "Recife", "lat": -8.05, "lon": -34.88},
    "PI": {"codigo_ibge": 22, "nome": "Piauí", "regiao": "Nordeste", "capital": "Teresina", "lat": -5.09, "lon": -42.80},
    "PR": {"codigo_ibge": 41, "nome": "Paraná", "regiao": "Sul", "capital": "Curitiba", "lat": -25.43, "lon": -49.27},
    "RJ": {"codigo_ibge": 33, "nome": "Rio de Janeiro", "regiao": "Sudeste", "capital": "Rio de Janeiro", "lat": -22.91, "lon": -43.17},
    "RN": {"codigo_ibge": 24, "nome": "Rio Grande do Norte", "regiao": "Nordeste", "capital": "Natal", "lat": -5.79, "lon": -35.21},
    "RO": {"codigo_ibge": 11, "nome": "Rondônia", "regiao": "Norte", "capital": "Porto Velho", "lat": -8.76, "lon": -63.90},
    "RR": {"codigo_ibge": 14, "nome": "Roraima", "regiao": "Norte", "capital": "Boa Vista", "lat": 2.82, "lon": -60.67},
    "RS": {"codigo_ibge": 43, "nome": "Rio Grande do Sul", "regiao": "Sul", "capital": "Porto Alegre", "lat": -30.03, "lon": -51.23},
    "SC": {"codigo_ibge": 42, "nome": "Santa Catarina", "regiao": "Sul", "capital": "Florianópolis", "lat": -27.60, "lon": -48.55},
    "SE": {"codigo_ibge": 28, "nome": "Sergipe", "regiao": "Nordeste", "capital": "Aracaju", "lat": -10.91, "lon": -37.07},
    "SP": {"codigo_ibge": 35, "nome": "São Paulo", "regiao": "Sudeste", "capital": "São Paulo", "lat": -23.55, "lon": -46.63},
    "TO": {"codigo_ibge": 17, "nome": "Tocantins", "regiao": "Norte", "capital": "Palmas", "lat": -10.18, "lon": -48.33},
}


def _obter_com_cache(caminho_cache: Path, url: str, *, somente_cache: bool) -> Any | None:
    if caminho_cache.exists():
        try:
            return ler_json(caminho_cache)
        except Exception:
            if somente_cache:
                return None
    if somente_cache:
        return None
    dados = buscar_json_http(url, timeout=25.0, tentativas=2)
    gravar_json_atomico(caminho_cache, dados)
    return dados


def carregar_municipios_uf(
    uf: str,
    pasta_dados: Path,
    agora: datetime,
    *,
    somente_cache: bool = False,
) -> list[dict[str, Any]]:
    """Carrega municípios da UF (ou 37 RAs no DF), calcula centroide do polígono e grava `dados/geo/{UF}.geojson`."""
    uf_norm = uf.strip().upper()
    if uf_norm not in CAPITAIS_UF:
        raise ValueError(f"UF desconhecida: {uf}")

    if uf_norm == "DF":
        ras, _, _ = carregar_ras_df(pasta_dados, agora, somente_cache=somente_cache)
        return ras

    with _trava_uf(uf_norm):
        pasta_cache = pasta_dados / "cache"
        pasta_geo = pasta_dados / "geo"
        pasta_cache.mkdir(parents=True, exist_ok=True)
        pasta_geo.mkdir(parents=True, exist_ok=True)

        arq_indice = pasta_cache / f"indice_mun_v3_{uf_norm}.json"
        arq_geo_saida = pasta_geo / f"{uf_norm}.geojson"

        if arq_indice.exists() and arq_geo_saida.exists():
            try:
                cached = ler_json(arq_indice)
                if isinstance(cached, list) and cached:
                    return cached
            except Exception as exc:
                print(f"[ibge] aviso ao ler índice em cache de {uf_norm}: {exc}", file=sys.stderr, flush=True)

        muns_brutos = _obter_com_cache(
            pasta_cache / f"municipios_{uf_norm}.json",
            URL_MUNICIPIOS_UF.format(uf=uf_norm),
            somente_cache=somente_cache,
        )
        malha_mun = _obter_com_cache(
            pasta_cache / f"malha_mun_{uf_norm}.geojson",
            URL_MALHA_MUN_UF.format(uf=uf_norm),
            somente_cache=somente_cache,
        )

        if not isinstance(muns_brutos, list) or not muns_brutos:
            return []

        info_uf = CAPITAIS_UF[uf_norm]
        meta_por_id: dict[str, tuple[str, str]] = {}
        for item in muns_brutos:
            mid = str(item["id"]).strip()
            mnome = str(item["nome"]).strip()
            micro = item.get("microrregiao") or {}
            meso = (micro.get("mesorregiao") or {}).get("nome")
            if not meso:
                imediata = item.get("regiao-imediata") or {}
                meso = (imediata.get("regiao-intermediaria") or {}).get("nome")
            meta_por_id[mid] = (mnome, str(meso or info_uf["nome"]))

        centroides_pol: dict[str, tuple[float, float]] = {}
        features_limpas: list[dict[str, Any]] = []

        if isinstance(malha_mun, dict) and isinstance(malha_mun.get("features"), list):
            for feat in malha_mun["features"]:
                props = feat.get("properties") or {}
                geom = feat.get("geometry")
                cod = str(props.get("codarea") or "").strip()
                if not cod or cod not in meta_por_id:
                    continue
                mnome, _ = meta_por_id[cod]
                centro = centroide_poligono(geom)
                if centro is not None:
                    centroides_pol[cod] = centro
                features_limpas.append({
                    "type": "Feature",
                    "properties": {
                        "codarea": cod,
                        "nome": mnome,
                        "uf": uf_norm,
                    },
                    "geometry": geom,
                })

        if features_limpas:
            gravar_json_atomico(arq_geo_saida, {"type": "FeatureCollection", "features": features_limpas})

        lista_saida: list[dict[str, Any]] = []
        for mid, (mnome, mmeso) in meta_por_id.items():
            coord = centroides_pol.get(mid)
            if coord is None:
                continue
            lista_saida.append({
                "id": mid,
                "nome": mnome,
                "mesorregiao": mmeso,
                "lat": coord[0],
                "lon": coord[1],
            })

        if lista_saida and features_limpas:
            gravar_json_atomico(arq_indice, lista_saida)

        return lista_saida


def carregar_base_ibge(
    pasta_dados: Path,
    agora: datetime,
    *,
    somente_cache: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Carrega estados, mesorregiões, `brasil.geojson` e garante os 27 `{UF}.geojson` por município/RA.

    Retorna `(base_ibge, status_ibge, status_gdf)`.
    """
    pasta_cache = pasta_dados / "cache"
    pasta_geo = pasta_dados / "geo"
    pasta_cache.mkdir(parents=True, exist_ok=True)
    pasta_geo.mkdir(parents=True, exist_ok=True)
    agora_iso = agora.isoformat(timespec="seconds")

    arq_indice_base = pasta_cache / "indice_ibge_base_v3.json"
    base_pronta: dict[str, Any] | None = None

    if arq_indice_base.exists() and (pasta_geo / "brasil.geojson").exists():
        try:
            lido = ler_json(arq_indice_base)
            if (
                isinstance(lido, dict)
                and len(lido.get("estados", {})) == 27
                and len(lido.get("mesorregioes_por_uf", {})) == 27
            ):
                base_pronta = lido
        except Exception:
            base_pronta = None

    if base_pronta is None:
        estados_brutos = _obter_com_cache(pasta_cache / "estados.json", URL_ESTADOS, somente_cache=somente_cache)
        if not isinstance(estados_brutos, list) or len(estados_brutos) != 27:
            return (
                {"estados": {}, "mesorregioes_por_uf": {}},
                {
                    "id": ID_PROVEDOR,
                    "nome": NOME_PROVEDOR,
                    "tipo": "geografia",
                    "url": URL_BASE,
                    "ok": False,
                    "atualizado_em": None,
                    "pontos": 0,
                    "erro": "Lista de estados do IBGE indisponível",
                },
                {
                    "id": "gdf",
                    "nome": "Geoportal IDE/DF (Regiões Administrativas)",
                    "tipo": "geografia",
                    "url": "https://www.geoservicos.ide.df.gov.br",
                    "ok": False,
                    "atualizado_em": None,
                    "pontos": 0,
                    "erro": "Base IBGE indisponível",
                },
            )

        estados_info: dict[str, dict[str, Any]] = {}
        for item in estados_brutos:
            uf = str(item["sigla"]).upper()
            fixo = CAPITAIS_UF[uf]
            estados_info[uf] = {
                "uf": uf,
                "codigo_ibge": int(item["id"]),
                "nome": str(item["nome"]),
                "regiao": str(item["regiao"]["nome"]),
                "capital": fixo["capital"],
                "lat": float(fixo["lat"]),
                "lon": float(fixo["lon"]),
            }

        cod_para_uf = {info["codigo_ibge"]: uf for uf, info in estados_info.items()}
        ufs_ordenadas = sorted(estados_info.keys())

        malha_brasil = _obter_com_cache(
            pasta_cache / "malha_BR.geojson",
            URL_MALHA_BRASIL,
            somente_cache=somente_cache,
        )
        metadados_meso = _obter_com_cache(
            pasta_cache / "metadados_mesorregioes_BR.json",
            URL_METADADOS_BR_MESO,
            somente_cache=somente_cache,
        )

        centroides_meso: dict[int, tuple[float, float]] = {}
        if isinstance(metadados_meso, list):
            for meta in metadados_meso:
                try:
                    mid = int(meta["id"])
                    c = meta["centroide"]
                    centroides_meso[mid] = (round(float(c["latitude"]), 4), round(float(c["longitude"]), 4))
                except (KeyError, TypeError, ValueError):
                    continue

        def _carregar_meso_uf(uf: str) -> tuple[str, Any, Any]:
            mesos = _obter_com_cache(
                pasta_cache / f"mesorregioes_{uf}.json",
                URL_MESORREGIOES_UF.format(uf=uf),
                somente_cache=somente_cache,
            )
            malha_m = None
            if isinstance(mesos, list) and any(int(m["id"]) not in centroides_meso for m in mesos):
                malha_m = _obter_com_cache(
                    pasta_cache / f"malha_{uf}.geojson",
                    URL_MALHA_MESO_UF.format(uf=uf),
                    somente_cache=somente_cache,
                )
            return uf, mesos, malha_m

        mesorregioes_por_uf: dict[str, list[dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=MAX_PARALELO_IBGE) as pool:
            for uf, mesos_raw, malha_m in pool.map(_carregar_meso_uf, ufs_ordenadas):
                geoms: dict[int, Any] = {}
                if isinstance(malha_m, dict):
                    for feat in malha_m.get("features", []):
                        cod_s = str((feat.get("properties") or {}).get("codarea") or "")
                        if cod_s.isdigit():
                            geoms[int(cod_s)] = feat.get("geometry")

                lista_m: list[dict[str, Any]] = []
                for m in (mesos_raw or []):
                    mid = int(m["id"])
                    coord = centroides_meso.get(mid)
                    if coord is None and mid in geoms:
                        coord = centroide_poligono(geoms[mid])
                    if coord is None:
                        continue
                    lista_m.append({
                        "id": mid,
                        "nome": str(m["nome"]),
                        "lat": coord[0],
                        "lon": coord[1],
                    })
                mesorregioes_por_uf[uf] = lista_m

        if isinstance(malha_brasil, dict) and isinstance(malha_brasil.get("features"), list):
            feats_br = []
            for feat in malha_brasil["features"]:
                props = dict(feat.get("properties") or {})
                cod_str = str(props.get("codarea") or "").strip()
                uf_feat = cod_para_uf.get(int(cod_str)) if cod_str.isdigit() else props.get("uf")
                if uf_feat and uf_feat in estados_info:
                    props["codarea"] = str(estados_info[uf_feat]["codigo_ibge"])
                    props["uf"] = uf_feat
                    props["nome"] = estados_info[uf_feat]["nome"]
                feats_br.append({
                    "type": "Feature",
                    "properties": props,
                    "geometry": feat.get("geometry"),
                })
            gravar_json_atomico(
                pasta_geo / "brasil.geojson",
                {"type": "FeatureCollection", "features": feats_br},
            )

        base_pronta = {
            "estados": estados_info,
            "mesorregioes_por_uf": mesorregioes_por_uf,
        }
        gravar_json_atomico(arq_indice_base, base_pronta)

    # Garante que todos os 27 arquivos dados/geo/{UF}.geojson estejam no formato v3 (por município / RAs do DF)
    ras_df, _, status_gdf = carregar_ras_df(pasta_dados, agora, somente_cache=somente_cache)
    ufs_ibge_mun = [u for u in sorted(CAPITAIS_UF.keys()) if u != "DF"]
    total_municipios = len(ras_df)

    with ThreadPoolExecutor(max_workers=MAX_PARALELO_IBGE) as pool:
        futuros_mun = {
            pool.submit(carregar_municipios_uf, u, pasta_dados, agora, somente_cache=somente_cache): u
            for u in ufs_ibge_mun
        }
        for fut in as_completed(futuros_mun):
            try:
                muns = fut.result()
                total_municipios += len(muns)
            except Exception as exc:
                print(f"[ibge] municípios de {futuros_mun[fut]} indisponíveis: {exc}", file=sys.stderr, flush=True)
                continue

    status_ibge = {
        "id": ID_PROVEDOR,
        "nome": NOME_PROVEDOR,
        "tipo": "geografia",
        "url": URL_BASE,
        "ok": len(base_pronta.get("estados", {})) == 27,
        "atualizado_em": agora_iso,
        "pontos": total_municipios,
        "erro": None,
    }
    return base_pronta, status_ibge, status_gdf
