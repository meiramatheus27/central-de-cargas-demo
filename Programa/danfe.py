"""Assistente para baixar no Meu Danfe os XMLs que faltam.

Nao mexe no site: so copia a chave da vez, percebe quando o XML chegou na
pasta de downloads e copia a proxima. Quem cola, confirma e baixa e a pessoa.
"""
import re
import threading
import time
import webbrowser
from pathlib import Path

import customtkinter as ctk

import visual as v

PASTAS = [Path(r"E:\Downloads"), Path.home() / "Downloads"]
SITE = "https://meudanfe.com.br/"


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
    def __init__(self, raiz, faltantes, baixados, copiar=None, ao_terminar=lambda: True):
        self.raiz, self.fila, self.baixados, self.ao_terminar = raiz, list(faltantes), baixados, ao_terminar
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
                       (("Abrir o site", lambda: webbrowser.open(SITE)), ("Copiar de novo", self.recopiar), ("Pular esta nota", self.pular))]
        for b in self.botoes:
            b.pack(side="left", padx=(0, 8))
        self.verificar()

    def _copiar(self, texto):
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(texto)
        self.raiz.update()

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
                                  "Quando o arquivo chegar, a próxima chave é copiada sozinha.")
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
            return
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
            self.dica.configure(text="XMLs colocados nas cargas. O Resumo já está atualizado. Pode fechar esta janela.")
        else:
            self.dica.configure(text="Os XMLs foram baixados, mas não consegui atualizar as cargas. Clique em Atualizar na Central.")
