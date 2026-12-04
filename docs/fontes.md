# Fontes de dados

Tudo o que o coletor baixa, de onde, com que frequência e sob quais termos. As colunas de licença trazem
só o que foi conferido nos textos oficiais das fontes em 03/12/2026; o que não deu para confirmar está dito.
Termos mudam: confira de novo antes de redistribuir dados ou usar o projeto de forma comercial.

## Frequência de coleta

| Fonte | Endereço usado | Frequência |
|---|---|---|
| METAR (NOAA AviationWeather) | `aviationweather.gov/api/data/metar?ids=...&format=json` em lote; estações em `/api/data/stationinfo` (guardadas em cache) | 10 min |
| MET Norway | `api.met.no/weatherapi/locationforecast/2.0/complete`, uma requisição por ponto | 30 min; respeita `Expires` e `If-Modified-Since` |
| Open-Meteo | `api.open-meteo.com/v1/forecast`, lotes de 50 coordenadas | 60 min na coleta-base; sob demanda para municípios |
| CPTEC/INPE via BrasilAPI | `brasilapi.com.br/api/cptec/v1/clima/previsao/{id}` e `/{id}/6` | 6 h, só capitais |
| IBGE | `servicodados.ibge.gov.br` (localidades e malhas) | baixa só o que falta e guarda em `dados/cache/` |
| Geoportal do DF | serviço ArcGIS `LIMITES/MapServer/1` | uma vez, em cache |
| NASA GIBS | WMS `gibs.earthdata.nasa.gov/wms/epsg3857/best/wms.cgi`, camada GOES-East ABI banda 13 (infravermelho) | 10 min, só quadro novo |
| RainViewer | `api.rainviewer.com/public/weather-maps.json` e tiles | 10 min, só quadro novo |
| INMET | `apiprevmet3.inmet.gov.br/avisos/ativos` | 20 min |
| SIGMET (NOAA AviationWeather) | `aviationweather.gov/api/data/isigmet?format=json` | 20 min |
| NOAA NOMADS | `nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p50.pl` (GRIB2 filtrado) | no máximo uma rodada por publicação |

## Termos, fonte por fonte

**Open-Meteo.** Termos em open-meteo.com/en/terms. A API gratuita é para uso não comercial (sites ou apps sem
assinatura nem anúncio, pesquisa pública, educação), com menos de 10 000 chamadas por dia, 5 000 por hora e
600 por minuto, e os dados seguem a licença CC BY 4.0. Cada coordenada de uma chamada em lote conta como uma
chamada. O coletor trabalha abaixo disso: teto diário de 9 000 e folga de cerca de 10 % nos limites por hora e por minuto.

**MET Norway.** Licença NLOD 2.0 e CC BY 4.0; o crédito sugerido é "Data from MET Norway". Os termos exigem um
User-Agent que identifique a aplicação (nome, versão opcional) e traga um e-mail ou site de contato, proíbem
texto aleatório ou falso nesse campo, pedem tráfego abaixo de 20 requisições por segundo, cache local e nunca
repetir um pedido antes do `Expires`. O coletor envia `controle-climatico-brasil/1.0 (+https://github.com/Beas-rgb/controle-climatico-brasil)`
a todas as fontes; um fork define `CONTROLE_CLIMATICO_USER_AGENT` com a própria identificação. Os termos têm ainda
uma seção sobre agentes de IA: o acordo precisa ser lido e aceito por uma pessoa responsável antes do uso, e o
autor do projeto os leu e aceitou.

**NOAA AviationWeather (METAR, SIGMET).** Limite de 100 requisições por minuto e pedido de User-Agent próprio.
O NWS declara que a informação das suas páginas está em domínio público, podendo ser usada para qualquer fim
lícito, desde que não se diga que é sua nem se sugira endosso ou afiliação com o NOAA/NWS. A página da API
não traz uma licença separada para os dados.

**NASA GIBS.** A NASA promove acesso aberto aos dados. Pede que quem usa o GIBS cite: "We acknowledge the use of
imagery provided by services from NASA's Global Imagery Browse Services (GIBS), part of NASA's Earth Science Data
and Information System (ESDIS)." O coletor grava esse crédito, com o link da fonte, no índice das camadas (`dados/camadas/indice.json`).

**RainViewer.** A API pública gratuita é para uso pessoal e educacional, sem garantia de disponibilidade. Exige
mencionar a RainViewer como fonte, com link para rainviewer.com, em lugar visível. O projeto não usa zoom acima de 7.

**NOAA NOMADS (GFS).** Dados de modelo do governo dos EUA. Não achei uma licença escrita na página consultada
(nomads.ncep.noaa.gov); vale a regra geral de dados públicos do NOAA, mas isso não foi confirmado em texto.

**CPTEC/INPE via BrasilAPI.** A BrasilAPI é código aberto sob licença MIT. A licença dos dados do CPTEC não foi
confirmada. O site do INPE informa que o conteúdo do portal está sob Creative Commons Atribuição-SemDerivações 3.0,
mas isso trata do site, não necessariamente do dado entregue pela API. O endpoint `/clima/capital` da BrasilAPI
estava com erro 500 e não é usado.

**IBGE.** Os termos de uso e a licença de malhas e localidades não puderam ser lidos (o site recusou a consulta
automática). Não afirmo licença aqui; confira em ibge.gov.br antes de redistribuir malhas.

**Geoportal do DF.** Os termos de uso do serviço de limites das regiões administrativas não foram confirmados. Os
nomes chegam com a codificação errada e o coletor corrige para UTF-8.

**INMET.** O endereço usado para avisos não é documentado publicamente e pode mudar. Em 01/12 o servidor fechava a
conexão quando o User-Agent trazia o sufixo "(python-urllib)"; em 03/12 aceitou o User-Agent do projeto (um
pedido, resposta 200), que passou a valer também para o INMET. Termos de uso não confirmados.

## Crédito na tela

O coletor entrega o crédito de cada camada (`credito` e `link` em `indice.json`) e o estado de cada provedor
(`fontes` em `snapshot.json`); a tela os exibe na seção de fontes e nos painéis das camadas. As fontes que
exigem crédito visível (RainViewer, NASA GIBS, MET Norway, Open-Meteo) precisam continuar aparecendo na interface
depois do redesenho.
