"""Testes determinísticos (sem rede, com respostas gravadas) + 1 rodada real opcional em pasta temporária
para os módulos `camadas_satelite.py`, `camadas_radar.py` e `camadas_avisos.py` (Contrato v3.4, fase B).

Uso:
    python coletor/testar_camadas_fontes.py              # 100% offline (rede bloqueada)
    python coletor/testar_camadas_fontes.py --com-rede   # offline + 1 rodada real em pasta temporária (nunca toca dados/)
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import http.client
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PASTA_COLETOR = Path(__file__).resolve().parent
if str(PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(PASTA_COLETOR))

import camadas_avisos as mod_avisos  # noqa: E402
import camadas_radar as mod_radar  # noqa: E402
import camadas_satelite as mod_sat  # noqa: E402
from io_atomico import FUSO_BRASIL, USER_AGENT_BASE, USER_AGENT_PADRAO, ler_json  # noqa: E402

_RE_ARQ_SAT = re.compile(r"^\d{8}T\d{4}Z\.jpg$")
_RE_ARQ_RAD = re.compile(r"^\d{8}T\d{4}Z\.png$")


def _fabricar_jpeg_sintetico(largura: int, altura: int, *, em_branco: bool = False) -> bytes:
    """Constrói um bitstream JPEG estruturalmente válido (SOI + APP0 + SOF0 + SOS + scan + EOI)."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0_corpo = struct.pack(">BHHB", 8, altura, largura, 1) + b"\x01\x11\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", len(sof0_corpo) + 2) + sof0_corpo
    sos_corpo = b"\x01\x01\x00\x00\x3f\x00"
    sos = b"\xff\xda" + struct.pack(">H", len(sos_corpo) + 2) + sos_corpo
    if em_branco:
        # Simula os ~1,7 KB de blocos idênticos que o GIBS devolve em horário não publicado
        scan = b"\xa2\x8a" * 700
    else:
        # Gera scan pseudo-aleatório determinístico de alta entropia sem byte 0xFF cru
        estado = 0x12345678
        buf = bytearray()
        for i in range(12000):
            estado = (1103515245 * estado + 12345 + i) & 0x7FFFFFFF
            b = (estado >> 16) & 0xFE  # evita 0xFF para não introduzir marcadores
            buf.append(b)
        scan = bytes(buf)
    return b"\xff\xd8" + app0 + sof0 + sos + scan + b"\xff\xd9"


def _fabricar_png_sintetico(largura: int, altura: int) -> bytes:
    """Constrói um PNG RGBA 8-bit mínimo válido com assinatura, IHDR, IDAT e IEND."""
    def _chunk(tipo: bytes, dados: bytes) -> bytes:
        crc = zlib.crc32(tipo + dados) & 0xFFFFFFFF
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", largura, altura, 8, 6, 0, 0, 0)
    # 1 linha filtrada mínima comprimida para não ocupar memória
    idat = zlib.compress(b"\x00" + b"\x00\x40\x80\x80" * 16, level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def testar_satelite_offline() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="teste_sat_"))
    try:
        # Horário cruzando a meia-noite UTC (21:25-03:00 de 30/11 = 00:25Z de 01/12):
        # janela de 3 h cobre [2026-11-30T21:25Z .. 2026-12-01T00:25Z], com lacuna real em 22:30Z
        agora = datetime(2026, 11, 30, 21, 25, 0, tzinfo=FUSO_BRASIL)
        xml_30 = (
            b"<Domains xmlns:ows='http://www.opengis.net/ows/1.1'>"
            b"<DimensionDomain><ows:Identifier>time</ows:Identifier>"
            b"<Domain>2026-11-30/2026-11-30T22:20:00Z/PT10M,2026-11-30T22:40:00Z/2026-11-30T23:50:00Z/PT10M</Domain>"
            b"<Size>2</Size></DimensionDomain></Domains>"
        )
        xml_01_vazio = (
            b"<Domains xmlns:ows='http://www.opengis.net/ows/1.1'>"
            b"<DimensionDomain><ows:Identifier>time</ows:Identifier>"
            b"<Domain>2026-12-01T00:00:00Z/2026-12-01T00:10:00Z/PT10M</Domain>"
            b"<Size>1</Size></DimensionDomain></Domains>"
        )

        jpeg_bom = _fabricar_jpeg_sintetico(972, 1024, em_branco=False)
        jpeg_branco = _fabricar_jpeg_sintetico(972, 1024, em_branco=True)
        chamadas_wms: list[str] = []

        def transporte_gravado(url: str, _timeout: float, _max_b: int) -> tuple[int, bytes, dict[str, str]]:
            if url.endswith("2026-11-30.xml"):
                return 200, xml_30, {"content-type": "text/xml"}
            if url.endswith("2026-12-01.xml"):
                return 200, xml_01_vazio, {"content-type": "text/xml"}
            if "REQUEST=GetMap" in url:
                chamadas_wms.append(url)
                # Simula 2026-12-01T00:10:00Z devolvendo 200 em branco apesar de listado no domínio
                if "2026-12-01T00%3A10%3A00Z" in url:
                    return 200, jpeg_branco, {"content-type": "image/jpeg"}
                return 200, jpeg_bom, {"content-type": "image/jpeg"}
            raise mod_sat.ErroFonteSatelite(f"URL inesperada: {url}")

        bloco = mod_sat.atualizar(tmp, agora, transporte=transporte_gravado)
        assert bloco["estado"] == "ok" and bloco["motivo"] is None, bloco
        assert bloco["bbox_3857"] == [-8237642, -4028802, -3784862, 669141]
        horarios_obtidos = [q["horario"] for q in bloco["quadros"]]
        # Lacuna 22:30Z não foi pedida, e 00:10Z em branco foi recusada!
        assert "2026-11-30T22:30:00Z" not in horarios_obtidos
        assert "2026-12-01T00:10:00Z" not in horarios_obtidos
        assert horarios_obtidos[0] == "2026-11-30T21:30:00Z"
        assert horarios_obtidos[-1] == "2026-12-01T00:00:00Z"
        assert len(horarios_obtidos) == 15
        for q in bloco["quadros"]:
            assert _RE_ARQ_SAT.match(q["arquivo"]), q
            assert (tmp / "satelite" / q["arquivo"]).is_file()
        assert not (tmp / "satelite" / "20261201T0010Z.jpg").exists(), "imagem em branco não pode ir ao disco"

        # 2ª execução no mesmo instante: só reconsulta o domínio; ZERO downloads repetidos dos JPEGs já salvos
        antes_wms = len(chamadas_wms)
        bloco2 = mod_sat.atualizar(tmp, agora, transporte=transporte_gravado)
        # O quadro 00:10Z (recusado por estar em branco) fica adiado por RECUSA_ADIA_SEG: nenhum pedido agora...
        assert len(chamadas_wms) - antes_wms == 0
        assert len(bloco2["quadros"]) == 15
        # ...e passado o adiamento é tentado de novo (relógio monotônico simulado)
        mono_orig = mod_sat.time.monotonic
        mod_sat.time.monotonic = lambda: mono_orig() + mod_sat.RECUSA_ADIA_SEG + 1
        try:
            mod_sat.atualizar(tmp, agora, transporte=transporte_gravado)
        finally:
            mod_sat.time.monotonic = mono_orig
        assert len(chamadas_wms) - antes_wms == 1

        # Rejeições diretas de assinatura, dimensão errada e teto de 5 MB
        for ruim in (
            b"nao eh jpeg",
            jpeg_bom[:-2],  # truncado sem EOI
            _fabricar_jpeg_sintetico(256, 256, em_branco=False),
            jpeg_branco,
            _fabricar_jpeg_sintetico(486, 512, em_branco=False),  # tamanho antigo não vale como novo
            b"\xff\xd8\xff" + (b"\x10" * (mod_sat.LIMITE_QUADRO_BYTES + 10)) + b"\xff\xd9",
        ):
            try:
                mod_sat.validar_jpeg_satelite(ruim)
            except mod_sat.ErroFonteSatelite:
                pass
            else:
                raise AssertionError("validar_jpeg_satelite aceitou entrada inválida")

        # Estado atrasado (> 60 min desde o último quadro disponível)
        agora_tarde = agora + timedelta(minutes=80)
        bloco_atr = mod_sat.atualizar(tmp, agora_tarde, transporte=transporte_gravado)
        assert bloco_atr["estado"] == "atrasado" and bloco_atr["motivo"], bloco_atr

        # Falha total de rede: mantém os quadros já gravados em disco sem levantar exceção
        def transporte_falho(_u: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            raise mod_sat.ErroFonteSatelite("timeout simulado no GIBS")

        bloco_rede_fora = mod_sat.atualizar(tmp, agora, transporte=transporte_falho)
        assert bloco_rede_fora["estado"] == "atrasado" and "timeout simulado" in str(bloco_rede_fora["motivo"])
        assert len(bloco_rede_fora["quadros"]) == 15

        # Erro de programação NÃO é engolido
        def transporte_bug(_u: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            raise TypeError("bug interno de programação")

        propagou = False
        try:
            mod_sat.atualizar(tmp, agora, transporte=transporte_bug)
        except TypeError:
            propagou = True
        assert propagou, "erro de programação foi engolido em camadas_satelite"

        return f"15 quadros 3h (lacuna 22:30Z e branco 00:10Z filtrados), reuso incremental e fallback OK"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def testar_satelite_transicao_972() -> str:
    """486x512 -> 972x1024: índice sem mistura, sem rajada, sem buraco, falha isolada."""
    agora = datetime(2026, 12, 1, 12, 0, 0, tzinfo=FUSO_BRASIL)  # 15:00Z; janela 12:00Z..15:00Z
    ini = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    instantes = [ini + timedelta(minutes=10 * i) for i in range(19)]  # 12:00Z .. 15:00Z
    xml = (
        b"<Domains xmlns:ows='http://www.opengis.net/ows/1.1'><DimensionDomain>"
        b"<ows:Identifier>time</ows:Identifier>"
        b"<Domain>2026-12-01T12:00:00Z/2026-12-01T15:00:00Z/PT10M</Domain></DimensionDomain></Domains>"
    )
    novo = _fabricar_jpeg_sintetico(972, 1024)
    velho = _fabricar_jpeg_sintetico(486, 512)
    nome = mod_sat.nome_arquivo_quadro
    pausa_orig = mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG
    mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = 0.0

    def dims(dados: bytes) -> tuple[int, int]:
        i = dados.index(bytes([0xFF, 0xC0]))
        altura, largura = struct.unpack(">HH", dados[i + 5 : i + 9])
        return largura, altura

    def transporte_de(pedidos: list[str], falhar: bool = False, corpo: bytes = novo):
        def t(url: str, _timeout: float, max_b: int) -> tuple[int, bytes, dict[str, str]]:
            if url.endswith(".xml"):
                return 200, xml, {"content-type": "text/xml"}
            assert "REQUEST=GetMap" in url
            pedidos.append(url)
            assert "WIDTH=972&HEIGHT=1024" in url, url  # nunca pede o tamanho antigo
            assert max_b == mod_sat.LIMITE_QUADRO_BYTES
            if falhar:
                raise mod_sat.ErroFonteSatelite("HTTP 503 simulado")
            return 200, corpo, {"content-type": "image/jpeg"}
        return t

    def tamanhos_do_indice(bloco: dict, pasta: Path) -> set[tuple[int, int]]:
        return {dims((pasta / "satelite" / q["arquivo"]).read_bytes()) for q in bloco["quadros"]}

    tmp = Path(tempfile.mkdtemp(prefix="teste_sat972_"))
    try:
        # escala igual em x e y (< 0,5 %) e proporção do tamanho antigo
        x = (mod_sat.BBOX_3857[2] - mod_sat.BBOX_3857[0]) / mod_sat.LARGURA_PX
        y = (mod_sat.BBOX_3857[3] - mod_sat.BBOX_3857[1]) / mod_sat.ALTURA_PX
        assert abs(x - y) / x < 0.005, (x, y)
        assert mod_sat.LARGURA_PX * 512 == mod_sat.ALTURA_PX * 486

        # --- 1. partida sem nada em disco: preenche a janela inteira de uma vez (19 horários)
        a = tmp / "a"
        pedidos: list[str] = []
        b0 = mod_sat.atualizar(a, agora, transporte=transporte_de(pedidos))
        assert len(b0["quadros"]) == 19 and len(pedidos) == 19 and b0["estado"] == "ok", (len(pedidos), b0["estado"])
        assert not (a / "satelite_hd").exists()
        pedidos.clear()
        mod_sat.atualizar(a, agora, transporte=transporte_de(pedidos))
        assert pedidos == [], "com tudo novo em disco não há download"

        # --- 2. transição: 19 antigos em disco -> 3 pedidos por passada, índice nunca mistura
        d = tmp / "d"
        (d / "satelite").mkdir(parents=True)
        for inst in instantes:
            (d / "satelite" / nome(inst)).write_bytes(velho)
        trilha = []
        for passada in range(1, 9):
            pedidos = []
            bl = mod_sat.atualizar(d, agora, transporte=transporte_de(pedidos))
            tams = tamanhos_do_indice(bl, d)
            assert len(tams) == 1, f"passada {passada}: índice mistura tamanhos {tams}"
            assert len(pedidos) <= mod_sat.MAX_BAIXAR_POR_PASSADA
            assert len(bl["quadros"]) >= 9 and bl["estado"] == "ok", (passada, len(bl["quadros"]), bl["estado"])
            horarios = [q["horario"] for q in bl["quadros"]]
            # sem buraco: os horários publicados são contíguos (passo de 10 min)
            passos = {(datetime.fromisoformat(h2.replace("Z", "+00:00")) - datetime.fromisoformat(h1.replace("Z", "+00:00"))).seconds
                      for h1, h2 in zip(horarios, horarios[1:])}
            assert passos <= {600}, (passada, passos)
            trilha.append((passada, len(pedidos), len(bl["quadros"]), "novo" if tams == {(972, 1024)} else "antigo"))
        # 3 passadas x 3 = 9 novos em espera -> promovidos na 3ª; depois completa 3 por vez
        assert [t[3] for t in trilha[:2]] == ["antigo", "antigo"], trilha
        assert trilha[2][3] == "novo" and trilha[2][2] == 9, trilha
        assert trilha[-1][2] == 19 and trilha[-1][3] == "novo", trilha
        assert not (d / "satelite_hd").exists()
        for inst in instantes:
            assert (d / "satelite" / nome(inst)).read_bytes() == novo

        # --- 3. falha de rede na transição: índice antigo intacto, sem exceção, sem buraco
        f = tmp / "f"
        (f / "satelite").mkdir(parents=True)
        for inst in instantes:
            (f / "satelite" / nome(inst)).write_bytes(velho)
        pedidos = []
        bf = mod_sat.atualizar(f, agora, transporte=transporte_de(pedidos, falhar=True))
        assert len(bf["quadros"]) == 19 and tamanhos_do_indice(bf, f) == {(486, 512)} and bf["estado"] == "ok"
        assert len(pedidos) == 3, "falhas não viram rajada"

        # --- 4. orçamento de tempo da passada
        g = tmp / "g"
        (g / "satelite").mkdir(parents=True)
        for inst in instantes:
            (g / "satelite" / nome(inst)).write_bytes(velho)
        orig_orc = mod_sat.ORCAMENTO_PASSADA_SEG
        mod_sat.ORCAMENTO_PASSADA_SEG = -1.0
        try:
            pedidos = []
            mod_sat.atualizar(g, agora, transporte=transporte_de(pedidos))
            assert len(pedidos) == 1, pedidos
        finally:
            mod_sat.ORCAMENTO_PASSADA_SEG = orig_orc

        # --- 5. quadro acima do teto e quadro antigo devolvido pelo GIBS são recusados e não derrubam
        h = tmp / "h"
        gordo = b"\xff\xd8\xff" + b"\x10" * (mod_sat.LIMITE_QUADRO_BYTES + 10) + b"\xff\xd9"
        bh = mod_sat.atualizar(h, agora, transporte=transporte_de([], corpo=gordo))
        assert bh["estado"] == "indisponivel" and bh["quadros"] == []
        bh2 = mod_sat.atualizar(h, agora, transporte=transporte_de([], corpo=velho))
        assert bh2["estado"] == "indisponivel" and bh2["quadros"] == []

        # --- 6. disco de transição indisponível (satelite_hd é um arquivo): mantém antigos, sem exceção
        k = tmp / "k"
        (k / "satelite").mkdir(parents=True)
        for inst in instantes:
            (k / "satelite" / nome(inst)).write_bytes(velho)
        (k / "satelite_hd").write_bytes(b"x")
        bk = mod_sat.atualizar(k, agora, transporte=transporte_de([]))
        assert len(bk["quadros"]) == 19 and tamanhos_do_indice(bk, k) == {(486, 512)}

        # --- 7. domínio fora do ar com pasta mista: o índice de fallback não mistura
        m = tmp / "m"
        (m / "satelite").mkdir(parents=True)
        for i, inst in enumerate(instantes):
            (m / "satelite" / nome(inst)).write_bytes(novo if i % 2 else velho)

        def fora(_u: str, _t: float, _mb: int) -> tuple[int, bytes, dict[str, str]]:
            raise mod_sat.ErroFonteSatelite("timeout simulado")

        bm = mod_sat.atualizar(m, agora, transporte=fora)
        assert len(tamanhos_do_indice(bm, m)) == 1 and bm["estado"] == "atrasado"

        return ("; ".join(f"p{p}: {n} pedidos, {q} quadros {t}" for p, n, q, t in trilha[:4])
                + " ... 19 novos; sem mistura nem rajada")
    finally:
        mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = pausa_orig
        shutil.rmtree(tmp, ignore_errors=True)


def testar_satelite_recusas_saem_com_a_janela() -> str:
    """`_recusas` só guarda horários que ainda estão na janela: sem poda, crescia sem limite."""
    pausa_orig = mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG
    baixar_orig = mod_sat._baixar_quadro
    mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = 0.0
    mod_sat.limpar_recusas_satelite()

    def recusa(inst: datetime, destino: Path, fn_http: Any) -> None:
        raise mod_sat.QuadroRecusado("em branco")

    mod_sat._baixar_quadro = recusa
    try:
        base = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            for passo in range(144):  # um dia de passadas, janela de 18 quadros deslizando 10 min
                fim = base + timedelta(minutes=10 * passo)
                janela = [fim - timedelta(minutes=10 * k) for k in range(18)]
                with contextlib.redirect_stderr(io.StringIO()):
                    mod_sat._baixar_faltantes(janela, Path(tmp), None, 12, [])
            assert len(mod_sat._recusas) <= 18, len(mod_sat._recusas)
            return f"após 144 passadas _recusas tem {len(mod_sat._recusas)} entradas (janela de 18) OK"
    finally:
        mod_sat._baixar_quadro = baixar_orig
        mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = pausa_orig
        mod_sat.limpar_recusas_satelite()


def testar_satelite_branco_no_topo_e_timeout() -> str:
    """Horários recentes em branco não podem gastar as vagas; timeout do domínio não perde quadros em espera."""
    agora = datetime(2026, 12, 1, 12, 0, 0, tzinfo=FUSO_BRASIL)  # 15:00Z; janela 12:00Z..15:00Z (19 horários)
    ini = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    instantes = [ini + timedelta(minutes=10 * i) for i in range(19)]
    xml = (
        b"<Domains xmlns:ows='http://www.opengis.net/ows/1.1'><DimensionDomain>"
        b"<ows:Identifier>time</ows:Identifier>"
        b"<Domain>2026-12-01T12:00:00Z/2026-12-01T15:00:00Z/PT10M</Domain></DimensionDomain></Domains>"
    )
    novo = _fabricar_jpeg_sintetico(972, 1024)
    branco = _fabricar_jpeg_sintetico(972, 1024, em_branco=True)
    velho = _fabricar_jpeg_sintetico(486, 512)
    nome = mod_sat.nome_arquivo_quadro
    pausa_orig = mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG
    mono_orig = mod_sat.time.monotonic
    relogio = [1000.0]
    mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = 0.0
    mod_sat.time.monotonic = lambda: relogio[0]
    mod_sat.limpar_recusas_satelite()

    def preparar(pasta: Path) -> None:
        (pasta / "satelite").mkdir(parents=True)
        for inst in instantes:
            (pasta / "satelite" / nome(inst)).write_bytes(velho)

    def transporte_de(pedidos: list[datetime], k_brancos: int):
        brancos = {nome(i) for i in instantes[len(instantes) - k_brancos:]} if k_brancos else set()

        def t(url: str, _timeout: float, _max_b: int) -> tuple[int, bytes, dict[str, str]]:
            if url.endswith(".xml"):
                return 200, xml, {"content-type": "text/xml"}
            inst = next(i for i in instantes if i.strftime("%Y-%m-%dT%H%%3A%M%%3A00Z") in url)
            pedidos.append(inst)
            return 200, (branco if nome(inst) in brancos else novo), {"content-type": "image/jpeg"}
        return t

    tmp = Path(tempfile.mkdtemp(prefix="teste_sat_branco_"))
    err = io.StringIO()
    try:
        resumo = []
        for k in (0, 2, 3, 4, 5):
            pasta = tmp / f"k{k}"
            preparar(pasta)
            relogio[0] += 10_000  # nada de recusa herdada de outro cenário (e pastas diferentes)
            passadas = 0
            for passadas in range(1, 13):
                pedidos: list[datetime] = []
                with contextlib.redirect_stderr(err):
                    bl = mod_sat.atualizar(pasta, agora, transporte=transporte_de(pedidos, k))
                uteis = [i for i in pedidos if i not in {x for x in instantes[len(instantes) - k:]}] if k else pedidos
                assert len(uteis) <= mod_sat.MAX_BAIXAR_POR_PASSADA, (k, passadas, len(uteis))
                assert len(pedidos) <= mod_sat.MAX_TENTATIVAS_POR_PASSADA, (k, passadas, len(pedidos))
                # nunca repete um horário em branco dentro do adiamento de 15 min
                relogio[0] += 600  # próxima passada, 10 min depois
                promovido = (pasta / "satelite" / nome(instantes[0])).read_bytes() == novo or any(
                    (pasta / "satelite" / q["arquivo"]).read_bytes() == novo for q in bl["quadros"])
                if promovido:
                    break
            n_hd = len(list((pasta / "satelite").glob("*.jpg")))
            assert promovido, f"k={k}: não chegou aos 9 em 12 passadas"
            if k <= 4:
                assert passadas <= 4, (k, passadas)
            assert len(bl["quadros"]) >= 9, (k, len(bl["quadros"]))
            assert not any(
                (pasta / "satelite" / q["arquivo"]).read_bytes() != novo for q in bl["quadros"]), "mistura de tamanhos"
            resumo.append((k, passadas, len(bl["quadros"])))
        # sem recusa: baseline de 3 passadas
        assert dict((k, p) for k, p, _ in resumo)[0] == 3, resumo

        # Recusa recente adia o horário (sem rajada): 2ª passada imediata não repete os brancos
        pasta = tmp / "adia"
        preparar(pasta)
        relogio[0] += 10_000
        p1: list[datetime] = []
        with contextlib.redirect_stderr(err):
            mod_sat.atualizar(pasta, agora, transporte=transporte_de(p1, 4))
        recentes = set(instantes[-4:])
        assert recentes <= set(p1) and len(p1) == 6, p1
        p2: list[datetime] = []
        with contextlib.redirect_stderr(err):
            mod_sat.atualizar(pasta, agora, transporte=transporte_de(p2, 4))
        assert not (recentes & set(p2)), "horário em branco repetido dentro do adiamento"
        relogio[0] += mod_sat.RECUSA_ADIA_SEG + 1
        p3: list[datetime] = []
        with contextlib.redirect_stderr(err):
            mod_sat.atualizar(pasta, agora, transporte=transporte_de(p3, 4))
        assert recentes <= set(p3), "passado o adiamento deve tentar de novo"

        # Timeout do domínio e de um GetMap com quadros em espera: nada é apagado ou refeito
        pasta = tmp / "timeout"
        preparar(pasta)
        relogio[0] += 10_000
        p4: list[datetime] = []
        for _ in range(2):  # 2 passadas x 3 = 6 em espera em satelite_hd
            with contextlib.redirect_stderr(err):
                mod_sat.atualizar(pasta, agora, transporte=transporte_de(p4, 0))
            relogio[0] += 600
        hd = pasta / "satelite_hd"
        antes = {f.name: f.read_bytes() for f in hd.glob("*.jpg")}
        assert len(antes) == 6, sorted(antes)

        def dominio_timeout(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            raise mod_sat.ErroFonteSatelite("timeout simulado no domínio do GIBS")

        with contextlib.redirect_stderr(err):
            bt = mod_sat.atualizar(pasta, agora, transporte=dominio_timeout)
        assert bt["estado"] == "atrasado" and len(bt["quadros"]) == 19, bt["estado"]
        assert {f.name: f.read_bytes() for f in hd.glob("*.jpg")} == antes, "timeout do domínio mexeu em satelite_hd"
        assert all((pasta / "satelite" / nome(i)).read_bytes() == velho for i in instantes)

        def getmap_timeout(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            if url.endswith(".xml"):
                return 200, xml, {"content-type": "text/xml"}
            raise mod_sat.ErroFonteSatelite("timeout simulado no GetMap")

        with contextlib.redirect_stderr(err):
            mod_sat.atualizar(pasta, agora, transporte=getmap_timeout)
        assert {f.name: f.read_bytes() for f in hd.glob("*.jpg")} == antes, "timeout de GetMap apagou quadros em espera"
        # passada seguinte, rede ok: aproveita os 6 em espera e só baixa o que falta (3 -> 9 e promove)
        p5: list[datetime] = []
        with contextlib.redirect_stderr(err):
            bf = mod_sat.atualizar(pasta, agora, transporte=transporte_de(p5, 0))
        assert len(p5) == 3 and not set(p5) & {i for i in instantes if nome(i) in antes}, p5
        assert len(bf["quadros"]) == 9 and not hd.exists()
        return "passadas até os 9 (10 min entre elas): " + ", ".join(
            f"{k} em branco -> {p}" for k, p, _ in resumo) + "; timeout preserva 6 em espera OK"
    finally:
        mod_sat.time.monotonic = mono_orig
        mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = pausa_orig
        mod_sat.limpar_recusas_satelite()
        shutil.rmtree(tmp, ignore_errors=True)


def testar_radar_offline() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="teste_rad_"))
    try:
        # 1. Prova matemática de BBOX EPSG:3857 e cobertura integral do Brasil
        bbox = mod_radar.calcular_bbox_3857_quadro(-14.0, -54.0, 3)
        largura_medida = bbox[2] - bbox[0]
        altura_medida = bbox[3] - bbox[1]
        largura_teorica = 40075016.69 / 8.0
        assert abs(largura_medida - largura_teorica) < 0.05, (largura_medida, largura_teorica)
        assert abs(altura_medida - largura_teorica) < 0.05
        graus = mod_radar.bbox_3857_para_graus(bbox)
        assert graus[0] <= -73.99 and graus[1] <= -33.75 and graus[2] >= -32.40 and graus[3] >= 5.27, graus
        assert mod_radar.quadro_cobre_brasil(bbox)

        # 2. Validação estrita de host e path
        assert mod_radar.validar_host_rainviewer("https://tilecache.rainviewer.com") == "https://tilecache.rainviewer.com"
        for host_ruim in (
            "http://tilecache.rainviewer.com",         # sem HTTPS
            "https://atacante.exemplo.com",            # host estranho
            "https://user:pass@tilecache.rainviewer.com",
            "https://tilecache.rainviewer.com:8443",
            "https://tilecache.rainviewer.com/extra",
            "",
            None,
        ):
            try:
                mod_radar.validar_host_rainviewer(host_ruim)
            except mod_radar.ErroFonteRadar:
                pass
            else:
                raise AssertionError(f"aceitou host inválido: {host_ruim!r}")

        for path_ruim in ("/v2/radar/../../etc/passwd", "http://evil/x", "/v2/satellite/abc", "/v2/radar/a?b=1", ""):
            try:
                mod_radar.validar_path_rainviewer(path_ruim)
            except mod_radar.ErroFonteRadar:
                pass
            else:
                raise AssertionError(f"aceitou path inválido: {path_ruim!r}")

        # 3. Limitador de 100 req/min (folga em 90/min)
        relogio_sim = [0.0]
        lim = mod_radar.LimitadorRainViewer(
            teto_por_minuto=90,
            janela_seg=60.0,
            relogio_mono=lambda: relogio_sim[0],
            dormir=lambda s: relogio_sim.__setitem__(0, relogio_sim[0] + s),
        )
        tempos_req: list[float] = []
        for _ in range(120):
            lim.adquirir()
            tempos_req.append(relogio_sim[0])
        pico_60s = max(sum(1 for t in tempos_req if t0 <= t < t0 + 60.0) for t0 in tempos_req)
        assert pico_60s <= 90 and tempos_req[-1] >= 60.0, (pico_60s, tempos_req[-1])

        # 4. Fluxo completo de `atualizar` com respostas gravadas
        agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)
        ts_agora = int(agora.timestamp())
        # 1 quadro antigo (> 2h, deve sair) + 3 quadros dentro das últimas 2 h
        meta_rv = {
            "version": "2.0",
            "generated": ts_agora,
            "host": "https://tilecache.rainviewer.com",
            "radar": {
                "past": [
                    {"time": ts_agora - 8400, "path": "/v2/radar/antigo0001"},
                    {"time": ts_agora - 1800, "path": "/v2/radar/quadro0001"},
                    {"time": ts_agora - 1200, "path": "/v2/radar/quadro0002"},
                    {"time": ts_agora - 600, "path": "/v2/radar/quadro0003"},
                ],
                "nowcast": [],
            },
        }
        png_ok = _fabricar_png_sintetico(512, 512)
        png_256 = _fabricar_png_sintetico(256, 256)
        urls_pedidas: list[str] = []

        def transporte_rv(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            urls_pedidas.append(url)
            if url == mod_radar.URL_WEATHER_MAPS:
                return 200, json.dumps(meta_rv).encode("utf-8"), {"content-type": "application/json"}
            if url.endswith(mod_radar.CAMINHO_COBERTURA_NACIONAL) or url.endswith(mod_radar.SUFIXO_QUADRO_NACIONAL):
                return 200, png_ok, {"content-type": "image/png"}
            raise mod_radar.ErroFonteRadar(f"URL inesperada: {url}")

        bloco = mod_radar.atualizar(
            tmp, agora, transporte=transporte_rv, limitador=mod_radar.LimitadorRainViewer()
        )
        assert bloco["estado"] == "ok" and bloco["motivo"] is None, bloco
        assert bloco["cobertura"] == "cobertura.png" and (tmp / "radar" / "cobertura.png").is_file()
        assert len(bloco["quadros"]) == 3
        for q in bloco["quadros"]:
            assert _RE_ARQ_RAD.match(q["arquivo"])
            assert (tmp / "radar" / q["arquivo"]).is_file()

        # Reexecução: apenas weather-maps.json é consultado; cobertura.png e os 3 PNGs são reaproveitados!
        n_antes = len(urls_pedidas)
        bloco_reuso = mod_radar.atualizar(
            tmp, agora, transporte=transporte_rv, limitador=mod_radar.LimitadorRainViewer()
        )
        assert len(urls_pedidas) - n_antes == 1 and len(bloco_reuso["quadros"]) == 3

        # Rejeição de PNG inválido / dimensão 256x256
        for png_ruim in (b"invalido", png_256, png_ok[:-4]):
            try:
                mod_radar.validar_png_radar(png_ruim)
            except mod_radar.ErroFonteRadar:
                pass
            else:
                raise AssertionError("aceitou PNG inválido")

        # Falha de host malicioso no JSON: preserva os 3 quadros anteriores sem apagar e relata motivo
        def transporte_host_malicioso(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            if url == mod_radar.URL_WEATHER_MAPS:
                mau = {**meta_rv, "host": "http://malicioso.exemplo.org"}
                return 200, json.dumps(mau).encode("utf-8"), {"content-type": "application/json"}
            raise AssertionError("não deveria requisitar tiles de host recusado")

        bloco_mau = mod_radar.atualizar(
            tmp, agora, transporte=transporte_host_malicioso, limitador=mod_radar.LimitadorRainViewer()
        )
        assert bloco_mau["estado"] == "atrasado" and "segurança" in str(bloco_mau["motivo"])
        assert len(bloco_mau["quadros"]) == 3

        return f"bbox_3857={bbox} ({graus} cobre BR), host/path validados, limitador <=90/min e cache OK"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def testar_avisos_offline() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="teste_avi_"))
    try:
        agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)  # 2026-12-01T00:20:00Z
        ts_agora = int(agora.timestamp())

        inmet_gravado = {
            "hoje": [
                # Vigente até 22:00-03:00 (= 01:00Z de 01/12 > 00:20Z!): prova que o fuso -03:00 evita falso vencimento!
                {
                    "id": 56544,
                    "codigo": "urn:oid:2.49.0.0.76.0.2026.28786.1",
                    "data_inicio": "2026-11-30T00:00:00.000Z",
                    "hora_inicio": "09:00",
                    "data_fim": "2026-11-30T00:00:00.000Z",
                    "hora_fim": "22:00",
                    "inicio": "2026-11-30 09:00",
                    "fim": "2026-11-30 22:00",
                    "encerrado": False,
                    "descricao": "Tempestade",
                    "severidade": "Perigo Potencial",
                    "riscos": ["Chuva forte em São Paulo e Ceará, rajadas de até 60 km/h."],
                    "geocodes": "3550308,2304400",
                    "poligono": json.dumps({
                        "type": "Polygon",
                        "coordinates": [[[-46.8, -23.4], [-46.3, -23.4], [-46.3, -23.8], [-46.8, -23.4]]],
                    }),
                },
                # Já vencido às 18:00-03:00 -> deve ser descartado!
                {
                    "id": 56500,
                    "codigo": "urn:oid:2.49.0.0.76.0.2026.28700.1",
                    "inicio": "2026-11-30 08:00",
                    "fim": "2026-11-30 18:00",
                    "encerrado": False,
                    "descricao": "Chuvas Intensas",
                    "severidade": "Perigo",
                    "riscos": ["Aviso antigo."],
                    "geocodes": "3106200",
                    "poligono": None,
                },
            ],
            "futuro": [
                # Polígono corrompido -> aviso entra com `poligono: None`, sem derrubar os demais
                {
                    "id": 56555,
                    "codigo": "urn:oid:2.49.0.0.76.0.2026.28799.1",
                    "inicio": "2026-12-01 08:00",
                    "fim": "2026-12-01 20:00",
                    "encerrado": False,
                    "descricao": "Baixa Umidade",
                    "severidade": "Perigo Potencial",
                    "riscos": [],
                    "instrucoes": ["Beba bastante líquido."],
                    "municipios": "Brasília - DF (5300108)",
                    "poligono": "{\"type\":\"Polygon\",\"coordinates\":[[[999,999]]]}",
                }
            ],
        }

        sigmet_gravado = [
            # 1. SIGMET brasileiro estacionário (STNR) -> movimento DEVE ser None
            {
                "icaoId": "SBGL",
                "firId": "SBAZ",
                "seriesId": "113",
                "validTimeFrom": ts_agora - 1800,
                "validTimeTo": ts_agora + 7200,
                "hazard": "TS",
                "qualifier": "EMBD",
                "geom": "AREA",
                "coords": [
                    {"lon": -50.4, "lat": -10.4},
                    {"lon": -48.9, "lat": -4.3},
                    {"lon": -47.5, "lat": -8.0},
                ],  # anel aberto de 3 vértices: deve fechar sozinho e validar
                "dir": "-",
                "spd": "0",
                "rawSigmet": "SBAZ SIGMET 113 VALID 302330/010330 SBAZ - SBAZ AMAZONICA FIR EMBD TS FCST TOP FL420 STNR NC=",
            },
            # 2. SIGMET brasileiro com MOV explícito (`MOV E 20KT` -> 90°, 37 km/h)
            {
                "icaoId": "SBGL",
                "firId": "SBCW",
                "seriesId": "65",
                "validTimeFrom": ts_agora - 900,
                "validTimeTo": ts_agora + 5400,
                "hazard": "TS",
                "qualifier": "FRQ",
                "geom": "AREA",
                "coords": [
                    {"lon": -49.5, "lat": -25.5},
                    {"lon": -48.0, "lat": -25.5},
                    {"lon": -48.0, "lat": -24.0},
                    {"lon": -49.5, "lat": -25.5},
                ],
                "dir": "E",
                "spd": "20",
                "rawSigmet": "SBCW SIGMET 65 VALID 010000/010200 SBCW - SBCW CURITIBA FIR FRQ TS OBS TOP FL400 MOV E 20KT NC=",
            },
            # 3. SIGMET vencido -> deve sair
            {
                "icaoId": "SBGL",
                "firId": "SBBS",
                "seriesId": "12",
                "validTimeFrom": ts_agora - 14400,
                "validTimeTo": ts_agora - 60,
                "hazard": "TS",
                "qualifier": "OBSC",
                "coords": [],
                "rawSigmet": "SBBS SIGMET 12 ...",
            },
            # 4. SIGMET estrangeiro (Guayaquil SEFG) -> fora do Brasil, deve sair
            {
                "icaoId": "SEQU",
                "firId": "SEFG",
                "seriesId": "A3",
                "validTimeFrom": ts_agora - 600,
                "validTimeTo": ts_agora + 7200,
                "hazard": "VA",
                "qualifier": "ERUPTION",
                "coords": [],
                "rawSigmet": "SEFG SIGMET A3 ...",
            },
        ]

        falhar_inmet = [True]
        falhar_sigmet = [True]

        def transporte_av(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
            if "inmet.gov.br" in url:
                if falhar_inmet[0]:
                    raise mod_avisos.ErroFonteAvisos("HTTP 503 INMET fora do ar")
                gz = gzip.compress(json.dumps(inmet_gravado, ensure_ascii=False).encode("utf-8"))
                return 200, gz, {"content-type": "application/json", "content-encoding": "gzip"}
            if "aviationweather.gov" in url:
                if falhar_sigmet[0]:
                    raise mod_avisos.ErroFonteAvisos("timeout no ISIGMET")
                return 200, json.dumps(sigmet_gravado, ensure_ascii=False).encode("utf-8"), {"content-type": "application/json"}
            raise mod_avisos.ErroFonteAvisos(f"URL inesperada: {url}")

        # 0. Nunca houve consulta que deu certo -> total = None (null), atualizado_em = None, sem criar avisos.json!
        bloco_frio = mod_avisos.atualizar(tmp, agora, transporte=transporte_av)
        assert bloco_frio["estado"] == "indisponivel", bloco_frio
        assert bloco_frio["total"] is None and bloco_frio["atualizado_em"] is None, bloco_frio
        assert "INMET" in str(bloco_frio["motivo"]) and "SIGMET" in str(bloco_frio["motivo"])
        assert not (tmp / "avisos.json").exists(), "sem consulta válida avisos.json não deve existir (rota devolve 404)"

        # Consulta válida com zero avisos -> total = 0 (distinto de None!)
        bloco_zero = mod_avisos.atualizar(
            tmp,
            agora,
            transporte=lambda u, _t, _m: (
                (200, b'{"hoje":[],"futuro":[]}', {"content-type": "application/json"})
                if "inmet" in u
                else (200, b"[]", {"content-type": "application/json"})
            ),
        )
        assert bloco_zero["estado"] == "ok" and bloco_zero["motivo"] is None and bloco_zero["total"] == 0

        # Limpa arquivo e memória para testar carga normal com 4 avisos vigentes (2 INMET + 2 SIGMET)
        (tmp / "avisos.json").unlink()
        mod_avisos.limpar_estado_memoria_avisos()
        falhar_inmet[0] = False
        falhar_sigmet[0] = False

        bloco = mod_avisos.atualizar(tmp, agora, transporte=transporte_av)
        assert bloco["estado"] == "ok" and bloco["motivo"] is None and bloco["total"] == 4, bloco
        assert mod_avisos.INTERVALO_CONSULTA_SEG == 20 * 60
        assert mod_avisos.LIMITE_ATRASO_CONSULTA_SEG == 45 * 60
        assert not mod_avisos.consulta_atrasada(bloco["atualizado_em"], agora + timedelta(minutes=20))
        assert not mod_avisos.consulta_atrasada(bloco["atualizado_em"], agora + timedelta(minutes=45))
        assert mod_avisos.consulta_atrasada(bloco["atualizado_em"], agora + timedelta(minutes=46))

        doc = ler_json(tmp / "avisos.json")
        itens = {it["id"]: it for it in doc["itens"]}
        assert len(itens) == 4

        av_sp = itens["urn:oid:2.49.0.0.76.0.2026.28786.1"]
        assert av_sp["fonte"] == "inmet"
        assert av_sp["evento"] == "Tempestade" and av_sp["severidade"] == "Perigo Potencial"
        assert "São Paulo e Ceará" in av_sp["descricao"]
        assert av_sp["inicio"] == "2026-11-30T09:00:00-03:00"
        assert av_sp["fim"] == "2026-11-30T22:00:00-03:00"
        assert av_sp["municipios"] == ["3550308", "2304400"]
        assert av_sp["poligono"]["type"] == "Polygon"
        assert av_sp["movimento"] is None

        av_df = itens["urn:oid:2.49.0.0.76.0.2026.28799.1"]
        assert av_df["municipios"] == ["5300108"] and av_df["poligono"] is None

        sig_stnr = next(v for k, v in itens.items() if k.startswith("sigmet:SBAZ:113:"))
        assert sig_stnr["movimento"] is None, "STNR jamais pode virar movimento"
        assert sig_stnr["poligono"]["coordinates"][0][0] == sig_stnr["poligono"]["coordinates"][0][-1]

        sig_mov = next(v for k, v in itens.items() if k.startswith("sigmet:SBCW:65:"))
        assert sig_mov["movimento"] == {"direcao_graus": 90, "velocidade_kmh": 37}, sig_mov["movimento"]

        # Falha parcial A: INMET cai -> mantém os 2 do INMET vigentes, atualiza os 2 do SIGMET e o motivo cita INMET!
        falhar_inmet[0] = True
        falhar_sigmet[0] = False
        bloco_parcial = mod_avisos.atualizar(tmp, agora + timedelta(minutes=20), transporte=transporte_av)
        assert bloco_parcial["estado"] == "atrasado"
        assert "INMET" in str(bloco_parcial["motivo"])
        assert bloco_parcial["total"] == 4
        doc_p = ler_json(tmp / "avisos.json")
        assert sum(1 for x in doc_p["itens"] if x["fonte"] == "inmet") == 2
        assert sum(1 for x in doc_p["itens"] if x["fonte"] == "sigmet") == 2

        # Falha parcial B: SIGMET cai e INMET volta -> atualiza INMET, mantém os 2 do SIGMET vigentes e o motivo cita SIGMET!
        falhar_inmet[0] = False
        falhar_sigmet[0] = True
        bloco_parcial_sig = mod_avisos.atualizar(tmp, agora + timedelta(minutes=25), transporte=transporte_av)
        assert bloco_parcial_sig["estado"] == "atrasado"
        assert "SIGMET" in str(bloco_parcial_sig["motivo"])
        assert bloco_parcial_sig["total"] == 4

        # Passando de 45 min da última consulta completa (21:20 -> 22:06 = 46 min > 45 min; o aviso das 22:00-03:00 já venceu -> sobram 3)
        (tmp / "parcial").mkdir(exist_ok=True)
        (tmp / "parcial" / "avisos.json").write_text(json.dumps(bloco), encoding="utf-8")
        falhar_inmet[0] = True
        falhar_sigmet[0] = False
        bloco_exp = mod_avisos.atualizar(tmp, agora + timedelta(minutes=46), transporte=transporte_av)
        assert bloco_exp["estado"] == "atrasado" and "> 45 min" in str(bloco_exp["motivo"]), bloco_exp
        assert bloco_exp["total"] == 3

        # Também confere integração com camadas.publicar_bloco / validar_bloco aos 20 min vs 46 min
        try:
            import camadas as mod_integrador
            b_ok = mod_integrador.validar_bloco("avisos", bloco, tmp)
            assert mod_integrador.publicar_bloco("avisos", b_ok, agora + timedelta(minutes=20))["estado"] == "ok"
            pub_46 = mod_integrador.publicar_bloco("avisos", b_ok, agora + timedelta(minutes=46))
            assert pub_46["estado"] == "atrasado" and "45 min" in str(pub_46["motivo"])
            b_frio = mod_integrador.validar_bloco("avisos", bloco_frio, tmp)
            assert b_frio["total"] is None and b_frio["estado"] == "indisponivel"
        except ModuleNotFoundError:
            pass

        # Proteção contra payload gzip > 5 MB descompactado
        bomba_gz = gzip.compress(b" " * (mod_avisos.LIMITE_DOWNLOAD_BYTES + 4096))
        recusou_5mb = False
        try:
            mod_avisos.baixar_json_limitado(
                "https://exemplo.teste/grande.json",
                transporte=lambda _u, _t, _m: (200, bomba_gz, {"content-encoding": "gzip"}),
            )
        except mod_avisos.ErroFonteAvisos as exc:
            recusou_5mb = "excedeu" in str(exc)
        assert recusou_5mb, "deveria recusar gzip descompactado acima de 5 MB"

        return "INMET (-03:00, acentos, geocodes, polígonos) + SIGMET (FIR SB*, MOV 90°/37 km/h vs STNR=null) + falha parcial + limite 5 MB OK"
    finally:
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)


def testar_revisao_1_esquema_inmet() -> str:
    """Item 1: objeto INMET sem chaves conhecidas ou com 100% dos itens inválidos por formato levanta ErroFonteAvisos."""
    agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)
    agora_utc = agora.astimezone(timezone.utc)

    # 1a. Objeto sem hoje/futuro/ativos ou com tipo errado -> ErroFonteAvisos (jamais vira "sem avisos")
    for payload_mudanca_esquema in (
        {},
        {"avisos_v2": []},
        {"status": "ok", "dados": [{"id": 1}]},
        {"hoje": "nenhum"},
        {"hoje": None, "futuro": None},
        {"ativos": {"id": 1}},
    ):
        levantou = False
        try:
            mod_avisos.normalizar_avisos_inmet(payload_mudanca_esquema, agora_utc)
        except mod_avisos.ErroFonteAvisos:
            levantou = True
        assert levantou, f"deveria falhar como erro de fonte para {payload_mudanca_esquema!r}"

    # 1b. Chave conhecida presente e vazia -> lista vazia válida ("sem avisos")
    assert mod_avisos.normalizar_avisos_inmet({"hoje": []}, agora_utc) == []
    assert mod_avisos.normalizar_avisos_inmet({"hoje": [], "futuro": []}, agora_utc) == []
    assert mod_avisos.normalizar_avisos_inmet({"ativos": []}, agora_utc) == []

    # 1c. Itens presentes e TODOS recusados por formato -> ErroFonteAvisos
    buf_err = io.StringIO()
    with contextlib.redirect_stderr(buf_err):
        for payload_formato_ruim in (
            {"hoje": ["texto_solto", 123]},
            {"hoje": [{"sem_identificador": True, "fim": "2026-12-01 12:00"}]},
            {"hoje": [{"id": 10, "inicio": "data-invalida", "fim": "outra-invalida"}]},
            {"hoje": [{"id": 11}, {"codigo": "urn:1", "fim": "2026-99-99 99:00"}]},
        ):
            levantou = False
            try:
                mod_avisos.normalizar_avisos_inmet(payload_formato_ruim, agora_utc)
            except mod_avisos.ErroFonteAvisos:
                levantou = True
            assert levantou, f"todos recusados por formato deveria levantar ErroFonteAvisos: {payload_formato_ruim!r}"
    assert "[avisos]" in buf_err.getvalue()

    # 1d. Itens presentes, porém todos vencidos ou encerrados -> válido `[]` (NÃO é erro de formato)
    so_vencidos = {
        "hoje": [
            {"id": 1, "inicio": "2026-11-30 08:00", "fim": "2026-11-30 18:00", "encerrado": False},
            {"id": 2, "inicio": "2026-11-30 10:00", "fim": "2026-12-01 10:00", "encerrado": True},
        ]
    }
    assert mod_avisos.normalizar_avisos_inmet(so_vencidos, agora_utc) == []

    # 1e. Na integração de `atualizar`, mudança de esquema no INMET preserva avisos anteriores em vez de zerá-los
    tmp = Path(tempfile.mkdtemp(prefix="teste_rev1_"))
    try:
        mod_avisos.limpar_estado_memoria_avisos()
        inmet_ok = {"hoje": [{"id": 77, "inicio": "2026-11-30 18:00", "fim": "2026-12-01 06:00", "descricao": "Vendaval"}]}
        b1 = mod_avisos.atualizar(
            tmp,
            agora,
            transporte=lambda u, _t, _m: (
                (200, json.dumps(inmet_ok).encode("utf-8"), {}) if "inmet" in u else (200, b"[]", {})
            ),
        )
        assert b1["estado"] == "ok" and b1["total"] == 1
        b2 = mod_avisos.atualizar(
            tmp,
            agora + timedelta(minutes=20),
            transporte=lambda u, _t, _m: (
                (200, b'{"novo_esquema": []}', {}) if "inmet" in u else (200, b"[]", {})
            ),
        )
        assert b2["estado"] == "atrasado" and b2["total"] == 1 and "mantidos 1 do INMET" in str(b2["motivo"]), b2
    finally:
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)

    return "chaves ausentes/não-lista e 100% formato inválido -> ErroFonteAvisos; [] e vencidos -> 0 avisos OK"


def testar_revisao_2_valores_estranhos() -> str:
    """Item 2: float/int/fromtimestamp/coords/MOV com valores estranhos nunca sobem ValueError/OverflowError/OSError."""
    tmp = Path(tempfile.mkdtemp(prefix="teste_rev2_"))
    try:
        mod_avisos.limpar_estado_memoria_avisos()
        agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)
        ts_agora = int(agora.timestamp())

        inmet_misto = {
            "hoje": [
                # Polígono com string não numérica e float infinito (1e309) -> aviso entra com poligono=None
                {
                    "id": 901,
                    "inicio": "2026-11-30 19:00",
                    "fim": "2026-12-01 05:00",
                    "descricao": "Chuvas Intensas",
                    "poligono": {"type": "Polygon", "coordinates": [[["abc", -23.5], [1e309, -23.5], [-46.5, -23.9]]]},
                },
                # Item ruim isolado com fim ilegível ao lado de item válido -> descartado só o item ruim
                {
                    "id": 902,
                    "inicio": "2026-11-30 19:00",
                    "fim": "99999-99-99 99:99",
                    "descricao": "Item Ruim",
                },
            ]
        }
        sigmet_misto = [
            # Item com coords corrompidas + "MOV 999 20KT" -> entra vivo com poligono=None e movimento=None (nunca 279°!)
            {
                "icaoId": "SBGL",
                "firId": "SBAZ",
                "seriesId": "201",
                "validTimeFrom": ts_agora - 600,
                "validTimeTo": ts_agora + 3600,
                "hazard": "TS",
                "coords": [{"lon": "nao_numero", "lat": -10.0}, {"lon": -49.0, "lat": "1e309"}, {"lon": -48.0, "lat": -8.0}],
                "dir": "999",
                "spd": "999999",
                "rawSigmet": "SBAZ SIGMET 201 VALID 302300/010200 SBAZ - EMBD TS MOV 999 20KT NC=",
            },
            # Item com velocidade absurda "MOV E 999KT" -> entra vivo com movimento=None
            {
                "icaoId": "SBGL",
                "firId": "SBCW",
                "seriesId": "202",
                "validTimeFrom": "1e500",  # validTimeFrom gigante -> só o campo inicio vira None!
                "validTimeTo": ts_agora + 3600,
                "hazard": "TURB",
                "coords": None,
                "rawSigmet": "SBCW SIGMET 202 VALID 302300/010200 SBCW - SEV TURB MOV E 999KT NC=",
            },
            # Item com epoch gigante em validTimeTo (10**30 -> OverflowError/OSError em fromtimestamp) -> descartado só este item!
            {
                "icaoId": "SBGL",
                "firId": "SBBS",
                "seriesId": "203",
                "validTimeFrom": ts_agora - 300,
                "validTimeTo": 10**30,
                "hazard": "TS",
                "rawSigmet": "SBBS SIGMET 203 ...",
            },
            # Epoch negativo/ano > 2200 -> descartado só este item!
            {
                "icaoId": "SBGL",
                "firId": "SBRE",
                "seriesId": "204",
                "validTimeFrom": -999999999999999,
                "validTimeTo": 999999999999,
                "hazard": "ICE",
                "rawSigmet": "SBRE SIGMET 204 ...",
            },
        ]

        buf_stderr = io.StringIO()
        with contextlib.redirect_stderr(buf_stderr):
            bloco_av = mod_avisos.atualizar(
                tmp / "av",
                agora,
                transporte=lambda u, _t, _m: (
                    (200, json.dumps(inmet_misto).encode("utf-8"), {})
                    if "inmet" in u
                    else (200, json.dumps(sigmet_misto).encode("utf-8"), {})
                ),
            )
        log_av = buf_stderr.getvalue()
        assert bloco_av["estado"] == "ok" and bloco_av["total"] == 3, bloco_av
        assert "MOV" in log_av and "coordenada SIGMET" in log_av and "validTimeTo inválido" in log_av, log_av
        doc_av = ler_json(tmp / "av" / "avisos.json")
        por_id = {it["id"]: it for it in doc_av["itens"]}
        assert por_id["inmet:901"]["poligono"] is None
        sig_201 = next(v for k, v in por_id.items() if k.startswith("sigmet:SBAZ:201:"))
        assert sig_201["poligono"] is None and sig_201["movimento"] is None
        sig_202 = next(v for k, v in por_id.items() if k.startswith("sigmet:SBCW:202:"))
        assert sig_202["inicio"] is None and sig_202["movimento"] is None

        # Radar com timestamps gigantes/NaN/bool ao lado de quadro válido
        png_ok = _fabricar_png_sintetico(512, 512)
        meta_estranho = {
            "host": "https://tilecache.rainviewer.com",
            "radar": {
                "past": [
                    {"time": 10**30, "path": "/v2/radar/gigante01"},
                    {"time": -99999999999999, "path": "/v2/radar/negativo1"},
                    {"time": "nao_eh_float", "path": "/v2/radar/texto0001"},
                    {"time": True, "path": "/v2/radar/booleano1"},
                    {"time": ts_agora - 600, "path": "/v2/radar/estranho/../../ruim"},
                    {"time": ts_agora - 300, "path": "/v2/radar/valido001"},
                ]
            },
        }
        buf_rad = io.StringIO()
        with contextlib.redirect_stderr(buf_rad):
            bloco_rad = mod_radar.atualizar(
                tmp / "rad",
                agora,
                transporte=lambda u, _t, _m: (
                    (200, json.dumps(meta_estranho).encode("utf-8"), {})
                    if u == mod_radar.URL_WEATHER_MAPS
                    else (200, png_ok, {})
                ),
                limitador=mod_radar.LimitadorRainViewer(),
            )
        assert bloco_rad["estado"] == "ok" and len(bloco_rad["quadros"]) == 1, bloco_rad
        assert "[radar]" in buf_rad.getvalue()

        # Satélite com intervalo de duração gigante no XML ao lado de instante válido
        xml_misto = (
            b"<Domains><DimensionDomain><Domain>"
            b"2026-11-30/2026-11-30T23:50:00Z/PT999999999999999999999D,"
            b"2026-12-01T00:00:00Z"
            b"</Domain></DimensionDomain></Domains>"
        )
        buf_sat = io.StringIO()
        with contextlib.redirect_stderr(buf_sat):
            horarios = mod_sat.extrair_horarios_dominio_xml(
                xml_misto,
                agora_utc := agora.astimezone(timezone.utc) - timedelta(hours=1),
                agora.astimezone(timezone.utc),
            )
        assert len(horarios) == 1 and "[satelite]" in buf_sat.getvalue()

        return "coords/polígono/MOV 999/epoch 10^30/XML gigante isolados com log em stderr sem derrubar provedores OK"
    finally:
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)


def testar_revisao_3_4_http_exception_e_user_agent() -> str:
    """Itens 3 e 4: HTTPException (ex.: IncompleteRead) capturada nos 3 módulos e User-Agent fixado por provedor.

    O mesmo User-Agent vale para todas as fontes, INMET inclusive (aceito em 03/12, 1 pedido real).
    """
    # Item 4: verificação estática e em tempo de execução do User-Agent
    assert USER_AGENT_BASE.startswith("controle-climatico-brasil/1.0 (+https://github.com/")
    assert "@" not in USER_AGENT_BASE and "python-urllib" not in USER_AGENT_BASE
    if not os.environ.get("CONTROLE_CLIMATICO_USER_AGENT", "").strip():
        assert USER_AGENT_PADRAO == USER_AGENT_BASE, USER_AGENT_PADRAO
    for mod in (mod_sat, mod_radar, mod_avisos):
        assert not hasattr(mod, "USER_AGENT_GENERICO"), f"{mod.__name__} ainda define USER_AGENT_GENERICO"
        assert getattr(mod, "USER_AGENT_PADRAO", None) == USER_AGENT_PADRAO
        codigo_fonte = Path(mod.__file__).read_text(encoding="utf-8")
        assert "USER_AGENT_GENERICO" not in codigo_fonte, f"USER_AGENT_GENERICO residual em {mod.__name__}"
        assert "ControleClimatico" not in codigo_fonte and "Controle Climático" not in codigo_fonte
    for mod in (mod_sat, mod_radar, mod_avisos):
        assert not hasattr(mod, "USER_AGENT_INMET")
    for nome_mod in ("camadas_vento.py", "prov_met_norway.py"):  # as demais fontes ficam com o padrão
        fonte = (Path(mod_avisos.__file__).parent / nome_mod).read_text(encoding="utf-8")
        assert "USER_AGENT_PADRAO" in fonte and "USER_AGENT_INMET" not in fonte, nome_mod

    # Verifica cabeçalho User-Agent efetivamente enviado pelos 3 módulos e captura de IncompleteRead/HTTPException (sem rede)
    tmp = Path(tempfile.mkdtemp(prefix="teste_rev34_"))
    urlopen_anterior = urllib.request.urlopen
    uas_capturados: list[tuple[str, str | None]] = []

    class _RespFalsa:
        def __init__(self, corpo: bytes, headers: dict[str, str] | None = None) -> None:
            self.status = 200
            self.headers = headers or {"Content-Type": "application/json"}
            self._corpo = corpo

        def read(self, _n: int = -1) -> bytes:
            return self._corpo

        def __enter__(self) -> "_RespFalsa":
            return self

        def __exit__(self, *_exc: Any) -> None:
            return None

    modo_mock = ["sucesso_ua"]

    def _urlopen_mock(req: Any, *_a: Any, **_kw: Any) -> _RespFalsa:
        ua = req.get_header("User-agent") if isinstance(req, urllib.request.Request) else None
        uas_capturados.append((getattr(req, "full_url", str(req)), ua))
        if modo_mock[0] == "incomplete_read":
            raise http.client.IncompleteRead(b"parcial", 256)
        if modo_mock[0] == "bad_status":
            raise http.client.BadStatusLine("LINHA_CORROMPIDA")
        return _RespFalsa(b'{"ok": true}')

    try:
        mod_avisos.limpar_estado_memoria_avisos()
        urllib.request.urlopen = _urlopen_mock
        buf_err = io.StringIO()
        with contextlib.redirect_stderr(buf_err):
            # 1) Confirma envio de USER_AGENT_PADRAO nos 3 clientes HTTP
            mod_sat.baixar_binario_limitado("https://gibs.earthdata.nasa.gov/teste.xml")
            mod_radar.baixar_binario_limitado("https://api.rainviewer.com/public/weather-maps.json")
            mod_avisos.baixar_json_limitado("https://aviationweather.gov/api/data/isigmet?format=json")
            assert len(uas_capturados) == 3
            for url_vista, ua_visto in uas_capturados:
                assert ua_visto == USER_AGENT_PADRAO, f"User-Agent inesperado em {url_vista}: {ua_visto!r}"
            # Caminho real de avisos: INMET e SIGMET (NOAA) levam o mesmo UA
            uas_capturados.clear()
            mod_avisos.atualizar(tmp / "ua_avisos", datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL))
            por_host = {urllib.parse.urlparse(u).hostname: ua for u, ua in uas_capturados}
            assert por_host == {
                "apiprevmet3.inmet.gov.br": USER_AGENT_PADRAO,
                "aviationweather.gov": USER_AGENT_PADRAO,
            }, por_host

            # 2) Confirma captura de IncompleteRead e BadStatusLine nos 3 módulos (direto e via atualizar)
            agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)
            for modo in ("incomplete_read", "bad_status"):
                modo_mock[0] = modo
                for fn_baixar, exc_esp in (
                    (lambda: mod_sat.baixar_binario_limitado("https://gibs.earthdata.nasa.gov/a.xml"), mod_sat.ErroFonteSatelite),
                    (lambda: mod_radar.baixar_binario_limitado("https://api.rainviewer.com/public/weather-maps.json"), mod_radar.ErroFonteRadar),
                    (lambda: mod_avisos.baixar_json_limitado("https://apiprevmet3.inmet.gov.br/avisos/ativos"), mod_avisos.ErroFonteAvisos),
                ):
                    capturou = False
                    try:
                        fn_baixar()
                    except exc_esp:
                        capturou = True
                    assert capturou, f"não converteu {modo} em {exc_esp.__name__}"

                b_sat = mod_sat.atualizar(tmp / f"sat_{modo}", agora)
                b_rad = mod_radar.atualizar(tmp / f"rad_{modo}", agora, limitador=mod_radar.LimitadorRainViewer())
                b_avi = mod_avisos.atualizar(tmp / f"avi_{modo}", agora)
                assert b_sat["estado"] == "indisponivel" and b_sat["motivo"], b_sat
                assert b_rad["estado"] == "indisponivel" and b_rad["motivo"], b_rad
                assert b_avi["estado"] == "indisponivel" and b_avi["motivo"], b_avi
    finally:
        urllib.request.urlopen = urlopen_anterior
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)

    return f"IncompleteRead/BadStatusLine tratadas nos 3 módulos; User-Agent único {USER_AGENT_PADRAO!r} em todas as fontes OK"


def testar_inmet_resposta_real_amostra() -> str:
    """Amostra reduzida da resposta real do INMET (01/12/2026, 200 em 402.688 B): aceitos, vencidos, polígonos e BRT."""
    import copy
    raiz = Path(mod_avisos.__file__).parent / "fixtures" / "inmet_avisos_ativos_amostra.json"
    bruto = json.loads(raiz.read_text(encoding="utf-8"))
    n_brutos = sum(len(v) for v in bruto.values())
    assert n_brutos == 3, n_brutos
    agora = datetime(2026, 12, 1, 20, 45, tzinfo=FUSO_BRASIL)  # hora da medição real
    agora_utc = agora.astimezone(timezone.utc)

    out = mod_avisos.normalizar_avisos_inmet(copy.deepcopy(bruto), agora_utc)
    assert len(out) == 3 and all(a["fonte"] == "inmet" for a in out), out
    # Horários em BRT a partir de hora_inicio/hora_fim (a data_* vem como "...T00:00:00.000Z" e não vale como horário)
    assert (out[0]["inicio"], out[0]["fim"]) == ("2026-12-01T09:16:00-03:00", "2026-12-01T23:59:00-03:00"), out[0]
    assert (out[2]["inicio"], out[2]["fim"]) == ("2026-12-02T00:00:00-03:00", "2026-12-02T23:59:00-03:00"), out[2]
    assert [a["severidade"] for a in out] == ["Perigo Potencial", "Perigo", "Perigo Potencial"]
    # Polígonos: todos válidos e dentro do Brasil; municípios viram códigos IBGE
    for a in out:
        pol = a["poligono"]
        assert pol is not None and pol["type"] in ("Polygon", "MultiPolygon"), a["id"]
        aneis = pol["coordinates"] if pol["type"] == "Polygon" else [r for m in pol["coordinates"] for r in m]
        for anel in aneis:
            assert all(-75 <= lon <= -28 and -34.5 <= lat <= 6 for lon, lat in anel), a["id"]
        assert a["municipios"] == [c for c in a["municipios"] if len(c) == 7 and c.isdigit()] and a["municipios"]

    # Vencidos ficam de fora: depois das 23:59 BRT só resta o aviso de amanhã
    tarde = datetime(2026, 12, 2, 0, 30, tzinfo=FUSO_BRASIL).astimezone(timezone.utc)
    assert [a["id"] for a in mod_avisos.normalizar_avisos_inmet(copy.deepcopy(bruto), tarde)] == [out[2]["id"]]
    depois = datetime(2026, 12, 3, 0, 30, tzinfo=FUSO_BRASIL).astimezone(timezone.utc)
    assert mod_avisos.normalizar_avisos_inmet(copy.deepcopy(bruto), depois) == []

    # Polígonos inválidos ou fora do Brasil não pintam nada (o aviso segue, sem polígono)
    ruim = copy.deepcopy(bruto)
    ruim["hoje"][0]["poligono"] = json.dumps({"type": "Polygon", "coordinates": [[[10, 50], [11, 50], [11, 51], [10, 50]]]})
    ruim["hoje"][1]["poligono"] = json.dumps({"type": "Polygon", "coordinates": [[[-50, -10], [-49, -10]]]})
    ruim["futuro"][0]["poligono"] = "lixo"
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        saida_ruim = mod_avisos.normalizar_avisos_inmet(ruim, agora_utc)
    assert len(saida_ruim) == 3 and all(a["poligono"] is None for a in saida_ruim), [a["poligono"] for a in saida_ruim]

    # Caminho real (transporte falso): grava avisos.json em pasta temporária; tamanho dentro do limite de 5 MB
    corpo = json.dumps(bruto, ensure_ascii=False).encode("utf-8")
    assert len(corpo) < mod_avisos.LIMITE_DOWNLOAD_BYTES

    def transporte(url: str, _t: float, _m: int) -> tuple[int, bytes, dict[str, str]]:
        if "inmet" in url:
            return 200, corpo, {"content-type": "application/json"}
        return 200, b"[]", {"content-type": "application/json"}

    tmp = Path(tempfile.mkdtemp(prefix="teste_inmet_real_"))
    try:
        mod_avisos.limpar_estado_memoria_avisos()
        bloco = mod_avisos.atualizar(tmp, agora, transporte=transporte)
        gravado = json.loads((tmp / "avisos.json").read_text(encoding="utf-8"))
        assert bloco["estado"] == "ok", bloco
        assert len(gravado["itens"]) == 3
        tam = (tmp / "avisos.json").stat().st_size
        assert tam < mod_avisos.LIMITE_DOWNLOAD_BYTES
    finally:
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)
    return f"amostra INMET: 3 aceitos/0 recusados, BRT certo, vencidos fora, 3 polígonos ruins ignorados, avisos.json={tam} B OK"


def testar_revisao_5_evento_nulo_e_primeira_consulta_parcial() -> str:
    """Item 5: aviso sem `evento` preserva `evento: null`; falha parcial na 1ª consulta diz que nunca foi consultado (não 'mantidos 0')."""
    tmp = Path(tempfile.mkdtemp(prefix="teste_rev5_"))
    try:
        mod_avisos.limpar_estado_memoria_avisos()
        agora = datetime(2026, 11, 30, 21, 20, 0, tzinfo=FUSO_BRASIL)
        ts_agora = int(agora.timestamp())

        # Parte A: avisos sem `evento` (INMET sem descricao/evento e SIGMET sem hazard) permanecem com `evento: None`
        inmet_sem_evento = {
            "hoje": [
                {
                    "id": 7001,
                    "inicio": "2026-11-30 19:00",
                    "fim": "2026-12-01 03:00",
                    "descricao": None,
                    "evento": "   ",
                    "severidade": "Perigo",
                    "riscos": ["Alagamentos pontuais."],
                    "geocodes": "3550308",
                }
            ]
        }
        sigmet_sem_evento = [
            {
                "icaoId": "SBGL",
                "firId": "SBBS",
                "seriesId": "77",
                "validTimeFrom": ts_agora - 600,
                "validTimeTo": ts_agora + 3600,
                "hazard": None,
                "qualifier": "SEV",
                "coords": [],
                "rawSigmet": "SBBS SIGMET 77 VALID 302300/010200 SBBS - FENOMENO ESPECIAL STNR NC=",
            }
        ]
        pasta_a = tmp / "sem_evento"
        b_ev = mod_avisos.atualizar(
            pasta_a,
            agora,
            transporte=lambda u, _t, _m: (
                (200, json.dumps(inmet_sem_evento).encode("utf-8"), {})
                if "inmet" in u
                else (200, json.dumps(sigmet_sem_evento).encode("utf-8"), {})
            ),
        )
        assert b_ev["estado"] == "ok" and b_ev["total"] == 2, b_ev
        doc_ev = ler_json(pasta_a / "avisos.json")
        assert len(doc_ev["itens"]) == 2
        assert all("evento" in it and it["evento"] is None for it in doc_ev["itens"]), doc_ev["itens"]

        # Parte B1: 1ª consulta parcial com INMET falhando e SIGMET ok -> motivo diz "INMET ainda nunca foi consultado" (NÃO "mantidos 0")
        mod_avisos.limpar_estado_memoria_avisos()
        pasta_b1 = tmp / "parcial_1a_inmet_falha"
        b_p1 = mod_avisos.atualizar(
            pasta_b1,
            agora,
            transporte=lambda u, _t, _m: (
                (_ for _ in ()).throw(mod_avisos.ErroFonteAvisos("timeout INMET"))
                if "inmet" in u
                else (200, json.dumps(sigmet_sem_evento).encode("utf-8"), {})
            ),
        )
        motivo_p1 = str(b_p1["motivo"])
        assert b_p1["estado"] == "atrasado" and b_p1["total"] == 1, b_p1
        assert "INMET ainda nunca foi consultado" in motivo_p1, motivo_p1
        assert "mantidos 0" not in motivo_p1, motivo_p1

        # Parte B2: 1ª consulta parcial com SIGMET falhando e INMET ok (0 itens) -> diz "SIGMET ainda nunca foi consultado"
        mod_avisos.limpar_estado_memoria_avisos()
        pasta_b2 = tmp / "parcial_1a_sigmet_falha"
        b_p2 = mod_avisos.atualizar(
            pasta_b2,
            agora,
            transporte=lambda u, _t, _m: (
                (200, b'{"hoje": []}', {})
                if "inmet" in u
                else (_ for _ in ()).throw(mod_avisos.ErroFonteAvisos("HTTP 502 NOAA"))
            ),
        )
        motivo_p2 = str(b_p2["motivo"])
        assert b_p2["estado"] == "atrasado" and b_p2["total"] == 0, b_p2
        assert "SIGMET ainda nunca foi consultado" in motivo_p2, motivo_p2
        assert "mantidos 0" not in motivo_p2, motivo_p2

        # Simula reinício do coletor (memória limpa, mas parcial/avisos.json gravado em disco):
        # 1) se SIGMET falhar de novo, continua "SIGMET ainda nunca foi consultado";
        # 2) se agora INMET falhar e SIGMET funcionar, como INMET já havia respondido `[]`, diz "mantidos 0 do INMET"!
        (pasta_b2 / "parcial").mkdir(parents=True, exist_ok=True)
        (pasta_b2 / "parcial" / "avisos.json").write_text(json.dumps(b_p2), encoding="utf-8")
        mod_avisos.limpar_estado_memoria_avisos()
        b_p2_re = mod_avisos.atualizar(
            pasta_b2,
            agora + timedelta(minutes=20),
            transporte=lambda u, _t, _m: (
                (200, b'{"hoje": []}', {})
                if "inmet" in u
                else (_ for _ in ()).throw(mod_avisos.ErroFonteAvisos("HTTP 502 NOAA"))
            ),
        )
        assert "SIGMET ainda nunca foi consultado" in str(b_p2_re["motivo"])
        assert "mantidos 0" not in str(b_p2_re["motivo"])

        (pasta_b2 / "parcial" / "avisos.json").write_text(json.dumps(b_p2_re), encoding="utf-8")
        mod_avisos.limpar_estado_memoria_avisos()
        b_inmet_depois = mod_avisos.atualizar(
            pasta_b2,
            agora + timedelta(minutes=40),
            transporte=lambda u, _t, _m: (
                (_ for _ in ()).throw(mod_avisos.ErroFonteAvisos("HTTP 503 INMET"))
                if "inmet" in u
                else (200, b"[]", {})
            ),
        )
        assert "mantidos 0 do INMET" in str(b_inmet_depois["motivo"]), b_inmet_depois["motivo"]

        return "evento=null preservado (INMET e SIGMET) e motivo de 1ª consulta parcial ('nunca foi consultado' vs 'mantidos 0') OK"
    finally:
        mod_avisos.limpar_estado_memoria_avisos()
        shutil.rmtree(tmp, ignore_errors=True)


def rodar_uma_vez_real() -> dict[str, Any]:
    """Executa UMA rodada real contra GIBS, RainViewer, INMET e NOAA SIGMET em diretório temporário isolado."""
    pasta_dados_real = PASTA_COLETOR.parent / "dados"
    mtime_antes = pasta_dados_real.stat().st_mtime_ns if pasta_dados_real.exists() else None

    with tempfile.TemporaryDirectory(prefix="camadas_real_v34_") as tmp_str:
        pasta_camadas = Path(tmp_str) / "camadas"
        agora = datetime.now(FUSO_BRASIL)

        bloco_sat = mod_sat.atualizar(pasta_camadas, agora)
        bloco_rad = mod_radar.atualizar(pasta_camadas, agora)
        bloco_avi = mod_avisos.atualizar(pasta_camadas, agora)

        arqs_sat = sorted((pasta_camadas / "satelite").glob("*.jpg"))
        arqs_rad = sorted(
            p for p in (pasta_camadas / "radar").glob("*.png") if p.name != mod_radar.ARQUIVO_COBERTURA
        )
        arq_cob = pasta_camadas / "radar" / mod_radar.ARQUIVO_COBERTURA
        arq_avi = pasta_camadas / "avisos.json"

        bytes_sat = sum(p.stat().st_size for p in arqs_sat)
        bytes_rad = sum(p.stat().st_size for p in arqs_rad)
        bytes_cob = arq_cob.stat().st_size if arq_cob.is_file() else 0
        bytes_avi = arq_avi.stat().st_size if arq_avi.is_file() else 0

        doc_avi = ler_json(arq_avi) if arq_avi.is_file() else {"itens": []}
        qtd_inmet = sum(1 for x in doc_avi["itens"] if x.get("fonte") == "inmet")
        qtd_sigmet = sum(1 for x in doc_avi["itens"] if x.get("fonte") == "sigmet")
        com_mov = sum(1 for x in doc_avi["itens"] if x.get("movimento") is not None)

        resumo = {
            "agora": agora.isoformat(timespec="seconds"),
            "satelite": {
                "estado": bloco_sat["estado"],
                "motivo": bloco_sat["motivo"],
                "quadros": len(bloco_sat["quadros"]),
                "primeiro": bloco_sat["quadros"][0]["horario"] if bloco_sat["quadros"] else None,
                "ultimo": bloco_sat["quadros"][-1]["horario"] if bloco_sat["quadros"] else None,
                "total_bytes": bytes_sat,
                "media_bytes_quadro": int(bytes_sat / len(arqs_sat)) if arqs_sat else 0,
            },
            "radar": {
                "estado": bloco_rad["estado"],
                "motivo": bloco_rad["motivo"],
                "bbox_3857": bloco_rad["bbox_3857"],
                "cobertura_bytes": bytes_cob,
                "quadros": len(bloco_rad["quadros"]),
                "primeiro": bloco_rad["quadros"][0]["horario"] if bloco_rad["quadros"] else None,
                "ultimo": bloco_rad["quadros"][-1]["horario"] if bloco_rad["quadros"] else None,
                "total_bytes_quadros": bytes_rad,
                "media_bytes_quadro": int(bytes_rad / len(arqs_rad)) if arqs_rad else 0,
            },
            "avisos": {
                "estado": bloco_avi["estado"],
                "motivo": bloco_avi["motivo"],
                "total": bloco_avi["total"],
                "inmet": qtd_inmet,
                "sigmet": qtd_sigmet,
                "com_mov": com_mov,
                "bytes_json": bytes_avi,
            },
            "disco_total_mb": round((bytes_sat + bytes_rad + bytes_cob + bytes_avi) / (1024 * 1024), 3),
        }

    mtime_depois = pasta_dados_real.stat().st_mtime_ns if pasta_dados_real.exists() else None
    assert mtime_antes == mtime_depois, "dados/ não pode ser tocada pelo teste!"
    return resumo


def main() -> int:
    parser = argparse.ArgumentParser(description="Testes de satélite, radar e avisos (v3.4 fase B)")
    parser.add_argument("--com-rede", action="store_true", help="Executa também 1 rodada real em pasta temporária")
    args = parser.parse_args()

    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except OSError:
            pass

    # Bloqueia rede por completo durante todos os testes determinísticos
    urlopen_original = urllib.request.urlopen

    def _proibir_rede(req: Any, *_a: Any, **_kw: Any) -> Any:
        url = getattr(req, "full_url", str(req))
        raise AssertionError(f"Chamada de rede proibida na suíte offline: {url}")

    urllib.request.urlopen = _proibir_rede
    mod_sat.PAUSA_ENTRE_DOWNLOADS_SEG = 0.0
    falhas = 0
    try:
        for fn in (
            testar_satelite_offline,
            testar_satelite_transicao_972,
            testar_satelite_branco_no_topo_e_timeout,
            testar_satelite_recusas_saem_com_a_janela,
            testar_radar_offline,
            testar_avisos_offline,
            testar_revisao_1_esquema_inmet,
            testar_revisao_2_valores_estranhos,
            testar_revisao_3_4_http_exception_e_user_agent,
            testar_inmet_resposta_real_amostra,
            testar_revisao_5_evento_nulo_e_primeira_consulta_parcial,
        ):
            try:
                detalhe = fn()
                print(f"OK    {fn.__name__}: {detalhe}", flush=True)
            except Exception as exc:
                falhas += 1
                print(f"FALHA {fn.__name__}: {type(exc).__name__}: {exc}", flush=True)
    finally:
        urllib.request.urlopen = urlopen_original

    if falhas == 0 and args.com_rede:
        resumo_real = rodar_uma_vez_real()
        print("REAL  rodada_unica_temporaria:", json.dumps(resumo_real, ensure_ascii=False), flush=True)
        for chave in ("satelite", "radar", "avisos"):
            if resumo_real[chave]["estado"] == "indisponivel":
                falhas += 1

    print(f"falhas: {falhas}", flush=True)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())
