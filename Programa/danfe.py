"""Assistente para baixar no Meu Danfe os XMLs que faltam.

Nao mexe no site: so copia a chave da vez, percebe quando o XML chegou na
pasta de downloads e copia a proxima. Quem cola, confirma e baixa e a pessoa.
"""
import os
import re
import subprocess
import threading
import time
import webbrowser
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


def abrir_site():
    """Abre o Meu Danfe no Chrome proprio (ou no Edge proprio, sem Chrome). Sem nenhum, usa o navegador padrao (e ai nao fecha sozinho)."""
    for exe, sufixo in NAVEGADORES:
        if not exe.is_file():
            continue
        try:
            subprocess.Popen([str(exe), f"--user-data-dir={PERFIL}{sufixo}", "--no-first-run", "--no-default-browser-check",
                              "--hide-crash-restore-bubble", "--new-window", SITE])
            return
        except OSError:
            continue
    webbrowser.open(SITE)


def fechar_site():
    """Fecha o navegador do Meu Danfe (Chrome ou Edge), se estiver aberto. Nao mexe em nenhum outro."""
    filtro = str(PERFIL).replace("'", "''")  # vale tambem para meudanfe-chrome
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | Where-Object { $_.CommandLine -and "
           f"$_.CommandLine.Contains('{filtro}') -and $_.CommandLine -notmatch '--type=' }} | ForEach-Object {{ $_.ProcessId }}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                           timeout=30, creationflags=SEM_JANELA)
        for pid in r.stdout.split():
            if pid.isdigit():  # sem /F: o navegador fecha normalmente, como no X
                subprocess.run(["taskkill", "/PID", pid], capture_output=True, timeout=15, creationflags=SEM_JANELA)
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
    def __init__(self, raiz, faltantes, baixados, copiar=None, ao_terminar=lambda: True, fechar=None, espera=2500, minimizar=True):
        self.raiz, self.fila, self.baixados, self.ao_terminar = raiz, list(faltantes), baixados, ao_terminar
        self.fechar_site, self.espera = fechar or fechar_site, espera
        raiz.protocol("WM_DELETE_WINDOW", self.sair)
        self.copiar_fn = copiar or self._copiar
        self.total, self.prontas, self.atual, self.terminou = len(self.fila), 0, None, False
        raiz.title("Baixar no Meu Danfe")
        raiz.attributes("-topmost", True)
        raiz.geometry("480x300")
        self.titulo = v.texto(raiz, "", 20, True, wraplength=430)
        self.titulo.pack(fill="x", padx=24, pady=(20, 2))
        self.barra = ctk.CTkProgressBar(raiz, height=8, progress_color=v.ACAO, fg_color=v.BORDA)
        self.barra.pack(fill="x", padx=24, pady=8)
        self.nota = v.texto(raiz, "", 14)
        self.nota.pack(fill="x", padx=24)
        self.chave = ctk.CTkLabel(raiz, text="", font=("Consolas", 13), text_color=v.SUAVE, anchor="w", height=0)
        self.chave.pack(fill="x", padx=24, pady=4)
        self.dica = v.texto(raiz, "", 13, cor=v.SUAVE, wraplength=430)
        self.dica.pack(fill="x", padx=24, pady=6)
        linha = ctk.CTkFrame(raiz, fg_color="transparent")
        linha.pack(side="bottom", fill="x", padx=24, pady=18)
        self.botoes = [v.botao(linha, t, c) for t, c in
                       (("Abrir o site", abrir_site), ("Copiar de novo", self.recopiar), ("Pular esta nota", self.pular))]
        for b in self.botoes:
            b.pack(side="left", padx=(0, 8))
        self.verificar()
        if minimizar:  # sai da frente do site: a chave ja esta copiada (pedido do usuario em 18/12/2026, a janela cobria o campo e o botao de baixar)
            raiz.after(1000, self.minimizar)

    def minimizar(self):
        if self.raiz.winfo_exists() and not self.terminou:
            self.raiz.attributes("-topmost", False)
            self.raiz.iconify()

    def sair(self):
        """Fechar a janela tambem fecha o Edge do Meu Danfe."""
        threading.Thread(target=self.fechar_site, daemon=True).start()
        if self.raiz.winfo_exists():
            self.raiz.destroy()

    def _copiar(self, texto):
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(texto)
        self.raiz.update()

    def acrescentar(self, itens):
        """Outra carga precisa de XML com a janela aberta: entra no fim da fila (pedido do usuario em 12/12/2026)."""
        tem = {i[2] for i in self.fila}
        novos = [i for i in itens if i[2] not in tem and i[2] not in self.baixados.chaves()]
        self.fila += novos
        self.total += len(novos)
        if novos:
            self.mostrar()

    def recopiar(self):
        if self.atual:
            self.copiar_fn(self.atual[2])

    def pular(self):
        if len(self.fila) > 1:
            self.fila.append(self.fila.pop(0))
            self.mostrar()

    def verificar(self):
        tem = self.baixados.chaves()
        self.fila = [n for n in self.fila if n[2] not in tem]
        self.prontas = self.total - len(self.fila)
        self.barra.set(self.prontas / self.total if self.total else 1)
        self.mostrar()
        if not self.terminou:
            self.raiz.after(1000, self.verificar)

    def mostrar(self):
        if not self.fila:
            self.fim()
            return
        self.titulo.configure(text=f"{self.prontas} de {self.total} baixadas")
        if self.fila[0] != self.atual:
            self.atual = self.fila[0]
            carga, placa, k = self.atual
            self.nota.configure(text=f"Carga {carga}  |  {placa}  |  Nota {int(k[25:34])}")
            self.chave.configure(text=k)
            self.dica.configure(text="A chave já está copiada. No site: cole com Ctrl+V, clique em BUSCAR e baixe o XML. "
                                  "Se o navegador perguntar, clique em Manter. Quando o arquivo chegar, a próxima chave é copiada sozinha.")
            self.copiar_fn(k)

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
        self.titulo.configure(text=f"Pronto: {self.total} de {self.total} baixadas")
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
