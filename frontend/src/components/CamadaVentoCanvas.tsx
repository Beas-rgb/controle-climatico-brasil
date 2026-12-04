import { useEffect, useRef, useState } from "react";
import {
  amostrarVentoDesenho,
  transformarCanvasParaSvg,
  transformarSvgParaCanvas,
  type RetanguloMapa,
} from "../camadasUtil";
import type { GradeVento } from "../tipos";
import { obterTemaEscuroAtual, observarTemaEscuro } from "../tema";

const FPS_MAX = 30;
const INTERVALO_QUADRO_MS = 1000 / FPS_MAX;
const MAX_PARTICULAS_DESKTOP = 220;
const MAX_PARTICULAS_MOBILE = 110;
const MAX_DPR = 2;

interface Particula {
  x: number;
  y: number;
  idade: number;
  vidaMax: number;
}

interface CamadaVentoCanvasProps {
  grade: GradeVento;
  viewBoxBounds: RetanguloMapa;
  tocando: boolean;
  reduzirMovimento: boolean;
  projetar: (lonLat: [number, number]) => [number, number] | null;
  inverter: (xy: [number, number]) => [number, number] | null;
}

function criarParticula(
  grade: GradeVento,
  viewBoxBounds: RetanguloMapa,
  canvasW: number,
  canvasH: number,
  projetar: (lonLat: [number, number]) => [number, number] | null
): Particula | null {
  const lonMin = Math.min(grade.lon0, grade.lon0 + (grade.nx - 1) * grade.dlon);
  const lonMax = Math.max(grade.lon0, grade.lon0 + (grade.nx - 1) * grade.dlon);
  const latMin = Math.min(grade.lat0, grade.lat0 + (grade.ny - 1) * grade.dlat);
  const latMax = Math.max(grade.lat0, grade.lat0 + (grade.ny - 1) * grade.dlat);

  const lon = lonMin + Math.random() * (lonMax - lonMin);
  const lat = latMin + Math.random() * (latMax - latMin);
  const svgPt = projetar([lon, lat]);
  if (!svgPt) return null;
  const [cx, cy] = transformarSvgParaCanvas(
    svgPt[0],
    svgPt[1],
    viewBoxBounds,
    canvasW,
    canvasH
  );
  return {
    x: cx,
    y: cy,
    idade: Math.floor(Math.random() * 40),
    vidaMax: 55 + Math.floor(Math.random() * 45),
  };
}

/** Segue o tema escolhido (Claro/Escuro/Automático) ao vivo sem reiniciar a camada. */
function useTemaEscuro(): boolean {
  const [escuro, setEscuro] = useState<boolean>(() => obterTemaEscuroAtual());
  useEffect(() => observarTemaEscuro(setEscuro), []);
  return escuro;
}

export function CamadaVentoCanvas({
  grade,
  viewBoxBounds,
  tocando,
  reduzirMovimento,
  projetar,
  inverter,
}: CamadaVentoCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const temaEscuro = useTemaEscuro();
  const dpr =
    typeof window !== "undefined"
      ? Math.min(window.devicePixelRatio || 1, MAX_DPR)
      : 1;
  const canvasW = Math.max(1, Math.round(viewBoxBounds.width * dpr));
  const canvasH = Math.max(1, Math.round(viewBoxBounds.height * dpr));

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const qtdParticulas =
      typeof window !== "undefined" && window.innerWidth < 640
        ? MAX_PARTICULAS_MOBILE
        : MAX_PARTICULAS_DESKTOP;

    const particulas: Particula[] = [];
    for (let i = 0; i < qtdParticulas; i++) {
      const p = criarParticula(grade, viewBoxBounds, canvasW, canvasH, projetar);
      if (p) particulas.push(p);
    }

    // Alto contraste (>= 6:1) sobre os estados neutros nos dois temas
    const corEstatica = temaEscuro
      ? "rgba(241, 245, 249, 0.92)"
      : "rgba(15, 23, 42, 0.84)";
    const corParticula = temaEscuro
      ? "rgba(56, 189, 248, 0.94)"
      : "rgba(12, 74, 110, 0.88)";

    function desenharEstatico() {
      if (!ctx) return;
      ctx.clearRect(0, 0, canvasW, canvasH);
      ctx.strokeStyle = corEstatica;
      ctx.lineWidth = 1.5 * dpr;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      const passo = Math.max(2, Math.floor(grade.nx / 18));
      for (let iy = 0; iy < grade.ny; iy += passo) {
        for (let ix = 0; ix < grade.nx; ix += passo) {
          const idx = iy * grade.nx + ix;
          const uDec = grade.u10[idx];
          const vDec = grade.v10[idx];
          if (uDec === null || vDec === null) continue;
          const lon = grade.lon0 + ix * grade.dlon;
          const lat = grade.lat0 + iy * grade.dlat;
          const svgPt = projetar([lon, lat]);
          if (!svgPt) continue;
          const [cx, cy] = transformarSvgParaCanvas(
            svgPt[0],
            svgPt[1],
            viewBoxBounds,
            canvasW,
            canvasH
          );
          const uMs = uDec / 10;
          const vMs = vDec / 10;
          const speed = Math.hypot(uMs, vMs);
          if (speed < 0.2) continue;
          const len = Math.min(20, 6 + speed * 1.4) * dpr;
          const nx = uMs / speed;
          const ny = -vMs / speed; // v > 0 (norte) -> para cima no canvas
          const tx = cx + nx * len;
          const ty = cy + ny * len;

          // Haste + ponta de seta apontando para onde o vento vai
          const headLen = 4.6 * dpr;
          const ang = Math.atan2(ny, nx);
          const ang1 = ang + Math.PI * 0.78;
          const ang2 = ang - Math.PI * 0.78;

          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.lineTo(tx, ty);
          ctx.moveTo(tx + Math.cos(ang1) * headLen, ty + Math.sin(ang1) * headLen);
          ctx.lineTo(tx, ty);
          ctx.lineTo(tx + Math.cos(ang2) * headLen, ty + Math.sin(ang2) * headLen);
          ctx.stroke();
        }
      }
    }

    if (reduzirMovimento || !tocando) {
      desenharEstatico();
      return;
    }

    let rafId: number | null = null;
    let ultimoQuadroMs = 0;
    let visivelNaTela = true;
    let desmontado = false;

    const observer =
      typeof IntersectionObserver !== "undefined"
        ? new IntersectionObserver(
            (entries) => {
              visivelNaTela = entries[0]?.isIntersecting ?? true;
              if (
                visivelNaTela &&
                document.visibilityState === "visible" &&
                rafId === null &&
                !desmontado
              ) {
                rafId = window.requestAnimationFrame(passo);
              }
            },
            { threshold: 0.05 }
          )
        : null;

    observer?.observe(canvas);

    function handleVisibility() {
      if (
        document.visibilityState === "visible" &&
        visivelNaTela &&
        rafId === null &&
        !desmontado
      ) {
        rafId = window.requestAnimationFrame(passo);
      }
    }
    document.addEventListener("visibilitychange", handleVisibility);

    ctx.clearRect(0, 0, canvasW, canvasH);

    function passo(agoraMs: number) {
      rafId = null;
      if (desmontado || !ctx) return;
      if (!visivelNaTela || document.visibilityState !== "visible") return;

      if (agoraMs - ultimoQuadroMs < INTERVALO_QUADRO_MS) {
        rafId = window.requestAnimationFrame(passo);
        return;
      }
      ultimoQuadroMs = agoraMs;

      ctx.globalCompositeOperation = "destination-in";
      ctx.fillStyle = "rgba(0, 0, 0, 0.86)";
      ctx.fillRect(0, 0, canvasW, canvasH);
      ctx.globalCompositeOperation = "source-over";

      ctx.strokeStyle = corParticula;
      ctx.lineWidth = 1.6 * dpr;
      ctx.lineCap = "round";

      for (let i = 0; i < particulas.length; i++) {
        const p = particulas[i];
        p.idade += 1;
        if (p.idade > p.vidaMax) {
          const nova = criarParticula(grade, viewBoxBounds, canvasW, canvasH, projetar);
          if (nova) particulas[i] = nova;
          continue;
        }

        const svgPt = transformarCanvasParaSvg(
          p.x,
          p.y,
          viewBoxBounds,
          canvasW,
          canvasH
        );
        const lonLat = inverter(svgPt);
        if (!lonLat) {
          const nova = criarParticula(grade, viewBoxBounds, canvasW, canvasH, projetar);
          if (nova) particulas[i] = nova;
          continue;
        }

        const vel = amostrarVentoDesenho(grade, lonLat[0], lonLat[1]);
        if (!vel || vel.speedMs < 0.05) {
          const nova = criarParticula(grade, viewBoxBounds, canvasW, canvasH, projetar);
          if (nova) particulas[i] = nova;
          continue;
        }

        const escala = 0.55 * dpr;
        const nx = p.x + vel.dx * escala;
        const ny = p.y + vel.dy * escala;

        ctx.beginPath();
        ctx.moveTo(p.x, p.y);
        ctx.lineTo(nx, ny);
        ctx.stroke();

        p.x = nx;
        p.y = ny;

        if (p.x < 0 || p.x > canvasW || p.y < 0 || p.y > canvasH) {
          const nova = criarParticula(grade, viewBoxBounds, canvasW, canvasH, projetar);
          if (nova) particulas[i] = nova;
        }
      }

      rafId = window.requestAnimationFrame(passo);
    }

    rafId = window.requestAnimationFrame(passo);

    return () => {
      desmontado = true;
      if (rafId !== null) {
        window.cancelAnimationFrame(rafId);
      }
      observer?.disconnect();
      document.removeEventListener("visibilitychange", handleVisibility);
      ctx.clearRect(0, 0, canvasW, canvasH);
    };
  }, [grade, viewBoxBounds, canvasW, canvasH, dpr, tocando, reduzirMovimento, projetar, inverter, temaEscuro]);

  return (
    <canvas
      ref={canvasRef}
      width={canvasW}
      height={canvasH}
      className="wind-particles-canvas"
      aria-hidden="true"
    />
  );
}
