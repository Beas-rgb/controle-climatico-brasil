import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const esbuild = require("../node_modules/esbuild");

const frontendRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  ".."
);
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v36-tests-"));

async function carregarModuloTs(relPath) {
  const entry = path.join(frontendRoot, relPath);
  const outfile = path.join(tmpDir, `${path.basename(relPath, ".ts")}.mjs`);
  await esbuild.build({
    entryPoints: [entry],
    outfile,
    bundle: true,
    format: "esm",
    platform: "neutral",
    target: "es2022",
  });
  return import(pathToFileURL(outfile).href);
}

const previsaoUtil = await carregarModuloTs("src/previsaoUtil.ts");
const camadasUtil = await carregarModuloTs("src/camadasUtil.ts");
const util = await carregarModuloTs("src/util.ts");

function makeDia(overrides = {}) {
  return {
    data: "2026-12-01",
    parcial: true,
    resolucao_h: 1,
    aproximado: false,
    min: 22.0,
    max: 31.0,
    chuva_mm: 2.5,
    vento_max_kmh: 14.0,
    umidade_media: 70,
    nuvens_pct: 60,
    condicao: "rain",
    trovoada: false,
    cptec: null,
    ...overrides,
  };
}

function makeHojeParcial() {
  return {
    data: "2026-12-01",
    completo: false,
    cobertura_h: 17,
    min: 24.1,
    max: 33.0,
    chuva_mm: 4.2,
    chuva_restante_mm: 0.0,
    vento_max_kmh: 13.3,
    condicao: "rain",
    trovoada: false,
    periodos: [
      {
        nome: "madrugada",
        inicio_h: 0,
        fim_h: 6,
        estado: "passado",
        cobertura_h: 0,
        min: null,
        max: null,
        chuva_mm: null,
        vento_max_kmh: null,
        condicao: null,
      },
      {
        nome: "manha",
        inicio_h: 6,
        fim_h: 12,
        estado: "passado",
        cobertura_h: 5,
        min: 24.1,
        max: 29.5,
        chuva_mm: 1.2,
        vento_max_kmh: 10.0,
        condicao: "lightrain",
      },
      {
        nome: "tarde",
        inicio_h: 12,
        fim_h: 18,
        estado: "atual",
        cobertura_h: 6,
        min: 29.0,
        max: 33.0,
        chuva_mm: 3.0,
        vento_max_kmh: 13.3,
        condicao: "rain",
      },
      {
        nome: "noite",
        inicio_h: 18,
        fim_h: 24,
        estado: "futuro",
        cobertura_h: 6,
        min: 25.0,
        max: 28.0,
        chuva_mm: 0.0,
        vento_max_kmh: 9.0,
        condicao: "partlycloudy_night",
      },
    ],
  };
}

function makeHojeCompleto() {
  return {
    data: "2026-12-01",
    completo: true,
    cobertura_h: 24,
    min: 19.2,
    max: 32.4,
    chuva_mm: 6.5,
    chuva_restante_mm: 1.5,
    vento_max_kmh: 18.0,
    condicao: "rain",
    trovoada: false,
    periodos: [
      {
        nome: "madrugada",
        inicio_h: 0,
        fim_h: 6,
        estado: "passado",
        cobertura_h: 6,
        min: 19.2,
        max: 21.0,
        chuva_mm: 0.0,
        vento_max_kmh: 8.0,
        condicao: "clearsky_night",
      },
      {
        nome: "manha",
        inicio_h: 6,
        fim_h: 12,
        estado: "passado",
        cobertura_h: 6,
        min: 21.5,
        max: 28.0,
        chuva_mm: 0.5,
        vento_max_kmh: 11.0,
        condicao: "partlycloudy_day",
      },
      {
        nome: "tarde",
        inicio_h: 12,
        fim_h: 18,
        estado: "atual",
        cobertura_h: 6,
        min: 28.0,
        max: 32.4,
        chuva_mm: 4.5,
        vento_max_kmh: 18.0,
        condicao: "rain",
      },
      {
        nome: "noite",
        inicio_h: 18,
        fim_h: 24,
        estado: "futuro",
        cobertura_h: 6,
        min: 23.0,
        max: 27.0,
        chuva_mm: 1.5,
        vento_max_kmh: 12.0,
        condicao: "lightrain",
      },
    ],
  };
}

// ---------------------------------------------------------------------------
// 1. Validação em tempo de execução de previsao.hoje
// ---------------------------------------------------------------------------
test("v3.6 validarPrevisaoSemana: aceita arquivo sem hoje ou com hoje=null", () => {
  const semHoje = previsaoUtil.validarPrevisaoSemana({
    fuso: "America/Sao_Paulo",
    atualizado_em: "2026-12-01T15:00:00-03:00",
    valido_ate: "2026-12-01T18:00:00-03:00",
    desatualizado: false,
    fontes: ["met-norway"],
    dias: [makeDia()],
    horas: [],
  });
  assert.ok(semHoje);
  assert.equal(semHoje.hoje, null);

  const hojeNull = previsaoUtil.validarPrevisaoSemana({
    fuso: "America/Sao_Paulo",
    atualizado_em: "2026-12-01T15:00:00-03:00",
    valido_ate: "2026-12-01T18:00:00-03:00",
    desatualizado: false,
    fontes: ["met-norway"],
    dias: [makeDia()],
    horas: [],
    hoje: null,
  });
  assert.ok(hojeNull);
  assert.equal(hojeNull.hoje, null);
});

test("v3.6 validarPrevisaoHoje: rejeita cobertura 0, data inválida e sanitiza período com < 3 h", () => {
  assert.equal(previsaoUtil.validarPrevisaoHoje({ data: "2026-12-01", cobertura_h: 0 }), null);
  assert.equal(previsaoUtil.validarPrevisaoHoje({ data: "2026-02-31", cobertura_h: 10 }), null);
  assert.equal(previsaoUtil.validarPrevisaoHoje("invalido"), null);

  const parcial = makeHojeParcial();
  // Envia períodos fora de ordem e um período com cobertura_h = 2 mas números preenchidos
  parcial.periodos = [
    parcial.periodos[3],
    {
      ...parcial.periodos[0],
      cobertura_h: 2,
      min: 20,
      max: 25,
      chuva_mm: 5,
      condicao: "rain",
    },
    parcial.periodos[1],
    parcial.periodos[2],
  ];
  // Tenta forçar completo=true com cobertura_h=17 -> deve continuar false
  parcial.completo = true;

  const validado = previsaoUtil.validarPrevisaoHoje(parcial);
  assert.ok(validado);
  assert.equal(validado.completo, false);
  assert.deepEqual(
    validado.periodos.map((p) => p.nome),
    ["madrugada", "manha", "tarde", "noite"]
  );
  // Madrugada tinha cobertura_h=2 (< 3) -> valores forçados para null
  assert.equal(validado.periodos[0].min, null);
  assert.equal(validado.periodos[0].max, null);
  assert.equal(validado.periodos[0].chuva_mm, null);
  assert.equal(validado.periodos[0].condicao, null);
  assert.equal(previsaoUtil.periodoTemDado(validado.periodos[0]), false);
  assert.equal(previsaoUtil.periodoTemDado(validado.periodos[1]), true);
});

test("v3.6 textoCoberturaHoje: completo, parcial desde as 7h, noite e lacuna no meio", () => {
  const completo = previsaoUtil.validarPrevisaoHoje(makeHojeCompleto());
  assert.equal(previsaoUtil.textoCoberturaHoje(completo), null);

  const parcial = previsaoUtil.validarPrevisaoHoje(makeHojeParcial());
  assert.equal(
    previsaoUtil.textoCoberturaHoje(parcial),
    "Parte do dia: previsão desde as 7h (17 h de 24 h)"
  );

  // Noite: só 4 h no período noite (20h-24h)
  const noite = previsaoUtil.validarPrevisaoHoje({
    ...makeHojeParcial(),
    cobertura_h: 4,
    periodos: [
      { nome: "madrugada", inicio_h: 0, fim_h: 6, estado: "passado", cobertura_h: 0, min: null, max: null, chuva_mm: null, vento_max_kmh: null, condicao: null },
      { nome: "manha", inicio_h: 6, fim_h: 12, estado: "passado", cobertura_h: 0, min: null, max: null, chuva_mm: null, vento_max_kmh: null, condicao: null },
      { nome: "tarde", inicio_h: 12, fim_h: 18, estado: "passado", cobertura_h: 0, min: null, max: null, chuva_mm: null, vento_max_kmh: null, condicao: null },
      { nome: "noite", inicio_h: 18, fim_h: 24, estado: "atual", cobertura_h: 4, min: 22, max: 25, chuva_mm: 0, vento_max_kmh: 8, condicao: "clearsky_night" },
    ],
  });
  assert.equal(
    previsaoUtil.textoCoberturaHoje(noite),
    "Parte do dia: previsão desde as 20h (4 h de 24 h)"
  );

  // Lacuna no meio (noite vazia) -> não chuta "desde as Xh"
  const comLacuna = previsaoUtil.validarPrevisaoHoje({
    ...makeHojeParcial(),
    cobertura_h: 12,
    periodos: [
      { nome: "madrugada", inicio_h: 0, fim_h: 6, estado: "passado", cobertura_h: 6, min: 20, max: 22, chuva_mm: 0, vento_max_kmh: 8, condicao: "cloudy" },
      { nome: "manha", inicio_h: 6, fim_h: 12, estado: "passado", cobertura_h: 6, min: 22, max: 28, chuva_mm: 0, vento_max_kmh: 10, condicao: "cloudy" },
      { nome: "tarde", inicio_h: 12, fim_h: 18, estado: "atual", cobertura_h: 0, min: null, max: null, chuva_mm: null, vento_max_kmh: null, condicao: null },
      { nome: "noite", inicio_h: 18, fim_h: 24, estado: "futuro", cobertura_h: 0, min: null, max: null, chuva_mm: null, vento_max_kmh: null, condicao: null },
    ],
  });
  assert.equal(
    previsaoUtil.textoCoberturaHoje(comLacuna),
    "Parte do dia: previsão cobre 12 h de 24 h"
  );
});

test("v3.6 selecionarProximasHoras: retorna apenas horas >= hora corrente e nunca mostra passadas", () => {
  const horas = [
    { hora: "2026-12-01T14:00:00-03:00", temperatura: 30, chuva_mm: 0, vento_kmh: 10, direcao_graus: 90, nuvens_pct: 40, condicao: "partlycloudy_day" },
    { hora: "2026-12-01T22:00:00-03:00", temperatura: 24, chuva_mm: 0, vento_kmh: 8, direcao_graus: 90, nuvens_pct: 40, condicao: "partlycloudy_night" },
    { hora: "2026-12-01T23:00:00-03:00", temperatura: 23, chuva_mm: 0.2, vento_kmh: 7, direcao_graus: 90, nuvens_pct: 50, condicao: "lightrain" },
    { hora: "2026-12-02T00:00:00-03:00", temperatura: 22, chuva_mm: 0.5, vento_kmh: 6, direcao_graus: 90, nuvens_pct: 60, condicao: "rain" },
  ];
  // Às 22h30 de Brasília: 14:00 é descartada; 22:00 (hora corrente), 23:00 e 00:00 entram
  const sel = previsaoUtil.selecionarProximasHoras(
    horas,
    12,
    Date.parse("2026-12-01T22:30:00-03:00")
  );
  assert.equal(sel.length, 3);
  assert.equal(sel[0].hora, "2026-12-01T22:00:00-03:00");
  assert.equal(sel[2].hora.slice(0, 10), "2026-12-02");

  // Com todas as horas no passado -> retorna [] (nunca exibe passadas como próximas)
  const vazio = previsaoUtil.selecionarProximasHoras(
    horas,
    12,
    Date.parse("2026-12-03T12:00:00-03:00")
  );
  assert.equal(vazio.length, 0);
});

test("v3.6 revisão #1 e #2: reconciliarDiasComHoje elimina contradição e resolverHojeEfetivo descarta dado velho", () => {
  const prev = previsaoUtil.validarPrevisaoSemana({
    fuso: "America/Sao_Paulo",
    atualizado_em: "2026-12-01T15:00:00-03:00",
    valido_ate: "2026-12-01T18:00:00-03:00",
    desatualizado: false,
    fontes: ["met-norway"],
    hoje: makeHojeParcial(), // min 24.1, max 33.0, chuva 4.2
    dias: [
      makeDia({ data: "2026-12-01", parcial: true, min: 21.0, max: 22.0, chuva_mm: 0.0 }),
      makeDia({ data: "2026-12-02", parcial: false, min: 18.0, max: 29.0, chuva_mm: 0.0 }),
    ],
    horas: [],
  });

  // No próprio dia 01/12 às 20h15 BRT -> hoje é aceito e estado dos períodos é recalculado (noite = atual!)
  const resHoje = previsaoUtil.resolverHojeEfetivo(
    prev,
    Date.parse("2026-12-01T20:15:00-03:00")
  );
  assert.ok(resHoje.hoje);
  assert.equal(resHoje.avisoOutroDia, null);
  assert.equal(resHoje.hoje.periodos.find((p) => p.nome === "tarde").estado, "passado");
  assert.equal(resHoje.hoje.periodos.find((p) => p.nome === "noite").estado, "atual");

  // Reconciliação elimina contradição entre bloco Hoje e 1ª linha da semana
  const diasReconciliados = previsaoUtil.reconciliarDiasComHoje(prev.dias, resHoje.hoje);
  assert.equal(diasReconciliados[0].min, 24.1);
  assert.equal(diasReconciliados[0].max, 33.0);
  assert.equal(diasReconciliados[0].chuva_mm, 4.2);

  // No dia seguinte (02/12 às 10h BRT) -> hoje.data=01/12 é descartado com aviso de outro dia!
  const resOntem = previsaoUtil.resolverHojeEfetivo(
    prev,
    Date.parse("2026-12-02T10:00:00-03:00")
  );
  assert.equal(resOntem.hoje, null);
  assert.ok(resOntem.avisoOutroDia && resOntem.avisoOutroDia.includes("01/12"));
});

test("v3.6 revisão #3: virada do dia (23h30, 0h30, 2h30 BRT e Noronha UTC-2)", () => {
  const makePrevUf = (fuso, datas) =>
    previsaoUtil.validarPrevisaoSemana({
      fuso,
      atualizado_em: "2026-12-01T23:00:00-03:00",
      valido_ate: "2026-12-02T05:00:00-03:00",
      desatualizado: false,
      fontes: ["met-norway"],
      dias: datas.map((d, i) => makeDia({ data: d, parcial: i === 0 })),
      horas: [],
    });

  // Maioria em BRT (SP, MG, RJ) + AC (UTC-5) + PE/Noronha (UTC-2)
  const mapa = new Map([
    ["SP", makePrevUf("America/Sao_Paulo", ["2026-12-01", "2026-12-02", "2026-12-03"])],
    ["MG", makePrevUf("America/Sao_Paulo", ["2026-12-01", "2026-12-02", "2026-12-03"])],
    ["RJ", makePrevUf("America/Sao_Paulo", ["2026-12-01", "2026-12-02", "2026-12-03"])],
    ["AC", makePrevUf("America/Rio_Branco", ["2026-12-01", "2026-12-02"])],
    ["FN", makePrevUf("America/Noronha", ["2026-12-02", "2026-12-03"])],
  ]);

  // 23h30 BRT (01/12): maioria ainda está em 01/12; Noronha já está em 02/12!
  const t2330 = Date.parse("2026-12-01T23:30:00-03:00");
  assert.equal(previsaoUtil.calcularDataHojeReferenciaMapa(mapa, t2330), "2026-12-01");
  const dias2330 = previsaoUtil.listarDiasDisponiveisMapa(mapa, t2330);
  assert.equal(dias2330.find((d) => d.ehHoje).data, "2026-12-01");
  // Noronha não tem 01/12 -> sem previsão; tem 02/12 e seu dia local já é 02/12
  assert.equal(previsaoUtil.obterPrevisaoUfNoDia(mapa.get("FN"), "2026-12-01", t2330), null);
  assert.equal(
    previsaoUtil.obterPrevisaoUfNoDia(mapa.get("FN"), "2026-12-02", t2330).dataHojeLocalUf,
    "2026-12-02"
  );

  // 0h30 BRT (02/12): maioria já está em 02/12; Acre ainda está em 01/12!
  const t0030 = Date.parse("2026-12-02T00:30:00-03:00");
  assert.equal(previsaoUtil.calcularDataHojeReferenciaMapa(mapa, t0030), "2026-12-02");
  const acEm02 = previsaoUtil.obterPrevisaoUfNoDia(mapa.get("AC"), "2026-12-02", t0030);
  assert.ok(acEm02);
  assert.equal(acEm02.dataHojeLocalUf, "2026-12-01"); // diferente de 2026-12-02 -> tooltip avisa!

  // 2h30 BRT (02/12): todos (inclusive Acre = 00h30 local) já estão em 02/12!
  const t0230 = Date.parse("2026-12-02T02:30:00-03:00");
  assert.equal(previsaoUtil.calcularDataHojeReferenciaMapa(mapa, t0230), "2026-12-02");
  assert.equal(
    previsaoUtil.obterPrevisaoUfNoDia(mapa.get("AC"), "2026-12-02", t0230).dataHojeLocalUf,
    "2026-12-02"
  );
});

// ---------------------------------------------------------------------------
// 2. Mapa do Brasil — modo Previsão (dias[].data, UF sem dia, métricas)
// ---------------------------------------------------------------------------
test("v3.6 mapa previsão: casa por dias[].data, trata UF sem dia como cinza sem previsão e não depende de índice", () => {
  const agoraRef = Date.parse("2026-12-01T19:30:00-03:00");
  const prevSp = previsaoUtil.validarPrevisaoSemana({
    fuso: "America/Sao_Paulo",
    atualizado_em: "2026-12-01T19:00:00-03:00",
    valido_ate: "2026-12-01T22:00:00-03:00",
    desatualizado: false,
    fontes: ["met-norway"],
    hoje: makeHojeCompleto(),
    dias: [
      makeDia({ data: "2026-12-01", parcial: true, min: 23, max: 26, chuva_mm: 1.5 }),
      makeDia({ data: "2026-12-02", parcial: false, min: 18.2, max: 29.8, chuva_mm: 12.4 }),
      makeDia({ data: "2026-12-03", parcial: false, min: 17.0, max: 27.0, chuva_mm: 0.0 }),
    ],
    horas: [],
  });

  // AC sem o dia 2026-12-03 e sem `hoje` (testa fallback para dias[0] e UF sem dia)
  const prevAc = previsaoUtil.validarPrevisaoSemana({
    fuso: "America/Rio_Branco",
    atualizado_em: "2026-12-01T17:00:00-05:00",
    valido_ate: "2026-12-01T20:00:00-05:00",
    desatualizado: false,
    fontes: ["met-norway"],
    dias: [
      makeDia({ data: "2026-12-01", parcial: true, min: 25.0, max: 34.0, chuva_mm: 8.2 }),
      makeDia({ data: "2026-12-02", parcial: false, min: 24.0, max: 33.0, chuva_mm: 0.0 }),
    ],
    horas: [],
  });

  const mapa = new Map([
    ["SP", prevSp],
    ["AC", prevAc],
  ]);

  const opcoes = previsaoUtil.listarDiasDisponiveisMapa(mapa, agoraRef);
  assert.equal(opcoes.length, 7);
  assert.equal(opcoes[0].data, "2026-12-01");
  assert.equal(opcoes[0].ehHoje, true);
  assert.equal(opcoes[0].rotuloCurto, "Hoje");
  assert.equal(opcoes[1].data, "2026-12-02");
  assert.equal(opcoes[1].ehAmanha, true);
  assert.equal(opcoes[1].rotuloCurto, "Amanhã");
  assert.equal(opcoes[2].data, "2026-12-03");
  assert.equal(opcoes[6].data, "2026-12-07");

  // Em 2026-12-01, SP usa `hoje` (min 19.2, max 32.4), AC usa `dias[0]` (min 25.0, max 34.0)
  const spHoje = previsaoUtil.obterPrevisaoUfNoDia(prevSp, "2026-12-01", agoraRef);
  assert.equal(spHoje.origem, "hoje");
  assert.equal(spHoje.min, 19.2);
  assert.equal(spHoje.max, 32.4);

  const acHoje = previsaoUtil.obterPrevisaoUfNoDia(prevAc, "2026-12-01", agoraRef);
  assert.equal(acHoje.origem, "dia");
  assert.equal(acHoje.max, 34.0);

  // Em 2026-12-03, AC não tem esse dia -> null e cor COR_SEM_DADO
  const acSemDia = previsaoUtil.obterPrevisaoUfNoDia(prevAc, "2026-12-03", agoraRef);
  assert.equal(acSemDia, null);
  assert.equal(previsaoUtil.corMapaPrevisao(acSemDia, "max"), util.COR_SEM_DADO);
  assert.equal(previsaoUtil.formatarValorCurtoMapaPrevisao(acSemDia, "max"), null);

  // Formatação curta consistente no mapa (cor não é a única pista)
  const spAmanha = previsaoUtil.obterPrevisaoUfNoDia(prevSp, "2026-12-02", agoraRef);
  assert.equal(previsaoUtil.formatarValorCurtoMapaPrevisao(spAmanha, "max"), "30°");
  assert.equal(previsaoUtil.formatarValorCurtoMapaPrevisao(spAmanha, "min"), "18°");
  assert.equal(previsaoUtil.formatarValorCurtoMapaPrevisao(spAmanha, "chuva"), "12 mm");

  const acAmanha = previsaoUtil.obterPrevisaoUfNoDia(prevAc, "2026-12-02", agoraRef);
  assert.equal(previsaoUtil.formatarValorCurtoMapaPrevisao(acAmanha, "chuva"), "0,0 mm");
});

test("v3.6 Parte B: amostrarNuvensDesenho interpola bilinearmente e trata null/fora da grade sem NaN", () => {
  const grade = {
    validade: "2026-12-01T21:00:00Z",
    rodada: "2026-12-01T18:00:00Z",
    nx: 2,
    ny: 2,
    lon0: -50,
    lat0: -10,
    dlon: 1,
    dlat: -1,
    u10: [0, 0, 0, 0],
    v10: [0, 0, 0, 0],
    nuvens: [0, 100, 50, 50],
  };

  // No canto (0,0) = 0; no centro = média dos 4 cantos = 50
  assert.equal(camadasUtil.amostrarNuvensDesenho(grade, -50, -10), 0);
  assert.equal(camadasUtil.amostrarNuvensDesenho(grade, -49.5, -10.5), 50);
  // Fora da grade -> null
  assert.equal(camadasUtil.amostrarNuvensDesenho(grade, -55, -10), null);

  // Com null em um dos cantos -> null (nunca NaN)
  const gradeComNull = { ...grade, nuvens: [0, null, 50, 50] };
  assert.equal(camadasUtil.amostrarNuvensDesenho(gradeComNull, -49.5, -10.5), null);
});

test("v3.6 sempre 7 dias contando hoje: 23h50, 0h10, arquivo de ontem, faltando 3º e 7º dia", () => {
  const diasComFaltas = [
    makeDia({ data: "2026-11-30", parcial: false, min: 17, max: 26 }), // passado!
    makeDia({ data: "2026-12-01", parcial: true, min: 20, max: 30 }),  // 1º (hoje em 23h50)
    makeDia({ data: "2026-12-02", parcial: false, min: 19, max: 29 }), // 2º
    // falta 2026-12-03 (3º dia)
    makeDia({ data: "2026-12-04", parcial: false, min: 18, max: 28 }), // 4º
    makeDia({ data: "2026-12-05", parcial: false, min: 18, max: 27 }), // 5º
    makeDia({ data: "2026-12-06", parcial: false, min: 19, max: 28 }), // 6º
    // falta 2026-12-07 (7º dia)
  ];

  // 23h50 BRT de 01/12 -> 7 datas: 01/12..07/12; 30/11 (passado) não entra; 3º (03/12) e 7º (07/12) são null ("sem previsão")
  const local2350 = previsaoUtil.dataEHoraNoFuso(
    "America/Sao_Paulo",
    Date.parse("2026-12-01T23:50:00-03:00")
  );
  const slots2350 = previsaoUtil.montarSeteDiasPrevisao(
    diasComFaltas,
    null,
    local2350.data
  );
  assert.equal(slots2350.length, 7);
  assert.equal(slots2350[0].data, "2026-12-01");
  assert.equal(slots2350[0].ehHoje, true);
  assert.ok(slots2350.every((s) => s.data >= "2026-12-01"));
  assert.equal(slots2350[2].data, "2026-12-03");
  assert.equal(slots2350[2].dia, null); // 3º dia faltando -> sem previsão no lugar dele
  assert.equal(slots2350[6].data, "2026-12-07");
  assert.equal(slots2350[6].dia, null); // 7º dia faltando -> sem previsão no lugar dele

  // 0h10 BRT de 02/12 -> 7 datas: 02/12..08/12; 01/12 (ontem) não aparece!
  const local0010 = previsaoUtil.dataEHoraNoFuso(
    "America/Sao_Paulo",
    Date.parse("2026-12-02T00:10:00-03:00")
  );
  const slots0010 = previsaoUtil.montarSeteDiasPrevisao(
    diasComFaltas,
    null,
    local0010.data
  );
  assert.equal(slots0010.length, 7);
  assert.equal(slots0010[0].data, "2026-12-02");
  assert.equal(slots0010[0].ehHoje, true);
  assert.equal(slots0010[1].data, "2026-12-03");
  assert.equal(slots0010[1].dia, null);
  assert.equal(slots0010[6].data, "2026-12-08");
  assert.equal(slots0010[6].dia, null);

  // Arquivo de ontem (só tem 01/12) aberto em 02/12 às 09h -> hoje (02/12) aparece primeiro com dia=null ("sem previsão") e 01/12 não entra
  const slotsOntem = previsaoUtil.montarSeteDiasPrevisao(
    [makeDia({ data: "2026-12-01", parcial: true })],
    null,
    "2026-12-02"
  );
  assert.equal(slotsOntem.length, 7);
  assert.equal(slotsOntem[0].data, "2026-12-02");
  assert.equal(slotsOntem[0].ehHoje, true);
  assert.equal(slotsOntem[0].dia, null);
});
