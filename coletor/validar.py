"""Validador rigoroso do Contrato v3 / v3.2 para `snapshot.json`, `geo/*.geojson`, `orcamento.json` e `municipios/*.json`."""
from __future__ import annotations

import argparse
import email.message
import math
import re
import sys
import tempfile
import urllib.error
from datetime import date, datetime
from pathlib import Path
from typing import Any

PASTA_COLETOR = Path(__file__).resolve().parent
RAIZ_PROJETO = PASTA_COLETOR.parent
PASTA_DADOS = RAIZ_PROJETO / "dados"

if str(PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(PASTA_COLETOR))

from analise import ORDEM_NIVEL, avaliar_leitura, chave_alfabetica_pt, montar_snapshot_v3  # noqa: E402
from clima import combinar_clima_ponto, garantir_grupos_v32, media_vetorial_graus  # noqa: E402
from io_atomico import extrair_retry_after_seg, ler_json  # noqa: E402
from previsao_calculo import MIN_HORAS_PERIODO, PERIODOS_HOJE, resolver_fuso  # noqa: E402
from prov_met_norway import normalizar_dados_met  # noqa: E402
from prov_metar import (  # noqa: E402
    COBERTURAS_CAMADA_VALIDAS,
    converter_pes_para_metros,
    extrair_nuvens_metar,
    interpretar_direcao_metar,
    interpretar_wx_metar,
    normalizar_obs_metar,
)
from prov_open_meteo import (  # noqa: E402
    TOTAL_VARIAVEIS,
    LimitadorOpenMeteo,
    calcular_custo_orcamento,
    coletar_open_meteo,
    ler_orcamento,
    normalizar_dados_om,
    peso_por_coordenada_om,
)

NIVEIS_VALIDOS = {"amarelo", "laranja", "vermelho"}
TIPOS_VALIDOS = {"calor", "seca", "chuva", "vento"}
FONTES_CONHECIDAS = {"open-meteo", "met-norway", "metar"}
GRUPOS_V32 = ("vento", "chuva", "nuvens")
# Só arquivo de município gerado antes disto pode estar no formato antigo (sem os grupos v3.2).
CORTE_FORMATO_V32 = datetime.fromisoformat("2026-11-30T11:45:00-03:00")


def _eh_num_ou_null(v: Any) -> bool:
    return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v))


def _eh_num_nao_neg_ou_null(v: Any) -> bool:
    return v is None or (
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and float(v) >= 0.0
    )


def _eh_int_ou_null(v: Any) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool))


def _eh_bool_ou_null(v: Any) -> bool:
    return v is None or isinstance(v, bool)


def _eh_iso_ou_null(v: Any) -> bool:
    return v is None or (isinstance(v, str) and "T" in v and (v.endswith("Z") or "+" in v[10:] or "-" in v[10:]))


def _validar_vento_v32(vento: Any, clima: dict[str, Any], contexto: str) -> None:
    assert isinstance(vento, dict), f"{contexto}: vento deve ser dict"
    chaves_esp = {
        "velocidade_kmh", "rajada_kmh", "direcao_graus", "variavel",
        "fontes", "observado", "horario",
    }
    assert set(vento.keys()) == chaves_esp, f"{contexto}: chaves de vento inválidas {set(vento.keys())}"
    assert _eh_num_nao_neg_ou_null(vento["velocidade_kmh"])
    assert _eh_num_nao_neg_ou_null(vento["rajada_kmh"])
    assert _eh_int_ou_null(vento["direcao_graus"])
    if vento["direcao_graus"] is not None:
        assert 0 <= vento["direcao_graus"] < 360, f"{contexto}: direcao_graus fora de 0..359: {vento['direcao_graus']}"
    assert _eh_bool_ou_null(vento["variavel"])
    if vento["variavel"] is True:
        assert vento["direcao_graus"] is None, f"{contexto}: variavel=True exige direcao_graus=None"
    assert isinstance(vento["fontes"], list) and all(f in FONTES_CONHECIDAS for f in vento["fontes"])
    assert isinstance(vento["observado"], bool)
    assert _eh_iso_ou_null(vento["horario"])
    if vento["observado"] and not clima["desatualizado"]:
        assert "metar" in vento["fontes"], f"{contexto}: vento observado exige metar em fontes"
    if vento["fontes"] and not clima["desatualizado"]:
        assert vento["horario"] is not None, f"{contexto}: vento com fontes exige horario do provedor"


def _validar_chuva_v32(chuva: Any, clima: dict[str, Any], contexto: str) -> None:
    assert isinstance(chuva, dict), f"{contexto}: chuva deve ser dict"
    chaves_esp = {
        "agora_mm", "janela_min", "prox_1h_mm", "dia_mm",
        "chovendo", "fenomeno", "fontes", "observado", "horario",
    }
    assert set(chuva.keys()) == chaves_esp, f"{contexto}: chaves de chuva inválidas {set(chuva.keys())}"
    assert _eh_num_nao_neg_ou_null(chuva["agora_mm"])
    assert _eh_int_ou_null(chuva["janela_min"])
    if chuva["janela_min"] is not None:
        assert chuva["janela_min"] > 0
    assert _eh_num_nao_neg_ou_null(chuva["prox_1h_mm"])
    assert _eh_num_nao_neg_ou_null(chuva["dia_mm"])
    assert chuva["dia_mm"] == clima["chuva_mm"], (
        f"{contexto}: chuva.dia_mm ({chuva['dia_mm']}) != clima.chuva_mm ({clima['chuva_mm']})"
    )
    assert _eh_bool_ou_null(chuva["chovendo"])
    assert chuva["fenomeno"] is None or (isinstance(chuva["fenomeno"], str) and len(chuva["fenomeno"]) > 0)
    assert isinstance(chuva["fontes"], list) and all(f in FONTES_CONHECIDAS for f in chuva["fontes"])
    assert isinstance(chuva["observado"], bool)
    assert _eh_iso_ou_null(chuva["horario"])

    if clima["estacao"] is None and not clima["desatualizado"]:
        assert chuva["chovendo"] is None and chuva["fenomeno"] is None, (
            f"{contexto}: sem METAR próximo chovendo/fenomeno devem ser null"
        )
        assert chuva["observado"] is False, f"{contexto}: sem METAR próximo chuva.observado deve ser False"
    if chuva["observado"] and not clima["desatualizado"]:
        assert chuva["chovendo"] is not None and "metar" in chuva["fontes"], (
            f"{contexto}: chuva.observado=True exige chovendo do METAR"
        )
    if chuva["fontes"] and not clima["desatualizado"]:
        assert chuva["horario"] is not None, f"{contexto}: chuva com fontes exige horario do provedor"


def _validar_nuvens_v32(nuvens: Any, clima: dict[str, Any], contexto: str) -> None:
    assert isinstance(nuvens, dict), f"{contexto}: nuvens deve ser dict"
    chaves_esp = {
        "cobertura_pct", "baixas_pct", "medias_pct", "altas_pct",
        "camadas", "cavok", "fontes", "observado", "horario",
    }
    assert set(nuvens.keys()) == chaves_esp, f"{contexto}: chaves de nuvens inválidas {set(nuvens.keys())}"
    for k_pct in ("cobertura_pct", "baixas_pct", "medias_pct", "altas_pct"):
        v = nuvens[k_pct]
        assert _eh_int_ou_null(v), f"{contexto}: {k_pct} deve ser int ou null, achou {v!r}"
        if v is not None:
            assert 0 <= v <= 100, f"{contexto}: {k_pct} fora de 0..100: {v}"

    assert isinstance(nuvens["camadas"], list), f"{contexto}: camadas deve ser list"
    for idx, cam in enumerate(nuvens["camadas"]):
        assert isinstance(cam, dict), f"{contexto}: camada[{idx}] deve ser dict"
        assert set(cam.keys()) == {"cobertura", "base_m"}, f"{contexto}: chaves camada[{idx}] inválidas"
        assert cam["cobertura"] in COBERTURAS_CAMADA_VALIDAS, f"{contexto}: cobertura inválida {cam['cobertura']}"
        assert _eh_int_ou_null(cam["base_m"])
        if cam["base_m"] is not None:
            assert cam["base_m"] >= 0

    assert _eh_bool_ou_null(nuvens["cavok"])
    if nuvens["cavok"] is True:
        assert nuvens["camadas"] == [], f"{contexto}: cavok=True exige camadas=[]"

    assert isinstance(nuvens["fontes"], list) and all(f in FONTES_CONHECIDAS for f in nuvens["fontes"])
    assert isinstance(nuvens["observado"], bool)
    assert _eh_iso_ou_null(nuvens["horario"])
    if nuvens["fontes"] and not clima["desatualizado"]:
        assert nuvens["horario"] is not None, f"{contexto}: nuvens com fontes exige horario do provedor"


def eh_municipios_formato_antigo(pacote: dict[str, Any]) -> bool:
    """Antigo = gerado antes do corte E nenhum item com grupo v3.2. Misto, ou novo sem grupos, é erro."""
    try:
        anterior_ao_corte = datetime.fromisoformat(pacote["gerado_em"]) < CORTE_FORMATO_V32
    except (KeyError, TypeError, ValueError):
        return False
    return anterior_ao_corte and not any(
        g in (m.get("clima") or {}) for m in pacote.get("municipios", []) for g in GRUPOS_V32
    )


def _validar_clima_v3(clima: Any, contexto: str, *, formato_antigo: bool = False) -> None:
    assert isinstance(clima, dict), f"{contexto}: clima deve ser dict"
    chaves_esp = {
        "temperatura", "umidade", "chuva_mm", "vento_kmh", "atualizado_em",
        "fontes", "observado", "estacao", "desatualizado", "por_fonte",
        "vento", "chuva", "nuvens",
    }
    if formato_antigo:
        chaves_esp -= set(GRUPOS_V32)
    assert set(clima.keys()) == chaves_esp, f"{contexto}: chaves de clima inválidas {set(clima.keys())}"
    assert _eh_num_ou_null(clima["temperatura"])
    assert clima["umidade"] is None or (isinstance(clima["umidade"], int) and not isinstance(clima["umidade"], bool))
    assert _eh_num_ou_null(clima["chuva_mm"])
    assert _eh_num_ou_null(clima["vento_kmh"])
    assert clima["atualizado_em"] is None or (isinstance(clima["atualizado_em"], str) and "T" in clima["atualizado_em"])
    assert isinstance(clima["fontes"], list) and all(f in FONTES_CONHECIDAS for f in clima["fontes"])
    assert isinstance(clima["observado"], bool)
    assert isinstance(clima["desatualizado"], bool)

    est = clima["estacao"]
    if clima["observado"] and not clima["desatualizado"]:
        assert isinstance(est, dict), f"{contexto}: observado=True exige estacao"
        assert set(est.keys()) == {"icao", "nome", "distancia_km"}
        assert est["distancia_km"] <= 25.0
        assert "metar" in clima["fontes"]
    else:
        assert est is None or isinstance(est, dict)

    pf = clima["por_fonte"]
    assert isinstance(pf, dict), f"{contexto}: por_fonte deve ser dict"
    for fid, dados_f in pf.items():
        assert fid in FONTES_CONHECIDAS, f"{contexto}: provedor desconhecido em por_fonte: {fid}"
        assert set(dados_f.keys()) == {"temperatura", "umidade", "chuva_mm", "vento_kmh"}

    if formato_antigo:
        return
    _validar_vento_v32(clima["vento"], clima, contexto)
    _validar_chuva_v32(clima["chuva"], clima, contexto)
    _validar_nuvens_v32(clima["nuvens"], clima, contexto)


def _validar_alerta(alerta: Any, contexto: str) -> None:
    assert isinstance(alerta, dict), f"{contexto}: alerta deve ser dict"
    assert set(alerta.keys()) == {"uf", "mesorregiao", "tipo", "nivel", "mensagem"}
    assert isinstance(alerta["uf"], str) and len(alerta["uf"]) == 2
    assert alerta["mesorregiao"] is None or isinstance(alerta["mesorregiao"], str)
    assert alerta["tipo"] in TIPOS_VALIDOS
    assert alerta["nivel"] in NIVEIS_VALIDOS
    assert isinstance(alerta["mensagem"], str) and len(alerta["mensagem"]) > 5


def validar_regras_unitarias_v32() -> dict[str, Any]:
    """Executa bateria determinística das regras v3.2 (vetorial, VRB, CAVOK, pés->m, sem rajada, cache antigo)."""
    # 1. Média vetorial de direção (nunca aritmética: 350° e 10° -> 0°, não 180°)
    assert media_vetorial_graus([350, 10]) == 0, "350° e 10° deve dar 0°"
    assert media_vetorial_graus([355, 15]) == 5
    assert media_vetorial_graus([270, 0]) == 315
    assert media_vetorial_graus([90, 270]) is None
    assert media_vetorial_graus([]) is None

    # 2. METAR: VRB, calmo 00000KT, norte 360°, pés -> metros e wxString
    assert interpretar_direcao_metar("VRB", 5) == (None, True)
    assert interpretar_direcao_metar(0, 0) == (None, False)
    assert interpretar_direcao_metar(360, 5) == (0, False)
    assert interpretar_direcao_metar(110, 7) == (110, False)

    assert converter_pes_para_metros(1400) == 427
    assert converter_pes_para_metros(700) == 213
    assert converter_pes_para_metros(2500) == 762
    assert converter_pes_para_metros(None) is None

    assert interpretar_wx_metar("-RA") == (True, "-RA")
    assert interpretar_wx_metar("TSRA") == (True, "TSRA")
    assert interpretar_wx_metar("BR FU") == (False, "BR FU")
    assert interpretar_wx_metar("VCSH") == (False, "VCSH")
    assert interpretar_wx_metar(None) == (False, None)

    # 3. CAVOK: cavok=True, camadas=[], e NUNCA força cobertura_pct a 0%
    cam_cavok, eh_cavok = extrair_nuvens_metar({
        "rawOb": "METAR SBBR 301300Z 09007KT CAVOK 28/18 Q1023",
        "clouds": [],
    })
    assert eh_cavok is True and cam_cavok == []

    cam_bkn, eh_cavok_bkn = extrair_nuvens_metar({
        "rawOb": "METAR SBSP 301300Z 11005KT 9999 BKN014 OVC040 21/18 Q1021",
        "clouds": [{"cover": "OVC", "base": 4000}, {"cover": "BKN", "base": 1400}],
    })
    assert eh_cavok_bkn is False
    assert cam_bkn == [{"cobertura": "BKN", "base_m": 427}, {"cobertura": "OVC", "base_m": 1219}]

    # 4. Combinação: METAR sem rajada -> rajada do modelo com fonte listada; CAVOK não vira 0%
    ponto_sp = {"chave": "cap:SP", "uf": "SP", "lat": -23.55, "lon": -46.63}
    om_sp = {
        "temperatura": 20.9, "umidade": 86, "chuva_mm": 12.1, "vento_kmh": 7.5,
        "agora_mm": 0.2, "janela_min": 15, "rajada_kmh": 20.9, "direcao_graus": 350,
        "nuvens_cobertura_pct": 80.0, "nuvens_baixas_pct": 0.0,
        "nuvens_medias_pct": 10.0, "nuvens_altas_pct": 80.0,
        "atualizado_em": "2026-11-30T10:45:00-03:00",
    }
    mn_sp = {
        "temperatura": 21.6, "umidade": 82, "chuva_mm": None, "vento_kmh": 10.1,
        "rajada_kmh": None, "direcao_graus": 10, "prox_1h_mm": 0.5,
        "nuvens_cobertura_pct": 90.0, "nuvens_baixas_pct": 0.0,
        "nuvens_medias_pct": 20.0, "nuvens_altas_pct": 90.0,
        "atualizado_em": "2026-11-30T11:00:00-03:00",
    }
    obs_metar_sem_rajada_cavok = [{
        "icao": "SBSP", "nome": "São Paulo/Congonhas", "lat": -23.6261, "lon": -46.6564,
        "obs_ts": 1796043600.0, "atualizado_em": "2026-11-30T10:00:00-03:00",
        "temperatura": 21.0, "umidade": 84, "chuva_mm": None, "vento_kmh": 9.3,
        "rajada_kmh": None, "direcao_graus": None, "variavel": True,
        "chovendo": False, "fenomeno": None, "camadas_nuvens": [], "cavok": True,
    }]
    hist: dict[str, dict[str, Any]] = {}
    comb_metar = combinar_clima_ponto(
        ponto_sp,
        por_om={"cap:SP": om_sp},
        por_met={"cap:SP": mn_sp},
        observacoes_metar=obs_metar_sem_rajada_cavok,
        historico_real=hist,
    )
    _validar_clima_v3(comb_metar, "unit:metar_vrb_cavok_sem_rajada")
    assert comb_metar["vento"]["velocidade_kmh"] == 9.3
    assert comb_metar["vento"]["rajada_kmh"] == 20.9
    assert comb_metar["vento"]["direcao_graus"] is None and comb_metar["vento"]["variavel"] is True
    assert comb_metar["vento"]["fontes"] == ["metar", "open-meteo"]
    assert comb_metar["vento"]["observado"] is True
    assert comb_metar["vento"]["horario"] == "2026-11-30T10:00:00-03:00"
    assert comb_metar["nuvens"]["cavok"] is True and comb_metar["nuvens"]["camadas"] == []
    assert comb_metar["nuvens"]["cobertura_pct"] == 85, "CAVOK não pode zerar cobertura_pct dos modelos"
    assert comb_metar["nuvens"]["altas_pct"] == 85
    assert comb_metar["chuva"]["chovendo"] is False and comb_metar["chuva"]["observado"] is True

    # Sem modelos + METAR CAVOK -> cobertura_pct permanece None (nunca 0%)
    comb_so_cavok = combinar_clima_ponto(
        ponto_sp,
        por_om={},
        por_met={},
        observacoes_metar=obs_metar_sem_rajada_cavok,
        historico_real={},
    )
    _validar_clima_v3(comb_so_cavok, "unit:so_metar_cavok")
    assert comb_so_cavok["nuvens"]["cavok"] is True
    assert comb_so_cavok["nuvens"]["cobertura_pct"] is None

    # Sem METAR -> média vetorial dos modelos (350° e 10° -> 0°) e chovendo/fenomeno = None
    comb_modelos = combinar_clima_ponto(
        ponto_sp,
        por_om={"cap:SP": om_sp},
        por_met={"cap:SP": mn_sp},
        observacoes_metar=[],
        historico_real={},
    )
    _validar_clima_v3(comb_modelos, "unit:modelos_350_10")
    assert comb_modelos["vento"]["direcao_graus"] == 0
    assert comb_modelos["vento"]["variavel"] is False
    assert comb_modelos["vento"]["observado"] is False
    assert comb_modelos["chuva"]["chovendo"] is None and comb_modelos["chuva"]["fenomeno"] is None
    assert comb_modelos["chuva"]["observado"] is False

    # 5. Caches antigos pré-v3.2 (sem campos novos): nunca quebram, preenchem null
    om_legado = normalizar_dados_om({
        "temperatura": 25.0, "umidade": 60, "chuva_mm": 1.2, "vento_kmh": 10.0,
        "atualizado_em": "2026-11-28T09:30:00-03:00",
    })
    met_legado = normalizar_dados_met({
        "temperatura": 26.0, "umidade": 58, "chuva_mm": None, "vento_kmh": 12.0,
        "atualizado_em": "2026-11-28T10:00:00-03:00",
    })
    obs_legada = normalizar_obs_metar({
        "icao": "SBSP", "nome": "Congonhas", "lat": -23.62, "lon": -46.65,
        "obs_ts": 1795870000.0, "atualizado_em": "2026-11-28T09:00:00-03:00",
        "temperatura": 24.0, "umidade": 65, "chuva_mm": None, "vento_kmh": 11.1,
    })
    comb_legado = combinar_clima_ponto(
        ponto_sp,
        por_om={"cap:SP": om_legado},
        por_met={"cap:SP": met_legado},
        observacoes_metar=[obs_legada],
        historico_real={},
    )
    _validar_clima_v3(comb_legado, "unit:cache_legado")
    hist_antigo_v3 = {
        "cap:SP": {
            "temperatura": 24.0, "umidade": 65, "chuva_mm": 1.2, "vento_kmh": 11.1,
            "atualizado_em": "2026-11-28T09:00:00-03:00",
            "fontes": ["metar", "open-meteo"], "observado": True,
            "estacao": {"icao": "SBSP", "nome": "Congonhas", "distancia_km": 8.2},
            "desatualizado": False,
            "por_fonte": {"metar": {"temperatura": 24.0, "umidade": 65, "chuva_mm": None, "vento_kmh": 11.1}},
        }
    }
    comb_hist_legado = combinar_clima_ponto(
        ponto_sp, por_om={}, por_met={}, observacoes_metar=[], historico_real=hist_antigo_v3
    )
    assert comb_hist_legado["desatualizado"] is True
    _validar_clima_v3(comb_hist_legado, "unit:historico_legado")
    assert garantir_grupos_v32(hist_antigo_v3["cap:SP"])["vento"]["velocidade_kmh"] == 11.1

    # 6. Peso do orçamento Open-Meteo (> 10 variáveis) + retentativa seletiva e Retry-After (mock isolado)
    assert TOTAL_VARIAVEIS == 11
    assert abs(peso_por_coordenada_om() - 1.1) < 1e-9
    assert calcular_custo_orcamento(164) == 181
    assert calcular_custo_orcamento(10, num_variaveis=10) == 10

    hdrs_429 = email.message.Message()
    hdrs_429["Retry-After"] = "2"
    erro_429 = urllib.error.HTTPError("https://api.open-meteo.com/v1/forecast", 429, "Too Many Requests", hdrs_429, None)
    assert extrair_retry_after_seg(erro_429) == 2.0

    with tempfile.TemporaryDirectory() as tmp_dir:
        pasta_tmp_cache = Path(tmp_dir)
        agora_teste = datetime.now().astimezone()
        pts_mock = [
            {"chave": f"m:{i}", "uf": "BA", "lat": -12.0 - i * 0.01, "lon": -38.0}
            for i in range(60)
        ]
        chamadas_mock: list[list[str]] = []

        def _mock_lote(lote: list[dict[str, Any]], _tz: str) -> dict[str, dict[str, Any]]:
            chaves_l = [p["chave"] for p in lote]
            chamadas_mock.append(chaves_l)
            # Simula falha HTTP 429 apenas na 1ª tentativa do 2º lote (10 coordenadas: m:50..m:59)
            if len(lote) == 10 and len(chamadas_mock) <= 2:
                h = email.message.Message()
                h["Retry-After"] = "0.05"
                raise urllib.error.HTTPError(
                    "https://api.open-meteo.com/v1/forecast", 429, "Too Many Requests", h, None
                )
            return {p["chave"]: dict(om_sp) for p in lote}

        res_mock, st_mock = coletar_open_meteo(
            pts_mock,
            pasta_tmp_cache,
            agora_teste,
            max_retentativas_seletivas=2,
            esperas_retentativa=(0.05, 0.1),
            consultor_lote=_mock_lote,
            limitador=LimitadorOpenMeteo(),  # não mexe na janela global
        )
        assert len(res_mock) == 60 and st_mock["ok"] is True
        # 1ª rodada: 50 + 10 (falhou); 2ª rodada (seletiva): APENAS as 10 faltantes!
        assert sorted(len(c) for c in chamadas_mock[:2]) == [10, 50]
        assert len(chamadas_mock) == 3 and len(chamadas_mock[2]) == 10
        # Orçamento debitou 60 na 1ª rodada (custo 66) + 10 na retentativa (custo 11) = 77 (sem estorno!)
        orc_tmp = ler_orcamento(pasta_tmp_cache, agora_teste.strftime("%Y-%m-%d"))
        assert orc_tmp["usado"] == calcular_custo_orcamento(60) + calcular_custo_orcamento(10) == 77

    # 7. Vento calmo num modelo (direção sem sentido) não anula a direção do outro.
    calmo = combinar_clima_ponto(
        ponto_sp,
        por_om={"cap:SP": {**om_sp, "vento_kmh": 0.0, "direcao_graus": 0}},
        por_met={"cap:SP": {**mn_sp, "vento_kmh": 16.0, "direcao_graus": 180}},
        observacoes_metar=[],
        historico_real={},
    )
    assert calmo["vento"]["direcao_graus"] == 180, calmo["vento"]

    # 8. Sem dado nenhum: destaques e chuva do estado ficam nulos (nunca 0.0 nem uma UF qualquer).
    vazio = combinar_clima_ponto(ponto_sp, por_om={}, por_met={}, observacoes_metar=[], historico_real={})
    snap_vazio = montar_snapshot_v3(
        {
            "estados": {"AC": {"codigo_ibge": 12, "nome": "Acre", "regiao": "Norte", "capital": "Rio Branco",
                               "lat": -9.97, "lon": -67.81}},
            "mesorregioes_por_uf": {"AC": [{"id": 1201, "nome": "Vale do Acre", "lat": -10.0, "lon": -68.0}]},
        },
        {"cap:AC": vazio, "meso:1201": vazio},
        {"AC": None},
        [],
        gerado_em=datetime.now().astimezone(),
    )
    assert snap_vazio["brasil"]["maior_temp"] is None and snap_vazio["brasil"]["menor_temp"] is None
    assert snap_vazio["brasil"]["maior_chuva"] is None
    assert snap_vazio["estados"][0]["resumo"]["chuva_total"] is None

    return {
        "vetorial_350_10": media_vetorial_graus([350, 10]),
        "vrb": interpretar_direcao_metar("VRB", 5),
        "pes_1400_em_m": converter_pes_para_metros(1400),
        "cavok_preserva_pct": comb_metar["nuvens"]["cobertura_pct"],
        "metar_sem_rajada_fontes": comb_metar["vento"]["fontes"],
        "peso_om_11_vars": round(peso_por_coordenada_om(), 2),
        "mock_retentativa_seletiva_orc": 77,
    }


_CAMPOS_PREVISAO = ["fuso", "atualizado_em", "valido_ate", "desatualizado", "fontes", "dias", "horas"]
_CAMPOS_PREVISAO_V36 = [*_CAMPOS_PREVISAO, "hoje"]
_CAMPOS_DIA = {"data", "parcial", "resolucao_h", "aproximado", "min", "max", "chuva_mm", "vento_max_kmh",
               "umidade_media", "nuvens_pct", "condicao", "trovoada", "cptec"}
_CAMPOS_HORA = {"hora", "temperatura", "chuva_mm", "vento_kmh", "direcao_graus", "nuvens_pct", "condicao"}
_CAMPOS_HOJE = ["data", "completo", "cobertura_h", "min", "max", "chuva_mm", "chuva_restante_mm",
                "vento_max_kmh", "condicao", "trovoada", "periodos"]
_CAMPOS_PERIODO_HOJE = ["nome", "inicio_h", "fim_h", "estado", "cobertura_h",
                        "min", "max", "chuva_mm", "vento_max_kmh", "condicao"]
_ESTADOS_PERIODO_VALIDOS = (
    ["atual", "futuro", "futuro", "futuro"],
    ["passado", "atual", "futuro", "futuro"],
    ["passado", "passado", "atual", "futuro"],
    ["passado", "passado", "passado", "atual"],
)


def _validar_hora_previsao(hora: Any, contexto: str) -> None:
    assert isinstance(hora, dict) and set(hora) == _CAMPOS_HORA, (
        f"{contexto}: hora com chaves {set(hora) if isinstance(hora, dict) else type(hora)}"
    )
    dt_h = datetime.fromisoformat(hora["hora"])
    assert dt_h.utcoffset() is not None, f"{contexto}: hora sem fuso {hora['hora']}"
    assert (dt_h.minute, dt_h.second, dt_h.microsecond) == (0, 0, 0), (
        f"{contexto}: hora fora da hora cheia {hora['hora']}"
    )
    assert _eh_num_ou_null(hora["temperatura"]), f"{contexto}: temperatura inválida {hora['temperatura']!r}"
    assert _eh_num_nao_neg_ou_null(hora["chuva_mm"]), f"{contexto}: chuva_mm inválida {hora['chuva_mm']!r}"
    assert _eh_num_nao_neg_ou_null(hora["vento_kmh"]), f"{contexto}: vento_kmh inválido {hora['vento_kmh']!r}"
    assert _eh_int_ou_null(hora["direcao_graus"]), f"{contexto}: direcao_graus inválida {hora['direcao_graus']!r}"
    if hora["direcao_graus"] is not None:
        assert 0 <= hora["direcao_graus"] < 360, f"{contexto}: direcao_graus fora de 0..359"
    assert _eh_int_ou_null(hora["nuvens_pct"]), f"{contexto}: nuvens_pct inválida {hora['nuvens_pct']!r}"
    if hora["nuvens_pct"] is not None:
        assert 0 <= hora["nuvens_pct"] <= 100, f"{contexto}: nuvens_pct fora de 0..100"
    assert hora["condicao"] is None or (isinstance(hora["condicao"], str) and len(hora["condicao"]) > 0), (
        f"{contexto}: condicao inválida {hora['condicao']!r}"
    )


def _validar_hoje_v36(hoje: Any, datas_dias: list[str], contexto: str) -> None:
    if hoje is None:
        return
    assert isinstance(hoje, dict) and list(hoje) == _CAMPOS_HOJE, (
        f"{contexto}: chaves de hoje inválidas {list(hoje) if isinstance(hoje, dict) else type(hoje)}"
    )
    data_hoje = date.fromisoformat(hoje["data"])
    assert data_hoje <= date.fromisoformat(datas_dias[0]), (
        f"{contexto}: hoje.data ({hoje['data']}) posterior a dias[0] ({datas_dias[0]})"
    )
    cob = hoje["cobertura_h"]
    assert type(cob) is int and 0 <= cob <= 24, f"{contexto}: cobertura_h inválida {cob!r}"
    assert isinstance(hoje["completo"], bool) and hoje["completo"] == (cob == 24), (
        f"{contexto}: completo={hoje['completo']} incoerente com cobertura_h={cob}"
    )
    assert _eh_num_ou_null(hoje["min"]) and _eh_num_ou_null(hoje["max"]), f"{contexto}: min/max inválidos"
    if cob == 0:
        assert hoje["min"] is None and hoje["max"] is None, f"{contexto}: cobertura_h=0 exige min/max null"
    else:
        assert hoje["min"] is not None and hoje["max"] is not None and hoje["min"] <= hoje["max"], (
            f"{contexto}: min/max incoerentes ({hoje['min']}, {hoje['max']})"
        )
    assert _eh_num_nao_neg_ou_null(hoje["chuva_mm"]), f"{contexto}: chuva_mm inválida {hoje['chuva_mm']!r}"
    assert _eh_num_nao_neg_ou_null(hoje["chuva_restante_mm"]), (
        f"{contexto}: chuva_restante_mm inválida {hoje['chuva_restante_mm']!r}"
    )
    if hoje["chuva_mm"] is not None and hoje["chuva_restante_mm"] is not None:
        assert hoje["chuva_restante_mm"] <= hoje["chuva_mm"] + 1e-6, (
            f"{contexto}: chuva_restante_mm ({hoje['chuva_restante_mm']}) > chuva_mm ({hoje['chuva_mm']})"
        )
    assert _eh_num_nao_neg_ou_null(hoje["vento_max_kmh"]), f"{contexto}: vento_max_kmh inválido"
    assert hoje["condicao"] is None or (isinstance(hoje["condicao"], str) and len(hoje["condicao"]) > 0), (
        f"{contexto}: condicao inválida {hoje['condicao']!r}"
    )
    assert _eh_bool_ou_null(hoje["trovoada"]), f"{contexto}: trovoada inválida {hoje['trovoada']!r}"

    periodos = hoje["periodos"]
    assert isinstance(periodos, list) and len(periodos) == 4, f"{contexto}: periodos deve ter 4 itens"
    estados_p: list[str] = []
    soma_cob = 0
    for p, (nome_esp, ini_esp, fim_esp) in zip(periodos, PERIODOS_HOJE):
        ctx_p = f"{contexto} hoje.{nome_esp}"
        assert isinstance(p, dict) and list(p) == _CAMPOS_PERIODO_HOJE, (
            f"{ctx_p}: chaves {list(p) if isinstance(p, dict) else type(p)}"
        )
        assert (p["nome"], p["inicio_h"], p["fim_h"]) == (nome_esp, ini_esp, fim_esp), ctx_p
        estados_p.append(p["estado"])
        cob_p = p["cobertura_h"]
        assert type(cob_p) is int and 0 <= cob_p <= 6, f"{ctx_p}: cobertura_h={cob_p!r}"
        soma_cob += cob_p
        if cob_p < MIN_HORAS_PERIODO:
            for ch_nula in ("min", "max", "chuva_mm", "vento_max_kmh", "condicao"):
                assert p[ch_nula] is None, f"{ctx_p}: cobertura_h={cob_p} < {MIN_HORAS_PERIODO} exige {ch_nula}=None"
        else:
            assert _eh_num_ou_null(p["min"]) and _eh_num_ou_null(p["max"]), ctx_p
            assert p["min"] is not None and p["max"] is not None and p["min"] <= p["max"], ctx_p
            assert _eh_num_nao_neg_ou_null(p["chuva_mm"]), ctx_p
            assert _eh_num_nao_neg_ou_null(p["vento_max_kmh"]), ctx_p
            assert p["condicao"] is None or (isinstance(p["condicao"], str) and len(p["condicao"]) > 0), ctx_p
    assert soma_cob == cob, f"{contexto}: soma cobertura_h dos períodos ({soma_cob}) != {cob}"
    assert estados_p in _ESTADOS_PERIODO_VALIDOS, f"{contexto}: estados dos períodos inválidos {estados_p}"


def validar_previsao(previsao: Any, contexto: str) -> None:
    """Formato do objeto `previsao` (contrato v3.5 / v3.6; aceita arquivo antigo sem `hoje`)."""
    assert isinstance(previsao, dict) and list(previsao) in (_CAMPOS_PREVISAO, _CAMPOS_PREVISAO_V36), (
        f"{contexto}: chaves {list(previsao) if isinstance(previsao, dict) else type(previsao)}"
    )
    assert isinstance(previsao["desatualizado"], bool), contexto
    assert datetime.fromisoformat(previsao["valido_ate"]).utcoffset() is not None, f"{contexto}: valido_ate sem fuso"
    dias = previsao["dias"]
    assert 1 <= len(dias) <= 7, f"{contexto}: {len(dias)} dias"
    datas = [d["data"] for d in dias]
    assert datas == sorted(set(datas)), f"{contexto}: datas fora de ordem {datas}"
    for dia in dias:
        assert set(dia) == _CAMPOS_DIA, f"{contexto} {dia.get('data')}: chaves {set(dia)}"
        assert dia["resolucao_h"] in (1, 6) and isinstance(dia["parcial"], bool), contexto
        if dia["min"] is not None and dia["max"] is not None:
            assert dia["min"] <= dia["max"], f"{contexto} {dia['data']}: min > max"
    for hora in previsao["horas"]:
        _validar_hora_previsao(hora, contexto)
        assert hora["hora"][:10] in datas, f"{contexto}: hora {hora['hora']} fora dos dias"
    if "hoje" in previsao:
        _validar_hoje_v36(previsao["hoje"], datas, contexto)


def validar_previsoes(pasta_dados: Path) -> dict[str, int]:
    """Confere o que houver em `dados/previsao/` (ausência não é erro; aceita com e sem `hoje`)."""
    resumo = {"capitais": 0, "cidades": 0}
    capitais = pasta_dados / "previsao" / "capitais.json"
    if capitais.is_file():
        pacote = ler_json(capitais)
        assert set(pacote) == {"gerado_em", "itens"}, f"capitais.json: chaves {set(pacote)}"
        for item in pacote["itens"]:
            assert set(item) == {"uf", "nome", "lat", "lon", "previsao"}, f"capitais.json: item {set(item)}"
            if item["previsao"] is not None:
                validar_previsao(item["previsao"], f"capital {item['uf']}")
                resumo["capitais"] += 1
    for arquivo in sorted((pasta_dados / "previsao" / "municipios").glob("*.json")):
        validar_previsao(ler_json(arquivo), arquivo.name)
        resumo["cidades"] += 1
    for arquivo in sorted((pasta_dados / "previsao" / "hoje").glob("*.json")):
        guardado = ler_json(arquivo)
        ctx = f"hoje/{arquivo.name}"
        assert isinstance(guardado, dict) and set(guardado) == {"data", "fuso", "horas"}, (
            f"{ctx}: chaves {set(guardado) if isinstance(guardado, dict) else type(guardado)}"
        )
        date.fromisoformat(guardado["data"])
        nome_fuso, tz = resolver_fuso(guardado["fuso"])
        assert guardado["fuso"] == nome_fuso, f"{ctx}: fuso não canônico {guardado['fuso']!r}"
        horas_g = guardado["horas"]
        assert isinstance(horas_g, list), f"{ctx}: horas não é lista"
        vistos: list[str] = []
        for h in horas_g:
            _validar_hora_previsao(h, ctx)
            dt_h = datetime.fromisoformat(h["hora"])
            assert dt_h.utcoffset() == tz.utcoffset(None), f"{ctx}: deslocamento de {h['hora']} != {nome_fuso}"
            assert h["hora"][:10] == guardado["data"], f"{ctx}: hora {h['hora']} fora de {guardado['data']}"
            vistos.append(h["hora"])
        assert vistos == sorted(set(vistos)), f"{ctx}: horas fora de ordem ou repetidas"
    return resumo


_ESTADOS_CAMADA = ("ok", "atrasado", "indisponivel")


def _validar_quadro_vento(caminho: Path, horario: str, rodada: str) -> None:
    quadro = ler_json(caminho)
    assert list(quadro) == ["validade", "rodada", "nx", "ny", "lon0", "lat0", "dlon", "dlat",
                            "u10", "v10", "nuvens"], f"{caminho.name}: chaves {list(quadro)}"
    assert quadro["validade"] == horario and quadro["rodada"] == rodada, f"{caminho.name}: validade/rodada"
    assert caminho.name == datetime.fromisoformat(horario).strftime("%Y%m%dT%H%MZ") + ".json", caminho.name
    assert quadro["nx"] == 81 and quadro["ny"] == 81, f"{caminho.name}: grade"
    assert (quadro["lon0"], quadro["lat0"], quadro["dlon"], quadro["dlat"]) == (-74, 6, 0.5, -0.5), caminho.name
    for chave, minimo, maximo in (("u10", -1500, 1500), ("v10", -1500, 1500), ("nuvens", 0, 100)):
        valores = quadro[chave]
        assert len(valores) == quadro["nx"] * quadro["ny"], f"{caminho.name}: {chave} com {len(valores)} valores"
        assert all(v is None or (type(v) is int and minimo <= v <= maximo) for v in valores), (
            f"{caminho.name}: {chave} fora do formato")


def validar_camadas(pasta_dados: Path) -> dict[str, Any]:
    """Confere o que houver em `dados/camadas/` (ausência não é erro). Contrato v3.4, fase B."""
    pasta = pasta_dados / "camadas"
    if not (pasta / "indice.json").is_file():
        return {"presente": False}
    indice = ler_json(pasta / "indice.json")
    assert set(indice) == {"gerado_em", "camadas"}, f"indice.json: chaves {set(indice)}"
    assert datetime.fromisoformat(indice["gerado_em"]).utcoffset() is not None, "indice.json: gerado_em sem fuso"
    assert set(indice["camadas"]) <= {"satelite", "radar", "vento", "avisos"}, "indice.json: camada desconhecida"
    resumo: dict[str, Any] = {"presente": True}
    for nome, bloco in indice["camadas"].items():
        assert bloco["estado"] in _ESTADOS_CAMADA, f"{nome}: estado {bloco['estado']}"
        assert (bloco["motivo"] is None) == (bloco["estado"] == "ok"), f"{nome}: motivo incoerente com o estado"
        for campo in ("fonte", "credito", "link", "atualizado_em"):
            assert campo in bloco, f"{nome}: falta {campo}"
        resumo[nome] = bloco["estado"]
        if nome == "avisos":
            assert bloco["total"] is None or bloco["total"] >= 0, "avisos: total"
            assert bloco["atualizado_em"] is not None or bloco["total"] is None, "avisos: total sem consulta"
            continue
        horarios = [q["horario"] for q in bloco["quadros"]]
        assert horarios == sorted(set(horarios)), f"{nome}: quadros fora de ordem ou repetidos"
        assert bloco["estado"] == "indisponivel" or horarios, f"{nome}: {bloco['estado']} sem quadros"
        extensao = {"satelite": "jpg", "radar": "png", "vento": "json"}[nome]
        for quadro in bloco["quadros"]:
            arquivo = quadro["arquivo"]
            assert re.fullmatch(r"\d{8}T\d{4}Z\." + extensao, arquivo, re.ASCII), f"{nome}: nome {arquivo}"
            caminho = pasta / nome / arquivo
            assert caminho.is_file() and caminho.stat().st_size > 0, f"{nome}: falta {arquivo}"
            if nome == "vento":
                _validar_quadro_vento(caminho, quadro["horario"], bloco["rodada"])
        if nome == "radar" and bloco.get("cobertura") is not None:
            assert bloco["cobertura"] == "cobertura.png" and (pasta / "radar" / "cobertura.png").is_file()
        resumo[f"quadros_{nome}"] = len(horarios)
    if (pasta / "avisos.json").is_file():
        avisos = ler_json(pasta / "avisos.json")
        assert set(avisos) == {"gerado_em", "itens"}, f"avisos.json: chaves {set(avisos)}"
        for item in avisos["itens"]:
            assert set(item) == {"id", "fonte", "evento", "severidade", "inicio", "fim", "descricao",
                                 "municipios", "poligono", "movimento"}, f"avisos.json: item {set(item)}"
            assert item["fonte"] in ("inmet", "sigmet"), f"avisos.json: fonte {item['fonte']}"
            assert item["poligono"] is None or item["poligono"]["type"] in ("Polygon", "MultiPolygon")
            movimento = item["movimento"]
            assert movimento is None or set(movimento) == {"direcao_graus", "velocidade_kmh"}
        resumo["itens_avisos"] = len(avisos["itens"])
    return resumo


def validar_dados_v3(pasta_dados: Path = PASTA_DADOS) -> dict[str, Any]:
    testes_unitarios = validar_regras_unitarias_v32()

    caminho_snap = pasta_dados / "snapshot.json"
    assert caminho_snap.exists(), f"Arquivo ausente: {caminho_snap}"
    snap = ler_json(caminho_snap)

    # 1. Topo v3 (sem 'fonte', com 'fontes' e versao == 3)
    assert set(snap.keys()) == {"versao", "gerado_em", "fontes", "brasil", "alertas", "estados"}, (
        f"Chaves topo inválidas: {set(snap.keys())}"
    )
    assert snap["versao"] == 3
    assert isinstance(snap["fontes"], list) and len(snap["fontes"]) >= 4
    for f in snap["fontes"]:
        assert set(f.keys()) == {"id", "nome", "tipo", "url", "ok", "atualizado_em", "pontos", "erro"}
        assert isinstance(f["ok"], bool)
        assert isinstance(f["pontos"], int)

    # 2. Orçamento Open-Meteo
    arq_orc = pasta_dados / "cache" / "orcamento.json"
    assert arq_orc.exists(), "orcamento.json ausente em dados/cache/"
    orc = ler_json(arq_orc)
    assert orc["teto"] == 9000 and 0 <= orc["usado"] <= 9000

    # 3. Brasil e alertas globais
    br = snap["brasil"]
    assert set(br.keys()) == {"temp_media", "maior_temp", "menor_temp", "maior_chuva", "ufs_com_alerta"}
    alertas_globais = snap["alertas"]
    ordens = [ORDEM_NIVEL[a["nivel"]] for a in alertas_globais]
    assert ordens == sorted(ordens)
    for idx, al in enumerate(alertas_globais):
        _validar_alerta(al, f"alertas[{idx}]")

    # 4. 27 estados em ordem alfabética com previsao_cptec e mesorregiões
    estados = snap["estados"]
    assert isinstance(estados, list) and len(estados) == 27
    nomes = [e["nome"] for e in estados]
    assert [chave_alfabetica_pt(n) for n in nomes] == sorted(chave_alfabetica_pt(n) for n in nomes)

    ufs_vistas: set[str] = set()
    codigos_uf: dict[str, str] = {}
    total_mesos = 0
    pontos_observados = 0

    for est in estados:
        chaves_est = {
            "uf", "codigo_ibge", "nome", "regiao", "capital", "lat", "lon",
            "clima", "previsao_cptec", "nivel_max", "alertas", "resumo", "mesorregioes",
        }
        assert set(est.keys()) == chaves_est, f"UF {est.get('uf')}: chaves inválidas {set(est.keys())}"
        uf = est["uf"]
        ufs_vistas.add(uf)
        codigos_uf[str(est["codigo_ibge"])] = uf

        _validar_clima_v3(est["clima"], f"capital {uf}")
        if est["clima"]["observado"]:
            pontos_observados += 1

        prev = est["previsao_cptec"]
        if prev is not None:
            assert set(prev.keys()) == {"data", "condicao", "min", "max"}

        for m in est["mesorregioes"]:
            total_mesos += 1
            assert set(m.keys()) == {"id", "nome", "lat", "lon", "clima", "nivel_max", "alertas"}
            _validar_clima_v3(m["clima"], f"meso {m['id']}")
            if m["clima"]["observado"]:
                pontos_observados += 1

    # 5. GeoJSONs (brasil.geojson + 27 UFs por município / 37 RAs no DF)
    geo_br = ler_json(pasta_dados / "geo" / "brasil.geojson")
    assert len(geo_br.get("features", [])) == 27
    for f in geo_br["features"]:
        props = f["properties"]
        assert codigos_uf.get(str(props["codarea"])) == props["uf"]

    for uf in sorted(ufs_vistas):
        arq_geo_uf = pasta_dados / "geo" / f"{uf}.geojson"
        assert arq_geo_uf.exists(), f"GeoJSON ausente: {arq_geo_uf}"
        geo_uf = ler_json(arq_geo_uf)
        feats = geo_uf.get("features", [])
        if uf == "DF":
            assert len(feats) == 37, f"DF.geojson deve ter 37 RAs, achou {len(feats)}"
        else:
            assert len(feats) >= 15, f"{uf}.geojson deveria ser por município, achou {len(feats)} features"
        for f in feats:
            p = f.get("properties") or {}
            assert p.get("codarea") and p.get("nome"), f"{uf}.geojson feature inválida: {p}"

    # 6. Valida todos os arquivos dados/municipios/{UF}.json já gerados
    pasta_mun = pasta_dados / "municipios"
    municipios_validados: dict[str, int] = {}
    municipios_formato_antigo: dict[str, int] = {}
    if pasta_mun.exists():
        for arq_m in sorted(pasta_mun.glob("*.json")):
            pac = ler_json(arq_m)
            uf_m = pac["uf"]
            assert set(pac.keys()) == {"uf", "gerado_em", "tipo", "municipios"}
            assert pac["tipo"] == ("regiao_administrativa" if uf_m == "DF" else "municipio")
            lista_m = pac["municipios"]
            antigo = eh_municipios_formato_antigo(pac)
            if antigo:
                municipios_formato_antigo[uf_m] = len(lista_m)
                print(
                    f"[validar] aviso: {uf_m}.json em formato antigo (anterior à v3.2), "
                    f"{len(lista_m)} itens sem vento/chuva/nuvens",
                    file=sys.stderr,
                )
            if uf_m == "MG":
                assert len(lista_m) == 853, f"MG deve ter 853 municípios, achou {len(lista_m)}"
            elif uf_m == "DF":
                assert len(lista_m) == 37, f"DF deve ter 37 RAs, achou {len(lista_m)}"

            geo_uf = ler_json(pasta_dados / "geo" / f"{uf_m}.geojson")
            cods_geo = {str(f["properties"]["codarea"]) for f in geo_uf["features"]}
            ids_mun: set[str] = set()
            for item in lista_m:
                assert set(item.keys()) == {"id", "nome", "mesorregiao", "lat", "lon", "clima", "nivel_max", "alertas"}
                assert isinstance(item["id"], str)
                ids_mun.add(item["id"])
                _validar_clima_v3(item["clima"], f"mun {uf_m}:{item['id']}", formato_antigo=antigo)
                for al in item["alertas"]:
                    _validar_alerta(al, f"mun {uf_m}:{item['id']} alerta")
            assert ids_mun == cods_geo, f"{uf_m}: ids de municipios != codarea de {uf_m}.geojson"
            municipios_validados[uf_m] = len(lista_m)

    # 7. Fronteiras rápidas de alerta
    assert [a["nivel"] for a in avaliar_leitura({"temperatura": 38.0}, uf="PI", local_exibicao="Teresina", mesorregiao=None)] == ["vermelho"]
    assert avaliar_leitura({"temperatura": None, "umidade": None, "chuva_mm": None, "vento_kmh": None}, uf="PI", local_exibicao="Teresina", mesorregiao=None) == []

    return {
        "versao": snap["versao"],
        "estados": len(estados),
        "mesorregioes": total_mesos,
        "observados_base": pontos_observados,
        "arquivos_geo": len(list((pasta_dados / "geo").glob("*.geojson"))),
        "orcamento_usado": orc["usado"],
        "municipios_validados": municipios_validados,
        "municipios_formato_antigo": municipios_formato_antigo,
        "previsoes": validar_previsoes(pasta_dados),
        "camadas": validar_camadas(pasta_dados),
        "unitarios_v32": testes_unitarios,
    }


def _ler_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validador do Contrato v3 / v3.2")
    parser.add_argument(
        "--pasta-dados",
        type=Path,
        default=PASTA_DADOS,
        help="Diretório de dados a validar (padrão: dados/ na raiz do projeto).",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = _ler_args()
    resumo = validar_dados_v3(args.pasta_dados.resolve())
    print(f"[validar v3.2] OK! {resumo}")
