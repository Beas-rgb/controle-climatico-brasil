"""Camada de radar/chuva observada (v3.4): RainViewer Weather Maps API em EPSG:3857.

Consulta `weather-maps.json`, valida estritamente `host` e `path` recebidos, respeita o teto de
100 requisições/minuto, grava de forma atômica os quadros nacionais 512x512 (zoom 3 centrado em
-14, -54, cobrindo integralmente o Brasil) das últimas 2 horas e a máscara `cobertura.png`.
"""
from __future__ import annotations

import http.client
import json
import math
import os
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PASTA_COLETOR = Path(__file__).resolve().parent
if str(_PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(_PASTA_COLETOR))

from io_atomico import FUSO_BRASIL, USER_AGENT_PADRAO, ler_json, resumir_url  # noqa: E402

FONTE_NOME = "RainViewer Weather Maps API"
CREDITO_TEXTO = "Weather radar data provided by RainViewer"
LINK_FONTE = "https://www.rainviewer.com/api.html"

URL_WEATHER_MAPS = "https://api.rainviewer.com/public/weather-maps.json"
SUFIXO_QUADRO_NACIONAL = "/512/3/-14.0/-54.0/2/1_1.png"
CAMINHO_COBERTURA_NACIONAL = "/v2/coverage/0/512/3/-14.0/-54.0/0/0_0.png"
ARQUIVO_COBERTURA = "cobertura.png"

CENTRO_LAT_GRAUS = -14.0
CENTRO_LON_GRAUS = -54.0
ZOOM_QUADRO = 3                  # contrato: nunca zoom > 7
TAMANHO_QUADRO_PX = 512
RAIO_MERCATOR_M = 6378137.0
CIRCUNFERENCIA_MERCATOR_M = 2.0 * math.pi * RAIO_MERCATOR_M  # 40075016.68557849 m (~40075016.69 m)

# Extremos oficiais do Brasil (IBGE: Monte Caburaí +5.27°, Chuí -33.75°, Nascente Moa -73.99°, Seixas -34.79° / Noronha -32.40°)
LIMITES_BRASIL_GRAUS = (-73.99, -33.75, -32.40, 5.27)

JANELA_HISTORICO_SEG = 2 * 3600        # últimas 2 horas
LIMITE_ATRASO_SEG = 30 * 60            # > 30 min do último quadro -> atrasado
TTL_COBERTURA_SEG = 6 * 3600           # atualiza máscara de cobertura a cada 6 h
LIMITE_DOWNLOAD_BYTES = 5 * 1024 * 1024
TIMEOUT_HTTP_SEG = 18.0

LIMITE_PUBLICADO_POR_MINUTO = 100
TETO_SEGURO_POR_MINUTO = 90            # folga sob os 100/min publicados pelo RainViewer
JANELA_TAXA_SEG = 60.0

_ASSINATURA_PNG = b"\x89PNG\r\n\x1a\n"
_CAUDA_IEND_PNG = b"\x00\x00\x00\x00IEND\xaeB`\x82"
_HOSTS_PERMITIDOS = {"tilecache.rainviewer.com"}
_RE_PATH_RADAR = re.compile(r"^/v2/radar/[A-Za-z0-9_-]{1,64}$")
_RE_ARQUIVO_QUADRO = re.compile(r"^(\d{8}T\d{4}Z)\.png$")

_contador_tmp = 0
_lock_tmp = threading.Lock()


class ErroFonteRadar(Exception):
    """Falha operacional de rede, HTTP ou formato externo do RainViewer."""


TransporteBinario = Callable[[str, float, int], tuple[int, bytes, dict[str, str]]]


class LimitadorRainViewer:
    """Controla janela deslizante de 60 s para nunca exceder o limite de 100 req/min do RainViewer."""

    def __init__(
        self,
        *,
        teto_por_minuto: int = TETO_SEGURO_POR_MINUTO,
        janela_seg: float = JANELA_TAXA_SEG,
        relogio_mono: Callable[[], float] = time.monotonic,
        dormir: Callable[[float], None] = time.sleep,
    ) -> None:
        self.teto_por_minuto = max(1, int(teto_por_minuto))
        self.janela_seg = float(janela_seg)
        self._agora = relogio_mono
        self._dormir = dormir
        self._lock = threading.Lock()
        self._disparos: list[float] = []

    def adquirir(self) -> None:
        while True:
            with self._lock:
                agora = self._agora()
                self._disparos = [t for t in self._disparos if agora - t < self.janela_seg]
                if len(self._disparos) < self.teto_por_minuto:
                    self._disparos.append(agora)
                    return
                espera = max(0.01, (self._disparos[0] + self.janela_seg) - agora)
            self._dormir(min(espera, 1.0))

    def disparos_na_janela(self) -> int:
        with self._lock:
            agora = self._agora()
            self._disparos = [t for t in self._disparos if agora - t < self.janela_seg]
            return len(self._disparos)


LIMITADOR_GLOBAL_RV = LimitadorRainViewer()


def calcular_bbox_3857_quadro(
    lat_centro: float = CENTRO_LAT_GRAUS,
    lon_centro: float = CENTRO_LON_GRAUS,
    zoom: int = ZOOM_QUADRO,
) -> list[float]:
    """Calcula `[xmin, ymin, xmax, ymax]` em EPSG:3857 do quadro centrado (largura = 40075016.69 / 2^z m)."""
    if not (0 <= zoom <= 7):
        raise ValueError(f"Zoom do RainViewer fora do permitido (0..7): {zoom}")
    cx = RAIO_MERCATOR_M * math.radians(lon_centro)
    cy = RAIO_MERCATOR_M * math.log(math.tan(math.pi / 4.0 + math.radians(lat_centro) / 2.0))
    largura_m = CIRCUNFERENCIA_MERCATOR_M / float(1 << zoom)
    meia = largura_m / 2.0
    return [
        round(cx - meia, 2),
        round(cy - meia, 2),
        round(cx + meia, 2),
        round(cy + meia, 2),
    ]


def bbox_3857_para_graus(bbox_3857: list[float]) -> tuple[float, float, float, float]:
    """Converte `[xmin, ymin, xmax, ymax]` de EPSG:3857 para `(lon_min, lat_min, lon_max, lat_max)` em graus."""
    xmin, ymin, xmax, ymax = (float(v) for v in bbox_3857)
    lon_min = math.degrees(xmin / RAIO_MERCATOR_M)
    lon_max = math.degrees(xmax / RAIO_MERCATOR_M)
    lat_min = math.degrees(2.0 * math.atan(math.exp(ymin / RAIO_MERCATOR_M)) - math.pi / 2.0)
    lat_max = math.degrees(2.0 * math.atan(math.exp(ymax / RAIO_MERCATOR_M)) - math.pi / 2.0)
    return (round(lon_min, 4), round(lat_min, 4), round(lon_max, 4), round(lat_max, 4))


def quadro_cobre_brasil(bbox_3857: list[float]) -> bool:
    """Verifica matematicamente se o quadro EPSG:3857 cobre todos os extremos do território brasileiro."""
    lon_min, lat_min, lon_max, lat_max = bbox_3857_para_graus(bbox_3857)
    br_lon_min, br_lat_min, br_lon_max, br_lat_max = LIMITES_BRASIL_GRAUS
    return (
        lon_min <= br_lon_min
        and lat_min <= br_lat_min
        and lon_max >= br_lon_max
        and lat_max >= br_lat_max
    )


BBOX_3857_NACIONAL: list[float] = calcular_bbox_3857_quadro()
assert quadro_cobre_brasil(BBOX_3857_NACIONAL), f"BBOX {BBOX_3857_NACIONAL} não cobre o Brasil"


def validar_host_rainviewer(host_bruto: Any) -> str:
    """Aceita apenas URL `https://` sem credenciais/porta/caminho, em domínio oficial do RainViewer."""
    if not isinstance(host_bruto, str) or not host_bruto.strip():
        raise ErroFonteRadar(f"Host RainViewer ausente ou inválido: {host_bruto!r}")
    partes = urllib.parse.urlsplit(host_bruto.strip())
    hostname = (partes.hostname or "").lower()
    host_permitido = hostname in _HOSTS_PERMITIDOS or hostname.endswith(".rainviewer.com")
    if (
        partes.scheme != "https"
        or not host_permitido
        or partes.username is not None
        or partes.password is not None
        or partes.port is not None
        or partes.path not in ("", "/")
        or partes.query
        or partes.fragment
    ):
        raise ErroFonteRadar(f"Host RainViewer recusado na validação de segurança: {host_bruto!r}")
    return f"https://{hostname}"


def validar_path_rainviewer(path_bruto: Any) -> str:
    """Valida caminho `/v2/radar/<token>` recebido no JSON do RainViewer contra traversal/injeção."""
    if not isinstance(path_bruto, str):
        raise ErroFonteRadar(f"Path RainViewer inválido: {path_bruto!r}")
    limpo = path_bruto.strip()
    if not _RE_PATH_RADAR.match(limpo):
        raise ErroFonteRadar(f"Path RainViewer fora do padrão esperado: {path_bruto!r}")
    return limpo


def validar_png_radar(
    dados: bytes,
    *,
    largura_esperada: int = TAMANHO_QUADRO_PX,
    altura_esperada: int = TAMANHO_QUADRO_PX,
) -> tuple[int, int]:
    """Valida assinatura PNG, teto de 5 MB, chunk IHDR (512x512) e marcador final IEND."""
    if len(dados) > LIMITE_DOWNLOAD_BYTES:
        raise ErroFonteRadar(f"PNG excede {LIMITE_DOWNLOAD_BYTES} bytes ({len(dados)} B)")
    if len(dados) < 33 or dados[:8] != _ASSINATURA_PNG:
        raise ErroFonteRadar("Assinatura PNG inválida")
    tam_ihdr = struct.unpack(">I", dados[8:12])[0]
    if tam_ihdr != 13 or dados[12:16] != b"IHDR":
        raise ErroFonteRadar("Cabeçalho IHDR PNG ausente ou inválido")
    largura, altura = struct.unpack(">II", dados[16:24])
    if (largura, altura) != (largura_esperada, altura_esperada):
        raise ErroFonteRadar(
            f"Dimensões PNG inesperadas: {largura}x{altura} (esperado {largura_esperada}x{altura_esperada})"
        )
    if dados[-12:] != _CAUDA_IEND_PNG:
        raise ErroFonteRadar("PNG truncado (chunk IEND final ausente)")
    return largura, altura


def _proximo_sufixo() -> int:
    global _contador_tmp
    with _lock_tmp:
        _contador_tmp += 1
        return _contador_tmp


def gravar_bytes_atomico(caminho: Path, dados: bytes) -> None:
    """Grava bytes em temporário no mesmo diretório com fsync e aplica os.replace atômico."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    sufixo = _proximo_sufixo()
    tmp = caminho.with_name(f"{caminho.name}.{os.getpid()}.{threading.get_ident()}.{sufixo}.tmp")
    try:
        with open(tmp, "wb") as arq:
            arq.write(dados)
            arq.flush()
            os.fsync(arq.fileno())

        ultimo_erro: PermissionError | None = None
        for tentativa in range(6):
            try:
                os.replace(tmp, caminho)
                ultimo_erro = None
                break
            except PermissionError as exc:
                ultimo_erro = exc
                time.sleep(0.04 * (tentativa + 1))
        if ultimo_erro is not None:
            raise ultimo_erro
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def baixar_binario_limitado(
    url: str,
    timeout: float = TIMEOUT_HTTP_SEG,
    max_bytes: int = LIMITE_DOWNLOAD_BYTES,
) -> tuple[int, bytes, dict[str, str]]:
    """Executa GET HTTP com User-Agent genérico e limite de 5 MB (incluindo descompressão gzip)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT_PADRAO,
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
        },
    )
    url_curta = resumir_url(url)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            cl_str = (hdrs.get("content-length") or "").strip()
            if cl_str.isdigit() and (len(cl_str) > 12 or int(cl_str) > max_bytes):
                raise ErroFonteRadar(
                    f"Content-Length ({cl_str[:24]} B) acima do limite de {max_bytes} B em {url_curta}"
                )
            bruto = resp.read(max_bytes + 1)
            if len(bruto) > max_bytes:
                raise ErroFonteRadar(f"Resposta excedeu o limite de {max_bytes} B em {url_curta}")
            if hdrs.get("content-encoding", "").lower() == "gzip":
                try:
                    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    descomp = dec.decompress(bruto, max_bytes + 1)
                    if dec.unconsumed_tail or len(descomp) > max_bytes:
                        raise ErroFonteRadar(
                            f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}"
                        )
                    resto = dec.flush()
                    if len(descomp) + len(resto) > max_bytes:
                        raise ErroFonteRadar(
                            f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}"
                        )
                    bruto = descomp + resto
                except zlib.error as exc:
                    raise ErroFonteRadar(f"Gzip inválido em {url_curta}: {exc}") from exc
            return resp.status, bruto, hdrs
    except urllib.error.HTTPError as exc:
        msg = f"HTTP {exc.code} ({exc.reason}) em {url_curta}"
        print(f"[radar] {msg}", file=sys.stderr, flush=True)
        raise ErroFonteRadar(msg) from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        msg = f"Falha de rede em {url_curta}: {exc}"
        print(f"[radar] {msg}", file=sys.stderr, flush=True)
        raise ErroFonteRadar(msg) from exc


def nome_arquivo_quadro(instante_utc: datetime) -> str:
    return instante_utc.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ.png")


def _instante_de_nome_arquivo(nome: str) -> datetime | None:
    m = _RE_ARQUIVO_QUADRO.match(nome)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%dT%H%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _cobertura_valida_em_disco(caminho_cob: Path) -> bool:
    if not caminho_cob.is_file():
        return False
    try:
        validar_png_radar(caminho_cob.read_bytes())
        return True
    except (OSError, ErroFonteRadar):
        return False


def _carregar_quadros_disco(
    pasta_radar: Path,
    pasta_parcial: Path,
    *,
    inicio_janela_utc: datetime | None,
    fim_janela_utc: datetime,
) -> tuple[list[dict[str, str]], str | None]:
    anterior_atualizado: str | None = None
    arq_parcial = pasta_parcial / "radar.json"
    if arq_parcial.is_file():
        try:
            bloco_ant = ler_json(arq_parcial)
            if isinstance(bloco_ant, dict) and isinstance(bloco_ant.get("atualizado_em"), str):
                anterior_atualizado = bloco_ant["atualizado_em"]
        except (OSError, ValueError):
            anterior_atualizado = None

    if not pasta_radar.is_dir():
        return [], anterior_atualizado

    por_instante: dict[datetime, str] = {}
    for arq in sorted(pasta_radar.iterdir()):
        if not arq.is_file() or arq.name == ARQUIVO_COBERTURA:
            continue
        inst = _instante_de_nome_arquivo(arq.name)
        if inst is None or inst > fim_janela_utc:
            continue
        if inicio_janela_utc is not None and inst < inicio_janela_utc:
            continue
        try:
            validar_png_radar(arq.read_bytes())
        except (OSError, ErroFonteRadar):
            continue
        por_instante[inst] = arq.name

    quadros = [
        {"horario": inst.strftime("%Y-%m-%dT%H:%M:%SZ"), "arquivo": por_instante[inst]}
        for inst in sorted(por_instante)
    ]
    return quadros, anterior_atualizado


def atualizar(
    pasta_camadas: Path,
    agora: datetime,
    *,
    transporte: TransporteBinario | None = None,
    limitador: LimitadorRainViewer | None = None,
) -> dict[str, Any]:
    """Atualiza quadros PNG das últimas 2 h + `cobertura.png` em `pasta_camadas/radar/` e devolve o bloco."""
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=FUSO_BRASIL)
    agora_utc = agora.astimezone(timezone.utc)
    agora_iso = agora.isoformat(timespec="seconds")
    inicio_utc = agora_utc - timedelta(seconds=JANELA_HISTORICO_SEG)
    teto_utc = agora_utc + timedelta(minutes=5)

    pasta_radar = pasta_camadas / "radar"
    pasta_parcial = pasta_camadas / "parcial"
    pasta_radar.mkdir(parents=True, exist_ok=True)
    caminho_cob = pasta_radar / ARQUIVO_COBERTURA

    fn_http = transporte or baixar_binario_limitado
    lim = limitador or LIMITADOR_GLOBAL_RV

    def _get(url: str) -> tuple[int, bytes, dict[str, str]]:
        lim.adquirir()
        return fn_http(url, TIMEOUT_HTTP_SEG, LIMITE_DOWNLOAD_BYTES)

    try:
        _, bruto_meta, _ = _get(URL_WEATHER_MAPS)
        try:
            meta = json.loads(bruto_meta.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ErroFonteRadar(f"JSON inválido em weather-maps.json: {exc}") from exc
        if not isinstance(meta, dict):
            raise ErroFonteRadar("weather-maps.json não retornou objeto JSON")

        host = validar_host_rainviewer(meta.get("host"))
        radar_obj = meta.get("radar")
        lista_past = radar_obj.get("past") if isinstance(radar_obj, dict) else None
        if not isinstance(lista_past, list):
            raise ErroFonteRadar("Campo radar.past ausente ou inválido em weather-maps.json")

        entradas_validas: list[tuple[datetime, str]] = []
        fora_da_janela = 0
        recusados_item = 0
        for item in lista_past:
            if not isinstance(item, dict):
                recusados_item += 1
                print(f"[radar] item inválido em radar.past descartado: {type(item).__name__}", file=sys.stderr, flush=True)
                continue
            ts_raw = item.get("time")
            if ts_raw is None or isinstance(ts_raw, bool):
                recusados_item += 1
                print(f"[radar] item sem time válido em radar.past descartado: {ts_raw!r}", file=sys.stderr, flush=True)
                continue
            try:
                ts_f = float(ts_raw)
                if not math.isfinite(ts_f) or ts_f <= 0:
                    raise ValueError(f"epoch fora de faixa: {ts_raw!r}")
                inst = datetime.fromtimestamp(ts_f, tz=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                recusados_item += 1
                print(f"[radar] timestamp inválido em radar.past descartado ({ts_raw!r}): {exc}", file=sys.stderr, flush=True)
                continue
            try:
                caminho_quadro = validar_path_rainviewer(item.get("path"))
            except ErroFonteRadar as exc:
                recusados_item += 1
                print(f"[radar] {exc}", file=sys.stderr, flush=True)
                continue
            if inicio_utc <= inst <= teto_utc:
                entradas_validas.append((inst, caminho_quadro))
            else:
                fora_da_janela += 1
        if lista_past and not entradas_validas and fora_da_janela == 0 and recusados_item > 0:
            raise ErroFonteRadar(f"Todos os {len(lista_past)} itens de radar.past foram recusados por formato inválido")
        entradas_validas.sort(key=lambda par: par[0])
    except ErroFonteRadar as exc:
        quadros_ant, at_ant = _carregar_quadros_disco(
            pasta_radar, pasta_parcial, inicio_janela_utc=inicio_utc, fim_janela_utc=teto_utc
        )
        if not quadros_ant:
            quadros_ant, at_ant = _carregar_quadros_disco(
                pasta_radar, pasta_parcial, inicio_janela_utc=None, fim_janela_utc=teto_utc
            )
        tem_cob = _cobertura_valida_em_disco(caminho_cob)
        estado_err = "atrasado" if quadros_ant else "indisponivel"
        motivo_err = (
            f"Falha ao consultar RainViewer (mantidos {len(quadros_ant)} quadros anteriores): {exc}"
            if quadros_ant
            else f"Falha ao consultar RainViewer: {exc}"
        )
        return {
            "estado": estado_err,
            "motivo": motivo_err,
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": at_ant,
            "bbox_3857": list(BBOX_3857_NACIONAL),
            "cobertura": ARQUIVO_COBERTURA if tem_cob else None,
            "quadros": quadros_ant,
            "_falha": True,
        }

    # Máscara de cobertura: baixa se ausente ou com mais de 6 h
    precisa_cob = not _cobertura_valida_em_disco(caminho_cob)
    if not precisa_cob:
        try:
            idade_cob = time.time() - caminho_cob.stat().st_mtime
            precisa_cob = idade_cob > TTL_COBERTURA_SEG or idade_cob < -60.0
        except OSError:
            precisa_cob = True

    if precisa_cob:
        url_cob = f"{host}{CAMINHO_COBERTURA_NACIONAL}"
        try:
            _, png_cob, _ = _get(url_cob)
            validar_png_radar(png_cob)
            gravar_bytes_atomico(caminho_cob, png_cob)
        except ErroFonteRadar as exc:
            print(f"[radar] aviso ao atualizar cobertura.png: {exc}", file=sys.stderr, flush=True)

    tem_cob_final = _cobertura_valida_em_disco(caminho_cob)
    quadros_finais: list[dict[str, str]] = []
    ultimo_instante: datetime | None = None
    erros_quadros: list[str] = []

    # Dedup por minuto UTC mantendo o mais recente
    por_nome: dict[str, tuple[datetime, str]] = {}
    for inst, path_rv in entradas_validas:
        por_nome[nome_arquivo_quadro(inst)] = (inst, path_rv)

    for nome_arq in sorted(por_nome):
        inst, path_rv = por_nome[nome_arq]
        caminho_arq = pasta_radar / nome_arq
        ja_valido = False
        if caminho_arq.is_file():
            try:
                validar_png_radar(caminho_arq.read_bytes())
                ja_valido = True
            except (OSError, ErroFonteRadar):
                ja_valido = False

        if not ja_valido:
            url_quadro = f"{host}{path_rv}{SUFIXO_QUADRO_NACIONAL}"
            try:
                _, png_bytes, _ = _get(url_quadro)
                validar_png_radar(png_bytes)
                gravar_bytes_atomico(caminho_arq, png_bytes)
            except ErroFonteRadar as exc:
                erros_quadros.append(f"{nome_arq}: {exc}")
                print(f"[radar] aviso em {nome_arq}: {exc}", file=sys.stderr, flush=True)
                continue

        quadros_finais.append({
            "horario": inst.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "arquivo": nome_arq,
        })
        ultimo_instante = inst

    if not quadros_finais:
        quadros_ant, at_ant = _carregar_quadros_disco(
            pasta_radar, pasta_parcial, inicio_janela_utc=None, fim_janela_utc=teto_utc
        )
        detalhe = erros_quadros[-1] if erros_quadros else "nenhum quadro publicado nas últimas 2 h"
        if quadros_ant:
            return {
                "estado": "atrasado",
                "motivo": f"Sem quadros novos do RainViewer ({detalhe}); mantidos {len(quadros_ant)} anteriores",
                "fonte": FONTE_NOME,
                "credito": CREDITO_TEXTO,
                "link": LINK_FONTE,
                "atualizado_em": at_ant or agora_iso,
                "bbox_3857": list(BBOX_3857_NACIONAL),
                "cobertura": ARQUIVO_COBERTURA if tem_cob_final else None,
                "quadros": quadros_ant,
            }
        return {
            "estado": "indisponivel",
            "motivo": f"Nenhum quadro utilizável nas últimas 2 h ({detalhe})",
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": agora_iso,
            "bbox_3857": list(BBOX_3857_NACIONAL),
            "cobertura": ARQUIVO_COBERTURA if tem_cob_final else None,
            "quadros": [],
        }

    assert ultimo_instante is not None
    idade_seg = (agora_utc - ultimo_instante).total_seconds()
    if idade_seg > LIMITE_ATRASO_SEG:
        estado = "atrasado"
        motivo: str | None = f"Último quadro de radar há {int(idade_seg // 60)} min (limite 30 min)"
    else:
        estado = "ok"
        motivo = None

    return {
        "estado": estado,
        "motivo": motivo,
        "fonte": FONTE_NOME,
        "credito": CREDITO_TEXTO,
        "link": LINK_FONTE,
        "atualizado_em": agora_iso,
        "bbox_3857": list(BBOX_3857_NACIONAL),
        "cobertura": ARQUIVO_COBERTURA if tem_cob_final else None,
        "quadros": quadros_finais,
    }
