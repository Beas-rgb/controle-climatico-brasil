import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const esbuild = require("../node_modules/esbuild");
const d3Geo = await import(
  pathToFileURL(
    path.resolve(
      path.dirname(fileURLToPath(import.meta.url)),
      "../node_modules/d3-geo/src/index.js"
    )
  ).href
).catch(() => null);

const frontendRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  ".."
);
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "cc-v34-tests-"));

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

const camadasUtil = await carregarModuloTs("src/camadasUtil.ts");
const api = await carregarModuloTs("src/api.ts");

// Fixture apenas de teste no formato exato do CONTRATO v3.4 Fase B
const FIXTURE_INDICE = {
  gerado_em: "2026-12-01T00:15:00Z",
  camadas: {
    satelite: {
      estado: "ok",
      motivo: null,
      fonte: "nasa-gibs",
      credito: "NASA GIBS / GOES-East ABI Band 13",
      link: "https://gibs.earthdata.nasa.gov/",
      atualizado_em: "2026-12-01T00:10:00Z",
      bbox_3857: [-8237642.32, -4028802.02, -3784862.69, 669141.06],
      quadros: [
        { horario: "2026-11-30T23:50:00Z", arquivo: "20261130T2350Z.jpg" },
        { horario: "2026-12-01T00:00:00Z", arquivo: "20261201T0000Z.jpg" },
        { horario: "2026-12-01T00:10:00Z", arquivo: "20261201T0010Z.jpg" },
      ],
    },
    radar: {
      estado: "atrasado",
      motivo: "Último quadro há 35 min",
      fonte: "rainviewer",
      credito: "RainViewer Weather Maps",
      link: "https://www.rainviewer.com/",
      atualizado_em: "2026-11-30T23:40:00Z",
      bbox_3857: [-8237642.32, -4028802.02, -3784862.69, 669141.06],
      cobertura: "cobertura.png",
      quadros: [
        { horario: "2026-11-30T23:40:00Z", arquivo: "20261130T2340Z.png" },
      ],
    },
    vento: {
      estado: "ok",
      motivo: null,
      fonte: "nomads-gfs",
      credito: "NOAA/NCEP GFS 0,5°",
      link: "https://nomads.ncep.noaa.gov/",
      atualizado_em: "2026-12-01T00:00:00Z",
      modelo: "GFS 0,5°",
      rodada: "2026-11-30T18:00:00Z",
      bbox_graus: [-74, -34, -34, 6],
      quadros: [
        { horario: "2026-11-30T21:00:00Z", arquivo: "20261130T2100Z.json" },
        { horario: "2026-12-01T00:00:00Z", arquivo: "20261201T0000Z.json" },
        { horario: "2026-12-01T03:00:00Z", arquivo: "20261201T0300Z.json" },
      ],
    },
    avisos: {
      estado: "indisponivel",
      motivo: "INMET sem resposta",
      fonte: "inmet",
      credito: "INMET",
      link: "http://inseguro.exemplo.com/",
      atualizado_em: null,
      total: 0,
    },
  },
};

test("v3.4: conversão EPSG:3857 -> lon/lat e retanguloBbox3857NoMapa", () => {
  const [lon0, lat0] = camadasUtil.converter3857ParaLonLat(0, 0);
  assert.equal(lon0, 0);
  assert.equal(lat0, 0);

  // Brasil aproximado: xmin=-8237642.32 (~ -74°), ymax=669141.06 (~ +6°)
  const [lonW, latN] = camadasUtil.converter3857ParaLonLat(-8237642.32, 669141.06);
  assert.ok(Math.abs(lonW - -74) < 0.05, `lonW inesperado: ${lonW}`);
  assert.ok(Math.abs(latN - 6) < 0.05, `latN inesperado: ${latN}`);

  const projLinear = ([lon, lat]) => [(lon + 80) * 10, (10 - lat) * 10];
  const rect = camadasUtil.retanguloBbox3857NoMapa(
    FIXTURE_INDICE.camadas.satelite.bbox_3857,
    projLinear
  );
  assert.ok(rect);
  assert.ok(rect.width > 300 && rect.height > 300);

  // bbox invertida ou inválida -> null
  assert.equal(camadasUtil.retanguloBbox3857NoMapa([10, 10, 5, 20], projLinear), null);
  assert.equal(camadasUtil.retanguloBbox3857NoMapa(null, projLinear), null);
});

test("v3.4: linkHttpsSeguro aceita apenas https e validarNomeArquivoCamada bloqueia traversal", () => {
  assert.equal(
    camadasUtil.linkHttpsSeguro("https://www.rainviewer.com/"),
    "https://www.rainviewer.com/"
  );
  assert.equal(camadasUtil.linkHttpsSeguro("http://inseguro.com/"), null);
  assert.equal(camadasUtil.linkHttpsSeguro("javascript:alert(1)"), null);
  assert.equal(camadasUtil.linkHttpsSeguro("/relativo"), null);

  assert.equal(camadasUtil.validarNomeArquivoCamada("satelite", "20261201T0010Z.jpg"), true);
  assert.equal(camadasUtil.validarNomeArquivoCamada("satelite", "20261201T0010Z.png"), false);
  assert.equal(camadasUtil.validarNomeArquivoCamada("radar", "cobertura.png"), true);
  assert.equal(camadasUtil.validarNomeArquivoCamada("radar", "../cobertura.png"), false);
  assert.equal(camadasUtil.validarNomeArquivoCamada("vento", "20261201T0000Z.json"), true);
});

test("v3.4: validarIndiceCamadas, índice inválido e resumoEstadoCamada", () => {
  const validado = camadasUtil.validarIndiceCamadas(FIXTURE_INDICE);
  assert.ok(validado);
  assert.equal(validado.camadas.satelite?.quadros.length, 3);
  // Link http:// em avisos deve ser descartado para null
  assert.equal(validado.camadas.avisos?.link, null);

  assert.equal(camadasUtil.validarIndiceCamadas({ invalido: true }), null);
  assert.equal(camadasUtil.validarIndiceCamadas(null), null);

  const stSat = camadasUtil.resumoEstadoCamada(validado.camadas.satelite, true);
  assert.deepEqual(stSat, { disponivel: true, atrasada: false, motivo: null });

  const stRad = camadasUtil.resumoEstadoCamada(validado.camadas.radar, true);
  assert.equal(stRad.disponivel, true);
  assert.equal(stRad.atrasada, true);

  const stAv = camadasUtil.resumoEstadoCamada(validado.camadas.avisos, false);
  assert.equal(stAv.disponivel, false);
  assert.equal(stAv.motivo, "INMET sem resposta");

  const stAusente = camadasUtil.resumoEstadoCamada(undefined, false);
  assert.equal(stAusente.disponivel, false);
});

test("v3.4: escolherIndiceQuadroInicial (observado vs previsão) e formatarHorarioBrasiliaEIdade", () => {
  const satQuadros = FIXTURE_INDICE.camadas.satelite.quadros;
  assert.equal(camadasUtil.escolherIndiceQuadroInicial(satQuadros, "observado"), 2);

  const venQuadros = FIXTURE_INDICE.camadas.vento.quadros;
  const agora = Date.parse("2026-12-01T00:20:00Z");
  assert.equal(
    camadasUtil.escolherIndiceQuadroInicial(venQuadros, "previsao", agora),
    1
  );
  assert.equal(camadasUtil.escolherIndiceQuadroInicial([], "observado"), -1);

  const fmt = camadasUtil.formatarHorarioBrasiliaEIdade("2026-12-01T00:00:00Z", agora);
  assert.ok(fmt);
  assert.ok(fmt.horarioBrt.includes("21:00") && fmt.horarioBrt.includes("Brasília"));
  assert.equal(fmt.idadeTexto, "há 20 min");
});

test("v3.4: direção do vento (u>0 direita, v>0 cima) e leitura sem interpolação do ponto de grade", () => {
  // u = +100 décimos (10 m/s leste), v = 0 -> dx > 0 (direita), dy === 0, direção 90°
  const leste = camadasUtil.vetorTelaVento(100, 0);
  assert.ok(leste.dx > 0);
  assert.equal(leste.dy, 0);
  assert.equal(Math.round(leste.direcaoParaGraus), 90);
  assert.equal(Math.round(leste.velocidadeKmh), 36);

  // u = 0, v = +100 décimos (10 m/s norte) -> dx === 0, dy < 0 (para cima no canvas), direção 0°
  const norte = camadasUtil.vetorTelaVento(0, 100);
  assert.equal(norte.dx, 0);
  assert.ok(norte.dy < 0);
  assert.equal(Math.round(norte.direcaoParaGraus), 0);

  // Grade 2x2 real: lon0=-50, lat0=-20, dlon=0.5, dlat=-0.5
  const grade = camadasUtil.validarGradeVento({
    validade: "2026-12-01T00:00:00Z",
    rodada: "2026-11-30T18:00:00Z",
    nx: 2,
    ny: 2,
    lon0: -50,
    lat0: -20,
    dlon: 0.5,
    dlat: -0.5,
    u10: [50, 100, 0, -50],
    v10: [0, 0, 100, 0],
    nuvens: [20, 80, 50, 100],
  });
  assert.ok(grade);

  // Hover próximo a (-49.6, -20.1) -> ponto mais próximo é (-49.5, -20.0) [ix=1, iy=0], valor exato u=10 m/s (sem interpolar!)
  const leitura = camadasUtil.consultarPontoGradeMaisProximo(grade, -49.6, -20.1);
  assert.ok(leitura);
  assert.equal(leitura.lon, -49.5);
  assert.equal(leitura.lat, -20);
  assert.equal(leitura.uMs, 10);
  assert.equal(leitura.nuvensPct, 80);

  // Fora da grade -> null
  assert.equal(camadasUtil.consultarPontoGradeMaisProximo(grade, -10, 20), null);
});

test("v3.4: avisoVencido e filtrarAvisosAtivos removem avisos vencidos e preservam movimento opcional", () => {
  const agora = Date.parse("2026-12-01T00:00:00Z");
  const payload = camadasUtil.validarAvisosCamada({
    gerado_em: "2026-12-01T00:00:00Z",
    itens: [
      {
        id: "av-ativo",
        fonte: "sigmet",
        evento: "Tempestade severa",
        severidade: "Grande Perigo",
        inicio: "2026-11-30T22:00:00Z",
        fim: "2026-12-01T02:00:00Z",
        descricao: "Núcleo ativo",
        municipios: ["3550308"],
        poligono: {
          type: "Polygon",
          coordinates: [[[-47, -24], [-46, -24], [-46, -23], [-47, -23], [-47, -24]]],
        },
        movimento: { direcao_graus: 90, velocidade_kmh: 37 },
      },
      {
        id: "av-vencido",
        fonte: "inmet",
        evento: "Chuva intensa",
        severidade: "Perigo",
        inicio: "2026-11-30T12:00:00Z",
        fim: "2026-11-30T23:00:00Z",
        descricao: null,
        municipios: [],
        poligono: null,
        movimento: null,
      },
    ],
  });
  assert.ok(payload);
  assert.equal(payload.itens.length, 2);

  const ativos = camadasUtil.filtrarAvisosAtivos(payload.itens, agora);
  assert.equal(ativos.length, 1);
  assert.equal(ativos[0].id, "av-ativo");
  assert.deepEqual(ativos[0].movimento, { direcao_graus: 90, velocidade_kmh: 37 });
  assert.equal(camadasUtil.avisoVencido({ fim: "2026-12-01T05:00:00" }, agora), true); // sem fuso = vencido
});

test("v3.4 API: 404 em /api/camadas retorna null sem lançar exceção", async () => {
  const origFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => new Response(null, { status: 404 });
    assert.equal(await api.obterIndiceCamadas(), null);
    assert.equal(await api.obterGradeVento("20261201T0000Z.json"), null);
    assert.equal(await api.obterAvisosCamada(), null);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("v3.4 #2: polígonos CCW e CW normalizam para área pequena (nunca planeta inteiro) e anéis inválidos viram null", () => {
  // Polígono ~1°x1° em SP em sentido CCW (GeoJSON padrão) e CW
  const anelCCW = [
    [-47, -24],
    [-46, -24],
    [-46, -23],
    [-47, -23],
    [-47, -24],
  ];
  const anelCW = [...anelCCW].reverse();

  const normCCW = camadasUtil.normalizarPoligonoAvisoParaD3({
    type: "Polygon",
    coordinates: [anelCCW],
  });
  const normCW = camadasUtil.normalizarPoligonoAvisoParaD3({
    type: "Polygon",
    coordinates: [anelCW],
  });

  if (d3Geo) {
    const areaCCW = d3Geo.geoArea(normCCW);
    const areaCW = d3Geo.geoArea(normCW);
    // Área real de 1°x1° em -23.5° é ~0.00028 sr; planeta inteiro seria ~12.56 sr
    assert.ok(areaCCW > 0 && areaCCW < 0.01, `Área CCW inesperada: ${areaCCW}`);
    assert.ok(areaCW > 0 && areaCW < 0.01, `Área CW inesperada: ${areaCW}`);
  }

  // Anéis inválidos (< 4 pontos ou fora de lon/lat) devem ser descartados (poligono: null), mantendo aviso na lista
  const payloadInvalido = camadasUtil.validarAvisosCamada({
    gerado_em: "2026-12-01T00:00:00Z",
    itens: [
      {
        id: "av-anel-curto",
        fonte: "inmet",
        evento: "Vento forte",
        poligono: { type: "Polygon", coordinates: [[[-47, -24], [-46, -24], [-47, -24]]] },
      },
      {
        id: "av-lon-invalida",
        fonte: "inmet",
        evento: "Chuva",
        poligono: {
          type: "Polygon",
          coordinates: [[[-200, -24], [-46, -24], [-46, -23], [-200, -24]]],
        },
      },
    ],
  });
  assert.ok(payloadInvalido);
  assert.equal(payloadInvalido.itens.length, 2);
  assert.equal(payloadInvalido.itens[0].poligono, null);
  assert.equal(payloadInvalido.itens[1].poligono, null);
});

test("v3.4 #4: transformação SVG <-> Canvas alinha Brasília no mesmo pixel com viewBox recortado e DPR 2", () => {
  const viewBoxBounds = { x: 42.5, y: 18.0, width: 555.0, height: 564.0 };
  const dpr = 2;
  const canvasW = Math.round(viewBoxBounds.width * dpr);
  const canvasH = Math.round(viewBoxBounds.height * dpr);

  // Coordenada SVG simulada de Brasília dentro do viewBox
  const bsbSvg = [320.4, 295.8];
  const [cx, cy] = camadasUtil.transformarSvgParaCanvas(
    bsbSvg[0],
    bsbSvg[1],
    viewBoxBounds,
    canvasW,
    canvasH
  );

  // Posição relativa no SVG e no Canvas devem ser idênticas
  const relSvgX = (bsbSvg[0] - viewBoxBounds.x) / viewBoxBounds.width;
  const relSvgY = (bsbSvg[1] - viewBoxBounds.y) / viewBoxBounds.height;
  assert.ok(Math.abs(cx / canvasW - relSvgX) < 1e-9);
  assert.ok(Math.abs(cy / canvasH - relSvgY) < 1e-9);

  // Volta Canvas -> SVG preserva exatamente o ponto de Brasília
  const [backX, backY] = camadasUtil.transformarCanvasParaSvg(
    cx,
    cy,
    viewBoxBounds,
    canvasW,
    canvasH
  );
  assert.ok(Math.abs(backX - bsbSvg[0]) < 1e-9);
  assert.ok(Math.abs(backY - bsbSvg[1]) < 1e-9);
});

test("v3.4 #7, #8, #14: ordenação de quadros, descarte de horário ilegível, reconciliação por horário e aviso futuro", () => {
  // #14: desordenados + horário ilegível + horário sem fuso
  const ind = camadasUtil.validarIndiceCamadas({
    gerado_em: "2026-12-01T00:15:00Z",
    camadas: {
      satelite: {
        estado: "ok",
        bbox_3857: [-8237642, -4028802, -3784862, 669141],
        quadros: [
          { horario: "2026-12-01T00:10:00Z", arquivo: "20261201T0010Z.jpg" },
          { horario: "invalido", arquivo: "20261201T0020Z.jpg" },
          { horario: "2026-12-01T00:05:00", arquivo: "20261201T0005Z.jpg" }, // sem fuso -> descartado
          { horario: "2026-11-30T23:50:00Z", arquivo: "20261130T2350Z.jpg" },
          { horario: "2026-12-01T00:00:00Z", arquivo: "20261201T0000Z.jpg" },
        ],
      },
    },
  });
  assert.ok(ind);
  assert.deepEqual(
    ind.camadas.satelite?.quadros.map((q) => q.horario),
    ["2026-11-30T23:50:00Z", "2026-12-01T00:00:00Z", "2026-12-01T00:10:00Z"]
  );

  // #7: lista atualizou (saiu 23:50, entrou 00:20); reconcilia mantendo o mesmo horário 00:10 no novo índice 1
  const novosQuadros = [
    { horario: "2026-12-01T00:00:00Z", arquivo: "20261201T0000Z.jpg" },
    { horario: "2026-12-01T00:10:00Z", arquivo: "20261201T0010Z.jpg" },
    { horario: "2026-12-01T00:20:00Z", arquivo: "20261201T0020Z.jpg" },
  ];
  assert.deepEqual(
    camadasUtil.reconciliarQuadroPorHorario(novosQuadros, "2026-12-01T00:10:00Z", "observado"),
    { indice: 1, horario: "2026-12-01T00:10:00Z" }
  );
  // Se o horário antigo sumiu, escolhe último válido (índice 2)
  assert.deepEqual(
    camadasUtil.reconciliarQuadroPorHorario(novosQuadros, "2026-11-30T23:50:00Z", "observado"),
    { indice: 2, horario: "2026-12-01T00:20:00Z" }
  );

  // #8: início no futuro -> "Começa dd/mm, hh:mm" (v3.7), início no passado -> "Início: ..."
  const agora = Date.parse("2026-12-01T00:00:00Z");
  assert.ok(
    camadasUtil.rotuloInicioAviso("2026-12-01T03:00:00Z", agora).startsWith("Começa ")
  );
  assert.ok(
    camadasUtil.rotuloInicioAviso("2026-11-30T22:00:00Z", agora).startsWith("Início: ")
  );
});

test("v3.4 #3: amostra rvcov.png tem A=255 (sem cobertura/hachurado) no interior do MT e A=0 (com cobertura) em SP", () => {
  const buf = fs.readFileSync(path.join(frontendRoot, "tests/fixtures/rvcov.png"));
  // Decodificador PNG mínimo (IHDR + IDAT + desfiltragem Paeth/Sub/Up/Average)
  let pos = 8;
  let w = 0;
  let h = 0;
  const idatChunks = [];
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos);
    const type = buf.toString("ascii", pos + 4, pos + 8);
    const body = buf.subarray(pos + 8, pos + 8 + len);
    if (type === "IHDR") {
      w = body.readUInt32BE(0);
      h = body.readUInt32BE(4);
    } else if (type === "IDAT") {
      idatChunks.push(body);
    }
    pos += 12 + len;
  }
  assert.equal(w, 512);
  assert.equal(h, 512);

  const raw = zlib.inflateSync(Buffer.concat(idatChunks));
  const bpp = 4;
  const stride = w * bpp;
  const pixels = new Uint8Array(h * stride);

  function paeth(a, b, c) {
    const p = a + b - c;
    const pa = Math.abs(p - a);
    const pb = Math.abs(p - b);
    const pc = Math.abs(p - c);
    return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
  }

  for (let y = 0; y < h; y++) {
    const ftype = raw[y * (stride + 1)];
    const rowIn = y * (stride + 1) + 1;
    const rowOut = y * stride;
    for (let x = 0; x < stride; x++) {
      const val = raw[rowIn + x];
      const a = x >= bpp ? pixels[rowOut + x - bpp] : 0;
      const b = y > 0 ? pixels[rowOut - stride + x] : 0;
      const c = x >= bpp && y > 0 ? pixels[rowOut - stride + x - bpp] : 0;
      let out = val;
      if (ftype === 1) out = (val + a) & 0xff;
      else if (ftype === 2) out = (val + b) & 0xff;
      else if (ftype === 3) out = (val + ((a + b) >> 1)) & 0xff;
      else if (ftype === 4) out = (val + paeth(a, b, c)) & 0xff;
      pixels[rowOut + x] = out;
    }
  }

  const alphaEm = (x, y) => pixels[y * stride + x * 4 + 3];
  // Caixa real RainViewer /512/3/-14.0/-54.0 em EPSG:3857
  const bboxRainViewer = [-8515941.0, -4078905.1, -3506564.0, 930472.0];

  const pxSp = camadasUtil.lonLatParaPixelBbox3857(-46.63, -23.55, bboxRainViewer, 512, 512);
  const pxBsb = camadasUtil.lonLatParaPixelBbox3857(-47.93, -15.78, bboxRainViewer, 512, 512);
  const pxMt = camadasUtil.lonLatParaPixelBbox3857(-55.5, -12.5, bboxRainViewer, 512, 512);
  assert.ok(pxSp && pxBsb && pxMt);

  // São Paulo e Brasília têm cobertura de radar (A=0 -> transparente -> NÃO hachurado)
  assert.equal(alphaEm(pxSp[0], pxSp[1]), 0, `SP px=${pxSp} deveria ter A=0`);
  assert.equal(alphaEm(pxBsb[0], pxBsb[1]), 0, `BSB px=${pxBsb} deveria ter A=0`);
  // Interior do MT sem cobertura de radar (A=255 -> opaco -> HACHURADO)
  assert.equal(alphaEm(pxMt[0], pxMt[1]), 255, `MT px=${pxMt} deveria ter A=255`);
});

test("v3.4 #3 e #4: estadoEfetivoCamada reavalia atraso no cliente e total null permanece null", () => {
  const indNullTotal = camadasUtil.validarIndiceCamadas({
    gerado_em: "2026-12-01T00:00:00Z",
    camadas: {
      avisos: {
        estado: "ok",
        motivo: null,
        fonte: "inmet",
        credito: "INMET",
        link: "https://alertas2.inmet.gov.br/",
        atualizado_em: "2026-12-01T00:00:00Z",
        total: null,
      },
    },
  });
  assert.ok(indNullTotal);
  assert.equal(indNullTotal.camadas.avisos?.total, null);

  const agora = Date.parse("2026-12-01T12:00:00Z");
  // Satélite > 60 min -> atrasado mesmo com estado "ok" no índice parado
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "satelite",
      {
        estado: "ok",
        motivo: null,
        fonte: "nasa-gibs",
        credito: "NASA",
        link: null,
        atualizado_em: "2026-12-01T10:30:00Z",
        bbox_3857: null,
        quadros: [{ horario: "2026-12-01T10:30:00Z", arquivo: "20261201T1030Z.jpg" }],
      },
      agora
    ).estado,
    "atrasado"
  );
  // Radar > 30 min -> atrasado
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "radar",
      {
        estado: "ok",
        motivo: null,
        fonte: "rainviewer",
        credito: "RainViewer",
        link: null,
        atualizado_em: "2026-12-01T11:20:00Z",
        bbox_3857: null,
        cobertura: null,
        quadros: [{ horario: "2026-12-01T11:20:00Z", arquivo: "20261201T1120Z.png" }],
      },
      agora
    ).estado,
    "atrasado"
  );
  // Vento rodada 10 h -> ainda ok; 12 h (> 11 h) -> atrasado
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "vento",
      {
        estado: "ok",
        motivo: null,
        fonte: "nomads-gfs",
        credito: "NOAA",
        link: null,
        atualizado_em: "2026-12-01T02:00:00Z",
        modelo: "GFS 0,5°",
        rodada: "2026-12-01T02:00:00Z",
        bbox_graus: null,
        quadros: [],
      },
      agora
    ).estado,
    "ok"
  );
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "vento",
      {
        estado: "ok",
        motivo: null,
        fonte: "nomads-gfs",
        credito: "NOAA",
        link: null,
        atualizado_em: "2026-12-01T00:00:00Z",
        modelo: "GFS 0,5°",
        rodada: "2026-12-01T00:00:00Z",
        bbox_graus: null,
        quadros: [],
      },
      agora
    ).estado,
    "atrasado"
  );
  // Avisos atualizado_em 40 min -> ok; 50 min (> 45 min) -> atrasado
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "avisos",
      {
        estado: "ok",
        motivo: null,
        fonte: "inmet",
        credito: "INMET",
        link: null,
        atualizado_em: "2026-12-01T11:20:00Z",
        total: null,
      },
      agora
    ).estado,
    "ok"
  );
  assert.equal(
    camadasUtil.estadoEfetivoCamada(
      "avisos",
      {
        estado: "ok",
        motivo: null,
        fonte: "inmet",
        credito: "INMET",
        link: null,
        atualizado_em: "2026-12-01T11:10:00Z",
        total: null,
      },
      agora
    ).estado,
    "atrasado"
  );

  // Aviso com evento null deve ser mantido como "Aviso sem título"
  const avSemTitulo = camadasUtil.validarAvisosCamada({
    gerado_em: "2026-12-01T12:00:00Z",
    itens: [
      {
        id: "av-sem-evento",
        fonte: "inmet",
        evento: null,
        severidade: "Perigo",
        inicio: "2026-12-01T10:00:00Z",
        fim: "2026-12-01T18:00:00Z",
      },
    ],
  });
  assert.ok(avSemTitulo);
  assert.equal(avSemTitulo.itens.length, 1);
  assert.equal(avSemTitulo.itens[0].evento, "Aviso sem título");
});

test("v3.4 UX: qualificadores SIGMET OACI, título sem colchete, extração de FIR real e motivo técnico recolhível", () => {
  // Tradução oficial OACI Anexo 3
  assert.equal(camadasUtil.traduzirQualificadorSigmet("EMBD"), "embutida em nuvens");
  assert.equal(camadasUtil.traduzirQualificadorSigmet("frq"), "frequente");
  assert.equal(camadasUtil.traduzirQualificadorSigmet("ISOL"), "isolada");
  assert.equal(camadasUtil.traduzirQualificadorSigmet("OCNL"), "ocasional");
  assert.equal(camadasUtil.traduzirQualificadorSigmet("OBSC"), "obscurecida");
  assert.equal(camadasUtil.traduzirQualificadorSigmet("SEV"), "severa");
  // Código desconhecido preservado exatamente como veio
  assert.equal(camadasUtil.traduzirQualificadorSigmet("SQL"), "SQL");
  assert.equal(camadasUtil.traduzirQualificadorSigmet(null), null);
  assert.equal(camadasUtil.traduzirQualificadorSigmet("   "), null);

  // Título sem [EMBD]/[FRQ] no SIGMET; INMET intacto
  assert.equal(
    camadasUtil.formatarTituloAviso({ fonte: "sigmet", evento: "Tempestade (TS) [EMBD]" }),
    "Tempestade (TS)"
  );
  assert.equal(
    camadasUtil.formatarTituloAviso({ fonte: "sigmet", evento: "Tempestade (TS) [FRQ]" }),
    "Tempestade (TS)"
  );
  assert.equal(
    camadasUtil.formatarTituloAviso({ fonte: "inmet", evento: "Chuvas Intensas [Sul]" }),
    "Chuvas Intensas [Sul]"
  );

  // Extração de FIR real sem inventar
  assert.equal(
    camadasUtil.extrairLocalAviso({
      id: "sigmet:SBAZ:113:1796081400",
      fonte: "sigmet",
      descricao: "SBAZ - SBAZ AMAZONICA FIR EMBD TS FCST",
      municipios: [],
    }),
    "FIR Amazônica (SBAZ)"
  );
  assert.equal(
    camadasUtil.extrairLocalAviso({
      id: "sigmet:SBCW:65:1796081400",
      fonte: "sigmet",
      descricao: "SBCW - SBCW CURITIBA FIR FRQ TS OBS",
      municipios: [],
    }),
    "FIR Curitiba (SBCW)"
  );
  assert.equal(
    camadasUtil.extrairLocalAviso({
      id: "sigmet:SBRE:12:1796081400",
      fonte: "sigmet",
      descricao: "Sem nome de FIR no texto",
      municipios: [],
    }),
    "FIR SBRE"
  );
  assert.equal(
    camadasUtil.extrairLocalAviso({
      id: "inmet:1",
      fonte: "inmet",
      descricao: "Chuva forte",
      municipios: ["3550308", "3509502"],
    }),
    "2 municípios"
  );
  assert.equal(
    camadasUtil.extrairLocalAviso({
      id: "inmet:2",
      fonte: "inmet",
      descricao: null,
      municipios: [],
    }),
    null
  );

  // Motivos reais de cada ramo do coletor (coletor/camadas_avisos.py atualizar())
  const motivoInmetNunca =
    "Falha no INMET (Falha de rede em https://apiprevmet3.inmet.gov.br/avisos/ativos: Remote end closed connection without response); INMET ainda nunca foi consultado e atualizados 29 do SIGMET";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoInmetNunca), {
    resumo: "INMET sem resposta: mostrando só avisos para aviação",
    detalheTecnico: motivoInmetNunca,
  });

  const motivoInmetMantidos =
    "Falha no INMET (consulta completa > 45 min) (Falha de rede em https://apiprevmet3.inmet.gov.br/avisos/ativos: timed out); mantidos 4 do INMET e atualizados 12 do SIGMET";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoInmetMantidos), {
    resumo: "INMET sem resposta: avisos do INMET podem estar velhos",
    detalheTecnico: motivoInmetMantidos,
  });

  const motivoSigmetFalhaMantidos =
    "Falha no SIGMET (Falha de rede em https://aviationweather.gov/api/data/isigmet?format=json: HTTP 503); atualizados 7 do INMET e mantidos 3 do SIGMET";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoSigmetFalhaMantidos), {
    resumo: "SIGMET sem resposta: avisos do INMET atualizados",
    detalheTecnico: motivoSigmetFalhaMantidos,
  });

  const motivoSigmetFalhaNunca =
    "Falha no SIGMET (Resposta ISIGMET da NOAA não é uma lista JSON); atualizados 5 do INMET e SIGMET ainda nunca foi consultado";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoSigmetFalhaNunca), {
    resumo: "SIGMET sem resposta: avisos do INMET atualizados",
    detalheTecnico: motivoSigmetFalhaNunca,
  });

  const motivoAmbosComHistorico =
    "Última consulta há 52 min (> 45 min); INMET e SIGMET indisponíveis (mantidos vigentes anteriores): INMET=timeout; SIGMET=HTTP 502";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoAmbosComHistorico), {
    resumo: "INMET e SIGMET sem resposta: avisos podem estar velhos",
    detalheTecnico: motivoAmbosComHistorico,
  });

  const motivoAmbosSemHistorico =
    "INMET e SIGMET indisponíveis: INMET=Remote end closed connection; SIGMET=timed out";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoAmbosSemHistorico), {
    resumo: "INMET e SIGMET sem resposta: sem avisos disponíveis para consulta",
    detalheTecnico: motivoAmbosSemHistorico,
  });

  const motivoAvisosDesconhecidoTecnico =
    "Erro inesperado ao consultar https://exemplo.gov.br/avisos: HTTP 500";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoAvisosDesconhecidoTecnico), {
    resumo: "Consulta de avisos incompleta",
    detalheTecnico: motivoAvisosDesconhecidoTecnico,
  });

  // Motivo de idade (> 45 min) em avisos e texto longo em português sem marca técnica: preservados inteiros
  const motivoIdade45 = "Última consulta há 50 min";
  assert.deepEqual(camadasUtil.formatarMotivoCamada("avisos", motivoIdade45), {
    resumo: motivoIdade45,
    detalheTecnico: null,
  });

  const textoLongoPt =
    "A atualização dos quadros de satélite demorou mais que o normal porque a rodada recente ainda está sendo publicada pelo provedor";
  assert.ok(textoLongoPt.length > 90);
  assert.deepEqual(camadasUtil.formatarMotivoCamada("satelite", textoLongoPt), {
    resumo: textoLongoPt,
    detalheTecnico: null,
  });

  const fmtRadar = camadasUtil.formatarMotivoCamada(
    "radar",
    "HTTP 502 Bad Gateway from https://api.rainviewer.com/public/weather-maps.json"
  );
  assert.equal(fmtRadar?.resumo, "Falha temporária ao consultar a fonte");
  assert.ok(fmtRadar?.detalheTecnico?.includes("HTTP 502"));

  // Quadro atrasado por idade não é falha de consulta
  const fmtLimpo = camadasUtil.formatarMotivoCamada("satelite", "Último quadro há 75 min");
  assert.deepEqual(fmtLimpo, {
    resumo: "Último quadro há 75 min",
    detalheTecnico: null,
  });

  // Indicador de avisos parciais na aba
  assert.equal(
    camadasUtil.avisosEstaoParciais({
      estado: "atrasado",
      motivo: motivoInmetNunca,
      fonte: "inmet+sigmet",
      credito: "INMET + SIGMET",
      link: null,
      atualizado_em: "2026-12-01T00:00:00Z",
      total: 29,
    }),
    true
  );
  assert.equal(
    camadasUtil.avisosEstaoParciais({
      estado: "ok",
      motivo: null,
      fonte: "inmet+sigmet",
      credito: "INMET + SIGMET",
      link: null,
      atualizado_em: "2026-12-01T00:00:00Z",
      total: 5,
    }),
    false
  );
});

test.after(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});
