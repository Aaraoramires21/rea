# TelaViva

Gravador de tela para Windows, feito do zero. Grava a tela inteira ou uma área que você escolhe, com zoom que segue o mouse, print com um clique, câmera lenta, vídeo acelerado e timelapse.

## Como usar

1. Instale o [Python 3.11 ou mais novo](https://www.python.org/downloads/) e marque “Add Python to PATH” na instalação.
2. Dê dois cliques em `iniciar.bat`. Na primeira vez ele baixa o que precisa (leva alguns minutos).

Para ter um `TelaViva.exe` que abre sem Python, dê dois cliques em `gerar_exe.bat`. O programa fica em `dist\TelaViva\`.

## O que ele faz

- **Área de gravação**: tela inteira, uma tela específica ou uma área que você desenha com o mouse. A barra de controle e a moldura não aparecem no vídeo.
- **Zoom**: liga e desliga durante a gravação, aproxima de 1,25x até 6x, segue o mouse com movimento suave.
- **Print**: da tela, da área que está sendo gravada ou de uma área nova. Salva em PNG e já copia para a área de transferência.
- **Velocidade**: 0,25x e 0,5x (câmera lenta), 1x, 2x, 4x, 8x, 16x e 60x (timelapse).
- **Qualidade**: Alta, Máxima (padrão) ou Sem perdas. Usa a placa de vídeo (NVIDIA, Intel ou AMD) quando existe, senão o processador.
- **Fluidez**: 24, 30 ou 60 quadros por segundo.
- **Cursor**: mostra o cursor real do Windows, destaca cliques (vermelho no esquerdo, azul no direito) e pode ter um círculo amarelo.
- **Áudio**: som do computador e microfone, juntos ou separados.
- **Pausar e continuar**, contagem regressiva e cronômetro.

## Atalhos (funcionam em qualquer programa)

| Atalho | Ação |
| --- | --- |
| Ctrl+Alt+R | Começar ou parar a gravação |
| Ctrl+Alt+P | Pausar ou continuar |
| Ctrl+Alt+Z | Ligar ou desligar o zoom |
| Ctrl+Alt+Seta para cima / baixo | Aumentar ou diminuir o zoom |
| Ctrl+Alt+S | Print |
| Ctrl+Alt+A | Print de uma área |

Os vídeos vão para `Vídeos\TelaViva` e os prints para `Imagens\TelaViva`. Dá para trocar as pastas na janela.

## Detalhes

- Câmera lenta captura até 60 quadros por segundo. Em 0,25x com 60 quadros por segundo, cada quadro aparece duas vezes.
- “Sem perdas” gera um `.mkv` muito grande, para editar depois. Para assistir e compartilhar, use “Máxima”.
- O áudio acompanha a velocidade escolhida (fica mais grave na câmera lenta e mais agudo no modo rápido).
- Precisa do Windows 10 (versão 2004) ou mais novo para esconder a barra de controle do vídeo.
