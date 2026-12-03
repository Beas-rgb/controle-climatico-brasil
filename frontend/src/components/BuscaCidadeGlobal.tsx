import { useEffect, useId, useRef, useState } from "react";
import { Loader2, MapPin, Search, X } from "lucide-react";
import { buscarCidades } from "../api";
import type { ResultadoBuscaCidade } from "../tipos";

const DEBOUNCE_BUSCA_MS = 250;
const MIN_CARACTERES = 2;
const MAX_CARACTERES = 60;

interface BuscaCidadeGlobalProps {
  onSelecionarCidade: (uf: string, cidadeId: string, nomeCidade?: string) => void;
}

export function BuscaCidadeGlobal({
  onSelecionarCidade,
}: BuscaCidadeGlobalProps) {
  const [consulta, setConsulta] = useState("");
  const [itens, setItens] = useState<ResultadoBuscaCidade[]>([]);
  const [aberto, setAberto] = useState(false);
  const [buscando, setBuscando] = useState(false);
  const [indisponivel, setIndisponivel] = useState(false);
  const [indiceAtivo, setIndiceAtivo] = useState(-1);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listboxId = useId();

  const termo = consulta.trim();
  const consultaValida =
    termo.length >= MIN_CARACTERES && termo.length <= MAX_CARACTERES;

  // Fecha o dropdown ao clicar fora
  useEffect(() => {
    function handleClickFora(event: MouseEvent) {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setAberto(false);
        setIndiceAtivo(-1);
      }
    }
    document.addEventListener("mousedown", handleClickFora);
    return () => document.removeEventListener("mousedown", handleClickFora);
  }, []);

  // Busca com debounce e cancelamento de requisição anterior
  useEffect(() => {
    if (!consultaValida) {
      setItens([]);
      setBuscando(false);
      setIndisponivel(false);
      setIndiceAtivo(-1);
      return;
    }

    let cancelado = false;
    const controller = new AbortController();
    setBuscando(true);
    setIndisponivel(false);

    const timerId = window.setTimeout(async () => {
      const resp = await buscarCidades(termo, controller.signal);
      if (cancelado) return;
      setBuscando(false);
      if (resp.status === "ok") {
        setItens(resp.itens);
        setIndisponivel(false);
        setIndiceAtivo(resp.itens.length > 0 ? 0 : -1);
      } else {
        setItens([]);
        setIndisponivel(true);
        setIndiceAtivo(-1);
      }
    }, DEBOUNCE_BUSCA_MS);

    return () => {
      cancelado = true;
      window.clearTimeout(timerId);
      controller.abort();
    };
  }, [termo, consultaValida]);

  const mostrarDropdown = aberto && consultaValida;

  function selecionarItem(item: ResultadoBuscaCidade) {
    setConsulta("");
    setItens([]);
    setAberto(false);
    setIndiceAtivo(-1);
    onSelecionarCidade(item.uf.toUpperCase(), item.id, item.nome);
  }

  function handleKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (!mostrarDropdown) {
      if (event.key === "ArrowDown" && consultaValida) {
        event.preventDefault();
        setAberto(true);
        setIndiceAtivo(itens.length > 0 ? 0 : -1);
      }
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (itens.length === 0) return;
      setIndiceAtivo((atual) => (atual + 1) % itens.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (itens.length === 0) return;
      setIndiceAtivo((atual) =>
        atual <= 0 ? itens.length - 1 : atual - 1
      );
    } else if (event.key === "Enter") {
      if (itens.length > 0) {
        event.preventDefault();
        const escolhido = itens[indiceAtivo >= 0 ? indiceAtivo : 0];
        if (escolhido) {
          selecionarItem(escolhido);
        }
      }
    } else if (event.key === "Escape") {
      event.preventDefault();
      setAberto(false);
      setIndiceAtivo(-1);
    }
  }

  const opcaoAtivaId =
    mostrarDropdown && indiceAtivo >= 0 && itens[indiceAtivo]
      ? `${listboxId}-opt-${indiceAtivo}`
      : undefined;

  return (
    <div className="global-city-search" ref={containerRef}>
      <div className="global-search-input-wrap">
        <Search size={14} className="global-search-icon" aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
          className="global-search-input"
          value={consulta}
          maxLength={MAX_CARACTERES}
          placeholder="Buscar cidade no Brasil..."
          aria-label="Buscar cidade em qualquer estado do Brasil"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={mostrarDropdown}
          aria-controls={mostrarDropdown ? listboxId : undefined}
          aria-activedescendant={opcaoAtivaId}
          onChange={(e) => {
            setConsulta(e.target.value);
            setAberto(true);
          }}
          onFocus={() => {
            if (consultaValida) {
              setAberto(true);
              if (indiceAtivo < 0 && itens.length > 0) {
                setIndiceAtivo(0);
              }
            }
          }}
          onKeyDown={handleKeyDown}
        />
        {buscando && (
          <Loader2
            size={13}
            className="global-search-spinner spin-icon"
            aria-hidden="true"
          />
        )}
        {consulta.length > 0 && !buscando && (
          <button
            type="button"
            className="global-search-clear"
            aria-label="Limpar busca de cidade"
            onClick={() => {
              setConsulta("");
              setItens([]);
              setAberto(false);
              setIndiceAtivo(-1);
              inputRef.current?.focus();
            }}
          >
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </div>

      {mostrarDropdown && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label="Cidades encontradas"
          className="global-search-dropdown"
        >
          {buscando && itens.length === 0 ? (
            <li className="global-search-status" role="presentation">
              Buscando cidades...
            </li>
          ) : indisponivel ? (
            <li className="global-search-status" role="presentation">
              Busca de cidades indisponível no momento.
            </li>
          ) : itens.length === 0 ? (
            <li className="global-search-status" role="presentation">
              Nenhuma cidade encontrada para &ldquo;{termo}&rdquo;.
            </li>
          ) : (
            itens.map((item, idx) => {
              const ativo = idx === indiceAtivo;
              return (
                <li
                  key={`${item.uf}-${item.id}`}
                  id={`${listboxId}-opt-${idx}`}
                  role="option"
                  aria-selected={ativo}
                  className={`global-search-option${ativo ? " active" : ""}`}
                  onMouseEnter={() => setIndiceAtivo(idx)}
                  onMouseDown={(e) => {
                    // Evita perder foco antes do clique
                    e.preventDefault();
                    selecionarItem(item);
                  }}
                >
                  <MapPin size={13} aria-hidden="true" />
                  <span className="global-search-option-name">{item.nome}</span>
                  <span className="global-search-option-uf mono">
                    {item.uf.toUpperCase()}
                  </span>
                </li>
              );
            })
          )}
        </ul>
      )}
    </div>
  );
}
