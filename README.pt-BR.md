# Controle Climático Brasil

[English](README.md) | Português

Painel de clima para o Brasil: mapa por estado e por município, condições atuais, previsão de hoje e da semana, alertas e camadas de satélite, radar, vento e avisos. Todo número vem de um provedor real e a tela diz de qual. Quando não há dado, o painel mostra "sem dado" em vez de preencher o espaço.

![Demonstração: visão geral, previsão por dia, detalhe do estado, satélite e avisos, tema claro e escuro](docs/img/demo.gif)

<!-- TODO: frase do autor sobre o uso de agentes de IA no desenvolvimento deste projeto -->

## Telas

| | |
|---|---|
| ![Visão geral, tema claro](docs/img/visao-geral.png) | ![Mapa colorido pela previsão, com escolha do dia](docs/img/mapa-previsao.png) |
| Visão geral, tema claro | Mapa de previsão (máxima do dia) com escolha do dia |
| ![Detalhe do estado com hoje e os próximos 7 dias](docs/img/estado.png) | ![Camada de satélite, tema escuro](docs/img/camadas-escuro.png) |
| Estado aberto: hoje e os próximos 7 dias | Camada de satélite, tema escuro |

No celular (390 px de largura):

<img src="docs/img/celular.png" alt="Visão geral em tela de 390 px" width="260">

O vídeo completo está em [docs/video/demo.webm](docs/video/demo.webm).

## O problema

Há muita informação meteorológica aberta, mas cada provedor responde de um jeito: formatos diferentes, cotas de uso, horários de atualização distintos, modelos de previsão que divergem e observações que cobrem só alguns pontos. Juntar isso numa tela exige decidir, ponto a ponto, qual valor mostrar, quando ele é velho demais e o que fazer quando uma fonte cai.

A regra que organiza o projeto é **nunca inventar dado**:

- sem simulação, sem interpolação de valores e sem preencher lacuna com média de outro dia;
- sem dado novo para um ponto, o último valor real continua, marcado como `desatualizado` e com o horário dele; se nunca houve, o campo é `null`;
- cada valor guarda de onde veio (`fontes`, `por_fonte`), e observação (estação meteorológica) fica separada de previsão (modelo).

## Como funciona

```mermaid
flowchart LR
    subgraph EXT["Fontes externas (HTTP)"]
        IBGE["IBGE: estados, municípios, malhas"]
        GDF["Geoportal do DF: 37 regiões administrativas"]
        METAR["NOAA AviationWeather: METAR e SIGMET"]
        OM["Open-Meteo"]
        MET["MET Norway"]
        CPTEC["CPTEC/INPE via BrasilAPI"]
        GIBS["NASA GIBS: satélite"]
        RV["RainViewer: radar"]
        INMET["INMET: avisos"]
        GFS["NOAA NOMADS: GFS 0,5 grau"]
    end

    subgraph COL["Coletor (Python, só biblioteca padrão)"]
        BASE["Ciclo-base: 164 pontos<br/>METAR 10 min, MET 30 min,<br/>Open-Meteo 60 min, CPTEC 6 h"]
        PED["Vigias de pedidos<br/>municípios e previsão de cidade"]
        CAM["Camadas animadas, uma thread cada:<br/>satélite, radar, vento, avisos"]
    end

    DADOS[("dados/<br/>JSON e imagens,<br/>gravação atômica")]

    subgraph SRV["Servidor (Rust, axum, em Docker)"]
        API["API /api/* e arquivos da tela<br/>dados/ montado somente leitura"]
    end

    UI["Tela (React, TypeScript, Vite, d3-geo)"]

    IBGE --> BASE
    GDF --> BASE
    METAR --> BASE
    OM --> BASE
    MET --> BASE
    CPTEC --> BASE
    IBGE --> PED
    OM --> PED
    MET --> PED
    METAR --> PED
    GIBS --> CAM
    RV --> CAM
    INMET --> CAM
    METAR --> CAM
    GFS --> CAM

    BASE --> DADOS
    PED --> DADOS
    CAM --> DADOS
    DADOS --> API
    API <--> UI
    API -. "cria dados/pedidos/*.pedido (arquivo vazio)" .-> PED
```

Python e Rust não se chamam. A passagem é por arquivo:

1. O coletor grava `dados/snapshot.json` (27 estados, capitais, mesorregiões, alertas, estado de cada provedor), as camadas em `dados/camadas/` e as previsões em `dados/previsao/`.
2. O servidor lê esses arquivos para a memória, confere data e tamanho a cada 2 segundos e troca a versão quando muda. Se um arquivo vier inválido, mantém a última versão boa.
3. Municípios e previsão de cidade são coletados sob demanda, para não gastar a cota da Open-Meteo com milhares de pontos que ninguém abriu. A tela pede `GET /api/estados/{UF}/municipios`; se o arquivo falta ou tem mais de 30 minutos, o servidor cria um marcador vazio em `dados/pedidos/`, responde `202` e o coletor, que olha essa pasta a cada 2 segundos, faz a coleta e grava o resultado. A tela repete o pedido até receber o dado.

### Como os provedores viram um valor

- Estação METAR a até 25 km do ponto e com observação de até 2 horas: temperatura, umidade e vento vêm dela (`observado: true`). A umidade sai da temperatura e do ponto de orvalho (fórmula de Magnus).
- Sem estação perto: média de Open-Meteo e MET Norway, ou só o que respondeu.
- A direção do vento é a média vetorial, nunca a aritmética.
- Chuva do dia vem da Open-Meteo e é total do dia do modelo, inclusive horas futuras; é rotulada assim.
- Os valores de cada provedor ficam em `por_fonte`, para conferência.

### Alertas

São regras do próprio projeto, aplicadas a cada capital, mesorregião e município, e não substituem os avisos oficiais:

| Tipo | Amarelo | Laranja | Vermelho |
|---|---|---|---|
| Calor (temperatura) | 32 °C ou mais | 35 °C ou mais | 38 °C ou mais |
| Baixa umidade | 30 % ou menos | 20 % ou menos | 12 % ou menos |
| Chuva do dia | 20 mm ou mais | 30 mm ou mais | 50 mm ou mais |
| Vento | 40 km/h ou mais | 60 km/h ou mais | 80 km/h ou mais |

Os avisos oficiais do INMET e os SIGMET aparecem como camada separada, com a fonte indicada.

## Decisões e por quê

**Servidor em Rust, rodando em Docker.** A API só serve arquivos que já estão prontos, então o trabalho dela é ler, guardar em memória e responder rápido. A compressão gzip é feita uma vez por versão do dado, não por requisição, e imagens são lidas do disco sem ficar na memória. O motivo de rodar em container é prático: o Smart App Control do Windows bloqueia executáveis não assinados, então o binário é compilado e executado dentro do Docker. De quebra, o container recebe `dados/` somente leitura; o único lugar onde ele grava é `dados/pedidos/`. Para editar o Rust no VS Code, o repositório traz um Dev Container, porque o `rust-analyzer.exe` sofre o mesmo bloqueio.

**Arquivos atômicos.** O coletor grava em arquivo temporário, força a escrita em disco e troca com `os.replace`. Quem lê nunca vê JSON pela metade, e não é preciso trava entre os dois processos.

**Limite de cota.** A Open-Meteo gratuita permite 10 000 chamadas por dia, 5 000 por hora e 600 por minuto, contando cada coordenada. O coletor mantém um orçamento diário em disco com teto de 9 000, limita o peso por minuto e por hora com folga abaixo do publicado, obedece `Retry-After`, e dá prioridade ao pedido de um usuário sobre a atualização periódica. Para a MET Norway, respeita `Expires` e `If-Modified-Since`.

**Camadas isoladas.** Satélite, radar, vento e avisos rodam cada um em sua thread, com tempo limite e espera crescente depois de falha. Uma camada travada não atrasa a coleta-base nem as outras. Cada download é limitado a 5 MB e a assinatura do arquivo (JPEG, PNG, GRIB) é conferida antes de gravar.

**Só biblioteca padrão no coletor.** Sem `pip install`: `urllib`, `json`, `threading`, `concurrent.futures`. Até o leitor de GRIB2 usado para o vento do GFS é próprio e cobre só o subconjunto necessário. O custo é mais código nosso; o ganho é zero dependência para auditar e atualizar.

**Previsão sem somar duas vezes.** A MET Norway entrega a série hora a hora no início e em blocos de 6 horas depois. O cálculo usa a série sem sobreposição, nunca soma blocos que se cruzam, marca como `aproximado` o dia que recebe horas de um bloco que atravessa a meia-noite e deixa de fora o dia sem cobertura suficiente. As horas de hoje que já passaram vêm de previsões anteriores guardadas pelo coletor; são previsão, nunca medição.

**Encerramento limpo.** O `run.py` abre o Windows em um Job Object para que o coletor e o container morram junto com ele, mesmo se for encerrado à força, e o servidor sai sozinho se perder a entrada padrão (`--parar-com-stdin`).

## Rodar do zero

Requisitos: Python 3.12, Node 20 ou mais novo (usado só para gerar a tela; testado com a 24) e Docker Desktop aberto. Testado no Windows 11; o servidor roda em Linux dentro do container.

```
git clone https://github.com/Beas-rgb/controle-climatico-brasil.git
cd controle-climatico-brasil

cd frontend
npm ci
npm run build
cd ..

python run.py          # porta 8000
python run.py 8080     # outra porta
```

Abra http://127.0.0.1:8000. Na primeira vez o `run.py` constrói a imagem do servidor (alguns minutos) e o coletor baixa a geografia e faz a primeira coleta; até lá a API responde "dados ainda não coletados". Os dados ficam em `dados/`, que não vai para o Git.

O terminal do `run.py` aceita: `status` (fontes, horário dos dados, alertas, coletor), `abrir` (navegador), `ajuda` e `sair` (ou `Ctrl+C`).

**Identificação nas requisições.** O coletor se identifica a todas as fontes com `controle-climatico-brasil/1.0 (+https://github.com/Beas-rgb/controle-climatico-brasil)`, como os termos da MET Norway pedem (nome da aplicação e endereço de contato). Quem fizer um fork deve trocar isso pela própria identificação, sem editar o código:

```
set CONTROLE_CLIMATICO_USER_AGENT=meu-projeto/1.0 (+https://github.com/<usuario>/<repositorio>)
```

No PowerShell: `$env:CONTROLE_CLIMATICO_USER_AGENT = "..."`. No Linux ou macOS: `export CONTROLE_CLIMATICO_USER_AGENT="..."`.

### Só o coletor

```
python coletor/coletor.py --uma-vez                 # uma coleta completa e sai
python coletor/coletor.py --uma-vez --somente-cache # sem rede, reaproveita dados/cache/
python coletor/validar.py                           # confere dados/ contra o contrato
```

### Desenvolver a tela

```
cd frontend
npm run dev     # http://127.0.0.1:5173, com /api encaminhado para http://127.0.0.1:8000
```

## Testes

Nenhum teste usa a internet: a rede é bloqueada nos testes e as respostas dos provedores são gravadas.

```
python coletor/testar_previsao.py
python coletor/testar_previsao_coleta.py
python coletor/testar_camadas.py
python coletor/testar_camadas_fontes.py
python coletor/testar_limitador.py      # parte dos casos precisa de dados/ e é pulada sem ele

cd frontend
npx tsc --noEmit
node --test tests/*.test.mjs
npm run build

cd ../servidor                           # precisa de Rust; no Windows, use o Dev Container
cargo check --locked
cargo test --locked
```

O mesmo conjunto roda no GitHub Actions (`.github/workflows/ci.yml`) com versões fixas de Python, Node e Rust. O coletor é testado com relógio acelerado e respostas simuladas (limite da Open-Meteo, virada de dia, fusos, blocos de 6 horas, valores nulos, resposta 304, formatos inesperados do INMET).

## Fontes de dados

| Fonte | Uso | Licença ou termos (conferidos nos textos oficiais) |
|---|---|---|
| [Open-Meteo](https://open-meteo.com) | modelo: temperatura, umidade, vento, chuva, nuvens | CC BY 4.0, com crédito. A API gratuita é só para uso não comercial e tem limites por minuto, hora e dia |
| [MET Norway](https://api.met.no) | modelo: mesmos campos e previsão da semana | NLOD 2.0 e CC BY 4.0, com crédito a "MET Norway". Exige User-Agent que identifique a aplicação (o coletor envia o nome do projeto e o endereço do repositório) e limite de 20 req/s |
| [NOAA AviationWeather](https://aviationweather.gov/data/api/) | observações METAR e SIGMET | Informação do NWS em domínio público, sem uso que sugira endosso. API limitada a 100 req/min |
| [NASA GIBS](https://nasa-gibs.github.io/gibs-api-docs/) | imagens de satélite | Dados abertos da NASA; pede-se o agradecimento citado no [guia de uso](https://www.earthdata.nasa.gov/engage/open-data-services-software-policies/data-use-guidance) |
| [RainViewer](https://www.rainviewer.com/api.html) | radar | API gratuita só para uso pessoal e educacional; crédito com link obrigatório |
| [NOAA NOMADS](https://nomads.ncep.noaa.gov/) | vento e nuvens previstos (GFS 0,5 grau) | Dados do governo dos EUA; não encontrei uma licença explícita na página consultada |
| [CPTEC/INPE](https://www.cptec.inpe.br) via [BrasilAPI](https://brasilapi.com.br) | previsão oficial das capitais | Código da BrasilAPI sob MIT. Não confirmei a licença dos dados do CPTEC |
| [IBGE](https://www.ibge.gov.br) | estados, municípios, malhas | Não consegui abrir os termos (o site bloqueou a leitura automática); confira antes de redistribuir |
| Geoportal do DF | 37 regiões administrativas | Não confirmei os termos de uso |
| [INMET](https://portal.inmet.gov.br) | avisos meteorológicos | API sem documentação pública; não confirmei termos e ela pode mudar sem aviso |

Mais detalhes, endereços usados e cuidados de cada fonte em [docs/fontes.md](docs/fontes.md). Os termos da MET Norway pedem ainda que uma pessoa responsável tenha lido e aceitado as condições antes do uso; quem rodar o coletor com frequência deve lê-los.

O projeto é de estudo e portfólio, sem fins comerciais. Os dados coletados não são redistribuídos pelo repositório (`dados/` fica fora do Git); cada um continua sujeito aos termos do provedor.

## Limitações

- **Alcance dos provedores.** Observação real só existe onde há estação METAR, ou seja, aeroportos. O resto do mapa é modelo, e a tela marca qual é qual. As duas fontes de modelo podem divergir entre si.
- **Municípios sob demanda.** A primeira abertura de um estado espera a coleta, e a tela mostra "coletando". Com a cota da Open-Meteo esgotada ou bloqueada, o arquivo sai sem essa fonte e o complemento é feito depois.
- **Alertas simples.** Limiares fixos sobre o valor atual, sem considerar clima local, acumulado de vários dias nem terreno. Não são avisos oficiais.
- **INMET.** O endereço de avisos não é documentado. Se mudar, a camada de avisos fica "indisponível" com o motivo, e o resto continua funcionando.
- **Satélite e radar.** Os quadros guardam só as últimas horas. O radar cobre parte do país; fora dele a tela mostra "sem radar", que não quer dizer "sem chuva".
- **Fusos.** Os deslocamentos de fuso são fixos (sem horário de verão desde 2019) e não dependem de `tzdata`, porque o `zoneinfo` do Windows não vem com ele.
- **Uso local.** Pensado para rodar na máquina de quem desenvolve, com a porta presa a `127.0.0.1`. Não há autenticação, HTTPS nem proteção contra carga, e o servidor não foi projetado para ser exposto na internet.
- **Servidor em Windows.** O fluxo documentado depende do Docker Desktop. Em Linux ou macOS o `run.py` deve funcionar com Docker, mas não foi testado ali.
- **Testes de interface.** A tela tem testes de lógica (formatação, ordenação de quadros, utilidades do mapa), não testes automatizados de navegador.

## Licença

Código sob a licença MIT (arquivo `LICENSE`), copyright de João Gabriel. A licença cobre só o código deste repositório: os termos de cada provedor de dados, listados acima e em [docs/fontes.md](docs/fontes.md), continuam valendo para quem usar o projeto, inclusive os limites de uso não comercial da Open-Meteo e de uso pessoal e educacional da RainViewer.

## Estrutura

| Pasta | O que tem |
|---|---|
| `coletor/` | coleta, análise, validação e testes (Python) |
| `servidor/` | API e arquivos da tela (Rust, axum) e Dockerfile |
| `frontend/` | tela (React, TypeScript, Vite) e testes |
| `run.py` | lançador: constrói a imagem, sobe servidor e coletor, terminal de comandos |
| `LICENSE` | licença MIT |
| `docs/` | detalhes das fontes e imagens do README |
| `.devcontainer/`, `.vscode/` | ambiente para editar o Rust no VS Code |
| `dados/` | gerado em execução; fora do Git |
