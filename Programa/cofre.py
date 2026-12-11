"""Cofre das contas: e-mail e senha ficam no Gerenciador de Credenciais do Windows, criptografados no usuario da pessoa.

Quem digita a senha e a pessoa, na janela Contas da Central. Ela nunca vai para arquivo, log ou tela.
"""
import ctypes
from ctypes import wintypes
from tkinter import messagebox

PREFIXO = "Central de Cargas/"
SITES = {"Fast Delivery": "app.fastdeliverytech.com", "GW": "webtrans.saas2.gwsistemas.com.br"}


class _Credencial(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


_api = ctypes.WinDLL("advapi32", use_last_error=True)
_api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_Credencial))]
_api.CredWriteW.argtypes = [ctypes.POINTER(_Credencial), wintypes.DWORD]
_api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
_api.CredFree.argtypes = [ctypes.c_void_p]


def nome(site, empresa):
    return f"{site} - {empresa}"


def ler(conta):
    """(usuario, senha, versao) ou None. A versao muda quando a pessoa grava de novo."""
    p = ctypes.POINTER(_Credencial)()
    if not _api.CredReadW(PREFIXO + conta, 1, 0, ctypes.byref(p)):
        return None
    try:
        c = p.contents
        senha = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le") if c.CredentialBlobSize else ""
        return c.UserName or "", senha, (c.LastWritten.dwHighDateTime, c.LastWritten.dwLowDateTime)
    finally:
        _api.CredFree(p)


def gravar(conta, usuario, senha):
    blob = senha.encode("utf-16-le")
    dados = ctypes.create_string_buffer(blob, len(blob))
    c = _Credencial(Type=1, TargetName=PREFIXO + conta, CredentialBlobSize=len(blob), CredentialBlob=ctypes.cast(dados, ctypes.c_void_p), Persist=2, UserName=usuario)
    if not _api.CredWriteW(ctypes.byref(c), 0):
        raise OSError(f"o Windows não guardou a conta {conta} (erro {ctypes.get_last_error()})")


def apagar(conta):
    return bool(_api.CredDeleteW(PREFIXO + conta, 1, 0))


class Janela:
    """Uma linha por conta. A senha guardada nunca e mostrada: em branco = continua a mesma."""

    def __init__(self, janela, empresas, ao_salvar=lambda: None):
        self.janela, self.ao_salvar, self.linhas = janela, ao_salvar, {}
        import customtkinter as ctk  # so a Central precisa: o vigia e a emissao usam este arquivo sem janela
        import visual as v
        self.tons = v.TONS
        v.texto(janela, "Contas", 20, True).pack(fill="x", padx=24, pady=(20, 4))
        v.texto(janela, "Cadastre uma vez e o app entra sozinho. As senhas ficam no cofre do Windows, só neste computador e no seu usuário.\n"
                "Conta que você não usa pode ficar em branco.", 13, cor=v.SUAVE, wraplength=760).pack(fill="x", padx=24)
        q = ctk.CTkFrame(janela, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
        q.pack(padx=24, pady=14)
        for i, t in enumerate(("Conta", "E-mail", "Senha")):
            v.texto(q, t, 12, cor=v.SUAVE).grid(row=0, column=i, sticky="w", padx=12, pady=(12, 2))
        campo = {"height": 34, "font": v.fonte(13), "fg_color": v.CAMPO, "border_color": v.BORDA, "text_color": v.TEXTO, "border_width": 1}
        for r, conta in enumerate([nome(s, e) for s in SITES for e in empresas], 1):
            usuario, senha = ctk.CTkEntry(q, width=240, **campo), ctk.CTkEntry(q, width=170, show="•", **campo)
            estado = v.etiqueta(q, "", "cinza")
            v.texto(q, conta, 13, True).grid(row=r, column=0, sticky="w", padx=12, pady=6)
            usuario.grid(row=r, column=1, padx=6, pady=5)
            senha.grid(row=r, column=2, padx=6)
            estado.grid(row=r, column=3, padx=6)
            v.botao(q, "Apagar", lambda c=conta: self.apagar(c)).grid(row=r, column=4, padx=(6, 12))
            self.linhas[conta] = (usuario, senha, estado)
            self.mostrar(conta)
        q.grid_rowconfigure(99, minsize=8)
        v.botao(janela, "Salvar", self.salvar, principal=True, width=120).pack(side="bottom", anchor="e", padx=24, pady=(0, 20))
    def mostrar(self, conta):
        usuario, senha, estado = self.linhas[conta]
        c = ler(conta)
        usuario.delete(0, "end")
        usuario.insert(0, c[0] if c else "")
        senha.delete(0, "end")
        fundo, letra = self.tons["verde" if c else "cinza"]
        estado.configure(text="senha guardada" if c else "sem senha", fg_color=fundo, text_color=letra)

    def salvar(self):
        mudar, faltam = [], []
        for conta, (usuario, senha, _) in self.linhas.items():
            u, s, c = usuario.get().strip(), senha.get(), ler(conta)
            if not u and not s and not c:
                continue
            s = s or (c[1] if c and u == c[0] else "")  # mudou o e-mail: a senha tem que vir junto
            if not u or not s:
                faltam.append(conta)
            elif not c or (u, s) != c[:2]:
                mudar.append((conta, u, s))
        if faltam:
            messagebox.showwarning("Contas", "Falta o e-mail ou a senha de:\n\n" + "\n".join(faltam), parent=self.janela)
            return
        try:
            for m in mudar:
                gravar(*m)
        except OSError as e:
            messagebox.showerror("Contas", str(e), parent=self.janela)
            return
        self.janela.destroy()
        if mudar:
            self.ao_salvar()

    def apagar(self, conta):
        if ler(conta) and messagebox.askyesno("Contas", f"Tirar do cofre a conta {conta}?", parent=self.janela):
            apagar(conta)
            self.mostrar(conta)
