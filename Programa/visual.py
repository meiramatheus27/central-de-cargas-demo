"""Cores, letras e pecas visuais das janelas da Central. Cada cor e um par: (modo claro, modo escuro)."""
import time

import customtkinter as ctk

FUNDO, CARTAO, BORDA = ("#F1F4F3", "#14191B"), ("#FFFFFF", "#1E2528"), ("#DBE2E0", "#2E383B")
TEXTO, SUAVE = ("#16252A", "#E8EEEC"), ("#55666B", "#9FAEB2")
ACAO, ACAO_FORTE = ("#0B746F", "#12857F"), ("#095C58", "#0E6C67")
LATERAL, LATERAL_ITEM, LATERAL_TEXTO = ("#17343A", "#0E1315"), ("#26494F", "#1E2A2E"), "#DCE8E8"
CAMPO = ("#F7F9F8", "#171D1F")
TONS = {  # (fundo, letra)
    "verde": (("#DDF3E4", "#173A26"), ("#14633A", "#8FDDAE")), "amarelo": (("#FCEFC9", "#40330F"), ("#7A5200", "#F0CC74")),
    "vermelho": (("#FBE1DE", "#45201D"), ("#A12A1F", "#F3A79F")), "cinza": (("#E6ECEA", "#2A3437"), ("#465559", "#B7C4C7"))}
ICONES = "Segoe MDL2 Assets"
QUADRO = 16  # ms entre quadros das animacoes (cerca de 60 por segundo)
_animando = {}  # (peca, nome) -> id do after: uma animacao nova da mesma peca cancela a anterior


def fonte(tamanho=13, forte=False):
    return ("Segoe UI Semibold" if forte else "Segoe UI", tamanho)


def texto(pai, t="", tamanho=13, forte=False, cor=TEXTO, **k):
    return ctk.CTkLabel(pai, text=t, font=fonte(tamanho, forte), text_color=cor, **{"height": 0, "anchor": "w", "justify": "left", **k})


def botao(pai, t, acao, principal=False, **k):
    cores = {"fg_color": ACAO, "hover_color": ACAO_FORTE, "text_color": "#FFFFFF", "text_color_disabled": "#C9DAD8"} if principal else {
        "fg_color": CARTAO, "hover_color": TONS["cinza"][0], "text_color": TEXTO, "text_color_disabled": SUAVE, "border_width": 1, "border_color": BORDA}
    return ctk.CTkButton(pai, text=t, command=acao, font=fonte(14 if principal else 13, principal), corner_radius=8,
                         **{"height": 38 if principal else 34, "width": 8 * len(t) + 26, **cores, **k})


def cartao(pai):
    return ctk.CTkFrame(pai, fg_color=CARTAO, corner_radius=12, border_width=1, border_color=BORDA)


def ajuste(pai, titulo, ajuda="", largura=250):
    """Linha de uma janela de ajustes: nome (e explicacao curta) a esquerda, controle a direita. Devolve o lugar do controle.
    Uma linha fina separa da anterior."""
    if pai.winfo_children():
        ctk.CTkFrame(pai, height=2, corner_radius=0, fg_color=BORDA).pack(fill="x", padx=16)
    linha = ctk.CTkFrame(pai, fg_color="transparent")
    linha.pack(fill="x", padx=16, pady=12)
    direita = ctk.CTkFrame(linha, fg_color="transparent")
    direita.pack(side="right", padx=(24, 0))
    nomes = ctk.CTkFrame(linha, fg_color="transparent")
    nomes.pack(side="left")
    texto(nomes, titulo, 14, True, width=largura).pack(fill="x")
    if ajuda:
        texto(nomes, ajuda, 12, cor=SUAVE, wraplength=largura).pack(fill="x", pady=(2, 0))
    return direita


def lista(pai, opcoes, acao, **k):
    """Caixa de escolha que abre para baixo, sempre do mesmo tamanho."""
    return ctk.CTkOptionMenu(pai, values=opcoes, command=acao, font=fonte(13), dropdown_font=fonte(13), fg_color=CAMPO, text_color=TEXTO, button_color=BORDA, button_hover_color=TONS["cinza"][0],
                             dropdown_fg_color=CARTAO, dropdown_text_color=TEXTO, dropdown_hover_color=TONS["cinza"][0], dynamic_resizing=False, **{"height": 34, "width": 120, **k})


def escolha(pai, opcoes, acao=lambda nome: None):
    """Opcoes lado a lado, uma marcada. A marcada fica com letra branca. Use .get() e .escolher(opcao). acao: no clique da pessoa."""
    def pintar(escolhida):
        for nome, b in s._buttons_dict.items():
            b.configure(text_color="#FFFFFF" if nome == escolhida else TEXTO)

    def clicou(nome):
        pintar(nome)
        acao(nome)

    s = ctk.CTkSegmentedButton(pai, values=opcoes, height=36, font=fonte(13, True), fg_color=TONS["cinza"][0], unselected_color=TONS["cinza"][0],
                               unselected_hover_color=BORDA, selected_color=ACAO, selected_hover_color=ACAO_FORTE, text_color=TEXTO, command=clicou)
    for i in range(len(opcoes)):  # todas do mesmo tamanho
        s.grid_columnconfigure(i, weight=1, uniform="opcao")
    s.escolher = lambda nome: (s.set(nome), pintar(nome))
    return s


def etiqueta(pai, t, tom):
    fundo, letra = TONS[tom]
    return ctk.CTkLabel(pai, text=t, font=fonte(12, True), fg_color=fundo, text_color=letra, corner_radius=8, height=26, padx=8)


def placa(pai, t):
    """A placa do caminhao desenhada como placa Mercosul."""
    f = ctk.CTkFrame(pai, width=104, height=44, corner_radius=6, fg_color="#FFFFFF", border_width=1, border_color="#8B989B")
    f.pack_propagate(False)
    ctk.CTkFrame(f, height=9, corner_radius=0, fg_color="#0B3B94").pack(fill="x", padx=2, pady=(3, 0))
    ctk.CTkLabel(f, text=t, font=("Bahnschrift SemiBold", 18), text_color="#16252A", height=24).pack(expand=True)
    return f


def janela(raiz, titulo, solta=False):
    """Janela extra na frente da Central. solta: continua na tela mesmo com a Central minimizada."""
    j = ctk.CTkToplevel(raiz, fg_color=FUNDO)
    j.title(titulo)
    j.resizable(False, False)
    if not solta:
        j.transient(raiz)
    # o CustomTkinter esconde a janela para pintar a barra de titulo e as vezes nao a mostra de volta
    try:
        j.attributes("-alpha", 0.0)  # aparece aos poucos quando for mostrada
    except Exception:
        pass
    j.after(200, lambda: j.winfo_exists() and (j.deiconify(), j.lift(), j.focus_force(), surgir(j)))
    real, existe = j.destroy, j.winfo_exists

    def fechar():
        if existe() and not getattr(j, "fechando", False):
            j.fechando = True  # para o programa ela ja fechou: pode abrir outra igual enquanto esta some
            j.winfo_exists = lambda: False
            sumir(j, real)
    j.destroy = fechar  # some aos poucos em vez de sumir de uma vez
    return j


# ---------------------------------------------------------- animacoes
# Todas sao curtas (no maximo 0,4 s), com poucos quadros, e param sozinhas se a peca sumir. Nenhuma refaz a tela:
# so mudam uma cor, uma altura, um texto ou a transparencia da janela.

def cor(par):
    """A cor em uso agora (o par e claro/escuro)."""
    if isinstance(par, (tuple, list)):
        return par[1] if ctk.get_appearance_mode() == "Dark" else par[0]
    return par


def misturar(a, b, x):
    a, b = cor(a).lstrip("#"), cor(b).lstrip("#")
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) + (int(b[i:i + 2], 16) - int(a[i:i + 2], 16)) * x):02X}" for i in (0, 2, 4))


def suave(x):
    return 1 - (1 - x) ** 3  # comeca rapido e chega devagar


def animar(peca, nome, duracao, passo, fim=None):
    """Chama passo(x) com x de 0 a 1 durante 'duracao' ms. Cancela a animacao anterior de mesmo nome na mesma peca."""
    chave = (str(peca), nome)
    velho = _animando.pop(chave, None)
    if velho:
        try:
            peca.after_cancel(velho)
        except Exception:
            pass
    inicio = time.perf_counter()

    def anda():  # pelo relogio: num computador lento pula quadros, mas termina no tempo certo
        x = 1 if duracao <= 0 else min(1, (time.perf_counter() - inicio) * 1000 / duracao)
        try:
            if not int(peca.tk.call("winfo", "exists", peca._w)):  # a de verdade: a janela que esta sumindo ja diz que nao existe
                return
            passo(suave(x))
        except Exception:
            _animando.pop(chave, None)
            return
        if x < 1:
            _animando[chave] = peca.after(QUADRO, anda)
        else:
            _animando.pop(chave, None)
            if fim:
                fim()
    anda()


def surgir(j, duracao=160):
    try:
        j.attributes("-alpha", 0.0)
    except Exception:
        return
    animar(j, "alfa", duracao, lambda x: j.attributes("-alpha", x))


def sumir(j, destruir, duracao=120):
    """Some aos poucos e depois chama destruir(). Se algo falhar, destroi na hora."""
    try:
        if not j.winfo_viewable():
            raise RuntimeError
        animar(j, "alfa", duracao, lambda x: j.attributes("-alpha", 1 - x), destruir)
    except Exception:
        destruir()


def pulsar(rotulo, tom, fundo, periodo=1600):
    """Bolinha que acende e apaga devagar sem parar (Monitoramento ativo). Um configure a cada 80 ms: custo desprezivel.
    rotulo.tom muda a cor; rotulo.tom = None deixa parada."""
    rotulo.tom, rotulo.fundo, rotulo.fase = tom, fundo, 0

    def anda():
        try:
            if not rotulo.winfo_exists():
                return
            if rotulo.tom:
                import math
                rotulo.fase = (rotulo.fase + 80) % periodo
                x = (1 + math.cos(2 * math.pi * rotulo.fase / periodo)) / 2  # 1 aceso, 0 apagado
                rotulo.configure(text_color=misturar(rotulo.fundo, rotulo.tom, 0.25 + 0.75 * x))
        except Exception:
            return
        rotulo.after(80, anda)
    anda()


def piscar(peca, tom="verde", duracao=1200):
    """A borda acende na cor do tom e volta ao normal (carga que acabou de ficar pronta)."""
    forte, normal = TONS[tom][1], BORDA
    if not peca.winfo_viewable():
        return
    peca.piscando = True
    peca.configure(border_width=2)

    def acabou():
        peca.piscando = False
        peca.configure(border_width=1, border_color=normal)
    animar(peca, "borda", duracao, lambda x: peca.configure(border_color=misturar(forte, normal, x)), acabou)


def abrir_suave(peca, duracao=180):
    """A peca (ja com o conteudo) cresce de 0 ate a altura natural."""
    if not peca.winfo_toplevel().winfo_viewable():  # janela escondida: nao ha o que animar
        return
    peca.update_idletasks()
    alvo = peca.winfo_reqheight()
    if alvo <= 2:
        return
    peca.pack_propagate(False)
    peca.configure(height=1)
    animar(peca, "altura", duracao, lambda x: peca.configure(height=max(1, round(alvo * x))), lambda: peca.pack_propagate(True))


def contar(rotulo, valor, formato, duracao=350):
    """O numero do rotulo corre do valor anterior ate o novo. formato(numero) -> texto."""
    antes = getattr(rotulo, "valor", 0) or 0
    rotulo.valor = valor
    if valor is None or not rotulo.winfo_viewable() or valor == antes:
        animar(rotulo, "conta", 0, lambda x: None)  # cancela a anterior
        rotulo.configure(text=formato(valor))
        return
    animar(rotulo, "conta", duracao, lambda x: rotulo.configure(text=formato(antes + (valor - antes) * x if x < 1 else valor)))


def deslizar(barra, alvo, duracao=400):
    """Barra de progresso que anda suave ate 'alvo' (0 a 1)."""
    antes = barra.get()
    animar(barra, "barra", duracao, lambda x: barra.set(antes + (alvo - antes) * x))


def destacar_ao_passar(peca, partes=(), cor_passando=None, cor_normal=None, ativo=lambda: True):
    """Borda mais forte com o mouse em cima. Olha onde o mouse esta para nao piscar ao passar de uma parte para outra."""
    cor_passando, cor_normal = cor_passando or SUAVE, cor_normal or BORDA

    def dentro():
        x, y = peca.winfo_pointerxy()
        return peca.winfo_rootx() <= x < peca.winfo_rootx() + peca.winfo_width() and peca.winfo_rooty() <= y < peca.winfo_rooty() + peca.winfo_height()

    def entrou(e):
        if ativo():
            animar(peca, "borda", 120, lambda x: peca.configure(border_color=misturar(cor_normal, cor_passando, x)))

    def saiu(e):
        if ativo() and not dentro():
            animar(peca, "borda", 160, lambda x: peca.configure(border_color=misturar(cor_passando, cor_normal, x)))
    for w in (peca, *partes):
        w.bind("<Enter>", entrou, add="+")
        w.bind("<Leave>", saiu, add="+")
    return entrou, saiu
