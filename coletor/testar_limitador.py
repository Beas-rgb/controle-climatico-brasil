"""Testes do limite da Open-Meteo: relógio acelerado, respostas simuladas e rede bloqueada.

Uso: python coletor/testar_limitador.py [--pasta-dados CAMINHO]
Só LÊ a pasta de dados (geografia em cache); tudo é gravado em pastas temporárias novas.
"""
from __future__ import annotations

import argparse
import email.message
import json
import math
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

PASTA_COLETOR = Path(__file__).resolve().parent
if str(PASTA_COLETOR) not in sys.path:
    sys.path.insert(0, str(PASTA_COLETOR))

import coletor  # noqa: E402
import municipios  # noqa: E402
import prov_open_meteo as om  # noqa: E402
import validar  # noqa: E402

ESCALA = 20.0  # 60 s do limitador = 3 s reais
CHAMADAS_DE_REDE: list[str] = []


def _rede_proibida(req: Any, *_a: Any, **_k: Any) -> Any:
    CHAMADAS_DE_REDE.append(getattr(req, "full_url", str(req)))
    raise urllib.error.URLError("rede bloqueada no teste")


class Cenario:
    """Limitador com relógio acelerado + Open-Meteo simulada que anota quando cada lote saiu."""

    def __init__(self, falhas: dict[int, str | None] | None = None) -> None:
        self.inicio = time.monotonic()
        self.limitador = om.LimitadorOpenMeteo(
            relogio_mono=self.agora,
            aguardar_cond=lambda cond, seg: cond.wait(timeout=seg / ESCALA),
        )
        self.envios: list[tuple[float, int, str]] = []  # (instante, coords, grupo)
        self.falhas = dict(falhas or {})  # nº da chamada -> valor do Retry-After (None = sem o cabeçalho)
        self._lock = threading.Lock()
        self._n = 0

    def agora(self) -> float:
        return (time.monotonic() - self.inicio) * ESCALA

    def lote(self, lote: list[dict[str, Any]], _tz: str) -> dict[str, dict[str, Any]]:
        with self._lock:
            self._n += 1
            numero = self._n
            self.envios.append((self.agora(), len(lote), lote[0]["chave"].rsplit(":", 1)[0]))
        if numero in self.falhas:
            cabecalhos = email.message.Message()
            if self.falhas[numero] is not None:
                cabecalhos["Retry-After"] = self.falhas[numero]
            raise urllib.error.HTTPError("https://api.open-meteo.com/x", 429, "Too Many", cabecalhos, None)
        valores = {k: 1.0 for k in ("temperatura", "umidade", "chuva_mm", "vento_kmh", *om._CHAVES_V32_OM)}
        valores.update(janela_min=15, direcao_graus=90, atualizado_em=datetime.now().astimezone().isoformat())
        return {p["chave"]: dict(valores) for p in lote}

    def maior_peso_em_60s(self) -> float:
        return pico_em_60s([(t, n) for t, n, _ in self.envios])


def pico_em_60s(envios: list[tuple[float, int]]) -> float:
    """Maior peso em qualquer janela de 60 s inteiros, pelo horário do ENVIO (o que o provedor vê)."""
    return max((sum(n for t, n in envios if t0 <= t < t0 + 60.0) * 1.1 for t0, _ in envios), default=0.0)


class RelogioManual:
    """Tempo que só anda quando o teste manda ou o limitador espera. Uso com UMA thread só."""

    def __init__(self, max_em_voo: int, limite_t: float = 3600.0) -> None:
        self.t = 0.0
        self.limite_t = limite_t
        self.limitador = om.LimitadorOpenMeteo(
            max_em_voo=max_em_voo, relogio_mono=lambda: self.t, aguardar_cond=self._esperar
        )

    def _esperar(self, _cond: threading.Condition, segundos: float) -> None:
        self.t += segundos
        assert self.t < self.limite_t, f"o limitador não liberou a vez (t={self.t:.0f}s)"


def pontos(prefixo: str, n: int) -> list[dict[str, Any]]:
    return [{"chave": f"{prefixo}:{i}", "uf": "XX", "lat": -10.0, "lon": -50.0} for i in range(n)]


def usado(pasta_cache: Path) -> int:
    return json.loads((pasta_cache / "orcamento.json").read_text(encoding="utf-8"))["usado"]


def nova_pasta() -> Path:
    return Path(tempfile.mkdtemp(prefix="om_teste_"))


def coletar(c: Cenario, pasta: Path, pts: list[dict[str, Any]], **kw: Any) -> tuple[dict, dict]:
    kw.setdefault("esperas_retentativa", (0.01, 0.02))
    # Meio-dia fixo para a reserva diária não depender da hora em que o teste roda.
    kw.setdefault("relogio_parede", lambda: datetime.now().astimezone().replace(hour=12, minute=0))
    return om.coletar_open_meteo(
        pts, pasta, datetime.now().astimezone(), limitador=c.limitador, consultor_lote=c.lote, **kw
    )


def em_thread(fn: Any) -> threading.Thread:
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t


def teste_teto_por_minuto() -> str:
    c, pasta = Cenario(), nova_pasta()
    res, st = coletar(c, pasta, pontos("seq", 1226), prioridade=om.PRIORIDADE_BASE)
    assert len(res) == 1226 and st["erro"] is None, (len(res), st["erro"])
    assert c.maior_peso_em_60s() <= om.TETO_PESO_POR_MINUTO + 0.1, c.maior_peso_em_60s()
    assert usado(pasta) == sum(math.ceil(n * 1.1 - 1e-9) for _, n, _ in c.envios)
    fim = max(t for t, _, _ in c.envios)
    assert 118 <= fim <= 135, fim
    return f"1226 coords em {len(c.envios)} lotes; pico {c.maior_peso_em_60s():.0f}/550 por 60 s; último envio t={fim:.0f}s"


def teste_atraso_entre_adquirir_e_enviar() -> str:
    """O 1º lote reserva a janela e só sai 30 s depois (débito em disco travado), pelo caminho real."""
    r, pasta = RelogioManual(max_em_voo=1), nova_pasta()
    envios: list[tuple[float, int]] = []
    originais = (om._reservar_orcamento, om.MAX_PARALELO)
    original = originais[0]
    atrasos = [30.0]

    def debito_lento(*args: Any, **kw: Any) -> int:
        if atrasos:
            r.t += atrasos.pop()
        return original(*args, **kw)

    def enviar(lote: list[dict[str, Any]], _tz: str) -> dict[str, dict[str, Any]]:
        envios.append((r.t, len(lote)))
        return {p["chave"]: {"temperatura": 1.0} for p in lote}

    om._reservar_orcamento, om.MAX_PARALELO = debito_lento, 1  # 1 thread no pool: determinístico
    try:
        res, _ = om.coletar_open_meteo(
            pontos("a", 1100), pasta, datetime.now().astimezone(), prioridade=om.PRIORIDADE_BASE,
            limitador=r.limitador, consultor_lote=enviar,
        )
    finally:
        om._reservar_orcamento, om.MAX_PARALELO = originais
    assert len(res) == 1100
    assert pico_em_60s(envios) <= 550.1, f"pico {pico_em_60s(envios):.1f} pelo horário do envio"
    return f"22 lotes, 1º envio atrasado 30 s: pico {pico_em_60s(envios):.0f}/550"


def teste_envio_preso_alem_da_janela() -> str:
    """Um lote fica 65 s entre reservar e enviar enquanto a 2ª conexão segue enviando."""
    r = RelogioManual(max_em_voo=2)
    lim, envios = r.limitador, []

    def enviar_um() -> None:
        registro = lim.adquirir(50, prioridade=0)
        envios.append((r.t, 50))
        lim.concluir(registro, 50)

    preso = lim.adquirir(50, prioridade=0)  # reservado em t=0, ainda não enviado
    for _ in range(9):
        enviar_um()  # janela cheia: 550
    r.t = 60.0
    for _ in range(9):
        enviar_um()  # os 9 de t=0 já saíram da janela
    r.t = 65.0
    envios.append((r.t, 50))  # só agora o lote preso sai
    lim.concluir(preso, 50)
    enviar_um()
    assert pico_em_60s(envios) <= 550.1, f"pico {pico_em_60s(envios):.1f} pelo horário do envio"
    assert envios[-1][0] >= 120.0, envios[-1]
    return f"lote preso 65 s: pico {pico_em_60s(envios):.0f}/550; o seguinte só em t={envios[-1][0]:.0f}s"


def _teste_429(retry_after: str | None, esperado: float) -> str:
    c, pasta = Cenario(falhas={1: retry_after}), nova_pasta()
    saida: dict[str, int] = {}
    t_base = em_thread(lambda: saida.update(base=len(coletar(c, pasta, pontos("base", 200), prioridade=om.PRIORIDADE_BASE)[0])))
    time.sleep(0.15)  # o 429 já chegou; um pedido novo também tem de esperar
    assert c.limitador.bloqueio_restante_seg() > esperado - 10
    t_ped = em_thread(lambda: saida.update(pedido=len(coletar(c, pasta, pontos("ped", 100))[0])))
    t_base.join(60), t_ped.join(60)
    t429 = c.envios[0][0]
    # Só o outro lote que já estava a caminho pode ter saído junto do que levou 429.
    durante = [t for t, _, _ in c.envios[1:] if t429 + 1.5 < t < t429 + esperado - 1.0]
    assert not durante, durante
    assert saida == {"base": 200, "pedido": 100}, saida
    assert usado(pasta) == sum(math.ceil(n * 1.1 - 1e-9) for _, n, _ in c.envios), "só o enviado é debitado"
    depois = min(t for t, _, _ in c.envios if t > t429 + 1.5)
    return f"429 em t={t429:.0f}s; próximo envio t={depois:.0f}s; base 200/200 e pedido 100/100; débito = só o enviado"


def teste_429_retry_after_55() -> str:
    return _teste_429("55", 55.0)


def teste_429_sem_retry_after() -> str:
    return _teste_429(None, 60.0)


def teste_retry_after_maior_que_60() -> str:
    return _teste_429("150", 150.0)


def teste_prioridade() -> str:
    c, pasta = Cenario(), nova_pasta()
    coletar(c, pasta, pontos("enche", 500), prioridade=om.PRIORIDADE_BASE)
    threads = []
    for nome, prio in (("base", om.PRIORIDADE_BASE), ("compl", om.PRIORIDADE_COMPLEMENTO), ("pedido", om.PRIORIDADE_PEDIDO)):
        threads.append(em_thread(lambda n=nome, p=prio: coletar(c, pasta, pontos(n, 500), prioridade=p)))
        time.sleep(0.1)  # chegam na ordem inversa da prioridade
    for t in threads:
        t.join(60)
    ordem = list(dict.fromkeys(g for _, _, g in c.envios))
    assert ordem == ["enche", "pedido", "compl", "base"], ordem
    return " > ".join(ordem[1:])


def teste_reserva_diaria() -> str:
    c, pasta = Cenario(), nova_pasta()
    meio_dia = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    reserva = om.calcular_reserva_base_diaria(meio_dia)
    assert reserva == 12 * 181
    (pasta / "orcamento.json").write_text(
        json.dumps({"data": meio_dia.strftime("%Y-%m-%d"), "usado": 9000 - reserva - 60}), encoding="utf-8"
    )
    info: dict[str, Any] = {}
    res, st = coletar(c, pasta, pontos("ped", 300), relogio_parede=lambda: meio_dia, informe=info)
    assert info["sem_orcamento"] and len(res) == 54, (info, len(res))  # floor(60 / 1,1)
    antes = usado(pasta)
    assert antes <= 9000 - reserva
    res2, _ = coletar(c, pasta, pontos("ped2", 100), relogio_parede=lambda: meio_dia)
    assert not res2 and usado(pasta) == antes, "sem orçamento nada é enviado nem debitado"
    base, _ = coletar(c, pasta, pontos("base", 164), prioridade=om.PRIORIDADE_BASE, relogio_parede=lambda: meio_dia)
    assert len(base) == 164 and usado(pasta) == antes + 181
    assert c.limitador.peso_em_uso() <= 550
    return f"reserva ao meio-dia {reserva}; pedido recebe só 54/300 e depois 0; base 164/164 usa a reserva"


def teste_virada_do_dia_e_relogio() -> str:
    pasta = nova_pasta()
    hoje = datetime.now().astimezone().replace(hour=23, minute=59, second=59, microsecond=0)
    amanha = hoje + timedelta(seconds=2)
    assert om._reservar_orcamento(pasta, hoje, 100, eh_base=True) == 100 and usado(pasta) == 110
    assert om._reservar_orcamento(pasta, amanha, 10, eh_base=True) == 10 and usado(pasta) == 11, "virada zera"
    # relógio volta para "ontem": não zera nem regride a data
    assert om._reservar_orcamento(pasta, hoje, 10, eh_base=True) == 10 and usado(pasta) == 22
    assert om.ler_orcamento(pasta, amanha.strftime("%Y-%m-%d"))["usado"] == 22
    # data absurda no arquivo (relógio esteve muito adiantado): zera em vez de travar o orçamento
    (pasta / "orcamento.json").write_text(json.dumps({"data": "2099-01-01", "usado": 9000}), encoding="utf-8")
    assert om.ler_orcamento(pasta, hoje.strftime("%Y-%m-%d"))["usado"] == 0

    # uma coleta que atravessa a meia-noite debita no dia do ENVIO, não no do início do ciclo
    c, pasta2 = Cenario(), nova_pasta()
    relogio = iter([hoje, hoje, amanha])
    om.coletar_open_meteo(
        pontos("v", 100), pasta2, hoje, limitador=c.limitador, consultor_lote=c.lote,
        prioridade=om.PRIORIDADE_BASE, relogio_parede=lambda: next(relogio, amanha),
    )
    assert json.loads((pasta2 / "orcamento.json").read_text())["data"] == amanha.strftime("%Y-%m-%d")

    # relógio do sistema volta: a janela usa monotonic e o cache "do futuro" não conta como fresco
    original = time.time
    c2 = Cenario()
    coletar(c2, nova_pasta(), pontos("a", 500), prioridade=om.PRIORIDADE_BASE)
    try:
        time.time = lambda: original() - 86400
        coletar(c2, nova_pasta(), pontos("b", 50), prioridade=om.PRIORIDADE_BASE)
    finally:
        time.time = original
    assert 59 <= c2.envios[-1][0] <= 70, c2.envios[-1]
    dados = {k: None for k in om._CHAVES_V32_OM}
    assert not om._cache_fresco({"ts": original() + 7200, "dados": dados}, original(), 3300)
    assert om._cache_fresco({"ts": original() - 10, "dados": dados}, original(), 3300)
    return "virada zera; voltar o relógio não zera nem abre a janela; cache com data futura é refeito"


def preparar_dados(origem: Path) -> Path:
    """Só a geografia em cache; sem snapshot, sem cache da Open-Meteo, sem pedidos."""
    destino = nova_pasta()
    shutil.copytree(origem / "geo", destino / "geo")
    fora = shutil.ignore_patterns("open_meteo_pontos.json", "orcamento.json", "*.tmp", "ultimo_clima*")
    shutil.copytree(origem / "cache", destino / "cache", ignore=fora)
    (destino / "pedidos").mkdir()
    return destino


def _com_om(arquivo: Path) -> tuple[int, int]:
    itens = json.loads(arquivo.read_text(encoding="utf-8"))["municipios"]
    return sum("open-meteo" in m["clima"]["por_fonte"] for m in itens), len(itens)


def _duas_ufs(origem: Path, ufs: tuple[str, ...], base_antes: bool) -> str:
    c, dados = Cenario(), preparar_dados(origem)
    om.LIMITADOR_GLOBAL_OM = c.limitador
    if base_antes:
        coletar(c, dados / "cache", pontos("base", 164), prioridade=om.PRIORIDADE_BASE)
    t0 = c.agora()
    vigia = municipios.VigiaPedidosMunicipios(
        dados, obter_obs_metar=lambda: [], intervalo_seg=0.05, esperas_complemento=(0.01,), consultor_lote_om=c.lote
    )
    for uf in ufs:
        (dados / "pedidos" / f"{uf}.pedido").touch()
    primeiro: dict[str, tuple[float, int]] = {}
    completo: dict[str, tuple[float, int]] = {}
    vigia.iniciar()
    limite = time.monotonic() + 40
    while len(completo) < len(ufs) and time.monotonic() < limite:
        for uf in ufs:
            arquivo = dados / "municipios" / f"{uf}.json"
            if uf in completo or not arquivo.exists():
                continue
            try:
                com, total = _com_om(arquivo)
            except (OSError, ValueError):
                continue
            primeiro.setdefault(uf, (c.agora() - t0, com))
            if com == total:
                completo[uf] = (c.agora() - t0, total)
        time.sleep(0.02)
    vigia.encerrar()
    assert len(completo) == len(ufs), (primeiro, completo)
    assert c.maior_peso_em_60s() <= 550.1, c.maior_peso_em_60s()
    assert not list((dados / "pedidos").glob("*.pedido"))
    pedidas = sum(n for _, n, g in c.envios if g.startswith("mun:"))
    assert pedidas == sum(t for _, t in completo.values()), "nenhuma coordenada pedida duas vezes"
    partes = "; ".join(
        f"{uf}: 1º arquivo t={primeiro[uf][0]:.0f}s ({primeiro[uf][1]} com OM), completo t={completo[uf][0]:.0f}s ({completo[uf][1]})"
        for uf in ufs
    )
    return f"{partes}; pico {c.maior_peso_em_60s():.0f}/550"


def teste_sp_do_zero(origem: Path) -> str:
    return _duas_ufs(origem, ("SP",), False)


def teste_mg_do_zero(origem: Path) -> str:
    return _duas_ufs(origem, ("MG",), False)


def teste_sp_apos_base(origem: Path) -> str:
    return _duas_ufs(origem, ("SP",), True)


def teste_mg_apos_base(origem: Path) -> str:
    return _duas_ufs(origem, ("MG",), True)


def teste_sp_e_mg_juntas(origem: Path) -> str:
    return _duas_ufs(origem, ("SP", "MG"), True)


def teste_encerrar_esperando_a_janela(origem: Path) -> str:
    c, dados = Cenario(), preparar_dados(origem)
    om.LIMITADOR_GLOBAL_OM = c.limitador
    c.limitador.registrar_retry_after(100000)
    vigia = municipios.VigiaPedidosMunicipios(
        dados, obter_obs_metar=lambda: [], intervalo_seg=0.05, consultor_lote_om=c.lote
    )
    marcador = dados / "pedidos" / "SP.pedido"
    marcador.touch()
    vigia.iniciar()
    vigia.agendar_complemento("MG")
    time.sleep(0.6)
    t0 = time.monotonic()
    vigia.encerrar()
    dur = time.monotonic() - t0
    assert dur < 3 and not c.envios, (dur, c.envios)
    assert marcador.exists() and not (dados / "municipios" / "SP.json").exists()
    assert not [t for t in threading.enumerate() if t.name.startswith("complemento")]
    return f"encerrou em {dur:.2f}s com pedido e complemento na fila; marcador mantido, nada gravado"


def teste_bloqueio_longo_nao_prende_pedido(origem: Path) -> str:
    c, dados = Cenario(), preparar_dados(origem)
    om.LIMITADOR_GLOBAL_OM = c.limitador
    c.limitador.registrar_retry_after(3600)
    agendados: list[str] = []
    pacote = municipios.coletar_estado_sob_demanda(
        "SP", dados, observacoes_metar=[], consultor_lote_om=c.lote, silencioso=True,
        agendar_complemento=agendados.append,
    )
    assert 74 <= c.agora() <= 90 and not c.envios and agendados == ["SP"], (c.agora(), agendados)
    assert len(pacote["municipios"]) == 645
    return f"com bloqueio de 1 h, o pedido grava sem Open-Meteo após {c.agora():.0f}s e agenda o complemento"


def teste_complemento_desiste() -> str:
    c, pasta = Cenario(falhas={n: "1" for n in range(1, 500)}), nova_pasta()
    res, st = coletar(c, pasta, pontos("x", 50), max_retentativas_seletivas=2)
    assert not res and len(c.envios) == 3 and st["ok"] is False
    assert municipios.MAX_TENTATIVAS_COMPLEMENTO == 5
    return "falha permanente: 3 envios (1 + 2 retentativas), nunca laço infinito"


def teste_snapshot_nao_espera() -> str:
    c, pasta = Cenario(), nova_pasta()
    om.LIMITADOR_GLOBAL_OM = c.limitador
    c.limitador.registrar_retry_after(120)  # 6 s reais
    parada = threading.Event()
    estado = coletor.EstadoColetaBase(pasta, parada=parada)
    estado.pontos_base = pontos("cap", 20)
    original = (coletor.coletar_open_meteo, coletor.ESPERA_OM_NO_CICLO_SEG)
    coletor.coletar_open_meteo = lambda *a, **k: om.coletar_open_meteo(*a, consultor_lote=c.lote, **k)
    coletor.ESPERA_OM_NO_CICLO_SEG = 0.3
    try:
        agora = datetime.now().astimezone()
        t0 = time.monotonic()
        novo = estado._atualizar_om(agora, vencido=True, esperar_tudo=False)
        dur = time.monotonic() - t0
        assert not novo and dur < 1.5 and estado.status_por_id["open-meteo"]["ok"] is False
        assert not estado._atualizar_om(agora, vencido=True, esperar_tudo=False), "não abre 2ª base"
        estado._thread_om.join(20)
        assert estado._atualizar_om(agora, vencido=False, esperar_tudo=False) and len(estado.por_om) == 20
        assert estado.status_por_id["open-meteo"]["ok"] is True
    finally:
        coletor.coletar_open_meteo, coletor.ESPERA_OM_NO_CICLO_SEG = original
    return f"com a base bloqueada o ciclo segue em {dur:.2f}s e recebe o resultado depois"


def teste_teto_por_hora() -> str:
    """90 lotes de 50 (peso 4 950): 550/min e 4 500/h juntos; o excedente só sai depois de 1 h."""
    r = RelogioManual(max_em_voo=1, limite_t=9000.0)
    lim, envios = r.limitador, []
    for _ in range(90):
        reg = lim.adquirir(50, prioridade=om.PRIORIDADE_BASE)
        envios.append((r.t, 50))
        lim.concluir(reg, 50)
    por_hora = max(sum(n for t, n in envios if t0 <= t < t0 + 3600.0) * 1.1 for t0, _ in envios)
    assert pico_em_60s(envios) <= om.TETO_PESO_POR_MINUTO + 1e-6, pico_em_60s(envios)
    assert por_hora <= om.TETO_PESO_POR_HORA + 1e-6, por_hora
    antes_de_1h = sum(n for t, n in envios if t < 3600.0)
    assert antes_de_1h == 4050 and envios[-1][0] >= 3600.0, (antes_de_1h, envios[-1][0])
    # Hora cheia: quem não quer esperar desiste na hora em vez de furar o teto.
    r2 = RelogioManual(max_em_voo=1)
    for _ in range(81):
        r2.limitador.concluir(r2.limitador.adquirir(50, prioridade=om.PRIORIDADE_BASE), 50)
    assert r2.limitador.peso_em_uso_hora() > 4450
    assert r2.limitador.adquirir(50, prioridade=om.PRIORIDADE_PEDIDO, desistir=lambda: True) is None
    return (f"{antes_de_1h} coords na 1a hora (pico {por_hora:.0f}/{om.TETO_PESO_POR_HORA:.0f} por hora, "
            f"{pico_em_60s(envios):.0f}/550 por minuto); excedente em t={envios[-1][0]:.0f}s")


def teste_recuo_falha_uf() -> str:
    """Coleta que falha e marcador recriado a cada 3 s: uma tentativa por recuo, sem travar outra UF."""
    dados = nova_pasta()
    (dados / "pedidos").mkdir()
    municipios.limpar_recuo_falhas_uf()
    agora, tentativas, falhar = [100.0], {"SP": 0, "AC": 0}, [True]
    original = municipios.coletar_estado_sob_demanda

    def simulada(uf: str, *_a: Any, **_k: Any) -> dict[str, Any]:
        tentativas[uf] += 1
        if uf == "SP" and falhar[0]:
            raise RuntimeError("falha simulada")
        return {"uf": uf, "municipios": []}

    def volta(t: float, uf: str = "SP") -> list[str]:
        agora[0] = t
        (dados / "pedidos" / f"{uf}.pedido").touch()
        return municipios.processar_pedidos_pendentes(dados, relogio_mono=lambda: agora[0])

    municipios.coletar_estado_sob_demanda = simulada
    try:
        for t in (100.0, 103.0, 106.0, 109.0):
            volta(t)
        assert tentativas["SP"] == 1 and (dados / "pedidos" / "SP.pedido").exists(), tentativas
        assert volta(109.0, "AC") == ["AC"]
        volta(111.0)  # 10 s passaram: 2a tentativa, recuo vira 20 s
        volta(129.0)
        assert tentativas["SP"] == 2, tentativas
        falhar[0] = False
        assert volta(132.0) == ["SP"] and not (dados / "pedidos" / "SP.pedido").exists()
        falhar[0] = True  # depois de um sucesso o recuo recomeça do zero
        volta(133.0)
        volta(144.0)
        assert tentativas["SP"] == 5, tentativas
    finally:
        municipios.coletar_estado_sob_demanda = original
        municipios.limpar_recuo_falhas_uf()
    return "4 marcadores em 9 s -> 1 tentativa; recuo 10 s, 20 s; zera no sucesso; AC não espera"


def teste_capital_na_primeira_janela() -> str:
    """Se a UF não cabe inteira na 1a janela, capital e cidades com METAR vão na frente; o arquivo não muda de ordem."""
    itens = [{"id": str(i), "nome": f"Cidade {i:03d}", "lat": -20.0 - i / 100, "lon": -45.0} for i in range(700)]
    itens.append({"id": "3550308", "nome": "São Paulo", "lat": -23.55, "lon": -46.63})
    original = municipios.buscar_metar_proximo
    # Faz de conta que há aeroporto perto das cidades entre -25,0 e -25,2.
    municipios.buscar_metar_proximo = lambda lat, _lon, obs: obs if -25.2 <= lat <= -25.0 else None
    try:
        pts = municipios._ordenar_pontos("SP", itens, [{"icao": "XXXX"}])
        sem_obs = municipios._ordenar_pontos("SP", itens, None)
    finally:
        municipios.buscar_metar_proximo = original
    assert pts[0]["chave"] == "mun:SP:3550308" and len(pts) == 701
    perto = [p for p in pts if -25.2 <= p["lat"] <= -25.0]
    assert len(perto) >= 20 and pts[1 : 1 + len(perto)] == perto
    assert sem_obs[0]["chave"] == "mun:SP:3550308" and sem_obs[1]["chave"] == "mun:SP:0"
    assert itens[-1]["id"] == "3550308"  # a lista de origem fica como estava
    return f"capital em 1o, {len(perto)} cidades com METAR em seguida, 701 pontos"


def teste_validador_formato() -> str:
    item = {"clima": {k: None for k in ("temperatura", "umidade", "chuva_mm", "vento_kmh", "atualizado_em", "estacao")}}
    item["clima"].update(fontes=[], observado=False, desatualizado=False, por_fonte={})
    antigo = {"gerado_em": "2026-11-30T10:00:00-03:00", "municipios": [item]}
    novo_sem_grupos = {"gerado_em": "2026-11-30T12:00:00-03:00", "municipios": [item]}
    misto = {"gerado_em": antigo["gerado_em"], "municipios": [item, {"clima": {**item["clima"], "vento": {}}}]}
    assert validar.eh_municipios_formato_antigo(antigo)
    assert not validar.eh_municipios_formato_antigo(novo_sem_grupos)
    assert not validar.eh_municipios_formato_antigo(misto)
    validar._validar_clima_v3(item["clima"], "antigo", formato_antigo=True)
    for ruim, kw in ((item["clima"], {}), ({**item["clima"], "temperatura": "x"}, {"formato_antigo": True})):
        try:
            validar._validar_clima_v3(ruim, "ruim", **kw)
        except AssertionError:
            continue
        raise AssertionError("o validador aceitou um arquivo errado")
    return "antigo aceito; novo sem grupos, misto ou com valor errado continuam falhando"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pasta-dados", type=Path, default=PASTA_COLETOR.parent / "dados")
    parser.add_argument("-k", default="", help="só testes cujo nome contenha este texto")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    urllib.request.urlopen = _rede_proibida

    sem_dados = [
        teste_teto_por_minuto, teste_atraso_entre_adquirir_e_enviar, teste_envio_preso_alem_da_janela,
        teste_429_retry_after_55, teste_429_sem_retry_after,
        teste_retry_after_maior_que_60, teste_prioridade, teste_reserva_diaria,
        teste_virada_do_dia_e_relogio, teste_complemento_desiste, teste_snapshot_nao_espera,
        teste_teto_por_hora, teste_recuo_falha_uf, teste_capital_na_primeira_janela,
        teste_validador_formato,
    ]
    com_dados = [
        teste_sp_do_zero, teste_mg_do_zero, teste_sp_apos_base, teste_mg_apos_base,
        teste_sp_e_mg_juntas, teste_encerrar_esperando_a_janela, teste_bloqueio_longo_nao_prende_pedido,
    ]
    falhas = 0
    pulados = 0
    # Clone limpo (ou CI): `dados/` não vai para o Git, então não há geografia para esses testes.
    tem_dados = (args.pasta_dados / "geo").is_dir() and (args.pasta_dados / "cache").is_dir()
    limitador_original = om.LIMITADOR_GLOBAL_OM
    for teste in sem_dados + com_dados:
        if args.k not in teste.__name__:
            continue
        if teste in com_dados and not tem_dados:
            pulados += 1
            print(f"PULOU {teste.__name__}: sem geografia em {args.pasta_dados} (precisa de dados/geo e dados/cache)", flush=True)
            continue
        try:
            detalhe = teste(args.pasta_dados) if teste in com_dados else teste()
            print(f"OK    {teste.__name__}: {detalhe}", flush=True)
        except Exception as exc:
            falhas += 1
            print(f"FALHA {teste.__name__}: {type(exc).__name__}: {exc}", flush=True)
        finally:
            om.LIMITADOR_GLOBAL_OM = limitador_original
    print(f"chamadas de rede tentadas: {len(CHAMADAS_DE_REDE)}" + "".join(f"\n  {u}" for u in CHAMADAS_DE_REDE[:5]))
    print(f"falhas: {falhas}, pulados: {pulados}")
    return 1 if falhas or CHAMADAS_DE_REDE else 0


if __name__ == "__main__":
    raise SystemExit(main())
