"""Motor de alertas, resumos estaduais/nacional e montagem de snapshot e municípios (Contrato v3)."""
from __future__ import annotations

import math
import unicodedata
from datetime import datetime
from typing import Any

ORDEM_NIVEL: dict[str, int] = {"vermelho": 0, "laranja": 1, "amarelo": 2}


def _eh_finito(valor: Any) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) and math.isfinite(float(valor))


def chave_alfabetica_pt(texto: str) -> str:
    """Chave de ordenação alfabética insensível a acentos para nomes em português."""
    decomposto = unicodedata.normalize("NFD", texto)
    sem_acentos = "".join(ch for ch in decomposto if unicodedata.category(ch) != "Mn")
    return sem_acentos.casefold()


def _formatar_umidade(valor: int | float) -> str:
    if isinstance(valor, float) and not valor.is_integer():
        return f"{valor:g}%"
    return f"{int(valor)}%"


def avaliar_leitura(
    clima: dict[str, Any],
    *,
    uf: str,
    local_exibicao: str,
    mesorregiao: str | None,
) -> list[dict[str, Any]]:
    """Aplica a tabela de regras do contrato emitindo apenas o maior nível por tipo."""
    if not isinstance(clima, dict) or not clima:
        return []

    uf_norm = uf.strip().upper()
    alertas: list[dict[str, Any]] = []

    temp = clima.get("temperatura")
    if _eh_finito(temp):
        if temp >= 38:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "calor",
                "nivel": "vermelho",
                "mensagem": f"Calor extremo: {temp:.1f} °C em {local_exibicao}",
            })
        elif temp >= 35:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "calor",
                "nivel": "laranja",
                "mensagem": f"Calor intenso: {temp:.1f} °C em {local_exibicao}",
            })
        elif temp >= 32:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "calor",
                "nivel": "amarelo",
                "mensagem": f"Calor elevado: {temp:.1f} °C em {local_exibicao}",
            })

    umid = clima.get("umidade")
    if _eh_finito(umid):
        umid_txt = _formatar_umidade(umid)
        if umid <= 12:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "seca",
                "nivel": "vermelho",
                "mensagem": f"Seca severa: umidade de {umid_txt} em {local_exibicao}",
            })
        elif umid <= 20:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "seca",
                "nivel": "laranja",
                "mensagem": f"Seca intensa: umidade de {umid_txt} em {local_exibicao}",
            })
        elif umid <= 30:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "seca",
                "nivel": "amarelo",
                "mensagem": f"Baixa umidade: {umid_txt} em {local_exibicao}",
            })

    chuva = clima.get("chuva_mm")
    if _eh_finito(chuva):
        if chuva >= 50:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "chuva",
                "nivel": "vermelho",
                "mensagem": f"Chuva extrema: {chuva:.1f} mm em {local_exibicao}",
            })
        elif chuva >= 30:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "chuva",
                "nivel": "laranja",
                "mensagem": f"Chuva forte: {chuva:.1f} mm em {local_exibicao}",
            })
        elif chuva >= 20:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "chuva",
                "nivel": "amarelo",
                "mensagem": f"Chuva moderada: {chuva:.1f} mm em {local_exibicao}",
            })

    vento = clima.get("vento_kmh")
    if _eh_finito(vento):
        if vento >= 80:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "vento",
                "nivel": "vermelho",
                "mensagem": f"Vendaval severo: {vento:.1f} km/h em {local_exibicao}",
            })
        elif vento >= 60:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "vento",
                "nivel": "laranja",
                "mensagem": f"Vento forte: {vento:.1f} km/h em {local_exibicao}",
            })
        elif vento >= 40:
            alertas.append({
                "uf": uf_norm,
                "mesorregiao": mesorregiao,
                "tipo": "vento",
                "nivel": "amarelo",
                "mensagem": f"Rajadas de vento: {vento:.1f} km/h em {local_exibicao}",
            })

    alertas.sort(key=lambda a: ORDEM_NIVEL[a["nivel"]])
    return alertas


def maior_nivel(alertas: list[dict[str, Any]]) -> str | None:
    if not alertas:
        return None
    return min((a["nivel"] for a in alertas), key=lambda n: ORDEM_NIVEL[n])


def ordenar_alertas(alertas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        alertas,
        key=lambda a: (
            ORDEM_NIVEL[a["nivel"]],
            a["uf"],
            0 if a["mesorregiao"] is None else 1,
            a["mesorregiao"] or "",
            a["tipo"],
        ),
    )


def montar_snapshot_v3(
    base_ibge: dict[str, Any],
    leituras: dict[str, dict[str, Any]],
    previsoes_cptec: dict[str, dict[str, Any] | None],
    fontes_status: list[dict[str, Any]],
    *,
    gerado_em: datetime,
) -> dict[str, Any]:
    """Monta o dicionário completo de `dados/snapshot.json` no formato exato do Contrato v3."""
    estados_info: dict[str, dict[str, Any]] = base_ibge["estados"]
    mesos_por_uf: dict[str, list[dict[str, Any]]] = base_ibge["mesorregioes_por_uf"]

    ufs_alfabeticas = sorted(
        estados_info.keys(),
        key=lambda u: chave_alfabetica_pt(estados_info[u]["nome"]),
    )

    todos_alertas: list[dict[str, Any]] = []
    estados_saida: list[dict[str, Any]] = []

    for uf in ufs_alfabeticas:
        info = estados_info[uf]
        clima_cap = leituras[f"cap:{uf}"]
        alertas_cap = avaliar_leitura(
            clima_cap,
            uf=uf,
            local_exibicao=info["capital"],
            mesorregiao=None,
        )

        mesos_brutas = sorted(
            mesos_por_uf[uf],
            key=lambda m: chave_alfabetica_pt(m["nome"]),
        )
        mesos_saida: list[dict[str, Any]] = []
        alertas_uf: list[dict[str, Any]] = list(alertas_cap)

        for m in mesos_brutas:
            mid = m["id"]
            clima_m = leituras[f"meso:{mid}"]
            alertas_m = avaliar_leitura(
                clima_m,
                uf=uf,
                local_exibicao=m["nome"],
                mesorregiao=m["nome"],
            )
            alertas_uf.extend(alertas_m)
            mesos_saida.append({
                "id": mid,
                "nome": m["nome"],
                "lat": m["lat"],
                "lon": m["lon"],
                "clima": clima_m,
                "nivel_max": maior_nivel(alertas_m),
                "alertas": alertas_m,
            })

        alertas_uf = ordenar_alertas(alertas_uf)
        todos_alertas.extend(alertas_uf)

        climas_estado = [clima_cap] + [m["clima"] for m in mesos_saida]
        temps_estado = [float(c["temperatura"]) for c in climas_estado if _eh_finito(c.get("temperatura"))]
        umids_estado = [int(round(float(c["umidade"]))) for c in climas_estado if _eh_finito(c.get("umidade"))]
        chuvas_mesos = [float(m["clima"]["chuva_mm"]) for m in mesos_saida if _eh_finito(m["clima"].get("chuva_mm"))]
        mesos_com_alerta = sum(1 for m in mesos_saida if m["alertas"])

        resumo_estado = {
            "temp_min": round(min(temps_estado), 1) if temps_estado else None,
            "temp_max": round(max(temps_estado), 1) if temps_estado else None,
            "umidade_media": int(round(sum(umids_estado) / len(umids_estado))) if umids_estado else None,
            "chuva_total": round(sum(chuvas_mesos), 1) if chuvas_mesos else None,
            "mesorregioes_com_alerta": mesos_com_alerta,
        }

        estados_saida.append({
            "uf": uf,
            "codigo_ibge": info["codigo_ibge"],
            "nome": info["nome"],
            "regiao": info["regiao"],
            "capital": info["capital"],
            "lat": info["lat"],
            "lon": info["lon"],
            "clima": clima_cap,
            "previsao_cptec": previsoes_cptec.get(uf),
            "nivel_max": maior_nivel(alertas_uf),
            "alertas": alertas_uf,
            "resumo": resumo_estado,
            "mesorregioes": mesos_saida,
        })

    com_temp = [e for e in estados_saida if _eh_finito(e["clima"].get("temperatura"))]
    com_chuva = [e for e in estados_saida if _eh_finito(e["clima"].get("chuva_mm"))]

    if com_temp:
        temp_media_br: float | None = round(
            sum(float(e["clima"]["temperatura"]) for e in com_temp) / len(com_temp),
            1,
        )
        est_maior_temp = max(com_temp, key=lambda e: float(e["clima"]["temperatura"]))
        est_menor_temp = min(com_temp, key=lambda e: float(e["clima"]["temperatura"]))
        maior_temp_obj: dict[str, Any] | None = {"uf": est_maior_temp["uf"], "valor": est_maior_temp["clima"]["temperatura"]}
        menor_temp_obj: dict[str, Any] | None = {"uf": est_menor_temp["uf"], "valor": est_menor_temp["clima"]["temperatura"]}
    else:
        temp_media_br = None
        maior_temp_obj = None
        menor_temp_obj = None

    if com_chuva:
        est_maior_chuva = max(com_chuva, key=lambda e: float(e["clima"]["chuva_mm"]))
        maior_chuva_obj: dict[str, Any] | None = {"uf": est_maior_chuva["uf"], "valor": est_maior_chuva["clima"]["chuva_mm"]}
    else:
        maior_chuva_obj = None

    ufs_com_alerta = sum(1 for e in estados_saida if e["nivel_max"] is not None)

    return {
        "versao": 3,
        "gerado_em": gerado_em.isoformat(timespec="seconds"),
        "fontes": fontes_status,
        "brasil": {
            "temp_media": temp_media_br,
            "maior_temp": maior_temp_obj,
            "menor_temp": menor_temp_obj,
            "maior_chuva": maior_chuva_obj,
            "ufs_com_alerta": ufs_com_alerta,
        },
        "alertas": ordenar_alertas(todos_alertas),
        "estados": estados_saida,
    }


def montar_municipios_uf(
    uf: str,
    itens_mun: list[dict[str, Any]],
    leituras_por_chave: dict[str, dict[str, Any]],
    *,
    gerado_em: datetime,
) -> dict[str, Any]:
    """Monta o dicionário de `dados/municipios/{UF}.json` no formato exato da v3."""
    uf_norm = uf.strip().upper()
    tipo = "regiao_administrativa" if uf_norm == "DF" else "municipio"
    itens_ordenados = sorted(itens_mun, key=lambda m: chave_alfabetica_pt(m["nome"]))

    saida_muns: list[dict[str, Any]] = []
    for m in itens_ordenados:
        chave = f"mun:{uf_norm}:{m['id']}"
        clima_m = leituras_por_chave[chave]
        alertas_m = avaliar_leitura(
            clima_m,
            uf=uf_norm,
            local_exibicao=m["nome"],
            mesorregiao=m["mesorregiao"],
        )
        saida_muns.append({
            "id": str(m["id"]),
            "nome": m["nome"],
            "mesorregiao": m["mesorregiao"],
            "lat": m["lat"],
            "lon": m["lon"],
            "clima": clima_m,
            "nivel_max": maior_nivel(alertas_m),
            "alertas": alertas_m,
        })

    return {
        "uf": uf_norm,
        "gerado_em": gerado_em.isoformat(timespec="seconds"),
        "tipo": tipo,
        "municipios": saida_muns,
    }
