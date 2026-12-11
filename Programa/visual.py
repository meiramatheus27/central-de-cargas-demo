"""Cores, letras e pecas visuais das janelas da Central. Cada cor e um par: (modo claro, modo escuro)."""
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


def fonte(tamanho=13, forte=False):
    return ("Segoe UI Semibold" if forte else "Segoe UI", tamanho)


def texto(pai, t="", tamanho=13, forte=False, cor=TEXTO, **k):
    return ctk.CTkLabel(pai, text=t, font=fonte(tamanho, forte), text_color=cor, **{"height": 0, "anchor": "w", "justify": "left", **k})


def botao(pai, t, acao, principal=False, **k):
    cores = {"fg_color": ACAO, "hover_color": ACAO_FORTE, "text_color": "#FFFFFF", "text_color_disabled": "#C9DAD8"} if principal else {
        "fg_color": CARTAO, "hover_color": TONS["cinza"][0], "text_color": TEXTO, "text_color_disabled": SUAVE, "border_width": 1, "border_color": BORDA}
    return ctk.CTkButton(pai, text=t, command=acao, font=fonte(14 if principal else 13, principal), corner_radius=8,
                         **{"height": 38 if principal else 34, "width": 8 * len(t) + 26, **cores, **k})


def escolha(pai, opcoes):
    """Opcoes lado a lado, uma marcada. A marcada fica com letra branca. Use .get() e .escolher(opcao)."""
    def pintar(escolhida):
        for nome, b in s._buttons_dict.items():
            b.configure(text_color="#FFFFFF" if nome == escolhida else TEXTO)

    s = ctk.CTkSegmentedButton(pai, values=opcoes, height=36, font=fonte(13, True), fg_color=TONS["cinza"][0], unselected_color=TONS["cinza"][0],
                               unselected_hover_color=BORDA, selected_color=ACAO, selected_hover_color=ACAO_FORTE, text_color=TEXTO, command=pintar)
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
    j.after(200, lambda: j.winfo_exists() and (j.deiconify(), j.lift(), j.focus_force()))
    return j
