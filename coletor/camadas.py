"""Integrador das camadas animadas (contrato v3.4 B): agenda, índice e limpeza de `dados/camadas/`.

Cada camada é um módulo com `atualizar(pasta_camadas, agora) -> dict`. Aqui:
- cada chamada roda em thread própria; uma camada lenta ou travada não segura as outras nem a coleta;
- passou do limite de tempo, a camada é publicada como atrasada/indisponível e não é chamada de novo
  enquanto a chamada anterior não terminar;
- cada camada tem o seu intervalo (10 min; avisos 20 min); falha (exceção, tempo ou `indisponivel`)
  repete no intervalo normal e depois dobra até 1 h; sucesso volta ao intervalo normal;
- só este módulo grava `parcial/` e `indice.json`, e só ele apaga quadros.
"""
from __future__ import annotations

import importlib
import json
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from io_atomico import agora_br, gravar_json_atomico, ler_json

NOMES = ("satelite", "radar", "vento", "avisos")
MODULOS = {nome: f"camadas_{nome}" for nome in NOMES}
EXTENSAO = {"satelite": "jpg", "radar": "png", "vento": "json"}  # camadas com quadros
COBERTURA = "cobertura.png"

INTERVALO_SEG = {"satelite": 600.0, "radar": 600.0, "vento": 600.0, "avisos": 1200.0}
RECUO_MAXIMO_SEG = 3600.0
# Os observados baixam quadro a quadro (até 18 de satélite na primeira volta). Estourar o limite só
# marca a camada; o resultado que chegar depois ainda é aproveitado.
LIMITE_SEG = {"satelite": 300.0, "radar": 120.0, "vento": 180.0, "avisos": 90.0}
CARENCIA_SEG = 1200.0  # só apaga o que saiu do índice há mais de 20 min
TETO_DISCO = 60 * 1024 * 1024
REVISAO_SEG = 30.0  # envelhecimento do índice e limpeza quando nenhuma camada respondeu

IDADE_MAXIMA = {
    "satelite": timedelta(minutes=60),
    "radar": timedelta(minutes=30),
    "vento": timedelta(hours=11),
    "avisos": timedelta(minutes=45),
}
MOTIVO_ATRASO = {
    "satelite": "o último quadro tem mais de 60 min",
    "radar": "o último quadro tem mais de 30 min",
    "vento": "a rodada tem mais de 11 h",
    "avisos": "a última consulta tem mais de 45 min",
}


def _log(mensagem: str) -> None:
    print(f"[camadas] {mensagem}", file=sys.stderr, flush=True)


def padrao_quadro(nome: str) -> re.Pattern[str]:
    return re.compile(rf"\d{{8}}T\d{{4}}Z\.{EXTENSAO[nome]}", re.ASCII)


def _instante(texto: Any) -> datetime | None:
    if not isinstance(texto, str):
        return None
    try:
        valor = datetime.fromisoformat(texto)
    except ValueError:
        return None
    return valor if valor.tzinfo else None


def _arquivo_bom(caminho: Path) -> bool:
    """Arquivo comum (não link), não vazio."""
    try:
        return not caminho.is_symlink() and caminho.is_file() and caminho.stat().st_size > 0
    except OSError:
        return False


def bloco_vazio(nome: str, motivo: str) -> dict[str, Any]:
    bloco: dict[str, Any] = {"estado": "indisponivel", "motivo": motivo, "fonte": None, "credito": None,
                             "link": None, "atualizado_em": None}
    if nome == "avisos":
        bloco["total"] = None
        return bloco
    if nome == "vento":
        bloco.update(modelo=None, rodada=None, bbox_graus=None, quadros=[])
        return bloco
    bloco.update(bbox_3857=None, quadros=[])
    if nome == "radar":
        bloco["cobertura"] = None
    return bloco


def validar_bloco(nome: str, bloco: Any, pasta: Path) -> dict[str, Any]:
    """Confere o que um módulo devolveu. Formato errado é erro de programação (`ValueError`).

    Quadro cujo arquivo não existe, está vazio ou é link é retirado (quadro pela metade).
    """
    if not isinstance(bloco, dict):
        raise ValueError("o módulo não devolveu um objeto")
    bloco = {k: v for k, v in bloco.items() if not str(k).startswith("_")}
    # Campo do contrato que o módulo não mandou sai como null, nunca com um valor inventado.
    for chave, padrao in bloco_vazio(nome, "").items():
        if chave not in ("estado", "motivo", "quadros"):
            bloco.setdefault(chave, padrao)
    if bloco.get("estado") not in ("ok", "atrasado", "indisponivel"):
        raise ValueError(f"estado inválido: {bloco.get('estado')!r}")
    motivo = bloco.get("motivo")
    if motivo is not None and not isinstance(motivo, str):
        raise ValueError("motivo não é texto")
    if bloco["estado"] == "ok":
        bloco["motivo"] = None
    elif not motivo:
        bloco["motivo"] = "a fonte não informou o motivo"
    else:
        bloco["motivo"] = motivo[:300]

    if nome == "avisos":
        if bloco.get("atualizado_em") is None:
            bloco["total"] = None  # nunca houve consulta: 0 seria lido como "sem avisos"
        total = bloco.setdefault("total", None)
        if total is not None and (not isinstance(total, int) or isinstance(total, bool) or total < 0):
            raise ValueError(f"total inválido: {total!r}")
    else:
        quadros = bloco.get("quadros")
        if not isinstance(quadros, list):
            raise ValueError("quadros não é uma lista")
        padrao = padrao_quadro(nome)
        bons: dict[str, tuple[datetime, dict[str, Any]]] = {}
        for quadro in quadros:
            if not isinstance(quadro, dict):
                raise ValueError("quadro não é um objeto")
            arquivo, horario = quadro.get("arquivo"), _instante(quadro.get("horario"))
            if not isinstance(arquivo, str) or not padrao.fullmatch(arquivo) or horario is None:
                raise ValueError(f"quadro inválido: {quadro!r}")
            if _arquivo_bom(pasta / nome / arquivo):
                bons[arquivo] = (horario, quadro)
            else:
                _log(f"{nome}: quadro {arquivo} sem arquivo utilizável; fora do índice")
        bloco["quadros"] = [q for _, q in sorted(bons.values(), key=lambda par: par[0])]
        if nome == "radar":
            cobertura = bloco.get("cobertura")
            if cobertura != COBERTURA or not _arquivo_bom(pasta / "radar" / COBERTURA):
                bloco["cobertura"] = None
    json.dumps(bloco, allow_nan=False)  # NaN ou tipo estranho não pode ir para o índice
    return bloco


def publicar_bloco(nome: str, bloco: dict[str, Any], agora: datetime) -> dict[str, Any]:
    """Aplica o envelhecimento do contrato, mesmo que o módulo não responda há horas."""
    if nome != "avisos" and not bloco.get("quadros"):
        if bloco["estado"] == "indisponivel":
            return bloco
        return {**bloco, "estado": "indisponivel", "motivo": bloco.get("motivo") or "sem quadro utilizável"}
    if bloco["estado"] != "ok":
        return bloco
    if nome == "avisos":
        referencia = _instante(bloco.get("atualizado_em"))
    elif nome == "vento":
        referencia = _instante(bloco.get("rodada"))
    else:
        referencia = _instante(bloco["quadros"][-1]["horario"])
    if referencia is None:
        return {**bloco, "estado": "atrasado", "motivo": "sem horário de referência"}
    if agora - referencia > IDADE_MAXIMA[nome]:
        return {**bloco, "estado": "atrasado", "motivo": MOTIVO_ATRASO[nome]}
    return bloco


class _Camada:
    def __init__(self, nome: str) -> None:
        self.nome = nome
        self.bloco: dict[str, Any] = bloco_vazio(nome, "ainda não coletado")
        self.thread: threading.Thread | None = None
        self.caixa: list = []  # [(deu certo, bloco ou exceção)] quando a thread termina
        self.inicio = 0.0
        self.estourou = False
        self.proxima = 0.0
        self.falhas = 0

    def rodando(self) -> bool:
        return self.thread is not None


class VigiaCamadas:
    """Coordenador. `passo()` nunca bloqueia; a thread própria o chama a cada segundo."""

    def __init__(
        self,
        pasta_dados: Path,
        *,
        somente_cache: bool = False,
        parada: threading.Event | None = None,
        relogio: Callable[[], datetime] = agora_br,
        mono: Callable[[], float] = time.monotonic,
        funcoes: dict[str, Callable[[Path, datetime], dict[str, Any]]] | None = None,
        limites: dict[str, float] | None = None,
    ) -> None:
        self.pasta = pasta_dados / "camadas"
        self.somente_cache = somente_cache
        self.parada = parada or threading.Event()
        self.relogio = relogio
        self.mono = mono
        self.funcoes = funcoes  # só os testes trocam
        self.limites = {**LIMITE_SEG, **(limites or {})}
        self.camadas = {nome: _Camada(nome) for nome in NOMES}
        self._fora_do_indice: dict[Path, tuple[float, int]] = {}  # caminho -> (desde, mtime_ns)
        self._indice_gravado: dict[str, Any] | None = None
        self._proxima_revisao = 0.0
        self._carregado = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # --- chamada de um módulo -------------------------------------------------

    def _funcao(self, nome: str) -> Callable[[Path, datetime], dict[str, Any]]:
        if self.funcoes is not None:
            return self.funcoes[nome]
        importlib.invalidate_caches()  # o arquivo pode ter chegado depois de o coletor subir
        modulo = importlib.import_module(MODULOS[nome])
        if nome == "vento":
            return lambda pasta, agora: modulo.atualizar(pasta, agora, parada=self.parada)
        return modulo.atualizar

    def _trabalhar(self, camada: _Camada, agora: datetime, caixa: list) -> None:
        try:
            caixa.append((True, self._funcao(camada.nome)(self.pasta, agora)))
        except Exception as erro:  # isola a camada; o registro sai no coordenador
            caixa.append((False, erro))

    def _disparar(self, camada: _Camada) -> None:
        caixa: list = []
        camada.estourou = False
        camada.inicio = self.mono()
        camada.caixa = caixa
        camada.thread = threading.Thread(
            target=self._trabalhar, args=(camada, self.relogio(), caixa),
            name=f"camada-{camada.nome}", daemon=True)
        camada.thread.start()

    def _agendar(self, camada: _Camada, falhou: bool) -> None:
        camada.falhas = camada.falhas + 1 if falhou else 0
        espera = INTERVALO_SEG[camada.nome]
        if camada.falhas > 1:
            espera = min(RECUO_MAXIMO_SEG, espera * 2 ** (camada.falhas - 1))
        camada.proxima = camada.inicio + espera

    def _manter_anterior(self, camada: _Camada, motivo: str) -> None:
        tem_dados = bool(camada.bloco.get("quadros")) or (
            camada.nome == "avisos" and camada.bloco.get("atualizado_em") is not None)
        camada.bloco = {**camada.bloco, "estado": "atrasado" if tem_dados else "indisponivel",
                        "motivo": motivo[:300]}

    def _recolher(self, camada: _Camada) -> bool:
        """Trata a camada em andamento; devolve `True` se o bloco dela mudou."""
        assert camada.thread is not None
        if camada.thread.is_alive():
            limite = self.limites[camada.nome]
            if not camada.estourou and self.mono() - camada.inicio > limite:
                camada.estourou = True
                _log(f"{camada.nome}: sem resposta há mais de {limite:g} s; as outras camadas seguem")
                self._manter_anterior(camada, f"a coleta não respondeu em {limite:g} s")
                return True
            return False
        camada.thread = None
        deu_certo, valor = camada.caixa[0] if camada.caixa else (False, RuntimeError("terminou sem resultado"))
        falhou = True
        if deu_certo:
            try:
                bloco = validar_bloco(camada.nome, valor, self.pasta)
                falhou = bool(valor.get("_falha")) or bloco["estado"] == "indisponivel"
                camada.bloco = bloco
                self._gravar_parcial(camada)
            except Exception as erro:
                _log(f"{camada.nome}: bloco recusado: {type(erro).__name__}: {erro}")
                self._manter_anterior(camada, "a coleta devolveu um resultado inválido")
        elif isinstance(valor, ModuleNotFoundError) and valor.name == MODULOS[camada.nome]:
            camada.bloco = bloco_vazio(camada.nome, "módulo da camada ainda não instalado")
            falhou = False  # procurar o arquivo de novo não custa rede: sem recuo
        else:
            _log(f"{camada.nome}: {type(valor).__name__}: {valor}")
            self._manter_anterior(camada, f"erro na coleta ({type(valor).__name__})")
        self._agendar(camada, falhou)
        return True

    # --- índice, parcial e limpeza --------------------------------------------

    def _gravar_parcial(self, camada: _Camada) -> None:
        gravar_json_atomico(self.pasta / "parcial" / f"{camada.nome}.json", camada.bloco)

    def carregar(self) -> None:
        """Recupera os blocos da execução anterior; parcial ilegível ou inválido é ignorado."""
        if self._carregado:
            return
        self._carregado = True
        for nome, camada in self.camadas.items():
            caminho = self.pasta / "parcial" / f"{nome}.json"
            if not caminho.is_file():
                continue
            try:
                camada.bloco = validar_bloco(nome, ler_json(caminho), self.pasta)
            except (OSError, ValueError, TypeError) as erro:
                _log(f"parcial/{nome}.json ignorado: {erro}")

    def _tamanho(self, nome: str, arquivo: str) -> int:
        try:
            return (self.pasta / nome / arquivo).stat().st_size
        except OSError:
            return 0

    def _respeitar_teto(self) -> None:
        """Se o que está no índice passa do teto de disco, saem os quadros observados mais antigos."""
        total = sum(self._tamanho(nome, q["arquivo"])
                    for nome in EXTENSAO for q in self.camadas[nome].bloco.get("quadros", []))
        for nome in ("satelite", "radar"):
            camada = self.camadas[nome]
            quadros = list(camada.bloco.get("quadros", []))
            cortados = 0
            while total > TETO_DISCO and len(quadros) > 1:
                total -= self._tamanho(nome, quadros.pop(0)["arquivo"])
                cortados += 1
            if cortados:
                camada.bloco = {**camada.bloco, "quadros": quadros}
                _log(f"{nome}: {cortados} quadros antigos fora do índice pelo teto de disco")

    def gravar_indice(self) -> bool:
        """Grava `indice.json` se as camadas mudaram (ou se o arquivo sumiu)."""
        self._respeitar_teto()
        agora = self.relogio()
        camadas = {nome: publicar_bloco(nome, c.bloco, agora) for nome, c in self.camadas.items()}
        destino = self.pasta / "indice.json"
        if camadas == self._indice_gravado and destino.is_file():
            return False
        gravar_json_atomico(destino, {"gerado_em": agora.isoformat(timespec="seconds"), "camadas": camadas})
        self._indice_gravado = camadas
        return True

    def limpar(self) -> list[Path]:
        """Apaga quadros fora do índice há mais de 20 min e temporários esquecidos."""
        apagados: list[Path] = []
        agora_mono = self.mono()
        for pasta in (self.pasta, self.pasta / "parcial", *(self.pasta / n for n in EXTENSAO)):
            if pasta.is_symlink() or not pasta.is_dir():
                continue
            nome = pasta.name
            camada = self.camadas.get(nome) if pasta.parent == self.pasta else None
            # Passada em andamento: ela escreve quadros que só entram no índice quando termina.
            # Nada dessa camada é apagado, mas a contagem dos 20 min NÃO é zerada (zerar a cada
            # passada, de 10 em 10 min, impedia a contagem de chegar ao fim e nada era apagado).
            em_andamento = camada is not None and camada.rodando() and not camada.estourou
            # Passada estourada ainda pode estar gravando: o que foi escrito há menos de 20 min fica.
            gravando = camada is not None and camada.rodando() and camada.estourou
            referidos = set()
            if nome in EXTENSAO and camada is not None:
                referidos = {q["arquivo"] for q in camada.bloco.get("quadros", [])}
            for caminho in pasta.iterdir():
                try:
                    if caminho.is_symlink() or not caminho.is_file():
                        continue
                    info = caminho.stat()
                    if caminho.suffix == ".tmp":
                        if time.time() - info.st_mtime > CARENCIA_SEG:
                            caminho.unlink()
                            apagados.append(caminho)
                        continue
                    if camada is None or nome not in EXTENSAO or not padrao_quadro(nome).fullmatch(caminho.name):
                        continue
                    if caminho.name in referidos:
                        self._fora_do_indice.pop(caminho, None)
                        continue
                    desde, mtime = self._fora_do_indice.get(caminho, (agora_mono, info.st_mtime_ns))
                    if mtime != info.st_mtime_ns:  # regravado: a contagem recomeça
                        desde = agora_mono
                    self._fora_do_indice[caminho] = (desde, info.st_mtime_ns)
                    if em_andamento or (gravando and time.time() - info.st_mtime < CARENCIA_SEG):
                        continue
                    if agora_mono - desde > CARENCIA_SEG:
                        caminho.unlink()
                        self._fora_do_indice.pop(caminho, None)
                        apagados.append(caminho)
                except OSError as erro:
                    _log(f"limpeza de {caminho.name}: {erro}")
        return apagados

    # --- laço -----------------------------------------------------------------

    def passo(self) -> bool:
        """Dispara o que venceu e recolhe o que terminou. Devolve `True` se gravou o índice."""
        with self._lock:
            self.carregar()
            mudou = False
            for camada in self.camadas.values():
                try:
                    if camada.rodando():
                        mudou = self._recolher(camada) or mudou
                    elif self.mono() >= camada.proxima and not self.parada.is_set():
                        self._disparar(camada)
                except Exception as erro:  # ex.: disco cheio ao gravar o parcial
                    _log(f"{camada.nome}: {type(erro).__name__}: {erro}")
            if not mudou and self.mono() < self._proxima_revisao:
                return False
            if not mudou and self._proxima_revisao == 0.0:
                self._proxima_revisao = self.mono() + REVISAO_SEG
                try:
                    self.limpar()  # retomada: já começa a contar o que ficou fora do índice
                except Exception as erro:
                    _log(f"limpeza: {type(erro).__name__}: {erro}")
                return False  # primeira volta: nada para publicar ainda
            self._proxima_revisao = self.mono() + REVISAO_SEG
            try:
                gravou = self.gravar_indice()
                self.limpar()
                return gravou
            except Exception as erro:
                _log(f"índice ou limpeza: {type(erro).__name__}: {erro}")
                return False

    def uma_volta(self) -> None:
        """Modo `--uma-vez`: uma chamada por camada, esperando até o limite de cada uma."""
        if self.somente_cache:
            return
        self.passo()
        while not self.parada.is_set():
            pendentes = [c for c in self.camadas.values() if c.rodando() and not c.estourou]
            if not pendentes:
                break
            pendentes[0].thread.join(timeout=0.2)
            self.passo()
        self.passo()

    def _laco(self) -> None:
        while not self.parada.is_set():
            try:
                self.passo()
            except Exception as erro:
                _log(f"erro no laço: {type(erro).__name__}: {erro}")
            if self.parada.wait(timeout=1.0):
                break

    def iniciar(self) -> None:
        if self.somente_cache:
            return  # sem rede não há o que atualizar; o índice existente fica como está
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._laco, name="vigia-camadas", daemon=True)
            self._thread.start()

    def encerrar(self, timeout: float = 5.0) -> None:
        """Para o coordenador. Chamadas presas em rede são threads daemon e morrem com o processo."""
        self.parada.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
