"""Testes da integração da previsão (v3.5 / v3.6): MET, CPTEC, hoje e arquivos, sem rede.

Uso: python coletor/testar_previsao_coleta.py [-v]
Só grava em pastas temporárias novas; não lê nem escreve `dados/`.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import coletor  # noqa: E402
import municipios  # noqa: E402
import previsao_calculo as pc  # noqa: E402
import previsao_coleta as pco  # noqa: E402
import prov_cptec  # noqa: E402
import prov_met_norway as met  # noqa: E402
from validar import validar_previsao, validar_previsoes  # noqa: E402

BR = timezone(timedelta(hours=-3))
AGORA = datetime(2026, 12, 1, 12, 0, tzinfo=BR)
CAPITAIS = [{"uf": "DF", "nome": "Brasília", "lat": -15.78, "lon": -47.93},
            {"uf": "AC", "nome": "Rio Branco", "lat": -9.97, "lon": -67.81}]
CIDADE = "3100104"
NORONHA = "2605459"
ATALAIA = "1300201"
RA_DF = "RA-IX"


def _sem_rede(*_a: Any, **_k: Any) -> Any:
    raise AssertionError("tentativa de rede real")


urllib.request.urlopen = _sem_rede


def serie_met(
    inicio: datetime,
    horas: int = 60,
    *,
    temp_base: float = 20.0,
    chuva_primeira_h: float = 0.0,
    chuva_padrao: float = 0.0,
) -> dict[str, Any]:
    itens = []
    for i in range(horas):
        quando = (inicio + timedelta(hours=i)).astimezone(timezone.utc)
        chuva = chuva_primeira_h if i == 1 else chuva_padrao
        temp = temp_base if i == 1 else temp_base + (i % 6)
        itens.append({"time": quando.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": {
            "instant": {"details": {"air_temperature": temp, "relative_humidity": 60.0,
                                    "wind_speed": 2.0, "wind_from_direction": 90.0, "cloud_area_fraction": 40.0}},
            "next_1_hours": {"summary": {"symbol_code": "rain" if chuva >= 1.0 else "cloudy"},
                             "details": {"precipitation_amount": chuva}}}})
    return {"type": "Feature", "properties": {"meta": {"updated_at": "2026-12-01T14:00:00Z"}, "timeseries": itens}}


class Rede:
    """Troca os pontos de rede da MET e do CPTEC e anota cada chamada."""

    def __init__(self) -> None:
        self.met: list[tuple[str, bool]] = []  # (url, mandou If-Modified-Since)
        self.cptec: list[str] = []
        self.met_falha: Exception | None = None
        self.met_304 = False
        self.validade_seg = 1800
        self.agora = AGORA
        self.temp_base = 20.0
        self.chuva_primeira_h = 0.0
        self.chuva_padrao = 0.0
        self.semana = [{"data": "2026-12-02", "condicao": "c", "condicao_desc": "Chuva", "min": 21, "max": 26},
                       {"data": "2026-12-03", "condicao": "pn", "min": "x", "max": 30}]

    def _met(self, url: str, **kw: Any) -> tuple[int, Any, dict[str, str]]:
        tem_ims = "If-Modified-Since" in (kw.get("headers_extra") or {})
        self.met.append((url, tem_ims))
        if self.met_falha:
            raise self.met_falha
        expira = (self.agora + timedelta(seconds=self.validade_seg)).astimezone(timezone.utc)
        cab = {"expires": format_datetime(expira, usegmt=True), "last-modified": "Tue, 01 Dec 2026 14:00:00 GMT"}
        if self.met_304 and tem_ims:
            return 304, None, cab
        inicio_hora = self.agora.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        corpo = serie_met(
            inicio_hora - timedelta(hours=1),
            temp_base=self.temp_base,
            chuva_primeira_h=self.chuva_primeira_h,
            chuva_padrao=self.chuva_padrao,
        )
        return 200, corpo, cab

    def _cptec(self, url: str, **_kw: Any) -> Any:
        self.cptec.append(url)
        return {"clima": self.semana}

    def __enter__(self) -> "Rede":
        self.originais = (met.buscar_http_completo, prov_cptec.buscar_json_http,
                          prov_cptec._carregar_ids_capitais, met.INTERVALO_MIN_REQ_SEG)
        met.buscar_http_completo = self._met
        prov_cptec.buscar_json_http = self._cptec
        prov_cptec._carregar_ids_capitais = lambda capitais, *_a, **_k: {uf: i for i, uf in enumerate(capitais)}
        met.INTERVALO_MIN_REQ_SEG = 0.0
        return self

    def __exit__(self, *_a: Any) -> None:
        (met.buscar_http_completo, prov_cptec.buscar_json_http,
         prov_cptec._carregar_ids_capitais, met.INTERVALO_MIN_REQ_SEG) = self.originais


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.dados = Path(tempfile.mkdtemp(prefix="prev_col_"))
        self.addCleanup(shutil.rmtree, self.dados, True)
        cache = self.dados / "cache"
        cache.mkdir()
        (self.dados / "pedidos" / "previsao").mkdir(parents=True)
        (self.dados / "geo").mkdir()
        # Índices de municípios e RAs já prontos: nada de IBGE nem Geoportal.
        for uf, itens in (
            ("MG", [{"id": CIDADE, "nome": "Abadia dos Dourados", "mesorregiao": "X", "lat": -18.5, "lon": -47.4}]),
            ("AM", [{"id": ATALAIA, "nome": "Atalaia do Norte", "mesorregiao": "X", "lat": -5.2, "lon": -71.9}]),
            ("PE", [{"id": NORONHA, "nome": "Fernando de Noronha", "mesorregiao": "X", "lat": -3.85, "lon": -32.42}]),
        ):
            (cache / f"indice_mun_v3_{uf}.json").write_text(json.dumps(itens), encoding="utf-8")
            (self.dados / "geo" / f"{uf}.geojson").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
        gdf_ra = {
            "type": "FeatureCollection",
            "features": [{
                "type": "Feature",
                "properties": {"ra_codigo": RA_DF, "ra_cira": 9, "ra_nome": "Ceilândia"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[-48.15, -15.85], [-48.05, -15.85], [-48.05, -15.75],
                                     [-48.15, -15.75], [-48.15, -15.85]]],
                },
            }],
        }
        (cache / "gdf_ras_df.geojson").write_text(json.dumps(gdf_ra), encoding="utf-8")
        self.rede = Rede().__enter__()
        self.addCleanup(self.rede.__exit__)
        self.log = io.StringIO()
        redirecionar = contextlib.redirect_stderr(self.log)
        redirecionar.__enter__()
        self.addCleanup(redirecionar.__exit__, None, None, None)

    def base_met(self, agora: datetime = AGORA) -> None:
        """O que a coleta-base faz: pontos das capitais com `guardar_serie`."""
        self.rede.agora = agora
        pontos = [{"chave": f"cap:{c['uf']}", "uf": c["uf"], "lat": c["lat"], "lon": c["lon"], "guardar_serie": True}
                  for c in CAPITAIS]
        resultado, status = met.coletar_met_norway(pontos, self.dados / "cache", agora)
        self.assertEqual((len(resultado), status["ok"]), (2, True))

    def capitais(self, agora: datetime = AGORA) -> dict[str, Any]:
        pco.gerar_capitais(self.dados, CAPITAIS, agora)
        return json.loads((self.dados / "previsao" / "capitais.json").read_text(encoding="utf-8"))

    def pedir(self, id_cidade: str) -> Path:
        marcador = self.dados / "pedidos" / "previsao" / f"{id_cidade}.pedido"
        marcador.touch()
        return marcador

    def atender(self, agora: datetime = AGORA) -> list[str]:
        self.rede.agora = agora
        return pco.processar_pedidos_previsao(self.dados, relogio=lambda: agora)

    def cidade(self, id_cidade: str = CIDADE) -> dict[str, Any]:
        return json.loads((self.dados / "previsao" / "municipios" / f"{id_cidade}.json").read_text(encoding="utf-8"))


class Capitais(Base):
    def test_sem_requisicao_met_extra_e_formato(self):
        self.base_met()
        self.assertEqual(len(self.rede.met), 2)  # as mesmas da coleta-base
        pacote = self.capitais()
        self.assertEqual(len(self.rede.met), 2)
        self.assertEqual(sorted(u[-2:] for u in self.rede.cptec), ["/6", "/6"])
        self.assertEqual(set(pacote), {"gerado_em", "itens"})
        df, ac = pacote["itens"]
        self.assertEqual((df["uf"], df["nome"], ac["previsao"]["fuso"]), ("DF", "Brasília", "America/Rio_Branco"))
        validar_previsao(df["previsao"], "DF")
        self.assertFalse(df["previsao"]["desatualizado"])
        self.assertEqual(df["previsao"]["valido_ate"], "2026-12-01T12:30:00-03:00")
        self.assertEqual(ac["previsao"]["valido_ate"], "2026-12-01T10:30:00-05:00")
        self.assertEqual(df["previsao"]["dias"][1]["cptec"], {"condicao": "Chuva", "min": 21, "max": 26})
        self.assertIsNone(df["previsao"]["dias"][0]["cptec"])
        self.assertIn("CPTEC DF: item descartado", self.log.getvalue())
        self.assertEqual(validar_previsoes(self.dados), {"capitais": 2, "cidades": 0})
        self.assertEqual(list((self.dados / "previsao").glob("*.tmp")), [])

    def test_cptec_em_cache_por_seis_horas(self):
        self.base_met()
        self.capitais()
        self.capitais(AGORA + timedelta(hours=5))
        self.assertEqual(len(self.rede.cptec), 2)
        self.capitais(AGORA + timedelta(hours=7))
        self.assertEqual(len(self.rede.cptec), 4)

    def test_sem_serie_nao_grava_e_cptec_fora_nao_derruba(self):
        prov_cptec.buscar_json_http = lambda *_a, **_k: (_ for _ in ()).throw(OSError("cptec fora"))
        pco.gerar_capitais(self.dados, CAPITAIS, AGORA)
        self.assertFalse((self.dados / "previsao" / "capitais.json").exists())
        self.base_met()
        pacote = self.capitais()
        self.assertTrue(all(i["previsao"]["dias"][1]["cptec"] is None for i in pacote["itens"]))
        self.assertIn("cptec fora", self.log.getvalue())

    def test_cache_resumido_sem_serie_pede_uma_vez_sem_if_modified_since(self):
        pontos = [{"chave": "cap:DF", "uf": "DF", "lat": -15.78, "lon": -47.93}]
        met.coletar_met_norway(pontos, self.dados / "cache", AGORA)  # coletor antigo: só o resumo
        pontos[0]["guardar_serie"] = True
        met.coletar_met_norway(pontos, self.dados / "cache", AGORA)
        met.coletar_met_norway(pontos, self.dados / "cache", AGORA)
        self.assertEqual([ims for _, ims in self.rede.met], [False, False])
        self.assertIsNotNone(met.ler_serie_met(self.dados / "cache", -15.78, -47.93))

    def test_304_renova_a_validade(self):
        self.base_met()
        self.rede.met_304 = True
        depois = AGORA + timedelta(hours=1)
        self.base_met(depois)
        self.assertEqual([ims for _, ims in self.rede.met[-2:]], [True, True])
        previsao = self.capitais(depois)["itens"][0]["previsao"]
        self.assertEqual((previsao["valido_ate"], previsao["desatualizado"]), ("2026-12-01T13:30:00-03:00", False))
        self.assertEqual(previsao["atualizado_em"], "2026-12-01T14:00:00Z")

    def test_falha_marca_desatualizado_e_mantem_os_valores(self):
        self.base_met()
        bom = self.capitais()["itens"][0]["previsao"]
        self.rede.met_falha = urllib.error.URLError("fora do ar")
        depois = AGORA + timedelta(hours=2)
        met.coletar_met_norway([{"chave": "cap:DF", "uf": "DF", "lat": -15.78, "lon": -47.93, "guardar_serie": True}],
                               self.dados / "cache", depois)
        velha = self.capitais(depois)["itens"][0]["previsao"]
        self.assertTrue(velha["desatualizado"])
        self.assertEqual(velha["valido_ate"], bom["valido_ate"])
        muito_depois = AGORA + timedelta(days=9)  # a série inteira já passou
        restou = self.capitais(muito_depois)["itens"][0]["previsao"]
        self.assertIsNone(restou, "só dias passados: nunca aparecer como hoje")
        self.assertIn("nenhum dia", self.log.getvalue())


class Cidades(Base):
    def test_pedido_grava_arquivo_e_apaga_marcador(self):
        marcador = self.pedir(CIDADE)
        self.assertEqual(self.atender(), [CIDADE])
        self.assertFalse(marcador.exists())
        previsao = self.cidade()
        validar_previsao(previsao, CIDADE)
        self.assertEqual((previsao["fuso"], previsao["desatualizado"]), ("America/Sao_Paulo", False))
        self.assertEqual(len(self.rede.met), 1)
        self.assertIn("lat=-18.5000&lon=-47.4000", self.rede.met[0][0])
        self.pedir(CIDADE)
        self.atender(AGORA + timedelta(minutes=10))  # dentro do Expires: sem rede
        self.assertEqual(len(self.rede.met), 1)
        self.rede.met_304 = True
        self.pedir(CIDADE)
        self.atender(AGORA + timedelta(minutes=40))
        self.assertEqual(self.rede.met[-1][1], True)
        self.assertEqual(self.cidade()["valido_ate"], "2026-12-01T13:10:00-03:00")
        self.assertEqual(self.rede.cptec, [])

    def test_fuso_do_municipio(self):
        self.pedir("1300201")
        self.atender()
        self.assertEqual(self.cidade("1300201")["fuso"], "America/Eirunepe")
        self.assertTrue(self.cidade("1300201")["horas"][0]["hora"].endswith("-05:00"))

    def test_falha_apaga_marcador_registra_e_marca_o_arquivo(self):
        self.rede.met_falha = urllib.error.URLError("fora do ar")
        marcador = self.pedir(CIDADE)
        self.assertEqual(self.atender(), [])
        self.assertFalse(marcador.exists())
        self.assertFalse((self.dados / "previsao" / "municipios" / f"{CIDADE}.json").exists())
        self.assertIn("fora do ar", self.log.getvalue())
        self.rede.met_falha = None
        self.pedir(CIDADE)
        self.atender()
        bom = self.cidade()
        self.rede.met_falha = urllib.error.URLError("caiu de novo")
        self.pedir(CIDADE)
        self.assertEqual(self.atender(AGORA + timedelta(hours=1)), [])
        depois = self.cidade()
        self.assertTrue(depois["desatualizado"])
        self.assertEqual(depois["valido_ate"], bom["valido_ate"])
        self.pedir(CIDADE)
        self.atender(AGORA + timedelta(days=9))  # nem a série antiga serve e só há dias passados
        self.assertFalse((self.dados / "previsao" / "municipios" / f"{CIDADE}.json").exists())

    def test_marcadores_ruins_sao_descartados_sem_rede(self):
        ruins = [self.pedir(n) for n in ("9999999", "abc", "RA-XXXX9", "0000000")]
        self.assertEqual(self.atender(), [])
        self.assertFalse(any(r.exists() for r in ruins))
        self.assertEqual(self.rede.met, [])

    def test_marcadores_antigos_sao_atendidos_na_partida_e_o_encerramento_os_guarda(self):
        marcador = self.pedir(CIDADE)
        parada = threading.Event()
        parada.set()
        pco.processar_pedidos_previsao(self.dados, parada=parada, relogio=lambda: AGORA)
        self.assertTrue(marcador.exists())
        vigia = pco.VigiaPrevisao(self.dados, relogio=lambda: AGORA)
        vigia.uma_volta()
        self.assertFalse(marcador.exists())
        validar_previsao(self.cidade(), CIDADE)

    def test_somente_cache_nao_usa_rede(self):
        met.buscar_http_completo = _sem_rede
        marcador = self.pedir(CIDADE)
        pco.processar_pedidos_previsao(self.dados, somente_cache=True, relogio=lambda: AGORA)
        pco.gerar_capitais(self.dados, CAPITAIS, AGORA, somente_cache=True)
        self.assertFalse(marcador.exists())
        self.assertEqual(self.rede.cptec, [])


class Isolamento(Base):
    def test_erro_na_previsao_nao_para_a_thread_nem_a_base(self):
        original = pco.montar_de_serie
        pco.montar_de_serie = lambda *_a: (_ for _ in ()).throw(RuntimeError("defeito"))
        self.addCleanup(setattr, pco, "montar_de_serie", original)
        self.base_met()
        vigia = pco.VigiaPrevisao(self.dados, intervalo_seg=0.05, relogio=lambda: AGORA)
        vigia.definir_capitais(CAPITAIS)
        vigia.solicitar_capitais()
        self.pedir(CIDADE)
        vigia.iniciar()
        self.addCleanup(vigia.encerrar)
        for _ in range(100):
            if not list((self.dados / "pedidos" / "previsao").glob("*.pedido")):
                break
            threading.Event().wait(0.05)
        self.assertTrue(vigia._thread.is_alive())
        self.assertIn("defeito", self.log.getvalue())
        pco.montar_de_serie = original
        self.pedir(CIDADE)
        vigia.solicitar_capitais()
        for _ in range(100):
            if (self.dados / "previsao" / "capitais.json").exists() and (
                    self.dados / "previsao" / "municipios" / f"{CIDADE}.json").exists():
                break
            threading.Event().wait(0.05)
        validar_previsao(self.cidade(), CIDADE)

    def test_serie_que_nao_grava_nao_derruba_a_coleta_base(self):
        (self.dados / "cache" / "previsao_met").write_text("isto é um arquivo, não uma pasta")
        self.base_met()  # exige os 2 pontos com sucesso
        self.assertIn("não gravada", self.log.getvalue())

    def test_pedidos_de_uf_e_de_previsao_nao_se_misturam(self):
        (self.dados / "pedidos" / "previsao" / "XX.pedido").touch()
        chamadas = []
        original = municipios.coletar_estado_sob_demanda
        municipios.coletar_estado_sob_demanda = lambda uf, *_a, **_k: chamadas.append(uf) or {"uf": uf}
        self.addCleanup(setattr, municipios, "coletar_estado_sob_demanda", original)
        marcador = self.pedir(CIDADE)
        self.assertEqual(municipios.processar_pedidos_pendentes(self.dados), [])
        self.assertTrue(marcador.exists())
        (self.dados / "pedidos" / "MG.pedido").touch()
        self.atender()
        self.assertTrue((self.dados / "pedidos" / "MG.pedido").exists())

    def test_coleta_base_define_capitais_e_avisa_a_previsao(self):
        previsao = pco.VigiaPrevisao(self.dados)
        estado = coletor.EstadoColetaBase(self.dados, previsao=previsao)
        original = coletor.carregar_base_ibge
        coletor.carregar_base_ibge = lambda *_a, **_k: ({
            "estados": {"DF": {"capital": "Brasília", "lat": -15.78, "lon": -47.93}},
            "mesorregioes_por_uf": {"DF": [{"id": 5301, "lat": -15.8, "lon": -47.8}]}}, {}, {})
        self.addCleanup(setattr, coletor, "carregar_base_ibge", original)
        estado.inicializar_geografia(AGORA)
        self.assertEqual(previsao._capitais, [{"uf": "DF", "nome": "Brasília", "lat": -15.78, "lon": -47.93}])
        self.assertEqual([p.get("guardar_serie", False) for p in estado.pontos_base], [True, False])


class HojeV36(Base):
    def guardado(self, chave: str) -> dict[str, Any]:
        return json.loads((self.dados / "previsao" / "hoje" / f"{chave}.json").read_text(encoding="utf-8"))

    def test_acumulo_ao_longo_do_dia_304_e_cache_sem_requisicao_extra(self):
        # 06:00 em Brasília: mínima fria (11,5 °C) e chuva de 2,0 mm só às 06:00.
        cedo = datetime(2026, 12, 1, 6, 0, tzinfo=BR)
        self.rede.validade_seg = 9000  # 2h30 de validade para provar leitura do cache às 08:15
        self.rede.temp_base = 11.5
        self.rede.chuva_primeira_h = 2.0
        self.rede.chuva_padrao = 0.0

        self.base_met(cedo)
        self.assertEqual(len(self.rede.met), 2)
        pac_cedo = self.capitais(cedo)
        self.assertEqual(len(self.rede.met), 2)  # zero requisição MET extra nas capitais
        self.assertEqual(len(self.rede.cptec), 2)

        self.pedir(CIDADE)
        self.pedir(RA_DF)
        self.assertEqual(sorted(self.atender(cedo)), [CIDADE, RA_DF])
        self.assertEqual(len(self.rede.met), 4)  # 2 da base + 1 cidade + 1 RA
        self.assertEqual(len(self.rede.cptec), 2)

        for chave, prev in (
            ("DF", pac_cedo["itens"][0]["previsao"]),
            (CIDADE, self.cidade(CIDADE)),
            (RA_DF, self.cidade(RA_DF)),
        ):
            hoje = prev["hoje"]
            self.assertEqual((hoje["data"], hoje["cobertura_h"], hoje["completo"]), ("2026-12-01", 18, False))
            self.assertIsNone(hoje["trovoada"])
            self.assertEqual((hoje["min"], hoje["chuva_mm"], hoje["chuva_restante_mm"]), (11.5, 2.0, 2.0))
            self.assertEqual([p["estado"] for p in hoje["periodos"]], ["passado", "atual", "futuro", "futuro"])
            g = self.guardado(chave)
            self.assertEqual((g["data"], g["fuso"], len(g["horas"])), ("2026-12-01", "America/Sao_Paulo", 18))

        # 08:15: dentro do Expires (resposta vinda 100% do cache, ZERO chamadas externas!).
        meio_manha = datetime(2026, 12, 1, 8, 15, tzinfo=BR)
        self.base_met(meio_manha)
        pac_cache = self.capitais(meio_manha)
        self.pedir(CIDADE)
        self.pedir(RA_DF)
        self.assertEqual(sorted(self.atender(meio_manha)), [CIDADE, RA_DF])
        self.assertEqual(len(self.rede.met), 4)  # nenhuma requisição MET a mais!
        self.assertEqual(len(self.rede.cptec), 2)  # nenhuma requisição CPTEC a mais!
        for prev in (pac_cache["itens"][0]["previsao"], self.cidade(CIDADE), self.cidade(RA_DF)):
            hoje = prev["hoje"]
            # As horas 06h e 07h já saíram de `previsao.horas`, mas ficaram guardadas em `hoje/`!
            self.assertEqual(prev["horas"][0]["hora"], "2026-12-01T08:00:00-03:00")
            self.assertEqual((hoje["cobertura_h"], hoje["min"]), (18, 11.5))
            self.assertEqual((hoje["chuva_mm"], hoje["chuva_restante_mm"]), (2.0, 0.0))

        # 15:00: após Expires, MET devolve 304 Not Modified (1 condicional por ponto, sem corpo novo).
        tarde = datetime(2026, 12, 1, 15, 0, tzinfo=BR)
        self.rede.met_304 = True
        self.base_met(tarde)
        pac_304 = self.capitais(tarde)
        self.pedir(CIDADE)
        self.pedir(RA_DF)
        self.assertEqual(sorted(self.atender(tarde)), [CIDADE, RA_DF])
        self.assertEqual(len(self.rede.met), 8)
        self.assertEqual([ims for _, ims in self.rede.met[-4:]], [True, True, True, True])
        for prev in (pac_304["itens"][0]["previsao"], self.cidade(CIDADE), self.cidade(RA_DF)):
            hoje = prev["hoje"]
            self.assertFalse(prev["desatualizado"])
            self.assertEqual((hoje["cobertura_h"], hoje["min"]), (18, 11.5))
            self.assertEqual([p["estado"] for p in hoje["periodos"]], ["passado", "passado", "atual", "futuro"])

        # 19:00: nova resposta 200 da MET atualiza 19h..23h (calor de 32 °C e 0,5 mm/h) sem perder 06h..18h.
        noite = datetime(2026, 12, 1, 19, 0, tzinfo=BR)
        self.rede.met_304 = False
        self.rede.temp_base = 30.0
        self.rede.chuva_primeira_h = 0.5
        self.rede.chuva_padrao = 0.5
        self.base_met(noite)
        pac_noite = self.capitais(noite)
        self.pedir(CIDADE)
        self.pedir(RA_DF)
        self.assertEqual(sorted(self.atender(noite)), [CIDADE, RA_DF])
        self.assertEqual(len(self.rede.met), 12)  # só as 4 normais (2 da base + 1 cidade + 1 RA)
        for prev in (pac_noite["itens"][0]["previsao"], self.cidade(CIDADE), self.cidade(RA_DF)):
            hoje = prev["hoje"]
            self.assertEqual((hoje["cobertura_h"], hoje["min"], hoje["max"]), (18, 11.5, 35.0))
            self.assertEqual((hoje["chuva_mm"], hoje["chuva_restante_mm"]), (4.5, 2.5))
            self.assertEqual([p["estado"] for p in hoje["periodos"]], ["passado", "passado", "passado", "atual"])

        self.assertEqual(validar_previsoes(self.dados), {"capitais": 2, "cidades": 2})

    def test_met_falhando_com_previsao_antiga_em_disco_v36_e_v35(self):
        cedo = datetime(2026, 12, 1, 7, 0, tzinfo=BR)
        self.rede.temp_base = 13.0
        self.base_met(cedo)
        self.capitais(cedo)
        self.pedir(CIDADE)
        self.atender(cedo)

        # Falha da MET no mesmo dia com série em cache ainda cobrindo a tarde: marca desatualizado e mantém manhã.
        self.rede.met_falha = urllib.error.URLError("timeout MET")
        tarde = datetime(2026, 12, 1, 16, 0, tzinfo=BR)
        met.coletar_met_norway(
            [{"chave": f"cap:{c['uf']}", "uf": c["uf"], "lat": c["lat"], "lon": c["lon"], "guardar_serie": True}
             for c in CAPITAIS],
            self.dados / "cache", tarde,
        )
        pac_tarde = self.capitais(tarde)
        self.pedir(CIDADE)
        self.assertEqual(self.atender(tarde), [])
        for prev in (pac_tarde["itens"][0]["previsao"], self.cidade(CIDADE)):
            self.assertTrue(prev["desatualizado"])
            self.assertEqual(prev["hoje"]["min"], 13.0)
            self.assertEqual(prev["hoje"]["periodos"][2]["estado"], "atual")
        validar_previsoes(self.dados)

        # 9 dias depois: nem a série antiga tem dias; limpa `hoje/` antigo e preserva previsão em disco desatualizada.
        muito_depois = cedo + timedelta(days=9)
        guardada = copy.deepcopy(self.cidade(CIDADE))
        arq_cap = self.dados / "previsao" / "capitais.json"
        cap_guardado = arq_cap.read_text(encoding="utf-8")
        for item in self.capitais(muito_depois)["itens"]:
            self.assertIsNone(item["previsao"])
        arq_cap.write_text(cap_guardado, encoding="utf-8")  # volta ao arquivo antigo para o trecho v3.5 abaixo
        self.pedir(CIDADE)
        self.atender(muito_depois)
        self.assertEqual(list((self.dados / "previsao" / "hoje").glob("*.json")), [])
        self.assertFalse((self.dados / "previsao" / "municipios" / f"{CIDADE}.json").exists())
        (self.dados / "previsao" / "municipios" / f"{CIDADE}.json").write_text(
            json.dumps({**guardada, "desatualizado": True}), encoding="utf-8")
        validar_previsoes(self.dados)

        # Arquivo legado v3.5 em disco (sem chave `hoje`) + cache vazio + MET fora: continua válido sem `hoje`.
        shutil.rmtree(self.dados / "cache" / "previsao_met", ignore_errors=True)
        cid_v35 = copy.deepcopy(self.cidade(CIDADE))
        cid_v35.pop("hoje", None)
        cid_v35["desatualizado"] = False
        (self.dados / "previsao" / "municipios" / f"{CIDADE}.json").write_text(
            json.dumps(cid_v35), encoding="utf-8"
        )
        cap_pac = json.loads((self.dados / "previsao" / "capitais.json").read_text(encoding="utf-8"))
        for item in cap_pac["itens"]:
            item["previsao"].pop("hoje", None)
            item["previsao"]["desatualizado"] = False
        (self.dados / "previsao" / "capitais.json").write_text(json.dumps(cap_pac), encoding="utf-8")

        self.capitais(tarde)
        self.pedir(CIDADE)
        self.atender(tarde)
        cid_pos = self.cidade(CIDADE)
        self.assertNotIn("hoje", cid_pos)
        self.assertTrue(cid_pos["desatualizado"])
        self.assertEqual(validar_previsoes(self.dados), {"capitais": 2, "cidades": 1})

    def test_arquivo_guardado_corrompido_ignorado_com_registro(self):
        pasta_hoje = self.dados / "previsao" / "hoje"
        pasta_hoje.mkdir(parents=True, exist_ok=True)
        self.base_met(AGORA)

        for conteudo in ("{json truncado", "[1, 2, 3]", '{"data": 123}',
                         '{"data": "2026-12-01", "fuso": "America/Rio_Branco", "horas": []}'):
            self.log.seek(0)
            self.log.truncate(0)
            (pasta_hoje / "DF.json").write_text(conteudo, encoding="utf-8")
            (pasta_hoje / f"{CIDADE}.json").write_text(conteudo, encoding="utf-8")
            pac = self.capitais(AGORA)
            self.pedir(CIDADE)
            self.atender(AGORA)
            self.assertIn("hoje/", self.log.getvalue())
            self.assertIsNotNone(pac["itens"][0]["previsao"]["hoje"])
            self.assertIsNotNone(self.cidade(CIDADE)["hoje"])
            validar_previsoes(self.dados)

        # Lista `horas` com itens inválidos misturados a uma hora boa das 07:00: descarta só os ruins.
        hora_boa = {
            "hora": "2026-12-01T07:00:00-03:00", "temperatura": 10.5, "chuva_mm": 0.0,
            "vento_kmh": 7.2, "direcao_graus": 90, "nuvens_pct": 40, "condicao": "cloudy",
        }
        misturado = {
            "data": "2026-12-01", "fuso": "America/Sao_Paulo",
            "horas": ["lixo", {"hora": "ruim"}, {**hora_boa, "hora": "2026-12-01T08:00:00-03:00", "temperatura": True}, hora_boa],
        }
        (pasta_hoje / f"{CIDADE}.json").write_text(json.dumps(misturado), encoding="utf-8")
        with self.assertLogs(pc.log, "WARNING") as cap_logs:
            self.pedir(CIDADE)
            self.atender(AGORA)
        self.assertEqual(len(cap_logs.records), 3)
        self.assertEqual(self.cidade(CIDADE)["hoje"]["min"], 10.5)
        self.assertEqual(self.cidade(CIDADE)["hoje"]["cobertura_h"], 13)  # 07h + 12h..23h
        validar_previsoes(self.dados)

    def test_falha_em_hoje_vira_null_e_nao_derruba_previsao(self):
        self.base_met(AGORA)
        # 1) Erro na função de montagem de hoje
        orig = pc.montar_hoje
        pc.montar_hoje = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("defeito em hoje"))
        try:
            pac = self.capitais(AGORA)
            self.pedir(CIDADE)
            self.assertEqual(self.atender(AGORA), [CIDADE])
        finally:
            pc.montar_hoje = orig
        self.assertIsNone(pac["itens"][0]["previsao"]["hoje"])
        self.assertIsNone(self.cidade(CIDADE)["hoje"])
        self.assertIn("defeito em hoje", self.log.getvalue())
        validar_previsoes(self.dados)

        # 2) Pasta `previsao/hoje` bloqueada por um arquivo regular em disco
        pasta_hoje = self.dados / "previsao" / "hoje"
        shutil.rmtree(pasta_hoje, ignore_errors=True)
        pasta_hoje.write_text("bloqueio", encoding="utf-8")
        try:
            pac2 = self.capitais(AGORA)
            self.pedir(CIDADE)
            self.assertEqual(self.atender(AGORA), [CIDADE])
            self.assertIsNone(pac2["itens"][0]["previsao"]["hoje"])
            self.assertIsNone(self.cidade(CIDADE)["hoje"])
        finally:
            pasta_hoje.unlink(missing_ok=True)
        validar_previsoes(self.dados)

    def test_virada_do_dia_e_limpeza_por_fuso_incluindo_acre_e_noronha(self):
        caps_4 = [
            {"uf": "DF", "nome": "Brasília", "lat": -15.78, "lon": -47.93},
            {"uf": "AM", "nome": "Manaus", "lat": -3.12, "lon": -60.02},
            {"uf": "AC", "nome": "Rio Branco", "lat": -9.97, "lon": -67.81},
        ]
        pasta_hoje = self.dados / "previsao" / "hoje"
        pasta_hoje.mkdir(parents=True, exist_ok=True)
        # Arquivo velho de véspera deve sumir logo na partida da VigiaPrevisao, sem tocar nos de hoje.
        (pasta_hoje / "SP.json").write_text(
            json.dumps({"data": "2026-11-30", "fuso": "America/Sao_Paulo", "horas": []}), encoding="utf-8"
        )

        # 18:00Z de 01/12 = 16h Noronha (-2), 15h DF (-3), 14h AM (-4), 13h AC/Atalaia (-5): todos em 01/12.
        t0 = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
        self.rede.agora = t0
        self.rede.temp_base = 12.0
        met.coletar_met_norway(
            [{"chave": f"cap:{c['uf']}", "uf": c["uf"], "lat": c["lat"], "lon": c["lon"], "guardar_serie": True}
             for c in caps_4],
            self.dados / "cache", t0,
        )
        relogio_atual = [t0]
        vigia = pco.VigiaPrevisao(self.dados, relogio=lambda: relogio_atual[0])
        vigia.definir_capitais(caps_4)
        vigia.solicitar_capitais()
        for cid in (NORONHA, RA_DF, ATALAIA):
            self.pedir(cid)
        vigia.uma_volta()

        self.assertFalse((pasta_hoje / "SP.json").exists())  # velho removido na partida
        self.assertEqual(
            sorted(p.stem for p in pasta_hoje.glob("*.json")),
            sorted(["DF", "AM", "AC", NORONHA, RA_DF, ATALAIA]),
        )
        self.assertEqual(self.cidade(NORONHA)["fuso"], "America/Noronha")
        self.assertEqual(self.guardado(NORONHA)["data"], "2026-12-01")

        # 02:30Z de 02/12: Noronha (-2) já virou para 02/12 (00:30); DF (-3), AM (-4) e AC (-5) ainda são 01/12!
        t_nor = datetime(2026, 12, 2, 2, 30, tzinfo=timezone.utc)
        relogio_atual[0] = t_nor
        self.rede.agora = t_nor
        self.rede.temp_base = 26.0
        vigia.uma_volta()
        self.assertFalse((pasta_hoje / f"{NORONHA}.json").exists())  # 01/12 de Noronha limpo!
        for ainda_hoje in ("DF", "AM", "AC", RA_DF, ATALAIA):
            self.assertTrue((pasta_hoje / f"{ainda_hoje}.json").exists(), ainda_hoje)

        # Coleta Noronha em 02/12 às 00:30 locais: grava 02/12 e NÃO mistura com os 12 °C de 01/12!
        self.pedir(NORONHA)
        vigia.uma_volta()
        self.assertEqual(self.cidade(NORONHA)["hoje"]["data"], "2026-12-02")
        self.assertEqual(self.cidade(NORONHA)["hoje"]["min"], 26.0)
        self.assertEqual(self.guardado(NORONHA)["data"], "2026-12-02")

        # 03:30Z de 02/12: DF/RA-IX (-3) viraram para 02/12; Noronha já está em 02/12 (mantido!) e AM/AC/Atalaia seguem em 01/12!
        t_br = datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc)
        relogio_atual[0] = t_br
        self.rede.agora = t_br
        vigia.uma_volta()
        self.assertFalse((pasta_hoje / "DF.json").exists())
        self.assertFalse((pasta_hoje / f"{RA_DF}.json").exists())
        for mantido in (NORONHA, "AM", "AC", ATALAIA):
            self.assertTrue((pasta_hoje / f"{mantido}.json").exists(), mantido)

        # Regenerando capitais às 03:30Z: DF começa 02/12 (min 26 °C), enquanto AC (22:30 de 01/12) preserva os 12 °C de 01/12!
        met.coletar_met_norway(
            [{"chave": f"cap:{c['uf']}", "uf": c["uf"], "lat": c["lat"], "lon": c["lon"], "guardar_serie": True}
             for c in caps_4],
            self.dados / "cache", t_br,
        )
        vigia.solicitar_capitais()
        vigia.uma_volta()
        itens_cap = {i["uf"]: i["previsao"]["hoje"] for i in json.loads(
            (self.dados / "previsao" / "capitais.json").read_text(encoding="utf-8")
        )["itens"]}
        self.assertEqual((itens_cap["DF"]["data"], itens_cap["DF"]["min"]), ("2026-12-02", 26.0))
        self.assertEqual((itens_cap["AC"]["data"], itens_cap["AC"]["min"]), ("2026-12-01", 12.0))

        # 04:30Z de 02/12: AM (-4) vira para 02/12; AC e Atalaia (-5, 23:30 de 01/12) continuam preservados!
        t_am = datetime(2026, 12, 2, 4, 30, tzinfo=timezone.utc)
        relogio_atual[0] = t_am
        vigia.uma_volta()
        self.assertFalse((pasta_hoje / "AM.json").exists())
        self.assertTrue((pasta_hoje / "AC.json").exists())
        self.assertTrue((pasta_hoje / f"{ATALAIA}.json").exists())

        # 05:30Z de 02/12: AC e Atalaia (-5, 00:30 de 02/12) finalmente viram e limpam 01/12!
        t_ac = datetime(2026, 12, 2, 5, 30, tzinfo=timezone.utc)
        relogio_atual[0] = t_ac
        vigia.uma_volta()
        self.assertFalse((pasta_hoje / "AC.json").exists())
        self.assertFalse((pasta_hoje / f"{ATALAIA}.json").exists())
        self.assertTrue((pasta_hoje / "DF.json").exists())
        self.assertTrue((pasta_hoje / f"{NORONHA}.json").exists())
        validar_previsoes(self.dados)

    def test_duas_threads_gravando_capitais_e_pedidos_de_cidade(self):
        horarios = [datetime(2026, 12, 1, h, 0, tzinfo=BR) for h in (6, 10, 14, 18)]
        self.rede.validade_seg = 600
        erros: list[Exception] = []

        for h in horarios:
            self.base_met(h)
            barreira = threading.Barrier(2)

            def _rodar_capitais(instante: datetime = h) -> None:
                try:
                    barreira.wait(timeout=5)
                    for _ in range(3):
                        pco.gerar_capitais(self.dados, CAPITAIS, instante)
                except Exception as exc:
                    erros.append(exc)

            def _rodar_cidades(instante: datetime = h) -> None:
                try:
                    barreira.wait(timeout=5)
                    for _ in range(3):
                        for cid in (CIDADE, NORONHA, ATALAIA, RA_DF):
                            self.pedir(cid)
                        pco.processar_pedidos_previsao(self.dados, relogio=lambda: instante)
                except Exception as exc:
                    erros.append(exc)

            t1 = threading.Thread(target=_rodar_capitais)
            t2 = threading.Thread(target=_rodar_cidades)
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)
            self.assertEqual(erros, [])

        self.assertEqual(list((self.dados / "previsao").rglob("*.tmp")), [])
        self.assertEqual(validar_previsoes(self.dados), {"capitais": 2, "cidades": 4})
        self.assertEqual(self.cidade(CIDADE)["hoje"]["cobertura_h"], 18)  # 06h..23h intactas

    def test_validador_aceita_com_e_sem_hoje_e_rejeita_invalido(self):
        self.base_met(AGORA)
        pac = self.capitais(AGORA)
        com_hoje = pac["itens"][0]["previsao"]
        validar_previsao(com_hoje, "com_hoje")

        sem_hoje = copy.deepcopy(com_hoje)
        del sem_hoje["hoje"]
        validar_previsao(sem_hoje, "sem_hoje")

        hoje_nulo = {**sem_hoje, "hoje": None}
        validar_previsao(hoje_nulo, "hoje_nulo")

        for mutacao in (
            lambda p: p["hoje"].update(completo=True),  # cobertura_h != 24
            lambda p: p["hoje"]["periodos"].pop(),  # menos de 4 períodos
            lambda p: p["hoje"]["periodos"][0].update(min=10.0),  # cobertura_h=0 com valor != None
            lambda p: p["hoje"].update(min=float("nan")),  # NaN proibido
        ):
            invalido = copy.deepcopy(com_hoje)
            mutacao(invalido)
            with self.assertRaises(AssertionError):
                validar_previsao(invalido, "invalido")


class SeteDiasContandoHoje(Base):
    """Previsão mantida de um dia para o outro: nunca mostra o que já passou como se fosse hoje."""

    def sem_serie(self) -> None:
        shutil.rmtree(self.dados / "cache" / "previsao_met", ignore_errors=True)

    def test_capital_mantida_de_ontem_perde_os_dias_passados(self):
        self.base_met()
        antes = self.capitais()["itens"][0]["previsao"]
        datas_antes = [d["data"] for d in antes["dias"]]
        self.assertEqual(datas_antes[0], "2026-12-01")
        self.sem_serie()  # a MET não renovou: cai no ramo "previsão anterior mantida"
        depois_da_meia_noite = datetime(2026, 12, 2, 0, 30, tzinfo=BR)
        item = self.capitais(depois_da_meia_noite)["itens"][0]["previsao"]
        datas = [d["data"] for d in item["dias"]]
        self.assertEqual(datas, datas_antes[1:])
        self.assertEqual(datas[0], "2026-12-02")
        self.assertTrue(item["desatualizado"])
        self.assertTrue(all(h["hora"][:10] in datas for h in item["horas"]))
        self.assertIsNone(item["hoje"])
        self.assertEqual(list(item), list(antes))  # mesmas chaves, na mesma ordem
        validar_previsoes(self.dados)

    def test_capital_mantida_com_hoje_de_hoje_continua_valendo(self):
        self.base_met()
        self.capitais()
        self.sem_serie()
        item = self.capitais(AGORA + timedelta(hours=1))["itens"][0]["previsao"]
        self.assertEqual(item["dias"][0]["data"], "2026-12-01")
        self.assertEqual(item["hoje"]["data"], "2026-12-01")
        self.assertTrue(item["desatualizado"])
        validar_previsoes(self.dados)

    def test_arquivo_de_cidade_vencido_de_ontem_nao_aparece_como_hoje(self):
        self.pedir(CIDADE)
        self.assertEqual(self.atender(), [CIDADE])
        antes = self.cidade()
        self.sem_serie()
        self.rede.met_falha = urllib.error.URLError("fora do ar")
        self.pedir(CIDADE)
        self.atender(datetime(2026, 12, 2, 0, 30, tzinfo=BR))
        depois = self.cidade()
        self.assertEqual([d["data"] for d in depois["dias"]], [d["data"] for d in antes["dias"]][1:])
        self.assertEqual(depois["dias"][0]["data"], "2026-12-02")
        self.assertTrue(depois["desatualizado"])
        self.assertIsNone(depois["hoje"])
        validar_previsoes(self.dados)

    def test_so_dias_passados_remove_o_arquivo_da_cidade(self):
        self.pedir(CIDADE)
        self.atender()
        self.sem_serie()
        self.rede.met_falha = urllib.error.URLError("fora do ar")
        self.pedir(CIDADE)
        self.atender(AGORA + timedelta(days=30))
        self.assertFalse((self.dados / "previsao" / "municipios" / f"{CIDADE}.json").exists())

    def test_podar_passados_direto(self):
        self.base_met()
        previsao = self.capitais()["itens"][0]["previsao"]
        podada = pco.podar_passados(previsao, "DF", datetime(2026, 12, 3, 9, 0, tzinfo=BR))
        self.assertEqual(podada["dias"][0]["data"], "2026-12-03")
        self.assertEqual(len(podada["dias"]), len(previsao["dias"]) - 2)
        self.assertIsNone(podada["hoje"])
        self.assertEqual(previsao["dias"][0]["data"], "2026-12-01", "a entrada não é alterada")
        self.assertIsNone(pco.podar_passados(previsao, "DF", datetime(2027, 1, 1, tzinfo=BR)))

    def test_hoje_guardado_sustenta_dias_0_sem_serie_para_o_resto_do_dia(self):
        self.base_met()
        self.capitais()  # guarda as horas de hoje em previsao/hoje/DF.json
        arq = self.dados / "previsao" / "hoje" / "DF.json"
        guardadas = json.loads(arq.read_text(encoding="utf-8"))["horas"]
        self.assertTrue(guardadas)
        # a série em cache passa a começar só amanhã (nenhuma hora restante de hoje)
        for f in (self.dados / "cache" / "previsao_met").glob("*.json"):
            conteudo = json.loads(f.read_text(encoding="utf-8"))
            conteudo["timeseries"] = [p for p in conteudo["timeseries"] if p["time"] >= "2026-12-02T03:00:00Z"]
            f.write_text(json.dumps(conteudo), encoding="utf-8")
        tarde = datetime(2026, 12, 1, 23, 30, tzinfo=BR)
        item = self.capitais(tarde)["itens"][0]["previsao"]
        self.assertEqual(item["dias"][0]["data"], "2026-12-01")
        self.assertTrue(item["dias"][0]["parcial"])
        self.assertEqual(item["hoje"]["data"], "2026-12-01")
        self.assertEqual(item["dias"][1]["data"], "2026-12-02")
        validar_previsoes(self.dados)

    def test_hoje_repetido_nao_regrava_o_arquivo(self):
        self.base_met()
        self.capitais()
        arq = self.dados / "previsao" / "hoje" / "DF.json"
        marca = arq.stat().st_mtime_ns
        conteudo = arq.read_bytes()
        time.sleep(0.02)
        self.capitais()  # mesma resposta da MET: nada de novo para guardar
        self.assertEqual((arq.stat().st_mtime_ns, arq.read_bytes()), (marca, conteudo))
        self.capitais(AGORA + timedelta(hours=1))  # hora nova só muda o que a mescla acrescenta
        validar_previsoes(self.dados)

if __name__ == "__main__":
    unittest.main()
