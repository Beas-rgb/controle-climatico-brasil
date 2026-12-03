"""Provedor Geoportal do DF (GDF) para as 37 Regiões Administrativas do Distrito Federal."""
from __future__ import annotations

import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from geometria import centroide_poligono
from io_atomico import buscar_json_http, gravar_json_atomico, ler_json

ID_PROVEDOR = "gdf"
NOME_PROVEDOR = "Geoportal IDE/DF (Regiões Administrativas)"
URL_BASE = "https://www.geoservicos.ide.df.gov.br"

URLS_GDF = [
    (
        "https://www.geoservicos.ide.df.gov.br/arcgis/rest/services/Publico/LIMITES/"
        "MapServer/1/query?where=1%3D1&outFields=*&outSR=4326&maxAllowableOffset=0.002&f=geojson"
    ),
    (
        "https://geoservicos.ide.df.gov.br/arcgis/rest/services/Publico/LIMITES/"
        "MapServer/1/query?where=1%3D1&outFields=*&outSR=4326&maxAllowableOffset=0.002&f=geojson"
    ),
]

_SIGLAS_MAIUSCULAS = {"SIA", "SCIA", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"}
_PREPOSICOES = {"DE", "DA", "DO", "DAS", "DOS", "E"}
_CORRECOES_ORTOGRAFICAS = {
    "AGUA QUENTE": "Água Quente",
    "SOL NASCENTE E POR DO SOL": "Sol Nascente e Pôr do Sol",
}
_lock_gdf = threading.Lock()


def corrigir_nome_ra(bruto: str) -> str:
    """Corrige eventual mojibake UTF-8/Latin-1 e formata o nome oficial da RA em português."""
    texto = bruto.strip()
    if "Ã" in texto or "Â" in texto:
        try:
            reparado = texto.encode("latin-1").decode("utf-8")
            texto = reparado
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

    chave_upper = " ".join(texto.upper().split())
    if chave_upper in _CORRECOES_ORTOGRAFICAS:
        return _CORRECOES_ORTOGRAFICAS[chave_upper]

    def formatar_token(tok: str, idx: int) -> str:
        if "/" in tok:
            return "/".join(formatar_token(sub, idx) for sub in tok.split("/"))
        u = tok.upper()
        if u in _SIGLAS_MAIUSCULAS:
            return u
        if idx > 0 and u in _PREPOSICOES:
            return u.lower()
        return tok.capitalize()

    palavras = chave_upper.split(" ")
    return " ".join(formatar_token(p, i) for i, p in enumerate(palavras))


def normalizar_codigo_ra(codigo_bruto: str, cira: Any) -> str:
    codigo = codigo_bruto.strip().upper()
    if not codigo:
        return f"RA-{cira}"
    if not codigo.startswith("RA-"):
        return f"RA-{codigo}"
    return codigo


def carregar_ras_df(
    pasta_dados: Path,
    agora: datetime,
    *,
    somente_cache: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Retorna `(lista_ras, geojson_df, status_provedor)` e grava `dados/geo/DF.geojson`."""
    with _lock_gdf:
        pasta_cache = pasta_dados / "cache"
        pasta_geo = pasta_dados / "geo"
        pasta_cache.mkdir(parents=True, exist_ok=True)
        pasta_geo.mkdir(parents=True, exist_ok=True)

        arq_cache = pasta_cache / "gdf_ras_df.geojson"
        arq_geo_df = pasta_geo / "DF.geojson"
        agora_iso = agora.isoformat(timespec="seconds")
        bruto: dict[str, Any] | None = None
        erro_msg: str | None = None
        veio_do_cache = False

        if arq_cache.exists():
            try:
                lido = ler_json(arq_cache)
                if isinstance(lido, dict) and isinstance(lido.get("features"), list) and lido["features"]:
                    bruto = lido
                    veio_do_cache = True
            except Exception as exc:
                print(f"[gdf] aviso ao ler cache das RAs do DF: {exc}", file=sys.stderr, flush=True)
                bruto = None

        if bruto is None and not somente_cache:
            for url in URLS_GDF:
                try:
                    resp = buscar_json_http(url, timeout=25.0, tentativas=2)
                    if isinstance(resp, dict) and isinstance(resp.get("features"), list) and resp["features"]:
                        bruto = resp
                        gravar_json_atomico(arq_cache, bruto)
                        erro_msg = None
                        break
                except Exception as exc:
                    erro_msg = str(exc)
                    print(f"[gdf] erro ao consultar GDF: {exc}", file=sys.stderr, flush=True)

        if bruto is None:
            return [], {"type": "FeatureCollection", "features": []}, {
                "id": ID_PROVEDOR,
                "nome": NOME_PROVEDOR,
                "tipo": "geografia",
                "url": URL_BASE,
                "ok": False,
                "atualizado_em": None,
                "pontos": 0,
                "erro": erro_msg or "Malha das RAs do DF indisponível",
            }

        ras: list[dict[str, Any]] = []
        features_limpas: list[dict[str, Any]] = []

        for feat in bruto.get("features", []):
            props = feat.get("properties") or {}
            geom = feat.get("geometry")
            cod = normalizar_codigo_ra(str(props.get("ra_codigo") or ""), props.get("ra_cira"))
            nome = corrigir_nome_ra(str(props.get("ra_nome") or cod))
            centro = centroide_poligono(geom)
            if centro is None:
                continue

            ras.append({
                "id": cod,
                "nome": nome,
                "mesorregiao": "Distrito Federal",
                "lat": centro[0],
                "lon": centro[1],
            })
            features_limpas.append({
                "type": "Feature",
                "properties": {
                    "codarea": cod,
                    "nome": nome,
                    "uf": "DF",
                },
                "geometry": geom,
            })

        geo_df = {"type": "FeatureCollection", "features": features_limpas}
        if not veio_do_cache or not arq_geo_df.exists():
            gravar_json_atomico(arq_geo_df, geo_df)

        ok = len(ras) > 0
        status = {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "geografia",
            "url": URL_BASE,
            "ok": ok,
            "atualizado_em": agora_iso if ok else None,
            "pontos": len(ras),
            "erro": None if ok else "Nenhuma RA processada",
        }
        return ras, geo_df, status
