"""Assistente para baixar no Meu Danfe os XMLs que faltam.

Nao mexe no site: so copia a chave da vez, percebe quando o XML chegou na
pasta de downloads e copia a proxima. Quem cola, confirma e baixa e a pessoa.
"""
import ctypes
import os
import re
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path

import customtkinter as ctk

import visual as v

PASTAS = [Path(r"E:\Downloads"), Path.home() / "Downloads"]
SITE = "https://meudanfe.com.br/"
# Navegador separado, so do Meu Danfe: o programa consegue fechar quando os XMLs chegam (o navegador da pessoa fica como esta).
# Chrome primeiro: o Edge segura o .xml como perigoso e espera um clique em Manter (visto em 12/12/2026); o Chrome baixa direto.
PERFIL = Path.home() / ".vigia-cargas" / "meudanfe"  # o do Chrome fica ao lado, em meudanfe-chrome
NAVEGADORES = [(Path(os.environ.get(v, "")) / pasta / "Application" / exe, sufixo)
               for pasta, exe, sufixo in ((Path("Google") / "Chrome", "chrome.exe", "-chrome"), (Path("Microsoft") / "Edge", "msedge.exe", ""))
               for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
SEM_JANELA = 0x08000000
LARGURA, ALTURA = 800, 100  # da janela, antes da escala do Windows: baixa, para sobrar tela para o site
LIVRE = None  # (x, y, largura, altura) em pixels da tela que sobra acima da janela: lugar do site

# Funcoes do Windows em copias proprias (WinDLL): os tipos declarados aqui nao mexem no resto do programa.
_U, _K = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
_AO_ACHAR = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
for _f, _volta, _args in (
        (_U.OpenClipboard, wintypes.BOOL, [wintypes.HWND]), (_U.GetClipboardData, wintypes.HANDLE, [wintypes.UINT]),
        (_U.SetClipboardData, wintypes.HANDLE, [wintypes.UINT, wintypes.HANDLE]),
        (_K.GlobalAlloc, wintypes.HGLOBAL, [wintypes.UINT, ctypes.c_size_t]), (_K.GlobalFree, wintypes.HGLOBAL, [wintypes.HGLOBAL]),
        (_K.GlobalLock, wintypes.LPVOID, [wintypes.HGLOBAL]), (_K.GlobalUnlock, wintypes.BOOL, [wintypes.HGLOBAL]),
        (_K.GlobalSize, ctypes.c_size_t, [wintypes.HGLOBAL]),
        (_U.EnumWindows, wintypes.BOOL, [_AO_ACHAR, wintypes.LPARAM]), (_U.IsWindowVisible, wintypes.BOOL, [wintypes.HWND]),
        (_U.IsIconic, wintypes.BOOL, [wintypes.HWND]), (_U.IsZoomed, wintypes.BOOL, [wintypes.HWND]),
        (_U.ShowWindow, wintypes.BOOL, [wintypes.HWND, ctypes.c_int]), (_U.GetWindowLongW, ctypes.c_long, [wintypes.HWND, ctypes.c_int]),
        (_U.SetWindowPos, wintypes.BOOL, [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]),
        (_U.GetWindowThreadProcessId, wintypes.DWORD, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]),
        (_U.GetForegroundWindow, wintypes.HWND, []), (_U.SetForegroundWindow, wintypes.BOOL, [wintypes.HWND]),
        (_U.PostMessageW, wintypes.BOOL, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
        (_U.GetAncestor, wintypes.HWND, [wintypes.HWND, wintypes.UINT]),
        (_U.GetWindowRect, wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)])):
    _f.restype, _f.argtypes = _volta, _args


def _lido():
    """Texto da area de transferencia, que ja precisa estar aberta."""
    h = _U.GetClipboardData(13)  # 13 = texto Unicode
    p = _K.GlobalLock(h) if h else None
    if not p:
        return None
    try:
        return ctypes.string_at(p, _K.GlobalSize(h)).decode("utf-16-le", "replace").split("\0")[0]
    finally:
        _K.GlobalUnlock(h)


def copiar_texto(texto, dono):
    """Poe o texto no Ctrl+V e le de volta. False = outro programa esta usando a area de transferencia agora.

    Nao usa a copia do Tk: com a area ocupada ela falha calada, sem erro, e a chave se perde (reproduzido em 22/12/2026)."""
    if not _U.OpenClipboard(dono):
        return False
    try:
        _U.EmptyClipboard()
        dados = (texto + "\0").encode("utf-16-le")
        h = _K.GlobalAlloc(2, len(dados))
        p = _K.GlobalLock(h) if h else None
        if not p:
            return False
        ctypes.memmove(p, dados, len(dados))
        _K.GlobalUnlock(h)
        if not _U.SetClipboardData(13, h):
            _K.GlobalFree(h)
            return False
        return _lido() == texto
    finally:
        _U.CloseClipboard()


def area_util():
    """(esquerda, topo, direita, baixo) da tela sem a barra de tarefas, em pixels."""
    r = wintypes.RECT()
    _U.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


def _janelas(pids):
    """Janelas principais desses processos (sem menus nem baloes)."""
    achadas = []

    def ver(h, _):
        pid = wintypes.DWORD()
        _U.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value in pids and _U.IsWindowVisible(h) and _U.GetWindowLongW(h, -16) & 0x00040000:  # tem borda de redimensionar
            achadas.append(h)
        return True
    _U.EnumWindows(_AO_ACHAR(ver), 0)
    return achadas


def arrumar_site(segundos=15):
    """Poe o navegador do Meu Danfe acima da janela. Precisa disso porque ele ignora o tamanho pedido quando ja esta aberto."""
    fim, prontas = time.time() + segundos, set()
    while time.time() < fim and LIVRE:
        for h in _janelas(set(_processos())):
            if h in prontas or not LIVRE:
                continue
            if _U.IsIconic(h) or _U.IsZoomed(h):
                _U.ShowWindow(h, 9)  # restaurar
            _U.SetWindowPos(h, None, *LIVRE, 0x0014)  # sem mudar a ordem das janelas nem o foco
            prontas.add(h)
            frente = wintypes.DWORD()
            _U.GetWindowThreadProcessId(_U.GetForegroundWindow(), ctypes.byref(frente))
            if frente.value == os.getpid():  # o teclado estava na Central: passa para o site
                _U.SetForegroundWindow(h)
            fim = min(fim, time.time() + 4)  # mais um pouco, para a janela nova de um navegador que ja estava aberto
        time.sleep(0.4)


def abrir_site():
    """Abre o Meu Danfe no Chrome proprio (ou no Edge proprio, sem Chrome). Sem nenhum, usa o navegador padrao (e ai nao fecha sozinho)."""
    lugar = []
    if LIVRE:
        escala = (_U.GetDpiForSystem() or 96) / 96  # o navegador conta sem a escala do Windows
        x, y, larg, alt = (int(n / escala) for n in LIVRE)
        lugar = [f"--window-position={x},{y}", f"--window-size={larg},{alt}"]
    for exe, sufixo in NAVEGADORES:
        if not exe.is_file():
            continue
        try:
            subprocess.Popen([str(exe), f"--user-data-dir={PERFIL}{sufixo}", "--no-first-run", "--no-default-browser-check",
                              "--hide-crash-restore-bubble", *lugar, "--new-window", SITE])
            if lugar:
                threading.Thread(target=arrumar_site, daemon=True).start()
            return
        except OSError:
            continue
    webbrowser.open(SITE)


def _processos():
    """Numeros dos processos do navegador do Meu Danfe (Chrome ou Edge), so os desse perfil."""
    filtro = str(PERFIL).replace("'", "''")  # vale tambem para meudanfe-chrome
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | Where-Object { $_.CommandLine -and "
           f"$_.CommandLine.Contains('{filtro}') -and $_.CommandLine -notmatch '--type=' }} | ForEach-Object {{ $_.ProcessId }}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                           timeout=30, creationflags=SEM_JANELA)
        return [int(pid) for pid in r.stdout.split() if pid.isdigit()]
    except (OSError, subprocess.SubprocessError):
        return []


def fechar_site():
    """Fecha o navegador do Meu Danfe (Chrome ou Edge), se estiver aberto. Nao mexe em nenhum outro."""
    pids = _processos()
    janelas = _janelas(set(pids))
    for h in janelas:  # uma por uma, como no X: com duas janelas ("Abrir o site" de novo) o taskkill fechava so uma
        _U.PostMessageW(h, 0x0010, 0, 0)
    for pid in pids if not janelas else []:
        try:  # sem /F: o navegador fecha normalmente, como no X
            subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, timeout=15, creationflags=SEM_JANELA)
        except (OSError, subprocess.SubprocessError):
            pass


class Baixados:
    """Descobre quais chaves ja tem XML completo nas pastas de download."""

    def __init__(self, pastas):
        self.pastas, self.lidos = pastas, {}

    def chaves(self):
        achadas = set()
        for pasta in self.pastas:
            if not pasta.is_dir():
                continue
            for f in pasta.glob("*.xml"):
                try:
                    st = f.stat()
                    # o conferir.ps1 tambem so olha os ultimos 7 dias
                    if time.time() - st.st_mtime > 7 * 86400 or st.st_size > 20_000_000:
                        continue
                    marca = (st.st_mtime, st.st_size)
                    if self.lidos.get(f, (None,))[0] != marca:
                        t = f.read_text(encoding="utf-8", errors="replace")
                        m = re.search(r'<infNFe[^>]*Id="NFe(\d{44})"', t)
                        ok = m and t.rstrip().endswith("</nfeProc>")
                        self.lidos[f] = (marca, m[1] if ok else None)
                    if self.lidos[f][1]:
                        achadas.add(self.lidos[f][1])
                except OSError:
                    continue
        return achadas


class Janela:
    def __init__(self, raiz, faltantes, baixados, copiar=None, ao_terminar=lambda: True, fechar=None, espera=2500):
        self.raiz, self.fila, self.baixados, self.ao_terminar = raiz, list(faltantes), baixados, ao_terminar
        self.fechar_site, self.espera = fechar or fechar_site, espera
        raiz.protocol("WM_DELETE_WINDOW", self.sair)
        self.copiar_fn = copiar or self._copiar
        self.total, self.prontas, self.atual, self.terminou = len(self.fila), 0, None, False
        self.ordem = [n[2] for n in self.fila]  # numero fixo de cada nota: "Nota 2 de 3"
        self.copiada, self.insistindo = None, None  # chave que ja foi para o Ctrl+V; nova tentativa marcada
        raiz.title("Baixar no Meu Danfe")
        raiz.attributes("-topmost", True)
        self.escala = ctk.ScalingTracker.get_window_scaling(raiz)
        esq, _, dir_, _ = area_util()
        self.largura = min(LARGURA, int((dir_ - esq) / self.escala) - 20)
        raiz.geometry(f"{self.largura}x{ALTURA}")
        self.barra = ctk.CTkProgressBar(raiz, height=4, corner_radius=0, progress_color=v.ACAO, fg_color=v.BORDA)
        self.barra.pack(fill="x")
        linha = ctk.CTkFrame(raiz, fg_color="transparent")
        linha.pack(side="right", padx=(8, 16))
        self.botoes = [v.botao(linha, t, c) for t, c in
                       (("Abrir o site", abrir_site), ("Copiar de novo", self.recopiar), ("Pular esta nota", self.pular))]
        for b in self.botoes:
            b.pack(side="left", padx=(8, 0))
        textos = ctk.CTkFrame(raiz, fg_color="transparent")
        textos.pack(side="left", fill="x", expand=True, padx=(16, 0))
        self.titulo = v.texto(textos, "", 16, True)
        self.titulo.pack(fill="x")
        self.nota = v.texto(textos, "", 13)
        self.nota.pack(fill="x")
        self.chave = ctk.CTkLabel(textos, text="", font=("Consolas", 12), text_color=v.SUAVE, anchor="w", height=0)
        self.chave.pack(fill="x")
        self.dica = v.texto(textos, "", 12, cor=v.SUAVE, wraplength=self.largura - 400)
        self.dica.pack(fill="x")
        self.posicionar()
        raiz.bind("<Map>", lambda e: e.widget is raiz and self.posicionar(), add="+")  # restaurada: volta ao mesmo lugar
        self.verificar()

    def posicionar(self):
        """Centralizada, encostada embaixo (pedido do usuario em 22/12/2026: antes cobria o campo e o botao do site). O site fica acima."""
        global LIVRE
        self.raiz.update_idletasks()
        fora, dentro = wintypes.RECT(), wintypes.RECT()
        h = _U.GetAncestor(self.raiz.winfo_id(), 2)
        _U.GetWindowRect(h, ctypes.byref(fora))
        _U.GetClientRect(wintypes.HWND(h), ctypes.byref(dentro))
        larg = round(self.largura * self.escala) + (fora.right - fora.left - dentro.right)  # com a borda e a barra de titulo
        alt = round(ALTURA * self.escala) + (fora.bottom - fora.top - dentro.bottom)
        esq, topo, dir_, baixo = area_util()
        self.raiz.geometry(f"+{esq + (dir_ - esq - larg) // 2}+{baixo - alt}")
        LIVRE = (esq, topo, dir_ - esq, baixo - alt - topo)

    def sair(self):
        """Fechar a janela tambem fecha o navegador do Meu Danfe."""
        global LIVRE
        LIVRE = None
        threading.Thread(target=self.fechar_site, daemon=True).start()
        if self.raiz.winfo_exists():
            self.raiz.destroy()

    def _copiar(self, texto):
        return copiar_texto(texto, self.raiz.winfo_id())

    def acrescentar(self, itens):
        """Outra carga precisa de XML com a janela aberta: entra no fim da fila (pedido do usuario em 12/12/2026)."""
        tem = {i[2] for i in self.fila}
        novos = [i for i in itens if i[2] not in tem and i[2] not in self.baixados.chaves()]
        self.fila += novos
        self.ordem += [i[2] for i in novos if i[2] not in self.ordem]
        self.total += len(novos)
        if novos:
            self.mostrar()

    def recopiar(self):
        if self.atual:
            self.copiada = None
            self.copiar()

    def pular(self):
        if len(self.fila) > 1:
            self.fila.append(self.fila.pop(0))
            self.mostrar()

    def copiar(self):
        """Copia a chave da vez e insiste ate conseguir. Depois de copiada nao copia mais: a pessoa pode ter copiado outra coisa."""
        if self.insistindo:
            self.raiz.after_cancel(self.insistindo)
            self.insistindo = None
        if self.terminou or not self.atual or self.copiada == self.atual[2]:
            return
        k = self.atual[2]
        try:
            foi = self.copiar_fn(k) is not False
        except Exception:
            foi = False
        if foi:
            self.copiada = k
        else:
            self.insistindo = self.raiz.after(300, self.copiar)
        self.situacao()

    def situacao(self):
        k = self.atual[2]
        qual = f"ota {self.ordem.index(k) + 1} de {len(self.ordem)}"
        self.titulo.configure(text=f"N{qual} copiada" if self.copiada == k else f"Copiando a n{qual}...")

    def verificar(self):
        try:
            tem = self.baixados.chaves()
            self.fila = [n for n in self.fila if n[2] not in tem]
            self.prontas = self.total - len(self.fila)
            self.barra.set(self.prontas / self.total if self.total else 1)
            self.mostrar()
        except Exception:  # um erro de leitura ou de tela nao pode parar a verificacao: tenta de novo em 1 segundo
            pass
        finally:
            if not self.terminou and self.raiz.winfo_exists():
                self.raiz.after(1000, self.verificar)

    def mostrar(self):
        if not self.fila:
            self.fim()
            return
        if self.fila[0] != self.atual:
            self.atual, self.copiada = self.fila[0], None
            carga, placa, k = self.atual
            self.nota.configure(text=f"Carga {carga}  |  {placa}  |  Nota {int(k[25:34])}")
            self.chave.configure(text=k)
            self.dica.configure(text="No site: Ctrl+V, BUSCAR e baixar o XML.")
        if self.copiada != self.atual[2]:
            self.copiar()
        else:
            self.situacao()  # o total muda quando outra carga entra

    def fim(self):
        if self.terminou:
            return
        self.terminou, self.atual = True, None
        for b in self.botoes:
            b.configure(state="disabled")
        self.nota.configure(text="")
        self.chave.configure(text="")
        if not self.total:
            self.titulo.configure(text="Não falta nenhum XML")
            self.dica.configure(text="Todas as cargas cadastradas estão completas.")
            self.raiz.after(self.espera, self.sair)
            return
        threading.Thread(target=self.fechar_site, daemon=True).start()
        self.titulo.configure(text=f"{self.total} de {self.total} baixadas")
        self.dica.configure(text="Colocando os XMLs nas cargas...")
        self.resultado = None
        threading.Thread(target=self._terminar, daemon=True).start()
        self.raiz.after(300, self.esperar_fim)

    def _terminar(self):
        try:
            self.resultado = bool(self.ao_terminar())
        except Exception:
            self.resultado = False

    def esperar_fim(self):
        if self.resultado is None:
            self.raiz.after(300, self.esperar_fim)
        elif self.resultado:
            self.dica.configure(text="XMLs vinculados às cargas.")
            self.raiz.after(self.espera, self.sair)
        else:
            self.dica.configure(text="XMLs baixados, mas as cargas não foram atualizadas. Clique em Atualizar na Central.")
