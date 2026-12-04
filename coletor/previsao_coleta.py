"""Previsão de hoje e da semana (contrato v3.5 / v3.6): liga o cálculo aos provedores e arquivos.

- Capitais: usa a série da MET que a coleta-base já baixou (nenhuma requisição MET extra) e os
  6 dias do CPTEC. Grava `dados/previsao/capitais.json` e guarda horas em `dados/previsao/hoje/{UF}.json`.
- Cidades e RAs: atende `dados/pedidos/previsao/{id}.pedido`, guarda horas em
  `dados/previsao/hoje/{id}.json` e grava `dados/previsao/municipios/{id}.json`.

Roda em thread própria: nada daqui pode atrasar ou derrubar a coleta-base nem os `{UF}.pedido`.
"""
from __future__ import annotations

import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import previsao_calculo as pc
from ibge import CAPITAIS_UF, carregar_municipios_uf
from io_atomico import agora_br, gravar_json_atomico, ler_json
from prov_cptec import coletar_semana_cptec
from prov_met_norway import ler_serie_met, obter_serie_met

INTERVALO_SEG = 2.0
MAX_PEDIDOS_PARALELOS = 4
_ID_VALIDO = re.compile(r"(\d{7}|RA-[IVXLCDM]+)")
_UF_POR_CODIGO = {str(info["codigo_ibge"]): uf for uf, info in CAPITAIS_UF.items()}
_OFFSETS_BR = tuple(timezone(timedelta(hours=h)) for h in sorted(set(pc.FUSOS.values())))
_lock_hoje = threading.Lock()
_lock_limpeza = threading.Lock()
_assinaturas_limpas: dict[Path, tuple[str, ...]] = {}


def _log(mensagem: str) -> None:
    print(f"[previsao] {mensagem}", file=sys.stderr, flush=True)


def montar_de_serie(
    serie: dict[str, Any],
    fuso: str,
    agora: datetime,
    cptec_dias: list | None,
    horas_guardadas: list | None = None,
) -> dict[str, Any]:
    """Objeto `previsao` do contrato a partir da série guardada. `ValueError` se ela não servir."""
    expira_ts = float(serie["expires_ts"])
    _, tz = pc.resolver_fuso(fuso)
    valido_ate = datetime.fromtimestamp(expira_ts, tz).isoformat(timespec="seconds")
    previsao = pc.montar_previsao(
        serie["timeseries"], fuso, agora, serie.get("updated_at"), valido_ate, cptec_dias,
        horas_guardadas,
    )
    com_marca: dict[str, Any] = {}
    for chave, valor in previsao.items():
        com_marca[chave] = valor
        if chave == "valido_ate":  # mesma posição do exemplo do contrato
            com_marca["desatualizado"] = agora.timestamp() >= expira_ts
    return com_marca


def _ler_objeto(caminho: Path) -> dict[str, Any] | None:
    if not caminho.is_file():
        return None
    try:
        lido = ler_json(caminho)
    except (OSError, ValueError) as erro:
        _log(f"aviso: {caminho.name} ilegível ({erro})")
        return None
    return lido if isinstance(lido, dict) else None


def _fuso_da_chave(chave: str) -> str | None:
    """Fuso canônico esperado para `{UF}.json` ou `{id}.json` em `previsao/hoje/`."""
    if chave in pc.FUSO_POR_UF:
        return pc.resolver_fuso(chave)[0]
    if not _ID_VALIDO.fullmatch(chave):
        return None
    uf = "DF" if chave.startswith("RA-") else _UF_POR_CODIGO.get(chave[:2])
    return None if uf is None else pc.fuso_do_municipio(chave, uf)


def _assinatura_datas(agora: datetime) -> tuple[str, ...]:
    return tuple(agora.astimezone(tz).date().isoformat() for tz in _OFFSETS_BR)


def limpar_hoje_antigos(pasta_dados: Path, agora: datetime) -> int:
    """Remove de `previsao/hoje/` arquivos de datas locais passadas ou ilegíveis.

    Cada arquivo é conferido no próprio fuso local (Acre, Manaus, Brasília, Noronha), sem apagar
    o dia corrente de nenhum fuso na virada.
    """
    pasta_hoje = pasta_dados / "previsao" / "hoje"
    removidos = 0
    with _lock_hoje:
        if pasta_hoje.is_dir():
            for arquivo in sorted(pasta_hoje.glob("*.json")):
                if not arquivo.is_file():
                    continue
                apagar = False
                try:
                    lido = ler_json(arquivo)
                except (OSError, ValueError) as erro:
                    _log(f"aviso: hoje/{arquivo.name} ilegível ({erro}); descartado")
                    apagar = True
                    lido = None
                if not apagar:
                    fuso_chave = _fuso_da_chave(arquivo.stem)
                    data_arq = lido.get("data") if isinstance(lido, dict) else None
                    fuso_arq = lido.get("fuso") if isinstance(lido, dict) else None
                    horas_arq = lido.get("horas") if isinstance(lido, dict) else None
                    if (
                        fuso_chave is None
                        or not isinstance(data_arq, str)
                        or not isinstance(fuso_arq, str)
                        or not isinstance(horas_arq, list)
                    ):
                        _log(f"aviso: hoje/{arquivo.name} com formato inválido; descartado")
                        apagar = True
                    else:
                        try:
                            date.fromisoformat(data_arq)
                            nome_fuso, tz = pc.resolver_fuso(fuso_arq)
                        except ValueError as erro:
                            _log(f"aviso: hoje/{arquivo.name} inválido ({erro}); descartado")
                            apagar = True
                        else:
                            if nome_fuso != fuso_chave:
                                _log(
                                    f"aviso: hoje/{arquivo.name} com fuso {nome_fuso} != {fuso_chave}; descartado"
                                )
                                apagar = True
                            elif data_arq != agora.astimezone(tz).date().isoformat():
                                apagar = True
                if apagar:
                    try:
                        arquivo.unlink(missing_ok=True)
                        removidos += 1
                    except OSError as erro:
                        _log(f"não consegui apagar hoje/{arquivo.name}: {erro}")
    with _lock_limpeza:
        _assinaturas_limpas[pasta_dados.resolve()] = _assinatura_datas(agora)
    return removidos


def _garantir_limpeza_hoje(pasta_dados: Path, agora: datetime) -> None:
    chave_pasta = pasta_dados.resolve()
    atual = _assinatura_datas(agora)
    with _lock_limpeza:
        anterior = _assinaturas_limpas.get(chave_pasta)
    if anterior != atual:
        limpar_hoje_antigos(pasta_dados, agora)


def _ler_guardadas_hoje(arquivo: Path, nome_fuso: str, data_hoje: str) -> list[Any]:
    """Horas guardadas da mesma `data_hoje` e `nome_fuso`; arquivo ilegível ou de outro dia é ignorado."""
    if not arquivo.is_file():
        return []
    try:
        lido = ler_json(arquivo)
    except (OSError, ValueError) as erro:
        _log(f"aviso: hoje/{arquivo.name} ilegível ({erro}); ignorado")
        return []
    if not isinstance(lido, dict):
        _log(f"aviso: hoje/{arquivo.name} não é objeto; ignorado")
        return []
    data_arq = lido.get("data")
    fuso_arq = lido.get("fuso")
    horas = lido.get("horas")
    if not isinstance(data_arq, str) or not isinstance(fuso_arq, str) or not isinstance(horas, list):
        _log(f"aviso: hoje/{arquivo.name} com campos inválidos; ignorado")
        return []
    try:
        date.fromisoformat(data_arq)
        fuso_resolvido, _ = pc.resolver_fuso(fuso_arq)
    except ValueError as erro:
        _log(f"aviso: hoje/{arquivo.name} inválido ({erro}); ignorado")
        return []
    if fuso_resolvido != nome_fuso:
        _log(f"aviso: hoje/{arquivo.name} com fuso {fuso_resolvido} != {nome_fuso}; ignorado")
        return []
    if data_arq != data_hoje:
        return []
    return horas


def _guardadas_de_hoje(pasta_dados: Path, chave: str, fuso: str, agora: datetime) -> list[Any]:
    """Horas guardadas de hoje (só leitura). Qualquer problema vira lista vazia."""
    try:
        nome_fuso, tz = pc.resolver_fuso(fuso)
        arquivo = pasta_dados / "previsao" / "hoje" / f"{chave}.json"
        with _lock_hoje:
            return _ler_guardadas_hoje(arquivo, nome_fuso, agora.astimezone(tz).date().isoformat())
    except Exception as erro:
        _log(f"hoje {chave}: guardadas ignoradas ({type(erro).__name__}: {erro})")
        return []


def podar_passados(previsao: dict[str, Any], fuso: str, agora: datetime) -> dict[str, Any] | None:
    """Previsão anterior mantida de um dia para o outro: sai tudo de datas locais já passadas.

    Dias e horas anteriores a hoje saem; `hoje` de outra data vira `null`. Sem nenhum dia que
    reste, `None` (a tela mostra "sem previsão"). Não inventa nem completa nada.
    """
    _, tz = pc.resolver_fuso(fuso)
    hoje = agora.astimezone(tz).date().isoformat()
    dias = [d for d in previsao.get("dias", []) if isinstance(d, dict) and str(d.get("data")) >= hoje]
    if not dias:
        return None
    datas = {d["data"] for d in dias}
    podada = {**previsao, "dias": dias,
              "horas": [h for h in previsao.get("horas", []) if str(h.get("hora"))[:10] in datas]}
    atual = podada.get("hoje")
    if isinstance(atual, dict) and atual.get("data") != hoje:
        podada["hoje"] = None
    return podada


def _integrar_hoje(
    pasta_dados: Path,
    chave: str,
    fuso: str,
    novas_horas: list[dict[str, Any]],
    agora: datetime,
) -> dict[str, Any] | None:
    """Mescla e guarda as horas de hoje em `previsao/hoje/{chave}.json` e monta `previsao.hoje`.

    Qualquer falha aqui registra o motivo e devolve `None`, sem derrubar a previsão nem a coleta.
    """
    try:
        nome_fuso, tz = pc.resolver_fuso(fuso)
        data_hoje = agora.astimezone(tz).date().isoformat()
        arquivo = pasta_dados / "previsao" / "hoje" / f"{chave}.json"
        with _lock_hoje:
            guardadas = _ler_guardadas_hoje(arquivo, nome_fuso, data_hoje)
            mescladas = pc.mesclar_horas_hoje(guardadas, novas_horas, nome_fuso, agora)
            if mescladas == guardadas and arquivo.is_file():
                pass  # resposta repetida (304 ou cache): regravar o mesmo conteúdo só gasta disco
            elif mescladas:
                gravar_json_atomico(arquivo, {"data": data_hoje, "fuso": nome_fuso, "horas": mescladas})
            elif arquivo.is_file():
                arquivo.unlink(missing_ok=True)
        return pc.montar_hoje(mescladas, nome_fuso, agora)
    except Exception as erro:
        _log(f"hoje {chave}: {type(erro).__name__}: {erro}")
        return None


def _semana_cptec(
    capitais: list[dict[str, Any]], pasta_cache: Path, agora: datetime, somente_cache: bool
) -> dict[str, list]:
    try:
        por_uf = coletar_semana_cptec(
            {c["uf"]: c["nome"] for c in capitais}, pasta_cache, agora, somente_cache=somente_cache
        )
        for uf, itens in por_uf.items():
            for motivo in pc.validar_cptec(itens)[1]:
                _log(f"CPTEC {uf}: item descartado: {motivo}")
        return por_uf
    except Exception as erro:  # sem CPTEC a previsão da MET continua valendo
        _log(f"CPTEC de 6 dias indisponível: {erro}")
        return {}


def gerar_capitais(
    pasta_dados: Path,
    capitais: list[dict[str, Any]],
    agora: datetime,
    *,
    somente_cache: bool = False,
) -> int:
    """Grava `capitais.json` e devolve quantas capitais saíram de dado novo.

    `capitais`: `[{"uf", "nome", "lat", "lon"}]`. Capital sem série utilizável mantém a previsão
    anterior marcada como desatualizada, sem os dias já passados (ou `null`).
    """
    try:
        _garantir_limpeza_hoje(pasta_dados, agora)
    except Exception as erro:
        _log(f"erro na limpeza de hoje: {type(erro).__name__}: {erro}")

    pasta_cache = pasta_dados / "cache"
    arquivo = pasta_dados / "previsao" / "capitais.json"
    anterior = _ler_objeto(arquivo) or {}
    previsao_anterior = {
        item.get("uf"): item.get("previsao")
        for item in anterior.get("itens", [])
        if isinstance(item, dict)
    }
    cptec = _semana_cptec(capitais, pasta_cache, agora, somente_cache)

    itens: list[dict[str, Any]] = []
    novas = 0
    for capital in capitais:
        uf = capital["uf"]
        try:
            serie = ler_serie_met(pasta_cache, capital["lat"], capital["lon"])
            if serie is None:
                raise ValueError("a série da MET ainda não foi baixada")
            itens_cptec = cptec.get(uf)
            nome_fuso = pc.resolver_fuso(uf)[0]
            previsao: dict[str, Any] | None = montar_de_serie(
                serie, nome_fuso, agora, itens_cptec if isinstance(itens_cptec, list) else None,
                _guardadas_de_hoje(pasta_dados, uf, nome_fuso, agora),
            )
            previsao["hoje"] = _integrar_hoje(pasta_dados, uf, nome_fuso, previsao["horas"], agora)
            novas += 1
        except Exception as erro:  # uma capital com problema não derruba as outras
            _log(f"capital {uf}: {erro}")
            previsao = previsao_anterior.get(uf)
            if isinstance(previsao, dict):
                previsao = podar_passados({**previsao, "desatualizado": True}, uf, agora)
        itens.append({"uf": uf, "nome": capital["nome"], "lat": capital["lat"], "lon": capital["lon"],
                      "previsao": previsao})

    # Sem previsão nenhuma não se cria arquivo, mas o que existe é trocado: dias passados não ficam.
    if any(item["previsao"] for item in itens) or arquivo.is_file():
        gravar_json_atomico(arquivo, {"gerado_em": agora.isoformat(timespec="seconds"), "itens": itens})
    return novas


def _localizar(
    id_cidade: str, pasta_dados: Path, agora: datetime, somente_cache: bool
) -> tuple[str, float, float]:
    uf = "DF" if id_cidade.startswith("RA-") else _UF_POR_CODIGO.get(id_cidade[:2])
    if uf is None:
        raise ValueError(f"código de UF desconhecido no id {id_cidade}")
    for item in carregar_municipios_uf(uf, pasta_dados, agora, somente_cache=somente_cache):
        if str(item["id"]) == id_cidade:
            return uf, float(item["lat"]), float(item["lon"])
    raise ValueError(f"cidade {id_cidade} não existe em {uf}")


def atender_cidade(
    pasta_dados: Path, id_cidade: str, agora: datetime, *, somente_cache: bool = False
) -> bool:
    """Grava a previsão da cidade. `False` se não foi possível atualizar (o erro vai para o log).

    Com falha, o arquivo que já existe (ou o montado de uma série antiga) fica `desatualizado`.
    """
    try:
        _garantir_limpeza_hoje(pasta_dados, agora)
    except Exception as erro:
        _log(f"erro na limpeza de hoje: {type(erro).__name__}: {erro}")

    arquivo = pasta_dados / "previsao" / "municipios" / f"{id_cidade}.json"
    try:
        uf, lat, lon = _localizar(id_cidade, pasta_dados, agora, somente_cache)
        pasta_cache = pasta_dados / "cache"
        if somente_cache:
            serie, erro = ler_serie_met(pasta_cache, lat, lon), None
        else:
            serie, erro = obter_serie_met(lat, lon, pasta_cache, agora)
        if serie is None:
            raise RuntimeError(erro or "sem série da MET em cache")
        nome_fuso = pc.fuso_do_municipio(id_cidade, uf)
        previsao = montar_de_serie(
            serie, nome_fuso, agora, None, _guardadas_de_hoje(pasta_dados, id_cidade, nome_fuso, agora)
        )
        if erro:
            previsao["desatualizado"] = True
        previsao["hoje"] = _integrar_hoje(pasta_dados, id_cidade, nome_fuso, previsao["horas"], agora)
        gravar_json_atomico(arquivo, previsao)
        if erro:
            _log(f"{id_cidade}: MET falhou ({erro}); gravada a série anterior como desatualizada")
        return erro is None
    except Exception as exc:
        _log(f"{id_cidade}: {type(exc).__name__}: {exc}")
        antiga = _ler_objeto(arquivo)
        if antiga is not None:
            try:
                fuso_antigo = pc.fuso_do_municipio(id_cidade, "DF" if id_cidade.startswith("RA-")
                                                   else _UF_POR_CODIGO[id_cidade[:2]])
                podada = podar_passados({**antiga, "desatualizado": True}, fuso_antigo, agora)
            except Exception as erro_poda:
                _log(f"{id_cidade}: não consegui podar a previsão anterior ({erro_poda})")
                podada = {**antiga, "desatualizado": True}
            if podada is None:  # só restam dias passados: nunca aparecer como hoje
                arquivo.unlink(missing_ok=True)
            elif podada != antiga:
                gravar_json_atomico(arquivo, podada)
        return False


def processar_pedidos_previsao(
    pasta_dados: Path,
    *,
    somente_cache: bool = False,
    parada: threading.Event | None = None,
    relogio: Callable[[], datetime] = agora_br,
) -> list[str]:
    """Atende (ou descarta) todos os marcadores. Com falha o marcador também sai: o servidor recria.

    Devolve os ids atualizados. Só o encerramento do coletor deixa marcadores para a próxima vez.
    """
    try:
        _garantir_limpeza_hoje(pasta_dados, relogio())
    except Exception as erro:
        _log(f"erro na limpeza de hoje: {type(erro).__name__}: {erro}")

    pasta = pasta_dados / "pedidos" / "previsao"
    if not pasta.is_dir():
        return []

    def apagar(marcador: Path) -> None:
        try:
            marcador.unlink(missing_ok=True)
        except OSError as erro:
            _log(f"não consegui apagar {marcador.name}: {erro}")

    validos: list[Path] = []
    for marcador in sorted(pasta.glob("*.pedido")):
        if _ID_VALIDO.fullmatch(marcador.stem):
            validos.append(marcador)
        else:
            _log(f"marcador com id inválido descartado: {marcador.name}")
            apagar(marcador)

    def atender(marcador: Path) -> str | None:
        if parada is not None and parada.is_set():
            return None
        ok = False
        try:
            ok = atender_cidade(pasta_dados, marcador.stem, relogio(), somente_cache=somente_cache)
        except Exception as erro:  # ex.: disco cheio ao marcar desatualizado
            _log(f"{marcador.stem}: {type(erro).__name__}: {erro}")
        apagar(marcador)
        return marcador.stem if ok else None

    if not validos:
        return []
    with ThreadPoolExecutor(max_workers=MAX_PEDIDOS_PARALELOS, thread_name_prefix="previsao-cid") as pool:
        return [id_ for id_ in pool.map(atender, validos) if id_]


class VigiaPrevisao:
    """Thread que gera as capitais quando a coleta-base avisa e atende os pedidos de cidade."""

    def __init__(
        self,
        pasta_dados: Path,
        *,
        somente_cache: bool = False,
        parada: threading.Event | None = None,
        intervalo_seg: float = INTERVALO_SEG,
        relogio: Callable[[], datetime] = agora_br,
    ) -> None:
        self.pasta_dados = pasta_dados
        self.somente_cache = somente_cache
        self.parada = parada or threading.Event()
        self.intervalo_seg = intervalo_seg
        self.relogio = relogio
        self._capitais: list[dict[str, Any]] = []
        self._capitais_pendentes = threading.Event()
        self._lock_volta = threading.Lock()
        self._assinatura_datas: tuple[str, ...] | None = None
        self._thread: threading.Thread | None = None

    def definir_capitais(self, capitais: list[dict[str, Any]]) -> None:
        self._capitais = list(capitais)

    def solicitar_capitais(self) -> None:
        """Chamado pela coleta-base depois da MET; só levanta um aviso, não bloqueia."""
        self._capitais_pendentes.set()

    def uma_volta(self) -> None:
        with self._lock_volta:
            try:
                agora_volta = self.relogio()
                atual = _assinatura_datas(agora_volta)
                if self._assinatura_datas != atual:
                    limpar_hoje_antigos(self.pasta_dados, agora_volta)
                    self._assinatura_datas = atual
            except Exception as erro:
                _log(f"erro na limpeza de hoje: {type(erro).__name__}: {erro}")

            # Pedidos de cidade primeiro: há alguém esperando.
            try:
                processar_pedidos_previsao(
                    self.pasta_dados, somente_cache=self.somente_cache, parada=self.parada,
                    relogio=self.relogio,
                )
            except Exception as erro:
                _log(f"erro nos pedidos: {type(erro).__name__}: {erro}")
            if self._capitais and self._capitais_pendentes.is_set() and not self.parada.is_set():
                self._capitais_pendentes.clear()
                try:
                    gerar_capitais(
                        self.pasta_dados, self._capitais, self.relogio(), somente_cache=self.somente_cache
                    )
                except Exception as erro:
                    _log(f"erro nas capitais: {type(erro).__name__}: {erro}")

    def _laco(self) -> None:
        while not self.parada.is_set():
            self.uma_volta()
            if self.parada.wait(timeout=self.intervalo_seg):
                break

    def iniciar(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._laco, name="vigia-previsao", daemon=True)
            self._thread.start()

    def encerrar(self, timeout: float = 5.0) -> None:
        self.parada.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
