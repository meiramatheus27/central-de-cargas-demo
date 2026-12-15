"""Janela Resumo do dia (pedido do usuario em 15/12/2026): frete total, por empresa e por motorista, com planilha do Excel.
Fica so no notebook: o celular recebe so quantidades (o canal e publico). Mesmas regras dos Relatorios: vale o dia do CT-e e cancelada fica fora dos totais."""
import os
from datetime import date, timedelta
from decimal import Decimal
from tkinter import messagebox

import customtkinter as ctk

import relatorio
import visual as v
from historico import reais, valor

DIAS = ("Hoje", "Ontem")


def do_dia(base, dia):
    """(registros do dia, os que valem nos totais)."""
    registros = relatorio.filtrar(relatorio.preparar(base), dia, dia)
    return registros, [r for r in registros if not r["cancelada"]]


def frase(base, dia=None):
    """Uma linha para o aviso do Windows."""
    _, validas = do_dia(base, dia or date.today())
    if not validas:
        return "Nenhuma carga emitida hoje."
    total = sum((valor(r) for r in validas), Decimal(0))
    empresas = "; ".join(f"{nome} {reais(t)}" for nome, _, t in relatorio.agrupar(validas, "empresa"))
    return f"{len(validas)} carga{'s' * (len(validas) != 1)} emitida{'s' * (len(validas) != 1)} hoje. Frete total {reais(total)} ({empresas})."


class Janela:
    def __init__(self, janela, base):
        self.janela, self.base = janela, base
        topo = ctk.CTkFrame(janela, fg_color="transparent")
        topo.pack(fill="x", padx=20, pady=(20, 0))
        self.dia = v.escolha(topo, list(DIAS), lambda _: self.mostrar())
        self.dia.escolher("Hoje")
        self.dia.pack(side="left")
        self.b_excel = v.botao(topo, "Exportar para Excel", self.excel, principal=True, height=36)
        self.b_excel.pack(side="right")
        numeros = ctk.CTkFrame(janela, fg_color="transparent")
        numeros.pack(fill="x", padx=20, pady=12)
        self.numeros = {}
        for i, nome in enumerate(("Frete total", "Cargas", "Notas")):
            numeros.columnconfigure(i, weight=1, uniform="n")
            q = v.cartao(numeros)
            q.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            v.texto(q, nome, 12, cor=v.SUAVE).pack(fill="x", padx=14, pady=(10, 0))
            self.numeros[nome] = v.texto(q, "", 19, True)
            self.numeros[nome].pack(fill="x", padx=14, pady=(2, 10))
        self.lista = ctk.CTkScrollableFrame(janela, width=560, height=360, fg_color="transparent", corner_radius=0, scrollbar_button_color=v.BORDA, scrollbar_button_hover_color=v.SUAVE)
        self.lista.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.rodape = v.texto(janela, "", 12, cor=v.SUAVE)
        self.rodape.pack(fill="x", padx=20, pady=(0, 16))
        self.mostrar()

    def escolhido(self):
        return date.today() - timedelta(days=DIAS.index(self.dia.get()))

    def mostrar(self):
        for w in self.lista.winfo_children():
            w.destroy()
        self.registros, validas = do_dia(self.base, self.escolhido())
        total = sum((valor(r) for r in validas), Decimal(0))
        self.numeros["Frete total"].configure(text=reais(total))
        self.numeros["Cargas"].configure(text=str(len(validas)))
        self.numeros["Notas"].configure(text=str(sum(r["notas"] for r in validas)))
        self.b_excel.configure(state="normal" if self.registros else "disabled")
        if not validas:
            v.texto(self.lista, "Nenhuma carga emitida neste dia.", 14, cor=v.SUAVE, anchor="center").pack(pady=40)
        for titulo, campo in (("Por empresa", "empresa"), ("Por motorista", "motorista")):
            if not validas:
                break
            v.texto(self.lista, titulo, 13, True, cor=v.SUAVE).pack(fill="x", padx=8, pady=(8, 6))
            q = v.cartao(self.lista)
            q.pack(fill="x", padx=(8, 8))
            q.columnconfigure(0, weight=1)
            for i, (nome, quantas, t) in enumerate(relatorio.agrupar(validas, campo)):
                v.texto(q, nome, 13).grid(row=i, column=0, sticky="w", padx=(16, 8), pady=(10 if i == 0 else 4, 4))
                v.texto(q, f"{quantas} carga{'s' * (quantas != 1)}", 13, cor=v.SUAVE).grid(row=i, column=1, sticky="e", padx=8)
                v.texto(q, reais(t), 13, True).grid(row=i, column=2, sticky="e", padx=(8, 16))
            q.grid_rowconfigure(i + 1, minsize=10)
        fora = len(self.registros) - len(validas)
        self.rodape.configure(text=(f"{fora} carga{'s' * (fora != 1)} cancelada{'s' * (fora != 1)} fora dos totais.  " if fora else "") + "Vale o dia do CT-e. Não inclui reentregas nem CT-es complementares.")

    def excel(self):
        dia = self.escolhido()
        try:
            os.startfile(relatorio.planilha(self.base / "Programa" / "Relatorios" / f"Resumo {dia:%Y-%m-%d}.xlsx", self.registros, f"Resumo do dia {dia:%d/%m/%Y}"))
        except OSError:
            messagebox.showinfo("Resumo do dia", "Não foi possível abrir a planilha. Se ela já estiver aberta no Excel, feche-a e tente novamente.", parent=self.janela)
