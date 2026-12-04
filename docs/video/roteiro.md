# Roteiro do vídeo de demonstração

Duração alvo: 30 a 45 s, 1440x900, sem áudio. Só o que a tela mostra de verdade; nenhum dado é editado.

| Tempo (aprox.) | Cena | O que aparece |
|---|---|---|
| 0 a 6 s | Visão geral | Página aberta no mapa do Brasil, resumo nacional e alertas; rolagem lenta até o fim da página e volta |
| 6 a 16 s | Mapa por Previsão | Botão "Previsão"; troca dos dias (Hoje, Amanhã e os seguintes), com a legenda "previsão na capital" |
| 16 a 27 s | Estado aberto | Clique em um estado (MG); condições atuais, previsão de hoje (4 períodos) e os 7 dias; abre um dia para ver as horas |
| 27 a 40 s | Tempo | Volta ao Brasil; modo "Tempo"; camada Satélite tocando (linha do tempo observada); camada Avisos |

Regras:
- O vídeo mostra o app rodando em http://127.0.0.1:8000 com dados reais coletados na hora. Não gravar com o coletor parado há horas (aparece "atrasado").
- Sem dado pessoal na tela (a barra do navegador não entra: a gravação é só da página).
- O texto da tela vale como legenda; não há narração.
- Arquivos finais: `demo.gif` (até 8 MB, para o README) e `demo.webm`. O MP4 não sai desta máquina (ver abaixo).

## Como gravar

```
python docs/video/gravar_demo.py --saida <pasta temporária>      # grava demo.webm e converte para demo.gif
python docs/video/gravar_demo.py --ensaio --saida <pasta>        # versão curta, só para testar
python docs/video/gravar_demo.py --prints docs/img               # só os prints (PNG) das quatro cenas
```

Requisitos: Python com `playwright` e o Chromium do Playwright já instalados (`python -m playwright install chromium`
se faltar). Para o GIF usa-se o ffmpeg que vem com o Playwright e `numpy`; nada de Pillow. O ffmpeg do Playwright só
sabe VP9/WebM e PNG, então não gera MP4 nem GIF sozinho: `webm_para_gif.py` cuida do GIF (paleta global e quadros
só com as diferenças). Se houver um ffmpeg completo no PATH, o script também gera `demo.mp4`.

A gravação roda em pasta temporária; `demo.gif` vai para `docs/img/` (referido no README) e `demo.webm` (~12 MB) para `docs/video/`. Acima de ~15 MB o WebM é grande
demais para o Git e fica fora do repositório.
