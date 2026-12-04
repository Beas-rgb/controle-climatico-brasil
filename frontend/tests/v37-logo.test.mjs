import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const esbuild = require("../node_modules/esbuild");

const raiz = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v37-logo-"));

/** Renderiza o componente Logo de verdade (SSR) e devolve o HTML estático. */
async function renderizarLogo() {
  const saida = path.join(tmp, "logo.mjs");
  await esbuild.build({
    stdin: {
      contents: `
        import { createElement } from "react";
        import { renderToStaticMarkup } from "react-dom/server";
        import { Logo } from "./src/components/Logo.tsx";
        export const html = renderToStaticMarkup(createElement(Logo, { tamanho: 32 }));
      `,
      resolveDir: raiz,
      loader: "js",
    },
    outfile: saida,
    bundle: true,
    format: "esm",
    platform: "node",
    jsx: "automatic",
    logLevel: "silent",
    banner: {
      js: 'import { createRequire as __cr } from "node:module"; const require = __cr(import.meta.url);',
    },
  });
  return (await import(pathToFileURL(saida).href)).html;
}

function atributos(tag) {
  const mapa = {};
  for (const m of tag.matchAll(/([\w:-]+)="([^"]*)"/g)) mapa[m[1]] = m[2];
  return mapa;
}

/** Extrai só o desenho: retângulo de fundo, <svg> aninhado do ícone e os paths. */
function desenho(svgTexto) {
  const semComentarios = svgTexto.replace(/<!--[\s\S]*?-->/g, "");
  const rect = atributos(semComentarios.match(/<rect\b[^>]*>/)[0]);
  const svgs = [...semComentarios.matchAll(/<svg\b[^>]*>/g)].map((m) => atributos(m[0]));
  const paths = [...semComentarios.matchAll(/<path\b[^>]*\sd="([^"]*)"/g)].map((m) => m[1]);
  const externo = svgs[0];
  const icone = svgs[1];
  return {
    viewBox: externo.viewBox,
    rect: { width: rect.width, height: rect.height, rx: rect.rx, fill: rect.fill },
    icone: {
      x: icone.x,
      y: icone.y,
      width: icone.width,
      height: icone.height,
      viewBox: icone.viewBox,
      stroke: (icone.stroke ?? "").toLowerCase(),
      strokeWidth: icone["stroke-width"],
      linecap: icone["stroke-linecap"],
      linejoin: icone["stroke-linejoin"],
    },
    paths,
  };
}

function normalizarCor(d) {
  d.icone.stroke = d.icone.stroke.replace("#fff", "#ffffff");
  return d;
}

test("v3.7 logo: favicon.svg tem o MESMO desenho do componente Logo", async () => {
  const html = await renderizarLogo();
  const favicon = fs.readFileSync(path.join(raiz, "public", "favicon.svg"), "utf8");
  const doComponente = normalizarCor(desenho(html));
  const doFavicon = normalizarCor(desenho(favicon));
  assert.equal(doComponente.paths.length, 6);
  assert.deepEqual(doFavicon, doComponente);
});

test("v3.7 logo: os paths são exatamente os do CloudSun do lucide instalado", () => {
  const fonte = fs.readFileSync(
    path.join(raiz, "node_modules", "lucide-react", "dist", "esm", "icons", "cloud-sun.mjs"),
    "utf8"
  );
  const doLucide = [...fonte.matchAll(/\bd: "([^"]+)"/g)].map((m) => m[1]);
  const favicon = fs.readFileSync(path.join(raiz, "public", "favicon.svg"), "utf8");
  assert.equal(doLucide.length, 6);
  assert.deepEqual(desenho(favicon).paths, doLucide);
});

test("v3.7 logo: favicon preserva o crédito ISC do Lucide e a barra usa só o componente Logo", () => {
  const favicon = fs.readFileSync(path.join(raiz, "public", "favicon.svg"), "utf8");
  assert.match(favicon, /Lucide/);
  assert.match(favicon, /ISC/);
  const barra = fs.readFileSync(path.join(raiz, "src", "components", "BarraNavegacao.tsx"), "utf8");
  assert.equal(barra.includes("CloudSun"), false, "a barra não desenha CloudSun por conta própria");
  assert.equal((barra.match(/<Logo\b/g) ?? []).length, 3, "Logo nos três lugares da barra");
});

test("v3.7 logo: index.html liga favicon, apple-touch-icon, theme-color claro/escuro e description", () => {
  const html = fs.readFileSync(path.join(raiz, "index.html"), "utf8");
  assert.match(html, /<link[^>]+rel="icon"[^>]+href="\/favicon\.svg"[^>]+type="image\/svg\+xml"/);
  assert.match(html, /<link[^>]+rel="apple-touch-icon"[^>]+href="\/apple-touch-icon\.png"/);
  assert.match(html, /name="theme-color"[^>]+media="\(prefers-color-scheme: light\)"/);
  assert.match(html, /name="theme-color"[^>]+media="\(prefers-color-scheme: dark\)"/);
  assert.match(html, /<meta\s+name="description"\s+content="[^"]{50,}"/);
});

test("v3.7 logo: apple-touch-icon.png é um PNG 180x180", () => {
  const png = fs.readFileSync(path.join(raiz, "public", "apple-touch-icon.png"));
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  assert.equal(png.readUInt32BE(16), 180);
  assert.equal(png.readUInt32BE(20), 180);
});

test("v3.7 fontes: só subconjuntos latinos são importados", () => {
  const main = fs.readFileSync(path.join(raiz, "src", "main.tsx"), "utf8");
  const imports = [...main.matchAll(/import "(@fontsource\/[^"]+)"/g)].map((m) => m[1]);
  assert.ok(imports.length > 0);
  for (const i of imports) assert.match(i, /\/latin(-ext)?-\d{3}\.css$/, i);
});
