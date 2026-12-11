"""Deixa os PDFs do CT-e e do MDF-e copiados, poe o WhatsApp Web na frente e percebe quando eles foram colados la.

Quem escolhe o grupo, cola (Ctrl+V) e envia e a pessoa: robo no WhatsApp vai contra as regras deles e pode bloquear o numero.
Nada aqui le ou mexe no WhatsApp. Os arquivos sao "prometidos" ao Windows, que so os pede na hora da colagem: ai basta olhar
qual janela esta na frente. Da para saber que colou, mas nao se a pessoa apertou Enviar.
"""
import ctypes
import queue
import re
import threading
import time
import webbrowser
from ctypes import wintypes as w

SITE = "https://web.whatsapp.com/"
CF_HDROP, WM_APP, WM_TIMER, WM_RENDERFORMAT = 15, 0x8000, 0x0113, 0x0305
# copias so deste arquivo: mudar os tipos em ctypes.windll afetaria os outros programas
u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
ACHAR = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


class CLASSE(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("proc", PROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("inst", w.HINSTANCE), ("icone", w.HANDLE),
                ("cursor", w.HANDLE), ("fundo", w.HANDLE), ("menu", w.LPCWSTR), ("nome", w.LPCWSTR)]


for f, args, volta in (
        (u.OpenClipboard, [w.HWND], w.BOOL), (u.SetClipboardData, [w.UINT, w.HANDLE], w.HANDLE), (u.GetClipboardOwner, [], w.HWND),
        (k.GlobalAlloc, [w.UINT, ctypes.c_size_t], w.HGLOBAL), (k.GlobalLock, [w.HGLOBAL], w.LPVOID), (k.GlobalUnlock, [w.HGLOBAL], w.BOOL),
        (k.GetModuleHandleW, [w.LPCWSTR], w.HMODULE), (u.RegisterClassW, [ctypes.POINTER(CLASSE)], w.ATOM),
        (u.CreateWindowExW, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID], w.HWND),
        (u.DefWindowProcW, [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t), (u.PostMessageW, [w.HWND, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
        (u.GetMessageW, [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT], ctypes.c_int), (u.DispatchMessageW, [ctypes.POINTER(w.MSG)], ctypes.c_ssize_t),
        (u.SetTimer, [w.HWND, ctypes.c_size_t, w.UINT, w.LPVOID], ctypes.c_size_t), (u.KillTimer, [w.HWND, ctypes.c_size_t], w.BOOL),
        (u.GetForegroundWindow, [], w.HWND), (u.GetOpenClipboardWindow, [], w.HWND), (u.GetShellWindow, [], w.HWND), (u.GetWindowThreadProcessId, [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD), (u.SetForegroundWindow, [w.HWND], w.BOOL), (u.IsWindowVisible, [w.HWND], w.BOOL), (u.IsIconic, [w.HWND], w.BOOL),
        (u.ShowWindow, [w.HWND, ctypes.c_int], w.BOOL), (u.GetWindowTextW, [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int), (u.EnumWindows, [ACHAR, w.LPARAM], w.BOOL)):
    f.argtypes, f.restype = args, volta


def pdfs(base, carga, e):
    """[CT-e, MDF-e] desta carga, ou [] se algum nao estiver na pasta."""
    if not e.get("cte") or not e.get("mdfe"):
        return []
    placa, pasta = carga["Placa"], base / carga["Empresa"] / carga["Placa"]
    dois = []
    for antiga, nome in (("CT-e", f"CTE {int(e['cte'])} {placa}.pdf"), ("MDF-e", f"MDFE {e['mdfe']} {placa}.pdf")):
        dois += [p for p in (pasta / nome, pasta / antiga / nome) if p.is_file()][:1]
    return dois if len(dois) == 2 else []


def e_whatsapp(h):
    t = ctypes.create_unicode_buffer(300)
    u.GetWindowTextW(h, t, 300)
    return bool(re.match(r"(\(\d+\) )?WhatsApp\b", t.value))


def programa(h):
    """Numero do programa dono da janela, ou 0."""
    p = w.DWORD()
    if h:
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
    return p.value


def so_olhando():
    """O Explorador do Windows olha tudo o que e copiado, na hora: so e colagem se ele estiver na frente (visto em 10/12/2026)."""
    explorador = programa(u.GetShellWindow())
    return bool(explorador) and programa(u.GetOpenClipboardWindow()) == explorador != programa(u.GetForegroundWindow())


class Copiador:
    """Janela invisivel, com a propria fila de mensagens, dona dos arquivos copiados."""

    def __init__(self):
        self.pedidos, self.pronto, self.h = queue.Queue(), threading.Event(), None
        self.dados, self.colou, self.vezes, self.quando = b"", None, 0, 0
        threading.Thread(target=self.rodar, daemon=True).start()
        self.pronto.wait(5)

    def rodar(self):
        self.proc = PROC(self.mensagem)  # guardado: o Windows usa enquanto a janela existir
        c = CLASSE(proc=self.proc, inst=k.GetModuleHandleW(None), nome="CentralDeCargasCopiar")
        u.RegisterClassW(ctypes.byref(c))
        self.h = u.CreateWindowExW(0, c.nome, None, 0, 0, 0, 0, 0, w.HWND(-3), None, c.inst, None)
        self.pronto.set()
        m = w.MSG()
        while self.h and u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
            u.DispatchMessageW(ctypes.byref(m))

    def mensagem(self, h, msg, wp, lp):
        if msg == WM_APP:
            self.dados, self.colou, resposta = self.pedidos.get()
            self.vezes, self.quando = 0, time.monotonic()
            resposta.put(self.prometer())
        elif msg == WM_RENDERFORMAT and wp == CF_HDROP:
            if so_olhando():
                return 0  # nao entrega: os arquivos continuam prometidos para quem for colar
            m = k.GlobalAlloc(0x42, len(self.dados))
            ctypes.memmove(k.GlobalLock(m), self.dados, len(self.dados))
            k.GlobalUnlock(m)
            u.SetClipboardData(CF_HDROP, m)
            # ninguem cola em menos de 1 segundo: e outro programa olhando
            if self.colou and time.monotonic() - self.quando > 1 and e_whatsapp(u.GetForegroundWindow()):
                self.colou()
                self.colou = None
            elif self.colou and self.vezes < 20:  # colou em outro lugar, ou outro programa olhou: promete de novo
                self.vezes += 1
                u.SetTimer(h, 1, 800, None)
        elif msg == WM_TIMER:
            u.KillTimer(h, 1)
            if self.colou and u.GetClipboardOwner() == h and not self.prometer():  # nao apaga o que a pessoa copiou depois
                u.SetTimer(h, 1, 800, None)
        else:
            return u.DefWindowProcW(h, msg, wp, lp)
        return 0

    def prometer(self):
        for _ in range(20):  # outro programa pode estar usando a area de transferencia neste instante
            if u.OpenClipboard(self.h):
                u.EmptyClipboard()
                u.SetClipboardData(CF_HDROP, None)
                u.CloseClipboard()
                return True
            k.Sleep(50)
        return False


copiador = None


def copiar(arquivos, colou=None):
    """Como selecionar os arquivos no Explorador e apertar Ctrl+C. colou() e chamado, em outra linha de execucao, quando forem colados no WhatsApp."""
    global copiador
    copiador = copiador or Copiador()
    # cabecalho DROPFILES: onde comecam os nomes (20), ponto x e y, fora da janela, letras de 16 bits
    nomes = "".join(f"{a.resolve()}\0" for a in arquivos) + "\0"
    resposta = queue.Queue()
    copiador.pedidos.put((b"".join(n.to_bytes(4, "little") for n in (20, 0, 0, 0, 1)) + nomes.encode("utf-16-le"), colou, resposta))
    u.PostMessageW(copiador.h, WM_APP, 0, 0)
    try:
        certo = resposta.get(timeout=5)
    except queue.Empty:
        certo = False
    if not certo:
        raise OSError("outro programa está usando o copiar e colar do Windows")


def janela_aberta():
    """A janela do navegador (ou do aplicativo) que esta com o WhatsApp na frente, ou None."""
    achadas = []
    u.EnumWindows(ACHAR(lambda h, _: (u.IsWindowVisible(h) and e_whatsapp(h) and achadas.append(h), True)[1]), 0)
    return achadas[0] if achadas else None


def abrir():
    h = janela_aberta()
    if not h:
        webbrowser.open(SITE)
        return
    if u.IsIconic(h):
        u.ShowWindow(h, 9)  # estava minimizada
    u.SetForegroundWindow(h)
