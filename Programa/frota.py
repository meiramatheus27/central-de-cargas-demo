"""Caminhoes e motoristas: cada carreta com o cavalo, o motorista e a empresa dela.

Uma tela so para os dois cadastros que os outros programas leem, placas.csv (carreta, empresa, tipo) e motoristas.csv
(carreta, cavalo, motorista). Salvar aqui e o que evita o Excel, que estraga o CNPJ.
"""
import csv
import io
import re
from tkinter import messagebox

import customtkinter as ctk

import emitir
import seca
import vigia
import visual as v

PLACAS = ("placa", "empresa", "cnpj", "veiculo")
MOTORISTAS = ("carreta", "cavalo", "motorista", "nome_no_fastdelivery", "nome_no_gw")
TIPOS = ["CARRETA_FRIO", "CARRETA", "TRUCK_FRIO", "TRUCK", "BITRUCK_FRIO", "BITRUCK", "TOCO_FRIO"]  # como estao na tabela de frete
PLACA = re.compile(r"[A-Z]{3}\d[A-Z0-9]\d{2}")


# ------------------------------------------------------------------ dados
def _ler(arq):
    if not arq.exists():
        return []
    with open(arq, encoding="utf-8-sig", newline="") as f:
        return [{c: (x or "").strip() for c, x in l.items() if c} for l in csv.DictReader(f, delimiter=";")]


def ler(base):
    """{carreta: {placa, empresa, veiculo, cavalo, motorista, nome_no_fastdelivery, nome_no_gw}}"""
    frota = {}
    for l in _ler(vigia.cadastro(base, "placas.csv")):
        frota[l["placa"].upper()] = {"placa": l["placa"].upper(), "empresa": l["empresa"], "veiculo": l.get("veiculo", "")}
    for l in _ler(vigia.cadastro(base, "motoristas.csv")):
        c = frota.setdefault(l["carreta"].upper(), {"placa": l["carreta"].upper(), "empresa": "", "veiculo": ""})
        c.update({k: l.get(k, "") for k in MOTORISTAS[1:]})
    return {p: {**dict.fromkeys(MOTORISTAS[1:], ""), **c} for p, c in frota.items()}


def gravar(base, frota):
    def texto(colunas, linhas):
        f = io.StringIO()
        w = csv.DictWriter(f, colunas, delimiter=";", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(linhas)
        return f.getvalue()

    carros = list(frota.values())
    # utf-8-sig: sem essa marca o conferir.ps1 leria errado um nome com acento
    vigia.gravar(vigia.cadastro(base, "placas.csv"), texto(PLACAS, [{**c, "cnpj": emitir.CNPJS[c["empresa"]]} for c in carros if c["empresa"]]), "utf-8-sig")
    vigia.gravar(vigia.cadastro(base, "motoristas.csv"), texto(MOTORISTAS, [{**c, "carreta": c["placa"]} for c in carros if c["motorista"] or c["cavalo"]]), "utf-8-sig")


def limpo(t):
    return " ".join(t.replace(";", " ").upper().split())


def validar(novo, antigo, frota):
    """(dados limpos, {campo: erro}). antigo = como estava, ou None num caminhao novo."""
    c = {k: limpo(x) if k != "empresa" else x for k, x in novo.items()}
    c["placa"], c["cavalo"] = re.sub(r"[\W_]", "", c["placa"]), re.sub(r"[\W_]", "", c["cavalo"])
    erros = {}
    if not PLACA.fullmatch(c["placa"]):
        erros["placa"] = "Use o formato ABC1D23."
    elif c["placa"] in frota and (not antigo or c["placa"] != antigo["placa"]):
        erros["placa"] = "Essa carreta já está na lista."
    if c["cavalo"] and not PLACA.fullmatch(c["cavalo"]):
        erros["cavalo"] = "Use o formato ABC1D23."
    if c["cavalo"] and not c["motorista"]:
        erros["motorista"] = "Digite o nome do motorista."
    if c["motorista"] and not c["cavalo"]:
        erros["cavalo"] = "Digite a placa do cavalo."
    if c["empresa"] not in emitir.CNPJS:
        erros["empresa"] = "Escolha a empresa."
    if antigo and c["motorista"] != antigo["motorista"]:
        # as grafias diferentes eram do motorista que saiu: com elas o programa procuraria o antigo no GW
        for k in ("nome_no_fastdelivery", "nome_no_gw"):
            if c[k] == antigo[k]:
                c[k] = ""
    return c, erros


# ------------------------------------------------------------------- tela
class Tela:
    """A pagina da Central: um cartao por carreta."""

    def __init__(self, pai, raiz, base, ao_mudar=lambda: None, ao_secar=None):
        self.raiz, self.base, self.ao_mudar = raiz, base, ao_mudar
        self.ao_secar = ao_secar or (lambda placa, sim: ao_mudar())
        self.form, self.editar_b, self.seca_b = None, {}, {}
        self.quadro = ctk.CTkFrame(pai, fg_color="transparent")
        topo = ctk.CTkFrame(self.quadro, fg_color="transparent")
        topo.pack(fill="x", pady=(0, 10))
        v.texto(topo, "Empresa, motorista e cavalo de cada carreta.", 13, cor=v.SUAVE).pack(side="left")
        self.b_novo = v.botao(topo, "Adicionar caminhão", lambda: self.editar(None), principal=True, width=180)
        self.b_novo.pack(side="right")
        self.lista = ctk.CTkScrollableFrame(self.quadro, fg_color="transparent", corner_radius=0, scrollbar_button_color=v.BORDA, scrollbar_button_hover_color=v.SUAVE)
        self.lista.pack(fill="both", expand=True)

    def mostrar(self):
        self.frota, self.editar_b, self.seca_b = ler(self.base), {}, {}
        marcadas = seca.ler(self.base)["placas"]
        for w in self.lista.winfo_children():
            w.destroy()
        empresas, ultima = ["", "Empresa A", "Empresa B"], None  # cada empresa no seu grupo, a Empresa B no fim (pedido do usuario em 11/12/2026)
        for p, c in sorted(self.frota.items(), key=lambda x: (empresas.index(x[1]["empresa"]) if x[1]["empresa"] in empresas else 9, x[1]["motorista"] or "~", x[0])):
            if c["empresa"] != ultima:
                v.texto(self.lista, f"{c['empresa'] or 'Sem empresa'}  ({sum(x['empresa'] == c['empresa'] for x in self.frota.values())})", 14, True, cor=v.SUAVE).pack(fill="x", pady=(0 if ultima is None else 12, 8), padx=4)
                ultima = c["empresa"]
            q = ctk.CTkFrame(self.lista, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
            q.pack(fill="x", pady=(0, 8), padx=(0, 8))
            for rotulo, placa in (("Carreta", p), ("Cavalo", c["cavalo"])):
                f = ctk.CTkFrame(q, fg_color="transparent", width=104)
                f.pack(side="left", padx=(16, 0), pady=10)
                v.texto(f, rotulo, 11, cor=v.SUAVE).pack(anchor="w", pady=(0, 2))
                (v.placa(f, placa) if placa else v.texto(f, "sem cavalo", 13, cor=v.SUAVE, width=104, height=44)).pack()
            self.editar_b[p] = v.botao(q, "Editar", lambda p=p: self.editar(p))
            self.editar_b[p].pack(side="right", padx=16)
            if seca.de_frio(c["veiculo"]):  # carga seca de vez em quando (16/12/2026): a proxima carga desta placa usa a tabela seca
                self.seca_b[p] = v.botao(q, "Cancelar carga seca" if p in marcadas else "Próxima carga seca", lambda p=p: self.secar(p))
                self.seca_b[p].pack(side="right", padx=(0, 8))
            v.etiqueta(q, c["empresa"] or "sem empresa", "cinza" if c["empresa"] else "vermelho").pack(side="right")
            if p in marcadas:
                v.etiqueta(q, "Próxima carga seca", "amarelo").pack(side="right", padx=(0, 8))
            nomes = ctk.CTkFrame(q, fg_color="transparent")
            nomes.pack(side="left", fill="x", expand=True, padx=18)
            v.texto(nomes, c["motorista"] or "Sem motorista", 15, True).pack(fill="x")
            v.texto(nomes, c["veiculo"].replace("_", " ").capitalize() or "Tipo de veículo não informado", 12, cor=v.SUAVE).pack(fill="x", pady=(2, 0))

    def secar(self, placa):
        sim = not seca.placa_marcada(self.base, placa)
        seca.marcar_placa(self.base, placa, sim)
        self.mostrar()
        self.ao_secar(placa, sim)

    def editar(self, placa):
        if self.form is not None and self.form.winfo_exists():
            self.form.destroy()
        self.antigo = self.frota[placa] if placa else None
        c = self.antigo or {**dict.fromkeys((*PLACAS, *MOTORISTAS), ""), "veiculo": TIPOS[0]}
        j = self.form = v.janela(self.raiz, "Editar caminhão" if placa else "Adicionar caminhão")
        q = ctk.CTkFrame(j, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
        q.pack(fill="x", padx=24, pady=(20, 0))
        q.columnconfigure((0, 1), weight=1, uniform="c")
        estilo = {"height": 36, "font": v.fonte(14), "fg_color": v.CAMPO, "border_color": v.BORDA, "text_color": v.TEXTO, "border_width": 1}
        self.campos, self.erros = {}, {}

        def lugar(nome, rotulo, linha, coluna=0, largura=2):
            f = ctk.CTkFrame(q, fg_color="transparent")
            f.grid(row=linha, column=coluna, columnspan=largura, sticky="new", padx=16, pady=(12, 0))
            v.texto(f, rotulo, 13, True).pack(fill="x", pady=(0, 4))
            self.erros[nome] = v.texto(f, "", 12, cor=v.TONS["vermelho"][1])
            return f

        for nome, rotulo, linha, coluna, largura in (("placa", "Placa da carreta", 0, 0, 1), ("cavalo", "Placa do cavalo", 0, 1, 1), ("motorista", "Motorista", 1, 0, 2),
                                                     ("nome_no_fastdelivery", "Nome no Fast Delivery, se lá for escrito diferente", 4, 0, 2),
                                                     ("nome_no_gw", "Nome no GW, se lá for escrito diferente", 5, 0, 2)):
            e = self.campos[nome] = ctk.CTkEntry(lugar(nome, rotulo, linha, coluna, largura), **estilo)
            e.insert(0, c[nome])
            e.pack(fill="x")
        self.empresa = v.escolha(lugar("empresa", "Empresa", 2), list(emitir.CNPJS))
        if c["empresa"]:
            self.empresa.escolher(c["empresa"])
        self.empresa.pack(fill="x")
        self.veiculo = ctk.CTkOptionMenu(lugar("veiculo", "Tipo de veículo, para achar o frete na tabela", 3), values=list(dict.fromkeys([c["veiculo"] or TIPOS[0], *TIPOS])), height=36, width=440, font=v.fonte(14),
                                         dropdown_font=v.fonte(13), fg_color=v.CAMPO, text_color=v.TEXTO, button_color=v.BORDA, button_hover_color=v.TONS["cinza"][0],
                                         dropdown_fg_color=v.CARTAO, dropdown_text_color=v.TEXTO, dropdown_hover_color=v.TONS["cinza"][0])
        self.veiculo.pack(fill="x")
        ctk.CTkFrame(q, height=16, width=1, fg_color="transparent").grid(row=6, column=0)
        baixo = ctk.CTkFrame(j, fg_color="transparent")
        baixo.pack(fill="x", padx=24, pady=(14, 20))
        self.b_salvar = v.botao(baixo, "Salvar", self.salvar, principal=True, width=120)
        self.b_salvar.pack(side="right")
        if placa:
            self.b_excluir = v.botao(baixo, "Excluir da lista", self.excluir)
            self.b_excluir.pack(side="left")

    def salvar(self):
        novo = {**{k: e.get() for k, e in self.campos.items()}, "empresa": self.empresa.get(), "veiculo": self.veiculo.get()}
        frota = ler(self.base)  # o que esta no arquivo agora
        c, erros = validar(novo, self.antigo, frota)
        for nome, rotulo in self.erros.items():
            rotulo.configure(text=erros.get(nome, ""))
            rotulo.pack(fill="x", pady=(3, 0)) if nome in erros else rotulo.pack_forget()
        if erros:
            return
        outra = next((p for p, x in frota.items() if c["motorista"] and x["motorista"] == c["motorista"] and p != c["placa"] and (not self.antigo or p != self.antigo["placa"])), None)
        if outra and not messagebox.askyesno("Motorista repetido", f"{c['motorista']} também está na carreta {outra}.\n\nSalvar assim mesmo?", parent=self.form):
            return
        if self.antigo:  # troca no mesmo lugar, mesmo que a placa tenha sido corrigida
            frota = {c["placa"] if p == self.antigo["placa"] else p: c if p == self.antigo["placa"] else x for p, x in frota.items()}
        frota[c["placa"]] = c
        self.guardar(frota)

    def excluir(self):
        p = self.antigo["placa"]
        if messagebox.askyesno("Excluir da lista", f"Tirar a carreta {p} da lista?\n\nCargas dela vão aparecer como placa desconhecida.", parent=self.form):
            frota = ler(self.base)
            frota.pop(p, None)
            self.guardar(frota)

    def guardar(self, frota):
        try:
            gravar(self.base, frota)
        except OSError:
            messagebox.showerror("Caminhões e motoristas", "Não consegui salvar. Se a lista estiver aberta no Excel, feche o Excel e tente de novo.", parent=self.form)
            return
        self.form.destroy()
        self.mostrar()
        self.ao_mudar()
