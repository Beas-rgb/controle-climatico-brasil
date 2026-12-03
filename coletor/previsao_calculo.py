"""Cálculo da previsão da semana (contrato v3.5): funções puras, sem rede e sem disco.

Entrada: `properties.timeseries` da MET Norway `complete` e, nas capitais, os dias do CPTEC.
Saída: o objeto `previsao` do contrato, sem `desatualizado` (quem marca é o integrador).

Como a série vira dias:
- Linha do tempo sem sobreposição: usa `next_1_hours` enquanto houver; `next_6_hours` só onde não
  há passo de 1 h. Um período nunca é somado duas vezes; os blocos de 12 h são ignorados.
- Bloco de 6 h que cruza a meia-noite local vai inteiro para o dia com mais horas dele (empate:
  dia seguinte). O dia que recebe e o que cede as horas saem com `aproximado: true`.
- `condicao`: com `chuva_mm` >= 1, o `symbol_code` mais significativo do dia; senão, o do meio-dia.
- Hoje só tem o que ainda não terminou e é sempre `parcial`. Os outros dias precisam de pelo
  menos `MIN_HORAS_DIA` horas cobertas, senão ficam de fora.

Fusos: deslocamento fixo. O `zoneinfo` do Windows depende do pacote `tzdata`, que não é da
biblioteca padrão, e o Brasil não tem horário de verão desde 2019. Se voltar a ter, é aqui que muda.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

log = logging.getLogger(__name__)

DIAS_NA_JANELA = 7
MIN_HORAS_DIA = 20
ID_MET = "met-norway"
MIN_HORAS_PERIODO = 3
PERIODOS_HOJE = (("madrugada", 0, 6), ("manha", 6, 12), ("tarde", 12, 18), ("noite", 18, 24))

# Nome IANA -> horas em relação a UTC.
FUSOS: dict[str, int] = {
    "America/Noronha": -2,
    "America/Sao_Paulo": -3,
    "America/Bahia": -3,
    "America/Maceio": -3,
    "America/Recife": -3,
    "America/Fortaleza": -3,
    "America/Belem": -3,
    "America/Santarem": -3,
    "America/Araguaina": -3,
    "America/Manaus": -4,
    "America/Cuiaba": -4,
    "America/Campo_Grande": -4,
    "America/Porto_Velho": -4,
    "America/Boa_Vista": -4,
    "America/Rio_Branco": -5,
    "America/Eirunepe": -5,
}

# Fuso da maior parte de cada UF. As exceções por município estão em `FUSO_POR_MUNICIPIO`.
FUSO_POR_UF: dict[str, str] = {
    "AC": "America/Rio_Branco", "AL": "America/Maceio", "AM": "America/Manaus",
    "AP": "America/Belem", "BA": "America/Bahia", "CE": "America/Fortaleza",
    "DF": "America/Sao_Paulo", "ES": "America/Sao_Paulo", "GO": "America/Sao_Paulo",
    "MA": "America/Fortaleza", "MG": "America/Sao_Paulo", "MS": "America/Campo_Grande",
    "MT": "America/Cuiaba", "PA": "America/Belem", "PB": "America/Fortaleza",
    "PE": "America/Recife", "PI": "America/Fortaleza", "PR": "America/Sao_Paulo",
    "RJ": "America/Sao_Paulo", "RN": "America/Fortaleza", "RO": "America/Porto_Velho",
    "RR": "America/Boa_Vista", "RS": "America/Sao_Paulo", "SC": "America/Sao_Paulo",
    "SE": "America/Maceio", "SP": "America/Sao_Paulo", "TO": "America/Araguaina",
}

# Decreto 2.784/1913, art. 2º (redação da Lei 12.876/2013): Fernando de Noronha é UTC-2 e a parte do
# Amazonas a oeste da linha Tabatinga - Porto Acre é UTC-5. A lei não lista municípios; do AM entram
# só os que ficam INTEIROS a oeste qualquer que seja o ponto da linha dentro desses dois municípios
# (geometrias de dados/geo). Os cortados pela linha ficam de fora, com o fuso da UF.
# Exceção, por decisão do projeto: Benjamin Constant. A linha corta uma ponta do território (98 % fica
# a oeste), mas a previsão é calculada no centroide, que fica a oeste em todas as linhas testadas.
# Limite conhecido, em America/Manaus por falta de certeza: Boca do Acre, Tabatinga, Pauini e São Paulo
# de Olivença (o lado do centroide depende da linha) e Jutaí, Itamarati, Santo Antônio do Içá e Lábrea
# (centroide a leste, parte do território a oeste).
FUSO_POR_MUNICIPIO: dict[str, str] = {
    "2605459": "America/Noronha",  # Fernando de Noronha (PE)
    "1300201": "America/Eirunepe",  # Atalaia do Norte
    "1300607": "America/Eirunepe",  # Benjamin Constant (pelo centroide)
    "1301407": "America/Eirunepe",  # Eirunepé
    "1301506": "America/Eirunepe",  # Envira
    "1301654": "America/Eirunepe",  # Guajará
    "1301803": "America/Eirunepe",  # Ipixuna
}


@dataclass(frozen=True)
class _Bloco:
    inicio: datetime  # hora local
    horas: int  # 1 ou 6
    instante: dict[str, Any]  # instant.details no início do bloco
    periodo: dict[str, Any]  # details de next_1_hours ou next_6_hours
    simbolo: str | None

    @property
    def fim(self) -> datetime:
        return self.inicio + timedelta(hours=self.horas)


def resolver_fuso(uf_ou_fuso: str) -> tuple[str, timezone]:
    """Aceita a sigla da UF ou um nome de `FUSOS`."""
    if not isinstance(uf_ou_fuso, str):
        raise ValueError(f"UF ou fuso deve ser texto, veio {type(uf_ou_fuso).__name__}")
    nome = FUSO_POR_UF.get(uf_ou_fuso.upper(), uf_ou_fuso)
    if nome not in FUSOS:
        raise ValueError(f"UF ou fuso desconhecido: {uf_ou_fuso!r}")
    return nome, timezone(timedelta(hours=FUSOS[nome]))


def fuso_do_municipio(id_municipio: str, uf: str) -> str:
    """Nome do fuso a passar para `montar_previsao` numa cidade ou região administrativa."""
    return FUSO_POR_MUNICIPIO.get(str(id_municipio)) or resolver_fuso(uf)[0]


def _objeto(valor: Any, onde: str) -> dict[str, Any]:
    """`None` ou ausente vale objeto vazio; outro tipo é entrada inválida."""
    if valor is None:
        return {}
    if not isinstance(valor, dict):
        raise ValueError(f"{onde}: esperava um objeto, veio {type(valor).__name__}")
    return valor


def _numero(origem: dict[str, Any], chave: str, onde: str) -> float | None:
    valor = origem.get(chave)
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError(f"{onde}: {chave} não é um número ({valor!r})")
    return float(valor)


def _ler_serie(timeseries: Any, fuso: timezone) -> list[tuple[datetime, dict[str, Any]]]:
    if not isinstance(timeseries, list) or not timeseries:
        raise ValueError("série da MET vazia ou que não é uma lista")
    serie: list[tuple[datetime, dict[str, Any]]] = []
    for posicao, item in enumerate(timeseries):
        onde = f"timeseries[{posicao}]"
        item = _objeto(item, onde)
        texto = item.get("time")
        if not isinstance(texto, str):
            raise ValueError(f"{onde}: sem \"time\"")
        try:
            quando = datetime.fromisoformat(texto)
        except ValueError:
            raise ValueError(f"{onde}: \"time\" ilegível ({texto!r})") from None
        if quando.tzinfo is None:
            raise ValueError(f"{onde}: \"time\" sem fuso ({texto!r})")
        quando = quando.astimezone(fuso)
        if serie and quando <= serie[-1][0]:
            raise ValueError(f"{onde}: horários fora de ordem ou repetidos")
        serie.append((quando, _objeto(item.get("data"), f"{onde}.data")))
    return serie


def _montar_blocos(serie: list[tuple[datetime, dict[str, Any]]]) -> list[_Bloco]:
    """Linha do tempo sem sobreposição, preferindo o passo de 1 h."""
    horarios = [quando for quando, dados in serie if dados.get("next_1_hours") is not None]
    blocos: list[_Bloco] = []
    coberto_ate: datetime | None = None
    for quando, dados in serie:
        if coberto_ate is not None and quando < coberto_ate:
            continue
        if dados.get("next_1_hours") is not None:
            chave, horas = "next_1_hours", 1
        elif dados.get("next_6_hours") is not None:
            chave, horas = "next_6_hours", 6
            # Há passo de 1 h dentro destas 6 h: ele vale mais, e este bloco fica de fora.
            if any(quando < h < quando + timedelta(hours=6) for h in horarios):
                continue
        else:
            continue
        onde = f"{quando.isoformat()} {chave}"
        periodo = _objeto(dados[chave], onde)
        resumo = _objeto(periodo.get("summary"), f"{onde}.summary")
        simbolo = resumo.get("symbol_code")
        if simbolo is not None and not isinstance(simbolo, str):
            raise ValueError(f"{onde}: symbol_code não é texto")
        instante = _objeto(_objeto(dados.get("instant"), f"{onde}.instant").get("details"), onde)
        detalhes = _objeto(periodo.get("details"), f"{onde}.details")
        blocos.append(_Bloco(quando, horas, instante, detalhes, simbolo or None))
        coberto_ate = quando + timedelta(hours=horas)
    return blocos


def _dia_do_bloco(bloco: _Bloco) -> tuple[date, bool]:
    """Dia a que o bloco pertence e se ele cruza a meia-noite local."""
    dia = bloco.inicio.date()
    meia_noite = datetime.combine(dia + timedelta(days=1), time(), bloco.inicio.tzinfo)
    if bloco.fim <= meia_noite:
        return dia, False
    antes = meia_noite - bloco.inicio
    depois = bloco.fim - meia_noite
    return (meia_noite.date() if depois >= antes else dia), True


def _arredondar(valor: float | None, casas: int = 1) -> float | None:
    return None if valor is None else round(valor, casas)


def _inteiro(valor: float | None) -> int | None:
    return None if valor is None else int(round(valor))


def _kmh(bloco: _Bloco) -> float | None:
    ms = _numero(bloco.instante, "wind_speed", bloco.inicio.isoformat())
    return None if ms is None else ms * 3.6


def _media_por_horas(blocos: list[_Bloco], chave: str) -> float | None:
    """Média ponderada pela duração: um bloco de 6 h pesa como 6 passos de 1 h."""
    soma = peso = 0.0
    for b in blocos:
        valor = _numero(b.instante, chave, b.inicio.isoformat())
        if valor is not None:
            soma += valor * b.horas
            peso += b.horas
    return soma / peso if peso else None


def _extremos(blocos: list[_Bloco]) -> tuple[float | None, float | None]:
    minimas: list[float] = []
    maximas: list[float] = []
    for b in blocos:
        onde = b.inicio.isoformat()
        if b.horas == 1:
            t = _numero(b.instante, "air_temperature", onde)
            minima = maxima = t
        else:
            minima = _numero(b.periodo, "air_temperature_min", onde)
            maxima = _numero(b.periodo, "air_temperature_max", onde)
        if minima is not None:
            minimas.append(minima)
        if maxima is not None:
            maximas.append(maxima)
    return min(minimas, default=None), max(maximas, default=None)


def _chuva_total(blocos: list[_Bloco]) -> float | None:
    """Soma do dia; faltando algum período, o total não pode ser afirmado."""
    partes = [_numero(b.periodo, "precipitation_amount", b.inicio.isoformat()) for b in blocos]
    if any(p is None for p in partes):
        return None
    return sum(partes)


def _severidade(simbolo: str) -> int:
    """Trovoada > neve/granizo > chuva forte > chuva > chuva fraca > demais."""
    base = simbolo.split("_", 1)[0]  # tira _day, _night, _polartwilight
    if "thunder" in base:
        return 5
    if "snow" in base or "sleet" in base or "hail" in base:
        return 4
    if base.startswith("heavyrain"):
        return 3
    if base.startswith("rain"):
        return 2
    if base.startswith("lightrain"):
        return 1
    return 0


def _condicao_do_dia(dia: date, blocos: list[_Bloco], chuva_mm: float | None) -> str | None:
    """Sempre um `symbol_code` da fonte.

    Com 1 mm ou mais, o mais significativo do dia (empate: o mais perto do meio-dia); senão,
    o do bloco que contém o meio-dia local, ou do mais próximo dele.
    """
    com_simbolo = [b for b in blocos if b.simbolo]
    if not com_simbolo:
        return None
    meio_dia = datetime.combine(dia, time(12), com_simbolo[0].inicio.tzinfo)
    choveu = chuva_mm is not None and chuva_mm >= 1

    def ordem(b: _Bloco) -> tuple[int, timedelta, bool, datetime]:
        contem = b.inicio <= meio_dia < b.fim
        folga = timedelta() if contem else max(b.inicio - meio_dia, meio_dia - b.fim)
        return -_severidade(b.simbolo) if choveu else 0, folga, not contem, b.inicio

    return min(com_simbolo, key=ordem).simbolo


def _trovoada(blocos: list[_Bloco]) -> bool | None:
    """True com algum `thunder`; False só se todo o período tem símbolo; senão None."""
    if any(b.simbolo and "thunder" in b.simbolo for b in blocos):
        return True
    return False if all(b.simbolo for b in blocos) else None


def _ler_item_cptec(item: Any, onde: str) -> tuple[str, dict[str, Any]]:
    if not isinstance(item, dict):
        raise ValueError(f"{onde}: esperava um objeto")
    bruta = item.get("data")
    try:
        data = date.fromisoformat(bruta).isoformat()
    except (TypeError, ValueError):
        raise ValueError(f"{onde}: \"data\" ausente ou ilegível ({bruta!r})") from None
    condicao = item.get("condicao_desc") or item.get("condicao")
    if condicao is not None and not isinstance(condicao, str):
        raise ValueError(f"{onde}: condição não é texto ({condicao!r})")
    return data, {
        "condicao": (condicao or "").strip() or None,
        "min": _inteiro(_numero(item, "min", onde)),
        "max": _inteiro(_numero(item, "max", onde)),
    }


def validar_cptec(cptec_dias: list | None) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Separa os dias aproveitáveis do CPTEC dos itens ruins.

    Aceita os itens de `clima` da BrasilAPI (`data`, `condicao_desc`/`condicao`, `min`, `max`).
    Devolve `({data: {condicao, min, max}}, motivos)`. `montar_previsao` deixa os itens ruins de
    fora: o integrador deve chamar esta função e registrar os `motivos`. Só um valor que não seja
    lista nem `None` é `ValueError`.
    """
    if cptec_dias is None:
        return {}, []
    if not isinstance(cptec_dias, list):
        raise ValueError("cptec_dias deve ser uma lista ou None")
    por_data: dict[str, dict[str, Any]] = {}
    motivos: list[str] = []
    for posicao, item in enumerate(cptec_dias):
        onde = f"cptec_dias[{posicao}]"
        try:
            data, resumo = _ler_item_cptec(item, onde)
        except ValueError as erro:
            motivos.append(str(erro))
            continue
        if data in por_data:
            motivos.append(f"{onde}: data repetida ({data}); vale a primeira")
            continue
        por_data[data] = resumo
    return por_data, motivos


def _resumir_dia(
    dia: date,
    blocos: list[_Bloco],
    aproximado: bool,
    parcial: bool,
    cptec: dict[str, Any] | None,
) -> dict[str, Any]:
    minima, maxima = _extremos(blocos)
    chuva = _arredondar(_chuva_total(blocos))
    ventos = [v for v in map(_kmh, blocos) if v is not None]
    return {
        "data": dia.isoformat(),
        "parcial": parcial,
        "resolucao_h": max(b.horas for b in blocos),
        "aproximado": aproximado,
        "min": _arredondar(minima),
        "max": _arredondar(maxima),
        "chuva_mm": chuva,
        "vento_max_kmh": _arredondar(max(ventos, default=None)),
        "umidade_media": _inteiro(_media_por_horas(blocos, "relative_humidity")),
        "nuvens_pct": _inteiro(_media_por_horas(blocos, "cloud_area_fraction")),
        "condicao": _condicao_do_dia(dia, blocos, chuva),
        "trovoada": _trovoada(blocos),
        "cptec": cptec,
    }


def _resumir_hora(bloco: _Bloco) -> dict[str, Any]:
    onde = bloco.inicio.isoformat()
    direcao = _numero(bloco.instante, "wind_from_direction", onde)
    return {
        "hora": bloco.inicio.isoformat(timespec="seconds"),
        "temperatura": _arredondar(_numero(bloco.instante, "air_temperature", onde)),
        "chuva_mm": _arredondar(_numero(bloco.periodo, "precipitation_amount", onde)),
        "vento_kmh": _arredondar(_kmh(bloco)),
        "direcao_graus": None if direcao is None else int(round(direcao)) % 360,
        "nuvens_pct": _inteiro(_numero(bloco.instante, "cloud_area_fraction", onde)),
        "condicao": bloco.simbolo,
    }


def _so_instantes_de_hoje(resumo: dict[str, Any], blocos: list[_Bloco]) -> None:
    """Hoje feito de bloco de 6 h que cruza a meia-noite: o bloco pertence ao dia seguinte.

    Chuva, condição e trovoada do bloco podem ser inteiras de amanhã e contá-las aqui seria contar
    duas vezes; ficam `null`. Mín./máx. só do instante (`air_temperature`) do início do bloco, que
    é de hoje; os extremos de 6 h alcançariam amanhã.
    """
    temperaturas = [t for t in (_numero(b.instante, "air_temperature", b.inicio.isoformat()) for b in blocos)
                    if t is not None]
    resumo["min"] = _arredondar(min(temperaturas, default=None))
    resumo["max"] = _arredondar(max(temperaturas, default=None))
    resumo["chuva_mm"] = None
    resumo["condicao"] = None
    resumo["trovoada"] = None


def _bloco_de_horas_guardadas(horas_guardadas: list | None, fuso: timezone, hoje: date) -> list[_Bloco]:
    """Horas de hoje guardadas de previsões anteriores, no formato dos blocos de 1 h."""
    blocos: list[_Bloco] = []
    for quando, h in sorted(_horas_de_hoje(horas_guardadas, "guardadas", fuso, hoje).items()):
        vento = h.get("vento_kmh")
        instante = {
            "air_temperature": h.get("temperatura"),
            "wind_speed": None if vento is None else vento / 3.6,
            "cloud_area_fraction": h.get("nuvens_pct"),
            "wind_from_direction": h.get("direcao_graus"),
        }
        blocos.append(_Bloco(quando, 1, instante, {"precipitation_amount": h.get("chuva_mm")},
                             h.get("condicao") or None))
    return blocos


def montar_previsao(
    timeseries: list,
    uf_ou_fuso: str,
    agora: datetime,
    atualizado_em: str | None,
    valido_ate: str | None,
    cptec_dias: list | None,
    horas_guardadas: list | None = None,
) -> dict:
    """Monta o objeto `previsao`. Entrada inválida ou sem nenhum dia aproveitável: `ValueError`.

    Item ruim em `cptec_dias` fica de fora sem derrubar o resto; os motivos saem de `validar_cptec`.

    Hoje (`parcial: true`) entra enquanto houver o que resta do dia: horas da série ou, se a
    série só tem um bloco de 6 h que cruza a meia-noite (o dia seguinte o recebe), esse bloco
    (`aproximado: true`, só com os instantes de hoje: chuva, condição e trovoada `null`); sem nada disso, as `horas_guardadas` de hoje (previsões anteriores),
    sem completar com nada que a fonte não deu.
    """
    nome_fuso, fuso = resolver_fuso(uf_ou_fuso)
    if not isinstance(agora, datetime) or agora.utcoffset() is None:
        raise ValueError("agora deve ser um datetime com fuso")
    for campo, valor in (("atualizado_em", atualizado_em), ("valido_ate", valido_ate)):
        if valor is not None and not isinstance(valor, str):
            raise ValueError(f"{campo} deve ser texto ou None")
    cptec, _ = validar_cptec(cptec_dias)  # quem registra os motivos é o integrador
    blocos = _montar_blocos(_ler_serie(timeseries, fuso))

    hoje = agora.astimezone(fuso).date()
    ultimo = hoje + timedelta(days=DIAS_NA_JANELA - 1)
    por_dia: dict[date, list[_Bloco]] = {}
    aproximados: set[date] = set()
    for bloco in blocos:
        if bloco.fim <= agora:
            continue
        dia, cruzou = _dia_do_bloco(bloco)
        if cruzou:  # o dia que recebe e o que cede, mesmo que um deles esteja fora da janela
            inicio = bloco.inicio.date()
            aproximados.update((inicio, inicio + timedelta(days=1)))
        if hoje <= dia <= ultimo:
            por_dia.setdefault(dia, []).append(bloco)

    de_bloco_cruzado = False
    if hoje not in por_dia:
        meia_noite = datetime.combine(hoje + timedelta(days=1), time(), fuso)
        cruzam = [b for b in blocos if b.fim > agora and b.inicio.date() == hoje and b.fim > meia_noite]
        if cruzam:  # o bloco continua valendo no dia seguinte; aqui só mostra o que resta de hoje
            por_dia[hoje] = cruzam
            aproximados.add(hoje)
            de_bloco_cruzado = True
    guardado = _bloco_de_horas_guardadas(horas_guardadas, fuso, hoje) if hoje not in por_dia else []
    if guardado:
        por_dia[hoje] = guardado

    dias: list[dict[str, Any]] = []
    horas: list[dict[str, Any]] = []
    for dia in sorted(por_dia):
        do_dia = por_dia[dia]
        parcial = dia == hoje
        if not parcial and sum(b.horas for b in do_dia) < MIN_HORAS_DIA:
            continue
        resumo = _resumir_dia(dia, do_dia, dia in aproximados, parcial, cptec.get(dia.isoformat()))
        if de_bloco_cruzado and parcial:
            _so_instantes_de_hoje(resumo, do_dia)
        dias.append(resumo)
        if do_dia is not guardado:  # hora guardada já passou: não entra em `horas`
            horas.extend(_resumir_hora(b) for b in do_dia if b.horas == 1)

    if not dias:
        raise ValueError("a série não tem nenhum dia aproveitável a partir de hoje")
    return {
        "fuso": nome_fuso,
        "atualizado_em": atualizado_em,
        "valido_ate": valido_ate,
        "fontes": [ID_MET],
        "dias": dias,
        "horas": horas,
    }


# --- Hoje (contrato v3.6) -------------------------------------------------------------------------

_CAMPOS_NUMERICOS_HORA = ("temperatura", "chuva_mm", "vento_kmh", "direcao_graus", "nuvens_pct")


def _agora_local(agora: Any, fuso: timezone) -> datetime:
    if not isinstance(agora, datetime) or agora.utcoffset() is None:
        raise ValueError("agora deve ser um datetime com fuso")
    return agora.astimezone(fuso)


def _ler_hora(item: Any, fuso: timezone) -> tuple[datetime, dict[str, Any]]:
    """Valida um item de `horas`. Devolve (início da hora no fuso local, cópia com `hora` local).

    `ValueError` com o motivo se o item não serve: não é objeto, `hora` ausente, ilegível, sem
    deslocamento ou fora da hora cheia, ou campo numérico que não é número (bool, NaN, infinito).
    """
    if not isinstance(item, dict):
        raise ValueError(f"esperava um objeto, veio {type(item).__name__}")
    texto = item.get("hora")
    if not isinstance(texto, str):
        raise ValueError("sem \"hora\"")
    try:
        quando = datetime.fromisoformat(texto)
    except ValueError:
        raise ValueError(f"\"hora\" ilegível ({texto!r})") from None
    if quando.utcoffset() is None:
        raise ValueError(f"\"hora\" sem deslocamento ({texto!r})")
    quando = quando.astimezone(fuso)
    if (quando.minute, quando.second, quando.microsecond) != (0, 0, 0):
        raise ValueError(f"\"hora\" fora da hora cheia ({texto!r})")
    for campo in _CAMPOS_NUMERICOS_HORA:
        _numero(item, campo, texto)
    condicao = item.get("condicao")
    if condicao is not None and not isinstance(condicao, str):
        raise ValueError(f"{texto}: condicao não é texto ({condicao!r})")
    copia = dict(item)
    copia["hora"] = quando.isoformat(timespec="seconds")
    return quando, copia


def _horas_de_hoje(lista: Any, nome: str, fuso: timezone, hoje: date) -> dict[datetime, dict[str, Any]]:
    """Itens válidos da data local `hoje`, por hora. Item inválido é descartado e registrado;
    repetida na mesma lista: vale a última."""
    if lista is None:
        return {}
    if not isinstance(lista, list):
        raise ValueError(f"{nome} deve ser uma lista")
    por_hora: dict[datetime, dict[str, Any]] = {}
    for posicao, bruto in enumerate(lista):
        try:
            quando, copia = _ler_hora(bruto, fuso)
        except ValueError as erro:
            log.warning("hoje: %s[%d] descartado: %s", nome, posicao, erro)
            continue
        if quando.date() == hoje:
            por_hora[quando] = copia
    return por_hora


def mesclar_horas_hoje(guardadas: list, novas: list, uf_ou_fuso: str, agora: datetime) -> list:
    """Junta as horas guardadas com as novas, só da data local de `agora`, ordenadas.

    A hora nova substitui a guardada da mesma hora (inteira, sem misturar campos); a guardada nunca
    apaga a nova. Horas de outras datas locais são descartadas (virada do dia). O instante é que
    define a hora: `hora` com outro deslocamento é convertida para o fuso e sai com o deslocamento local.
    Item inválido é descartado e registrado em `logging`. `guardadas` pode ser `None`.
    """
    _, fuso = resolver_fuso(uf_ou_fuso)
    hoje = _agora_local(agora, fuso).date()
    juntas = _horas_de_hoje(guardadas, "guardadas", fuso, hoje)
    juntas.update(_horas_de_hoje(novas, "novas", fuso, hoje))
    return [juntas[quando] for quando in sorted(juntas)]


def _valor(hora: dict[str, Any], campo: str) -> float | None:
    return _numero(hora, campo, hora["hora"])


def _soma_chuva(horas: list[dict[str, Any]]) -> float | None:
    conhecidas = [v for v in (_valor(h, "chuva_mm") for h in horas) if v is not None]
    return _arredondar(sum(conhecidas)) if conhecidas else None


def _condicao_das_horas(
    horas: list[tuple[datetime, dict[str, Any]]], chuva_mm: float | None, referencia: datetime
) -> str | None:
    """Regra da v3.5 em horas soltas: com 1 mm ou mais, o símbolo mais significativo (empate: o
    mais perto de `referencia`); senão o da hora que contém `referencia` ou a mais perto dela (empate: a mais cedo)."""
    com_simbolo = [(q, h["condicao"]) for q, h in horas if h.get("condicao")]
    if not com_simbolo:
        return None
    choveu = chuva_mm is not None and chuva_mm >= 1

    def ordem(par: tuple[datetime, str]) -> tuple[int, timedelta, bool, datetime]:
        quando, simbolo = par
        fim = quando + timedelta(hours=1)
        contem = quando <= referencia < fim
        folga = timedelta() if contem else max(quando - referencia, referencia - fim)
        return (-_severidade(simbolo) if choveu else 0), folga, not contem, quando

    return min(com_simbolo, key=ordem)[1]


def _resumo_de_horas(
    horas: list[tuple[datetime, dict[str, Any]]], referencia: datetime
) -> dict[str, Any]:
    temperaturas = [v for v in (_valor(h, "temperatura") for _, h in horas) if v is not None]
    ventos = [v for v in (_valor(h, "vento_kmh") for _, h in horas) if v is not None]
    chuva = _soma_chuva([h for _, h in horas])
    return {
        "min": _arredondar(min(temperaturas, default=None)),
        "max": _arredondar(max(temperaturas, default=None)),
        "chuva_mm": chuva,
        "vento_max_kmh": _arredondar(max(ventos, default=None)),
        "condicao": _condicao_das_horas(horas, chuva, referencia),
    }


def montar_hoje(horas: list, uf_ou_fuso: str, agora: datetime) -> dict | None:
    """Monta `previsao.hoje` (v3.6) com as horas da data local de `agora`; `None` sem nenhuma.

    Só usa o que veio em `horas`: o que falta fica `null` ou fora da conta, nunca é estimado.
    Item inválido é descartado e registrado; repetida: vale a última. `cobertura_h` conta as horas
    com temperatura. Período com menos de `MIN_HORAS_PERIODO` horas com temperatura fica todo `null`.
    `chuva_restante_mm` soma da hora corrente até as 23h e é `null` se alguma delas não tiver chuva.
    """
    _, fuso = resolver_fuso(uf_ou_fuso)
    local = _agora_local(agora, fuso)
    hoje = local.date()
    por_hora = _horas_de_hoje(horas, "horas", fuso, hoje)
    if not por_hora:
        return None
    inicio_dia = datetime.combine(hoje, time(), fuso)
    ordenadas = sorted(por_hora.items())
    com_temperatura = [(q, h) for q, h in ordenadas if _valor(h, "temperatura") is not None]

    # Chuva, vento e símbolo valem também numa hora sem temperatura.
    dia = _resumo_de_horas(ordenadas, datetime.combine(hoje, time(12), fuso))
    restantes = [inicio_dia + timedelta(hours=h) for h in range(local.hour, 24)]
    chuvas = [None if q not in por_hora else _valor(por_hora[q], "chuva_mm") for q in restantes]
    restante = None if any(c is None for c in chuvas) else _arredondar(sum(chuvas))

    periodos = []
    for nome, de, ate in PERIODOS_HOJE:
        do_periodo = [(q, h) for q, h in ordenadas if de <= q.hour < ate]
        cobertura = sum(1 for _, h in do_periodo if _valor(h, "temperatura") is not None)
        estado = "passado" if ate <= local.hour else "atual" if de <= local.hour < ate else "futuro"
        if cobertura >= MIN_HORAS_PERIODO:
            meio = inicio_dia + timedelta(hours=(de + ate) / 2)
            valores = _resumo_de_horas(do_periodo, meio)
        else:
            valores = dict.fromkeys(("min", "max", "chuva_mm", "vento_max_kmh", "condicao"))
        periodos.append({"nome": nome, "inicio_h": de, "fim_h": ate, "estado": estado,
                         "cobertura_h": cobertura, **valores})

    return {
        "data": hoje.isoformat(),
        "completo": len(com_temperatura) == 24,
        "cobertura_h": len(com_temperatura),
        "min": dia["min"],
        "max": dia["max"],
        "chuva_mm": dia["chuva_mm"],
        "chuva_restante_mm": restante,
        "vento_max_kmh": dia["vento_max_kmh"],
        "condicao": dia["condicao"],
        "trovoada": _trovoada_das_horas([h for _, h in ordenadas]),
        "periodos": periodos,
    }


def _trovoada_das_horas(horas: list[dict[str, Any]]) -> bool | None:
    """True com algum `thunder`; False só com as 24 horas presentes e todas com símbolo; senão None."""
    if any(h.get("condicao") and "thunder" in h["condicao"] for h in horas):
        return True
    return False if len(horas) == 24 and all(h.get("condicao") for h in horas) else None
