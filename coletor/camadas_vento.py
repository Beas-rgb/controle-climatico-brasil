"""Camada de vento e nuvens PREVISTOS: NOAA GFS 0,5° pelo filtro GRIB do NOMADS (contrato v3.4 B).

Um conjunto de quadros por rodada, de -3 h a +24 h, de 3 em 3 h. A rodada só é publicada inteira:
todos os horários são baixados e conferidos antes de o primeiro arquivo ser gravado.
Nada é interpolado: cada número é o do ponto da grade do modelo.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import grib_simples
from io_atomico import USER_AGENT_PADRAO, agora_br, gravar_json_atomico, ler_json

URL_FILTRO = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p50.pl"
OESTE, SUL, LESTE, NORTE = -74.0, -34.0, -34.0, 6.0
PASSO_GRAUS = 0.5
NX = NY = 81
GRADE_ESPERADA = grib_simples.Grade(NX, NY, OESTE, NORTE, PASSO_GRAUS, -PASSO_GRAUS)

HORAS_ANTES, HORAS_DEPOIS, PASSO_HORAS = 3, 24, 3
# A rodada costuma sair de 3 h 30 a 5 h depois do horário nominal; antes disso nem perguntamos.
ATRASO_PUBLICACAO = timedelta(hours=3, minutes=30)
IDADE_MAXIMA = timedelta(hours=11)

MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_SEG = 20.0
PRAZO_TOTAL_SEG = 150.0
PAUSA_ENTRE_PEDIDOS_SEG = 2.0

# chave do arquivo -> (disciplina, categoria, número, superfície, nível, mínimo, máximo)
# 2/2 e 2/3 são u e v em m/s a 10 m (superfície 103); 6/1 é nebulosidade total em % (superfície 10).
VARIAVEIS = {
    "u10": (0, 2, 2, 103, 10.0, -150.0, 150.0),
    "v10": (0, 2, 3, 103, 10.0, -150.0, 150.0),
    "nuvens": (0, 6, 1, 10, 0.0, -0.5, 100.5),
}

FIXOS = {
    "fonte": "NOAA GFS (NOMADS)",
    "credito": "NOAA/NCEP GFS",
    "link": "https://nomads.ncep.noaa.gov/",
    "modelo": "GFS 0,5°",
    "bbox_graus": [OESTE, SUL, LESTE, NORTE],
}


class AindaNaoPublicada(Exception):
    """O NOMADS ainda não tem o arquivo pedido (HTTP 404)."""


def _log(mensagem: str) -> None:
    print(f"[camadas vento] {mensagem}", file=sys.stderr, flush=True)


def _z(instante: datetime) -> str:
    return instante.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ler_z(texto: str) -> datetime:
    return datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _piso(instante: datetime, horas: int) -> datetime:
    return instante.replace(hour=instante.hour - instante.hour % horas, minute=0, second=0, microsecond=0)


def nome_do_quadro(validade: datetime) -> str:
    return validade.astimezone(timezone.utc).strftime("%Y%m%dT%H%MZ") + ".json"


def validades(agora: datetime) -> list[datetime]:
    base = _piso(agora.astimezone(timezone.utc), PASSO_HORAS)
    return [base + timedelta(hours=h) for h in range(-HORAS_ANTES, HORAS_DEPOIS + 1, PASSO_HORAS)]


def rodadas_candidatas(agora: datetime) -> list[datetime]:
    recente = _piso(agora.astimezone(timezone.utc) - ATRASO_PUBLICACAO, 6)
    return [recente, recente - timedelta(hours=6)]


def montar_url(rodada: datetime, previsao_h: int) -> str:
    consulta = {
        "dir": f"/gfs.{rodada:%Y%m%d}/{rodada:%H}/atmos",
        "file": f"gfs.t{rodada:%H}z.pgrb2full.0p50.f{previsao_h:03d}",
        "var_UGRD": "on",
        "var_VGRD": "on",
        "var_TCDC": "on",
        "lev_10_m_above_ground": "on",
        "lev_entire_atmosphere": "on",
        "subregion": "",
        "toplat": f"{NORTE:g}",
        "leftlon": f"{OESTE:g}",
        "rightlon": f"{LESTE:g}",
        "bottomlat": f"{SUL:g}",
    }
    return f"{URL_FILTRO}?{urllib.parse.urlencode(consulta)}"


def baixar(url: str, *, abrir: Callable[..., Any], prazo: float) -> bytes:
    pedido = urllib.request.Request(url, headers={"User-Agent": USER_AGENT_PADRAO})
    try:
        with abrir(pedido, timeout=TIMEOUT_SEG) as resposta:
            partes: list[bytes] = []
            total = 0
            while True:
                pedaco = resposta.read(65536)
                if not pedaco:
                    break
                total += len(pedaco)
                if total > MAX_BYTES:
                    raise ValueError(f"resposta maior que {MAX_BYTES} bytes")
                if time.monotonic() > prazo:
                    raise TimeoutError("prazo total da coleta estourado")
                partes.append(pedaco)
    except urllib.error.HTTPError as erro:
        if erro.code == 404:
            raise AindaNaoPublicada(url) from erro
        raise
    return b"".join(partes)


def montar_quadro(dados: bytes, rodada: datetime, previsao_h: int) -> dict[str, Any]:
    """Converte um GRIB no JSON do contrato; recusa campo, grade, rodada ou valor inesperado."""
    campos = grib_simples.ler_campos(dados)
    saida: dict[str, Any] = {
        "validade": _z(rodada + timedelta(hours=previsao_h)),
        "rodada": _z(rodada),
        "nx": NX, "ny": NY, "lon0": OESTE, "lat0": NORTE, "dlon": PASSO_GRAUS, "dlat": -PASSO_GRAUS,
    }
    for chave, (disciplina, categoria, numero, superficie, nivel, minimo, maximo) in VARIAVEIS.items():
        # Só o campo instantâneo (4.0): o NOMADS manda também a nebulosidade média do intervalo (4.8).
        achados = [c for c in campos
                   if (c.disciplina, c.categoria, c.numero, c.superficie, c.modelo_produto)
                   == (disciplina, categoria, numero, superficie, 0) and c.nivel == nivel]
        if len(achados) != 1:
            raise grib_simples.GribInvalido(f"{chave}: {len(achados)} campos instantâneos, esperado 1")
        campo = achados[0]
        if campo.referencia != rodada or campo.previsao_h != previsao_h:
            raise grib_simples.GribInvalido(
                f"{chave}: rodada {_z(campo.referencia)} +{campo.previsao_h} h, pedido {_z(rodada)} +{previsao_h} h")
        if campo.grade != GRADE_ESPERADA:
            raise grib_simples.GribInvalido(f"{chave}: grade inesperada {campo.grade}")
        presentes = [v for v in campo.valores if v is not None]
        if presentes and not (minimo <= min(presentes) and max(presentes) <= maximo):
            raise grib_simples.GribInvalido(f"{chave}: valores fora da faixa da unidade esperada")
        if chave == "nuvens":
            saida[chave] = [None if v is None else min(100, max(0, round(v))) for v in campo.valores]
        else:
            saida[chave] = [None if v is None else round(v * 10) for v in campo.valores]
    return saida


def _bloco_anterior(pasta_camadas: Path) -> dict[str, Any] | None:
    """Último bloco publicado, se a rodada e todos os arquivos dele ainda estiverem de pé."""
    try:
        bloco = ler_json(pasta_camadas / "parcial" / "vento.json")
        _ler_z(bloco["rodada"])
        quadros = bloco["quadros"]
        if not quadros:
            return None
        for quadro in quadros:
            if not (pasta_camadas / "vento" / Path(quadro["arquivo"]).name).is_file():
                return None
        return bloco
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def _bloco(anterior: dict[str, Any] | None, agora: datetime, falha: str | None) -> dict[str, Any]:
    if anterior is None:
        bloco = {"estado": "indisponivel", "motivo": falha or "nenhuma rodada baixada ainda", **FIXOS,
                 "atualizado_em": None, "rodada": None, "quadros": []}
    else:
        bloco = {**anterior, **FIXOS, "estado": "ok", "motivo": None}
        if agora - _ler_z(anterior["rodada"]) > IDADE_MAXIMA:
            bloco["estado"] = "atrasado"
            bloco["motivo"] = "a rodada tem mais de 11 h" + (f"; {falha}" if falha else "")
    if falha:
        bloco["_falha"] = True  # o integrador recua o ritmo e não publica esta chave
    return bloco


def _baixar_rodada(
    rodada: datetime,
    agora: datetime,
    *,
    abrir: Callable[..., Any],
    esperar: Callable[[float], bool],
) -> list[tuple[datetime, dict[str, Any]]]:
    prazo = time.monotonic() + PRAZO_TOTAL_SEG
    horarios = [v for v in validades(agora) if v >= rodada]
    quadros: dict[datetime, dict[str, Any]] = {}
    # O horário mais distante vem primeiro: se ele já existe, a rodada está completa o bastante.
    for indice, validade in enumerate(reversed(horarios)):
        if indice and esperar(PAUSA_ENTRE_PEDIDOS_SEG):
            raise InterruptedError("coletor encerrando")
        if time.monotonic() > prazo:
            raise TimeoutError("prazo total da coleta estourado")
        previsao_h = int((validade - rodada).total_seconds() // 3600)
        dados = baixar(montar_url(rodada, previsao_h), abrir=abrir, prazo=prazo)
        quadros[validade] = montar_quadro(dados, rodada, previsao_h)
    return sorted(quadros.items())


def atualizar(
    pasta_camadas: Path,
    agora: datetime,
    *,
    abrir: Callable[..., Any] | None = None,
    parada: threading.Event | None = None,
) -> dict[str, Any]:
    """Interface das camadas: devolve o bloco `vento` e grava só `vento/*.json`."""
    abrir = abrir or urllib.request.urlopen
    esperar = (parada or threading.Event()).wait
    anterior = _bloco_anterior(pasta_camadas)
    rodada_atual = _ler_z(anterior["rodada"]) if anterior else None

    falha: str | None = None
    novos: list[tuple[datetime, dict[str, Any]]] | None = None
    rodada_nova: datetime | None = None
    for rodada in rodadas_candidatas(agora):
        if rodada_atual is not None and rodada <= rodada_atual:
            break  # já temos esta ou uma mais nova
        try:
            novos = _baixar_rodada(rodada, agora, abrir=abrir, esperar=esperar)
            rodada_nova = rodada
            break
        except AindaNaoPublicada:
            _log(f"rodada {_z(rodada)} ainda não publicada")
        except InterruptedError as erro:
            falha = str(erro)
            break
        except (OSError, ValueError) as erro:  # rede, prazo, tamanho ou GRIB inesperado
            falha = f"falha ao baixar a rodada {_z(rodada)}: {type(erro).__name__}: {erro}"
            _log(falha)
            break

    if novos is None:
        if anterior is None and falha is None:
            falha = "o NOMADS ainda não publicou nenhuma das rodadas recentes"
        return _bloco(anterior, agora, falha)

    pasta = pasta_camadas / "vento"
    for validade, quadro in novos:
        gravar_json_atomico(pasta / nome_do_quadro(validade), quadro)
    bloco = {
        "rodada": _z(rodada_nova),
        "atualizado_em": agora.isoformat(timespec="seconds"),
        "quadros": [{"horario": _z(v), "arquivo": nome_do_quadro(v)} for v, _ in novos],
    }
    return _bloco(bloco, agora, None)


if __name__ == "__main__":  # conferência manual: python camadas_vento.py <pasta temporária>
    print(json.dumps(atualizar(Path(sys.argv[1]), agora_br()), ensure_ascii=False, indent=2))
