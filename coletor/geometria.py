"""Cálculos geométricos puros: centroide ponderado por área de polígonos e distância Haversine."""
from __future__ import annotations

import math
from typing import Any

RAIO_TERRA_KM = 6371.0088


def distancia_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância geodésica Haversine em quilômetros entre dois pares (lat, lon)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * RAIO_TERRA_KM * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _centroide_anel(anel: list[list[float]]) -> tuple[float, float, float]:
    """Retorna (area_abs, cx_lon, cy_lat) de um anel fechado pela fórmula de Shoelace."""
    n = len(anel)
    if n < 3:
        return 0.0, 0.0, 0.0

    area2 = 0.0
    cx6 = 0.0
    cy6 = 0.0
    for i in range(n):
        x0, y0 = float(anel[i][0]), float(anel[i][1])
        x1, y1 = float(anel[(i + 1) % n][0]), float(anel[(i + 1) % n][1])
        cruz = x0 * y1 - x1 * y0
        area2 += cruz
        cx6 += (x0 + x1) * cruz
        cy6 += (y0 + y1) * cruz

    if abs(area2) < 1e-12:
        lons = [float(p[0]) for p in anel]
        lats = [float(p[1]) for p in anel]
        return 0.0, sum(lons) / len(lons), sum(lats) / len(lats)

    cx = cx6 / (3.0 * area2)
    cy = cy6 / (3.0 * area2)
    return abs(area2) * 0.5, cx, cy


def centroide_poligono(geometria: dict[str, Any] | None) -> tuple[float, float] | None:
    """Calcula (lat, lon) do centroide real ponderado pela área de Polygon ou MultiPolygon."""
    if not isinstance(geometria, dict):
        return None
    tipo = geometria.get("type")
    coords = geometria.get("coordinates")
    if not isinstance(coords, list) or not coords:
        return None

    poligonos: list[Any]
    if tipo == "Polygon":
        poligonos = [coords]
    elif tipo == "MultiPolygon":
        poligonos = coords
    else:
        return None

    soma_area = 0.0
    soma_lon = 0.0
    soma_lat = 0.0
    fallback_lons: list[float] = []
    fallback_lats: list[float] = []

    for poli in poligonos:
        if not isinstance(poli, list) or not poli:
            continue
        exterior = poli[0]
        if not isinstance(exterior, list) or not exterior:
            continue
        area, cx_lon, cy_lat = _centroide_anel(exterior)
        if area > 0.0:
            soma_area += area
            soma_lon += cx_lon * area
            soma_lat += cy_lat * area
        else:
            fallback_lons.append(cx_lon)
            fallback_lats.append(cy_lat)

        for idx_buraco in range(1, len(poli)):
            buraco = poli[idx_buraco]
            if isinstance(buraco, list) and len(buraco) >= 3:
                area_b, bx_lon, by_lat = _centroide_anel(buraco)
                if area_b > 0.0 and soma_area > area_b:
                    soma_area -= area_b
                    soma_lon -= bx_lon * area_b
                    soma_lat -= by_lat * area_b

    if soma_area > 1e-12:
        return (round(soma_lat / soma_area, 4), round(soma_lon / soma_area, 4))
    if fallback_lats and fallback_lons:
        return (
            round(sum(fallback_lats) / len(fallback_lats), 4),
            round(sum(fallback_lons) / len(fallback_lons), 4),
        )
    return None
