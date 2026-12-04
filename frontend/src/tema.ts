export type PreferenciaTema = "auto" | "claro" | "escuro";
export type TemaResolvido = "claro" | "escuro";

export const CHAVE_TEMA_STORAGE = "cc-tema";
export const EVENTO_TEMA_MUDOU = "cc-tema-mudou";

const COR_TEMA_CLARO = "#f6f4ee";
const COR_TEMA_ESCURO = "#111412";

export function lerPreferenciaTema(
  storage?: Pick<Storage, "getItem"> | null
): PreferenciaTema {
  const alvo =
    storage !== undefined
      ? storage
      : typeof window !== "undefined"
        ? window.localStorage
        : null;
  if (!alvo) return "auto";
  try {
    const valor = alvo.getItem(CHAVE_TEMA_STORAGE);
    if (valor === "claro" || valor === "escuro" || valor === "auto") {
      return valor;
    }
    return "auto";
  } catch {
    return "auto";
  }
}

export function salvarPreferenciaTema(
  pref: PreferenciaTema,
  storage?: Pick<Storage, "setItem" | "removeItem"> | null
): boolean {
  const alvo =
    storage !== undefined
      ? storage
      : typeof window !== "undefined"
        ? window.localStorage
        : null;
  if (!alvo) return false;
  try {
    if (pref === "auto") {
      alvo.removeItem(CHAVE_TEMA_STORAGE);
    } else {
      alvo.setItem(CHAVE_TEMA_STORAGE, pref);
    }
    return true;
  } catch {
    return false;
  }
}

export function resolverTema(
  pref: PreferenciaTema,
  sistemaEscuro: boolean
): TemaResolvido {
  if (pref === "claro") return "claro";
  if (pref === "escuro") return "escuro";
  return sistemaEscuro ? "escuro" : "claro";
}

export function proximaPreferenciaTema(pref: PreferenciaTema): PreferenciaTema {
  if (pref === "auto") return "claro";
  if (pref === "claro") return "escuro";
  return "auto";
}

export function rotuloTema(pref: PreferenciaTema): string {
  if (pref === "claro") return "Claro";
  if (pref === "escuro") return "Escuro";
  return "Automático";
}

export function ariaLabelBotaoTema(
  pref: PreferenciaTema,
  resolvido: TemaResolvido
): string {
  const proximo = rotuloTema(proximaPreferenciaTema(pref));
  if (pref === "auto") {
    return `Tema: Automático (${resolvido}). Ativar tema ${proximo}.`;
  }
  return `Tema: ${rotuloTema(pref)}. Ativar tema ${proximo}.`;
}

export function sistemaEstaEscuro(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

export function obterTemaEscuroAtual(): boolean {
  if (typeof document !== "undefined") {
    const attr = document.documentElement.dataset.tema;
    if (attr === "escuro") return true;
    if (attr === "claro") return false;
  }
  return sistemaEstaEscuro();
}

export function aplicarTemaNoDocumento(
  pref: PreferenciaTema,
  sistemaEscuro: boolean
): TemaResolvido {
  const resolvido = resolverTema(pref, sistemaEscuro);
  if (typeof document !== "undefined") {
    document.documentElement.dataset.tema = resolvido;
    document.documentElement.dataset.temaPref = pref;

    // Atualiza theme-color do navegador para acompanhar o tema escolhido
    const cor = resolvido === "escuro" ? COR_TEMA_ESCURO : COR_TEMA_CLARO;
    let meta = document.querySelector<HTMLMetaElement>(
      'meta[name="theme-color"][data-tema-ativo="true"]'
    );
    if (pref === "auto") {
      if (meta) meta.remove();
    } else {
      if (!meta) {
        meta = document.createElement("meta");
        meta.name = "theme-color";
        meta.dataset.temaAtivo = "true";
        document.head.appendChild(meta);
      }
      meta.content = cor;
    }
  }
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
    window.dispatchEvent(
      new CustomEvent(EVENTO_TEMA_MUDOU, { detail: { pref, resolvido } })
    );
  }
  return resolvido;
}

export function observarTemaEscuro(
  aoMudar: (escuro: boolean) => void
): () => void {
  if (typeof window === "undefined") return () => {};

  const notificar = () => aoMudar(obterTemaEscuroAtual());
  window.addEventListener(EVENTO_TEMA_MUDOU, notificar);

  let mq: MediaQueryList | null = null;
  if (typeof window.matchMedia === "function") {
    mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", notificar);
  }

  return () => {
    window.removeEventListener(EVENTO_TEMA_MUDOU, notificar);
    if (mq) mq.removeEventListener("change", notificar);
  };
}
