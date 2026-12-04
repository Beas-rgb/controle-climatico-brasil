import { useEffect, useState } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import {
  EVENTO_TEMA_MUDOU,
  aplicarTemaNoDocumento,
  ariaLabelBotaoTema,
  lerPreferenciaTema,
  proximaPreferenciaTema,
  resolverTema,
  rotuloTema,
  salvarPreferenciaTema,
  sistemaEstaEscuro,
  type PreferenciaTema,
} from "../tema";

interface BotaoTemaProps {
  /** Versão compacta (só ícone + texto para leitor de tela) na barra estreita do celular. */
  compacto?: boolean;
  className?: string;
}

export function BotaoTema({ compacto = false, className }: BotaoTemaProps) {
  const [pref, setPref] = useState<PreferenciaTema>(() => lerPreferenciaTema());
  const [sistemaEscuro, setSistemaEscuro] = useState<boolean>(() => sistemaEstaEscuro());

  useEffect(() => {
    aplicarTemaNoDocumento(pref, sistemaEscuro);
  }, [pref, sistemaEscuro]);

  useEffect(() => {
    if (typeof window === "undefined") return;

    const aoEventoTema = (ev: Event) => {
      const detail = (ev as CustomEvent<{ pref?: PreferenciaTema }>).detail;
      if (detail?.pref) {
        setPref((atual) => (atual === detail.pref ? atual : detail.pref!));
      }
    };
    window.addEventListener(EVENTO_TEMA_MUDOU, aoEventoTema);

    let mq: MediaQueryList | null = null;
    const aoSistemaMudar = () => {
      const escuro = Boolean(mq?.matches);
      setSistemaEscuro(escuro);
      const prefAtual = lerPreferenciaTema();
      if (prefAtual === "auto") {
        aplicarTemaNoDocumento("auto", escuro);
      }
    };
    if (typeof window.matchMedia === "function") {
      mq = window.matchMedia("(prefers-color-scheme: dark)");
      mq.addEventListener("change", aoSistemaMudar);
    }

    return () => {
      window.removeEventListener(EVENTO_TEMA_MUDOU, aoEventoTema);
      if (mq) mq.removeEventListener("change", aoSistemaMudar);
    };
  }, []);

  const resolvido = resolverTema(pref, sistemaEscuro);
  const rotulo = rotuloTema(pref);
  const ariaLabel = ariaLabelBotaoTema(pref, resolvido);

  function aoAlternar() {
    const proxima = proximaPreferenciaTema(pref);
    salvarPreferenciaTema(proxima);
    setPref(proxima);
    aplicarTemaNoDocumento(proxima, sistemaEscuro);
  }

  const Icone = pref === "claro" ? Sun : pref === "escuro" ? Moon : Monitor;

  return (
    <button
      type="button"
      className={className ? `theme-toggle-btn ${className}` : "theme-toggle-btn"}
      aria-label={ariaLabel}
      title={ariaLabel}
      data-tema-pref={pref}
      onClick={aoAlternar}
    >
      <Icone size={16} strokeWidth={1.9} aria-hidden="true" />
      <span className={compacto ? "sr-only" : "theme-toggle-label"}>{rotulo}</span>
    </button>
  );
}
