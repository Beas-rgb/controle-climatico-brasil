# Relatório — Oito Ajustes v3.5 no Frontend (`task_6c9c0b25e8ff` / `ctx_051a518631fc`)

## 1. Tabela item a item (`msg_90f617696d94` e `msg_c8ea5bb7fccf`)

| # | Item | Status | Evidência (`arquivo:linha`) |
|---|---|---|---|
| a | Fixtures dos testes no formato exato do contrato + fixtures reais (`capitais.json` e `municipios/RA-I.json`) | **Feito** | `frontend/tests/fixtures/capitais.json:1`, `frontend/tests/fixtures/municipios/RA-I.json:1`, `frontend/tests/v35-unit.test.mjs:33-49` (`makeDia` no formato exato do contrato) e `frontend/tests/v35-unit.test.mjs:445-545` (testes com as fixtures reais + variações de `cptec` e nulos) |
| b | Trocar o teste que só procurava texto no código-fonte por testes de comportamento | **Feito (lógica pura); Pendente (integração DOM/navegador com porta 8000)** | `frontend/src/previsaoUtil.ts:581-618` (`proximoPassoPolling202`, `deveRebuscarMunicipiosAntigos`), usados em `frontend/src/App.tsx:166,246` e `frontend/src/components/DetalheEstado.tsx:148,169`; testados comportamentalmente em `frontend/tests/v35-unit.test.mjs:333-370` (além de `fetchComTimeoutCorpo` e `AbortController` em `frontend/tests/v35-unit.test.mjs:385-441`) |
| c | `validarCptecDia` não descartar o dia quando `condicao` for `null` havendo `min`/`max` | **Feito** | `frontend/src/tipos.ts:90-94` (`condicao: string | null`), `frontend/src/previsaoUtil.ts:32-38` (mantém se ao menos um de `condicao`/`min`/`max` existir), `frontend/src/components/PrevisaoSemana.tsx:275-286` (renderiza `Mín./Máx.` mesmo com `condicao: null`), testado em `frontend/tests/v35-unit.test.mjs:142-193` e `518-531` |
| d | Aviso de vento com 4 horários em todos os dias com `resolucao_h === 6`, aproximado ou não | **Feito** | `frontend/src/components/PrevisaoSemana.tsx:229-231` (`Vento máx. (4 horários)`) e `frontend/src/components/PrevisaoSemana.tsx:267-273` (bloco independente de `dia.aproximado`) |
| e | `rotuloCondicaoMet`: `sleet` e `snow` em português e nunca expor código cru | **Feito** | `frontend/src/previsaoUtil.ts:513-539` (`sleet`, `heavysleet`, `lightsleet`, `snow`, `heavysnow`, `lightsnow`, `rainshowers` + fallback `"Condição indefinida"`), testado em `frontend/tests/v35-unit.test.mjs:271-288` |
| f | Limiar de chuva da frase = `1 mm` (igual ao ícone) e `"a partir de"`, `"até"` e `"próximos dias"` pelo calendário | **Feito** | `frontend/src/previsaoUtil.ts:290-411` (`LIMIAR_CHUVA_FRASE_MM = 1`, `diasCalendarioConsecutivos`, `gerarFraseResumoSemana`), testado em `frontend/tests/v35-unit.test.mjs:54-137` e `465-468` |
| g | `valido_ate` sem fuso = vencido (como no Rust) | **Feito** | `frontend/src/previsaoUtil.ts:164-179` (`REGEX_FUSO_ISO` obrigatório em `previsaoVencida`), testado em `frontend/tests/v35-unit.test.mjs:214-230` e `474-482` |
| h | Coleta atrasada a partir de `30 min` (não `90 min`) | **Feito** | `frontend/src/previsaoUtil.ts:541-557` (`LIMITE_COLETA_ATRASADA_MS = 30 * 60 * 1000`), usado em `frontend/src/App.tsx:537`, testado em `frontend/tests/v35-unit.test.mjs:372-379` |

---

## 2. Explicação da contagem de testes (15 -> 14 -> 16)

- Na rodada anterior (`task_76dc7f66b771`, 17:09), a suíte `frontend/tests/v35-unit.test.mjs` tinha **15** testes, sendo **3 deles verificações estáticas por regex no código-fonte**:
  1. `v3.5 #6: aria-controls é condicional nos componentes expansíveis`
  2. `Sonnet #1, #2, #3: App.tsx e DetalheEstado.tsx têm limite 202, AbortController e visibilidade`
  3. `Contrato v3.5 ajustado: aviso de vento em 4 horários no bloco de 6 h e sem afirmar 'sem trovoada'`
- Ao atender o item 2 da `msg_90f617696d94` (17:12), removi esses **3 testes de busca de texto no código-fonte** e adicionei **2 testes comportamentais** (`proximoPassoPolling202` e `deveRebuscarMunicipiosAntigos`), resultando em `15 - 3 + 2 = 14` testes.
- Nesta retomada (20:50), com a cópia das fixtures reais (`capitais.json` e `municipios/RA-I.json`), adicionei **2 testes com as fixtures reais e variações de `cptec`/nulos**, totalizando **16/16** testes comportamentais e de contrato.

---

## 3. Pendentes (dependem do servidor 8000 no ar / build autorizado)

- **Validação ponta a ponta no navegador contra o servidor Rust na porta 8000** (rotas reais `/api/previsao/capitais`, `/api/municipios/{id}/previsao` com `200`/`202`/`429`, `/api/cidades?q=`, ciclo real de `AbortController` na troca rápida de UF, rebusca após 30 min com aba visível/oculta, e conferência visual do aviso de vento de 4 horários e `cptec` com `condicao: null` em claro/escuro 1440 px e 390 px).
- **Publicação do build em `frontend/dist`** (não executada conforme restrição explícita).

---

## 4. Saídas reais de validação

### `npx tsc --noEmit` (em `frontend/`)
```text
TSC_EXIT=0
```
(zero erros de TypeScript).

### `node --test tests/v35-unit.test.mjs` (em `frontend/`)
```text
✔ v3.5 frase #1: limiar de 1 mm e chuva amanhã não escondida por trovoada no sábado (3.2108ms)
✔ v3.5 frase #2: 'a partir de' respeita calendário e nunca ocorre após lacuna null ou dia pulado (0.2577ms)
✔ v3.5 frase #3: 'Sem chuva significativa' exige calendário contínuo e limiar < 1 mm (0.2821ms)
✔ v3.5 validação: zero defaults inventados e validarCptecDia preserva min/max com condicao null (2.9039ms)
✔ v3.5 barra: exige min e max e calcula proporção exata sem piso de 8% (0.6482ms)
✔ v3.5 expiração e 429: parseRetryAfterSeg e previsaoVencida (sem fuso = vencido) (0.7781ms)
✔ v3.5 API cidade: obterPrevisaoMunicipio trata 429 Retry-After e JSON na raiz sem envelope (42.5282ms)
✔ v3.5 rótulos: rotuloCondicaoMet traduz sleet/snow e nunca expõe código cru (0.2602ms)
✔ Busca de cidade: validarBuscaCidades e buscarCidades (1.7173ms)
✔ Sonnet #2: proximoPassoPolling202 limita retentativas e encerra com 'esgotado' (0.2843ms)
✔ Sonnet #1: deveRebuscarMunicipiosAntigos exige aba visível, >= 30 min, cooldown e sem concorrência (0.2846ms)
✔ Sonnet #5: dadosColetaAtrasados usa limite de 30 min (ciclo de 10 min) (0.1415ms)
✔ Sonnet #4: fetchComTimeoutCorpo aborta se response.json() travar após headers (47.8932ms)
✔ Sonnet #3: fetchComTimeoutCorpo respeita cancelamento via AbortController externo (0.7423ms)
✔ Fixtures reais v3.5: capitais.json (DF) valida integralmente e gera frase/horas corretas (2.2669ms)
✔ Fixtures reais v3.5: municipios/RA-I.json (raiz sem envelope) + variações cptec e nulos (1.7348ms)
ℹ tests 16
ℹ suites 0
ℹ pass 16
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 537.7262
TEST_EXIT=0
```
