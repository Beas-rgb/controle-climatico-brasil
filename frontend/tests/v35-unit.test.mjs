import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const esbuild = require("../node_modules/esbuild");

const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v35-tests-"));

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
const api = await carregarModuloTs("src/api.ts");

/**
 * Fixture de DiaPrevisao no formato exato do contrato v3.5
 * (sem campos inventados fora do contrato).
 */
function makeDia(overrides = {}) {
  return {
    data: "2026-12-01",
    parcial: false,
    resolucao_h: 1,
    aproximado: false,
    min: 18,
    max: 28,
    chuva_mm: 0,
    vento_max_kmh: 15,
    umidade_media: 65,
    nuvens_pct: 30,
    condicao: "clearsky_day",
    trovoada: false,
    cptec: null,
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// 1. gerarFraseResumoSemana: limiar 1 mm, evento mais próximo, calendário consecutivo
// ---------------------------------------------------------------------------
test("v3.5 frase #1: limiar de 1 mm e chuva amanhã não escondida por trovoada no sábado", () => {
  // 0.9 mm não dispara chuva; 1.0 mm dispara
  const diasLimiar = [
    makeDia({ data: "2026-12-01", chuva_mm: 0.9, trovoada: false }),
    makeDia({ data: "2026-12-02", chuva_mm: 1.0, trovoada: false }),
    makeDia({ data: "2026-12-03", chuva_mm: 0, trovoada: false }),
    makeDia({ data: "2026-12-04", chuva_mm: 0, trovoada: false }),
    makeDia({ data: "2026-12-05", chuva_mm: 20, trovoada: true }),
  ];
  const frase = previsaoUtil.gerarFraseResumoSemana(diasLimiar);
  assert.ok(frase && frase.startsWith("Chuva prevista para"), `Frase inesperada: ${frase}`);
  assert.ok(!frase.includes("a partir de"), `Dia isolado não deve usar 'a partir de': ${frase}`);
});

test("v3.5 frase #2: 'a partir de' respeita calendário e nunca ocorre após lacuna null ou dia pulado", () => {
  // Consecutivos no calendário sem lacuna anterior
  const consecutivos = [
    makeDia({ data: "2026-12-01", chuva_mm: 0 }),
    makeDia({ data: "2026-12-02", chuva_mm: 1.5 }),
    makeDia({ data: "2026-12-03", chuva_mm: 3.0 }),
  ];
  const fraseConsec = previsaoUtil.gerarFraseResumoSemana(consecutivos);
  assert.ok(fraseConsec && fraseConsec.includes("a partir de"), `Esperava 'a partir de': ${fraseConsec}`);

  // Dia pulado no calendário (02 -> 04) não é consecutivo -> não usa "a partir de"
  const puladoDepois = [
    makeDia({ data: "2026-12-01", chuva_mm: 0 }),
    makeDia({ data: "2026-12-02", chuva_mm: 5 }),
    makeDia({ data: "2026-12-04", chuva_mm: 6 }),
  ];
  const frasePulado = previsaoUtil.gerarFraseResumoSemana(puladoDepois);
  assert.ok(frasePulado && !frasePulado.includes("a partir de"), `Dia pulado não deve usar 'a partir de': ${frasePulado}`);

  // Lacuna chuva_mm: null antes -> não usa "a partir de"
  const comLacunaNull = [
    makeDia({ data: "2026-12-01", chuva_mm: null }),
    makeDia({ data: "2026-12-02", chuva_mm: 5 }),
    makeDia({ data: "2026-12-03", chuva_mm: 6 }),
  ];
  const fraseLacuna = previsaoUtil.gerarFraseResumoSemana(comLacunaNull);
  assert.ok(fraseLacuna && !fraseLacuna.includes("a partir de"), `Lacuna null antes não deve usar 'a partir de': ${fraseLacuna}`);
});

test("v3.5 frase #3: 'Sem chuva significativa' exige calendário contínuo e limiar < 1 mm", () => {
  const todosSecos = [
    makeDia({ data: "2026-12-01", chuva_mm: 0.0 }),
    makeDia({ data: "2026-12-02", chuva_mm: 0.4 }),
    makeDia({ data: "2026-12-03", chuva_mm: 0.9 }),
  ];
  assert.equal(
    previsaoUtil.gerarFraseResumoSemana(todosSecos),
    "Sem chuva significativa prevista para os próximos dias"
  );

  // Lacuna de calendário (falta 2026-12-03) -> só pode afirmar até 2026-12-02 (quarta)
  const comSaltoCalendario = [
    makeDia({ data: "2026-12-01", chuva_mm: 0.0 }),
    makeDia({ data: "2026-12-02", chuva_mm: 0.2 }),
    makeDia({ data: "2026-12-04", chuva_mm: 0.0 }),
  ];
  assert.equal(
    previsaoUtil.gerarFraseResumoSemana(comSaltoCalendario),
    "Sem chuva significativa prevista até quarta"
  );

  // Prefixo seco seguido de null -> informa só até o último dia contínuo com dado
  const prefixoSecoComNull = [
    makeDia({ data: "2026-12-01", chuva_mm: 0.0 }),
    makeDia({ data: "2026-12-02", chuva_mm: 0.5 }),
    makeDia({ data: "2026-12-03", chuva_mm: null }),
  ];
  assert.equal(
    previsaoUtil.gerarFraseResumoSemana(prefixoSecoComNull),
    "Sem chuva significativa prevista até quarta"
  );

  const todosNull = [
    makeDia({ data: "2026-12-01", chuva_mm: null, trovoada: null, max: null }),
    makeDia({ data: "2026-12-02", chuva_mm: null, trovoada: null, max: null }),
  ];
  assert.equal(previsaoUtil.gerarFraseResumoSemana(todosNull), null);
});

// ---------------------------------------------------------------------------
// 2. Validação: zero defaults inventados + validarCptecDia aceita condicao: null com min/max
// ---------------------------------------------------------------------------
test("v3.5 validação: zero defaults inventados e validarCptecDia preserva min/max com condicao null", () => {
  const rawSemana = {
    atualizado_em: "2026-12-01T12:00:00Z",
    valido_ate: "2026-12-02T12:00:00Z",
    fontes: ["metno", "cptec"],
    dias: [
      {
        data: "2026-12-01",
        min: 20,
        max: 29,
        cptec: { condicao: null, min: 19, max: 30 },
      },
      {
        data: "2026-12-02",
        min: 21,
        max: 30,
        cptec: { condicao: null, min: null, max: null },
      },
    ],
    horas: [
      {
        hora: "2026-12-01T15:00:00Z",
        temperatura: 26,
      },
    ],
  };

  const validada = previsaoUtil.validarPrevisaoSemana(rawSemana);
  assert.ok(validada);
  assert.equal(validada.fuso, null);
  assert.equal(validada.dias[0].trovoada, null);
  assert.equal(validada.dias[0].resolucao_h, null);
  assert.deepEqual(validada.dias[0].cptec, { condicao: null, min: 19, max: 30 });
  assert.equal(validada.dias[1].cptec, null);
  assert.equal(validada.horas.length, 1);

  const rawCapitais = {
    gerado_em: "2026-12-01T12:00:00Z",
    itens: [
      {
        uf: "sp",
        nome: "São Paulo",
        previsao: rawSemana,
      },
    ],
  };
  const capitais = previsaoUtil.validarPrevisaoCapitais(rawCapitais);
  assert.ok(capitais);
  assert.equal(capitais.itens[0].uf, "SP");
  assert.equal(capitais.itens[0].lat, null);
  assert.equal(capitais.itens[0].lon, null);
});

// ---------------------------------------------------------------------------
// 3. Barra de temperatura (min e max obrigatórios, sem piso artificial de 8%)
// ---------------------------------------------------------------------------
test("v3.5 barra: exige min e max e calcula proporção exata sem piso de 8%", () => {
  const escala = { minSemana: 10, maxSemana: 30 };
  assert.equal(previsaoUtil.calcularPosicaoBarraTemp(15, null, escala), null);
  assert.equal(previsaoUtil.calcularPosicaoBarraTemp(null, 25, escala), null);
  assert.equal(previsaoUtil.calcularPosicaoBarraTemp(null, null, escala), null);

  const pos = previsaoUtil.calcularPosicaoBarraTemp(20, 21, escala);
  assert.ok(pos);
  assert.equal(pos.leftPct, 50);
  assert.ok(Math.abs(pos.widthPct - 5) < 1e-9, `Esperava ~5%, recebeu ${pos.widthPct}`);
});

// ---------------------------------------------------------------------------
// 4. 429 Retry-After, valido_ate (fuso obrigatório como no Rust) e JSON na raiz
// ---------------------------------------------------------------------------
test("v3.5 expiração e 429: parseRetryAfterSeg e previsaoVencida (sem fuso = vencido)", () => {
  assert.equal(previsaoUtil.parseRetryAfterSeg("45"), 45);
  assert.equal(previsaoUtil.parseRetryAfterSeg("1"), 5);
  assert.equal(previsaoUtil.parseRetryAfterSeg("999"), 120);
  assert.equal(previsaoUtil.parseRetryAfterSeg(null), 30);
  assert.equal(previsaoUtil.parseRetryAfterSeg("invalido"), 30);

  const agora = Date.parse("2026-12-01T12:00:00Z");
  assert.equal(previsaoUtil.previsaoVencida("2026-12-01T13:00:00Z", agora), false);
  assert.equal(previsaoUtil.previsaoVencida("2026-12-01T10:00:00-03:00", agora), false);
  assert.equal(previsaoUtil.previsaoVencida("2026-12-01T11:59:59Z", agora), true);
  // Sem fuso explícito = vencido, igual ao Rust
  assert.equal(previsaoUtil.previsaoVencida("2026-12-01T23:59:59", agora), true);
  assert.equal(previsaoUtil.previsaoVencida(null, agora), true);
  assert.equal(previsaoUtil.previsaoVencida("nao-iso", agora), true);
});

test("v3.5 API cidade: obterPrevisaoMunicipio trata 429 Retry-After e JSON na raiz sem envelope", async () => {
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () =>
      new Response(null, { status: 429, headers: { "Retry-After": "42" } });
    const resp429 = await api.obterPrevisaoMunicipio("3550308");
    assert.deepEqual(resp429, { status: "fila_cheia", retryAfterSeg: 42 });

    const payloadRaiz = {
      atualizado_em: "2026-12-01T12:00:00Z",
      valido_ate: "2026-12-02T12:00:00Z",
      fuso: "America/Sao_Paulo",
      fontes: ["metno"],
      dias: [makeDia({ data: "2026-12-01", min: 19, max: 27, chuva_mm: 0 })],
      horas: [],
    };
    globalThis.fetch = async () =>
      new Response(JSON.stringify(payloadRaiz), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    const resp200 = await api.obterPrevisaoMunicipio("3550308");
    assert.equal(resp200.status, "pronto");
    assert.equal(resp200.previsao.dias.length, 1);
    assert.equal(resp200.previsao.fuso, "America/Sao_Paulo");
  } finally {
    globalThis.fetch = origFetch;
  }
});

// ---------------------------------------------------------------------------
// 5. rotuloCondicaoMet (sleet/snow em PT-BR, nunca código cru) e rotuloFusoHorario
// ---------------------------------------------------------------------------
test("v3.5 rótulos: rotuloCondicaoMet traduz sleet/snow e nunca expõe código cru", () => {
  assert.equal(previsaoUtil.rotuloCondicaoMet("sleet", false), "Chuva com neve");
  assert.equal(previsaoUtil.rotuloCondicaoMet("heavysleet_day", false), "Chuva forte com neve");
  assert.equal(previsaoUtil.rotuloCondicaoMet("lightsleet_night", false), "Chuva fraca com neve");
  assert.equal(previsaoUtil.rotuloCondicaoMet("snow", false), "Neve");
  assert.equal(previsaoUtil.rotuloCondicaoMet("heavysnow_day", false), "Neve forte");
  assert.equal(previsaoUtil.rotuloCondicaoMet("lightsnow_night", false), "Neve fraca");
  assert.equal(previsaoUtil.rotuloCondicaoMet("rainshowers_day", false), "Pancadas de chuva");
  assert.equal(previsaoUtil.rotuloCondicaoMet("codigo_met_desconhecido_xyz", null), "Condição indefinida");
  assert.equal(previsaoUtil.rotuloCondicaoMet(null, null), "Sem condição");

  assert.equal(previsaoUtil.rotuloFusoHorario("America/Sao_Paulo"), "horário de Brasília");
  assert.equal(previsaoUtil.rotuloFusoHorario("America/Manaus"), "horário de Manaus");
  assert.equal(previsaoUtil.rotuloFusoHorario("America/Rio_Branco"), "horário do Acre");
  assert.equal(previsaoUtil.rotuloFusoHorario("America/Noronha"), "horário de Fernando de Noronha");
  assert.equal(previsaoUtil.rotuloFusoHorario(null), null);
});

// ---------------------------------------------------------------------------
// 6. Busca de cidade no país inteiro (/api/cidades?q=)
// ---------------------------------------------------------------------------
test("Busca de cidade: validarBuscaCidades e buscarCidades", async () => {
  assert.deepEqual(
    previsaoUtil.validarBuscaCidades({
      itens: [{ id: "3509502", nome: "Campinas", uf: "sp" }],
    }),
    [{ id: "3509502", nome: "Campinas", uf: "SP" }]
  );
  assert.equal(previsaoUtil.validarBuscaCidades({ errado: true }), null);

  const origFetch = globalThis.fetch;
  let chamado = 0;
  try {
    globalThis.fetch = async (url) => {
      chamado += 1;
      assert.match(String(url), /\/api\/cidades\?q=Campinas/);
      return new Response(
        JSON.stringify({ itens: [{ id: "3509502", nome: "Campinas", uf: "SP" }] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    };

    const curto = await api.buscarCidades("a");
    assert.deepEqual(curto, { status: "ok", itens: [] });
    assert.equal(chamado, 0);

    const ok = await api.buscarCidades("Campinas");
    assert.equal(chamado, 1);
    assert.deepEqual(ok, {
      status: "ok",
      itens: [{ id: "3509502", nome: "Campinas", uf: "SP" }],
    });

    globalThis.fetch = async () => new Response(null, { status: 404 });
    const indisponivel = await api.buscarCidades("Campinas");
    assert.deepEqual(indisponivel, { status: "indisponivel" });
  } finally {
    globalThis.fetch = origFetch;
  }
});

// ---------------------------------------------------------------------------
// 7. Sonnet #1, #2, #5: comportamento real de polling 202, rebusca >= 30 min e coleta atrasada > 30 min
// ---------------------------------------------------------------------------
test("Sonnet #2: proximoPassoPolling202 limita retentativas e encerra com 'esgotado'", () => {
  let tentativas = 0;
  let reagendamentos = 0;
  while (true) {
    const passo = previsaoUtil.proximoPassoPolling202(tentativas, 25);
    if (passo.acao === "esgotado") break;
    reagendamentos += 1;
    tentativas = passo.proximaTentativa;
  }
  assert.equal(reagendamentos, 25);
  assert.deepEqual(previsaoUtil.proximoPassoPolling202(25, 25), { acao: "esgotado" });
});

test("Sonnet #1: deveRebuscarMunicipiosAntigos exige aba visível, >= 30 min, cooldown e sem concorrência", () => {
  const agoraMs = Date.parse("2026-12-01T12:00:00Z");
  const base = {
    ufSelecionada: "SP",
    payloadUf: "SP",
    geradoEm: "2026-12-01T11:30:00Z", // exatos 30 min
    agoraMs,
    visivel: true,
    consultando: false,
    timerAtivo: false,
    ultimaRebuscaMs: agoraMs - 120_000,
    cooldownMs: 60_000,
  };

  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos(base), true);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, visivel: false }), false);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, consultando: true }), false);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, timerAtivo: true }), false);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, ultimaRebuscaMs: agoraMs - 30_000 }), false);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, geradoEm: "2026-12-01T11:31:00Z" }), false);
  assert.equal(previsaoUtil.deveRebuscarMunicipiosAntigos({ ...base, payloadUf: "RJ" }), false);
});

test("Sonnet #5: dadosColetaAtrasados usa limite de 30 min (ciclo de 10 min)", () => {
  const agora = Date.parse("2026-12-01T12:00:00Z");
  assert.equal(previsaoUtil.LIMITE_COLETA_ATRASADA_MS, 30 * 60 * 1000);
  assert.equal(previsaoUtil.dadosColetaAtrasados("2026-12-01T11:31:00Z", agora), false);
  assert.equal(previsaoUtil.dadosColetaAtrasados("2026-12-01T11:29:00Z", agora), true);
  assert.equal(previsaoUtil.dadosColetaAtrasados(null, agora), false);
});

// ---------------------------------------------------------------------------
// 8. Sonnet #3 & #4: fetchComTimeoutCorpo (timeout no body e AbortController externo)
// ---------------------------------------------------------------------------
test("Sonnet #4: fetchComTimeoutCorpo aborta se response.json() travar após headers", async () => {
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (_url, init) => {
      const sig = init?.signal;
      return {
        ok: true,
        status: 200,
        json: () =>
          new Promise((_resolve, reject) => {
            if (sig?.aborted) {
              reject(new DOMException("Aborted", "AbortError"));
              return;
            }
            sig?.addEventListener("abort", () => {
              reject(new DOMException("Aborted", "AbortError"));
            });
          }),
      };
    };

    await assert.rejects(
      () =>
        api.fetchComTimeoutCorpo(
          "/api/teste",
          (resp) => resp.json(),
          undefined,
          40
        ),
      (err) => err && err.name === "AbortError"
    );
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("Sonnet #3: fetchComTimeoutCorpo respeita cancelamento via AbortController externo", async () => {
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (_url, init) => {
      const sig = init?.signal;
      return new Promise((_resolve, reject) => {
        if (sig?.aborted) {
          reject(new DOMException("Aborted", "AbortError"));
          return;
        }
        sig?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    };

    const externo = new AbortController();
    const prom = api.fetchComTimeoutCorpo(
      "/api/teste",
      (resp) => resp.json(),
      externo.signal,
      5000
    );
    externo.abort();

    await assert.rejects(() => prom, (err) => err && err.name === "AbortError");
  } finally {
    globalThis.fetch = origFetch;
  }
});

// ---------------------------------------------------------------------------
// 9. Fixtures reais v3.5 (saída de montar_previsao: capitais.json e municipios/RA-I.json)
// ---------------------------------------------------------------------------
test("Fixtures reais v3.5: capitais.json (DF) valida integralmente e gera frase/horas corretas", async () => {
  const capitaisRaw = JSON.parse(
    fs.readFileSync(path.join(frontendRoot, "tests/fixtures/capitais.json"), "utf8")
  );
  const validado = previsaoUtil.validarPrevisaoCapitais(capitaisRaw);
  assert.ok(validado);
  assert.equal(validado.gerado_em, "2026-11-30T19:20:52Z");
  assert.equal(validado.itens.length, 1);

  const df = validado.itens[0];
  assert.equal(df.uf, "DF");
  assert.equal(df.nome, "Brasília");
  assert.ok(df.previsao);
  assert.equal(df.previsao.dias.length, 7);
  assert.equal(df.previsao.dias[0].parcial, true);
  assert.equal(df.previsao.dias[3].resolucao_h, 6);
  assert.equal(df.previsao.dias[3].aproximado, true);

  // Chuva começa em 2026-12-03 (quinta) e segue em 2026-12-04 (sexta) -> "Chuva prevista a partir de quinta"
  assert.equal(
    previsaoUtil.gerarFraseResumoSemana(df.previsao.dias),
    "Chuva prevista a partir de quinta"
  );

  // horas[].hora no fuso local (-03:00) casa com dias[].data
  const horasDia1 = previsaoUtil.horasDoDia(df.previsao.horas, "2026-12-01");
  assert.equal(horasDia1.length, 24);

  // Validade antes e depois de valido_ate ("2026-12-01T19:20:52Z")
  assert.equal(
    previsaoUtil.previsaoVencida(df.previsao.valido_ate, Date.parse("2026-12-01T19:00:00Z")),
    false
  );
  assert.equal(
    previsaoUtil.previsaoVencida(df.previsao.valido_ate, Date.parse("2026-12-01T19:21:00Z")),
    true
  );

  // Também valida via obterPrevisaoCapitais (mock de fetch apenas no teste)
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () =>
      new Response(JSON.stringify(capitaisRaw), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    const resp = await api.obterPrevisaoCapitais();
    assert.equal(resp.status, "ok");
    assert.equal(resp.dados.itens[0].uf, "DF");
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("Fixtures reais v3.5: municipios/RA-I.json (raiz sem envelope) + variações cptec e nulos", async () => {
  const raRaw = JSON.parse(
    fs.readFileSync(path.join(frontendRoot, "tests/fixtures/municipios/RA-I.json"), "utf8")
  );
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () =>
      new Response(JSON.stringify(raRaw), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    const resp = await api.obterPrevisaoMunicipio("RA-I");
    assert.equal(resp.status, "pronto");
    assert.equal(resp.previsao.dias.length, 7);
    assert.equal(resp.previsao.fuso, "America/Sao_Paulo");
    assert.deepEqual(resp.previsao.fontes, ["met-norway"]);
  } finally {
    globalThis.fetch = origFetch;
  }

  // Variação no mesmo formato real: dia com cptec.condicao null + min/max, dia com trovoada null e campos nulos
  const variacao = structuredClone(raRaw);
  variacao.dias[1].cptec = { condicao: null, min: 20, max: 31 };
  variacao.dias[2].trovoada = null;
  variacao.dias[2].chuva_mm = null;
  variacao.dias[2].min = null;
  const validadaVar = previsaoUtil.validarPrevisaoSemana(variacao);
  assert.ok(validadaVar);
  assert.deepEqual(validadaVar.dias[1].cptec, { condicao: null, min: 20, max: 31 });
  assert.equal(validadaVar.dias[2].trovoada, null);
  assert.equal(validadaVar.dias[2].chuva_mm, null);
  assert.equal(validadaVar.dias[2].min, null);

  // Barra de temperatura do dia com min === null deve retornar null (não renderiza barra falsa)
  const escala = previsaoUtil.calcularEscalaSemana(validadaVar.dias);
  assert.equal(
    previsaoUtil.calcularPosicaoBarraTemp(
      validadaVar.dias[2].min,
      validadaVar.dias[2].max,
      escala
    ),
    null
  );
});

// ---------------------------------------------------------------------------
// 10. Defeitos DetalheEstado / PrevisaoSemana: 429 esgotado, 202 esgotado,
//     novo clique zera contadores, vencida rebusca e para, 404 vs erro de rede
// ---------------------------------------------------------------------------
test("API município: distingue 404 (nao_encontrado) de erro de rede e HTTP 500 (erro)", async () => {
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response(null, { status: 404 });
    assert.deepEqual(await api.obterPrevisaoMunicipio("9999999"), {
      status: "nao_encontrado",
    });

    globalThis.fetch = async () => new Response(null, { status: 500 });
    assert.deepEqual(await api.obterPrevisaoMunicipio("3550308"), {
      status: "erro",
    });

    globalThis.fetch = async () => {
      throw new TypeError("Failed to fetch");
    };
    assert.deepEqual(await api.obterPrevisaoMunicipio("3550308"), {
      status: "erro",
    });
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("Máquina de estados: 429 esgotado entra em 'desistiu' (sem spinner) e novo clique zera contadores", () => {
  let estado = previsaoUtil.estadoInicialPrevisaoCidade();

  for (let i = 1; i <= 4; i++) {
    const dec = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
      estado,
      { status: "fila_cheia", retryAfterSeg: 30 },
      { max429: 4 }
    );
    assert.equal(dec.estado.fase, "aguardando");
    assert.equal(dec.estado.tentativas429, i);
    assert.equal(dec.reagendarEmMs, 30_000);
    assert.equal(dec.estado.podeTentarNovamente, false);
    estado = dec.estado;
  }

  // 5a resposta 429 -> esgota, sai de "aguardando" (sem spinner) e habilita "Tentar de novo"
  const esgotado = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    estado,
    { status: "fila_cheia", retryAfterSeg: 30 },
    { max429: 4 }
  );
  assert.equal(esgotado.estado.fase, "desistiu");
  assert.equal(esgotado.reagendarEmMs, null);
  assert.equal(esgotado.estado.podeTentarNovamente, true);

  // Novo clique ("Tentar de novo") zera contadores e recomeça do zero
  const reiniciado = previsaoUtil.estadoInicialPrevisaoCidade();
  assert.equal(reiniciado.tentativas429, 0);
  assert.equal(reiniciado.tentativas202, 0);
  assert.equal(reiniciado.tentativasVencida, 0);
  const novaTentativa = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    reiniciado,
    { status: "fila_cheia", retryAfterSeg: 15 },
    { max429: 4 }
  );
  assert.equal(novaTentativa.estado.fase, "aguardando");
  assert.equal(novaTentativa.estado.tentativas429, 1);
  assert.equal(novaTentativa.reagendarEmMs, 15_000);
});

test("Máquina de estados: 202 esgotado mostra mensagem própria com botão; 404 não rebusca e sem botão; erro tem botão", () => {
  let estado = previsaoUtil.estadoInicialPrevisaoCidade();

  for (let i = 1; i <= 3; i++) {
    const dec = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
      estado,
      { status: "coletando" },
      { max202: 3, intervalo202Ms: 3000 }
    );
    assert.equal(dec.estado.fase, "aguardando");
    assert.equal(dec.reagendarEmMs, 3000);
    estado = dec.estado;
  }

  // Esgotou 202 -> fase "desistiu" (não "sem_previsao"), mensagem própria + botão
  const esgotado202 = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    estado,
    { status: "coletando" },
    { max202: 3, intervalo202Ms: 3000 }
  );
  assert.equal(esgotado202.estado.fase, "desistiu");
  assert.ok(esgotado202.estado.mensagem && esgotado202.estado.mensagem.includes("demorou"));
  assert.equal(esgotado202.estado.podeTentarNovamente, true);
  assert.equal(esgotado202.reagendarEmMs, null);

  // 404 -> sem_previsao, sem reagendar e sem botão
  const dec404 = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    previsaoUtil.estadoInicialPrevisaoCidade(),
    { status: "nao_encontrado" }
  );
  assert.equal(dec404.estado.fase, "sem_previsao");
  assert.equal(dec404.estado.podeTentarNovamente, false);
  assert.equal(dec404.reagendarEmMs, null);

  // Erro de rede -> desistiu, sem reagendar, COM botão
  const decErro = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    previsaoUtil.estadoInicialPrevisaoCidade(),
    { status: "erro" }
  );
  assert.equal(decErro.estado.fase, "desistiu");
  assert.equal(decErro.estado.podeTentarNovamente, true);
  assert.equal(decErro.reagendarEmMs, null);
});

test("Máquina de estados: previsão vencida mantém dado na tela, rebusca com aba visível e para no limite", () => {
  const raRaw = JSON.parse(
    fs.readFileSync(path.join(frontendRoot, "tests/fixtures/municipios/RA-I.json"), "utf8")
  );
  const previsaoVencidaObj = previsaoUtil.validarPrevisaoSemana(raRaw);
  assert.ok(previsaoVencidaObj);

  // agoraMs posterior ao valido_ate da fixture (2026-12-01T19:20:52Z)
  const agoraDepois = Date.parse("2026-12-01T20:00:00Z");
  let estado = previsaoUtil.estadoInicialPrevisaoCidade();

  for (let i = 1; i <= 3; i++) {
    const dec = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
      estado,
      { status: "pronto", previsao: previsaoVencidaObj },
      { agoraMs: agoraDepois, maxVencida: 3, intervaloVencidaMs: 15_000 }
    );
    assert.equal(dec.estado.fase, "pronto");
    assert.ok(dec.estado.previsao); // mantém dado vencido visível na tela
    assert.equal(dec.estado.rebuscandoVencida, true);
    assert.equal(dec.estado.tentativasVencida, i);
    assert.equal(dec.reagendarEmMs, 15_000);
    assert.equal(dec.exigeAbaVisivel, true);
    estado = dec.estado;
  }

  // Ao atingir o limite, para de rebuscar mantendo o dado vencido visível
  const limite = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    estado,
    { status: "pronto", previsao: previsaoVencidaObj },
    { agoraMs: agoraDepois, maxVencida: 3, intervaloVencidaMs: 15_000 }
  );
  assert.equal(limite.estado.fase, "pronto");
  assert.ok(limite.estado.previsao);
  assert.equal(limite.estado.rebuscandoVencida, false);
  assert.equal(limite.reagendarEmMs, null);

  // Se chegar previsão atualizada antes do limite, encerra rebusca e zera contador
  const agoraAntes = Date.parse("2026-12-01T18:00:00Z");
  const atualizada = previsaoUtil.decidirProximoEstadoPrevisaoCidade(
    estado,
    { status: "pronto", previsao: previsaoVencidaObj },
    { agoraMs: agoraAntes, maxVencida: 3, intervaloVencidaMs: 15_000 }
  );
  assert.equal(atualizada.estado.fase, "pronto");
  assert.equal(atualizada.estado.rebuscandoVencida, false);
  assert.equal(atualizada.estado.tentativasVencida, 0);
  assert.equal(atualizada.reagendarEmMs, null);
});

// ---------------------------------------------------------------------------
// 11. Parte 1 (pós-E2E): infoVentoDia (puro 6 h vs misto) e maiorChuvaMesorregiao
// ---------------------------------------------------------------------------
test("Parte 1: infoVentoDia distingue dia só de blocos de 6 h ('4 horários') de dia misto", () => {
  const puro6h = previsaoUtil.infoVentoDia(6, 0);
  assert.equal(puro6h.rotulo, "Vento máx. (4 horários)");
  assert.ok(puro6h.nota && puro6h.nota.includes("4 horários"));

  const misto = previsaoUtil.infoVentoDia(6, 9);
  assert.equal(misto.rotulo, "Vento máx. (misto)");
  assert.ok(
    misto.nota && misto.nota.includes("parte hora a hora, parte a cada 6 h")
  );
  assert.ok(!misto.nota.includes("4 horários"));

  const horario = previsaoUtil.infoVentoDia(1, 24);
  assert.equal(horario.rotulo, "Vento máx.");
  assert.equal(horario.nota, null);
});

test("Parte 1: maiorChuvaMesorregiao pega o maior valor individual (não soma mm) e retorna null sem dado", () => {
  const mesos = [
    { nome: "Campinas", clima: { chuva_mm: 12.0 } },
    { nome: "Macro Metropolitana Paulista", clima: { chuva_mm: 34.6 } },
    { nome: "Metropolitana de São Paulo", clima: { chuva_mm: 28.4 } },
    { nome: "Bauru", clima: { chuva_mm: null } },
  ];
  assert.deepEqual(previsaoUtil.maiorChuvaMesorregiao(mesos), {
    nome: "Macro Metropolitana Paulista",
    chuva_mm: 34.6,
  });

  const semDados = [
    { nome: "A", clima: { chuva_mm: null } },
    { nome: "B", clima: { chuva_mm: null } },
  ];
  assert.equal(previsaoUtil.maiorChuvaMesorregiao(semDados), null);
});

test.after(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});
