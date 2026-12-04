"""Utilitários de escrita atômica em disco e requisições HTTP para o coletor v3 / v3.2."""
from __future__ import annotations

import email.utils
import gzip
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# Enviado a todas as fontes. Identifica o projeto e traz o endereço do repositório, como os termos do
# MET Norway pedem; não leva nome de pessoa nem e-mail. Um fork deve definir CONTROLE_CLIMATICO_USER_AGENT
# com o próprio nome e endereço.
USER_AGENT_BASE = "controle-climatico-brasil/1.0 (+https://github.com/Beas-rgb/controle-climatico-brasil)"
USER_AGENT_PADRAO = os.environ.get("CONTROLE_CLIMATICO_USER_AGENT", "").strip() or USER_AGENT_BASE
# Brasília: UTC-3 fixo (sem horário de verão desde 2019). Não depende do fuso da máquina nem de tzdata.
FUSO_BRASIL = timezone(timedelta(hours=-3))


def agora_br() -> datetime:
    return datetime.now(FUSO_BRASIL)


_contador_tmp = 0
_lock_tmp = threading.Lock()


def _proximo_sufixo_tmp() -> int:
    global _contador_tmp
    with _lock_tmp:
        _contador_tmp += 1
        return _contador_tmp


def resumir_url(url: str, limite: int = 120) -> str:
    """Resume URLs longas (ex.: lotes de 50 coordenadas) preservando host, rota e tamanho."""
    if len(url) <= limite:
        return url
    partes = urllib.parse.urlsplit(url)
    base = f"{partes.scheme}://{partes.netloc}{partes.path}"
    restante = max(20, limite - len(base) - 18)
    trecho_q = partes.query[:restante]
    return f"{base}?{trecho_q}...({len(url)} chars)"


def extrair_retry_after_seg(exc: BaseException, *, maximo: float = 60.0) -> float | None:
    """Extrai o tempo de espera em segundos do cabeçalho `Retry-After` em respostas HTTP 429/503."""
    if not isinstance(exc, urllib.error.HTTPError) or exc.headers is None:
        return None
    bruto = exc.headers.get("Retry-After")
    if not bruto:
        return None
    texto = str(bruto).strip()
    if not texto:
        return None
    try:
        segundos = float(texto)
        return min(maximo, max(0.5, segundos))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(texto)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        espera = dt.timestamp() - time.time()
        return min(maximo, max(0.5, espera))
    except Exception:
        return None


def gravar_json_atomico(caminho: Path, dados: Any, *, indent: int | None = None) -> None:
    """Grava JSON em arquivo temporário no mesmo diretório e aplica os.replace atômico."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    sufixo = _proximo_sufixo_tmp()
    tmp = caminho.with_name(f"{caminho.name}.{os.getpid()}.{threading.get_ident()}.{sufixo}.tmp")
    separators = (",", ":") if indent is None else None
    texto = json.dumps(dados, ensure_ascii=False, indent=indent, separators=separators)

    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as arq:
            arq.write(texto)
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


def ler_json(caminho: Path) -> Any:
    """Lê e desserializa um arquivo JSON em UTF-8."""
    with open(caminho, "r", encoding="utf-8") as arq:
        return json.load(arq)


def buscar_http_completo(
    url: str,
    *,
    headers_extra: dict[str, str] | None = None,
    timeout: float = 22.0,
    tentativas: int = 2,
) -> tuple[int, Any, dict[str, str]]:
    """Executa GET HTTP JSON com suporte a 304 Not Modified, gzip, Retry-After e log em stderr."""
    cabecalhos = {
        "User-Agent": USER_AGENT_PADRAO,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    if headers_extra:
        cabecalhos.update(headers_extra)

    total_tentativas = max(1, tentativas)
    ultimo_erro: Exception | None = None
    url_curta = resumir_url(url)

    for tentativa in range(total_tentativas):
        try:
            req = urllib.request.Request(url, headers=cabecalhos)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                bruto = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                    bruto = gzip.decompress(bruto)
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                dados = json.loads(bruto.decode("utf-8")) if bruto else None
                return resp.status, dados, hdrs
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
                return 304, None, hdrs
            ultimo_erro = exc
            ra = extrair_retry_after_seg(exc)
            sufixo_ra = f" (Retry-After={ra:.1f}s)" if ra is not None else ""
            print(
                f"[http] HTTP {exc.code}{sufixo_ra} em {url_curta} "
                f"(tentativa {tentativa + 1}/{total_tentativas}): {exc.reason}",
                file=sys.stderr,
                flush=True,
            )
            if tentativa + 1 < total_tentativas and exc.code in (429, 500, 502, 503, 504):
                espera = ra if (exc.code == 429 and ra is not None) else 0.7 * (tentativa + 1)
                time.sleep(espera)
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            ultimo_erro = exc
            print(
                f"[http] falha de rede/leitura em {url_curta} "
                f"(tentativa {tentativa + 1}/{total_tentativas}): {exc}",
                file=sys.stderr,
                flush=True,
            )
            if tentativa + 1 < total_tentativas:
                time.sleep(0.6 * (tentativa + 1))
    assert ultimo_erro is not None
    raise ultimo_erro


def buscar_json_http(url: str, *, timeout: float = 22.0, tentativas: int = 2) -> Any:
    """Atalho para GET JSON retornando diretamente o objeto desserializado."""
    _, dados, _ = buscar_http_completo(url, timeout=timeout, tentativas=tentativas)
    return dados
