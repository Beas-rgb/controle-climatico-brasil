"""Provedor CPTEC/INPE via BrasilAPI para previsão diária oficial das 27 capitais."""
from __future__ import annotations

import sys
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

from io_atomico import buscar_json_http, gravar_json_atomico, ler_json

ID_PROVEDOR = "cptec"
NOME_PROVEDOR = "CPTEC/INPE (BrasilAPI)"
URL_BASE = "https://brasilapi.com.br"
URL_CIDADE = "https://brasilapi.com.br/api/cptec/v1/cidade/{nome}"
URL_PREVISAO = "https://brasilapi.com.br/api/cptec/v1/clima/previsao/{id}"
URL_SEMANA = URL_PREVISAO + "/6"

MAX_PARALELO = 6


def _normalizar_nome(texto: str) -> str:
    decomp = unicodedata.normalize("NFD", texto)
    return "".join(c for c in decomp if unicodedata.category(c) != "Mn").casefold().strip()


def _descobrir_id_capital(uf: str, capital: str) -> int | None:
    for termo in (capital, _normalizar_nome(capital)):
        url = URL_CIDADE.format(nome=urllib.parse.quote(termo))
        try:
            itens = buscar_json_http(url, timeout=18.0, tentativas=2)
        except Exception as exc:  # rede/HTTP/JSON: tenta o nome sem acento e, no fim, devolve None
            print(f"[cptec] id da capital {capital} ({uf}) não obtido com {termo!r}: {exc}",
                  file=sys.stderr, flush=True)
            continue
        if not isinstance(itens, list):
            continue
        da_uf = [x for x in itens if str(x.get("estado", "")).strip().upper() == uf]
        exatos = [x for x in da_uf if _normalizar_nome(str(x.get("nome", ""))) == _normalizar_nome(capital)]
        escolhido = exatos[0] if exatos else (da_uf[0] if da_uf else None)
        if escolhido and escolhido.get("id") is not None:
            return int(escolhido["id"])
    return None


def _carregar_ids_capitais(
    capitais_por_uf: dict[str, str],
    pasta_cache: Path,
    *,
    somente_cache: bool,
) -> dict[str, int]:
    arq = pasta_cache / "cptec_ids_capitais.json"
    ids: dict[str, int] = {}
    if arq.exists():
        try:
            lido = ler_json(arq)
            if isinstance(lido, dict):
                ids = {str(k).upper(): int(v) for k, v in lido.items() if v is not None}
        except Exception:
            ids = {}

    faltantes = [uf for uf in capitais_por_uf if uf not in ids]
    if faltantes and not somente_cache:
        with ThreadPoolExecutor(max_workers=MAX_PARALELO) as pool:
            futuros = {
                pool.submit(_descobrir_id_capital, uf, capitais_por_uf[uf]): uf
                for uf in faltantes
            }
            for fut in as_completed(futuros):
                uf = futuros[fut]
                cid = fut.result()
                if cid is not None:
                    ids[uf] = cid
        if ids:
            gravar_json_atomico(arq, ids, indent=2)
    return ids


def _buscar_previsao_uf(uf: str, cid: int) -> tuple[str, dict[str, Any] | None, str | None]:
    try:
        dados = buscar_json_http(URL_PREVISAO.format(id=cid), timeout=18.0, tentativas=2)
        clima_lista = dados.get("clima") if isinstance(dados, dict) else None
        if isinstance(clima_lista, list) and clima_lista:
            dia = clima_lista[0]
            cond = str(dia.get("condicao_desc") or dia.get("condicao") or "").strip()
            t_min = dia.get("min")
            t_max = dia.get("max")
            return uf, {
                "data": str(dia.get("data") or ""),
                "condicao": cond,
                "min": int(round(float(t_min))) if t_min is not None else None,
                "max": int(round(float(t_max))) if t_max is not None else None,
            }, None
        return uf, None, "Sem previsão retornada"
    except Exception as exc:
        return uf, None, str(exc)


def _buscar_semana(uf: str, cid: int) -> tuple[str, list | None, str | None]:
    try:
        dados = buscar_json_http(URL_SEMANA.format(id=cid), timeout=18.0, tentativas=2)
        clima = dados.get("clima") if isinstance(dados, dict) else None
        if isinstance(clima, list) and clima:
            return uf, clima, None
        return uf, None, "sem previsão de 6 dias"
    except Exception as exc:
        return uf, None, str(exc)


def coletar_semana_cptec(
    capitais_por_uf: dict[str, str],
    pasta_cache: Path,
    agora: datetime,
    *,
    ttl_seg: float = 21000.0,
    somente_cache: bool = False,
) -> dict[str, list]:
    """Os itens `clima` de 6 dias do CPTEC por UF, como a BrasilAPI os entrega (cache de ~6 h).

    UF que falhar mantém o que tinha. Dentro da validade só se pede o que está faltando.
    """
    pasta_cache.mkdir(parents=True, exist_ok=True)
    arquivo = pasta_cache / "cptec_semana.json"
    cache: dict[str, Any] = {}
    if arquivo.exists():
        try:
            lido = ler_json(arquivo)
            cache = lido if isinstance(lido, dict) else {}
        except (OSError, ValueError) as exc:
            print(f"[cptec] aviso ao ler {arquivo.name}: {exc}", file=sys.stderr, flush=True)
    por_uf = dict(cache["por_uf"]) if isinstance(cache.get("por_uf"), dict) else {}
    idade = agora.timestamp() - float(cache.get("ts", 0.0))
    fresco = -60.0 <= idade < ttl_seg and cache.get("data_ref") == agora.strftime("%Y-%m-%d")
    pedir = [uf for uf in capitais_por_uf if not (fresco and uf in por_uf)]
    if somente_cache or not pedir:
        return por_uf

    ids = _carregar_ids_capitais(capitais_por_uf, pasta_cache, somente_cache=False)
    obtidas = 0
    with ThreadPoolExecutor(max_workers=MAX_PARALELO) as pool:
        for uf, clima, erro in pool.map(lambda u: _buscar_semana(u, ids[u]), [u for u in pedir if u in ids]):
            if clima is not None:
                por_uf[uf] = clima
                obtidas += 1
            else:
                print(f"[cptec] erro semana {uf}: {erro}", file=sys.stderr, flush=True)
    if obtidas:
        gravar_json_atomico(arquivo, {
            "ts": cache.get("ts") if fresco else agora.timestamp(),
            "data_ref": agora.strftime("%Y-%m-%d"),
            "por_uf": por_uf,
        })
    return por_uf


def coletar_previsoes_cptec(
    capitais_por_uf: dict[str, str],
    pasta_cache: Path,
    agora: datetime,
    *,
    ttl_seg: float = 21000.0,
    somente_cache: bool = False,
) -> tuple[dict[str, dict[str, Any] | None], dict[str, Any]]:
    """Coleta a previsão oficial do dia do CPTEC para as 27 capitais (cache de 6 horas)."""
    pasta_cache.mkdir(parents=True, exist_ok=True)
    arq_prev = pasta_cache / "cptec_previsoes.json"
    agora_ts = agora.timestamp()
    agora_iso = agora.isoformat(timespec="seconds")
    hoje_str = agora.strftime("%Y-%m-%d")

    cache_prev: dict[str, Any] = {}
    if arq_prev.exists():
        try:
            lido = ler_json(arq_prev)
            if isinstance(lido, dict):
                cache_prev = lido
        except Exception:
            cache_prev = {}

    dados_antigos = cache_prev.get("previsoes") if isinstance(cache_prev.get("previsoes"), dict) else {}
    idade = agora_ts - float(cache_prev.get("ts", 0.0))
    mesmo_dia = cache_prev.get("data_ref") == hoje_str

    if dados_antigos and (somente_cache or (-60.0 <= idade < ttl_seg and mesmo_dia)):
        ok_cnt = sum(1 for v in dados_antigos.values() if isinstance(v, dict))
        return dados_antigos, {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "previsao",
            "url": URL_BASE,
            "ok": ok_cnt > 0,
            "atualizado_em": str(cache_prev.get("atualizado_em") or agora_iso),
            "pontos": ok_cnt,
            "erro": None if ok_cnt > 0 else "Cache CPTEC vazio",
        }

    if somente_cache:
        return {uf: None for uf in capitais_por_uf}, {
            "id": ID_PROVEDOR,
            "nome": NOME_PROVEDOR,
            "tipo": "previsao",
            "url": URL_BASE,
            "ok": False,
            "atualizado_em": None,
            "pontos": 0,
            "erro": "Sem cache CPTEC disponível",
        }

    ids = _carregar_ids_capitais(capitais_por_uf, pasta_cache, somente_cache=False)
    previsoes: dict[str, dict[str, Any] | None] = {uf: dados_antigos.get(uf) for uf in capitais_por_uf}
    erros: list[str] = []

    with ThreadPoolExecutor(max_workers=MAX_PARALELO) as pool:
        futuros = [pool.submit(_buscar_previsao_uf, uf, cid) for uf, cid in ids.items()]
        for fut in as_completed(futuros):
            uf, prev, erro = fut.result()
            if prev is not None:
                previsoes[uf] = prev
            elif erro:
                erros.append(f"{uf}: {erro}")
                print(f"[cptec] erro previsão {uf}: {erro}", file=sys.stderr, flush=True)

    ok_cnt = sum(1 for v in previsoes.values() if isinstance(v, dict))
    if ok_cnt > 0:
        gravar_json_atomico(
            arq_prev,
            {
                "ts": agora_ts,
                "data_ref": hoje_str,
                "atualizado_em": agora_iso,
                "previsoes": previsoes,
            },
            indent=2,
        )

    return previsoes, {
        "id": ID_PROVEDOR,
        "nome": NOME_PROVEDOR,
        "tipo": "previsao",
        "url": URL_BASE,
        "ok": ok_cnt > 0,
        "atualizado_em": agora_iso if ok_cnt > 0 else None,
        "pontos": ok_cnt,
        "erro": "; ".join(erros[:2]) if erros else None,
    }
