"""Converte um vídeo (WebM) em GIF leve usando só o ffmpeg do Playwright e numpy.

O ffmpeg que acompanha o Playwright não tem codificador de GIF nem decodificador de PNG filtrado, então:
1. o ffmpeg extrai quadros PNG sem filtro (`-pred none`), reduzidos e com menos quadros por segundo
   (`-r`; esse build não tem o filtro `fps`);
2. este script lê os PNG (zlib + numpy), cria uma paleta global de 255 cores (corte pela mediana) e
   grava o GIF com LZW próprio, guardando em cada quadro só a área que mudou.

Uso: python webm_para_gif.py entrada.webm saida.gif [--largura 800] [--fps 8] [--limite-mb 8]
"""
from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np


def achar_ffmpeg() -> str:
    atalho = shutil.which("ffmpeg")
    if atalho:
        return atalho
    pasta = Path.home() / "AppData/Local/ms-playwright"
    if not pasta.is_dir():
        pasta = Path.home() / ".cache/ms-playwright"
    for candidato in sorted(pasta.glob("ffmpeg-*/ffmpeg*")):
        if candidato.suffix in ("", ".exe") and candidato.is_file():
            return str(candidato)
    raise SystemExit("ffmpeg não encontrado (nem no PATH nem no Playwright)")


def extrair_quadros(video: Path, pasta: Path, largura: int, fps: float) -> list[Path]:
    comando = [achar_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
               "-r", f"{fps:g}", "-vf", f"scale={largura}:-2:flags=lanczos", "-pred", "none",
               str(pasta / "q%05d.png")]
    resultado = subprocess.run(comando, capture_output=True, text=True)
    if resultado.returncode != 0:
        raise SystemExit(f"ffmpeg falhou: {resultado.stderr.strip()[:400]}")
    quadros = sorted(pasta.glob("q*.png"))
    if not quadros:
        raise SystemExit("ffmpeg não gerou quadros")
    return quadros


def ler_png(caminho: Path) -> np.ndarray:
    """PNG de 8 bits, RGB ou RGBA, sem entrelaçamento e sem filtro (o que o ffmpeg gera com -pred none)."""
    dados = caminho.read_bytes()
    assert dados[:8] == b"\x89PNG\r\n\x1a\n", "não é PNG"
    pos, idat, ihdr = 8, [], None
    while pos < len(dados):
        tamanho, tipo = struct.unpack(">I4s", dados[pos:pos + 8])
        corpo = dados[pos + 8:pos + 8 + tamanho]
        pos += 12 + tamanho
        if tipo == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", corpo)
        elif tipo == b"IDAT":
            idat.append(corpo)
    largura, altura, profundidade, cor, _, _, entrelacado = ihdr
    assert profundidade == 8 and cor in (2, 6) and entrelacado == 0, ihdr
    canais = 3 if cor == 2 else 4
    bruto = np.frombuffer(zlib.decompress(b"".join(idat)), dtype=np.uint8).reshape(altura, 1 + largura * canais)
    assert not bruto[:, 0].any(), "PNG com filtro: faltou -pred none"
    return bruto[:, 1:].reshape(altura, largura, canais)[:, :, :3]


def paleta_mediana(amostra: np.ndarray, tamanho: int) -> np.ndarray:
    """Corte pela mediana: divide a caixa de cores de maior amplitude até ter `tamanho` caixas."""
    caixas = [amostra]
    while len(caixas) < tamanho:
        alvo = max(range(len(caixas)), key=lambda i: len(caixas[i]) * int((caixas[i].max(0) - caixas[i].min(0)).max()))
        caixa = caixas[alvo]
        if len(caixa) < 2:
            break
        eixo = int(np.argmax(caixa.max(0) - caixa.min(0)))
        ordem = caixa[np.argsort(caixa[:, eixo], kind="stable")]
        meio = len(ordem) // 2
        caixas[alvo:alvo + 1] = [ordem[:meio], ordem[meio:]]
    return np.array([c.mean(0) for c in caixas]).round().astype(np.uint8)


def tabela_5bits(paleta: np.ndarray) -> np.ndarray:
    """Para cada cor de 15 bits, o índice da cor mais próxima da paleta."""
    r, g, b = np.meshgrid(np.arange(32), np.arange(32), np.arange(32), indexing="ij")
    centros = (np.stack([r, g, b], -1).reshape(-1, 3) * 8 + 4).astype(np.int32)
    melhor = np.empty(len(centros), dtype=np.uint8)
    for i in range(0, len(centros), 4096):
        d = ((centros[i:i + 4096, None, :] - paleta[None, :, :].astype(np.int32)) ** 2).sum(-1)
        melhor[i:i + 4096] = d.argmin(1)
    return melhor


def indexar(quadro: np.ndarray, lut: np.ndarray) -> np.ndarray:
    q = quadro >> 3
    return lut[(q[:, :, 0].astype(np.int32) << 10) | (q[:, :, 1].astype(np.int32) << 5) | q[:, :, 2]]


def lzw(indices: bytes, minimo: int = 8) -> bytes:
    limpar, fim = 1 << minimo, (1 << minimo) + 1
    saida, acumulo, bits = bytearray(), 0, 0
    largura = minimo + 1
    tabela: dict[tuple[int, int], int] = {}
    proximo = fim + 1

    def emitir(codigo: int) -> None:
        nonlocal acumulo, bits
        acumulo |= codigo << bits
        bits += largura
        while bits >= 8:
            saida.append(acumulo & 0xFF)
            acumulo >>= 8
            bits -= 8

    emitir(limpar)
    prefixo = indices[0]
    for simbolo in indices[1:]:
        chave = (prefixo, simbolo)
        achado = tabela.get(chave)
        if achado is not None:
            prefixo = achado
            continue
        emitir(prefixo)
        if proximo < 4096:
            tabela[chave] = proximo
            proximo += 1
            if proximo > (1 << largura) and largura < 12:
                largura += 1
        else:
            emitir(limpar)
            tabela.clear()
            proximo = fim + 1
            largura = minimo + 1
        prefixo = simbolo
    emitir(prefixo)
    emitir(fim)
    if bits:
        saida.append(acumulo & 0xFF)
    return bytes(saida)


def blocos(dados: bytes) -> bytes:
    return b"".join(bytes([len(dados[i:i + 255])]) + dados[i:i + 255] for i in range(0, len(dados), 255)) + b"\x00"


def gravar_gif(quadros: list[np.ndarray], fps: float, destino: Path) -> None:
    altura, largura = quadros[0].shape[:2]
    passo = max(1, len(quadros) // 24)
    amostra = np.concatenate([q[::4, ::4].reshape(-1, 3) for q in quadros[::passo]])
    paleta = paleta_mediana(amostra, 255)
    lut = tabela_5bits(paleta)
    transparente = 255
    tabela_cores = np.zeros((256, 3), dtype=np.uint8)
    tabela_cores[:255] = paleta[:255]

    saida = bytearray(b"GIF89a" + struct.pack("<HHBBB", largura, altura, 0xF7, 0, 0))
    saida += tabela_cores.tobytes()
    saida += b"\x21\xFF\x0BNETSCAPE2.0\x03\x01\x00\x00\x00"

    anterior = None
    pendente = None  # (x, y, w, h, indices) à espera de somar o atraso
    atraso_acumulado = 0.0

    def descarregar(quadro_pendente, centesimos: int) -> None:
        x, y, w, h, indices = quadro_pendente
        saida.extend(b"\x21\xF9\x04" + bytes([0x05]) + struct.pack("<H", centesimos) + bytes([transparente]) + b"\x00")
        saida.extend(b"\x2C" + struct.pack("<HHHHB", x, y, w, h, 0))
        saida.extend(b"\x08" + blocos(lzw(indices.tobytes())))

    resto = 0.0
    for quadro in quadros:
        atual = indexar(quadro, lut)
        if anterior is None:
            novo = (0, 0, largura, altura, atual)
        else:
            mudou = atual != anterior
            if not mudou.any():
                atraso_acumulado += 100.0 / fps
                continue
            ys, xs = np.where(mudou)
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            recorte = np.where(mudou[y0:y1, x0:x1], atual[y0:y1, x0:x1], transparente).astype(np.uint8)
            novo = (int(x0), int(y0), int(x1 - x0), int(y1 - y0), recorte)
        if pendente is not None:
            total = atraso_acumulado + resto
            cs = max(2, int(round(total)))
            resto = total - cs
            descarregar(pendente, cs)
        pendente = novo
        atraso_acumulado = 100.0 / fps
        anterior = atual
    if pendente is not None:
        descarregar(pendente, max(2, int(round(atraso_acumulado + resto))))
    saida.append(0x3B)
    destino.write_bytes(bytes(saida))


def converter(video: Path, destino: Path, largura: int, fps: float) -> int:
    with tempfile.TemporaryDirectory(prefix="gif_") as tmp:
        arquivos = extrair_quadros(video, Path(tmp), largura, fps)
        quadros = [ler_png(a) for a in arquivos]
        gravar_gif(quadros, fps, destino)
    return destino.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada", type=Path)
    ap.add_argument("saida", type=Path)
    ap.add_argument("--largura", type=int, default=800)
    ap.add_argument("--fps", type=float, default=8)
    ap.add_argument("--limite-mb", type=float, default=8)
    args = ap.parse_args()
    tentativas = [(args.largura, args.fps), (720, 8), (640, 6), (560, 6), (480, 5), (400, 4)]
    vistos = set()
    for largura, fps in tentativas:
        if (largura, fps) in vistos or largura > args.largura:
            continue
        vistos.add((largura, fps))
        tamanho = converter(args.entrada, args.saida, largura, fps)
        print(f"{args.saida.name}: {largura}px, {fps:g} fps, {tamanho / 1e6:.2f} MB", flush=True)
        if tamanho <= args.limite_mb * 1e6:
            return 0
    print(f"aviso: mesmo na menor opção passou de {args.limite_mb} MB", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
