"""Combinação multi-provedor de clima real conforme regras do Contrato v3 / v3.2."""
from __future__ import annotations

import math
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from io_atomico import gravar_json_atomico, ler_json
from prov_metar import buscar_metar_proximo

_lock_historico = threading.RLock()
_CAMPOS_FONTE = ("temperatura", "umidade", "chuva_mm", "vento_kmh")
_CAMPOS_NUVENS_MOD = (
    "nuvens_cobertura_pct",
    "nuvens_baixas_pct",
    "nuvens_medias_pct",
    "nuvens_altas_pct",
)


def media_vetorial_graus(angulos: Sequence[float | int]) -> int | None:
    """Calcula a média vetorial circular de direções em graus (0..359; ex.: 350° e 10° -> 0°)."""
    validos = [float(a) for a in angulos if a is not None and math.isfinite(float(a))]
    if not validos:
        return None
    soma_cos = sum(math.cos(math.radians(a)) for a in validos)
    soma_sen = sum(math.sin(math.radians(a)) for a in validos)
    if math.hypot(soma_cos, soma_sen) < 1e-9:
        return None
    ang = math.degrees(math.atan2(soma_sen, soma_cos)) % 360.0
    return int(round(ang)) % 360


def carregar_historico_real(pasta_cache: Path) -> dict[str, dict[str, Any]]:
    arq = pasta_cache / "ultimo_clima_real_v3.json"
    with _lock_historico:
        if arq.exists():
            try:
                lido = ler_json(arq)
                if isinstance(lido, dict):
                    return dict(lido)
            except (OSError, ValueError) as exc:
                # Sem isto, um histórico corrompido virava "sem dado" sem ninguém saber o motivo.
                print(f"[clima] histórico {arq.name} ilegível, ignorado: {exc}", file=sys.stderr, flush=True)
        return {}


def salvar_historico_real(pasta_cache: Path, historico: dict[str, dict[str, Any]]) -> None:
    arq = pasta_cache / "ultimo_clima_real_v3.json"
    with _lock_historico:
        atual: dict[str, dict[str, Any]] = {}
        if arq.exists():
            try:
                lido = ler_json(arq)
                if isinstance(lido, dict):
                    atual = lido
            except (OSError, ValueError) as exc:
                print(f"[clima] histórico {arq.name} ilegível, recomeçando vazio: {exc}", file=sys.stderr, flush=True)
                atual = {}
        antes = dict(atual)
        atual.update(historico)
        if atual == antes and arq.exists():
            return  # nada mudou: não regrava o arquivo inteiro
        gravar_json_atomico(arq, atual)


def _resumo_fonte(dados: dict[str, Any]) -> dict[str, Any]:
    return {k: dados.get(k) for k in _CAMPOS_FONTE}


def _vento_vazio() -> dict[str, Any]:
    return {
        "velocidade_kmh": None,
        "rajada_kmh": None,
        "direcao_graus": None,
        "variavel": None,
        "fontes": [],
        "observado": False,
        "horario": None,
    }


def _chuva_vazia() -> dict[str, Any]:
    return {
        "agora_mm": None,
        "janela_min": None,
        "prox_1h_mm": None,
        "dia_mm": None,
        "chovendo": None,
        "fenomeno": None,
        "fontes": [],
        "observado": False,
        "horario": None,
    }


def _nuvens_vazias() -> dict[str, Any]:
    return {
        "cobertura_pct": None,
        "baixas_pct": None,
        "medias_pct": None,
        "altas_pct": None,
        "camadas": [],
        "cavok": None,
        "fontes": [],
        "observado": False,
        "horario": None,
    }


def _clima_vazio() -> dict[str, Any]:
    return {
        "temperatura": None,
        "umidade": None,
        "chuva_mm": None,
        "vento_kmh": None,
        "atualizado_em": None,
        "fontes": [],
        "observado": False,
        "estacao": None,
        "desatualizado": False,
        "por_fonte": {},
        "vento": _vento_vazio(),
        "chuva": _chuva_vazia(),
        "nuvens": _nuvens_vazias(),
    }


def garantir_grupos_v32(clima_antigo: dict[str, Any]) -> dict[str, Any]:
    """Completa entradas antigas de `historico_real` (pré-v3.2) sem inventar valores."""
    copia = dict(clima_antigo)
    pf = copia.get("por_fonte") if isinstance(copia.get("por_fonte"), dict) else {}

    if not isinstance(copia.get("vento"), dict):
        vel = copia.get("vento_kmh")
        obs_v = bool(copia.get("observado")) and vel is not None
        fontes_v: list[str] = []
        if vel is not None:
            if obs_v:
                fontes_v = ["metar"]
            else:
                fontes_v = [
                    fid for fid in ("open-meteo", "met-norway")
                    if isinstance(pf.get(fid), dict) and pf[fid].get("vento_kmh") is not None
                ] or list(copia.get("fontes") or [])
        copia["vento"] = {
            "velocidade_kmh": vel,
            "rajada_kmh": None,
            "direcao_graus": None,
            "variavel": None,
            "fontes": fontes_v,
            "observado": obs_v,
            "horario": copia.get("atualizado_em") if fontes_v else None,
        }
    else:
        copia["vento"] = dict(copia["vento"])

    if not isinstance(copia.get("chuva"), dict):
        dia = copia.get("chuva_mm")
        tem_om = dia is not None
        copia["chuva"] = {
            "agora_mm": None,
            "janela_min": None,
            "prox_1h_mm": None,
            "dia_mm": dia,
            "chovendo": None,
            "fenomeno": None,
            "fontes": ["open-meteo"] if tem_om else [],
            "observado": False,
            "horario": copia.get("atualizado_em") if tem_om else None,
        }
    else:
        copia["chuva"] = dict(copia["chuva"])

    if not isinstance(copia.get("nuvens"), dict):
        copia["nuvens"] = _nuvens_vazias()
    else:
        nuv = dict(copia["nuvens"])
        nuv["camadas"] = [dict(c) for c in (nuv.get("camadas") or [])]
        copia["nuvens"] = nuv

    return copia


def _montar_grupo_vento(
    om: dict[str, Any] | None,
    mn: dict[str, Any] | None,
    dados_m: dict[str, Any] | None,
) -> dict[str, Any]:
    modelos: list[tuple[str, dict[str, Any]]] = []
    if om is not None:
        modelos.append(("open-meteo", om))
    if mn is not None:
        modelos.append(("met-norway", mn))

    tem_vento_metar = dados_m is not None and (
        dados_m.get("vento_kmh") is not None
        or dados_m.get("direcao_graus") is not None
        or dados_m.get("variavel") is True
    )
    if tem_vento_metar and dados_m is not None:
        velocidade = dados_m.get("vento_kmh")
        direcao = dados_m.get("direcao_graus")
        variavel = dados_m.get("variavel")
        fontes_v = ["metar"]

        if dados_m.get("rajada_kmh") is not None:
            rajada = dados_m["rajada_kmh"]
        else:
            rajadas_mod = [
                (pid, float(d["rajada_kmh"]))
                for pid, d in modelos
                if d.get("rajada_kmh") is not None
            ]
            if rajadas_mod:
                rajada = round(sum(v for _, v in rajadas_mod) / len(rajadas_mod), 1)
                fontes_v.extend(pid for pid, _ in rajadas_mod)
            else:
                rajada = None

        horario = dados_m.get("atualizado_em") or next(
            (d.get("atualizado_em") for _, d in modelos if d.get("atualizado_em")),
            None,
        )
        return {
            "velocidade_kmh": velocidade,
            "rajada_kmh": rajada,
            "direcao_graus": direcao,
            "variavel": variavel,
            "fontes": fontes_v,
            "observado": True,
            "horario": horario,
        }

    mods_vento = [
        (pid, d)
        for pid, d in modelos
        if d.get("vento_kmh") is not None
        or d.get("rajada_kmh") is not None
        or d.get("direcao_graus") is not None
    ]
    if not mods_vento:
        return _vento_vazio()

    vels = [float(d["vento_kmh"]) for _, d in mods_vento if d.get("vento_kmh") is not None]
    rajs = [float(d["rajada_kmh"]) for _, d in mods_vento if d.get("rajada_kmh") is not None]
    # Com vento parado (0 km/h) a direção do modelo não significa nada e não pode anular a outra.
    dirs = [
        float(d["direcao_graus"])
        for _, d in mods_vento
        if d.get("direcao_graus") is not None
        and (d.get("vento_kmh") is None or float(d["vento_kmh"]) > 0.0)
    ]

    velocidade = round(sum(vels) / len(vels), 1) if vels else None
    rajada = round(sum(rajs) / len(rajs), 1) if rajs else None
    direcao = media_vetorial_graus(dirs)
    variavel = False if (vels or dirs) else None
    fontes_v = [pid for pid, _ in mods_vento]
    horario = next((d.get("atualizado_em") for _, d in mods_vento if d.get("atualizado_em")), None)

    return {
        "velocidade_kmh": velocidade,
        "rajada_kmh": rajada,
        "direcao_graus": direcao,
        "variavel": variavel,
        "fontes": fontes_v,
        "observado": False,
        "horario": horario,
    }


def _montar_grupo_chuva(
    om: dict[str, Any] | None,
    mn: dict[str, Any] | None,
    dados_m: dict[str, Any] | None,
) -> dict[str, Any]:
    agora_mm = om.get("agora_mm") if om is not None else None
    janela_min = om.get("janela_min") if (om is not None and agora_mm is not None) else None
    dia_mm = om.get("chuva_mm") if om is not None else None
    prox_1h_mm = mn.get("prox_1h_mm") if mn is not None else None

    chovendo = dados_m.get("chovendo") if dados_m is not None else None
    fenomeno = dados_m.get("fenomeno") if dados_m is not None else None
    # No contrato v3.2, `observado` em `chuva` descreve apenas `chovendo`/`fenomeno` (do METAR).
    observado = chovendo is not None

    fontes_c: list[str] = []
    horarios_cand: list[str | None] = []
    if agora_mm is not None or dia_mm is not None:
        fontes_c.append("open-meteo")
        if om is not None:
            horarios_cand.append(om.get("atualizado_em"))
    if prox_1h_mm is not None:
        fontes_c.append("met-norway")
        if mn is not None:
            horarios_cand.append(mn.get("atualizado_em"))
    if observado:
        fontes_c.append("metar")
        if dados_m is not None:
            horarios_cand.append(dados_m.get("atualizado_em"))

    if not fontes_c:
        return _chuva_vazia()

    horario = next((h for h in horarios_cand if h), None)
    return {
        "agora_mm": agora_mm,
        "janela_min": janela_min,
        "prox_1h_mm": prox_1h_mm,
        "dia_mm": dia_mm,
        "chovendo": chovendo,
        "fenomeno": fenomeno,
        "fontes": fontes_c,
        "observado": observado,
        "horario": horario,
    }


def _montar_grupo_nuvens(
    om: dict[str, Any] | None,
    mn: dict[str, Any] | None,
    dados_m: dict[str, Any] | None,
) -> dict[str, Any]:
    modelos: list[tuple[str, dict[str, Any]]] = []
    if om is not None and any(om.get(k) is not None for k in _CAMPOS_NUVENS_MOD):
        modelos.append(("open-meteo", om))
    if mn is not None and any(mn.get(k) is not None for k in _CAMPOS_NUVENS_MOD):
        modelos.append(("met-norway", mn))

    def _media_pct(campo: str) -> int | None:
        vals = [float(d[campo]) for _, d in modelos if d.get(campo) is not None]
        if not vals:
            return None
        return int(round(min(100.0, max(0.0, sum(vals) / len(vals)))))

    # Percentuais vêm exclusivamente da média dos modelos; CAVOK e camadas METAR nunca viram %.
    cobertura_pct = _media_pct("nuvens_cobertura_pct")
    baixas_pct = _media_pct("nuvens_baixas_pct")
    medias_pct = _media_pct("nuvens_medias_pct")
    altas_pct = _media_pct("nuvens_altas_pct")

    tem_metar_nuvens = dados_m is not None and dados_m.get("cavok") is not None
    if tem_metar_nuvens and dados_m is not None:
        camadas = [dict(c) for c in (dados_m.get("camadas_nuvens") or [])]
        cavok: bool | None = bool(dados_m["cavok"])
    else:
        camadas = []
        cavok = None

    fontes_n = [pid for pid, _ in modelos]
    if tem_metar_nuvens:
        fontes_n.append("metar")

    if not fontes_n:
        return _nuvens_vazias()

    # Percentuais de cobertura são de modelo (observado=False quando há modelo); True só se apenas METAR respondeu.
    observado = bool(tem_metar_nuvens and not modelos)
    horario = next(
        (d.get("atualizado_em") for _, d in modelos if d.get("atualizado_em")),
        dados_m.get("atualizado_em") if (tem_metar_nuvens and dados_m is not None) else None,
    )

    return {
        "cobertura_pct": cobertura_pct,
        "baixas_pct": baixas_pct,
        "medias_pct": medias_pct,
        "altas_pct": altas_pct,
        "camadas": camadas,
        "cavok": cavok,
        "fontes": fontes_n,
        "observado": observado,
        "horario": horario,
    }


def combinar_clima_ponto(
    ponto: dict[str, Any],
    *,
    por_om: dict[str, dict[str, Any]],
    por_met: dict[str, dict[str, Any]],
    observacoes_metar: list[dict[str, Any]],
    historico_real: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Combina METAR (<= 25 km), Open-Meteo e MET Norway para um único ponto geográfico."""
    chave = ponto["chave"]
    lat = float(ponto["lat"])
    lon = float(ponto["lon"])

    om = por_om.get(chave)
    mn = por_met.get(chave)
    par_metar = buscar_metar_proximo(lat, lon, observacoes_metar)
    dados_m = par_metar[0] if par_metar is not None else None

    por_fonte: dict[str, dict[str, Any]] = {}
    if om is not None:
        por_fonte["open-meteo"] = _resumo_fonte(om)
    if mn is not None:
        por_fonte["met-norway"] = _resumo_fonte(mn)
    if dados_m is not None:
        por_fonte["metar"] = _resumo_fonte(dados_m)

    # Sem dado real novo: reaproveita último valor real com desatualizado=True, ou null se nunca houve
    if not por_fonte:
        anterior = historico_real.get(chave)
        if isinstance(anterior, dict) and anterior.get("fontes"):
            copia = garantir_grupos_v32(anterior)
            copia["desatualizado"] = True
            return copia
        return _clima_vazio()

    chuva_mm = om.get("chuva_mm") if om is not None else None

    if par_metar is not None and dados_m is not None:
        estacao_m = par_metar[1]
        temperatura = dados_m.get("temperatura")
        umidade = dados_m.get("umidade")
        vento_kmh = dados_m.get("vento_kmh")
        observado = True
        estacao = estacao_m
        fontes_usadas = ["metar"]
        if om is not None and chuva_mm is not None:
            fontes_usadas.append("open-meteo")
        atualizado_em = dados_m.get("atualizado_em") or (om or mn or {}).get("atualizado_em")
    else:
        observado = False
        estacao = None
        modelos: list[tuple[str, dict[str, Any]]] = []
        if om is not None:
            modelos.append(("open-meteo", om))
        if mn is not None:
            modelos.append(("met-norway", mn))

        temps = [float(d["temperatura"]) for _, d in modelos if d.get("temperatura") is not None]
        umids = [float(d["umidade"]) for _, d in modelos if d.get("umidade") is not None]
        ventos = [float(d["vento_kmh"]) for _, d in modelos if d.get("vento_kmh") is not None]

        temperatura = round(sum(temps) / len(temps), 1) if temps else None
        umidade = int(round(sum(umids) / len(umids))) if umids else None
        vento_kmh = round(sum(ventos) / len(ventos), 1) if ventos else None
        fontes_usadas = [pid for pid, _ in modelos]
        atualizado_em = (om or mn or {}).get("atualizado_em")

    grupo_vento = _montar_grupo_vento(om, mn, dados_m)
    grupo_chuva = _montar_grupo_chuva(om, mn, dados_m)
    grupo_nuvens = _montar_grupo_nuvens(om, mn, dados_m)

    combinado = {
        "temperatura": temperatura,
        "umidade": umidade,
        "chuva_mm": chuva_mm,
        "vento_kmh": vento_kmh,
        "atualizado_em": atualizado_em,
        "fontes": fontes_usadas,
        "observado": observado,
        "estacao": estacao,
        "desatualizado": False,
        "por_fonte": por_fonte,
        "vento": grupo_vento,
        "chuva": grupo_chuva,
        "nuvens": grupo_nuvens,
    }
    historico_real[chave] = dict(combinado)
    return combinado
