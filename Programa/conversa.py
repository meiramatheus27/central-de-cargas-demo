"""Conversa entre a emissao e a pessoa.

A emissao roda em outro programa, sem tela propria: o que ela escreve aparece na Janela da Central, e cada pergunta vira
botoes ou um campo. Aberta direto num terminal, as perguntas saem ali mesmo.
"""
import json
import os
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

MARCA = "\x1e"  # comeco da linha que e pergunta, e nao texto
NA_CENTRAL = os.environ.get("CENTRAL_JANELA") == "1"
AUTO = os.environ.get("CENTRAL_AUTO") == "1"  # a Central comecou sozinha: na duvida, para e avisa

# passos da emissao: (nome, comeco da linha que diz que ele comecou)
PASSOS = (("CT-e", None), ("PDF do CT-e", r"CT-e \d+ AUTORIZADO"), ("MDF-e", r"DACTE salvo|Não consegui baixar o DACTE|Preenchendo o MDF-e"),
          ("CIOT", r"Pesquisando o manifesto|Consultando o CIOT|Vendo se há manifesto|Gerando o CIOT"), ("Transmissão", r"Transmitindo o MDF-e"))
PASSOS_COMPLEMENTAR = (("CT-e original", None), ("Preenchimento", r"Alterando o tomador|Preenchendo valor"), ("Transmissão", r"Transmitindo"), ("PDF", r"CT-E .*AUTORIZADO"))
SO_NOS_DETALHES = r"Carga \d+ \||Produto principal|Destinatário:|Empresa:|Aviso |\s|TUDO CONFERIDO|Frete|Motorista .*carreta|Rota:|Série|NÃO CLIQUE"


def pedir(texto, opcoes=None):
    """Texto digitado, ou o indice da opcao escolhida. EOFError se a pessoa mandou parar."""
    if NA_CENTRAL:
        print("\n" + MARCA + json.dumps({"texto": texto.strip(), "opcoes": opcoes}), flush=True)
        r = sys.stdin.readline()
        if not r:
            raise EOFError
        return int(r) if opcoes else r.strip()
    if not opcoes:
        return input(texto)
    print(f"\n{texto}")
    for i, o in enumerate(opcoes, 1):
        print(f"  {i} - {o}")
    while True:
        r = input("Digite o número e aperte Enter: ").strip()
        if r.isdigit() and 1 <= int(r) <= len(opcoes):
            return int(r) - 1


class Janela:
    """Mostra o andamento de um programa e responde as perguntas dele. poll() e returncode como num Popen."""

    def __init__(self, raiz, titulo, comando, entrada=None, auto=False, chamar=lambda texto: None):
        import customtkinter as ctk
        import visual as v
        self.v, self.ctk, self.pergunta, self.ultima, self.returncode = v, ctk, None, "", None
        self.fila = queue.Queue()
        self.proc = subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), "-u", *map(str, comando)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
                                     env={**os.environ, "PYTHONIOENCODING": "utf-8", "CENTRAL_JANELA": "1", "CENTRAL_AUTO": "1" if auto else ""})
        self.chamar = chamar  # avisa a pessoa, que pode estar longe da tela
        if entrada is not None:
            self.responder(json.dumps(entrada))
        threading.Thread(target=self.ler, daemon=True).start()

        j = self.janela = v.janela(raiz, titulo, solta=True)
        j.resizable(True, True)
        j.geometry("640x600")
        j.minsize(520, 440)
        topo = ctk.CTkFrame(j, fg_color="transparent")
        topo.pack(fill="x", padx=24, pady=(20, 10))
        self.estado = v.etiqueta(topo, "Trabalhando", "cinza")
        self.estado.pack(side="right")
        v.texto(topo, titulo, 18, True, wraplength=420).pack(side="left")
        self.baixo = ctk.CTkFrame(j, fg_color="transparent")
        self.baixo.pack(side="bottom", fill="x", padx=24, pady=(10, 20))
        self.log = ctk.CTkTextbox(j, font=v.fonte(13), fg_color=v.CARTAO, text_color=v.TEXTO, border_width=1, border_color=v.BORDA, corner_radius=10, wrap="word", state="disabled")
        # mostra so os passos e a frase do momento; o texto inteiro fica em Ver detalhes
        self.passos, self.atual, self.recado, self.dita = [], 0, [], ""
        self.marcos = {"gw.py": PASSOS, "complementar.py": PASSOS_COMPLEMENTAR}.get(Path(str(comando[0])).name)
        if self.marcos:
            self.desenhar_passos(topo)
        else:
            self.log.pack(fill="both", expand=True, padx=24)
        self.log.tag_config("aviso", foreground="#C2761B")
        self.log.tag_config("resposta", foreground="#178A84")
        j.protocol("WM_DELETE_WINDOW", self.fechar)
        self.olhar()

    # ---------------------------------------------------------- passos
    def desenhar_passos(self, topo):
        ctk, v, j = self.ctk, self.v, self.janela
        j.geometry("640x530")
        j.minsize(560, 420)
        self.meio = ctk.CTkFrame(j, fg_color=v.CARTAO, border_width=1, border_color=v.BORDA, corner_radius=12)
        self.meio.pack(fill="x", padx=24)
        fila = ctk.CTkFrame(self.meio, fg_color="transparent")
        fila.pack(fill="x", padx=12, pady=(18, 10))
        for i, (nome, _) in enumerate(self.marcos):
            fila.grid_columnconfigure(i, weight=1, uniform="passo")
            bola = ctk.CTkLabel(fila, text="", width=34, height=34, corner_radius=17, font=v.fonte(14, True))
            bola.grid(row=0, column=i)
            rotulo = v.texto(fila, nome, 12, anchor="center")
            rotulo.grid(row=1, column=i, pady=(6, 0))
            self.passos.append((bola, rotulo))
        self.barra = ctk.CTkProgressBar(self.meio, height=4, corner_radius=2, progress_color=v.ACAO, fg_color=v.BORDA)
        self.barra.set(0)
        self.barra.pack(fill="x", padx=40, pady=(4, 0))
        self.frase = v.texto(self.meio, "Abrindo o GW...", 15, True, wraplength=540, anchor="center", justify="center")
        self.frase.pack(fill="x", padx=18, pady=(8, 18))
        self.b_detalhes = v.botao(j, "Ver detalhes", self.detalhes)
        self.b_detalhes.pack(anchor="w", padx=24, pady=(10, 0))
        self.pintar()

    def detalhes(self):
        aberto = bool(self.log.winfo_manager())
        self.b_detalhes.configure(text="Ver detalhes" if aberto else "Esconder detalhes")
        if aberto:
            self.log.pack_forget()
        else:
            self.log.pack(fill="both", expand=True, padx=24, pady=(10, 0))
            self.log.see("end")
        self.janela.geometry("640x530" if aberto else "640x800")

    def pintar(self, parou=False):
        """Feito: verde com certo. Agora: verde-azulado. Parou: vermelho. Falta: cinza."""
        v = self.v
        for i, (bola, rotulo) in enumerate(self.passos):
            feito, agora = i < self.atual, i == self.atual
            fundo, letra = v.TONS["verde"] if feito else v.TONS["vermelho"] if agora and parou else (v.ACAO, "#FFFFFF") if agora else v.TONS["cinza"]
            bola.configure(text="\u2713" if feito else "!" if agora and parou else str(i + 1), fg_color=fundo, text_color=letra)
            rotulo.configure(font=v.fonte(12, agora), text_color=v.TEXTO if feito or agora else v.SUAVE)
        if self.passos:  # a barra anda suave ate o passo atual
            self.barra.configure(progress_color=v.TONS["vermelho"][1] if parou else v.ACAO)
            v.deslizar(self.barra, min(1, self.atual / max(1, len(self.passos) - 1)))

    def acompanhar(self, linha):
        """Atualiza os passos e a frase com a linha que o programa escreveu."""
        limpa = linha.strip("* >")
        for i, (_, sinal) in enumerate(self.marcos):
            if sinal and i > self.atual and re.match(sinal, limpa):
                self.atual = i
        if "TUDO PRONTO" in linha:
            self.atual, self.recado = len(self.marcos), []
            limpa = "Tudo pronto: CT-e e MDF-e autorizados. Os PDFs estão na pasta da placa." if self.marcos is PASSOS else "Tudo pronto" + limpa.split("TUDO PRONTO", 1)[1]
        elif linha.startswith(("***", ">>>", "Não deu para continuar")):
            self.recado = [limpa]
            limpa = re.sub(r"^PAREI: ", "", limpa)
            limpa = limpa[:1].upper() + limpa[1:]
        elif self.recado and linha.startswith("  - "):  # a lista do que nao bateu, logo depois do aviso
            self.recado.append(limpa)
            if len(self.recado) > 5:
                return
            limpa = self.frase.cget("text") + "\n" + limpa
        else:
            if not limpa or self.recado and self.recado[0].startswith("PAREI") or re.match(SO_NOS_DETALHES, linha):
                return
            self.recado = []
            limpa = re.sub(r" salvo em .*", " salvo na pasta da placa.", limpa)
        self.dita = limpa
        self.frase.configure(text=limpa)
        self.pintar()

    def ler(self):
        for linha in self.proc.stdout:
            self.fila.put(linha.rstrip("\n"))
        self.proc.wait()
        self.fila.put(None)

    def poll(self):
        return self.returncode

    def responder(self, texto):
        try:
            self.proc.stdin.write(texto + "\n")
            self.proc.stdin.flush()
        except OSError:
            pass  # o programa ja terminou: o fim aparece em seguida

    def olhar(self):
        try:
            while self.returncode is None:
                linha = self.fila.get_nowait()
                if linha is None:
                    self.fim()
                elif linha.startswith(MARCA):
                    self.perguntar(**json.loads(linha[1:]))
                else:
                    self.escrever(linha)
                    if linha.startswith(">>>"):
                        self.chamar(linha.strip("> "))
        except queue.Empty:
            pass
        if self.returncode is None:
            self.janela.after(100, self.olhar)

    def escrever(self, linha, tag=None):
        linha = linha.rstrip()
        if not linha and not self.ultima:
            return
        contagem = r"Nota \d+ de \d+\.\.\."
        self.log.configure(state="normal")
        if re.fullmatch(contagem, linha) and re.fullmatch(contagem, self.ultima):
            self.log.delete("end-2l", "end-1c")  # a contagem anda na mesma linha
        if "TUDO PRONTO" in linha:
            linha, tag = linha.strip("* "), "resposta"
        tag = tag or ("aviso" if linha.startswith(("***", ">>>", "Não deu para continuar")) else None)
        self.log.insert("end", linha.strip("* >") + "\n" if tag == "aviso" else linha + "\n", tag)
        self.log.configure(state="disabled")
        self.log.see("end")
        self.ultima = linha
        if self.passos and tag != "resposta" or "TUDO PRONTO" in linha and self.passos:
            self.acompanhar(linha)

    def situacao(self, texto, tom):
        fundo, letra = self.v.TONS[tom]
        self.estado.configure(text=texto, fg_color=fundo, text_color=letra)

    def limpar(self):
        for w in self.baixo.winfo_children():
            w.destroy()

    def perguntar(self, texto, opcoes):
        v = self.v
        self.pergunta = {"opcoes": opcoes, "botoes": []}
        self.limpar()
        self.situacao("Ação necessária", "amarelo")
        self.chamar(texto)
        if self.passos and not (self.recado and self.recado[0].startswith("PAREI")):
            self.frase.configure(text="Aguardando sua resposta")
        elif self.passos:
            self.pintar(True)
        q = self.ctk.CTkFrame(self.baixo, fg_color=v.CARTAO, border_width=2, border_color=v.ACAO, corner_radius=12)
        q.pack(fill="x")
        v.texto(q, texto, 14, True, wraplength=540).pack(fill="x", padx=18, pady=(14, 10))
        if opcoes:
            for i, o in enumerate(opcoes):
                b = v.botao(q, o, lambda i=i, o=o: self.responde(str(i), o), principal=i == 0 and len(opcoes) < 3)
                b.pack(fill="x", padx=18, pady=(0, 8))
                self.pergunta["botoes"].append(b)
        else:
            campo = self.pergunta["campo"] = self.ctk.CTkEntry(q, height=36, font=v.fonte(14), fg_color=v.CAMPO, border_color=v.BORDA, text_color=v.TEXTO, border_width=1)
            campo.pack(fill="x", padx=18, pady=(0, 8))
            enviar = lambda e=None: self.responde(campo.get().strip(), campo.get().strip() or "(em branco)")
            campo.bind("<Return>", enviar)
            b = v.botao(q, "Continuar", enviar, principal=True)
            b.pack(anchor="e", padx=18, pady=(0, 8))
            self.pergunta["botoes"].append(b)
            campo.after(250, lambda: campo.winfo_exists() and campo.focus_set())
        self.ctk.CTkFrame(q, width=1, height=1, fg_color="transparent").pack(pady=(0, 8))
        self.pergunta["texto"] = texto
        # o navegador costuma estar por cima: a pergunta vem para a frente
        self.janela.deiconify()
        self.janela.attributes("-topmost", True)
        self.janela.lift()

    def responde(self, resposta, mostrar):
        if self.pergunta is None:
            return  # segundo clique: a resposta ja foi
        self.escrever("")
        antes = self.passos
        self.passos = []  # a pergunta respondida vai so para os detalhes
        self.escrever(self.pergunta["texto"])
        self.escrever("→ " + mostrar, "resposta")
        self.passos = antes
        if self.passos and not (self.recado and self.recado[0].startswith("PAREI")):
            self.frase.configure(text="Continuando...")
        self.pergunta = None
        self.janela.attributes("-topmost", False)
        self.limpar()
        self.situacao("Em andamento", "cinza")
        self.responder(resposta)

    def fim(self):
        self.returncode, self.pergunta = self.proc.returncode, None
        self.janela.attributes("-topmost", False)
        self.limpar()
        self.situacao(*(("Concluído", "verde") if self.returncode == 0 else ("Interrompido", "vermelho")))
        if self.passos:
            if self.dita:  # sem isto podia terminar em "Continuando..."
                self.frase.configure(text=self.dita)
            self.pintar(self.returncode != 0)
        self.v.botao(self.baixo, "Fechar", self.janela.destroy, principal=True).pack(side="right")

    def fechar(self):
        from tkinter import messagebox
        if self.returncode is not None:
            self.janela.destroy()
        elif self.pergunta is None:
            messagebox.showinfo("Ainda trabalhando", "Espere este passo terminar.\n\nSe o app pediu para fechar o navegador, feche a janela do GW que esta aqui fecha também.", parent=self.janela)
        elif messagebox.askyesno("Parar", "Parar por aqui?\n\nO que já foi transmitido continua valendo.", parent=self.janela) and self.pergunta:
            self.pergunta = None
            self.janela.attributes("-topmost", False)
            self.limpar()
            self.situacao("Interrompendo", "cinza")
            self.proc.stdin.close()  # a pergunta em aberto termina, e a emissao para sem enviar mais nada
