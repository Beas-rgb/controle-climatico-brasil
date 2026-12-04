import { useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Clock,
  Radio,
  Search,
} from "lucide-react";
import type { Municipio } from "../tipos";
import {
  formatarMedida,
  normalizarBusca,
  resumoFontesClima,
  rotuloNivel,
  textoObservacao,
} from "../util";

type CampoOrdenacao = "nome" | "temperatura" | "umidade" | "chuva" | "vento";
type Direcao = "asc" | "desc";

interface TabelaMunicipiosProps {
  municipios: Municipio[];
  ehDf: boolean;
  localDestacadoId: string | null;
  localSelecionadoId?: string | null;
  onDestacarLocal: (id: string | null) => void;
  onSelecionarLocal?: (id: string) => void;
}

const POR_PAGINA = 40;
const COLLATOR_PT_BR = new Intl.Collator("pt-BR");

function compararNullable(
  a: number | null | undefined,
  b: number | null | undefined,
  dir: Direcao
): number {
  const aValido = typeof a === "number" && !Number.isNaN(a);
  const bValido = typeof b === "number" && !Number.isNaN(b);
  if (!aValido && !bValido) return 0;
  if (!aValido) return 1;
  if (!bValido) return -1;
  return dir === "asc" ? a - b : b - a;
}

export function TabelaMunicipios({
  municipios,
  ehDf,
  localDestacadoId,
  localSelecionadoId,
  onDestacarLocal,
  onSelecionarLocal,
}: TabelaMunicipiosProps) {
  const [busca, setBusca] = useState("");
  const [campo, setCampo] = useState<CampoOrdenacao>("nome");
  const [direcao, setDirecao] = useState<Direcao>("asc");
  const [pagina, setPagina] = useState(1);

  // Normaliza o texto de busca de cada município uma única vez por lista (não a cada tecla).
  const indexados = useMemo(
    () =>
      municipios.map((m) => ({
        m,
        chave: normalizarBusca(`${m.nome} ${m.mesorregiao ?? ""} ${m.id}`),
      })),
    [municipios]
  );

  const filtrados = useMemo(() => {
    const termo = normalizarBusca(busca);
    const lista = termo
      ? indexados.filter((i) => i.chave.includes(termo)).map((i) => i.m)
      : municipios.slice();

    lista.sort((a, b) => {
      switch (campo) {
        case "temperatura":
          return compararNullable(a.clima.temperatura, b.clima.temperatura, direcao);
        case "umidade":
          return compararNullable(a.clima.umidade, b.clima.umidade, direcao);
        case "chuva":
          return compararNullable(a.clima.chuva_mm, b.clima.chuva_mm, direcao);
        case "vento":
          return compararNullable(a.clima.vento_kmh, b.clima.vento_kmh, direcao);
        case "nome":
        default: {
          const cmp = COLLATOR_PT_BR.compare(a.nome, b.nome);
          return direcao === "asc" ? cmp : -cmp;
        }
      }
    });

    return lista;
  }, [municipios, indexados, busca, campo, direcao]);

  const totalPaginas = Math.max(1, Math.ceil(filtrados.length / POR_PAGINA));
  const paginaSegura = Math.min(pagina, totalPaginas);
  const inicio = (paginaSegura - 1) * POR_PAGINA;
  const visiveis = filtrados.slice(inicio, inicio + POR_PAGINA);

  function alternarOrdenacao(novoCampo: CampoOrdenacao) {
    if (campo === novoCampo) {
      setDirecao((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setCampo(novoCampo);
      setDirecao(novoCampo === "nome" ? "asc" : "desc");
    }
    setPagina(1);
  }

  function ariaSort(alvo: CampoOrdenacao): "ascending" | "descending" | "none" {
    if (campo !== alvo) return "none";
    return direcao === "asc" ? "ascending" : "descending";
  }

  function renderIconeSort(alvo: CampoOrdenacao) {
    if (campo !== alvo) {
      return <ArrowUpDown size={13} className="sort-icon muted" aria-hidden="true" />;
    }
    return direcao === "asc" ? (
      <ArrowUp size={13} className="sort-icon" aria-hidden="true" />
    ) : (
      <ArrowDown size={13} className="sort-icon" aria-hidden="true" />
    );
  }

  const tituloEntidade = ehDf ? "Regiões Administrativas" : "Municípios";

  return (
    <div className="cities-section">
      <div className="cities-toolbar">
        <div className="cities-title-row">
          <h3 className="subsection-title">
            {tituloEntidade} ({filtrados.length}
            {filtrados.length !== municipios.length ? ` de ${municipios.length}` : ""})
          </h3>
        </div>

        <div className="search-box">
          <Search size={15} className="search-icon" aria-hidden="true" />
          <label htmlFor="busca-municipios" className="sr-only">
            Buscar {tituloEntidade.toLowerCase()}
          </label>
          <input
            id="busca-municipios"
            type="search"
            value={busca}
            onChange={(e) => {
              setBusca(e.target.value);
              setPagina(1);
            }}
            placeholder={
              ehDf
                ? "Buscar região administrativa..."
                : "Buscar município ou mesorregião..."
            }
            autoComplete="off"
          />
        </div>
      </div>

      {visiveis.length === 0 ? (
        <p className="empty-state">Nenhum resultado encontrado para "{busca}".</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th aria-sort={ariaSort("nome")}>
                  <button
                    type="button"
                    className="th-sort-btn"
                    onClick={() => alternarOrdenacao("nome")}
                  >
                    {ehDf ? "Região Administrativa" : "Município"}
                    {renderIconeSort("nome")}
                  </button>
                </th>
                <th className="num" aria-sort={ariaSort("temperatura")}>
                  <button
                    type="button"
                    className="th-sort-btn num"
                    onClick={() => alternarOrdenacao("temperatura")}
                  >
                    Temp.
                    {renderIconeSort("temperatura")}
                  </button>
                </th>
                <th className="num" aria-sort={ariaSort("umidade")}>
                  <button
                    type="button"
                    className="th-sort-btn num"
                    onClick={() => alternarOrdenacao("umidade")}
                  >
                    Umid.
                    {renderIconeSort("umidade")}
                  </button>
                </th>
                <th className="num" aria-sort={ariaSort("chuva")}>
                  <button
                    type="button"
                    className="th-sort-btn num"
                    onClick={() => alternarOrdenacao("chuva")}
                  >
                    Chuva
                    {renderIconeSort("chuva")}
                  </button>
                </th>
                <th className="num" aria-sort={ariaSort("vento")}>
                  <button
                    type="button"
                    className="th-sort-btn num"
                    onClick={() => alternarOrdenacao("vento")}
                  >
                    Vento
                    {renderIconeSort("vento")}
                  </button>
                </th>
                <th>Fontes / Origem</th>
                <th>Alerta</th>
              </tr>
            </thead>
            <tbody>
              {visiveis.map((m) => {
                const destacado = localDestacadoId === m.id;
                const selecionado = localSelecionadoId === m.id;
                const obs = textoObservacao(m.clima);
                return (
                  <tr
                    key={m.id}
                    className={`${destacado ? "row-highlighted" : ""}${selecionado ? " row-selected" : ""}${onSelecionarLocal ? " row-clickable" : ""}`.trim() || undefined}
                    onMouseEnter={() => onDestacarLocal(m.id)}
                    onMouseLeave={() => onDestacarLocal(null)}
                    onClick={onSelecionarLocal ? () => onSelecionarLocal(m.id) : undefined}
                  >
                    <td>
                      {onSelecionarLocal ? (
                        <button
                          type="button"
                          className="city-row-btn"
                          aria-pressed={selecionado}
                          aria-label={`Ver previsão da semana para ${m.nome}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelecionarLocal(m.id);
                          }}
                        >
                          <span className="city-cell-name">{m.nome}</span>
                          {m.mesorregiao && (
                            <span className="city-cell-sub">{m.mesorregiao}</span>
                          )}
                        </button>
                      ) : (
                        <>
                          <div className="city-cell-name">{m.nome}</div>
                          {m.mesorregiao && (
                            <div className="city-cell-sub">{m.mesorregiao}</div>
                          )}
                        </>
                      )}
                    </td>
                    <td className="num mono">
                      {formatarMedida(m.clima.temperatura, 1, "°C")}
                    </td>
                    <td className="num mono">
                      {formatarMedida(m.clima.umidade, 0, "%")}
                    </td>
                    <td className="num mono">
                      {formatarMedida(m.clima.chuva_mm, 1, "mm")}
                    </td>
                    <td className="num mono">
                      {formatarMedida(m.clima.vento_kmh, 1, "km/h")}
                    </td>
                    <td>
                      <div className="provenance-cell">
                        <span className="source-text">{resumoFontesClima(m.clima)}</span>
                        {obs && (
                          <span className="obs-pill">
                            <Radio size={11} aria-hidden="true" />
                            {obs}
                          </span>
                        )}
                        {m.clima.desatualizado && (
                          <span className="stale-pill">
                            <Clock size={11} aria-hidden="true" />
                            Desatualizado
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      {m.nivel_max ? (
                        <span className={`level-pill ${m.nivel_max}`}>
                          {rotuloNivel(m.nivel_max)}
                        </span>
                      ) : (
                        <span className="muted-dash">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {totalPaginas > 1 && (
        <div className="pagination-bar">
          <span className="pagination-info mono">
            Página {paginaSegura} de {totalPaginas}
          </span>
          <div className="pagination-actions">
            <button
              type="button"
              className="btn-secondary"
              disabled={paginaSegura <= 1}
              onClick={() => setPagina((p) => Math.max(1, p - 1))}
            >
              Anterior
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={paginaSegura >= totalPaginas}
              onClick={() => setPagina((p) => Math.min(totalPaginas, p + 1))}
            >
              Próxima
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
