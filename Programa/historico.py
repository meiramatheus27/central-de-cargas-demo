"""O que ja foi emitido fica guardado em historico.json, mesmo depois da limpeza: serve a busca, a linha do tempo e o relatorio do mes.
Tambem faz a copia de seguranca diaria dos dados (sem senhas: elas ficam so no cofre do Windows)."""
import csv
import json
import os
import re
import shutil
import threading
import unicodedata
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

import limpeza
import vigia
import visual as v
import whatsapp

GUARDAR = 30  # copias de seguranca
MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")


# ------------------------------------------------------------------ dados
def arquivo(base):
    return base / "Programa" / "historico.json"


def ler(base):
    return vigia.ler_json(arquivo(base), {})


def gravar(base, tudo):
    vigia.gravar(arquivo(base), json.dumps(tudo, ensure_ascii=False, indent=1))


def momentos(base, c, e):
    """Horas de cada passo. As cargas de antes desta tela nao tinham a hora anotada: vale a do PDF."""
    txt, criada = vigia.pasta_cargas(base) / f"{c['Carga']}.txt", ""
    if txt.exists():
        m = re.search(r"(?m)^criada=(\S+) (\S+)", txt.read_text(encoding="utf-8-sig"))
        criada = f"{m[1]}T{m[2]}" if m else ""
    dois = whatsapp.pdfs(base, c, e)
    hora = lambda i: datetime.fromtimestamp(dois[i].stat().st_mtime).isoformat(timespec="seconds") if dois else ""
    return {"criada": criada, "cte_em": e.get("cte_em") or hora(0), "mdfe_em": e.get("mdfe_em") or hora(1), "whatsapp": e.get("whatsapp", "")}


def registro(base, c, e):
    obs = base / "Programa" / "Textos" / f"{c['Carga']} - obs-cte.txt"
    lojas = re.split(r"ROMANEIO:\s*\d+", obs.read_text(encoding="utf-8-sig"))[-1].strip() if obs.exists() else ""
    return {"carga": str(c["Carga"]), "placa": c["Placa"], "motorista": c["Motorista"], "empresa": c["Empresa"], "notas": c["Total"], "frete": c["Frete"], "lojas": lojas,
            "cte": e.get("cte", ""), "mdfe": e.get("mdfe", ""), "ciot": e.get("ciot", ""), **momentos(base, c, e), "guardada": datetime.now().isoformat(timespec="seconds")}


def como_carga(r):
    """Um registro com a cara das cargas do resumo.json, para usar o mesmo cartao."""
    return {"Carga": r["carga"], "Placa": r["placa"], "Motorista": r["motorista"], "Empresa": r["empresa"], "Total": r["notas"], "Tem": r["notas"], "Faltam": [], "Frete": r["frete"], "Avisos": []}


def simples(t):
    return "".join(x for x in unicodedata.normalize("NFD", str(t).lower()) if not unicodedata.combining(x))


def combina(r, busca):
    """Todas as palavras da busca aparecem na placa, motorista, carga, numeros ou lojas?"""
    texto = simples(" ".join(str(r.get(k, "")) for k in ("carga", "placa", "motorista", "empresa", "cte", "mdfe", "ciot", "lojas")))
    return all(p in texto for p in simples(busca).split())


def linha_do_tempo(m, sefaz=""):
    """'Criada 00:19  →  CT-e 00:41  →  ...', com o dia quando ele muda."""
    partes, dia = [], ""
    for nome, quando in (("Criada", m["criada"]), ("SEFAZ indisponível", sefaz), ("CT-e", m["cte_em"]), ("MDF-e", m["mdfe_em"]), ("WhatsApp", m["whatsapp"])):
        if quando:
            d = f"{quando[8:10]}/{quando[5:7]}"
            partes.append(f"{nome} {quando[11:16]}" if d == dia else f"{nome} {d} {quando[11:16]}")
            dia = d
    return "   →   ".join(partes)


def resumo_do_tempo(m):
    """Carga emitida: 'CT-e 0000 (00:41)  →  MDF-e 0000 (00:42)  →  WhatsApp (00:42)', com o dia quando ele muda."""
    partes, dia = [], ""
    for nome, hora in ((f"CT-e {m.get('cte') or ''}", m["cte_em"]), (f"MDF-e {m.get('mdfe') or ''}", m["mdfe_em"]), ("WhatsApp", m["whatsapp"])):
        d = f"{hora[8:10]}/{hora[5:7]}" if hora else dia
        if hora:
            partes.append(f"{nome.strip()} ({hora[11:16]})" if d == dia else f"{nome.strip()} ({d} {hora[11:16]})")
        elif nome[-1] != " " and nome != "WhatsApp":
            partes.append(nome)
        dia = d
    return "   →   ".join(partes)


def quando(r):
    return r.get("cte_em") or r.get("mdfe_em") or r.get("criada") or r.get("guardada", "")


def valor(r):
    try:
        return Decimal(str(r["frete"]).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return Decimal(0)  # "VERIFICAR"


def reais(x):
    return "R$ " + f"{x:,.2f}".translate(str.maketrans(",.", ".,"))


def somar(registros, campo):
    """[(nome, quantas cargas, total do frete)], do maior frete para o menor."""
    grupos = {}
    for r in registros:
        g = grupos.setdefault(r[campo], [0, Decimal(0)])
        g[0], g[1] = g[0] + 1, g[1] + valor(r)
    return sorted(((n, q, t) for n, (q, t) in grupos.items()), key=lambda x: (-x[2], x[0]))


def planilha(base, mes, registros):
    """CSV que o Excel em portugues abre direto, com uma linha por carga."""
    arq = base / "Programa" / "Relatorios" / f"Cargas {mes}.csv"
    arq.parent.mkdir(exist_ok=True)
    with open(arq, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Data", "Carga", "Empresa", "Placa", "Motorista", "Lojas", "Notas", "Frete", "CT-e", "MDF-e"])
        for r in registros:
            q = quando(r)
            w.writerow([f"{q[8:10]}/{q[5:7]}/{q[:4]}", r["carga"], r["empresa"], r["placa"], r["motorista"], r["lojas"], r["notas"], f"{valor(r):.2f}".replace(".", ","), r["cte"], r["mdfe"]])
    return arq


# ------------------------------------------------------- copia de seguranca
def zipar(base, tmp):
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in [p for x in ("*.csv", "*.json", "*.txt", "emissao/*.json", "Cargas/*", "Textos/*") for p in (base / "Programa").glob(x)]:
            try:
                z.write(p, p.relative_to(base))
            except OSError:
                continue  # sendo gravado agora: vai na proxima copia


def copiar(base, hoje=None):
    """Um .zip por dia com os cadastros, o historico e o diario das emissoes. Devolve o arquivo, ou None se o de hoje ja existe."""
    hoje, pasta = hoje or date.today(), base / "Copias de seguranca"
    arq = pasta / f"Dados {hoje:%Y-%m-%d}.zip"
    if arq.exists():
        return None
    pasta.mkdir(exist_ok=True)
    tmp = arq.with_suffix(".tmp")
    zipar(base, tmp)
    tmp.replace(arq)
    for velha in sorted(pasta.glob("Dados ????-??-??.zip"))[:-GUARDAR]:
        limpeza.lixeira(velha)
    return arq


SUBPASTA = "Central de Cargas - Copias"
uma_por_vez = threading.Lock()  # a copia de hora em hora e os botoes da janela


def arquivo_copia(base):
    return base / "Programa" / "copia.json"


def levar(base, pasta=None, agora=None):
    with uma_por_vez:
        return _levar(base, pasta, agora)


def _levar(base, pasta, agora):
    """Leva os dados de hoje para a pasta escolhida pela pessoa (pendrive ou OneDrive). So cria arquivos na subpasta propria: nunca apaga nada la.
    Devolve False se nenhuma pasta foi escolhida. OSError: pendrive fora ou pasta sem acesso."""
    agora, pasta = agora or datetime.now(), pasta or vigia.ler_json(arquivo_copia(base), {}).get("pasta")
    if not pasta:
        return False
    if not Path(pasta).is_dir():
        raise OSError("a pasta não está acessível")
    fora, dentro = Path(pasta) / SUBPASTA, base / "Copias de seguranca"
    fora.mkdir(exist_ok=True)
    dentro.mkdir(exist_ok=True)
    tmp, novo = dentro / "externa.tmp", fora / "copiando.tmp"
    zipar(base, tmp)
    shutil.copyfile(tmp, novo)
    novo.replace(fora / f"Dados {agora:%Y-%m-%d}.zip")
    tmp.unlink()
    vigia.gravar(arquivo_copia(base), json.dumps({"pasta": str(pasta), "em": agora.isoformat(timespec="seconds")}, ensure_ascii=False))
    return True


def mesmo_disco(base, pasta):
    """A pasta fica so neste computador? (mesmo disco e fora do OneDrive)"""
    pasta, nuvens = Path(pasta).resolve(), [Path(v).resolve() for k, v in os.environ.items() if k.upper().startswith("ONEDRIVE") and v]
    return pasta.drive.lower() == Path(base).resolve().drive.lower() and not any(pasta == n or n in pasta.parents for n in nuvens)


# ------------------------------------------------------------------- tela
class JanelaCopia:
    def __init__(self, janela, base, ao_mudar=lambda: None):
        self.janela, self.base, self.ao_mudar = janela, base, ao_mudar
        v.texto(janela, "Cópia de segurança", 20, True).pack(fill="x", padx=24, pady=(20, 12))
        q = ctk.CTkFrame(janela, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
        q.pack(fill="x", padx=24, pady=(0, 24))
        v.texto(q, "Pasta no OneDrive ou pendrive", 13, True).pack(fill="x", padx=16, pady=(16, 6))
        self.t_pasta = v.texto(q, "", 13, cor=v.SUAVE, wraplength=420)
        self.t_pasta.pack(fill="x", padx=16)
        self.t_estado = v.texto(q, "", 13, wraplength=420)
        self.t_estado.pack(fill="x", padx=16, pady=(8, 0))
        linha = ctk.CTkFrame(q, fg_color="transparent")
        linha.pack(fill="x", padx=16, pady=16)
        self.b_escolher = v.botao(linha, "Escolher pasta", self.escolher, principal=True)
        self.b_escolher.pack(side="left")
        self.b_agora = v.botao(linha, "Copiar agora", self.copiar_agora, height=38)
        self.b_tirar = v.botao(linha, "Desativar", self.tirar, height=38)
        ctk.CTkFrame(q, height=1, width=420, fg_color="transparent").pack()
        self.mostrar()

    def mostrar(self):
        c = vigia.ler_json(arquivo_copia(self.base), {})
        pasta = c.get("pasta", "")
        self.t_pasta.configure(text=pasta or "Nenhuma pasta selecionada.")
        self.dizer(f"Última cópia: {datetime.fromisoformat(c['em']):%d/%m às %H:%M}" if pasta else "", "verde")
        for b in (self.b_agora, self.b_tirar):
            b.pack(side="left", padx=(8, 0)) if pasta else b.pack_forget()

    def dizer(self, texto, tom):
        self.t_estado.configure(text=texto, text_color=v.TONS[tom][1])

    def escolher(self):
        pasta = filedialog.askdirectory(parent=self.janela, title="Pasta da cópia de segurança", mustexist=True)
        if pasta:
            self.fazer(pasta)

    def copiar_agora(self):
        self.fazer(None)

    def fazer(self, pasta):
        if pasta and mesmo_disco(self.base, pasta):
            self.dizer("Esta pasta fica somente neste computador. Escolha uma pasta do OneDrive ou um pendrive.", "vermelho")
            return
        try:
            levar(self.base, pasta)
        except OSError:
            self.dizer("Não foi possível gravar nesta pasta.", "vermelho")
            return
        self.mostrar()
        self.ao_mudar()

    def tirar(self):
        with uma_por_vez:  # uma copia em andamento gravaria a pasta de volta
            arquivo_copia(self.base).unlink(missing_ok=True)
        self.mostrar()
        self.ao_mudar()


class Tela:
    """Pagina Relatorio do mes."""

    def __init__(self, pai, base):
        self.base, self.mes = base, ""
        self.quadro = ctk.CTkFrame(pai, fg_color="transparent")
        topo = ctk.CTkFrame(self.quadro, fg_color="transparent")
        topo.pack(fill="x", pady=(0, 10))
        self.escolha = ctk.CTkOptionMenu(topo, values=[""], height=34, width=190, font=v.fonte(13), dropdown_font=v.fonte(13), fg_color=v.CARTAO, text_color=v.TEXTO, button_color=v.BORDA,
                                         button_hover_color=v.TONS["cinza"][0], dropdown_fg_color=v.CARTAO, dropdown_text_color=v.TEXTO, dropdown_hover_color=v.TONS["cinza"][0], command=self.escolher)
        self.escolha.pack(side="left")
        self.b_excel = v.botao(topo, "Abrir no Excel", self.excel, principal=True, width=150)
        self.b_excel.pack(side="right")
        self.total = v.texto(self.quadro, "", 18, True)
        self.total.pack(fill="x")
        v.texto(self.quadro, "Não inclui reentregas nem CT-es complementares.", 12, cor=v.SUAVE).pack(fill="x", pady=(2, 10))
        self.lista = ctk.CTkScrollableFrame(self.quadro, fg_color="transparent", corner_radius=0, scrollbar_button_color=v.BORDA, scrollbar_button_hover_color=v.SUAVE)
        self.lista.pack(fill="both", expand=True)

    def escolher(self, nome):
        self.mes = self.nomes[nome]
        self.mostrar()

    def mostrar(self):
        tudo = sorted(ler(self.base).values(), key=quando)
        meses = sorted({quando(r)[:7] for r in tudo} | {f"{date.today():%Y-%m}"}, reverse=True)
        self.nomes = {f"{MESES[int(m[5:]) - 1].capitalize()} de {m[:4]}": m for m in meses}
        self.mes = self.mes if self.mes in meses else meses[0]
        self.escolha.configure(values=list(self.nomes))
        self.escolha.set(next(n for n, m in self.nomes.items() if m == self.mes))
        self.registros = [r for r in tudo if quando(r)[:7] == self.mes]
        n = len(self.registros)
        self.total.configure(text=f"{n} carga{'s' * (n != 1)}   •   {reais(sum((valor(r) for r in self.registros), Decimal(0)))} de frete")
        for w in self.lista.winfo_children():
            w.destroy()
        for campo, titulo in (("empresa", "Por empresa"), ("motorista", "Por motorista"), ("placa", "Por placa")):
            linhas = somar(self.registros, campo)
            if not linhas:
                continue
            q = ctk.CTkFrame(self.lista, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
            q.pack(fill="x", pady=(0, 10), padx=(0, 8))
            q.columnconfigure(0, weight=1)
            v.texto(q, titulo, 15, True).grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(12, 6))
            for i, (nome, quantas, total) in enumerate(linhas, 1):
                fim = 12 if i == len(linhas) else 3
                v.texto(q, nome, 13).grid(row=i, column=0, sticky="w", padx=16, pady=(3, fim))
                v.texto(q, f"{quantas} carga{'s' * (quantas != 1)}", 13, cor=v.SUAVE).grid(row=i, column=1, sticky="e", padx=16, pady=(3, fim))
                v.texto(q, reais(total), 13, True, width=120, anchor="e").grid(row=i, column=2, sticky="e", padx=16, pady=(3, fim))

    def excel(self):
        from tkinter import messagebox
        try:
            os.startfile(planilha(self.base, self.mes, self.registros))
        except OSError:
            messagebox.showinfo("Relatório", "A planilha deste mês já está aberta no Excel. Feche e clique de novo.", parent=self.quadro)
