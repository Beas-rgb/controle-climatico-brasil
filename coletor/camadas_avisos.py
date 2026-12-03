"""Camada de avisos severos e tempestades (v3.4): INMET (Alert-AS) + NOAA AviationWeather (ISIGMET).

Normaliza avisos meteorológicos oficiais do INMET e SIGMETs aeronáuticos nas FIRs brasileiras:
- exige chaves de lista conhecidas no INMET (`hoje`/`futuro`/`ativos`) e falha como erro de fonte se
  todos os itens recebidos forem inválidos por formato (mudança de esquema nunca vira "sem avisos");
- descarta avisos vencidos/encerrados e preserva `evento: null` quando ausente na origem;
- preserva acentos UTF-8 e fusos horários (INMET confirmado em UTC-03:00 via CAP 1.2 OASIS; SIGMET em UTC);
- valida polígonos GeoJSON e converte números/datas com guarda contra `ValueError`/`OverflowError`/`OSError`,
  descartando apenas o campo ou item inválido com log em `stderr`;
- extrai `movimento` exclusivamente quando a fonte declarar `MOV` válido (rumo 0..360° ou bússola de 16 pontos);
  `STNR`, `999` ou ausente -> `null`;
- falha parcial de um provedor não apaga o outro e expõe o motivo, distinguindo provedor nunca consultado
  de provedor com itens mantidos da consulta anterior.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import sys
import threading
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PASTA_COLETOR = Path(__file__).resolve().parent
if str(_PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(_PASTA_COLETOR))

from io_atomico import FUSO_BRASIL, USER_AGENT_PADRAO, gravar_json_atomico, ler_json, resumir_url  # noqa: E402

FONTE_NOME = "INMET (Alert-AS) + NOAA AviationWeather (ISIGMET)"
CREDITO_TEXTO = "Avisos meteorológicos por INMET (Alert-AS) e SIGMETs aeronáuticos por NOAA/NWS AWC (DECEA/FAB)"
LINK_FONTE = "https://alertas2.inmet.gov.br"

# O servidor do INMET fecha a conexão quando o User-Agent traz o sufixo "(python-urllib)"; com este
# nome genérico, mesmo endpoint, mesmos Accept e gzip, responde 200 (medido em 01/12: 3 de 3). Continua
# sendo programa automático com nome genérico, sem fingir navegador. Só as requisições ao INMET o usam;
# se o servidor voltar a recusar, a camada fica atrasada (não insistimos nem trocamos de identidade).
USER_AGENT_INMET = "weather-collector/1.0"

URL_INMET_ATIVOS = "https://apiprevmet3.inmet.gov.br/avisos/ativos"
URL_NOAA_ISIGMET = "https://aviationweather.gov/api/data/isigmet?format=json"

LIMITE_DOWNLOAD_BYTES = 5 * 1024 * 1024
TIMEOUT_HTTP_SEG = 18.0
INTERVALO_CONSULTA_SEG = 20 * 60       # ritmo do contrato: avisos a cada 20 min
LIMITE_ATRASO_CONSULTA_SEG = 45 * 60   # > 45 min da última consulta -> atrasado
NOS_PARA_KMH = 1.852
VELOCIDADE_MOV_MAX_KMH = 500.0         # descarta sentinelas aeronáuticos como 999 KT

CHAVES_LISTAS_INMET: tuple[str, ...] = ("hoje", "futuro", "ativos")

_BUSSOLA_16_GRAUS: dict[str, int] = {
    "N": 0,
    "NNE": 22,
    "NE": 45,
    "ENE": 68,
    "E": 90,
    "ESE": 112,
    "SE": 135,
    "SSE": 158,
    "S": 180,
    "SSW": 202,
    "SW": 225,
    "WSW": 248,
    "W": 270,
    "WNW": 292,
    "NW": 315,
    "NNW": 338,
}

_NOMES_HAZARD_SIGMET: dict[str, str] = {
    "TS": "Tempestade (TS)",
    "TURB": "Turbulência (TURB)",
    "ICE": "Gelo severo (ICE)",
    "MTW": "Ondas orográficas (MTW)",
    "VA": "Cinzas vulcânicas (VA)",
    "TC": "Ciclone tropical (TC)",
    "DS": "Tempestade de poeira (DS)",
    "SS": "Tempestade de areia (SS)",
    "RDOACT": "Nuvem radioativa (RDOACT)",
}

_RE_GEOCODE_IBGE = re.compile(r"\b(\d{7})\b")
# Casa qualquer rumo alfanumérico curto após MOV para validar faixa (ex.: recusar "MOV 999 20KT" sem inventar 279°)
_RE_MOV_SIGMET = re.compile(
    r"\bMOV\s+([A-Z]{1,4}|\d+)\s+(\d+(?:\.\d+)?)\s*(KT|KMH)\b",
    re.IGNORECASE,
)
_RE_CNL_SIGMET = re.compile(r"\bCNL\s+SIGMET\b", re.IGNORECASE)
_MARCAS_MOJIBAKE = (
    "Ã¡", "Ã¢", "Ã£", "Ã§", "Ã©", "Ãª", "Ã­", "Ã³", "Ã´", "Ãµ", "Ãº",
    "Ã\x81", "Ã\x89", "Ã\x93", "Âº", "Â°",
)

_lock_estado_avisos = threading.Lock()
_MAX_PASTAS_MEM = 8
# pasta_camadas.resolve() -> conjunto de fontes ("inmet", "sigmet") que já responderam com sucesso ao menos 1 vez
_fontes_ja_consultadas: dict[Path, set[str]] = {}


class ErroFonteAvisos(Exception):
    """Falha operacional de rede, HTTP ou formato externo em INMET ou SIGMET."""


TransporteBinario = Callable[[str, float, int], tuple[int, bytes, dict[str, str]]]


def _log_aviso(mensagem: str) -> None:
    print(f"[avisos] {mensagem}", file=sys.stderr, flush=True)


def limpar_estado_memoria_avisos() -> None:
    with _lock_estado_avisos:
        _fontes_ja_consultadas.clear()


def _para_float_finito(valor: Any) -> float | None:
    """Converte número ou string numérica para `float` finito sem propagar `ValueError`/`OverflowError`."""
    if valor is None or isinstance(valor, bool):
        return None
    if not isinstance(valor, (int, float, str)):
        return None
    if isinstance(valor, str) and not valor.strip():
        return None
    try:
        f = float(valor)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _descompactar_se_gzip(bruto: bytes, hdrs: dict[str, str], max_bytes: int, url_curta: str) -> bytes:
    if len(bruto) > max_bytes:
        raise ErroFonteAvisos(f"Resposta excedeu o limite de {max_bytes} B em {url_curta}")
    cod = (hdrs.get("content-encoding") or hdrs.get("Content-Encoding") or "").lower()
    if cod == "gzip":
        try:
            dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
            descomp = dec.decompress(bruto, max_bytes + 1)
            if dec.unconsumed_tail or len(descomp) > max_bytes:
                raise ErroFonteAvisos(f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}")
            resto = dec.flush()
            if len(descomp) + len(resto) > max_bytes:
                raise ErroFonteAvisos(f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}")
            return descomp + resto
        except zlib.error as exc:
            raise ErroFonteAvisos(f"Gzip inválido em {url_curta}: {exc}") from exc
    return bruto


def baixar_json_limitado(
    url: str,
    *,
    transporte: TransporteBinario | None = None,
    timeout: float = TIMEOUT_HTTP_SEG,
    max_bytes: int = LIMITE_DOWNLOAD_BYTES,
    user_agent: str = USER_AGENT_PADRAO,
) -> Any:
    """Baixa e desserializa JSON em UTF-8 respeitando teto de 5 MB; `user_agent` é por provedor."""
    url_curta = resumir_url(url)
    if transporte is not None:
        _, bruto_cru, hdrs = transporte(url, timeout, max_bytes)
        bruto = _descompactar_se_gzip(bruto_cru, hdrs, max_bytes, url_curta)
    else:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                cl_str = (hdrs.get("content-length") or "").strip()
                if cl_str.isdigit() and (len(cl_str) > 12 or int(cl_str) > max_bytes):
                    raise ErroFonteAvisos(
                        f"Content-Length ({cl_str[:24]} B) acima do limite de {max_bytes} B em {url_curta}"
                    )
                bruto_cru = resp.read(max_bytes + 1)
                bruto = _descompactar_se_gzip(bruto_cru, hdrs, max_bytes, url_curta)
        except urllib.error.HTTPError as exc:
            msg = f"HTTP {exc.code} ({exc.reason}) em {url_curta}"
            _log_aviso(msg)
            raise ErroFonteAvisos(msg) from exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            msg = f"Falha de rede em {url_curta}: {exc}"
            _log_aviso(msg)
            raise ErroFonteAvisos(msg) from exc

    try:
        texto = bruto.decode("utf-8")
        return json.loads(texto)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ErroFonteAvisos(f"JSON inválido da fonte ({url_curta}): {exc}") from exc


def _texto_limpo(valor: Any) -> str | None:
    """Preserva acentos UTF-8, repara eventual mojibake Latin-1 sem corromper maiúsculas (ex.: SÃO) e devolve `None` se vazio."""
    if not isinstance(valor, str):
        return None
    texto = valor.strip()
    if not texto:
        return None
    if any(m in texto for m in _MARCAS_MOJIBAKE):
        try:
            reparado = texto.encode("latin-1").decode("utf-8")
            if reparado:
                texto = reparado
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return texto


def _validar_anel_linear(anel: Any) -> list[list[float]] | None:
    if not isinstance(anel, list) or len(anel) < 3:
        return None
    pts: list[list[float]] = []
    for coord in anel:
        if not isinstance(coord, (list, tuple)) or len(coord) < 2:
            return None
        lon = _para_float_finito(coord[0])
        lat = _para_float_finito(coord[1])
        if lon is None or lat is None:
            return None
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            return None
        pts.append([round(lon, 6), round(lat, 6)])

    if pts[0] != pts[-1]:
        pts.append(list(pts[0]))
    distintos = {(p[0], p[1]) for p in pts[:-1]}
    if len(distintos) < 3 or len(pts) < 4:
        return None
    return pts


def validar_poligono_geojson(geometria: Any, *, contexto: str = "") -> dict[str, Any] | None:
    """Valida e normaliza GeoJSON `Polygon` ou `MultiPolygon`; se presente mas inválido, registra e devolve `None`."""
    if geometria is None:
        return None
    if isinstance(geometria, str):
        texto = geometria.strip()
        if not texto:
            return None
        try:
            geometria = json.loads(texto)
        except json.JSONDecodeError:
            _log_aviso(f"polígono JSON inválido descartado{f' ({contexto})' if contexto else ''}")
            return None

    if not isinstance(geometria, dict):
        _log_aviso(f"polígono não-objeto descartado{f' ({contexto})' if contexto else ''}")
        return None
    if geometria.get("type") == "Feature" and isinstance(geometria.get("geometry"), dict):
        geometria = geometria["geometry"]

    tipo = geometria.get("type")
    coords = geometria.get("coordinates")
    if not isinstance(coords, list) or not coords:
        _log_aviso(f"polígono sem coordenadas válidas descartado{f' ({contexto})' if contexto else ''}")
        return None

    if tipo == "Polygon":
        aneis_validos: list[list[list[float]]] = []
        for anel in coords:
            limpo = _validar_anel_linear(anel)
            if limpo is None:
                _log_aviso(f"anel de Polygon inválido descartado{f' ({contexto})' if contexto else ''}")
                return None
            aneis_validos.append(limpo)
        return {"type": "Polygon", "coordinates": aneis_validos}

    if tipo == "MultiPolygon":
        poligonos_validos: list[list[list[list[float]]]] = []
        for poli in coords:
            if not isinstance(poli, list) or not poli:
                _log_aviso(f"elemento de MultiPolygon inválido descartado{f' ({contexto})' if contexto else ''}")
                return None
            aneis_p: list[list[list[float]]] = []
            for anel in poli:
                limpo = _validar_anel_linear(anel)
                if limpo is None:
                    _log_aviso(f"anel de MultiPolygon inválido descartado{f' ({contexto})' if contexto else ''}")
                    return None
                aneis_p.append(limpo)
            poligonos_validos.append(aneis_p)
        return {"type": "MultiPolygon", "coordinates": poligonos_validos}

    _log_aviso(f"tipo GeoJSON não suportado descartado ({tipo!r}){f' em {contexto}' if contexto else ''}")
    return None


# Caixa do Brasil com folga (lon, lat). Aviso do INMET é nacional: polígono válido porém fora dela é erro da fonte.
_BRASIL_LON = (-75.0, -27.0)
_BRASIL_LAT = (-35.0, 6.0)


def _poligono_inmet_no_brasil(poligono: dict[str, Any] | None, contexto: str) -> dict[str, Any] | None:
    """Descarta (com log) polígono do INMET com algum vértice fora do Brasil; o aviso segue sem polígono."""
    if poligono is None:
        return None
    aneis = poligono["coordinates"] if poligono["type"] == "Polygon" else [r for m in poligono["coordinates"] for r in m]
    for anel in aneis:
        for lon, lat in anel:
            if not (_BRASIL_LON[0] <= lon <= _BRASIL_LON[1] and _BRASIL_LAT[0] <= lat <= _BRASIL_LAT[1]):
                _log_aviso(f"polígono do INMET fora do Brasil descartado ({contexto}): vértice ({lon}, {lat})")
                return None
    return poligono


def _tem_valor_temporal(composto: Any, data_iso: Any, hora_curta: Any) -> bool:
    if isinstance(composto, str) and composto.strip():
        return True
    if composto is not None and not isinstance(composto, str):
        return True
    if isinstance(data_iso, str) and data_iso.strip() and isinstance(hora_curta, str) and hora_curta.strip():
        return True
    return False


def _parse_data_hora_inmet(
    campo_composto: Any,
    data_iso: Any,
    hora_curta: Any,
) -> datetime | None:
    """Interpreta horários do INMET preservando deslocamento explícito ou aplicando Brasília (-03:00)."""
    candidato: str | None = None
    if isinstance(campo_composto, str) and campo_composto.strip():
        candidato = campo_composto.strip().replace(" ", "T", 1)
    elif isinstance(data_iso, str) and len(data_iso.strip()) >= 10 and isinstance(hora_curta, str) and hora_curta.strip():
        candidato = f"{data_iso.strip()[:10]}T{hora_curta.strip()}"

    if not candidato:
        return None
    if candidato.endswith("Z"):
        candidato = candidato[:-1] + "+00:00"
    elif "T" in candidato:
        parte_hora = candidato.split("T", 1)[1]
        relogio = parte_hora.split("+")[0].split("-")[0]
        if relogio.count(":") == 1 and len(candidato) >= len("YYYY-MM-DDTHH:MM"):
            idx = len("YYYY-MM-DDTHH:MM")
            candidato = f"{candidato[:idx]}:00{candidato[idx:]}"

    try:
        dt = datetime.fromisoformat(candidato)
    except (ValueError, OverflowError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=FUSO_BRASIL)
    return dt


def _extrair_municipios_inmet(item: dict[str, Any]) -> list[str]:
    vistos: dict[str, None] = {}
    for campo in ("geocodes", "municipios"):
        bruto = item.get(campo)
        if isinstance(bruto, str) and bruto.strip():
            for cod in _RE_GEOCODE_IBGE.findall(bruto):
                vistos.setdefault(cod, None)
        elif isinstance(bruto, list):
            for el in bruto:
                if el is None or isinstance(el, bool):
                    continue
                s = str(el).strip()
                if len(s) == 7 and s.isdigit():
                    vistos.setdefault(s, None)
        if vistos and campo == "geocodes":
            break
    return list(vistos.keys())


def normalizar_avisos_inmet(bruto: Any, agora_utc: datetime) -> list[dict[str, Any]]:
    """Normaliza resposta de `apiprevmet3.inmet.gov.br/avisos/ativos`.

    - Exige ao menos uma chave de lista conhecida (`hoje`/`futuro`/`ativos`); ausência é erro de fonte.
    - Lista conhecida vazia (`[]`) é válida ("sem avisos").
    - Se houver itens e TODOS forem recusados por formato (nenhum por vencimento/encerramento), levanta `ErroFonteAvisos`.
    """
    if not isinstance(bruto, dict):
        raise ErroFonteAvisos("Resposta do INMET não é um objeto JSON")

    listas_presentes = 0
    entradas_brutas: list[Any] = []
    for chave_lista in CHAVES_LISTAS_INMET:
        if chave_lista not in bruto:
            continue
        bloco = bruto[chave_lista]
        if isinstance(bloco, list):
            listas_presentes += 1
            entradas_brutas.extend(bloco)
        elif bloco is not None:
            raise ErroFonteAvisos(f"Campo {chave_lista!r} do INMET não é uma lista ({type(bloco).__name__})")

    if listas_presentes == 0:
        raise ErroFonteAvisos(
            f"Resposta do INMET sem listas conhecidas ({'/'.join(CHAVES_LISTAS_INMET)}); chaves={sorted(bruto.keys())[:6]}"
        )

    if not entradas_brutas:
        return []

    vistos_ids: set[str] = set()
    saida: list[dict[str, Any]] = []
    descartados_validade = 0
    recusados_formato = 0

    for item in entradas_brutas:
        if not isinstance(item, dict):
            recusados_formato += 1
            _log_aviso(f"item INMET não-objeto recusado ({type(item).__name__})")
            continue

        if item.get("encerrado") is True:
            descartados_validade += 1
            continue

        id_aviso = _texto_limpo(item.get("codigo"))
        id_num = item.get("id")
        if id_aviso is None and isinstance(id_num, (int, str)) and not isinstance(id_num, bool) and str(id_num).strip():
            id_aviso = f"inmet:{str(id_num).strip()}"
        if id_aviso is None:
            recusados_formato += 1
            _log_aviso("item INMET sem codigo/id recusado")
            continue
        if id_aviso in vistos_ids:
            continue

        tinha_ini = _tem_valor_temporal(item.get("inicio"), item.get("data_inicio"), item.get("hora_inicio"))
        tinha_fim = _tem_valor_temporal(item.get("fim"), item.get("data_fim"), item.get("hora_fim"))
        dt_ini = _parse_data_hora_inmet(item.get("inicio"), item.get("data_inicio"), item.get("hora_inicio"))
        dt_fim = _parse_data_hora_inmet(item.get("fim"), item.get("data_fim"), item.get("hora_fim"))

        if tinha_fim and dt_fim is None:
            recusados_formato += 1
            _log_aviso(f"item INMET {id_aviso} recusado por horário de fim ilegível: {item.get('fim')!r}")
            continue
        if tinha_ini and dt_ini is None:
            _log_aviso(f"item INMET {id_aviso} com horário de início ilegível descartado: {item.get('inicio')!r}")
        if dt_ini is None and dt_fim is None:
            recusados_formato += 1
            _log_aviso(f"item INMET {id_aviso} recusado sem janela temporal reconhecível")
            continue

        if dt_fim is not None and dt_fim.astimezone(timezone.utc) <= agora_utc:
            descartados_validade += 1
            continue

        vistos_ids.add(id_aviso)
        # Mantém `evento: None` se ausente, sem descartar o aviso (a tela trata)
        evento = _texto_limpo(item.get("descricao")) or _texto_limpo(item.get("evento"))
        severidade = _texto_limpo(item.get("severidade"))

        partes_desc: list[str] = []
        riscos = item.get("riscos")
        if isinstance(riscos, list):
            for r in riscos:
                tr = _texto_limpo(r)
                if tr:
                    partes_desc.append(tr)
        if not partes_desc:
            instrucoes = item.get("instrucoes")
            if isinstance(instrucoes, list):
                for inst in instrucoes:
                    ti = _texto_limpo(inst)
                    if ti:
                        partes_desc.append(ti)
        descricao = " ".join(partes_desc) if partes_desc else None

        saida.append({
            "id": id_aviso,
            "fonte": "inmet",
            "evento": evento,
            "severidade": severidade,
            "inicio": dt_ini.isoformat(timespec="seconds") if dt_ini is not None else None,
            "fim": dt_fim.isoformat(timespec="seconds") if dt_fim is not None else None,
            "descricao": descricao,
            "municipios": _extrair_municipios_inmet(item),
            "poligono": _poligono_inmet_no_brasil(
                validar_poligono_geojson(item.get("poligono"), contexto=id_aviso), id_aviso
            ),
            "movimento": None,
        })

    if entradas_brutas and not saida and descartados_validade == 0 and recusados_formato > 0:
        raise ErroFonteAvisos(
            f"Todos os {len(entradas_brutas)} itens do INMET foram recusados por formato inválido"
        )

    return saida


def _converter_rumo_mov(dir_tok: str) -> int | None:
    limpo = dir_tok.strip().upper()
    if limpo in _BUSSOLA_16_GRAUS:
        return _BUSSOLA_16_GRAUS[limpo]
    if limpo.isdigit() and len(limpo) <= 3:
        ang = int(limpo)
        if 0 <= ang <= 360:
            return ang % 360
    return None


def extrair_movimento_sigmet(item: dict[str, Any]) -> dict[str, int] | None:
    """Extrai `{direcao_graus, velocidade_kmh}` SOMENTE quando o SIGMET declara `MOV` válido.

    `STNR` (estacionário), velocidade zero, sentinelas fora de faixa (ex.: `999`) ou ausência devolvem `None`.
    """
    raw = str(item.get("rawSigmet") or "")
    if raw:
        if re.search(r"\bSTNR\b", raw, re.IGNORECASE):
            return None
        m = _RE_MOV_SIGMET.search(raw)
        if not m:
            return None
        dir_tok = m.group(1).upper()
        vel_num = _para_float_finito(m.group(2))
        unid = m.group(3).upper()
        graus = _converter_rumo_mov(dir_tok)
        if graus is None:
            _log_aviso(f"direção MOV inválida descartada no SIGMET: {dir_tok!r}")
            return None
        if vel_num is None or vel_num <= 0.0:
            return None
        vel_kmh_f = vel_num * NOS_PARA_KMH if unid == "KT" else vel_num
        if not math.isfinite(vel_kmh_f) or vel_kmh_f > VELOCIDADE_MOV_MAX_KMH:
            _log_aviso(f"velocidade MOV fora de faixa descartada no SIGMET: {m.group(2)}{unid}")
            return None
        vel_kmh = int(round(vel_kmh_f))
        return {"direcao_graus": graus, "velocidade_kmh": vel_kmh} if vel_kmh > 0 else None

    dir_est = str(item.get("dir") or "").strip().upper()
    spd_est = item.get("spd")
    if not dir_est or dir_est in ("-", "STNR"):
        return None
    graus = _converter_rumo_mov(dir_est)
    if graus is None:
        _log_aviso(f"campo dir inválido descartado no SIGMET: {dir_est!r}")
        return None
    vel_kt = _para_float_finito(spd_est)
    if vel_kt is None or vel_kt <= 0.0:
        return None
    vel_kmh_f = vel_kt * NOS_PARA_KMH
    if not math.isfinite(vel_kmh_f) or vel_kmh_f > VELOCIDADE_MOV_MAX_KMH:
        _log_aviso(f"campo spd fora de faixa descartado no SIGMET: {spd_est!r}")
        return None
    vel_kmh = int(round(vel_kmh_f))
    return {"direcao_graus": graus, "velocidade_kmh": vel_kmh} if vel_kmh > 0 else None


def _sigmet_pertence_brasil(item: dict[str, Any]) -> bool:
    fir = str(item.get("firId") or "").strip().upper()
    icao = str(item.get("icaoId") or "").strip().upper()
    return fir.startswith("SB") or icao.startswith("SB")


def _parse_epoch_utc(valor: Any) -> datetime | None:
    """Converte epoch numérico/string ou ISO-8601 em UTC sem propagar `ValueError`/`OverflowError`/`OSError`."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        f = _para_float_finito(valor)
        if f is None or f <= 0.0:
            return None
        try:
            dt = datetime.fromtimestamp(f, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
        return dt if 1970 <= dt.year <= 2200 else None
    if isinstance(valor, str):
        txt = valor.strip()
        if not txt:
            return None
        f_str = _para_float_finito(txt)
        if f_str is not None:
            if f_str <= 0.0:
                return None
            try:
                dt_num = datetime.fromtimestamp(f_str, tz=timezone.utc)
                return dt_num if 1970 <= dt_num.year <= 2200 else None
            except (ValueError, OverflowError, OSError):
                return None
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(txt)
            dt_utc = dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            return dt_utc if 1970 <= dt_utc.year <= 2200 else None
        except (ValueError, OverflowError):
            return None
    return None


def _poligono_de_coords_sigmet(item: dict[str, Any], *, contexto: str = "") -> dict[str, Any] | None:
    coords = item.get("coords")
    if coords is None or coords == []:
        return None
    if not isinstance(coords, list) or len(coords) < 3:
        _log_aviso(f"coords SIGMET insuficientes descartadas{f' ({contexto})' if contexto else ''}")
        return None
    anel: list[list[float]] = []
    for pt in coords:
        if not isinstance(pt, dict):
            _log_aviso(f"vértice SIGMET inválido descartado{f' ({contexto})' if contexto else ''}")
            return None
        lon = _para_float_finito(pt.get("lon"))
        lat = _para_float_finito(pt.get("lat"))
        if lon is None or lat is None:
            _log_aviso(f"coordenada SIGMET inválida descartada ({pt!r}){f' em {contexto}' if contexto else ''}")
            return None
        anel.append([lon, lat])
    return validar_poligono_geojson({"type": "Polygon", "coordinates": [anel]}, contexto=contexto)


def normalizar_avisos_sigmet(bruto: Any, agora_utc: datetime) -> list[dict[str, Any]]:
    """Filtra SIGMETs das FIRs brasileiras (`SB*`), descarta cancelamentos/vencidos e normaliza campos."""
    if not isinstance(bruto, list):
        raise ErroFonteAvisos("Resposta ISIGMET da NOAA não é uma lista JSON")

    vistos_ids: set[str] = set()
    saida: list[dict[str, Any]] = []
    candidatos_br = 0
    descartados_validade = 0
    recusados_formato = 0
    nao_objetos = 0

    for item in bruto:
        if not isinstance(item, dict):
            nao_objetos += 1
            _log_aviso(f"item SIGMET não-objeto recusado ({type(item).__name__})")
            continue
        if not _sigmet_pertence_brasil(item):
            continue
        candidatos_br += 1

        raw = _texto_limpo(item.get("rawSigmet"))
        hazard_cod = (_texto_limpo(item.get("hazard")) or "").upper()
        if hazard_cod == "CNL" or (raw and _RE_CNL_SIGMET.search(raw)):
            descartados_validade += 1
            continue

        bruto_ini = item.get("validTimeFrom")
        bruto_fim = item.get("validTimeTo")
        tinha_ini = bruto_ini is not None and bruto_ini != ""
        tinha_fim = bruto_fim is not None and bruto_fim != ""
        dt_ini = _parse_epoch_utc(bruto_ini)
        dt_fim = _parse_epoch_utc(bruto_fim)

        if tinha_fim and dt_fim is None:
            recusados_formato += 1
            _log_aviso(f"SIGMET recusado por validTimeTo inválido: {bruto_fim!r}")
            continue
        if tinha_ini and dt_ini is None:
            _log_aviso(f"SIGMET com validTimeFrom inválido descartado: {bruto_ini!r}")
        if dt_ini is None and dt_fim is None:
            recusados_formato += 1
            _log_aviso("SIGMET recusado sem validTimeFrom/validTimeTo legíveis")
            continue

        if dt_fim is not None and dt_fim <= agora_utc:
            descartados_validade += 1
            continue

        fir = (_texto_limpo(item.get("firId")) or _texto_limpo(item.get("icaoId")) or "SB").upper()
        serie = _texto_limpo(str(item.get("seriesId") or "")) or "0"
        chave_ini = int(dt_ini.timestamp()) if dt_ini is not None else int(dt_fim.timestamp() if dt_fim else 0)
        id_sig = f"sigmet:{fir}:{serie}:{chave_ini}"
        if id_sig in vistos_ids:
            continue
        vistos_ids.add(id_sig)

        qualif = _texto_limpo(item.get("qualifier"))
        if hazard_cod:
            base_ev = _NOMES_HAZARD_SIGMET.get(hazard_cod, hazard_cod)
            evento: str | None = f"{base_ev} [{qualif}]" if qualif and qualif not in base_ev else base_ev
        else:
            # Mantém `evento: None` quando ausente na origem
            evento = None

        saida.append({
            "id": id_sig,
            "fonte": "sigmet",
            "evento": evento,
            "severidade": qualif,
            "inicio": dt_ini.strftime("%Y-%m-%dT%H:%M:%SZ") if dt_ini is not None else None,
            "fim": dt_fim.strftime("%Y-%m-%dT%H:%M:%SZ") if dt_fim is not None else None,
            "descricao": raw,
            "municipios": [],
            "poligono": _poligono_de_coords_sigmet(item, contexto=id_sig),
            "movimento": extrair_movimento_sigmet(item),
        })

    if bruto and nao_objetos == len(bruto):
        raise ErroFonteAvisos(f"Todos os {len(bruto)} elementos do ISIGMET são inválidos")
    if candidatos_br > 0 and not saida and descartados_validade == 0 and recusados_formato > 0:
        raise ErroFonteAvisos(f"Todos os {candidatos_br} SIGMETs brasileiros foram recusados por formato inválido")

    return saida


def _item_ainda_vigente(item: dict[str, Any], agora_utc: datetime) -> bool:
    fim_str = item.get("fim")
    if not isinstance(fim_str, str) or not fim_str.strip():
        return True
    txt = fim_str.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt_fim = datetime.fromisoformat(txt)
    except (ValueError, OverflowError):
        return False
    if dt_fim.tzinfo is None:
        dt_fim = dt_fim.replace(tzinfo=FUSO_BRASIL)
    return dt_fim.astimezone(timezone.utc) > agora_utc


def _carregar_anteriores_vigentes(
    pasta_resolvida: Path,
    arq_avisos: Path,
    arq_parcial: Path,
    agora_utc: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None, bool, set[str]]:
    """Lê `avisos.json` anterior e identifica quais provedores já tiveram consulta válida."""
    at_ant: str | None = None
    par_estado: str | None = None
    par_motivo: str | None = None
    if arq_parcial.is_file():
        try:
            par = ler_json(arq_parcial)
            if isinstance(par, dict):
                if isinstance(par.get("atualizado_em"), str):
                    at_ant = par["atualizado_em"]
                if isinstance(par.get("estado"), str):
                    par_estado = par["estado"]
                if isinstance(par.get("motivo"), str):
                    par_motivo = par["motivo"]
        except (OSError, ValueError):
            at_ant = None

    with _lock_estado_avisos:
        ja_vistas = set(_fontes_ja_consultadas.get(pasta_resolvida, set()))

    if par_estado == "ok":
        ja_vistas.update(("inmet", "sigmet"))

    if not arq_avisos.is_file():
        return [], [], at_ant, False, ja_vistas

    try:
        doc = ler_json(arq_avisos)
    except (OSError, ValueError):
        return [], [], at_ant, False, ja_vistas
    if not isinstance(doc, dict) or not isinstance(doc.get("itens"), list):
        return [], [], at_ant, False, ja_vistas

    if at_ant is None and isinstance(doc.get("gerado_em"), str):
        at_ant = doc["gerado_em"]

    todos_itens = [it for it in doc["itens"] if isinstance(it, dict)]
    if any(it.get("fonte") == "inmet" for it in todos_itens):
        ja_vistas.add("inmet")
    if any(it.get("fonte") == "sigmet" for it in todos_itens):
        ja_vistas.add("sigmet")
    # Se havia arquivo sem memória em processo novo, infere pelo texto de `parcial/avisos.json` qual fonte já respondeu
    if par_motivo:
        if re.search(r"(?:atualizados|mantidos) \d+ do INMET", par_motivo):
            ja_vistas.add("inmet")
        if re.search(r"(?:atualizados|mantidos) \d+ do SIGMET", par_motivo):
            ja_vistas.add("sigmet")

    ant_inmet = [
        it for it in todos_itens
        if it.get("fonte") == "inmet" and _item_ainda_vigente(it, agora_utc)
    ]
    ant_sigmet = [
        it for it in todos_itens
        if it.get("fonte") == "sigmet" and _item_ainda_vigente(it, agora_utc)
    ]
    return ant_inmet, ant_sigmet, at_ant, True, ja_vistas


def _registrar_fontes_consultadas(pasta_resolvida: Path, fontes: set[str]) -> None:
    if not fontes:
        return
    with _lock_estado_avisos:
        while len(_fontes_ja_consultadas) >= _MAX_PASTAS_MEM and pasta_resolvida not in _fontes_ja_consultadas:
            _fontes_ja_consultadas.pop(next(iter(_fontes_ja_consultadas)))
        atual = _fontes_ja_consultadas.setdefault(pasta_resolvida, set())
        atual.update(fontes)


def consulta_atrasada(atualizado_em: str | None, agora: datetime) -> bool:
    """Retorna `True` quando a última consulta bem-sucedida tem mais de 45 minutos."""
    if not isinstance(atualizado_em, str) or not atualizado_em.strip():
        return True
    txt = atualizado_em.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt_ref = datetime.fromisoformat(txt)
    except (ValueError, OverflowError):
        return True
    if dt_ref.tzinfo is None:
        dt_ref = dt_ref.replace(tzinfo=FUSO_BRASIL)
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=FUSO_BRASIL)
    return (agora.astimezone(timezone.utc) - dt_ref.astimezone(timezone.utc)).total_seconds() > LIMITE_ATRASO_CONSULTA_SEG


def _idade_minutos(atualizado_em: str | None, agora_utc: datetime) -> int | None:
    if not isinstance(atualizado_em, str) or not atualizado_em.strip():
        return None
    txt = atualizado_em.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt_ref = datetime.fromisoformat(txt)
    except (ValueError, OverflowError):
        return None
    if dt_ref.tzinfo is None:
        dt_ref = dt_ref.replace(tzinfo=FUSO_BRASIL)
    return max(0, int((agora_utc - dt_ref.astimezone(timezone.utc)).total_seconds() // 60))


def atualizar(
    pasta_camadas: Path,
    agora: datetime,
    *,
    transporte: TransporteBinario | None = None,
) -> dict[str, Any]:
    """Coleta INMET e SIGMET, grava `pasta_camadas/avisos.json` de forma atômica e devolve o bloco do índice."""
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=FUSO_BRASIL)
    agora_utc = agora.astimezone(timezone.utc)
    agora_iso = agora.isoformat(timespec="seconds")

    pasta_camadas.mkdir(parents=True, exist_ok=True)
    pasta_resolvida = pasta_camadas.resolve()
    arq_avisos = pasta_camadas / "avisos.json"
    arq_parcial = pasta_camadas / "parcial" / "avisos.json"

    ant_inmet, ant_sigmet, at_ant, tinha_arquivo, ja_consultadas = _carregar_anteriores_vigentes(
        pasta_resolvida, arq_avisos, arq_parcial, agora_utc
    )

    erro_inmet: str | None = None
    erro_sigmet: str | None = None
    itens_inmet: list[dict[str, Any]] = []
    itens_sigmet: list[dict[str, Any]] = []
    novas_ok: set[str] = set()

    try:
        bruto_inmet = baixar_json_limitado(URL_INMET_ATIVOS, transporte=transporte, user_agent=USER_AGENT_INMET)
        itens_inmet = normalizar_avisos_inmet(bruto_inmet, agora_utc)
        novas_ok.add("inmet")
    except ErroFonteAvisos as exc:
        erro_inmet = str(exc)
        itens_inmet = ant_inmet

    try:
        bruto_sigmet = baixar_json_limitado(URL_NOAA_ISIGMET, transporte=transporte)
        itens_sigmet = normalizar_avisos_sigmet(bruto_sigmet, agora_utc)
        novas_ok.add("sigmet")
    except ErroFonteAvisos as exc:
        erro_sigmet = str(exc)
        itens_sigmet = ant_sigmet

    _registrar_fontes_consultadas(pasta_resolvida, ja_consultadas | novas_ok)

    # Ambos os provedores falharam
    if erro_inmet is not None and erro_sigmet is not None:
        itens_preservados = itens_inmet + itens_sigmet
        if tinha_arquivo and at_ant is not None:
            gravar_json_atomico(
                arq_avisos,
                {"gerado_em": at_ant, "itens": itens_preservados},
                indent=2,
            )
            idade_m = _idade_minutos(at_ant, agora_utc)
            prefixo_idade = (
                f"Última consulta há {idade_m} min (> 45 min); "
                if consulta_atrasada(at_ant, agora) and idade_m is not None
                else ""
            )
            return {
                "estado": "atrasado",
                "motivo": f"{prefixo_idade}INMET e SIGMET indisponíveis (mantidos vigentes anteriores): INMET={erro_inmet}; SIGMET={erro_sigmet}",
                "fonte": FONTE_NOME,
                "credito": CREDITO_TEXTO,
                "link": LINK_FONTE,
                "atualizado_em": at_ant,
                "total": len(itens_preservados),
                "_falha": True,
            }
        # Nunca houve consulta bem-sucedida: total = null (0 seria lido como "sem avisos") e sem criar avisos.json
        return {
            "estado": "indisponivel",
            "motivo": f"INMET e SIGMET indisponíveis: INMET={erro_inmet}; SIGMET={erro_sigmet}",
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": None,
            "total": None,
            "_falha": True,
        }

    itens_combinados = itens_inmet + itens_sigmet
    gravar_json_atomico(
        arq_avisos,
        {"gerado_em": agora_iso, "itens": itens_combinados},
        indent=2,
    )

    # Um dos dois provedores falhou: o outro não é apagado e `motivo` diz se o que falhou nunca foi consultado ou quantos manteve
    if erro_inmet is not None:
        ref_ant = at_ant or agora_iso
        sufixo_45 = " (consulta completa > 45 min)" if (at_ant is not None and consulta_atrasada(at_ant, agora)) else ""
        detalhe_inmet = (
            f"mantidos {len(itens_inmet)} do INMET"
            if "inmet" in ja_consultadas
            else "INMET ainda nunca foi consultado"
        )
        return {
            "estado": "atrasado",
            "motivo": (
                f"Falha no INMET{sufixo_45} ({erro_inmet}); {detalhe_inmet} "
                f"e atualizados {len(itens_sigmet)} do SIGMET"
            ),
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": ref_ant,
            "total": len(itens_combinados),
            "_falha": True,
        }
    if erro_sigmet is not None:
        ref_ant = at_ant or agora_iso
        sufixo_45 = " (consulta completa > 45 min)" if (at_ant is not None and consulta_atrasada(at_ant, agora)) else ""
        detalhe_sigmet = (
            f"mantidos {len(itens_sigmet)} do SIGMET"
            if "sigmet" in ja_consultadas
            else "SIGMET ainda nunca foi consultado"
        )
        return {
            "estado": "atrasado",
            "motivo": (
                f"Falha no SIGMET{sufixo_45} ({erro_sigmet}); atualizados {len(itens_inmet)} do INMET "
                f"e {detalhe_sigmet}"
            ),
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": ref_ant,
            "total": len(itens_combinados),
            "_falha": True,
        }

    return {
        "estado": "ok",
        "motivo": None,
        "fonte": FONTE_NOME,
        "credito": CREDITO_TEXTO,
        "link": LINK_FONTE,
        "atualizado_em": agora_iso,
        "total": len(itens_combinados),
    }
