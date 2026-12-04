"""Grava o vídeo de demonstração (e os prints) do app em http://127.0.0.1:8000 com Playwright, headless.

Uso:
    python docs/video/gravar_demo.py --saida PASTA            # demo.webm + demo.gif em PASTA
    python docs/video/gravar_demo.py --ensaio --saida PASTA   # versão curta, só para testar o roteiro
    python docs/video/gravar_demo.py --prints docs/img        # PNGs das cenas (e o de celular); com --saida, junto do vídeo

O roteiro está em roteiro.md. Cada cena é isolada: se um botão não existir (a interface mudou), a cena
é registrada como pulada e a gravação continua, para o ensaio mostrar o que precisa de ajuste.
Só lê o app: não escreve em dados/ nem em frontend/.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import Error as ErroPlaywright
from playwright.sync_api import Page, sync_playwright

LARGURA, ALTURA = 1440, 900
AQUI = Path(__file__).resolve().parent

# Nada disto pode aparecer na tela gravada: nome, e-mail, caminho de disco ou usuário do computador.
PADRAO_PESSOAL = re.compile(r"Jo[ãa]o Gabriel|gmail|hotmail|outlook|@[a-z0-9-]+\.|C:\\Users|OneDrive|/Users/[a-z]", re.I)

# Ponto vermelho que segue o mouse: o vídeo do Playwright não desenha o cursor.
CURSOR_JS = """
(() => {
  const ponto = document.createElement('div');
  ponto.style.cssText = 'position:fixed;z-index:2147483647;width:16px;height:16px;margin:-8px 0 0 -8px;' +
    'border-radius:50%;background:rgba(255,64,64,.55);border:2px solid #fff;pointer-events:none;left:-50px;top:-50px;';
  const instalar = () => document.documentElement.appendChild(ponto);
  if (document.documentElement) instalar(); else document.addEventListener('DOMContentLoaded', instalar);
  addEventListener('mousemove', e => { ponto.style.left = e.clientX + 'px'; ponto.style.top = e.clientY + 'px'; }, true);
})();
"""


class Gravacao:
    def __init__(self, pagina: Page, ensaio: bool, pasta_prints: Path | None) -> None:
        self.p = pagina
        self.k = 0.25 if ensaio else 0.7  # fator das pausas (0,7 deixa o vídeo em ~40 s)
        self.pulos: list[str] = []
        self.pasta_prints = pasta_prints

    def pausa(self, segundos: float) -> None:
        self.p.wait_for_timeout(int(segundos * self.k * 1000))

    def cena(self, nome: str, funcao) -> None:
        inicio = time.monotonic()
        try:
            funcao()
            print(f"  cena '{nome}' ok em {time.monotonic() - inicio:.1f}s", flush=True)
        except ErroPlaywright as erro:
            resumo = str(erro).strip().splitlines()[0][:140]
            self.pulos.append(f"{nome}: {resumo}")
            print(f"  cena '{nome}' PULADA: {resumo}", flush=True)

    def clicar(self, localizador, espera: float = 1.0) -> None:
        localizador.first.scroll_into_view_if_needed(timeout=4000)
        caixa = localizador.first.bounding_box(timeout=4000)
        if caixa:
            self.p.mouse.move(caixa["x"] + caixa["width"] / 2, caixa["y"] + caixa["height"] / 2, steps=18)
        localizador.first.click(timeout=4000)
        self.pausa(espera)

    def botao(self, nome: str):
        # Nome exato ou seguido de contagem, como "Avisos (30)".
        return self.p.get_by_role("button", name=re.compile(rf"^{re.escape(nome)}(\s*\(\d+\))?$", re.I))

    def rolar(self, total: int, passos: int = 12, atraso: float = 0.18) -> None:
        for _ in range(passos):
            self.p.mouse.wheel(0, total / passos)
            self.pausa(atraso)

    def conferir_privacidade(self, onde: str) -> None:
        """Falha se o texto da página trouxer nome, e-mail ou caminho pessoal (a gravação não pode sair com isso)."""
        texto = self.p.evaluate("document.title + '\\n' + document.body.innerText + '\\n' + document.body.innerHTML")
        achado = PADRAO_PESSOAL.search(texto)
        if achado:
            raise SystemExit(f"dado pessoal na tela ({onde}): {achado.group(0)!r}; gravação abortada")

    def print(self, nome: str, elemento=None) -> None:
        self.conferir_privacidade(nome)
        if self.pasta_prints is None:
            return
        self.pasta_prints.mkdir(parents=True, exist_ok=True)
        self.p.add_style_tag(content=".__cursor{display:none!important}")
        self.p.evaluate("document.querySelectorAll('html > div').forEach(d => { if (d.style.zIndex == 2147483647) d.classList.add('__cursor'); })")
        destino = str(self.pasta_prints / f"{nome}.png")
        if elemento is not None:
            # Cabeçalho fixo cobriria o topo do recorte do elemento: some só durante a captura.
            self.p.evaluate("document.querySelectorAll('*').forEach(e => { const p = getComputedStyle(e).position; "
                            "if (p === 'fixed' || p === 'sticky') { e.dataset.v = e.style.visibility; e.style.visibility = 'hidden'; } })")
            elemento.screenshot(path=destino)
            self.p.evaluate("document.querySelectorAll('[data-v]').forEach(e => { e.style.visibility = e.dataset.v; delete e.dataset.v; })")
        else:
            self.p.screenshot(path=destino)
        self.p.evaluate("document.querySelectorAll('.__cursor').forEach(d => d.classList.remove('__cursor'))")
        print(f"  print {nome}.png", flush=True)

    # --- cenas --------------------------------------------------------------

    def visao_geral(self) -> None:
        self.p.goto(self.url, wait_until="domcontentloaded")
        self.p.locator("path.map-region").first.wait_for(timeout=30000)
        self.pausa(2.5)
        self.print("visao-geral")
        self.rolar(900)
        self.pausa(1.0)
        self.p.mouse.wheel(0, -2000)
        self.pausa(1.0)

    def previsao(self) -> None:
        self.clicar(self.botao("Previsão"), 1.2)
        dias = self.p.locator(".forecast-day-chip")
        dias.first.wait_for(timeout=8000)
        total = min(dias.count(), 5)
        self.print("mapa-previsao")
        for i in range(total):
            self.clicar(dias.nth(i), 1.6)

    def estado(self) -> None:
        self.clicar(self.p.locator('path.map-region[data-uf="MG"]'), 2.0)
        self.p.get_by_label("Previsão de hoje").first.wait_for(timeout=45000)
        self.pausa(1.5)
        self.p.get_by_label("Previsão de hoje").first.scroll_into_view_if_needed()
        self.pausa(2.0)
        self.print("estado", self.p.locator("section.forecast-block").first)
        self.rolar(500, 8)
        # abre o primeiro dia da semana para mostrar as horas
        self.clicar(self.p.locator("button[aria-label*='mínima']"), 2.5)

    def tempo(self) -> None:
        self.voltar_ao_brasil()
        self.p.mouse.wheel(0, -6000)
        self.pausa(0.8)
        self.clicar(self.botao("Tempo"), 1.0)
        self.clicar(self.botao("Satélite"), 2.0)
        self.clicar(self.p.get_by_role("button", name=re.compile("Tocar animação", re.I)), 6.0)
        self.clicar(self.p.get_by_role("button", name=re.compile("Pausar animação", re.I)), 0.5)
        self.clicar(self.botao("Avisos"), 4.0)

    def tema(self) -> None:
        """Claro -> escuro. O botão alterna Automático, Claro e Escuro; vai clicando até o escuro."""
        botao = self.p.locator("button[aria-label*='tema' i]:visible").first
        for _ in range(3):
            if botao.get_attribute("data-tema-pref") == "escuro":
                break
            self.clicar(botao, 1.2)
        self.clicar(self.botao("Satélite"), 2.5)
        self.p.locator("section.map-panel").first.scroll_into_view_if_needed()
        self.pausa(1.5)
        self.print("camadas-escuro")

    def voltar_ao_brasil(self) -> None:
        # "Brasil" do breadcrumb só rola até o mapa (o estado continua selecionado); por isso não se espera sumir.
        self.clicar(self.p.get_by_role("navigation", name="Localização").get_by_role("button", name="Brasil"), 1.5)


def print_celular(url: str, pasta: Path) -> None:
    """Print de 390 px de largura, em contexto à parte (não entra no vídeo)."""
    with sync_playwright() as pw:
        navegador = pw.chromium.launch(headless=True)
        contexto = navegador.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True,
                                         has_touch=True, locale="pt-BR", color_scheme="light")
        pagina = contexto.new_page()
        pagina.goto(url, wait_until="domcontentloaded")
        pagina.locator("path.map-region").first.wait_for(timeout=30000)
        pagina.wait_for_timeout(2500)
        pasta.mkdir(parents=True, exist_ok=True)
        achado = PADRAO_PESSOAL.search(pagina.evaluate("document.body.innerText + document.body.innerHTML"))
        if achado:
            raise SystemExit(f"dado pessoal na tela (celular): {achado.group(0)!r}")
        pagina.screenshot(path=str(pasta / "celular.png"))
        print("  print celular.png", flush=True)
        contexto.close()
        navegador.close()


def converter(webm: Path, pasta: Path) -> None:
    sys.path.insert(0, str(AQUI))
    from webm_para_gif import converter as para_gif

    for largura, fps in ((800, 8), (720, 8), (640, 6), (560, 6), (480, 5)):
        tamanho = para_gif(webm, pasta / "demo.gif", largura, fps)
        print(f"  demo.gif: {largura}px, {fps} fps, {tamanho / 1e6:.2f} MB", flush=True)
        if tamanho <= 8e6:
            break
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(webm),
                        "-c:v", "libx264", "-crf", "28", "-pix_fmt", "yuv420p", str(pasta / "demo.mp4")], check=False)
    else:
        print("  sem ffmpeg completo no PATH: demo.mp4 não gerado (só WebM e GIF)", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--saida", type=Path, help="pasta (temporária) para demo.webm e demo.gif")
    ap.add_argument("--ensaio", action="store_true", help="pausas curtas; só testa o roteiro")
    ap.add_argument("--prints", type=Path, help="grava PNGs das cenas nesta pasta")
    args = ap.parse_args()
    if not args.saida and not args.prints:
        ap.error("informe --saida e/ou --prints")
    saida = args.saida or Path(tempfile.mkdtemp(prefix="demo_"))
    saida.mkdir(parents=True, exist_ok=True)
    bruto = Path(tempfile.mkdtemp(prefix="demo_bruto_"))

    with sync_playwright() as pw:
        navegador = pw.chromium.launch(headless=True)
        contexto = navegador.new_context(
            viewport={"width": LARGURA, "height": ALTURA}, locale="pt-BR", timezone_id="America/Sao_Paulo",
            record_video_dir=str(bruto) if args.saida else None,
            record_video_size={"width": LARGURA, "height": ALTURA}, color_scheme="light")
        contexto.add_init_script(CURSOR_JS)
        pagina = contexto.new_page()
        g = Gravacao(pagina, args.ensaio, args.prints)
        g.url = args.url
        inicio = time.monotonic()
        for nome, funcao in (("visão geral", g.visao_geral), ("previsão no mapa", g.previsao),
                             ("estado", g.estado), ("tempo", g.tempo), ("tema", g.tema)):
            g.cena(nome, funcao)
        duracao = time.monotonic() - inicio
        video = pagina.video
        contexto.close()
        if args.saida and video is not None:
            destino = saida / "demo.webm"
            video.save_as(str(destino))
            print(f"demo.webm: {destino.stat().st_size / 1e6:.2f} MB, {duracao:.0f}s de cenas", flush=True)
        navegador.close()
    if args.prints:
        print_celular(args.url, args.prints)
    if args.saida and (saida / "demo.webm").is_file():
        converter(saida / "demo.webm", saida)
    shutil.rmtree(bruto, ignore_errors=True)
    if g.pulos:
        print("Cenas puladas:\n  " + "\n  ".join(g.pulos))
    return 0


if __name__ == "__main__":
    sys.exit(main())
