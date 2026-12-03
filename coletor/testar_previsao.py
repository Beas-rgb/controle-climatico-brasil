"""Testes de `previsao_calculo.py`, sem rede e sem gravar nada.

Uso: python coletor/testar_previsao.py [-v]
Com `MET_EXEMPLO=caminho.json` (resposta `complete` gravada) confere também os dias reais
contra uma segunda conta, feita aqui de outro jeito.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import previsao_calculo as pc  # noqa: E402

UTC = timezone.utc


def utc(dia: int, hora: int, mes: int = 12) -> datetime:
    return datetime(2026, mes, dia, hora, tzinfo=UTC)


def item(quando, horas=None, *, temp=20.0, vento=1.0, umid=60.0, nuvem=50.0, direcao=90.0,
         chuva=0.0, simbolo="cloudy", tmin=None, tmax=None, extras=None):
    """Um item da timeseries. `horas`: 1, 6 ou None (sem bloco, como o último da MET)."""
    detalhes = {"air_temperature": temp, "wind_speed": vento, "relative_humidity": umid,
                "cloud_area_fraction": nuvem, "wind_from_direction": direcao}
    dados = {"instant": {"details": detalhes}}
    if horas:
        periodo = {"precipitation_amount": chuva}
        if horas == 6:
            periodo.update(air_temperature_min=temp - 2 if tmin is None else tmin,
                           air_temperature_max=temp + 2 if tmax is None else tmax)
        dados[f"next_{horas}_hours"] = {"summary": {"symbol_code": simbolo}, "details": periodo}
    dados.update(extras or {})
    return {"time": quando.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": dados}


def horaria(inicio, n, **kw):
    return [item(inicio + timedelta(hours=i), 1, **kw) for i in range(n)]


def de_seis(inicio, n, **kw):
    return [item(inicio + timedelta(hours=6 * i), 6, **kw) for i in range(n)]


def montar(serie, fuso="SP", agora=None, cptec=None):
    agora = agora or datetime.fromisoformat(serie[0]["time"])
    return pc.montar_previsao(serie, fuso, agora, "2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z", cptec)


def por_data(previsao):
    return {d["data"]: d for d in previsao["dias"]}


class Fusos(unittest.TestCase):
    def test_de_menos_2_a_menos_5(self):
        serie = horaria(utc(1, 12), 48)
        for fuso, horas in (("America/Noronha", -2), ("SP", -3), ("AM", -4), ("AC", -5)):
            with self.subTest(fuso=fuso):
                p = montar(serie, fuso)
                primeira = p["horas"][0]["hora"]
                self.assertEqual(primeira, f"2026-12-01T{12 + horas:02d}:00:00-0{-horas}:00")
                self.assertTrue(all(h["hora"][:10] in por_data(p) for h in p["horas"]))

    def test_mesmo_instante_cai_em_dias_diferentes(self):
        serie = horaria(utc(2, 4), 24)  # 04:00Z
        self.assertEqual(montar(serie, "AC")["dias"][0]["data"], "2026-12-01")
        self.assertEqual(montar(serie, "SP")["dias"][0]["data"], "2026-12-02")

    def test_todas_as_ufs(self):
        self.assertEqual(len(pc.FUSO_POR_UF), 27)
        for uf, nome in pc.FUSO_POR_UF.items():
            self.assertEqual(pc.resolver_fuso(uf.lower())[0], nome)
        esperado = {"AC": -5, "AM": -4, "MT": -4, "MS": -4, "RO": -4, "RR": -4}
        for uf, nome in pc.FUSO_POR_UF.items():
            self.assertEqual(pc.FUSOS[nome], esperado.get(uf, -3), uf)

    def test_tabela_confere_com_a_base_iana_quando_existe(self):
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("America/Sao_Paulo")
        except Exception:
            self.skipTest("sem base de fusos nesta máquina")
        for nome, horas in pc.FUSOS.items():
            for mes in (1, 4, 7, 10, 12):
                real = datetime(2027, mes, 15, 12, tzinfo=ZoneInfo(nome)).utcoffset()
                self.assertEqual(real, timedelta(hours=horas), f"{nome} mês {mes}")


class Dias(unittest.TestCase):
    def test_virada_do_dia(self):
        # SP: 02:00Z é 23:00 do dia anterior; 03:00Z já é o dia seguinte.
        serie = [item(utc(2, 2), 1, chuva=1.0)] + horaria(utc(2, 3), 24, chuva=0.5)
        p = montar(serie, agora=utc(2, 2) + timedelta(minutes=30))
        dias = por_data(p)
        self.assertEqual((dias["2026-12-01"]["chuva_mm"], dias["2026-12-01"]["parcial"]), (1.0, True))
        self.assertEqual((dias["2026-12-02"]["chuva_mm"], dias["2026-12-02"]["parcial"]), (12.0, False))
        self.assertFalse(dias["2026-12-02"]["aproximado"])

    def test_hoje_so_o_que_resta(self):
        serie = horaria(utc(1, 3), 24)  # dia 01 inteiro em SP
        serie[2] = item(utc(1, 5), 1, temp=-9.0, chuva=99.0, simbolo="rainandthunder")  # já passou
        p = montar(serie, agora=utc(1, 15) + timedelta(minutes=10))
        hoje = p["dias"][0]
        self.assertTrue(hoje["parcial"])
        self.assertEqual((hoje["min"], hoje["chuva_mm"], hoje["trovoada"]), (20.0, 0.0, False))
        self.assertEqual(p["horas"][0]["hora"], "2026-12-01T12:00:00-03:00")  # a hora em curso
        self.assertEqual(len(p["horas"]), 12)

    def test_no_maximo_sete_dias_a_partir_de_hoje(self):
        serie = horaria(utc(1, 3), 24) + de_seis(utc(2, 3), 40)
        datas = [d["data"] for d in montar(serie)["dias"]]
        self.assertEqual(datas, [f"2026-12-0{i}" for i in range(1, 8)])

    def test_dia_sem_cobertura_fica_de_fora(self):
        base = horaria(utc(1, 3), 24)
        tres = base + de_seis(utc(2, 3), 3)  # 18 h no dia 02
        quatro = base + de_seis(utc(2, 3), 4)
        self.assertEqual([d["data"] for d in montar(tres)["dias"]], ["2026-12-01"])
        self.assertEqual([d["data"] for d in montar(quatro)["dias"]], ["2026-12-01", "2026-12-02"])
        vinte = base + horaria(utc(2, 3), pc.MIN_HORAS_DIA)
        dezenove = base + horaria(utc(2, 3), pc.MIN_HORAS_DIA - 1)
        self.assertEqual(len(montar(vinte)["dias"]), 2)
        self.assertEqual(len(montar(dezenove)["dias"]), 1)

    def test_hoje_entra_com_um_bloco_so(self):
        p = montar([item(utc(1, 15), 1)])
        self.assertEqual((len(p["dias"]), p["dias"][0]["parcial"]), (1, True))

    def test_tudo_no_passado(self):
        with self.assertRaisesRegex(ValueError, "nenhum dia"):
            montar(horaria(utc(1, 0), 5), agora=utc(9, 0))


class Transicao(unittest.TestCase):
    def serie(self):
        """1 h até 12:00Z do dia 02 (cada hora com next_6 sobreposto, como a MET), depois 6 h."""
        sobreposto = {"next_6_hours": {"summary": {"symbol_code": "heavyrainandthunder"},
                                       "details": {"precipitation_amount": 50.0,
                                                   "air_temperature_min": -40.0, "air_temperature_max": 60.0}},
                      "next_12_hours": {"summary": {"symbol_code": "snow"}, "details": {}}}
        horas = [item(utc(1, 3) + timedelta(hours=i), 1, chuva=0.1, extras=sobreposto) for i in range(33)]
        return horas + de_seis(utc(2, 12), 12, chuva=3.0) + [item(utc(5, 12))]

    def test_sem_somar_duas_vezes_nem_deixar_buraco(self):
        blocos = pc._montar_blocos(pc._ler_serie(self.serie(), pc.resolver_fuso("SP")[1]))
        for a, b in zip(blocos, blocos[1:]):
            self.assertEqual(a.fim, b.inicio)
        self.assertEqual(sum(b.horas for b in blocos), 33 + 12 * 6)
        dias = por_data(montar(self.serie()))
        self.assertEqual(dias["2026-12-01"]["chuva_mm"], 2.4)  # 24 x 0,1
        # Dia 02: 9 horas de 0,1 e os blocos das 09h, 15h e 21h (3/3: este último vai para o dia 03).
        self.assertEqual(dias["2026-12-02"]["chuva_mm"], round(9 * 0.1 + 2 * 3.0, 1))
        self.assertEqual((dias["2026-12-01"]["max"], dias["2026-12-01"]["trovoada"]), (20.0, False))
        self.assertEqual((dias["2026-12-01"]["resolucao_h"], dias["2026-12-02"]["resolucao_h"]), (1, 6))
        self.assertEqual((dias["2026-12-02"]["min"], dias["2026-12-02"]["max"]), (18.0, 22.0))
        self.assertEqual(dias["2026-12-03"]["chuva_mm"], 12.0)

    def test_horas_so_onde_ha_passo_de_uma_hora(self):
        p = montar(self.serie())
        self.assertEqual(len(p["horas"]), 33)
        self.assertEqual(p["horas"][-1]["hora"], "2026-12-02T08:00:00-03:00")

    def test_blocos_de_seis_sobrepostos_contam_uma_vez(self):
        # Sem passo de 1 h: o bloco das 03h-09h Z e outro começando dentro dele.
        serie = [item(utc(1, 3), 6, chuva=2.0), item(utc(1, 6), 6, chuva=50.0, simbolo="rainandthunder"),
                 item(utc(1, 9), 6, chuva=3.0)]
        dia = montar(serie)["dias"][0]
        self.assertEqual((dia["chuva_mm"], dia["trovoada"]), (5.0, False))

    def test_seis_horas_nao_engole_horas_seguintes(self):
        serie = [item(utc(1, 3), 6, chuva=9.0)] + horaria(utc(1, 4), 5, chuva=1.0)
        p = montar(serie)
        self.assertEqual((p["dias"][0]["chuva_mm"], len(p["horas"])), (5.0, 5))


class MeiaNoite(unittest.TestCase):
    def caso(self, fuso):
        """Blocos de 6 h nos horários da MET (00, 06, 12, 18Z), com chuva só no das 00Z do dia 03."""
        serie = de_seis(utc(1, 0), 24)
        for i, it in enumerate(serie):
            if it["time"] == "2026-12-03T00:00:00Z":
                serie[i] = item(utc(3, 0), 6, chuva=7.0)
        return por_data(montar(serie, fuso, agora=utc(1, 12)))

    def test_vai_para_o_dia_com_mais_horas(self):
        # 00:00Z do dia 03 começa às: 22h (-2), 21h (-3), 20h (-4), 19h (-5) do dia 02.
        esperado = {"America/Noronha": "2026-12-03",  # 2 h antes, 4 depois
                    "SP": "2026-12-03",  # empate 3/3: dia seguinte
                    "AM": "2026-12-02",  # 4 antes, 2 depois
                    "AC": "2026-12-02"}  # 5 antes, 1 depois
        for fuso, dia in esperado.items():
            with self.subTest(fuso=fuso):
                dias = self.caso(fuso)
                self.assertEqual([d for d, v in dias.items() if v["chuva_mm"] == 7.0], [dia])
                self.assertTrue(dias[dia]["aproximado"])

    def test_sem_cruzar_nao_marca(self):
        serie = [item(utc(2, 3) + timedelta(hours=6 * i), 6) for i in range(4)]  # 00, 06, 12, 18 em SP
        dia = por_data(montar(serie, agora=utc(1, 12)))["2026-12-02"]
        self.assertFalse(dia["aproximado"])


class DiaQueCede(unittest.TestCase):
    def test_quem_cede_tambem_e_aproximado(self):
        # Um único bloco de 6 h cruza a meia-noite entre dois dias que de resto têm passo de 1 h.
        for fuso, h in (("America/Noronha", 2), ("SP", 3), ("AM", 4), ("AC", 5)):
            with self.subTest(fuso=fuso):
                inicio = utc(1, h)  # 00:00 local do dia 01
                serie = horaria(inicio, 22) + [item(inicio + timedelta(hours=22), 6)]
                serie += horaria(inicio + timedelta(hours=28), 20)
                dias = montar(serie, fuso, agora=inicio)["dias"]
                self.assertEqual([(d["data"], d["aproximado"]) for d in dias],
                                 [("2026-12-01", True), ("2026-12-02", True)])

    def test_cede_para_um_dia_que_ja_passou(self):
        # AM: o bloco das 20h (dia 01) às 02h vai para o dia 01; hoje (02) perde 00h-02h.
        serie = [item(utc(2, 0), 6)] + horaria(utc(2, 6), 10)
        antes = montar(serie, "AM", agora=utc(2, 5))  # 01:00 local do dia 02
        self.assertEqual([(d["data"], d["aproximado"]) for d in antes["dias"]], [("2026-12-02", True)])
        depois = montar(serie, "AM", agora=utc(2, 7))  # o bloco já terminou
        self.assertEqual([d["aproximado"] for d in depois["dias"]], [False])


class Municipios(unittest.TestCase):
    def test_fuso_do_municipio(self):
        self.assertEqual(pc.fuso_do_municipio("2605459", "PE"), "America/Noronha")
        self.assertEqual(pc.fuso_do_municipio("2611606", "PE"), "America/Recife")
        self.assertEqual(pc.fuso_do_municipio("1301407", "AM"), "America/Eirunepe")
        self.assertEqual(pc.fuso_do_municipio("1302603", "AM"), "America/Manaus")
        self.assertEqual(pc.fuso_do_municipio("1300607", "AM"), "America/Eirunepe")  # pelo centroide
        # Limite conhecido: cortados pela linha e sem certeza ficam no fuso da UF.
        for duvidoso in ("1300706", "1304062", "1303502", "1303908", "1302306", "1301951", "1303700", "1302405"):
            self.assertEqual(pc.fuso_do_municipio(duvidoso, "AM"), "America/Manaus", duvidoso)
        self.assertEqual(pc.fuso_do_municipio("RA-IX", "DF"), "America/Sao_Paulo")
        self.assertTrue(set(pc.FUSO_POR_MUNICIPIO.values()) <= set(pc.FUSOS))
        with self.assertRaises(ValueError):
            pc.fuso_do_municipio("1", "XX")

    def test_ids_batem_com_os_mapas(self):
        pasta = Path(__file__).resolve().parent.parent / "dados" / "geo"
        if not (pasta / "AM.geojson").is_file():
            self.skipTest("sem dados/geo")
        nomes = {}
        for uf in ("AM", "PE"):
            for f in json.loads((pasta / f"{uf}.geojson").read_bytes())["features"]:
                nomes[f["properties"]["codarea"]] = f["properties"]["nome"]
        self.assertEqual({nomes[i] for i in pc.FUSO_POR_MUNICIPIO},
                         {"Fernando de Noronha", "Atalaia do Norte", "Benjamin Constant", "Eirunepé", "Envira",
                          "Guajará", "Ipixuna"})


class Valores(unittest.TestCase):
    def test_vento_em_kmh_e_horas(self):
        serie = [item(utc(1, 12), 1, vento=2.5, direcao=359.7, nuvem=88.3, temp=29.64, chuva=0.25),
                 item(utc(1, 13), 1, vento=10.0)]
        p = montar(serie)
        self.assertEqual(p["dias"][0]["vento_max_kmh"], 36.0)
        self.assertEqual(p["horas"][0], {"hora": "2026-12-01T09:00:00-03:00", "temperatura": 29.6,
                                          "chuva_mm": 0.2, "vento_kmh": 9.0, "direcao_graus": 0,
                                          "nuvens_pct": 88, "condicao": "cloudy"})

    def test_media_pondera_pela_duracao(self):
        serie = [item(utc(1, 3), 1, umid=90.0, nuvem=0.0), item(utc(1, 4), 6, umid=20.0, nuvem=70.0)]
        dia = montar(serie)["dias"][0]
        self.assertEqual((dia["umidade_media"], dia["nuvens_pct"]), (30, 60))

    def test_nulos(self):
        nulo = dict(temp=None, vento=None, umid=None, nuvem=None, direcao=None, chuva=None, simbolo=None)
        p = montar(horaria(utc(1, 12), 3, **nulo))
        dia = p["dias"][0]
        for campo in ("min", "max", "chuva_mm", "vento_max_kmh", "umidade_media", "nuvens_pct", "condicao", "trovoada"):
            self.assertIsNone(dia[campo], campo)
        self.assertEqual({k for k, v in p["horas"][0].items() if v is not None}, {"hora"})
        sem_detalhes = [{"time": "2026-12-01T12:00:00Z", "data": {"next_1_hours": {}}}]
        self.assertIsNone(montar(sem_detalhes)["dias"][0]["chuva_mm"])

    def test_chuva_incompleta_vira_nulo_e_o_resto_usa_o_que_ha(self):
        serie = [item(utc(1, 12), 1, chuva=4.0, temp=10.0), item(utc(1, 13), 1, chuva=None, temp=None)]
        dia = montar(serie)["dias"][0]
        self.assertEqual((dia["chuva_mm"], dia["min"], dia["max"]), (None, 10.0, 10.0))

    def test_condicao_do_meio_dia(self):
        serie = [item(utc(1, 3) + timedelta(hours=h), 1, simbolo=f"h{h:02d}") for h in range(24)]
        self.assertEqual(montar(serie)["dias"][0]["condicao"], "h12")
        tarde = montar(serie, agora=utc(1, 3) + timedelta(hours=17))["dias"][0]
        self.assertEqual(tarde["condicao"], "h17")  # o meio-dia já passou: o mais próximo que resta
        seis = [item(utc(1, 3) + timedelta(hours=6 * i), 6, simbolo=f"b{i}") for i in range(4)]
        self.assertEqual(montar(seis)["dias"][0]["condicao"], "b2")  # 12h-18h contém o meio-dia

    def test_trovoada(self):
        claro = horaria(utc(1, 12), 3, simbolo="clearsky_day")
        self.assertIs(montar(claro)["dias"][0]["trovoada"], False)
        com = claro + [item(utc(1, 15), 1, simbolo="rainshowersandthunder_day")]
        self.assertIs(montar(com)["dias"][0]["trovoada"], True)
        falta = claro + [item(utc(1, 15), 1, simbolo=None)]
        self.assertIsNone(montar(falta)["dias"][0]["trovoada"])
        falta_com_trovoada = com + [item(utc(1, 16), 1, simbolo=None)]
        self.assertIs(montar(falta_com_trovoada)["dias"][0]["trovoada"], True)


class Condicao(unittest.TestCase):
    def dia(self, simbolos, chuva_total):
        """Um dia inteiro em SP; `simbolos` troca o código de algumas horas (padrão: cloudy)."""
        serie = [item(utc(1, 3) + timedelta(hours=h), 1, simbolo=simbolos.get(h, "cloudy"),
                      chuva=chuva_total if h == 20 or chuva_total is None else 0.0) for h in range(24)]
        return montar(serie)["dias"][0]

    def test_com_chuva_vale_o_mais_significativo(self):
        escada = [("rainshowersandthunder_day", "lightsnow"), ("sleetshowers_night", "heavyrain"),
                  ("heavyrainshowers_day", "rain"), ("rain", "lightrain"), ("lightrainshowers_night", "fog")]
        for maior, menor in escada:
            with self.subTest(maior=maior):
                self.assertEqual(self.dia({2: maior, 12: menor}, 1.0)["condicao"], maior)
        self.assertEqual(self.dia({20: "rain"}, 10.3)["condicao"], "rain")

    def test_sem_chuva_suficiente_vale_o_meio_dia(self):
        for chuva in (0.0, 0.9, None):
            with self.subTest(chuva=chuva):
                self.assertEqual(self.dia({20: "heavyrainandthunder"}, chuva)["condicao"], "cloudy")
        self.assertEqual(self.dia({20: "rain"}, 0.96)["condicao"], "rain")  # 0,96 sai como 1,0

    def test_empate_pega_o_mais_perto_do_meio_dia_e_o_codigo_e_da_fonte(self):
        dia = self.dia({2: "rain_day", 14: "rain", 22: "rain_night"}, 5.0)
        self.assertEqual(dia["condicao"], "rain")
        self.assertEqual(self.dia({}, 5.0)["condicao"], "cloudy")  # choveu, mas só há "cloudy"

    def test_niveis(self):
        for codigo, nivel in {"lightssleetshowersandthunder_day": 5, "heavysnow": 4, "sleet": 4, "heavyrain": 3,
                              "rainshowers_day": 2, "lightrain": 1, "partlycloudy_night": 0, "fog": 0}.items():
            self.assertEqual(pc._severidade(codigo), nivel, codigo)


class Cptec(unittest.TestCase):
    serie = horaria(utc(1, 3), 72)

    def test_dia_ausente_e_formatos(self):
        cptec = [{"data": "2026-12-02", "condicao": "c", "condicao_desc": "Chuva", "min": 21, "max": 26.4, "indice_uv": 12},
                 {"data": "2026-12-03", "condicao": "Sol", "min": None, "max": None},
                 {"data": "2027-01-01", "condicao": "Sol", "min": 1, "max": 2}]
        p = montar(self.serie, cptec=cptec)
        dias = por_data(p)
        self.assertIsNone(dias["2026-12-01"]["cptec"])
        self.assertEqual(dias["2026-12-02"]["cptec"], {"condicao": "Chuva", "min": 21, "max": 26})
        self.assertEqual(dias["2026-12-03"]["cptec"], {"condicao": "Sol", "min": None, "max": None})
        self.assertEqual(p["fontes"], ["met-norway"])
        self.assertEqual(dias["2026-12-02"]["max"], 20.0)  # sem média com o MET
        self.assertEqual(pc.validar_cptec(cptec)[1], [])

    def test_item_ruim_sai_sozinho_e_o_motivo_fica_disponivel(self):
        bom = {"data": "2026-12-02", "condicao_desc": "Sol", "min": 20, "max": 30}
        ruins = [("objeto", "x"), ("data", {"min": 1}), ("data", {"data": "01/12/2026"}),
                 ("não é um número", {"data": "2026-12-01", "min": "21"}),
                 ("não é um número", {"data": "2026-12-01", "max": True}),
                 ("condição", {"data": "2026-12-01", "condicao_desc": {"a": 1}}),
                 ("repetida", dict(bom, min=-5))]
        for trecho, ruim in ruins:
            with self.subTest(ruim=ruim):
                por_dia, motivos = pc.validar_cptec([bom, ruim])
                self.assertEqual(por_dia, {"2026-12-02": {"condicao": "Sol", "min": 20, "max": 30}})
                self.assertEqual(len(motivos), 1)
                self.assertIn(trecho, motivos[0])
                self.assertIn("cptec_dias[1]", motivos[0])
                dias = por_data(montar(self.serie, cptec=[bom, ruim]))
                self.assertEqual(dias["2026-12-02"]["cptec"]["min"], 20)
                self.assertIsNone(dias["2026-12-01"]["cptec"])

    def test_lista_vazia_e_none(self):
        for cptec in ([], None):
            self.assertTrue(all(d["cptec"] is None for d in montar(self.serie, cptec=cptec)["dias"]))
            self.assertEqual(pc.validar_cptec(cptec), ({}, []))


class Entradas(unittest.TestCase):
    def test_invalidas_dao_value_error_com_motivo(self):
        boa = horaria(utc(1, 12), 2)
        agora = utc(1, 12)

        def ruim(trecho, serie=boa, fuso="SP", quando=agora, atualizado=None, valido=None, cptec=None):
            with self.subTest(trecho=trecho):
                with self.assertRaisesRegex(ValueError, trecho):
                    pc.montar_previsao(serie, fuso, quando, atualizado, valido, cptec)

        ruim("vazia", serie=[])
        ruim("lista", serie={"a": 1})
        ruim("lista", serie=None)
        ruim("objeto", serie=[1])
        ruim("time", serie=[{"data": {}}])
        ruim("ilegível", serie=[{"time": "ontem", "data": {}}])
        ruim("sem fuso", serie=[{"time": "2026-12-01T12:00:00", "data": {}}])
        ruim("fora de ordem", serie=boa[::-1])
        ruim("repetidos", serie=[boa[0], boa[0]])
        ruim("não é um número", serie=[item(agora, 1, temp="20")])
        ruim("não é um número", serie=[item(agora, 1, chuva=True)])
        ruim("não é um número", serie=[item(agora, 1, vento=float("nan"))])
        ruim("objeto", serie=[{"time": "2026-12-01T12:00:00Z", "data": []}])
        ruim("symbol_code", serie=[item(agora, 1, simbolo=3)])
        ruim("nenhum dia", serie=[item(agora)])
        ruim("desconhecido", fuso="XX")
        ruim("desconhecido", fuso="Europe/Oslo")
        ruim("texto", fuso=None)
        ruim("fuso", quando=datetime(2026, 12, 1, 12))
        ruim("fuso", quando="2026-12-01")
        ruim("atualizado_em", atualizado=1)
        ruim("valido_ate", valido=agora)
        ruim("lista", cptec={"data": "2026-12-01"})

    def test_formato_da_saida_e_entrada_intacta(self):
        serie = horaria(utc(1, 3), 30)
        cptec = [{"data": "2026-12-02", "condicao": "Sol", "min": 1, "max": 2}]
        antes = copy.deepcopy((serie, cptec))
        p = montar(serie, cptec=cptec)
        self.assertEqual((serie, cptec), antes)
        self.assertEqual(list(p), ["fuso", "atualizado_em", "valido_ate", "fontes", "dias", "horas"])
        self.assertEqual(list(p["dias"][0]), ["data", "parcial", "resolucao_h", "aproximado", "min", "max",
                                              "chuva_mm", "vento_max_kmh", "umidade_media", "nuvens_pct",
                                              "condicao", "trovoada", "cptec"])
        self.assertEqual((p["atualizado_em"], p["valido_ate"]), ("2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z"))
        json.dumps(p, allow_nan=False)


def conta_independente(timeseries, deslocamento_h, agora):
    """Segunda conta, sem usar o módulo: aritmética em segundos e a hora local do bloco."""
    def segundos(texto):
        return int(datetime.fromisoformat(texto).timestamp())

    horarios = [segundos(i["time"]) for i in timeseries if "next_1_hours" in i["data"]]
    fim_das_horas = max(horarios) + 3600
    dias: dict[str, dict] = {}
    cruzados: set[str] = set()
    niveis = ("thunder", "snow|sleet|hail", "^heavyrain", "^rain", "^lightrain")

    def posicao(simbolo):
        return next((i for i, padrao in enumerate(niveis) if re.search(padrao, simbolo)), len(niveis))

    for it in timeseries:
        t = segundos(it["time"])
        if "next_1_hours" in it["data"]:
            n = 1
        elif "next_6_hours" in it["data"] and t >= fim_das_horas:
            n = 6
        else:
            continue
        if t + n * 3600 <= agora.timestamp():
            continue
        local = t + deslocamento_h * 3600
        numero_do_dia, hora = local // 86400, local % 86400 // 3600
        if hora + n > 24 and (hora + n - 24) >= (24 - hora):
            numero_do_dia += 1
        nome = (date(1970, 1, 1) + timedelta(days=numero_do_dia)).isoformat()
        d = dias.setdefault(nome, {"horas": 0, "t": [], "tmax": [], "chuva": 0.0, "vento": [], "um": 0.0, "nu": 0.0,
                                   "simbolos": []})
        # Distância (em horas) do período ao meio-dia do dia que o recebeu.
        inicio_h = (local - (date.fromisoformat(nome) - date(1970, 1, 1)).days * 86400) / 3600
        folga = 0 if inicio_h <= 12 < inicio_h + n else max(inicio_h - 12, 12 - (inicio_h + n))
        simbolo = it["data"][f"next_{n}_hours"]["summary"]["symbol_code"]
        d["simbolos"].append((folga, not inicio_h <= 12 < inicio_h + n, inicio_h, simbolo))
        if hora + n > 24:
            cruzados.update((date(1970, 1, 1) + timedelta(days=local // 86400 + k)).isoformat() for k in (0, 1))
        inst = it["data"]["instant"]["details"]
        bloco = it["data"][f"next_{n}_hours"]["details"]
        d["horas"] += n
        d["t"].append(inst["air_temperature"] if n == 1 else bloco["air_temperature_min"])
        d["tmax"].append(inst["air_temperature"] if n == 1 else bloco["air_temperature_max"])
        d["chuva"] += bloco["precipitation_amount"]
        d["vento"].append(inst["wind_speed"])
        d["um"] += inst["relative_humidity"] * n
        d["nu"] += inst["cloud_area_fraction"] * n
    return {
        nome: {"min": round(min(d["t"]), 1), "max": round(max(d["tmax"]), 1), "chuva_mm": round(d["chuva"], 1),
               "vento_max_kmh": round(max(d["vento"]) * 3.6, 1), "umidade_media": round(d["um"] / d["horas"]),
               "nuvens_pct": round(d["nu"] / d["horas"]), "horas_cobertas": d["horas"],
               "aproximado": nome in cruzados,
               "condicao": min(d["simbolos"], key=lambda s: (posicao(s[3]) if round(d["chuva"], 1) >= 1 else 0, s))[3],
               "trovoada": any("thunder" in s[3] for s in d["simbolos"])}
        for nome, d in dias.items()
    }


class ExemploReal(unittest.TestCase):
    def test_dias_conferem_com_a_segunda_conta(self):
        caminho = os.environ.get("MET_EXEMPLO")
        if not caminho:
            self.skipTest("defina MET_EXEMPLO com uma resposta complete gravada")
        propriedades = json.loads(Path(caminho).read_text(encoding="utf-8"))["properties"]
        serie = propriedades["timeseries"]
        agora = datetime.fromisoformat(propriedades["meta"]["updated_at"])
        p = pc.montar_previsao(serie, "DF", agora, propriedades["meta"]["updated_at"], None, None)
        esperado = conta_independente(serie, -3, agora)
        self.assertEqual(len(p["dias"]), 7)
        for dia in p["dias"]:
            conta = esperado[dia["data"]]
            if not dia["parcial"]:
                self.assertGreaterEqual(conta["horas_cobertas"], pc.MIN_HORAS_DIA, dia["data"])
            for campo in ("min", "max", "chuva_mm", "vento_max_kmh", "umidade_media", "nuvens_pct",
                          "aproximado", "condicao", "trovoada"):
                self.assertEqual(dia[campo], conta[campo], f"{dia['data']} {campo}")


# --- Hoje (v3.6) ----------------------------------------------------------------------------------

def hora_local(fuso_h, dia, h, **kw):
    """Item de `horas` no formato da v3.5; `h` pode passar de 23 (vira o dia seguinte)."""
    base = datetime(2026, 12, dia, tzinfo=timezone(timedelta(hours=fuso_h))) + timedelta(hours=h)
    r = {"hora": base.isoformat(timespec="seconds"), "temperatura": 20.0 + h, "chuva_mm": 0.0,
         "vento_kmh": 10.0 + h, "direcao_graus": 90, "nuvens_pct": 50, "condicao": "cloudy"}
    r.update(kw)
    return r


def dia_todo(fuso_h=-3, dia=1, horas=range(24), **kw):
    return [hora_local(fuso_h, dia, h, **kw) for h in horas]


def agora_local(fuso_h, dia, h, minuto=0):
    return datetime(2026, 12, dia, h, minuto, tzinfo=timezone(timedelta(hours=fuso_h)))


UF_FUSO = {"AC": -5, "AM": -4, "SP": -3, "NOR": -2}


class MesclarHoras(unittest.TestCase):
    def mesclar(self, guardadas, novas, uf="SP", agora=None):
        return pc.mesclar_horas_hoje(guardadas, novas, uf, agora or agora_local(UF_FUSO[uf], 1, 12))

    def test_fusos_de_menos_2_a_menos_5(self):
        for uf, off in UF_FUSO.items():
            with self.subTest(uf=uf):
                fuso = "America/Noronha" if uf == "NOR" else uf
                r = pc.mesclar_horas_hoje([], dia_todo(off), fuso, agora_local(off, 1, 9))
                self.assertEqual(len(r), 24)
                self.assertTrue(all(h["hora"].endswith(f"-0{-off}:00") for h in r))

    def test_virada_do_dia_descarta_outra_data_local(self):
        # 23h de 30/11 local, 0h de 02/12 local e as de hoje: só as de 01/12.
        horas = dia_todo(-3, 30, [22, 23]) + dia_todo(-3, 1, [0, 23]) + dia_todo(-3, 2, [0])
        r = self.mesclar([], horas)
        self.assertEqual([h["hora"][:13] for h in r], ["2026-12-01T00", "2026-12-01T23"])

    def test_virada_do_dia_conta_pela_data_local_e_nao_pela_utc(self):
        # 02h UTC de 02/12 é 23h local de 01/12 (SP); 03h UTC de 02/12 já é dia 2 local.
        a = hora_local(0, 2, 2)
        b = hora_local(0, 2, 3)
        r = self.mesclar([], [a, b])
        self.assertEqual([h["hora"] for h in r], ["2026-12-01T23:00:00-03:00"])

    def test_guardadas_de_ontem_somem_na_virada(self):
        r = self.mesclar(dia_todo(-3, 30), dia_todo(-3, 1, [0]), agora=agora_local(-3, 1, 0, 5))
        self.assertEqual(len(r), 1)

    def test_inicio_do_dia(self):
        r = self.mesclar([], dia_todo(-3, 1, [0]), agora=agora_local(-3, 1, 0, 0))
        self.assertEqual(r[0]["hora"], "2026-12-01T00:00:00-03:00")

    def test_18h_com_e_sem_madrugada_guardada(self):
        agora = agora_local(-3, 1, 18)
        com = self.mesclar(dia_todo(-3, 1, range(0, 18)), dia_todo(-3, 1, range(17, 24)), agora=agora)
        sem = self.mesclar([], dia_todo(-3, 1, range(17, 24)), agora=agora)
        self.assertEqual(len(com), 24)
        self.assertEqual(len(sem), 7)
        self.assertEqual([h["hora"] for h in com], sorted(h["hora"] for h in com))

    def test_hora_nova_substitui_a_guardada_inteira(self):
        g = [hora_local(-3, 1, 10, temperatura=10.0, chuva_mm=5.0)]
        n = [hora_local(-3, 1, 10, temperatura=22.0, chuva_mm=None)]
        r = self.mesclar(g, n)
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["temperatura"], r[0]["chuva_mm"]), (22.0, None))

    def test_guardada_nao_apaga_nova_e_completa_as_que_faltam(self):
        g = [hora_local(-3, 1, 10, temperatura=10.0), hora_local(-3, 1, 11, temperatura=11.0)]
        n = [hora_local(-3, 1, 10, temperatura=22.0)]
        r = self.mesclar(g, n)
        self.assertEqual([h["temperatura"] for h in r], [22.0, 11.0])

    def test_repetidas_valem_a_ultima(self):
        r = self.mesclar([hora_local(-3, 1, 8, temperatura=1.0), hora_local(-3, 1, 8, temperatura=2.0)],
                         [hora_local(-3, 1, 9, temperatura=3.0), hora_local(-3, 1, 9, temperatura=4.0)])
        self.assertEqual([h["temperatura"] for h in r], [2.0, 4.0])

    def test_deslocamento_diferente_do_fuso_casa_pelo_instante(self):
        guardada = hora_local(-3, 1, 10, temperatura=10.0)
        nova = hora_local(0, 1, 13, temperatura=22.0)  # 13h UTC = 10h em SP
        r = self.mesclar([guardada], [nova])
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["temperatura"], 22.0)
        self.assertEqual(r[0]["hora"], "2026-12-01T10:00:00-03:00")

    def test_nao_altera_as_entradas(self):
        g = dia_todo(-3, 1, [1])
        n = [hora_local(0, 1, 13)]
        antes = copy.deepcopy((g, n))
        self.mesclar(g, n)
        self.assertEqual((g, n), antes)

    def test_nulos_nos_campos_sao_aceitos(self):
        r = self.mesclar([], [hora_local(-3, 1, 5, temperatura=None, chuva_mm=None, vento_kmh=None,
                                         direcao_graus=None, nuvens_pct=None, condicao=None)])
        self.assertEqual(len(r), 1)

    def test_invalidos_sao_descartados_e_registrados(self):
        ruins = [None, 5, "x", {}, {"hora": 7}, {"hora": "ontem"}, {"hora": "2026-12-01T10:00:00"},
                 hora_local(-3, 1, 11, temperatura=float("nan")),
                 hora_local(-3, 1, 12, chuva_mm=float("inf")),
                 hora_local(-3, 1, 13, vento_kmh=True),
                 hora_local(-3, 1, 14, temperatura="20"),
                 hora_local(-3, 1, 15, condicao=3),
                 {**hora_local(-3, 1, 16), "hora": "2026-12-01T16:30:00-03:00"}]
        bom = hora_local(-3, 1, 9)
        with self.assertLogs(pc.log, "WARNING") as cap:
            r = self.mesclar([], ruins + [bom])
        self.assertEqual([h["hora"][11:13] for h in r], ["09"])
        self.assertEqual(len(cap.records), len(ruins))

    def test_listas_vazias_e_none(self):
        self.assertEqual(self.mesclar([], []), [])
        self.assertEqual(self.mesclar(None, []), [])

    def test_entrada_invalida_levanta(self):
        agora = agora_local(-3, 1, 12)
        with self.assertRaises(ValueError):
            pc.mesclar_horas_hoje([], "nao-e-lista", "SP", agora)
        with self.assertRaises(ValueError):
            pc.mesclar_horas_hoje({}, [], "SP", agora)
        with self.assertRaises(ValueError):
            pc.mesclar_horas_hoje([], [], "XX", agora)
        with self.assertRaises(ValueError):
            pc.mesclar_horas_hoje([], [], "SP", datetime(2026, 12, 1, 12))


class MontarHoje(unittest.TestCase):
    def montar(self, horas, h=12, uf="SP", dia=1, minuto=0):
        return pc.montar_hoje(horas, uf, agora_local(UF_FUSO[uf], dia, h, minuto))

    def test_dia_completo(self):
        r = self.montar(dia_todo(), h=9)
        self.assertEqual((r["data"], r["completo"], r["cobertura_h"]), ("2026-12-01", True, 24))
        self.assertEqual((r["min"], r["max"]), (20.0, 43.0))
        self.assertEqual(r["vento_max_kmh"], 33.0)
        self.assertEqual(r["chuva_mm"], 0.0)
        self.assertEqual(r["chuva_restante_mm"], 0.0)
        self.assertEqual([p["nome"] for p in r["periodos"]], ["madrugada", "manha", "tarde", "noite"])
        self.assertEqual([(p["inicio_h"], p["fim_h"]) for p in r["periodos"]],
                         [(0, 6), (6, 12), (12, 18), (18, 24)])
        self.assertEqual([p["estado"] for p in r["periodos"]], ["passado", "atual", "futuro", "futuro"])
        manha = r["periodos"][1]
        self.assertEqual((manha["cobertura_h"], manha["min"], manha["max"]), (6, 26.0, 31.0))

    def test_fusos(self):
        for uf, off in UF_FUSO.items():
            with self.subTest(uf=uf):
                fuso = "America/Noronha" if uf == "NOR" else uf
                r = pc.montar_hoje(dia_todo(off), fuso, agora_local(off, 1, 15, 59))
                self.assertEqual(r["cobertura_h"], 24)
                self.assertEqual([p["estado"] for p in r["periodos"]],
                                 ["passado", "passado", "atual", "futuro"])

    def test_hora_das_09h_utc_cai_em_dia_diferente_conforme_o_fuso(self):
        # Mesmo instante (02h UTC do dia 2): 23h do dia 1 em SP e 21h do dia 1 em NOR... só SP vira.
        h = hora_local(0, 2, 2)
        self.assertIsNotNone(self.montar([h], h=23))
        self.assertIsNone(pc.montar_hoje([h], "SP", agora_local(-3, 2, 1)))

    def test_virada_do_dia_ignora_horas_de_ontem(self):
        r = self.montar(dia_todo(-3, 30) + dia_todo(-3, 1, [0, 1]), h=1, dia=1)
        self.assertEqual(r["cobertura_h"], 2)

    def test_inicio_do_dia_0h(self):
        r = self.montar(dia_todo(horas=range(0, 24)), h=0)
        self.assertEqual([p["estado"] for p in r["periodos"]], ["atual", "futuro", "futuro", "futuro"])
        self.assertEqual(r["chuva_restante_mm"], 0.0)

    def test_18h_com_madrugada_guardada(self):
        r = self.montar(dia_todo(horas=range(24)), h=18)
        self.assertTrue(r["completo"])
        self.assertEqual(r["periodos"][0]["min"], 20.0)
        self.assertEqual([p["estado"] for p in r["periodos"]], ["passado"] * 3 + ["atual"])
        self.assertEqual(r["min"], 20.0)

    def test_18h_sem_madrugada_guardada(self):
        r = self.montar(dia_todo(horas=range(17, 24)), h=18)
        self.assertFalse(r["completo"])
        self.assertEqual(r["cobertura_h"], 7)
        self.assertEqual(r["min"], 37.0)  # a mínima da madrugada não é inventada
        madrugada, manha, tarde, noite = r["periodos"]
        for p in (madrugada, manha):
            self.assertEqual((p["cobertura_h"], p["min"], p["max"], p["chuva_mm"], p["vento_max_kmh"],
                              p["condicao"]), (0, None, None, None, None, None))
        self.assertEqual(tarde["cobertura_h"], 1)  # só 17h: menos de 3 -> tudo null
        self.assertIsNone(tarde["min"])
        self.assertEqual(noite["cobertura_h"], 6)
        self.assertEqual((noite["min"], noite["max"]), (38.0, 43.0))

    def test_periodo_com_2_e_com_3_horas(self):
        r2 = self.montar(dia_todo(horas=[6, 7, 20, 21, 22]), h=12)
        manha = r2["periodos"][1]
        self.assertEqual(manha["cobertura_h"], 2)
        self.assertIsNone(manha["min"])
        self.assertEqual(r2["min"], 26.0)  # o dia usa as 2 horas mesmo assim
        r3 = self.montar(dia_todo(horas=[6, 7, 8]), h=12)
        manha = r3["periodos"][1]
        self.assertEqual((manha["cobertura_h"], manha["min"], manha["max"]), (3, 26.0, 28.0))
        self.assertEqual(manha["condicao"], "cloudy")

    def test_cobertura_conta_so_horas_com_temperatura(self):
        horas = dia_todo(horas=range(6, 12))
        horas[0]["temperatura"] = None
        horas[1] = dict(horas[1], temperatura=None)
        r = self.montar(horas, h=12)
        self.assertEqual(r["cobertura_h"], 4)
        self.assertEqual(r["periodos"][1]["cobertura_h"], 4)
        self.assertEqual(r["periodos"][1]["min"], 28.0)

    def test_chuva_do_dia_e_restante(self):
        horas = dia_todo(chuva_mm=0.0)
        for h, mm in ((8, 1.5), (14, 2.0), (15, 0.3), (22, 0.4)):
            horas[h]["chuva_mm"] = mm
        r = self.montar(horas, h=14, minuto=40)
        self.assertEqual(r["chuva_mm"], 4.2)
        self.assertEqual(r["chuva_restante_mm"], 2.7)  # da hora corrente (14h) em diante
        self.assertEqual(r["periodos"][1]["chuva_mm"], 1.5)
        self.assertEqual(r["periodos"][2]["chuva_mm"], 2.3)

    def test_chuva_faltando_numa_hora_que_resta(self):
        horas = dia_todo()
        horas[20]["chuva_mm"] = None
        r = self.montar(horas, h=14)
        self.assertIsNone(r["chuva_restante_mm"])
        self.assertEqual(r["chuva_mm"], 0.0)  # o do dia soma as conhecidas
        self.assertIsNone(self.montar(horas, h=20)["chuva_restante_mm"])
        self.assertEqual(self.montar(horas, h=21)["chuva_restante_mm"], 0.0)

    def test_hora_que_resta_ausente_conta_como_chuva_faltando(self):
        horas = dia_todo(horas=range(0, 23))  # falta a das 23h
        self.assertIsNone(self.montar(horas, h=20)["chuva_restante_mm"])
        self.assertEqual(self.montar(horas, h=23)["chuva_restante_mm"], None)

    def test_chuva_faltando_em_hora_passada_nao_afeta_o_restante(self):
        horas = dia_todo()
        horas[3]["chuva_mm"] = None
        self.assertEqual(self.montar(horas, h=10)["chuva_restante_mm"], 0.0)

    def test_chuva_toda_nula_vira_null(self):
        r = self.montar(dia_todo(chuva_mm=None), h=10)
        self.assertIsNone(r["chuva_mm"])
        self.assertIsNone(r["periodos"][0]["chuva_mm"])

    def test_nulos_e_sem_nenhuma_temperatura(self):
        r = self.montar(dia_todo(horas=[5, 6], temperatura=None, vento_kmh=None, condicao=None), h=7)
        self.assertEqual((r["cobertura_h"], r["min"], r["max"], r["vento_max_kmh"], r["condicao"]),
                         (0, None, None, None, None))
        self.assertIsNone(r["trovoada"])

    def test_lista_vazia_ou_so_de_outros_dias(self):
        self.assertIsNone(self.montar([]))
        self.assertIsNone(self.montar(dia_todo(-3, 2)))
        self.assertIsNone(self.montar([None, "x"]))

    def test_invalidos_descartados_e_registrados(self):
        horas = dia_todo(horas=[9]) + [hora_local(-3, 1, 10, temperatura=float("nan")),
                                       hora_local(-3, 1, 11, temperatura=True)]
        with self.assertLogs(pc.log, "WARNING") as cap:
            r = self.montar(horas, h=12)
        self.assertEqual(r["cobertura_h"], 1)
        self.assertEqual(len(cap.records), 2)

    def test_repetidas_valem_a_ultima(self):
        r = self.montar([hora_local(-3, 1, 9, temperatura=1.0), hora_local(-3, 1, 9, temperatura=5.0)])
        self.assertEqual((r["cobertura_h"], r["min"], r["max"]), (1, 5.0, 5.0))

    def test_hora_com_deslocamento_diferente_do_fuso(self):
        r = self.montar([hora_local(0, 1, 13, temperatura=30.0)], h=12)  # 13h UTC = 10h SP
        self.assertEqual(r["cobertura_h"], 1)
        self.assertEqual(r["periodos"][1]["cobertura_h"], 1)  # manhã
        self.assertEqual(r["periodos"][2]["cobertura_h"], 0)

    def test_condicao_do_dia_sem_chuva_vem_do_meio_dia(self):
        horas = dia_todo(condicao="cloudy")
        horas[12]["condicao"] = "clearsky_day"
        horas[6]["condicao"] = "fog"
        self.assertEqual(self.montar(horas)["condicao"], "clearsky_day")

    def test_condicao_com_chuva_pega_a_mais_significativa(self):
        horas = dia_todo(condicao="cloudy")
        horas[12]["condicao"] = "clearsky_day"
        horas[8].update(condicao="lightrain", chuva_mm=0.7)
        horas[9].update(condicao="rainandthunder", chuva_mm=0.6)
        horas[20].update(condicao="heavyrain", chuva_mm=1.0)
        r = self.montar(horas)
        self.assertEqual(r["chuva_mm"], 2.3)
        self.assertEqual(r["condicao"], "rainandthunder")
        self.assertTrue(r["trovoada"])
        self.assertEqual(r["periodos"][1]["condicao"], "rainandthunder")  # manhã: 1,3 mm
        self.assertEqual(r["periodos"][3]["condicao"], "heavyrain")  # noite: 1,0 mm, só a das 20h

    def test_trovoada_false_so_com_24_horas_e_todos_os_simbolos(self):
        self.assertIs(self.montar(dia_todo())["trovoada"], False)
        horas = dia_todo()
        horas[3]["condicao"] = None
        self.assertIsNone(self.montar(horas)["trovoada"])

    def test_trovoada_com_cobertura_parcial_e_null_sem_thunder(self):
        self.assertIsNone(self.montar(dia_todo(horas=range(17, 24)), h=18)["trovoada"])
        self.assertIsNone(self.montar(dia_todo()[:23], h=12)["trovoada"])
        parcial = dia_todo(horas=range(17, 24))
        parcial[2]["condicao"] = "rainandthunder"
        self.assertIs(self.montar(parcial, h=18)["trovoada"], True)

    def test_nao_altera_as_entradas(self):
        horas = dia_todo()
        antes = copy.deepcopy(horas)
        self.montar(horas)
        self.assertEqual(horas, antes)

    def test_entrada_invalida_levanta(self):
        agora = agora_local(-3, 1, 12)
        with self.assertRaises(ValueError):
            pc.montar_hoje("x", "SP", agora)
        with self.assertRaises(ValueError):
            pc.montar_hoje([], "XX", agora)
        with self.assertRaises(ValueError):
            pc.montar_hoje([], "SP", datetime(2026, 12, 1, 12))

    def test_mesclar_e_montar_juntos_as_18h(self):
        agora = agora_local(-3, 1, 18, 20)
        guardadas = dia_todo(horas=range(0, 19), temperatura=15.0)
        novas = dia_todo(horas=range(17, 24), temperatura=25.0, chuva_mm=0.5)
        r = pc.montar_hoje(pc.mesclar_horas_hoje(guardadas, novas, "SP", agora), "SP", agora)
        self.assertEqual((r["completo"], r["min"], r["max"]), (True, 15.0, 25.0))
        self.assertEqual(r["chuva_restante_mm"], 3.0)  # 18h..23h, 6 x 0,5


# --- Sete dias contando hoje (pedido de 01/12) -----------------------------------------------------

def serie_longa():
    """Como a MET: 1 h por ~62 h e depois blocos de 6 h, 9,5 dias ao todo (a partir de 01/12 22h UTC)."""
    return horaria(utc(1, 22), 62) + de_seis(utc(4, 12), 30)


class SeteDiasContandoHoje(unittest.TestCase):
    FUSOS = (("AC", -5), ("AM", -4), ("SP", -3), ("America/Noronha", -2))

    def datas(self, serie, fuso, agora, guardadas=None):
        p = pc.montar_previsao(serie, fuso, agora, None, None, None, guardadas)
        return [d["data"] for d in p["dias"]], p

    def esperadas(self, fuso, agora):
        _, tz = pc.resolver_fuso(fuso)
        hoje = agora.astimezone(tz).date()
        return [(hoje + timedelta(days=i)).isoformat() for i in range(7)]

    def test_48h_a_cada_15_min_com_serie_parada_nunca_perde_dias_nem_hoje(self):
        serie = serie_longa()
        for fuso, _ in self.FUSOS:
            t, fim, n = utc(1, 23), utc(1, 23) + timedelta(hours=48), 0
            while t < fim:
                datas, p = self.datas(serie, fuso, t)
                self.assertEqual(datas, self.esperadas(fuso, t), f"{fuso} {t}")
                self.assertTrue(p["dias"][0]["parcial"])
                t += timedelta(minutes=15)
                n += 1
            self.assertEqual(n, 192)

    def test_serie_velha_de_mais_de_60_h_mantem_hoje_no_fim_da_noite(self):
        # Só blocos de 6 h sobram para hoje; o que cruza a meia-noite vai ao dia seguinte (empate),
        # e hoje sumia entre 21h e 24h em -3 e -2. Agora hoje fica, aproximado, com o bloco que resta.
        serie = serie_longa()
        for fuso in ("SP", "America/Noronha"):
            _, tz = pc.resolver_fuso(fuso)
            agora = datetime(2026, 12, 5, 23, 30, tzinfo=tz)
            datas, p = self.datas(serie, fuso, agora)
            self.assertEqual(datas[0], "2026-12-05", fuso)
            self.assertTrue(p["dias"][0]["parcial"] and p["dias"][0]["aproximado"])
            self.assertEqual(datas, self.esperadas(fuso, agora)[: len(datas)])

    def test_hoje_de_bloco_cruzado_nao_conta_a_chuva_duas_vezes(self):
        # bloco 21h-03h (-3) com 5 mm: hoje fica sem chuva/condição/trovoada, amanhã mantém tudo
        agora = datetime(2026, 12, 2, 23, 0, tzinfo=timezone(timedelta(hours=-3)))
        # o bloco que cruza começa às 21h locais de 02/12 = 00Z de 03/12
        serie = de_seis(utc(2, 0), 40, temp=22.0, chuva=0.0, simbolo="cloudy")
        i = next(k for k, x in enumerate(serie) if x["time"] == "2026-12-03T00:00:00Z")
        serie[i] = item(utc(3, 0), 6, temp=24.0, chuva=5.0, simbolo="heavyrainandthunder", tmin=15.0, tmax=30.0)
        _, p = self.datas(serie, "SP", agora)
        hoje, amanha = p["dias"][0], p["dias"][1]
        self.assertEqual((hoje["data"], hoje["parcial"], hoje["aproximado"]), ("2026-12-02", True, True))
        self.assertEqual((hoje["chuva_mm"], hoje["condicao"], hoje["trovoada"]), (None, None, None))
        self.assertEqual((hoje["min"], hoje["max"]), (24.0, 24.0))  # só o instante de 21h, não 15 / 30
        self.assertEqual(amanha["data"], "2026-12-03")
        self.assertEqual(amanha["chuva_mm"], 5.0)
        self.assertEqual(amanha["trovoada"], True)
        self.assertEqual((amanha["min"], amanha["max"]), (15.0, 30.0))
        self.assertTrue(amanha["aproximado"])

    def test_soma_da_chuva_dos_7_dias_nunca_passa_da_soma_dos_blocos(self):
        serie = de_seis(utc(2, 0), 40, temp=22.0, chuva=1.3)
        for fuso, off in self.FUSOS:
            tz = timezone(timedelta(hours=off))
            for h in range(0, 24 * 3):
                agora = datetime(2026, 12, 2, 0, 5, tzinfo=tz) + timedelta(hours=h)
                try:
                    p = pc.montar_previsao(serie, fuso, agora, None, None, None)
                except ValueError:
                    continue
                total = sum(d["chuva_mm"] or 0 for d in p["dias"])
                blocos = sum(1.3 for x in serie
                             if datetime.fromisoformat(x["time"].replace("Z", "+00:00")) + timedelta(hours=6) > agora)
                self.assertLessEqual(round(total, 1), round(blocos, 1) + 1e-9, f"{fuso} {agora}")

    def test_hoje_so_de_horas_guardadas_passadas_bate_com_previsao_hoje(self):
        serie = horaria(utc(3, 3), 48)
        agora = datetime(2026, 12, 2, 23, 40, tzinfo=timezone(timedelta(hours=-3)))
        guardadas = [hora_local(-3, 2, h, temperatura=15.0 + h % 7, chuva_mm=0.2) for h in range(6, 20)]
        p = pc.montar_previsao(serie, "SP", agora, None, None, None, guardadas)
        hoje_obj = pc.montar_hoje(pc.mesclar_horas_hoje(guardadas, [], "SP", agora), "SP", agora)
        d = p["dias"][0]
        self.assertEqual(d["data"], hoje_obj["data"])
        self.assertEqual((d["min"], d["max"], d["chuva_mm"]), (hoje_obj["min"], hoje_obj["max"], hoje_obj["chuva_mm"]))
        self.assertEqual((d["min"], d["max"]), (15.0, 21.0))

    def test_acabando_a_serie_faltam_so_os_ultimos_sem_buraco_e_sem_inventar(self):
        serie = serie_longa()  # termina em 12/12 00h UTC
        agora = datetime(2026, 12, 8, 10, 0, tzinfo=timezone(timedelta(hours=-3)))
        datas, _ = self.datas(serie, "SP", agora)
        self.assertEqual(datas, ["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"])

    def test_dia_futuro_com_menos_de_20_h_fica_fora(self):
        serie = horaria(utc(1, 12), 30)  # 01/12 09h .. 02/12 15h (-3): 15 h de 02/12
        datas, _ = self.datas(serie, "SP", utc(1, 12))
        self.assertEqual(datas, ["2026-12-01"])

    def test_hoje_vem_das_horas_guardadas_quando_a_serie_ja_nao_tem_o_resto_do_dia(self):
        # série que só começa amanhã; hoje só existe nas horas guardadas
        serie = horaria(utc(3, 3), 48)  # a partir de 03/12 00h (-3)
        agora = datetime(2026, 12, 2, 23, 40, tzinfo=timezone(timedelta(hours=-3)))
        sem, _ = self.datas(serie, "SP", agora)
        self.assertEqual(sem[0], "2026-12-03", "sem hora guardada nada é inventado para hoje")
        guardadas = [hora_local(-3, 2, h, temperatura=18.0 + h, chuva_mm=0.5) for h in range(8, 22)]
        com, p = self.datas(serie, "SP", agora, guardadas)
        self.assertEqual(com[0], "2026-12-02")
        d = p["dias"][0]
        self.assertTrue(d["parcial"] and not d["aproximado"] and d["resolucao_h"] == 1)
        self.assertEqual((d["min"], d["max"], d["chuva_mm"]), (26.0, 39.0, 7.0))
        self.assertIsNone(d["umidade_media"])  # a hora guardada não traz umidade: não se inventa
        self.assertTrue(all(h["hora"][:10] != "2026-12-02" for h in p["horas"]), "hora passada fora de `horas`")

    def test_so_hora_guardada_sem_serie_utilizavel_ainda_da_hoje(self):
        serie = horaria(utc(1, 0), 3)  # tudo no passado de agora
        agora = datetime(2026, 12, 1, 18, 0, tzinfo=timezone(timedelta(hours=-3)))
        with self.assertRaises(ValueError):
            pc.montar_previsao(serie, "SP", agora, None, None, None)
        p = pc.montar_previsao(serie, "SP", agora, None, None, None,
                               [hora_local(-3, 1, h) for h in range(9, 18)])
        self.assertEqual([d["data"] for d in p["dias"]], ["2026-12-01"])

    def test_hora_guardada_invalida_ou_de_outro_dia_nao_vale(self):
        serie = horaria(utc(3, 3), 48)
        agora = datetime(2026, 12, 2, 23, 40, tzinfo=timezone(timedelta(hours=-3)))
        ruins = [hora_local(-3, 1, 10), hora_local(-3, 2, 10, temperatura=float("nan")), None]
        with self.assertLogs(pc.log, "WARNING"):
            datas, _ = self.datas(serie, "SP", agora, ruins)
        self.assertEqual(datas[0], "2026-12-03")


if __name__ == "__main__":
    unittest.main()
