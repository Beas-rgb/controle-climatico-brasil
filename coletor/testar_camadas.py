"""Testes do integrador das camadas, do vento (GFS) e do leitor de GRIB2. Sem rede.

Uso: python coletor/testar_camadas.py
Os GRIB são montados aqui mesmo; `CAMADAS_GRIB_AMOSTRA=<arquivo>` acrescenta um teste com uma
resposta real do NOMADS (rodada 2026-11-30 12Z, +9 h).
"""
from __future__ import annotations

import io
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import camadas  # noqa: E402
import camadas_vento as vento  # noqa: E402
import grib_simples  # noqa: E402
from io_atomico import gravar_json_atomico, ler_json  # noqa: E402
from validar import validar_camadas  # noqa: E402

UTC = timezone.utc
BR = timezone(timedelta(hours=-3))
AGORA = datetime(2026, 11, 30, 18, 0, tzinfo=BR)  # 21:00 UTC
RODADA = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


# --- montagem de GRIB2 --------------------------------------------------------

def _sm(valor: int, tamanho: int) -> bytes:
    bit = 1 << (tamanho * 8 - 1)
    return (bit | -valor if valor < 0 else valor).to_bytes(tamanho, "big")


def _secao(numero: int, corpo: bytes) -> bytes:
    return struct.pack(">IB", len(corpo) + 5, numero) + corpo


def mensagem(
    valores, *, nx=81, ny=81, la1=-34.0, lo1=286.0, passo=0.5, varredura=0x40, categoria=2, numero=2,
    superficie=103, nivel=10, modelo=0, fh=9, rodada=RODADA, escala_10=1, bits=16, flags=0x30,
    grade_tpl=0, pacote_tpl=0, indicador_bitmap=None, edicao=2,
) -> bytes:
    """Uma mensagem GRIB2 com empacotamento simples; `valores` já na ordem de varredura."""
    presentes = [v for v in valores if v is not None]
    inteiros = [round(v * 10 ** escala_10) for v in presentes]
    minimo = min(inteiros, default=0)
    brutos = [x - minimo for x in inteiros]
    la2 = la1 + (ny - 1) * passo * (1 if varredura & 0x40 else -1)
    lo2 = (lo1 + (nx - 1) * passo * (-1 if varredura & 0x80 else 1)) % 360
    micro = 1_000_000

    s1 = _secao(1, bytes(7) + struct.pack(">HBBBBBBB", rodada.year, rodada.month, rodada.day, rodada.hour, 0, 0, 0, 1))
    grade = bytearray(67)
    grade[1:5] = struct.pack(">I", nx * ny)          # octetos 7-10
    grade[7:9] = struct.pack(">H", grade_tpl)        # 13-14
    grade[25:33] = struct.pack(">II", nx, ny)        # 31-38
    grade[37:41] = b"\xff\xff\xff\xff"               # subdivisões (43-46)
    grade[41:45] = _sm(round(la1 * micro), 4)        # 47-50
    grade[45:49] = struct.pack(">I", round(lo1 * micro))
    grade[49] = flags                                # 55
    grade[50:54] = _sm(round(la2 * micro), 4)        # 56-59
    grade[54:58] = struct.pack(">I", round(lo2 * micro))
    grade[58:66] = struct.pack(">II", round(passo * micro), round(passo * micro))
    grade[66] = varredura                            # 72
    s3 = _secao(3, bytes(grade))
    produto = bytearray(29)
    produto[2:4] = struct.pack(">H", modelo)
    produto[4], produto[5] = categoria, numero
    produto[12] = 1                                  # unidade: hora
    produto[13:17] = struct.pack(">I", fh)
    produto[17], produto[18] = superficie, 0
    produto[19:23] = struct.pack(">I", nivel)
    s4 = _secao(4, bytes(produto))
    s5 = _secao(5, struct.pack(">IH", len(presentes), pacote_tpl) + struct.pack(">f", float(minimo))
                + _sm(0, 2) + _sm(escala_10, 2) + bytes([bits, 0]))
    if len(presentes) != len(valores):
        mapa = bytearray((len(valores) + 7) // 8)
        for i, v in enumerate(valores):
            if v is not None:
                mapa[i >> 3] |= 0x80 >> (i & 7)
        indicador, corpo_mapa = 0, bytes(mapa)
    else:
        indicador, corpo_mapa = 255, b""
    if indicador_bitmap is not None:
        indicador = indicador_bitmap
    s6 = _secao(6, bytes([indicador]) + corpo_mapa)
    empacotado = 0
    for x in brutos:
        empacotado = (empacotado << bits) | x
    total_bits = len(brutos) * bits
    tamanho = (total_bits + 7) // 8
    s7 = _secao(7, (empacotado << (tamanho * 8 - total_bits)).to_bytes(tamanho, "big"))
    corpo = s1 + s3 + s4 + s5 + s6 + s7 + b"7777"
    return b"GRIB\0\0" + bytes([0, edicao]) + struct.pack(">Q", 16 + len(corpo)) + corpo


def grib_do_vento(fh: int, rodada: datetime = RODADA, *, u=3.2, v=-4.5, nuvens=80.0, **extra) -> bytes:
    comum = {"fh": fh, "rodada": rodada, **extra}
    pontos = 81 * 81
    media = {"categoria": 6, "numero": 1, "superficie": 10, "nivel": 0}
    return (mensagem([u] * pontos, numero=2, **comum) + mensagem([v] * pontos, numero=3, **comum)
            + mensagem([nuvens] * pontos, **media, **comum)
            + mensagem([11.0] * pontos, modelo=8, **media, **comum))  # média do intervalo: ignorar


class Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Nomads:
    """NOMADS falso: responde às rodadas publicadas e registra os pedidos."""

    def __init__(self, publicadas=(RODADA,)):
        self.publicadas = set(publicadas)
        self.pedidos: list[tuple[datetime, int]] = []
        self.falhar_no: int | None = None
        self.cabecalhos: list[str] = []

    def __call__(self, pedido, timeout=None):
        consulta = urllib.parse.parse_qs(urllib.parse.urlsplit(pedido.full_url).query)
        rodada = datetime.strptime(consulta["dir"][0].split("/")[1][4:] + consulta["dir"][0].split("/")[2],
                                   "%Y%m%d%H").replace(tzinfo=UTC)
        fh = int(consulta["file"][0].rsplit("f", 1)[1])
        self.cabecalhos.append(pedido.get_header("User-agent"))
        self.pedidos.append((rodada, fh))
        if self.falhar_no == len(self.pedidos):
            raise urllib.error.URLError("caiu no meio")
        if rodada not in self.publicadas:
            raise urllib.error.HTTPError(pedido.full_url, 404, "data file is not present", None, None)
        return Resposta(grib_do_vento(fh, rodada))


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dados = Path(self._tmp.name)
        self.pasta = self.dados / "camadas"
        self.pausa_original = vento.PAUSA_ENTRE_PEDIDOS_SEG
        vento.PAUSA_ENTRE_PEDIDOS_SEG = 0.0
        self.addCleanup(setattr, vento, "PAUSA_ENTRE_PEDIDOS_SEG", self.pausa_original)

    def arquivo(self, camada: str, nome: str, corpo: bytes = b"x") -> Path:
        caminho = self.pasta / camada / nome
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(corpo)
        return caminho


# --- GRIB ----------------------------------------------------------------------

class TesteGrib(unittest.TestCase):
    PEQUENA = {"nx": 3, "ny": 2, "la1": -1.0, "lo1": 300.0, "passo": 1.0}

    def test_ordem_canonica_nas_quatro_varreduras(self):
        # Norte (0): [1, 2, 3]; sul (-1): [4, 5, 6], sempre de oeste para leste na saída.
        casos = {0x40: (-1.0, 300.0, [4, 5, 6, 1, 2, 3]), 0x00: (0.0, 300.0, [1, 2, 3, 4, 5, 6]),
                 0xC0: (-1.0, 302.0, [6, 5, 4, 3, 2, 1]), 0x80: (0.0, 302.0, [3, 2, 1, 6, 5, 4])}
        for varredura, (la1, lo1, valores) in casos.items():
            campo, = grib_simples.ler_campos(mensagem(valores, varredura=varredura,
                                                      **{**self.PEQUENA, "la1": la1, "lo1": lo1}))
            self.assertEqual(campo.valores, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], hex(varredura))
            self.assertEqual(campo.grade, grib_simples.Grade(3, 2, -60.0, 0.0, 1.0, -1.0), hex(varredura))

    def test_negativos_bitmap_e_constante(self):
        campo, = grib_simples.ler_campos(mensagem([-3.4, None, 0.0, 12.7, None, -0.1], bits=9, **self.PEQUENA))
        self.assertEqual([None if v is None else round(v, 1) for v in campo.valores],
                         [12.7, None, -0.1, -3.4, None, 0.0])
        campo, = grib_simples.ler_campos(mensagem([7.5] * 6, bits=0, **self.PEQUENA))
        self.assertEqual(campo.valores, [7.5] * 6)

    def test_recusa_o_que_nao_for_esperado(self):
        boa = mensagem([1, 2, 3, 4, 5, 6], **self.PEQUENA)
        ruins = {
            "vazio": b"",
            "html": b"<html>erro</html>",
            "edicao 1": mensagem([1] * 6, edicao=1, **self.PEQUENA),
            "truncado": boa[:-10],
            "lixo no fim": boa + b"abc",
            "sem 7777": boa[:-4] + b"0000",
            "pacote complexo": mensagem([1] * 6, pacote_tpl=3, **self.PEQUENA),
            "grade gaussiana": mensagem([1] * 6, grade_tpl=40, **self.PEQUENA),
            "vento relativo à grade": mensagem([1] * 6, flags=0x38, **self.PEQUENA),
            "por colunas": mensagem([1] * 6, varredura=0x60, **self.PEQUENA),
            "bitmap anterior": mensagem([1] * 6, indicador_bitmap=254, **self.PEQUENA),
            "produto probabilístico": mensagem([1] * 6, modelo=9, **self.PEQUENA),
        }
        for nome, dados in ruins.items():
            with self.subTest(nome), self.assertRaises(grib_simples.GribInvalido):
                grib_simples.ler_campos(dados)

    def test_corrupcao_aleatoria_nunca_vaza_outra_excecao(self):
        boa = mensagem([1, 2, None, 4, 5, 6], **self.PEQUENA)
        for posicao in range(len(boa)):
            for novo in (0x00, 0xFF):
                ruim = boa[:posicao] + bytes([novo]) + boa[posicao + 1:]
                try:
                    grib_simples.ler_campos(ruim)
                except grib_simples.GribInvalido:
                    pass

    @unittest.skipUnless(os.environ.get("CAMADAS_GRIB_AMOSTRA"), "sem amostra real")
    def test_amostra_real_do_nomads(self):
        quadro = vento.montar_quadro(Path(os.environ["CAMADAS_GRIB_AMOSTRA"]).read_bytes(), RODADA, 9)
        self.assertEqual(len(quadro["u10"]), 6561)
        self.assertTrue(all(0 <= n <= 100 for n in quadro["nuvens"]))


# --- vento ----------------------------------------------------------------------

class TesteVento(_Base):
    def test_quadro_usa_nebulosidade_instantanea_e_decimos(self):
        quadro = vento.montar_quadro(grib_do_vento(9), RODADA, 9)
        self.assertEqual((quadro["validade"], quadro["rodada"]), ("2026-11-30T21:00:00Z", "2026-11-30T12:00:00Z"))
        self.assertEqual((quadro["u10"][0], quadro["v10"][0], quadro["nuvens"][0]), (32, -45, 80))
        self.assertEqual((quadro["nx"], quadro["ny"], quadro["lon0"], quadro["lat0"], quadro["dlat"]),
                         (81, 81, -74.0, 6.0, -0.5))

    def test_quadro_recusa_rodada_prazo_grade_faixa_e_falta(self):
        so_media = b"".join([
            mensagem([1.0] * 6561, numero=2), mensagem([1.0] * 6561, numero=3),
            mensagem([5.0] * 6561, categoria=6, numero=1, superficie=10, nivel=0, modelo=8)])
        ruins = {
            "outra rodada": grib_do_vento(9, RODADA - timedelta(hours=6)),
            "outro prazo": grib_do_vento(12),
            "outra grade": grib_do_vento(9, la1=-33.5),
            "vento impossível": grib_do_vento(9, u=400.0),
            "nuvem acima de 100": grib_do_vento(9, nuvens=140.0),
            "só a média das nuvens": so_media,
        }
        for nome, dados in ruins.items():
            with self.subTest(nome), self.assertRaises(grib_simples.GribInvalido):
                vento.montar_quadro(dados, RODADA, 9)

    def test_baixa_a_rodada_uma_vez_so(self):
        nomads = Nomads()
        bloco = vento.atualizar(self.pasta, AGORA, abrir=nomads)
        self.assertEqual((bloco["estado"], bloco["motivo"], bloco["rodada"]), ("ok", None, "2026-11-30T12:00:00Z"))
        self.assertNotIn("_falha", bloco)
        # -3 h a +24 h de 3 em 3 h: 10 quadros, 10 pedidos, o mais distante primeiro.
        self.assertEqual(len(bloco["quadros"]), 10)
        self.assertEqual([fh for _, fh in nomads.pedidos], list(range(33, 5, -3)))
        self.assertEqual(bloco["quadros"][0], {"horario": "2026-11-30T18:00:00Z", "arquivo": "20261130T1800Z.json"})
        self.assertEqual(set(nomads.cabecalhos), {"weather-collector/1.0 (python-urllib)"})
        gravar_json_atomico(self.pasta / "parcial" / "vento.json", bloco)
        novo = vento.atualizar(self.pasta, AGORA, abrir=nomads)
        self.assertEqual((len(nomads.pedidos), novo["estado"], novo["rodada"]), (10, "ok", bloco["rodada"]))

    def test_rodada_so_atrasa_depois_de_onze_horas(self):
        bloco = {"rodada": "2026-11-30T12:00:00Z", "atualizado_em": None, "quadros": []}
        limite = RODADA + timedelta(hours=11)
        self.assertEqual(vento._bloco(bloco, limite, None)["estado"], "ok")
        depois = vento._bloco(bloco, limite + timedelta(minutes=1), None)
        self.assertEqual((depois["estado"], depois["motivo"]), ("atrasado", "a rodada tem mais de 11 h"))

    def test_falha_no_meio_nao_grava_nada_e_mantem_a_anterior(self):
        antiga = RODADA - timedelta(hours=6)
        nomads = Nomads(publicadas={antiga})
        bloco = vento.atualizar(self.pasta, AGORA - timedelta(hours=6), abrir=nomads)
        gravar_json_atomico(self.pasta / "parcial" / "vento.json", bloco)
        antes = {p.name: p.read_bytes() for p in (self.pasta / "vento").iterdir()}
        nomads.publicadas.add(RODADA)
        nomads.falhar_no = len(nomads.pedidos) + 4
        depois = vento.atualizar(self.pasta, AGORA, abrir=nomads)
        self.assertEqual({p.name: p.read_bytes() for p in (self.pasta / "vento").iterdir()}, antes)
        self.assertEqual((depois["rodada"], depois["estado"], depois["_falha"]),
                         ("2026-11-30T06:00:00Z", "atrasado", True))
        self.assertIn("11 h", depois["motivo"])

    def test_rodada_nao_publicada_usa_a_anterior_so_na_primeira_vez(self):
        antiga = RODADA - timedelta(hours=6)
        nomads = Nomads(publicadas={antiga})
        bloco = vento.atualizar(self.pasta, AGORA, abrir=nomads)
        self.assertEqual(bloco["rodada"], "2026-11-30T06:00:00Z")
        self.assertEqual(sum(1 for r, _ in nomads.pedidos if r == RODADA), 1)  # um 404 custa um pedido
        gravar_json_atomico(self.pasta / "parcial" / "vento.json", bloco)
        nomads.pedidos.clear()
        vento.atualizar(self.pasta, AGORA, abrir=nomads)
        self.assertEqual(nomads.pedidos, [(RODADA, 33)])  # só pergunta pela nova

    def test_sem_rede_e_sem_historico_fica_indisponivel(self):
        def fora(*_a, **_k):
            raise urllib.error.URLError("sem rede")
        bloco = vento.atualizar(self.pasta, AGORA, abrir=fora)
        self.assertEqual((bloco["estado"], bloco["quadros"], bloco["rodada"]), ("indisponivel", [], None))
        self.assertIn("sem rede", bloco["motivo"])
        self.assertFalse((self.pasta / "vento").exists())

    def test_resposta_grande_demais_ou_html_e_recusada(self):
        for corpo in (b"x" * (vento.MAX_BYTES + 1), b"<html>manutencao</html>"):
            bloco = vento.atualizar(self.pasta, AGORA, abrir=lambda *a, **k: Resposta(corpo))
            self.assertEqual(bloco["estado"], "indisponivel")
            self.assertFalse((self.pasta / "vento").exists())

    def test_parada_interrompe_entre_pedidos(self):
        parada = threading.Event()
        parada.set()
        vento.PAUSA_ENTRE_PEDIDOS_SEG = 30.0
        nomads = Nomads()
        inicio = time.monotonic()
        vento.atualizar(self.pasta, AGORA, abrir=nomads, parada=parada)
        self.assertEqual(len(nomads.pedidos), 1)
        self.assertLess(time.monotonic() - inicio, 5.0)


# --- integrador -------------------------------------------------------------------

class Relogio:
    def __init__(self):
        self.s = 1000.0

    def mono(self):
        return self.s

    def agora(self):
        return AGORA + timedelta(seconds=self.s - 1000.0)


class TesteIntegrador(_Base):
    def setUp(self):
        super().setUp()
        self.tempo = Relogio()
        self.chamadas = {n: 0 for n in camadas.NOMES}
        self.funcoes = {n: self.feliz(n) for n in camadas.NOMES}

    def feliz(self, nome):
        def atualizar(pasta, agora):
            self.chamadas[nome] += 1
            bloco = {"estado": "ok", "motivo": None, "fonte": "f", "credito": "c", "link": "https://x",
                     "atualizado_em": agora.isoformat(timespec="seconds")}
            if nome == "avisos":
                return {**bloco, "total": 0}
            horario = agora.astimezone(UTC).replace(second=0, microsecond=0)
            arquivo = horario.strftime("%Y%m%dT%H%MZ.") + camadas.EXTENSAO[nome]
            self.arquivo(nome, arquivo)
            if nome == "vento":
                bloco["rodada"] = horario.strftime("%Y-%m-%dT%H:%M:%SZ")
            return {**bloco, "quadros": [{"horario": horario.strftime("%Y-%m-%dT%H:%M:%SZ"), "arquivo": arquivo}]}
        return atualizar

    def vigia(self, **extra):
        return camadas.VigiaCamadas(self.dados, relogio=self.tempo.agora, mono=self.tempo.mono,
                                    funcoes=self.funcoes, **extra)

    @staticmethod
    def juntar(vigia, exceto=()):
        for nome, c in vigia.camadas.items():
            if c.thread is not None and nome not in exceto:
                c.thread.join(5)

    def rodada_completa(self, vigia, avanco=0.0):
        self.tempo.s += avanco
        vigia.passo()
        self.juntar(vigia)
        vigia.passo()

    def indice(self):
        return ler_json(self.pasta / "indice.json")["camadas"]

    def test_camada_travada_nao_segura_as_outras(self):
        solta = threading.Event()
        self.addCleanup(solta.set)
        original = self.feliz("satelite")

        def travada(pasta, agora):
            solta.wait(20)
            return original(pasta, agora)
        self.funcoes["satelite"] = travada
        vigia = self.vigia()
        inicio = time.monotonic()
        vigia.passo()
        self.juntar(vigia, exceto=("satelite",))
        vigia.passo()
        self.assertLess(time.monotonic() - inicio, 3.0)
        self.assertEqual([self.indice()[n]["estado"] for n in camadas.NOMES], ["indisponivel", "ok", "ok", "ok"])
        self.tempo.s += camadas.LIMITE_SEG["satelite"] + 1
        vigia.passo()
        self.assertIn("não respondeu", self.indice()["satelite"]["motivo"])
        for _ in range(3):  # passa do intervalo várias vezes: as outras rodam, a travada não duplica
            self.tempo.s += camadas.INTERVALO_SEG["radar"] + 1
            vigia.passo()
            self.juntar(vigia, exceto=("satelite",))
            vigia.passo()
        self.assertEqual((self.chamadas["radar"], self.chamadas["satelite"]), (4, 0))
        self.assertEqual(sum(t.name == "camada-satelite" for t in threading.enumerate()), 1)
        solta.set()
        self.juntar(vigia)
        vigia.passo()
        self.assertEqual(self.chamadas["satelite"], 1)
        self.assertEqual(len(vigia.camadas["satelite"].bloco["quadros"]), 1)

    def test_recuo_dobra_ate_uma_hora_e_zera_no_sucesso(self):
        quebrar = [True]
        original = self.feliz("radar")

        def radar(pasta, agora):
            if quebrar[0]:
                self.chamadas["radar"] += 1
                raise RuntimeError("defeito")
            return original(pasta, agora)
        self.funcoes["radar"] = radar
        vigia = self.vigia()
        esperas = []
        for _ in range(5):
            self.rodada_completa(vigia)
            esperas.append(vigia.camadas["radar"].proxima - self.tempo.s)
            self.tempo.s = vigia.camadas["radar"].proxima
        self.assertEqual(esperas, [600, 1200, 2400, 3600, 3600])
        self.assertEqual(self.indice()["radar"]["estado"], "indisponivel")
        self.assertIn("RuntimeError", self.indice()["radar"]["motivo"])
        quebrar[0] = False
        self.rodada_completa(vigia)
        self.assertEqual(vigia.camadas["radar"].proxima - self.tempo.s, 600)
        self.assertEqual(self.indice()["radar"]["estado"], "ok")

    def test_avisos_a_cada_vinte_minutos_e_recuo_proprio(self):
        vigia = self.vigia()
        self.rodada_completa(vigia)
        avisos = vigia.camadas["avisos"]
        self.assertEqual(avisos.proxima - self.tempo.s, 1200)
        self.assertEqual({vigia.camadas[n].proxima - self.tempo.s for n in ("satelite", "radar", "vento")}, {600})
        self.rodada_completa(vigia, avanco=1199)
        self.assertEqual((self.chamadas["avisos"], self.chamadas["radar"]), (1, 2))
        self.rodada_completa(vigia, avanco=1)
        self.assertEqual(self.chamadas["avisos"], 2)

        def defeito(*_):
            raise RuntimeError("defeito")
        self.funcoes["avisos"] = defeito
        esperas = []
        for _ in range(4):
            self.tempo.s = avisos.proxima
            self.rodada_completa(vigia)
            esperas.append(avisos.proxima - self.tempo.s)
        self.assertEqual(esperas, [1200, 2400, 3600, 3600])
        self.funcoes["avisos"] = self.feliz("avisos")
        self.tempo.s = avisos.proxima
        self.rodada_completa(vigia)
        self.assertEqual((avisos.proxima - self.tempo.s, avisos.falhas), (1200, 0))

    def test_total_dos_avisos_e_nulo_sem_consulta(self):
        sem = camadas.validar_bloco("avisos", {"estado": "indisponivel", "motivo": "m", "atualizado_em": None,
                                               "total": 0}, self.pasta)
        com = camadas.validar_bloco("avisos", {"estado": "ok", "atualizado_em": "2026-11-30T18:00:00-03:00",
                                               "total": 0}, self.pasta)
        self.assertEqual((sem["total"], com["total"]), (None, 0))

    def test_erro_mantem_o_que_havia(self):
        vigia = self.vigia()
        self.rodada_completa(vigia)
        quadros = self.indice()["satelite"]["quadros"]

        def defeito(*_):
            raise KeyError("x")
        self.funcoes["satelite"] = defeito
        self.rodada_completa(vigia, avanco=601)
        self.assertEqual((self.indice()["satelite"]["estado"], self.indice()["satelite"]["quadros"]),
                         ("atrasado", quadros))

    def test_modulo_ausente_vira_indisponivel_sem_recuo(self):
        original = dict(camadas.MODULOS)
        self.addCleanup(camadas.MODULOS.update, original)
        camadas.MODULOS.update({n: f"camadas_que_nao_existe_{n}" for n in camadas.NOMES})
        vigia = camadas.VigiaCamadas(self.dados, relogio=self.tempo.agora, mono=self.tempo.mono)
        for _ in range(3):
            self.rodada_completa(vigia, avanco=601)
        self.assertEqual({self.indice()[n]["motivo"] for n in camadas.NOMES},
                         {"módulo da camada ainda não instalado"})
        self.assertEqual({c.falhas for c in vigia.camadas.values()}, {0})

    def test_bloco_invalido_e_recusado(self):
        ruins = [None, [], {"estado": "bom"}, {"estado": "ok", "quadros": {}},
                 {"estado": "ok", "quadros": [{"horario": "2026-12-01T00:00:00Z", "arquivo": "../../x.jpg"}]},
                 {"estado": "ok", "quadros": [{"horario": "ontem", "arquivo": "20261201T0000Z.jpg"}]},
                 {"estado": "ok", "quadros": [], "bbox_3857": [float("nan")]}]
        for ruim in ruins:
            with self.subTest(repr(ruim)), self.assertRaises((ValueError, TypeError)):
                camadas.validar_bloco("satelite", ruim, self.pasta)
        self.funcoes["satelite"] = lambda *_: ruins[4]
        vigia = self.vigia()
        self.rodada_completa(vigia)
        self.assertEqual(self.indice()["satelite"]["estado"], "indisponivel")
        self.assertFalse((self.pasta / "parcial" / "satelite.json").exists())

    def test_campo_ausente_sai_como_null(self):
        limpo = camadas.validar_bloco("avisos", {"estado": "indisponivel", "motivo": "m", "_falha": True}, self.pasta)
        self.assertEqual(limpo, {"estado": "indisponivel", "motivo": "m", "fonte": None, "credito": None,
                                 "link": None, "atualizado_em": None, "total": None})

    def test_quadro_pela_metade_sai_do_indice(self):
        self.arquivo("radar", "20261130T2100Z.png")
        self.arquivo("radar", "20261130T2050Z.png", b"")
        bloco = {"estado": "ok", "motivo": None, "cobertura": "cobertura.png", "quadros": [
            {"horario": f"2026-11-30T{h}:00Z", "arquivo": f"20261130T{h.replace(':', '')}Z.png"}
            for h in ("21:00", "20:50", "20:40")]}
        limpo = camadas.validar_bloco("radar", bloco, self.pasta)
        self.assertEqual([q["arquivo"] for q in limpo["quadros"]], ["20261130T2100Z.png"])
        self.assertIsNone(limpo["cobertura"])  # sem o arquivo, não anuncia cobertura

    def test_estados_envelhecem_mesmo_sem_resposta(self):
        vigia = self.vigia()
        self.rodada_completa(vigia)

        def idade(nome, minutos):
            return camadas.publicar_bloco(nome, vigia.camadas[nome].bloco,
                                          AGORA + timedelta(minutes=minutos))["estado"]
        for nome, limite in (("satelite", 60), ("radar", 30), ("vento", 660), ("avisos", 45)):
            self.assertEqual((idade(nome, limite), idade(nome, limite + 1)), ("ok", "atrasado"), nome)

    def test_limpeza_espera_vinte_minutos_e_so_mexe_nos_quadros(self):
        vigia = self.vigia()
        self.rodada_completa(vigia)
        velho = self.pasta / "satelite" / vigia.camadas["satelite"].bloco["quadros"][0]["arquivo"]
        alheios = [self.arquivo("satelite", "anotacao.txt"), self.arquivo("radar", "cobertura.png")]
        self.rodada_completa(vigia, avanco=601)  # o quadro velho sai do índice aqui
        self.assertTrue(velho.exists())
        self.tempo.s += camadas.CARENCIA_SEG - 5
        vigia.limpar()
        self.assertTrue(velho.exists())
        self.tempo.s += 10
        vigia.limpar()
        self.assertFalse(velho.exists())
        self.assertTrue(all(p.exists() for p in alheios))

    def test_regravacao_reinicia_a_carencia_e_tmp_antigo_sai(self):
        vigia = self.vigia()
        solto = self.arquivo("vento", "20200101T0000Z.json")
        tmp = self.arquivo("parcial", "x.json.1.2.3.tmp")
        os.utime(tmp, (time.time() - 3600,) * 2)
        vigia.limpar()
        self.assertFalse(tmp.exists())
        self.tempo.s += camadas.CARENCIA_SEG + 1
        os.utime(solto, (time.time() - 1, time.time() - 1))
        vigia.limpar()
        self.assertTrue(solto.exists())

    # --- limpeza com passada em andamento (disco que crescia sem limite) -----------------

    def _satelite_lento(self, mantidos=3):
        """Satélite que grava um quadro por passada e só devolve quando `liberar` for acionado."""
        liberar = threading.Event()
        self.addCleanup(liberar.set)
        todos: list[dict] = []
        contador = [0]

        def lento(pasta, agora):
            liberar.wait(10)
            contador[0] += 1
            horario = datetime(2026, 12, 1, 12, 0, tzinfo=UTC) + timedelta(minutes=10 * contador[0])
            arquivo = horario.strftime("%Y%m%dT%H%MZ.jpg")
            self.arquivo("satelite", arquivo)
            todos.append({"horario": horario.strftime("%Y-%m-%dT%H:%M:%SZ"), "arquivo": arquivo})
            return {"estado": "ok", "motivo": None, "fonte": "f", "credito": "c", "link": "https://x",
                    "atualizado_em": agora.isoformat(timespec="seconds"), "bbox_3857": [1, 2, 3, 4],
                    "quadros": todos[-mantidos:]}
        self.funcoes["satelite"] = lento
        return liberar

    def _ciclo(self, vigia, liberar, duracao_s):
        """Uma passada por ciclo de 10 min: dura `duracao_s` (passo() a cada 5 s) e devolve."""
        liberar.clear()
        vigia.passo()
        for _ in range(int(duracao_s // 5)):
            self.tempo.s += 5
            vigia.passo()
        liberar.set()
        vigia.camadas["satelite"].thread.join(5)
        vigia.passo()
        self.tempo.s += camadas.INTERVALO_SEG["satelite"] - 5 * int(duracao_s // 5)

    def _jpgs(self):
        return sorted(p.name for p in (self.pasta / "satelite").glob("*.jpg"))

    def test_uma_passada_por_ciclo_nao_trava_a_contagem_dos_vinte_minutos(self):
        # Antes: a cada passada a contagem de todo quadro fora do índice voltava a zero e,
        # com passadas de 10 em 10 min, nenhum quadro velho era apagado.
        for duracao in (3, 40):
            with self.subTest(duracao=duracao):
                self.setUp()
                liberar = self._satelite_lento()
                vigia = self.vigia()
                for _ in range(18):  # 3 h
                    self._ciclo(vigia, liberar, duracao)
                no_indice = {q["arquivo"] for q in vigia.camadas["satelite"].bloco["quadros"]}
                disco = set(self._jpgs())
                self.assertTrue(no_indice <= disco)
                # índice (3) + o que saiu há menos de ~20 min (até 3 passadas): nunca as 18 gravadas
                self.assertLessEqual(len(disco), len(no_indice) + 3, sorted(disco))

    def test_passada_em_andamento_nao_apaga_nada_da_camada_mas_a_contagem_segue(self):
        liberar = self._satelite_lento()
        vigia = self.vigia()
        antigo = self.arquivo("satelite", "20261201T0000Z.jpg")
        vigia.limpar()  # começa a contar
        liberar.clear()
        vigia.passo()  # dispara a passada e a mantém em andamento
        self.assertTrue(vigia.camadas["satelite"].rodando())
        self.tempo.s += camadas.CARENCIA_SEG + 60
        vigia.limpar()
        self.assertTrue(antigo.exists(), "passada em andamento: nada é apagado")
        liberar.set()
        vigia.camadas["satelite"].thread.join(5)
        vigia.passo()  # recolhe; a passada terminou e já passaram os 20 min contados desde o início
        vigia.limpar()
        self.assertFalse(antigo.exists(), "a contagem não pode ter sido zerada pela passada")

    def test_passada_estourada_protege_o_recem_gravado_e_o_indice(self):
        liberar = self._satelite_lento()
        vigia = self.vigia(limites={"satelite": 30.0})
        vigia.passo()
        vigia.limpar()  # contagem inicia
        recem = self.arquivo("satelite", "20261201T0100Z.jpg")  # escrito agora pela passada presa
        velho = self.arquivo("satelite", "20261201T0000Z.jpg")
        os.utime(velho, (time.time() - 7200,) * 2)
        self.tempo.s += 31
        vigia.passo()  # estoura
        self.assertTrue(vigia.camadas["satelite"].estourou and vigia.camadas["satelite"].rodando())
        self.tempo.s += camadas.CARENCIA_SEG + 60
        vigia.limpar()
        self.assertTrue(recem.exists(), "gravado há menos de 20 min por passada ainda viva")
        self.assertFalse(velho.exists(), "velho e sem dono: não pode ficar para sempre por causa de uma passada presa")
        liberar.set()
        vigia.camadas["satelite"].thread.join(5)
        vigia.passo()
        self.assertTrue((self.pasta / "satelite" / vigia.camadas["satelite"].bloco["quadros"][-1]["arquivo"]).exists())

    def test_reinicio_conta_a_partir_da_retomada_e_nunca_apaga_o_do_indice(self):
        liberar = self._satelite_lento()
        liberar.set()
        primeiro = self.vigia()
        for _ in range(3):
            self._ciclo(primeiro, liberar, 3)
        indexados = {q["arquivo"] for q in primeiro.camadas["satelite"].bloco["quadros"]}
        orfaos = [self.arquivo("satelite", f"20261130T22{m}0Z.jpg") for m in (1, 2, 3)]
        # reinício: processo novo, mesmo disco; o parcial devolve o índice anterior
        liberar2 = self._satelite_lento()
        segundo = self.vigia()
        liberar2.clear()
        segundo.passo()  # retomada: carrega o parcial e já começa a contar
        self.assertTrue(all(p.exists() for p in orfaos))
        self.tempo.s += camadas.CARENCIA_SEG - 5
        segundo.limpar()
        self.assertTrue(all(p.exists() for p in orfaos), "20 min ainda não passaram desde a retomada")
        liberar2.set()
        segundo.camadas["satelite"].thread.join(5)
        segundo.passo()
        self.tempo.s += 10
        segundo.limpar()
        self.assertFalse(any(p.exists() for p in orfaos))
        for arquivo in indexados | {q["arquivo"] for q in segundo.camadas["satelite"].bloco["quadros"]}:
            self.assertTrue((self.pasta / "satelite" / arquivo).exists(), arquivo)

    def test_arquivo_regravado_durante_passada_reinicia_a_contagem(self):
        liberar = self._satelite_lento()
        vigia = self.vigia()
        solto = self.arquivo("satelite", "20261201T0000Z.jpg")
        vigia.limpar()
        liberar.clear()
        vigia.passo()
        self.tempo.s += camadas.CARENCIA_SEG - 10
        solto.write_bytes(b"outra gravacao")
        os.utime(solto, (time.time() + 5, time.time() + 5))
        vigia.limpar()
        liberar.set()
        vigia.camadas["satelite"].thread.join(5)
        vigia.passo()
        self.tempo.s += 20  # passou da carência do primeiro registro, mas não da regravação
        vigia.limpar()
        self.assertTrue(solto.exists())
        self.tempo.s += camadas.CARENCIA_SEG
        vigia.limpar()
        self.assertFalse(solto.exists())

    def test_reinicio_recupera_parcial_e_ignora_corrompido(self):
        self.rodada_completa(self.vigia())
        quadros = self.indice()["radar"]["quadros"]
        (self.pasta / "parcial" / "satelite.json").write_text("{quebrado", encoding="utf-8")
        (self.pasta / "indice.json").write_text("lixo", encoding="utf-8")
        outro = self.vigia()
        outro.carregar()
        outro.gravar_indice()
        self.assertEqual(self.indice()["radar"]["quadros"], quadros)
        self.assertEqual(self.indice()["satelite"]["estado"], "indisponivel")

    def test_teto_de_disco_corta_observados_antigos(self):
        original = camadas.TETO_DISCO
        self.addCleanup(setattr, camadas, "TETO_DISCO", original)
        camadas.TETO_DISCO = 250
        vigia = self.vigia()
        quadros = []
        for i in range(4):
            nome = f"20261130T20{i}0Z.jpg"
            self.arquivo("satelite", nome, b"x" * 100)
            quadros.append({"horario": f"2026-11-30T20:{i}0:00Z", "arquivo": nome})
        vigia.camadas["satelite"].bloco = {"estado": "ok", "motivo": None, "quadros": quadros}
        vigia.gravar_indice()
        self.assertEqual([q["arquivo"] for q in self.indice()["satelite"]["quadros"]],
                         ["20261130T2020Z.jpg", "20261130T2030Z.jpg"])

    def test_parada_limpa_com_camada_presa(self):
        solta = threading.Event()
        self.addCleanup(solta.set)
        self.funcoes["avisos"] = lambda *_: solta.wait(20)
        vigia = camadas.VigiaCamadas(self.dados, funcoes=self.funcoes)
        vigia.iniciar()
        time.sleep(0.3)
        inicio = time.monotonic()
        vigia.encerrar()
        self.assertLess(time.monotonic() - inicio, 2.0)
        self.assertFalse(vigia._thread.is_alive())

    def test_uma_volta_respeita_o_limite_de_tempo(self):
        solta = threading.Event()
        self.addCleanup(solta.set)
        self.funcoes["avisos"] = lambda *_: solta.wait(20)
        vigia = camadas.VigiaCamadas(self.dados, funcoes=self.funcoes, limites={"avisos": 0.5})
        inicio = time.monotonic()
        vigia.uma_volta()
        self.assertLess(time.monotonic() - inicio, 5.0)
        self.assertEqual(self.indice()["avisos"]["estado"], "indisponivel")
        self.assertEqual(self.indice()["radar"]["estado"], "ok")

    def test_somente_cache_nao_chama_nada(self):
        vigia = self.vigia(somente_cache=True)
        vigia.iniciar()
        vigia.uma_volta()
        self.assertEqual(sum(self.chamadas.values()), 0)
        self.assertFalse(self.pasta.exists())

    def test_ponta_a_ponta_com_vento_de_verdade_passa_no_validador(self):
        nomads = Nomads()
        self.funcoes["vento"] = lambda pasta, agora: vento.atualizar(pasta, agora, abrir=nomads)
        vigia = self.vigia()
        self.rodada_completa(vigia)
        resumo = validar_camadas(self.dados)
        self.assertEqual((resumo["vento"], resumo["quadros_vento"]), ("ok", 10))
        (self.pasta / "vento" / "20261201T0000Z.json").unlink()
        with self.assertRaises(AssertionError):
            validar_camadas(self.dados)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    unittest.main(verbosity=1)
