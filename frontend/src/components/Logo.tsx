import { CloudSun } from "lucide-react";

/**
 * Logo do site: CloudSun (lucide, licença ISC) em branco sobre quadrado azul
 * arredondado. É a ÚNICA fonte da logo: a barra de navegação usa este componente
 * nos três lugares e `public/favicon.svg` replica exatamente este desenho
 * (o teste tests/v37-logo.test.mjs falha se os dois divergirem).
 */
export const LOGO_VIEWBOX = 32;
export const LOGO_RAIO = 8;
export const LOGO_FUNDO = "#0f5c5c";
export const LOGO_ICONE_POSICAO = 5;
export const LOGO_ICONE_TAMANHO = 22;
export const LOGO_ICONE_TRACO = 2.2;

interface LogoProps {
  /** Lado em px. */
  tamanho?: number;
  className?: string;
}

export function Logo({ tamanho = 32, className }: LogoProps) {
  return (
    <svg
      className={className ? `logo ${className}` : "logo"}
      width={tamanho}
      height={tamanho}
      viewBox={`0 0 ${LOGO_VIEWBOX} ${LOGO_VIEWBOX}`}
      aria-hidden="true"
      focusable="false"
    >
      <rect
        className="logo-fundo"
        width={LOGO_VIEWBOX}
        height={LOGO_VIEWBOX}
        rx={LOGO_RAIO}
        fill={LOGO_FUNDO}
      />
      <CloudSun
        x={LOGO_ICONE_POSICAO}
        y={LOGO_ICONE_POSICAO}
        size={LOGO_ICONE_TAMANHO}
        color="#ffffff"
        strokeWidth={LOGO_ICONE_TRACO}
      />
    </svg>
  );
}
