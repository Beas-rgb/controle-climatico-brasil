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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v37-tema-"));
const out = path.join(tmp, "tema.mjs");

await esbuild.build({
  entryPoints: [path.join(raiz, "src", "tema.ts")],
  outfile: out,
  bundle: true,
  format: "esm",
  platform: "node",
  logLevel: "silent",
});

const tema = await import(pathToFileURL(out).href);

function criarStorageMemoria(inicial = {}) {
  const mapa = new Map(Object.entries(inicial));
  return {
    getItem: (k) => (mapa.has(k) ? mapa.get(k) : null),
    setItem: (k, v) => mapa.set(k, String(v)),
    removeItem: (k) => mapa.delete(k),
  };
}

test("v3.7 tema: padrão é automático e segue o tema do sistema", () => {
  const storage = criarStorageMemoria();
  assert.equal(tema.lerPreferenciaTema(storage), "auto");
  assert.equal(tema.resolverTema("auto", false), "claro");
  assert.equal(tema.resolverTema("auto", true), "escuro");
});

test("v3.7 tema: ciclo e persistência claro -> escuro -> automático", () => {
  const storage = criarStorageMemoria();
  assert.equal(tema.proximaPreferenciaTema("auto"), "claro");
  assert.equal(tema.proximaPreferenciaTema("claro"), "escuro");
  assert.equal(tema.proximaPreferenciaTema("escuro"), "auto");

  assert.equal(tema.salvarPreferenciaTema("escuro", storage), true);
  assert.equal(tema.lerPreferenciaTema(storage), "escuro");
  assert.equal(tema.resolverTema("escuro", false), "escuro");

  assert.equal(tema.salvarPreferenciaTema("claro", storage), true);
  assert.equal(tema.lerPreferenciaTema(storage), "claro");
  assert.equal(tema.resolverTema("claro", true), "claro");

  assert.equal(tema.salvarPreferenciaTema("auto", storage), true);
  assert.equal(storage.getItem(tema.CHAVE_TEMA_STORAGE), null);
  assert.equal(tema.lerPreferenciaTema(storage), "auto");
});

test("v3.7 tema: localStorage indisponível ou lançando erro cai sem falhar para automático", () => {
  const quebrado = {
    getItem() {
      throw new Error("SecurityError: storage blocked");
    },
    setItem() {
      throw new Error("QuotaExceededError");
    },
    removeItem() {
      throw new Error("SecurityError");
    },
  };
  assert.equal(tema.lerPreferenciaTema(quebrado), "auto");
  assert.equal(tema.lerPreferenciaTema(null), "auto");
  assert.equal(tema.salvarPreferenciaTema("escuro", quebrado), false);
  assert.equal(tema.salvarPreferenciaTema("auto", null), false);
});

test("v3.7 tema: aria-label informa estado atual e próximo estado", () => {
  assert.match(tema.ariaLabelBotaoTema("auto", "claro"), /Automático.*claro.*Claro/);
  assert.match(tema.ariaLabelBotaoTema("claro", "claro"), /Claro.*Escuro/);
  assert.match(tema.ariaLabelBotaoTema("escuro", "escuro"), /Escuro.*Automático/);
});

test("v3.7 tema: index.html traz script mínimo inline antes do CSS para evitar piscar", () => {
  const html = fs.readFileSync(path.join(raiz, "index.html"), "utf8");
  assert.match(html, /localStorage\.getItem\("cc-tema"\)/);
  assert.match(html, /dataset\.tema=/);
});
