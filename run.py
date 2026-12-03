"""Lançador: coletor Python + servidor Rust em Docker, com terminal interativo.

Uso: python run.py [porta]      (padrão: 8000)

Comandos no terminal:
    sair | exit | q   -> encerra tudo e sai
    status            -> consulta o servidor (provedores, horário dos dados, alertas)
    abrir             -> abre o navegador
    ajuda             -> lista os comandos
    Ctrl+C            -> também encerra
"""
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    _stream.reconfigure(encoding="utf-8")  # acentos corretos no terminal do Windows

RAIZ = Path(__file__).resolve().parent
SERVIDOR = RAIZ / "servidor"
COLETOR = RAIZ / "coletor" / "coletor.py"
DADOS = RAIZ / "dados"
PEDIDOS = DADOS / "pedidos"
FRONTEND = RAIZ / "frontend" / "dist"

IMAGEM = "controle-climatico-servidor"
CONTAINER = "controle-climatico-servidor"
ROTULO = "controle-climatico.codigo"  # guarda o hash do código usado na imagem

WINDOWS = os.name == "nt"
# Grupo próprio: o Ctrl+C chega só aqui, e é este script que encerra os filhos.
GRUPO_PROPRIO = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0

AJUDA = """Comandos:
  sair | exit | q   encerra o aplicativo
  status            estado do servidor
  abrir             abre o navegador
  ajuda             esta mensagem
  (Ctrl+C também encerra)"""

# Sem proxy: o servidor é sempre local.
_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Falha(Exception):
    """Erro com mensagem pronta para o usuário."""


def criar_job():
    """Job do Windows: os processos filhos morrem junto com este, aconteça o que for."""
    if not WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes

    class Basico(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Estendido(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basico),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    info = Estendido()
    info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if not job or not kernel32.SetInformationJobObject(
            job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        return None
    return lambda proc: kernel32.AssignProcessToJobObject(job, int(proc._handle))


def docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, creationflags=GRUPO_PROPRIO,
    )


def verificar_docker() -> None:
    try:
        ok = docker("version", "--format", "{{.Server.Version}}", timeout=20).returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        ok = False
    if not ok:
        raise Falha("O Docker não está respondendo. Abra o Docker Desktop e tente de novo.")


def porta_ocupada(porta: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", porta), timeout=0.5):
            return True
    except OSError:
        pass
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", porta))
        except OSError:
            return True
    return False


def mensagem_porta(porta: int) -> str:
    return (f"Porta {porta} já está em uso. Feche a outra instância ou rode: "
            "python run.py <outra porta>")


def liberar_nome_do_container() -> None:
    estado = docker("container", "inspect", "--format", "{{.State.Running}}", CONTAINER)
    if estado.returncode != 0:
        return  # não existe
    if estado.stdout.strip() == "true":
        raise Falha(
            "O aplicativo já está rodando (container ativo). Encerre a outra instância "
            f"com 'sair' ou rode: docker stop {CONTAINER}")
    docker("rm", CONTAINER)  # sobra parada de uma execução anterior


def hash_do_codigo() -> str:
    arquivos = [SERVIDOR / n for n in ("Dockerfile", ".dockerignore", "Cargo.toml", "Cargo.lock")]
    arquivos += sorted((SERVIDOR / "src").rglob("*.rs"))
    resumo = hashlib.sha256()
    for arquivo in arquivos:
        resumo.update(arquivo.relative_to(SERVIDOR).as_posix().encode())
        resumo.update(b"\0")
        resumo.update(arquivo.read_bytes())
    return resumo.hexdigest()


def construir_imagem() -> None:
    codigo = hash_do_codigo()
    atual = docker("image", "inspect", "--format",
                   f'{{{{index .Config.Labels "{ROTULO}"}}}}', IMAGEM)
    if atual.returncode == 0 and atual.stdout.strip() == codigo:
        return
    print("Construindo a imagem do servidor (a primeira vez demora alguns minutos)...", flush=True)
    resultado = subprocess.run(
        ["docker", "build", "-t", IMAGEM, "--label", f"{ROTULO}={codigo}", str(SERVIDOR)])
    if resultado.returncode != 0:
        raise Falha("A construção da imagem falhou (veja as mensagens acima).")


def comando_servidor(porta: int) -> list[str]:
    DADOS.mkdir(exist_ok=True)  # sem isso o Docker criaria a pasta por conta própria
    PEDIDOS.mkdir(exist_ok=True)
    (PEDIDOS / "previsao").mkdir(exist_ok=True)  # pedidos de previsão (v3.5)
    # Tudo somente leitura, menos pedidos/: é o único lugar onde o servidor grava.
    volumes = ["-v", f"{DADOS}:/app/dados:ro", "-v", f"{PEDIDOS}:/app/dados/pedidos"]
    if FRONTEND.is_dir():
        volumes += ["-v", f"{FRONTEND}:/app/frontend:ro"]
    else:
        print("Aviso: frontend/dist não existe (rode 'npm run build' em frontend/). "
              "Só a API vai responder.")
    return ["docker", "run", "--rm", "-i", "--name", CONTAINER,
            "-p", f"127.0.0.1:{porta}:8000", *volumes, IMAGEM, "--parar-com-stdin"]


def consultar(url: str, rota: str):
    with _HTTP.open(url + rota, timeout=3) as resposta:
        return json.load(resposta)


def fontes_com_falha(url: str) -> str:
    try:
        falhas = [str(f.get("id")) for f in consultar(url, "/api/fontes") if f.get("ok") is not True]
    except (OSError, ValueError, AttributeError, TypeError):
        return ""
    return f" (com falha: {', '.join(falhas)})" if falhas else ""


def status(url: str, inicio: float, coletor) -> str:
    try:
        saude = consultar(url, "/api/saude")
    except (OSError, ValueError):
        return f"Servidor não responde em {url}."
    linhas = [f"No ar em {url} há {int(time.time() - inicio)}s"]
    if saude.get("carregado"):
        try:
            alertas = len(consultar(url, "/api/alertas"))
        except (OSError, ValueError):
            alertas = "?"
        linhas.append(f"  dados de: {saude.get('gerado_em')} | alertas ativos: {alertas}")
        linhas.append(f"  fontes ok: {saude.get('fontes_ok', '?')} de "
                      f"{saude.get('fontes_total', '?')}{fontes_com_falha(url)}")
    else:
        linhas.append("  dados ainda não coletados")
    if coletor is None:
        linhas.append("  coletor: não encontrado")
    elif coletor.poll() is None:
        linhas.append("  coletor: rodando")
    else:
        linhas.append(f"  coletor: parado (código {coletor.returncode})")
    return "\n".join(linhas)


class Aplicativo:
    def __init__(self, porta: int):
        self.porta = porta
        self.url = f"http://127.0.0.1:{porta}"
        self.servidor = None
        self.coletor = None
        self.encerrando = False
        self._adotar = criar_job()

    def _iniciar(self, comando: list[str], **opcoes) -> subprocess.Popen:
        processo = subprocess.Popen(comando, creationflags=GRUPO_PROPRIO, **opcoes)
        if self._adotar:
            self._adotar(processo)
        return processo

    def subir_servidor(self) -> None:
        # O stdin fica aberto enquanto este script viver; ver --parar-com-stdin.
        self.servidor = self._iniciar(comando_servidor(self.porta), stdin=subprocess.PIPE)
        limite = time.time() + 60
        while time.time() < limite:
            if self.servidor.poll() is not None:
                if porta_ocupada(self.porta):
                    raise Falha(mensagem_porta(self.porta))
                raise Falha("O container do servidor não subiu (veja as mensagens acima).")
            try:
                consultar(self.url, "/api/saude")
                return
            except (OSError, ValueError):
                time.sleep(0.3)
        raise Falha("O servidor não respondeu em 60 s.")

    def subir_coletor(self) -> None:
        if not COLETOR.is_file():
            print("Aviso: coletor/coletor.py não encontrado; os dados não serão atualizados.")
            return
        ambiente = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        # stdout calado para não atrapalhar a digitação; erros continuam aparecendo.
        self.coletor = self._iniciar(
            [sys.executable, str(COLETOR)], cwd=RAIZ, env=ambiente,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)

    def vigiar(self) -> None:
        """Avisa se o servidor ou o coletor pararem sozinhos (mesmo com código 0).

        Sem servidor o coletor também é encerrado: um `docker stop` por fora o deixava
        gastando a cota da Open-Meteo, e ainda cabia abrir uma segunda instância.
        """
        def olhar():
            pendentes = {"servidor": self.servidor, "coletor": self.coletor}
            while pendentes and not self.encerrando:
                for nome, processo in list(pendentes.items()):
                    if nome not in pendentes or (processo is not None and processo.poll() is None):
                        continue
                    del pendentes[nome]
                    if processo is None or self.encerrando:
                        continue
                    print(f"\nAviso: o {nome} parou (código {processo.returncode}).")
                    if nome == "servidor" and pendentes.pop("coletor", None) is not None:
                        self.coletor.terminate()  # a escrita do coletor é atômica
                        print("O coletor foi encerrado junto. Digite 'sair' e rode de novo.")
                time.sleep(1)

        threading.Thread(target=olhar, daemon=True).start()

    def encerrar(self) -> None:
        self.encerrando = True
        if self.servidor is not None:
            # Se o processo já saiu, o container não é (ou não é mais) nosso.
            if self.servidor.poll() is None:
                try:
                    docker("stop", "-t", "5", CONTAINER, timeout=30)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            try:
                self.servidor.stdin.close()  # reforço: o servidor sai ao perder o stdin
            except OSError:
                pass
        for processo, espera in ((self.coletor, 0), (self.servidor, 15)):
            if processo is None:
                continue
            try:
                if espera:
                    processo.wait(espera)
                else:
                    processo.terminate()  # a escrita do coletor é atômica
                    processo.wait(5)
            except subprocess.TimeoutExpired:
                processo.kill()

    def terminal(self) -> None:
        inicio = time.time()
        print(f"Controle Climático Brasil rodando em {self.url}")
        print("Digite 'ajuda' para ver os comandos, 'sair' para encerrar.")
        while True:
            try:
                cmd = input("> ").strip().lower()
            except EOFError:  # stdin fechado (ex.: rodando sem terminal)
                # sleep em laço: Popen.wait não é interrompido por Ctrl+C no Windows.
                while self.servidor.poll() is None:
                    time.sleep(0.5)
                return
            if cmd in ("sair", "exit", "q", "quit"):
                return
            elif cmd == "status":
                print(status(self.url, inicio, self.coletor))
            elif cmd == "abrir":
                webbrowser.open(self.url)
            elif cmd in ("ajuda", "help", "?"):
                print(AJUDA)
            elif cmd:
                print(f"Comando desconhecido: {cmd!r}. Digite 'ajuda'.")


def ler_porta(argumentos: list[str]) -> int:
    if not argumentos:
        return 8000
    try:
        porta = int(argumentos[0])
    except ValueError:
        porta = 0
    if not 0 < porta < 65536:
        raise Falha(f"Porta inválida: {argumentos[0]!r}. Uso: python run.py [porta]")
    return porta


def _interromper(*_):
    raise KeyboardInterrupt


def main() -> int:
    if WINDOWS:
        signal.signal(signal.SIGBREAK, _interromper)  # Ctrl+Break
    app = None
    try:
        porta = ler_porta(sys.argv[1:])
        verificar_docker()
        liberar_nome_do_container()
        if porta_ocupada(porta):
            raise Falha(mensagem_porta(porta))
        construir_imagem()
        app = Aplicativo(porta)
        app.subir_servidor()
        app.subir_coletor()
        app.vigiar()
        app.terminal()
        return 0
    except Falha as falha:
        print(falha)
        return 1
    except subprocess.TimeoutExpired:
        print("O Docker não respondeu a tempo. Confira o Docker Desktop e tente de novo.")
        return 1
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        if app is not None:
            signal.signal(signal.SIGINT, signal.SIG_IGN)  # um 2º Ctrl+C não corta a limpeza
            print("Encerrando...", flush=True)
            app.encerrar()
            print("Até logo.")


if __name__ == "__main__":
    sys.exit(main())
