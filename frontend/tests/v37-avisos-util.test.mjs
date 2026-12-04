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
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v37-tests-"));

async function carregar(rel) {
  const outfile = path.join(tmp, `${path.basename(rel, ".ts")}.mjs`);
  await esbuild.build({
    entryPoints: [path.join(raiz, rel)],
    outfile,
    bundle: true,
    format: "esm",
    platform: "neutral",
    target: "es2022",
    logLevel: "silent",
  });
  return import(pathToFileURL(outfile).href);
}

const camadas = await carregar("src/camadasUtil.ts");
const util = await carregar("src/util.ts");

const aviso = (id, inicio, fim = "2026-12-05T00:00:00-03:00") => ({
  id,
  fonte: "inmet",
  evento: "Chuvas intensas",
  severidade: "Perigo",
  inicio,
  fim,
  descricao: null,
  municipios: [],
  poligono: null,
  movimento: null,
});

test("v3.7 avisos: separa ativos de programados sem esconder nenhum e ordena os programados", () => {
  const agora = Date.parse("2026-12-01T12:00:00Z");
  const itens = [
    aviso("a", "2026-12-01T09:00:00-03:00"), // começou há horas
    aviso("b", "2026-12-02T10:00:00-03:00"), // começa amanhã 10:00
    aviso("c", null), // sem início: conta como já começado
    aviso("d", "2026-12-01T20:00:00-03:00"), // começa hoje à noite
    aviso("e", "isso-nao-e-data"), // ilegível: não afirma que vai começar
  ];
  const { ativos, programados } = camadas.separarAvisosPorInicio(itens, agora);
  assert.deepEqual(ativos.map((a) => a.id), ["a", "c", "e"]);
  assert.deepEqual(programados.map((a) => a.id), ["d", "b"]);
  assert.equal(ativos.length + programados.length, itens.length);
});

test("v3.7 avisos: início exatamente agora já é ativo; um segundo depois, programado", () => {
  const agora = Date.parse("2026-12-01T12:00:00Z");
  assert.equal(camadas.avisoJaComecou(aviso("x", "2026-12-01T12:00:00Z"), agora), true);
  assert.equal(camadas.avisoJaComecou(aviso("x", "2026-12-01T12:00:01Z"), agora), false);
});

test('v3.7 avisos: rótulo do início futuro é "Começa 02/12, 10:00" (Brasília)', () => {
  const agora = Date.parse("2026-12-01T12:00:00Z");
  assert.match(camadas.rotuloInicioAviso("2026-12-02T10:00:00-03:00", agora), /^Começa 02\/12, 10:00( \(Brasília\))?$/);
  assert.match(camadas.rotuloInicioAviso("2026-12-01T08:00:00-03:00", agora), /^Início: /);
  assert.equal(camadas.rotuloInicioAviso(null, agora), "Início: —");
});

test("v3.7 avisos: filtrarAvisosAtivos continua tirando só os vencidos (programado não some)", () => {
  const agora = Date.parse("2026-12-01T12:00:00Z");
  const itens = [
    aviso("vencido", "2026-11-30T00:00:00-03:00", "2026-12-01T00:00:00-03:00"),
    aviso("programado", "2026-12-02T10:00:00-03:00"),
  ];
  assert.deepEqual(camadas.filtrarAvisosAtivos(itens, agora).map((a) => a.id), ["programado"]);
});

test("v3.7 util: linkHttpsSeguro aceita só https e continua exportado por camadasUtil", () => {
  assert.equal(util.linkHttpsSeguro("https://aviationweather.gov"), "https://aviationweather.gov/");
  assert.equal(util.linkHttpsSeguro("http://exemplo.com"), null);
  assert.equal(util.linkHttpsSeguro("javascript:alert(1)"), null);
  assert.equal(util.linkHttpsSeguro("/relativo"), null);
  assert.equal(util.linkHttpsSeguro(""), null);
  assert.equal(camadas.linkHttpsSeguro("http://x.com"), null);
});

test("v3.7 avisos: totalAvisosExibido sincroniza botão com vigentes quando lista pronta", () => {
  // Antes de abrir a aba ou enquanto carrega, usa o total do índice
  assert.equal(camadas.totalAvisosExibido("nenhuma", "ocioso", 0, 30), 30);
  assert.equal(camadas.totalAvisosExibido("avisos", "carregando", 0, 30), 30);
  // Com lista pronta e filtrada (ex.: 25 SIGMETs venceram entre coletas), usa vigentes (5)
  assert.equal(camadas.totalAvisosExibido("avisos", "pronto", 5, 30), 5);
  // Com todos vigentes (3 INMET ativos + 23 SIGMET ativos + 2 programados = 28), bate com 28
  assert.equal(camadas.totalAvisosExibido("avisos", "pronto", 28, 28), 28);
});
