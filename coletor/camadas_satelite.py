"""Camada de satélite (v3.4): NASA GIBS GOES-East ABI Band 13 Clean Infrared em EPSG:3857.

Consulta previamente o domínio de tempo publicado pelo GIBS antes de baixar cada quadro JPEG
(972x1024) do recorte do Brasil, recusa imagens em branco, valida assinatura/dimensões e mantém
as últimas 3 horas de quadros observados com gravação atômica.

Resolução: o nível 6 do GIBS tem ~2446 m/px, ou ~1820x1920 px na área; 972x1024 (o dobro do antigo
486x512, mesma proporção) é o menor tamanho que traz detalhe real a mais, com ~220 KB por quadro.

Transição 486x512 -> 972x1024: o índice nunca mistura os dois tamanhos. Enquanto houver quadros
antigos e menos de `MIN_NOVOS_PARA_PUBLICAR` novos, os novos vão para `satelite_hd/` (fora do índice)
e o índice segue com os antigos; com novos suficientes eles são promovidos para `satelite/` e o
índice passa a listar só os novos. Por passada baixa no máximo `MAX_BAIXAR_POR_PASSADA` quadros
(os mais recentes primeiro), dentro de `ORCAMENTO_PASSADA_SEG`.
"""
from __future__ import annotations

import http.client
import os
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PASTA_COLETOR = Path(__file__).resolve().parent
if str(_PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(_PASTA_COLETOR))

from io_atomico import FUSO_BRASIL, USER_AGENT_PADRAO, ler_json, resumir_url  # noqa: E402

FONTE_NOME = "NASA GIBS (GOES-East ABI Band 13 Clean Infrared)"
CREDITO_TEXTO = (
    "Imagery provided by services from NASA's Global Imagery Browse Services (GIBS), "
    "part of NASA's Earth Science Data and Information System (ESDIS)"
)
LINK_FONTE = "https://earthdata.nasa.gov/eosdis/science-system-description/eosdis-components/gibs"

CAMADA_GIBS = "GOES-East_ABI_Band13_Clean_Infrared"
BBOX_3857: list[int] = [-8237642, -4028802, -3784862, 669141]
LARGURA_PX = 972
ALTURA_PX = 1024
# Tamanho antigo, ainda aceito em disco durante a transição (nunca pedido ao GIBS).
LARGURA_LEGADA_PX = 486
ALTURA_LEGADA_PX = 512

JANELA_HISTORICO_SEG = 3 * 3600        # últimas 3 horas
LIMITE_ATRASO_SEG = 60 * 60            # > 60 min do último quadro -> atrasado
LIMITE_DOWNLOAD_BYTES = 5 * 1024 * 1024
LIMITE_QUADRO_BYTES = 600 * 1024       # medido: ~220 KB em 972x1024; acima disto o quadro é recusado
MAX_BAIXAR_POR_PASSADA = 3             # pedidos "úteis" por passada (sucessos ou falhas de rede): sem rajada
MAX_TENTATIVAS_POR_PASSADA = 6         # teto total; quadro recusado (em branco etc.) não gasta as vagas úteis
RECUSA_ADIA_SEG = 15 * 60              # horário recusado não é pedido de novo antes disto (em memória)
MIN_NOVOS_PARA_PUBLICAR = 9            # quadros novos (1,5 h) para o índice trocar de tamanho
ORCAMENTO_PASSADA_SEG = 150.0          # abaixo do limite de 300 s da camada em camadas.py
PAUSA_ENTRE_DOWNLOADS_SEG = 1.0
PASTA_NOVOS = "satelite_hd"
TIMEOUT_HTTP_SEG = 20.0
MIN_ENTROPIA_SCAN_BYTES = 600          # JPEG em branco comprime o scan para ~30 B (486x512) / ~100 B (972x1024)

URL_DOMINIO_DIA = (
    "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/1.0.0/"
    f"{CAMADA_GIBS}/default/GoogleMapsCompatible_Level6/all/{{data}}.xml"
)
URL_WMS_BASE = "https://gibs.earthdata.nasa.gov/wms/epsg3857/best/wms.cgi"

_RE_ARQUIVO_QUADRO = re.compile(r"^(\d{8}T\d{4}Z)\.jpg$")
_RE_DURACAO_ISO = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")
_SOF_MARKERS = {0xC0, 0xC1, 0xC2}

_contador_tmp = 0
_lock_tmp = threading.Lock()


class ErroFonteSatelite(Exception):
    """Falha operacional de rede, HTTP ou formato externo do GIBS."""


class QuadroRecusado(ErroFonteSatelite):
    """O GIBS respondeu, mas a imagem não presta (em branco, tamanho errado, tipo inesperado)."""


TransporteBinario = Callable[[str, float, int], tuple[int, bytes, dict[str, str]]]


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
    """Executa GET HTTP com User-Agent genérico e teto estrito de `max_bytes` (inclusive gzip)."""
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
                raise ErroFonteSatelite(
                    f"Content-Length ({cl_str[:24]} B) acima do limite de {max_bytes} B em {url_curta}"
                )
            bruto = resp.read(max_bytes + 1)
            if len(bruto) > max_bytes:
                raise ErroFonteSatelite(f"Resposta excedeu o limite de {max_bytes} B em {url_curta}")
            if hdrs.get("content-encoding", "").lower() == "gzip":
                try:
                    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    descomp = dec.decompress(bruto, max_bytes + 1)
                    if dec.unconsumed_tail or len(descomp) > max_bytes:
                        raise ErroFonteSatelite(
                            f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}"
                        )
                    resto = dec.flush()
                    if len(descomp) + len(resto) > max_bytes:
                        raise ErroFonteSatelite(
                            f"Resposta gzip descompactada excedeu {max_bytes} B em {url_curta}"
                        )
                    bruto = descomp + resto
                except zlib.error as exc:
                    raise ErroFonteSatelite(f"Gzip inválido em {url_curta}: {exc}") from exc
            return resp.status, bruto, hdrs
    except urllib.error.HTTPError as exc:
        msg = f"HTTP {exc.code} ({exc.reason}) em {url_curta}"
        print(f"[satelite] {msg}", file=sys.stderr, flush=True)
        raise ErroFonteSatelite(msg) from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        msg = f"Falha de rede em {url_curta}: {exc}"
        print(f"[satelite] {msg}", file=sys.stderr, flush=True)
        raise ErroFonteSatelite(msg) from exc


def _parse_instante_gibs(texto: str) -> datetime:
    limpo = texto.strip()
    if len(limpo) == 10 and limpo[4] == "-" and limpo[7] == "-":
        d = date.fromisoformat(limpo)
        return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=timezone.utc)
    if limpo.endswith("Z"):
        limpo = limpo[:-1] + "+00:00"
    dt = datetime.fromisoformat(limpo)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_passo_iso(texto: str) -> timedelta:
    m = _RE_DURACAO_ISO.match(texto.strip().upper())
    if not m:
        raise ErroFonteSatelite(f"Passo ISO-8601 inválido no domínio GIBS: {texto!r}")
    dias = int(m.group(1) or 0)
    horas = int(m.group(2) or 0)
    minutos = int(m.group(3) or 0)
    segundos = int(m.group(4) or 0)
    passo = timedelta(days=dias, hours=horas, minutes=minutos, seconds=segundos)
    if passo.total_seconds() <= 0:
        raise ErroFonteSatelite(f"Passo ISO-8601 não positivo no domínio GIBS: {texto!r}")
    return passo


def extrair_horarios_dominio_xml(
    xml_bytes: bytes,
    inicio_utc: datetime,
    fim_utc: datetime,
) -> list[datetime]:
    """Extrai instantes UTC publicados em `[inicio_utc, fim_utc]` de XML Domains ou WMS Capabilities."""
    try:
        raiz = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ErroFonteSatelite(f"XML de domínio de tempo inválido: {exc}") from exc

    textos_dominio: list[str] = []
    for elem in raiz.iter():
        tag_local = elem.tag.rsplit("}", 1)[-1]
        if tag_local == "Domain":
            if elem.text and elem.text.strip():
                textos_dominio.append(elem.text.strip())
        elif tag_local in ("Dimension", "Extent") and (elem.attrib.get("name") or "").lower() == "time":
            if elem.text and elem.text.strip():
                textos_dominio.append(elem.text.strip())

    encontrados: set[datetime] = set()
    tokens_vistos = 0
    tokens_invalidos = 0
    ultimo_erro_token = ""
    for bloco in textos_dominio:
        for token_bruto in bloco.split(","):
            token = token_bruto.strip()
            if not token:
                continue
            tokens_vistos += 1
            partes = token.split("/")
            try:
                if len(partes) == 1:
                    inst = _parse_instante_gibs(partes[0])
                    if inicio_utc <= inst <= fim_utc:
                        encontrados.add(inst)
                elif len(partes) == 3:
                    t_ini = _parse_instante_gibs(partes[0])
                    t_fim = _parse_instante_gibs(partes[1])
                    passo = _parse_passo_iso(partes[2])
                    if t_fim < inicio_utc or t_ini > fim_utc or t_fim < t_ini:
                        continue
                    if t_ini < inicio_utc:
                        saltos = int((inicio_utc - t_ini).total_seconds() // passo.total_seconds())
                        atual = t_ini + passo * saltos
                        if atual < inicio_utc:
                            atual += passo
                    else:
                        atual = t_ini
                    teto = min(t_fim, fim_utc)
                    # Limite defensivo contra intervalos malformados
                    passos_cont = 0
                    while atual <= teto and passos_cont <= 2000:
                        encontrados.add(atual)
                        atual += passo
                        passos_cont += 1
                else:
                    raise ErroFonteSatelite(f"Intervalo de tempo inesperado no GIBS: {token!r}")
            except (ErroFonteSatelite, ValueError, OverflowError) as exc:
                tokens_invalidos += 1
                ultimo_erro_token = f"{token!r}: {exc}"
                print(f"[satelite] token de domínio GIBS inválido descartado ({ultimo_erro_token})", file=sys.stderr, flush=True)

    if tokens_vistos > 0 and tokens_invalidos == tokens_vistos:
        raise ErroFonteSatelite(f"Todos os intervalos do domínio GIBS são inválidos ({ultimo_erro_token})")

    return sorted(encontrados)


def validar_jpeg_satelite(
    dados: bytes,
    *,
    largura_esperada: int = LARGURA_PX,
    altura_esperada: int = ALTURA_PX,
) -> tuple[int, int]:
    """Valida assinatura JPEG, teto por quadro, dimensões SOF (972x1024) e recusa quadro em branco."""
    if len(dados) > LIMITE_QUADRO_BYTES:
        raise ErroFonteSatelite(f"JPEG excede {LIMITE_QUADRO_BYTES} bytes ({len(dados)} B)")
    if len(dados) < 32 or dados[:3] != b"\xff\xd8\xff" or dados[-2:] != b"\xff\xd9":
        raise ErroFonteSatelite("Assinatura JPEG inválida (SOI/EOI ausentes)")

    pos = 2
    n = len(dados)
    largura: int | None = None
    altura: int | None = None
    inicio_scan: int | None = None

    while pos < n - 1:
        if dados[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and dados[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marcador = dados[pos]
        pos += 1
        if marcador == 0xD9:  # EOI
            break
        if marcador == 0x00 or 0xD0 <= marcador <= 0xD7 or marcador == 0x01:
            continue
        if pos + 2 > n:
            raise ErroFonteSatelite("Segmento JPEG truncado")
        tam_seg = struct.unpack(">H", dados[pos : pos + 2])[0]
        if tam_seg < 2 or pos + tam_seg > n:
            raise ErroFonteSatelite("Comprimento de segmento JPEG inválido")
        if marcador in _SOF_MARKERS:
            if tam_seg < 7:
                raise ErroFonteSatelite("Cabeçalho SOF JPEG truncado")
            altura, largura = struct.unpack(">HH", dados[pos + 3 : pos + 7])
        if marcador == 0xDA:  # SOS: início dos dados comprimidos da imagem até o EOI
            inicio_scan = pos + tam_seg
            break
        pos += tam_seg

    if largura is None or altura is None or inicio_scan is None:
        raise ErroFonteSatelite("JPEG sem cabeçalho SOF ou segmento de varredura SOS")
    if (largura, altura) != (largura_esperada, altura_esperada):
        raise ErroFonteSatelite(
            f"Dimensões JPEG inesperadas: {largura}x{altura} (esperado {largura_esperada}x{altura_esperada})"
        )

    scan = dados[inicio_scan:-2]
    if not scan:
        raise ErroFonteSatelite("JPEG sem dados de imagem no scan")

    # Um quadro em branco (horário ainda não ingerido no GIBS) tem todos os blocos 8x8 idênticos;
    # a compressão secundária do bitstream de scan colapsa para ~30 bytes (vs > 20 000 bytes em nuvens reais).
    entropia_comprimida = len(zlib.compress(scan, level=1))
    if entropia_comprimida < MIN_ENTROPIA_SCAN_BYTES:
        raise ErroFonteSatelite(
            f"Imagem JPEG em branco recusada (entropia do scan={entropia_comprimida} B, total={len(dados)} B)"
        )

    return largura, altura


def montar_url_wms_quadro(instante_utc: datetime) -> str:
    iso_z = instante_utc.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bbox_str = ",".join(str(v) for v in BBOX_3857)
    params = (
        f"SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap"
        f"&LAYERS={CAMADA_GIBS}&STYLES="
        f"&SRS=EPSG:3857&BBOX={bbox_str}"
        f"&WIDTH={LARGURA_PX}&HEIGHT={ALTURA_PX}"
        f"&FORMAT=image/jpeg&TIME={urllib.parse.quote(iso_z)}"
    )
    return f"{URL_WMS_BASE}?{params}"


def nome_arquivo_quadro(instante_utc: datetime) -> str:
    return instante_utc.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ.jpg")


def _instante_de_nome_arquivo(nome: str) -> datetime | None:
    m = _RE_ARQUIVO_QUADRO.match(nome)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%dT%H%MZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _tipo_do_quadro(caminho: Path) -> str | None:
    """`"novo"` (972x1024), `"legado"` (486x512) ou `None` se ausente, ilegível ou inválido."""
    try:
        dados = caminho.read_bytes()
    except OSError:
        return None
    for tipo, largura, altura in (
        ("novo", LARGURA_PX, ALTURA_PX),
        ("legado", LARGURA_LEGADA_PX, ALTURA_LEGADA_PX),
    ):
        try:
            validar_jpeg_satelite(dados, largura_esperada=largura, altura_esperada=altura)
            return tipo
        except ErroFonteSatelite:
            continue
    return None


def _escolher_quadros(tipos: dict[datetime, str], total_referencia: int) -> list[datetime]:
    """Instantes a publicar, de um único tamanho: nunca mistura quadro novo com antigo.

    Publica os novos se não há antigos ou se já são `MIN_NOVOS_PARA_PUBLICAR` (limitado ao total
    de horários de referência); senão mantém os antigos, que continuam válidos.
    """
    novos = sorted(i for i, t in tipos.items() if t == "novo")
    legados = sorted(i for i, t in tipos.items() if t == "legado")
    if novos and (not legados or len(novos) >= min(MIN_NOVOS_PARA_PUBLICAR, max(total_referencia, 1))):
        return novos
    return legados


def _carregar_quadros_disco(
    pasta_sat: Path,
    pasta_parcial: Path,
    *,
    inicio_janela_utc: datetime | None,
    fim_janela_utc: datetime,
) -> tuple[list[dict[str, str]], str | None]:
    """Recupera quadros válidos já persistidos em disco e o último `atualizado_em` conhecido."""
    anterior_atualizado: str | None = None
    arq_parcial = pasta_parcial / "satelite.json"
    if arq_parcial.is_file():
        try:
            bloco_ant = ler_json(arq_parcial)
            if isinstance(bloco_ant, dict) and isinstance(bloco_ant.get("atualizado_em"), str):
                anterior_atualizado = bloco_ant["atualizado_em"]
        except (OSError, ValueError):
            anterior_atualizado = None

    if not pasta_sat.is_dir():
        return [], anterior_atualizado

    tipos: dict[datetime, str] = {}
    for arq in sorted(pasta_sat.iterdir()):
        if not arq.is_file():
            continue
        inst = _instante_de_nome_arquivo(arq.name)
        if inst is None or inst > fim_janela_utc:
            continue
        if inicio_janela_utc is not None and inst < inicio_janela_utc:
            continue
        tipo = _tipo_do_quadro(arq)
        if tipo is not None:
            tipos[inst] = tipo

    quadros = [
        {"horario": inst.strftime("%Y-%m-%dT%H:%M:%SZ"), "arquivo": nome_arquivo_quadro(inst)}
        for inst in _escolher_quadros(tipos, len(tipos))
    ]
    return quadros, anterior_atualizado


def _consultar_dominio_3h(
    inicio_utc: datetime,
    fim_utc: datetime,
    transporte: TransporteBinario,
) -> list[datetime]:
    datas = sorted({inicio_utc.date(), fim_utc.date()})
    horarios: set[datetime] = set()
    erros_dia: list[str] = []
    algum_xml_ok = False

    for d in datas:
        url_dom = URL_DOMINIO_DIA.format(data=d.isoformat())
        try:
            _, bruto, _ = transporte(url_dom, TIMEOUT_HTTP_SEG, LIMITE_DOWNLOAD_BYTES)
            algum_xml_ok = True
            horarios.update(extrair_horarios_dominio_xml(bruto, inicio_utc, fim_utc))
        except ErroFonteSatelite as exc:
            # Na virada 00:00Z o arquivo do dia UTC recém-iniciado pode responder 404 por alguns minutos.
            if d == fim_utc.date() and len(datas) > 1 and "HTTP 404" in str(exc):
                continue
            erros_dia.append(str(exc))

    if not algum_xml_ok:
        raise ErroFonteSatelite("; ".join(erros_dia) if erros_dia else "Domínio de tempo GIBS indisponível")
    if erros_dia and not horarios:
        raise ErroFonteSatelite("; ".join(erros_dia))
    return sorted(horarios)


def _baixar_quadro(
    inst: datetime, destino: Path, fn_http: TransporteBinario
) -> None:
    """Baixa, valida (972x1024) e grava um quadro. `ErroFonteSatelite` em qualquer falha, inclusive disco."""
    nome_arq = nome_arquivo_quadro(inst)
    _, jpeg_bytes, hdrs = fn_http(montar_url_wms_quadro(inst), TIMEOUT_HTTP_SEG, LIMITE_QUADRO_BYTES)
    ct = hdrs.get("content-type", "").lower()
    if ct and "jpeg" not in ct and "jpg" not in ct and "octet-stream" not in ct:
        trecho = jpeg_bytes[:180].decode("utf-8", errors="replace").strip()
        raise QuadroRecusado(f"Content-Type inesperado ({ct}): {trecho[:100]}")
    try:
        validar_jpeg_satelite(jpeg_bytes)
    except QuadroRecusado:
        raise
    except ErroFonteSatelite as exc:
        raise QuadroRecusado(str(exc)) from exc
    try:
        gravar_bytes_atomico(destino / nome_arq, jpeg_bytes)
    except OSError as exc:
        raise ErroFonteSatelite(f"Falha ao gravar {nome_arq}: {exc}") from exc


_recusas: dict[tuple[str, datetime], float] = {}  # (pasta, horário) -> time.monotonic() da recusa


def limpar_recusas_satelite() -> None:
    _recusas.clear()


def _baixar_faltantes(
    faltantes: list[datetime],
    destino: Path,
    fn_http: TransporteBinario,
    limite: int,
    erros: list[str],
) -> list[datetime]:
    """Baixa os quadros mais recentes primeiro, pausando e respeitando o orçamento de tempo.

    Quadro recusado (em branco, que o GIBS ainda não publicou de fato) não gasta as `limite` vagas
    úteis e fica `RECUSA_ADIA_SEG` sem ser pedido de novo; assim os mais antigos andam. O total de
    tentativas é limitado a `MAX_TENTATIVAS_POR_PASSADA` (ou a `limite`, se maior: 1º preenchimento).
    Falha de rede/HTTP conta como vaga útil, então falhas em série nunca viram rajada.
    """
    inicio = time.monotonic()
    baixados: list[datetime] = []
    tentativas = 0
    uteis = 0
    teto = max(MAX_TENTATIVAS_POR_PASSADA, limite)
    # Recusa de horário que já saiu da janela não serve mais: sem esta poda o dicionário crescia para sempre.
    pasta = str(destino)
    atuais = set(faltantes)
    for chave in [c for c in _recusas if c[0] == pasta and c[1] not in atuais]:
        del _recusas[chave]
    for inst in sorted(faltantes, reverse=True):
        if uteis >= limite or tentativas >= teto:
            break
        chave = (str(destino), inst)
        recusado_em = _recusas.get(chave)
        if recusado_em is not None:
            if time.monotonic() - recusado_em < RECUSA_ADIA_SEG:
                continue
            del _recusas[chave]
        if tentativas and time.monotonic() - inicio > ORCAMENTO_PASSADA_SEG:
            erros.append(f"orçamento de {ORCAMENTO_PASSADA_SEG:.0f} s da passada esgotado")
            break
        if tentativas and PAUSA_ENTRE_DOWNLOADS_SEG > 0:
            time.sleep(PAUSA_ENTRE_DOWNLOADS_SEG)
        tentativas += 1
        try:
            _baixar_quadro(inst, destino, fn_http)
            baixados.append(inst)
            uteis += 1
        except QuadroRecusado as exc:
            _recusas[chave] = time.monotonic()
            nome_arq = nome_arquivo_quadro(inst)
            erros.append(f"{nome_arq}: {exc}")
            print(f"[satelite] quadro recusado {nome_arq}: {exc}", file=sys.stderr, flush=True)
        except ErroFonteSatelite as exc:
            uteis += 1
            nome_arq = nome_arquivo_quadro(inst)
            erros.append(f"{nome_arq}: {exc}")
            print(f"[satelite] aviso em {nome_arq}: {exc}", file=sys.stderr, flush=True)
    return baixados


def _promover_novos(pasta_novos: Path, pasta_sat: Path, instantes: list[datetime]) -> None:
    """Move os quadros novos de `satelite_hd/` para `satelite/` (os.replace, atômico por arquivo)."""
    for inst in instantes:
        nome_arq = nome_arquivo_quadro(inst)
        origem = pasta_novos / nome_arq
        for tentativa in range(6):
            try:
                os.replace(origem, pasta_sat / nome_arq)
                break
            except PermissionError:
                if tentativa == 5:
                    raise
                time.sleep(0.04 * (tentativa + 1))


def _limpar_pasta_novos(pasta_novos: Path, manter: set[str]) -> None:
    """Remove de `satelite_hd/` o que não é quadro da janela. Falha de disco só é registrada."""
    if not pasta_novos.is_dir():
        return
    for arq in pasta_novos.iterdir():
        if arq.is_file() and arq.name not in manter:
            try:
                arq.unlink()
            except OSError as exc:
                print(f"[satelite] não removeu {arq.name}: {exc}", file=sys.stderr, flush=True)
    try:
        pasta_novos.rmdir()  # só some se ficou vazia
    except OSError:
        pass


def atualizar(
    pasta_camadas: Path,
    agora: datetime,
    *,
    transporte: TransporteBinario | None = None,
) -> dict[str, Any]:
    """Atualiza os quadros JPEG das últimas 3 h em `pasta_camadas/satelite/` e devolve o bloco do índice."""
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=FUSO_BRASIL)
    agora_utc = agora.astimezone(timezone.utc)
    agora_iso = agora.isoformat(timespec="seconds")
    inicio_utc = agora_utc - timedelta(seconds=JANELA_HISTORICO_SEG)

    pasta_sat = pasta_camadas / "satelite"
    pasta_parcial = pasta_camadas / "parcial"
    pasta_sat.mkdir(parents=True, exist_ok=True)
    fn_http = transporte or baixar_binario_limitado

    try:
        horarios_publicados = _consultar_dominio_3h(inicio_utc, agora_utc, fn_http)
    except ErroFonteSatelite as exc:
        # Fonte fora mantém o que havia em disco (na janela de 3 h, ou último conjunto válido se mais antigo)
        quadros_ant, at_ant = _carregar_quadros_disco(
            pasta_sat, pasta_parcial, inicio_janela_utc=inicio_utc, fim_janela_utc=agora_utc
        )
        if not quadros_ant:
            quadros_ant, at_ant = _carregar_quadros_disco(
                pasta_sat, pasta_parcial, inicio_janela_utc=None, fim_janela_utc=agora_utc
            )
        estado_err = "atrasado" if quadros_ant else "indisponivel"
        motivo_err = (
            f"Falha ao consultar domínio GIBS (mantidos {len(quadros_ant)} quadros anteriores): {exc}"
            if quadros_ant
            else f"Falha ao consultar domínio GIBS: {exc}"
        )
        return {
            "estado": estado_err,
            "motivo": motivo_err,
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": at_ant,
            "bbox_3857": list(BBOX_3857),
            "quadros": quadros_ant,
            "_falha": True,
        }

    quadros_finais: list[dict[str, str]] = []
    ultimo_instante: datetime | None = None
    erros_quadros: list[str] = []

    # Estado em disco: tamanho de cada quadro publicado na janela (nome fixo AAAAMMDDTHHMMZ.jpg).
    tipos: dict[datetime, str] = {}
    for inst in horarios_publicados:
        tipo = _tipo_do_quadro(pasta_sat / nome_arquivo_quadro(inst))
        if tipo is not None:
            tipos[inst] = tipo
    n_novos = sum(1 for t in tipos.values() if t == "novo")
    ha_legados = any(t == "legado" for t in tipos.values())
    limiar = min(MIN_NOVOS_PARA_PUBLICAR, len(horarios_publicados))
    pasta_novos = pasta_camadas / PASTA_NOVOS

    if ha_legados and n_novos < limiar:
        # Transição: os novos esperam em satelite_hd/ e o índice segue com os antigos (válidos).
        try:
            pasta_novos.mkdir(parents=True, exist_ok=True)
            em_espera = {
                inst for inst in horarios_publicados
                if _tipo_do_quadro(pasta_novos / nome_arquivo_quadro(inst)) == "novo"
            }
            em_espera |= set(_baixar_faltantes(
                [i for i in horarios_publicados if i not in em_espera],
                pasta_novos, fn_http, MAX_BAIXAR_POR_PASSADA, erros_quadros,
            ))
            if len(em_espera) >= limiar:
                _promover_novos(pasta_novos, pasta_sat, sorted(em_espera))
                _limpar_pasta_novos(pasta_novos, set())
                for inst in em_espera:
                    tipos[inst] = "novo"
        except OSError as exc:
            erros_quadros.append(f"transição para {LARGURA_PX}x{ALTURA_PX}: {exc}")
            print(f"[satelite] transição adiada: {exc}", file=sys.stderr, flush=True)
            for inst in horarios_publicados:  # o que de fato está em disco decide
                tipo = _tipo_do_quadro(pasta_sat / nome_arquivo_quadro(inst))
                if tipo is not None:
                    tipos[inst] = tipo
    else:
        _limpar_pasta_novos(pasta_novos, set())
        faltantes = [i for i in horarios_publicados if tipos.get(i) != "novo"]
        # Sem nada válido em disco o primeiro preenchimento não tem por que ser limitado.
        limite = MAX_BAIXAR_POR_PASSADA if tipos else max(len(faltantes), 1)
        for inst in _baixar_faltantes(faltantes, pasta_sat, fn_http, limite, erros_quadros):
            tipos[inst] = "novo"

    for inst in _escolher_quadros(tipos, len(horarios_publicados)):
        quadros_finais.append({
            "horario": inst.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "arquivo": nome_arquivo_quadro(inst),
        })
        ultimo_instante = inst

    if not quadros_finais:
        # Se todas as descargas novas falharam, preserva quadros anteriores já válidos em disco
        quadros_ant, at_ant = _carregar_quadros_disco(
            pasta_sat, pasta_parcial, inicio_janela_utc=None, fim_janela_utc=agora_utc
        )
        detalhe = erros_quadros[-1] if erros_quadros else "nenhum horário publicado nas últimas 3 h"
        if quadros_ant:
            return {
                "estado": "atrasado",
                "motivo": f"Sem quadros novos do GIBS ({detalhe}); mantidos {len(quadros_ant)} anteriores",
                "fonte": FONTE_NOME,
                "credito": CREDITO_TEXTO,
                "link": LINK_FONTE,
                "atualizado_em": at_ant or agora_iso,
                "bbox_3857": list(BBOX_3857),
                "quadros": quadros_ant,
            }
        return {
            "estado": "indisponivel",
            "motivo": f"Nenhum quadro utilizável nas últimas 3 h ({detalhe})",
            "fonte": FONTE_NOME,
            "credito": CREDITO_TEXTO,
            "link": LINK_FONTE,
            "atualizado_em": agora_iso,
            "bbox_3857": list(BBOX_3857),
            "quadros": [],
        }

    assert ultimo_instante is not None
    idade_seg = (agora_utc - ultimo_instante).total_seconds()
    if idade_seg > LIMITE_ATRASO_SEG:
        estado = "atrasado"
        motivo: str | None = f"Último quadro de satélite há {int(idade_seg // 60)} min (limite 60 min)"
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
        "bbox_3857": list(BBOX_3857),
        "quadros": quadros_finais,
    }
