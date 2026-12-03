"""Leitor mínimo de GRIB2 (só stdlib): grade latitude/longitude regular e empacotamento simples.

Atende o filtro GRIB do NOMADS (GFS 0,5°). Tudo que fugir do esperado é recusado com `GribInvalido`:
outra edição, outro modelo de grade (≠ 3.0), outro empacotamento (≠ 5.0), vento relativo à grade,
varredura por colunas, tamanhos que não fecham ou mensagem truncada.

Os valores saem sempre na ordem canônica: linhas de norte para sul, cada uma de oeste para leste.
Ponto fora do bitmap vira `None`.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from datetime import datetime, timezone

MAX_PONTOS = 1_000_000
_MILHAO = 1_000_000


class GribInvalido(ValueError):
    """A resposta não é o GRIB2 que sabemos ler."""


@dataclass(frozen=True)
class Grade:
    nx: int
    ny: int
    lon0: float  # oeste, em [-180, 180)
    lat0: float  # norte
    dlon: float  # positivo
    dlat: float  # negativo (norte para sul)


@dataclass(frozen=True)
class Campo:
    disciplina: int
    categoria: int
    numero: int
    modelo_produto: int  # 0 = instantâneo; 8 = média/acumulado num intervalo
    referencia: datetime  # rodada, UTC
    previsao_h: int
    superficie: int
    nivel: float
    grade: Grade
    valores: list[float | None]


def _u(secao: bytes, inicio: int, tamanho: int) -> int:
    return int.from_bytes(secao[inicio:inicio + tamanho], "big")


def _sm(secao: bytes, inicio: int, tamanho: int) -> int:
    """Inteiro em sinal e magnitude, como o GRIB codifica negativos."""
    valor = _u(secao, inicio, tamanho)
    bit_sinal = 1 << (tamanho * 8 - 1)
    return -(valor - bit_sinal) if valor & bit_sinal else valor


def _secoes(dados: bytes, inicio: int) -> tuple[int, dict[int, bytes], int]:
    """Uma mensagem a partir de `inicio`: (disciplina, seções, posição seguinte)."""
    if len(dados) - inicio < 20 or dados[inicio:inicio + 4] != b"GRIB":
        raise GribInvalido("a resposta não começa com a assinatura GRIB")
    if dados[inicio + 7] != 2:
        raise GribInvalido(f"edição GRIB {dados[inicio + 7]}, esperada 2")
    total = _u(dados, inicio + 8, 8)
    fim = inicio + total
    if total < 20 or fim > len(dados):
        raise GribInvalido("mensagem truncada")
    if dados[fim - 4:fim] != b"7777":
        raise GribInvalido("mensagem sem o fecho 7777")
    secoes: dict[int, bytes] = {}
    pos = inicio + 16
    while pos < fim - 4:
        if pos + 5 > fim - 4:
            raise GribInvalido("seção truncada")
        tamanho = _u(dados, pos, 4)
        numero = dados[pos + 4]
        if tamanho < 5 or pos + tamanho > fim - 4:
            raise GribInvalido(f"seção {numero} com tamanho inválido")
        if numero in secoes:
            raise GribInvalido(f"seção {numero} repetida (vários campos por mensagem não são tratados)")
        secoes[numero] = dados[pos:pos + tamanho]
        pos += tamanho
    faltando = [n for n in (1, 3, 4, 5, 6, 7) if n not in secoes]
    if faltando:
        raise GribInvalido(f"faltam as seções {faltando}")
    return dados[inicio + 6], secoes, fim


def _grade(g: bytes) -> tuple[Grade, int]:
    """Lê a seção 3; devolve a grade canônica e o byte de varredura."""
    if len(g) < 72 or _u(g, 12, 2) != 0:
        raise GribInvalido("a grade não é latitude/longitude regular (modelo 3.0)")
    if g[10] != 0:
        raise GribInvalido("grade com linhas de tamanho variável")
    nx, ny, pontos = _u(g, 30, 4), _u(g, 34, 4), _u(g, 6, 4)
    if not (0 < nx * ny <= MAX_PONTOS) or pontos != nx * ny:
        raise GribInvalido(f"dimensões incoerentes: {nx} x {ny}, {pontos} pontos")
    if _u(g, 38, 4) != 0 or _u(g, 42, 4) not in (0, 0xFFFFFFFF):
        raise GribInvalido("unidade angular da grade diferente de microgrado")
    resolucao, varredura = g[54], g[71]
    if resolucao & 0x30 != 0x30:
        raise GribInvalido("a grade não informa os passos")
    if resolucao & 0x08:
        raise GribInvalido("componentes do vento relativas à grade, não ao leste/norte")
    if varredura & 0x3F:
        raise GribInvalido(f"ordem de varredura não tratada: {varredura:#04x}")
    la1, lo1 = _sm(g, 46, 4), _u(g, 50, 4)
    la2, lo2 = _sm(g, 55, 4), _u(g, 59, 4)
    di, dj = _u(g, 63, 4), _u(g, 67, 4)
    if di <= 0 or dj <= 0:
        raise GribInvalido("passo de grade nulo")
    sentido_i = -1 if varredura & 0x80 else 1
    sentido_j = 1 if varredura & 0x40 else -1
    if la2 - la1 != sentido_j * (ny - 1) * dj:
        raise GribInvalido("latitudes extremas não batem com a ordem de varredura")
    if (lo2 - lo1 - sentido_i * (nx - 1) * di) % (360 * _MILHAO) != 0:
        raise GribInvalido("longitudes extremas não batem com a ordem de varredura")
    norte = max(la1, la2)
    oeste = lo1 if sentido_i > 0 else lo2
    oeste = (oeste + 180 * _MILHAO) % (360 * _MILHAO) - 180 * _MILHAO
    return Grade(nx, ny, oeste / _MILHAO, norte / _MILHAO, di / _MILHAO, -dj / _MILHAO), varredura


def _desempacotar(corpo: bytes, quantidade: int, bits: int) -> list[int]:
    if len(corpo) != (quantidade * bits + 7) // 8:
        raise GribInvalido("seção de dados com tamanho diferente do declarado")
    saida: list[int] = []
    acumulado = disponiveis = 0
    entrada = iter(corpo)
    for _ in range(quantidade):
        while disponiveis < bits:
            acumulado = (acumulado << 8) | next(entrada)
            disponiveis += 8
        disponiveis -= bits
        saida.append(acumulado >> disponiveis)
        acumulado &= (1 << disponiveis) - 1
    return saida


def _valores(secoes: dict[int, bytes], pontos: int) -> list[float | None]:
    r, b, d = secoes[5], secoes[6], secoes[7]
    if len(r) < 21 or _u(r, 9, 2) != 0:
        raise GribInvalido("o empacotamento não é o simples (modelo 5.0)")
    quantidade = _u(r, 5, 4)
    referencia = struct.unpack(">f", r[11:15])[0]
    escala_2, escala_10, bits = _sm(r, 15, 2), _sm(r, 17, 2), r[19]
    if bits > 32 or not math.isfinite(referencia) or abs(escala_2) > 100 or abs(escala_10) > 30:
        raise GribInvalido("parâmetros de empacotamento fora do esperado")

    presentes: list[bool] | None = None
    indicador = b[5]
    if indicador == 0:
        mapa = b[6:]
        if len(mapa) != (pontos + 7) // 8:
            raise GribInvalido("bitmap com tamanho errado")
        presentes = [bool(mapa[i >> 3] & (0x80 >> (i & 7))) for i in range(pontos)]
        esperados = sum(presentes)
    elif indicador == 255:
        esperados = pontos
    else:
        raise GribInvalido(f"indicador de bitmap não tratado: {indicador}")
    if quantidade != esperados:
        raise GribInvalido(f"{quantidade} valores para {esperados} pontos presentes")

    brutos = _desempacotar(d[5:], quantidade, bits) if bits else [0] * quantidade
    dois, dez = 2.0 ** escala_2, 10.0 ** escala_10
    numeros = [(referencia + x * dois) / dez for x in brutos]
    if presentes is None:
        return numeros
    proximo = iter(numeros)
    return [next(proximo) if tem else None for tem in presentes]


def _canonica(valores: list[float | None], nx: int, varredura: int) -> list[float | None]:
    linhas = [valores[i:i + nx] for i in range(0, len(valores), nx)]
    if varredura & 0x80:  # leste para oeste
        linhas = [linha[::-1] for linha in linhas]
    if varredura & 0x40:  # sul para norte
        linhas.reverse()
    return [v for linha in linhas for v in linha]


def _campo(disciplina: int, secoes: dict[int, bytes]) -> Campo:
    ident, produto = secoes[1], secoes[4]
    if len(ident) < 21:
        raise GribInvalido("seção de identificação curta")
    try:
        referencia = datetime(_u(ident, 12, 2), ident[14], ident[15], ident[16], ident[17], ident[18],
                              tzinfo=timezone.utc)
    except ValueError as erro:
        raise GribInvalido(f"data de referência inválida: {erro}") from erro
    modelo = _u(produto, 7, 2)
    if len(produto) < 34 or modelo not in (0, 8):
        raise GribInvalido(f"modelo de produto 4.{modelo} não tratado")
    if produto[17] != 1:
        raise GribInvalido("o prazo da previsão não está em horas")
    nivel = _sm(produto, 24, 4) / 10.0 ** _sm(produto, 23, 1) if produto[23] != 255 else 0.0
    grade, varredura = _grade(secoes[3])
    return Campo(
        disciplina=disciplina,
        categoria=produto[9],
        numero=produto[10],
        modelo_produto=modelo,
        referencia=referencia,
        previsao_h=_u(produto, 18, 4),
        superficie=produto[22],
        nivel=nivel,
        grade=grade,
        valores=_canonica(_valores(secoes, grade.nx * grade.ny), grade.nx, varredura),
    )


def ler_campos(dados: bytes) -> list[Campo]:
    """Todas as mensagens do arquivo; qualquer problema em qualquer uma invalida o conjunto."""
    campos: list[Campo] = []
    pos = 0
    try:
        while pos < len(dados):
            disciplina, secoes, pos = _secoes(dados, pos)
            campos.append(_campo(disciplina, secoes))
    except (IndexError, struct.error, StopIteration, OverflowError) as erro:
        raise GribInvalido(f"arquivo corrompido: {type(erro).__name__}") from erro
    if not campos:
        raise GribInvalido("resposta vazia")
    return campos
