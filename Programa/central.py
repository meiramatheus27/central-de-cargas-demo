"""Central de Cargas: uma janela so para vigiar, baixar a nota que falta, conferir e emitir CT-e e MDF-e.

Com a emissao automatica ligada (vigia.json, "emissao_automatica"), a carga liberada comeca sozinha, uma por vez e UMA vez so:
se parar, e da pessoa. Baixar no Meu Danfe continua com a pessoa.
"""
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tkinter import messagebox

try:
    import customtkinter as ctk
except ImportError:  # computador novo, sem a biblioteca do visual
    messagebox.showerror("Central de Cargas", "Falta instalar o visual da Central. No PowerShell:\n\npy -m pip install customtkinter")
    raise

import atualizar
import avisos
import cofre
import complementar
import computador
import conversa
import dacte
import danfe
import emitir
import energia
import frota
import gw
import historico
import pacote
import relatorio
import saude
import seca
import versao
import vigia
import visual as v
import whatsapp
import zap
import correio
import encerrar_gw

PROGRAMA = Path(__file__).resolve().parent
# situacao -> cor da etiqueta, na ordem em que aparecem na lista
TONS = {"cancelada": "vermelho", "parada": "vermelho", "pronta": "verde", "baixar": "amarelo", "aguarde": "cinza", "lendo": "cinza", "frete": "vermelho", "semxml": "vermelho", "feita": "verde"}
ORDEM = list(TONS)
COMPLEMENTAR = "complementar"
OLHAR_SEFAZ = 300  # segundos entre uma olhada e outra no portal da SEFAZ
PARADO = 120  # segundos parado esperando a pessoa antes de chamar no celular
RETOMAR = 2  # minutos ate a Central continuar sozinha a emissao interrompida sem motivo conhecido depois do CT-e (uma vez so)
LEMBRAR, LEMBRETES = 900, 3  # continua parado: chama de novo a cada 15 minutos, ate 3 vezes (16/12/2026: a 0000 esperou o XML 50 minutos com um aviso so)
FALHA_REINICIAR, FALHA_AVISAR = 1800, 3600  # segundos com uma conta do Fast Delivery falhando: reinicia o monitoramento; avisa no celular
PRESO_ABRINDO, PRESO_LENDO = 480, 1500  # segundos sem leitura completa com o vigia aberto: na primeira (8 min) e depois (25 min; le de 10 em 10)
PRONTO, CHAMANDO = "tada.wav", "Windows Exclamation.wav"  # sons dos avisos
ADIANTAR = 15  # minutos antes da liberacao em que o XML principal que falta ja e pedido (pedido do usuario em 12/12/2026)
ESPERA_CANCELAR = 10 * 60  # segundos: a carga tem que continuar cancelada na leitura seguinte antes de cancelar no GW
DE_NOVO_GW, VEZES_GW = 10, 12  # "Vedado cancelamento se existir MDF-e autorizado": tenta de novo a cada 10 minutos, ate 2 horas
ENCERRAR = 3 * 3600  # segundos entre tentativas de encerrar os MDF-es abertos ha 5 dias ou mais
CORREIO = 30 * 60  # segundos entre procuras de CT-e cancelado ainda sem e-mail (abre o GW: nao pode ser toda hora)
REPETIR = (2, 5, 10)  # minutos ate cada nova tentativa de envio ao WhatsApp nao confirmado (pedido do usuario em 13/12/2026: 3 vezes)
FALTAR = 10  # quantos XMLs podem faltar na emissao automatica, se a pessoa nao mudar
ABAS = ("Emissão automática", "WhatsApp", "Avisos", "Cópia de segurança", "Contas")  # abas de Configuracoes
OUVIR = 60  # segundos entre uma olhada e outra nos botoes apertados no celular (Pausar emissoes)
ACORDADO = {"sim": False}  # o Windows aceitou nao entrar em modo de espera sozinho enquanto a Central estiver aberta


def manter_acordado():
    """Pedido do usuario em 15/12/2026: sem modo de espera por tempo parado enquanto a Central estiver aberta (o acesso remoto pelo celular
    precisa do notebook acordado). Fechar a tampa continua suspendendo. A tela pode apagar e bloquear. Vale ate o programa fechar."""
    try:
        ACORDADO["sim"] = bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001))  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    except (AttributeError, OSError):
        ACORDADO["sim"] = False


# ------------------------------------------------------------------ regras
def notas_principais(base, numero):
    """As notas do CNPJ que tem mais notas, da maior para a menor: do XML de uma delas saem o produto e o NCM do CT-e."""
    grupos = {}
    for n in vigia.ler_json(vigia.pasta_cargas(base) / f"{numero}.json", {}).get("notas", []):
        grupos.setdefault(n["chave"][6:20], []).append(n)
    return sorted(max(grupos.values(), key=lambda g: (len(g), sum(Decimal(n["valor"]) for n in g)), default=[]), key=lambda n: -Decimal(n["valor"]))


def emissao(base, numero):
    """Em que passo a emissao automatica desta carga esta (escrito pelo emitir.py)."""
    return vigia.ler_json(base / "Programa" / "emissao" / f"{numero}.json", {})


def limite_xml(base):
    """Quantos XMLs podem faltar para emitir sozinha, ou None com a emissao automatica desligada."""
    cfg = vigia.ler_json(base / "Programa" / "vigia.json", {})
    return int(cfg.get("max_xml_faltando", FALTAR)) if cfg.get("emissao_automatica") else None


def pausada(base):
    """Hora em que a pessoa pausou as emissoes, ou "" """
    return vigia.ler_json(base / "Programa" / "vigia.json", {}).get("pausada", "")


def na_frente():
    """Uma janela da Central e a que a pessoa esta usando agora?"""
    u, dono = ctypes.windll.user32, ctypes.c_ulong()
    u.GetWindowThreadProcessId(ctypes.c_void_p(u.GetForegroundWindow()), ctypes.byref(dono))
    return dono.value == os.getpid()


_xmls = {}  # (arquivo, hora da gravacao) -> o que o gw.do_xml leu: a lista e refeita a cada poucos segundos


def ler_xml(pasta, chave):
    x = pasta / f"{chave}.xml"
    try:
        chave_cache = (str(x), x.stat().st_mtime)
    except OSError:
        return {}
    if chave_cache not in _xmls:
        _xmls[chave_cache] = gw.do_xml(pasta, chave)
    return _xmls[chave_cache]


MARGEM = Decimal("1.25")  # o valor da nota (vNF) pode ser menor que a soma dos produtos (desconto): folga para as notas sem XML


def produto_garantido(base, c, notas, faltam):
    """O XML da maior nota falta, mas os que chegaram ja decidem o produto principal (pedido do usuario em 18/12/2026):
    o produto que lidera passa o segundo por mais do que todas as notas sem XML juntas (com folga), entao nenhum XML que chegue depois muda o resultado.
    Assim a emissao sozinha nao espera o XML da maior, e o CT-e sai com o mesmo produto que sairia com todos os XMLs."""
    pasta = base / c["Empresa"] / c["Placa"] / f"Carga {c['Carga']}"
    soma, sem = {}, Decimal(0)
    for n in notas:
        x = {} if n["chave"] in faltam else ler_xml(pasta, n["chave"])
        if not x.get("itens"):
            sem += Decimal(n["valor"])
            continue
        for i in [i for i in x["itens"] if i["cfop"][1:] not in gw.VASILHAME] or x["itens"]:
            soma[i["nome"], i["ncm"]] = soma.get((i["nome"], i["ncm"]), 0) + i["valor"]
    if not soma:
        return False
    lider, segundo = (sorted(soma.values(), reverse=True) + [0])[:2]
    return lider - segundo > sem * MARGEM


def situacao(c, base, feitas, agora=None, limite=None):
    """(codigo, texto, chave da nota a baixar ou None) de uma carga do resumo."""
    numero = str(c["Carga"])
    e = emissao(base, numero)
    if numero in feitas or e.get("etapa") == "pronto":
        return "feita", "CT-e e MDF-e emitidos" if e.get("etapa") == "pronto" else "CT-e emitido", None
    if e.get("sefaz"):
        return "parada", "Emissões pausadas" if pausada(base) else "Aguardando SEFAZ", None
    if e.get("pedido") or e.get("etapa") not in (None, "cte"):
        return "parada", "Emissão incompleta", None
    if e.get("auto") and e.get("aviso"):
        return "parada", "Ação necessária", None
    notas = notas_principais(base, numero)
    if not notas:
        return "lendo", "Processando notas", None
    # com a pessoa clicando basta um XML. Sozinha, so com o da maior nota: e dela que sai o produto (pedido do usuario em 10/12/2026)
    faltam = {n["chave"] for n in notas} & set(c.get("Faltam") or [])
    maior = notas[0]["chave"]
    # sem_maior: a pessoa mandou emitir sem o XML da maior pelo celular (botao Emitir sem o XML, 18/12/2026)
    falta = maior if len(faltam) == len(notas) or limite is not None and maior in faltam and not e.get("sem_maior") and not produto_garantido(base, c, notas, faltam) else None
    pedido = f"XML da nota {notas[0]['numero']} pendente" if falta else ""
    if c["Frete"] == "VERIFICAR":
        return "frete", vigia.sem_frete(c)[0] or "Frete a verificar", falta
    hora = vigia.liberada_as(base, numero)
    if hora > (agora or datetime.now()):
        return "aguarde", f"Liberação às {hora:%H:%M}" + (f"  •  {pedido}" if falta else ""), falta
    if limite is not None and len(faltam) > limite:
        return "baixar", f"{len(faltam)} XMLs pendentes", falta
    return ("baixar", pedido, falta) if falta else ("pronta", "Pronta para emitir", None)


def pedido_de_xml(c):
    """'Por favor enviar os XMLs do BDV 100001 Loja A/Loja B' (modelo do usuario, 11/12/2026)."""
    nome = lambda t: " ".join(p.lower() if i and p in ("DE", "DA", "DO", "DAS", "DOS", "E") else p.capitalize() for i, p in enumerate(t.split()))
    return f"Por favor enviar os XMLs do BDV {c['Carga']} {'/'.join(map(nome, c['Lojas']))}".strip()


def pedido_da_maior(base, c):
    """O mesmo pedido, quando o Fast Delivery mostra as notas e falta o XML da maior: diz tambem qual e a nota que a emissao espera."""
    n, notas = str(c["Carga"]), vigia.ler_json(vigia.pasta_cargas(base) / f"{c['Carga']}.json", {}).get("notas", [])
    lojas = list(dict.fromkeys(x["nome_loja"] for x in notas if x.get("nome_loja")))
    principal = notas_principais(base, n)[0]["numero"]
    if len(c.get("Faltam") or []) == 1:
        return pedido_de_xml({"Carga": n, "Lojas": lojas}).replace("os XMLs do", f"o XML da nota {principal} do", 1)
    return pedido_de_xml({"Carga": n, "Lojas": lojas}) + f". A nota {principal} é a mais urgente."


def ler_feitas(base):
    arq = base / "Programa" / "emitidas.txt"
    return set(arq.read_text(encoding="utf-8-sig").split()) if arq.exists() else set()


def gravar_feitas(base, numeros):
    vigia.gravar(base / "Programa" / "emitidas.txt", "".join(f"{n}\n" for n in sorted(numeros)))


def arquivo_desfazer(base):
    """Cargas canceladas no Fast Delivery depois de emitidas: {carga: dados, "em": quando, "resolvida": quando}."""
    return base / "Programa" / "canceladas_emitidas.json"


def chaves_da_carga(base, n):
    arq = vigia.pasta_cargas(base) / f"{n}.txt"
    return re.findall(r"(?m)^\d{44}$", arq.read_text(encoding="utf-8-sig")) if arq.exists() else []


def dados_da_cancelada(base, n, c, r):
    """Placa, motorista e empresa: do historico, do resumo ou, com a Central recem-aberta, do cadastro."""
    if not r and not c:
        arq = vigia.pasta_cargas(base) / f"{n}.txt"
        x = dict(re.findall(r"(?m)^(\w+)=(.*)$", arq.read_text(encoding="utf-8-sig"))) if arq.exists() else {}
        c = {"Placa": x.get("placa", "").strip(), "Motorista": x.get("motorista", "").strip(), "Empresa": ""}
        cad = vigia.cadastro(base, "placas.csv")
        if cad.exists():
            c["Empresa"] = next((l.split(";")[1].strip() for l in cad.read_text(encoding="utf-8-sig").splitlines() if l.split(";")[0].strip().upper() == c["Placa"]), "")
    r = r or {"placa": c["Placa"], "motorista": c["Motorista"], "empresa": c["Empresa"], "frete": c.get("Frete", "")}
    return {**{k: r.get(k, "") for k in ("placa", "motorista", "empresa", "frete", "cte", "mdfe", "cte_em", "mdfe_em")}, "chaves": chaves_da_carga(base, n)}


# ------------------------------------------------------------------ janela
class Central:
    def __init__(self, raiz, base, baixados, conferir=None, vigia_ligado=None, ligar_vigia=None):
        self.raiz, self.base, self.baixados = raiz, base, baixados
        self.conferir_fn = conferir or (lambda: vigia.conferir(base))
        self.vigia_ligado = vigia_ligado or (lambda: vigia.ligado(vigia.TRAVA))
        self.ligar_fn = ligar_vigia or self._ligar_vigia
        self.resumo, self.linhas, self.tentadas = [], {}, set()
        self.conferindo, self.resultado, self.gw, self.todos, self.aviso = False, None, None, None, ""
        self.j_contas, self.j_compl, self.j_auto, self.j_copia, self.j_danfe, self.j_config = None, None, None, None, None, None
        self.j_saude, self.ouvi, self.ouvido = None, 0, None  # ouvido: botoes do celular que chegaram e ainda nao foram vistos
        self.desfazer = vigia.ler_json(arquivo_desfazer(base), {})
        # SEFAZ no portal nacional: estado, desde, visto, svc (contingencia) e falhou (hora em que o site nao abriu)
        self.portal = vigia.ler_json(base / "Programa" / "sefaz.json", {})
        if self.portal.get("visto", "") < emitir.daqui_a(-30):
            self.portal = {}  # faz tempo: nao da para dizer desde quando
        self.lido, self.olhei, self.olhou = None, 0, False  # leitura que chegou, hora da ultima, e se ja houve alguma
        self.todas, self.auto = {}, False  # auto: a emissao em andamento comecou sozinha
        self.pagina, self.sel, self.cliquei = "cargas", None, 0
        self.sinal_em = 0  # quando dar o proximo sinal de vida
        self.parado, self.chamei, self.lembrei = {}, set(), {}  # o que espera a pessoa e desde quando; o que ja foi para o celular; [lembretes, hora do ultimo]
        self.cartoes, self.acoes, self.ordem, self.detalhe = {}, {}, [], ""
        self.codigos, self.abrindo, self.fila_da_vez = {}, None, None  # situacao anterior de cada carga (para piscar a que ficou pronta); cartao que acabou de ser aberto  # cartoes: carga -> (quadro, o que ele mostra)
        self.coladas = []  # cargas coladas no WhatsApp, avisadas pelo whatsapp.py
        self.hist = historico.ler(base)  # tudo o que ja foi emitido
        self.zap, self.ensaio, self.j_avisos, self.j_zap, self.alertei, self.copiei = None, None, None, None, 0, None
        self.correio, self.correio_em, self.correio_erro, self.cancelando, self.correio_dia, self.correio_modo = None, 0, "", None, "", ""
        self.encerrar_em = 0
        self.de_novo = False  # pediram outra conferencia enquanto uma rodava (ex.: carga seca marcada)
        self.falha_desde, self.reiniciei_falha = None, 0  # desde quando alguma conta do Fast Delivery so falha; quando o monitoramento foi reiniciado por isso
        self.vigia_desde, self.passo = None, time.time()  # desde quando a Central ve o vigia aberto; ultima volta (para notar o modo de espera)
        self.versao_em, self.versao_nova = time.time(), None  # atualizacao automatica: quando conferiu o pacote, e o que achou
        self.atualizando, self.numero_novo = 0, ""  # hora do clique em Atualizar versao, e o numero que esta no pacote
        self.de_verdade = Path(base).resolve() == PROGRAMA.parent.resolve()  # correio/cancelar/encerrar usam a pasta deles: so a Central de verdade chama (os testes usam outra base)
        self.energia, self.olhar_energia = energia.Vigia(), self.de_verdade  # tomada e bateria do notebook (os testes ligam o olhar_energia)
        self.retomar_zap()
        self.caiu, self.religadas = None, []  # quando o vigia caiu e quando foi religado
        self.desde, self.outro, self.bati = time.time(), None, 0  # Central ligada em outro computador (computador.py)
        self.ver_outro()
        self.desenhar()
        self.conferir()
        if not self.outro and not self.vigia_ligado():
            self.ligar_fn()
        self.ciclo()

    def ver_outro(self):
        """A cada minuto: renova o sinal deste computador e ve se a Central esta ligada em outro desde antes."""
        if time.time() - self.bati < computador.RENOVAR:
            return
        self.bati, antes = time.time(), self.outro
        try:
            self.outro = computador.bater(self.base, self.desde)
        except OSError:
            return  # OneDrive fora agora: fica como estava
        if self.outro and not antes:
            vigia.registrar(self.base, f"Central em espera: a Central de {self.outro} está ativa e ligou antes desta.")  # 16/12/2026: sem isto nao se soube por que o monitoramento parou as 12:05
            if self.vigia_ligado():
                (self.base / "Programa" / vigia.PARAR).touch()
            if hasattr(self, "luz"):
                vigia.avisar("Central em espera", f"A Central está ativa em {self.outro}. Monitoramento e emissões em espera neste computador.", CHAMANDO)
        elif antes and not self.outro:
            vigia.registrar(self.base, f"A Central de {antes} foi fechada ou parou de responder: esta voltou a ficar ativa.")
            self.aviso = f"A Central em {antes} foi fechada. Monitoramento ativado neste computador."
            if not self.vigia_ligado():
                self.ligar_fn()

    def ver_versao(self):
        """De 10 em 10 minutos ve se o pacote tem programa mais novo. Em espera (outro computador emitindo), troca e reabre.
        Ativa, mostra o botao Atualizar versao (pedido do usuario em 30/12/2026) e troca depois do clique, com o monitoramento parado."""
        if self.atualizando:
            if not self.vigia_ligado() and not self.ocupada():
                self.trocar_versao()
            elif time.time() - self.atualizando > 180:
                self.atualizando, self.aviso = 0, "Não foi possível atualizar agora. Tente novamente."
            return
        if self.versao_nova and self.outro:
            self.trocar_versao()
            return
        if not self.de_verdade or self.versao_em == -1 or time.time() - self.versao_em < atualizar.CONFERIR:
            return
        self.versao_em = -1  # conferindo agora

        def conferir():
            try:
                pasta = pacote.destino(self.base)
                m = atualizar.nova(self.base, pasta / "arquivos.zip") if pasta else None
                self.numero_novo = atualizar.numero(pasta / "arquivos.zip") if m else ""
                self.versao_nova = (pasta / "arquivos.zip", m) if m else None
            except OSError:
                pass  # OneDrive fora agora: confere na proxima vez
            self.versao_em = time.time()

        threading.Thread(target=conferir, daemon=True).start()

    def trocar_versao(self):
        zip_, m = self.versao_nova
        self.versao_nova, self.atualizando = None, 0
        try:
            mudou = atualizar.aplicar(self.base, zip_, m)
        except (OSError, ValueError, KeyError) as e:
            vigia.registrar(self.base, f"Atualização automática não aplicada: {e}")
            self.aviso = "Não foi possível atualizar agora. Nova tentativa em 10 minutos."
            if not self.outro and not self.vigia_ligado():
                self.ligar_fn()
            return
        vigia.registrar(self.base, f"Programa atualizado pelo pacote ({len(mudou)} arquivos). Reabrindo a Central.")
        atualizar.reabrir(self.base)
        self.raiz.destroy()

    def ocupada(self):
        """Algo conversando com o GW, o WhatsApp ou o e-mail: trocar o programa agora cortaria no meio."""
        return any(x is not None for x in (self.gw, self.correio, self.cancelando, self.zap, self.ensaio))

    def pedir_versao(self):
        if self.ocupada():
            messagebox.showinfo("Atualizar versão", "Aguarde a emissão ou o envio em andamento terminar.", parent=self.raiz)
            return
        self.atualizando, self.aviso = time.time(), "Atualizando a versão..."
        if self.vigia_ligado():
            (self.base / "Programa" / vigia.PARAR).touch()

    def mostrar_versao(self):
        """O botao so aparece com versao nova e esta Central ativa (em espera ela se atualiza sozinha)."""
        if self.versao_nova and not self.outro:
            self.b_versao.configure(text=f"Atualizar versão {self.numero_novo}".strip())
            if not self.b_versao.winfo_manager():
                self.b_versao.pack(side="bottom", fill="x", padx=14)
        elif self.b_versao.winfo_manager():
            self.b_versao.pack_forget()

    def desenhar(self):
        r = self.raiz
        r.title("Central de Cargas")
        r.geometry("1120x700")
        r.minsize(1000, 640)
        r.configure(fg_color=v.FUNDO)
        self.desenhar_lateral()
        meio = ctk.CTkFrame(r, fg_color="transparent")
        meio.pack(side="left", fill="both", expand=True, padx=24, pady=(20, 12))

        topo = ctk.CTkFrame(meio, fg_color="transparent")
        topo.pack(fill="x")
        self.titulo = v.texto(topo, "Cargas para emitir", 24, True)
        self.titulo.pack(side="left")
        self.b_vigia = v.botao(topo, "Atualizar", self.verificar_agora)
        self.b_vigia.pack(side="right")
        self.b_pausa = v.botao(topo, "Pausar emissões", self.pausar)
        self.b_pausa.pack(side="right", padx=(0, 8))

        self.faixas = ctk.CTkFrame(meio, fg_color="transparent")  # monitoramento sempre; SEFAZ e lembretes so quando tiverem o que dizer (15/12/2026)
        self.faixas.pack(fill="x", pady=(12, 0))
        self.faixas.columnconfigure(0, weight=1)
        self.faixa = ctk.CTkFrame(self.faixas, corner_radius=8)
        self.faixa.grid(row=0, column=0, sticky="ew")
        self.ponto = ctk.CTkLabel(self.faixa, text="\u25CF", font=v.fonte(13), width=12, height=0)
        self.ponto.pack(side="left", padx=(14, 0), pady=9)
        v.pulsar(self.ponto, None, v.TONS["verde"][0])
        self.luz = v.texto(self.faixa, "", 13, True, wraplength=620)
        self.luz.pack(side="left", padx=(8, 14), pady=9)
        self.b_login = v.botao(self.faixa, "Abrir Contas", lambda: self.configuracoes("Contas"), height=28)

        self.faixa_sefaz = ctk.CTkFrame(self.faixas, corner_radius=8)
        self.luz_sefaz = v.texto(self.faixa_sefaz, "", 13, True, wraplength=640)
        self.luz_sefaz.pack(side="left", padx=14, pady=9)
        v.botao(self.faixa_sefaz, "Ver no site", lambda: webbrowser.open(emitir.PORTAL), height=28).pack(side="right", padx=8)

        self.faixa_alerta = ctk.CTkFrame(self.faixas, corner_radius=8, fg_color=v.TONS["amarelo"][0])
        self.luz_alerta = v.texto(self.faixa_alerta, "", 13, True, cor=v.TONS["amarelo"][1], wraplength=760)
        self.luz_alerta.pack(side="left", padx=14, pady=9)
        self.busca = ctk.CTkEntry(meio, height=36, font=v.fonte(14), placeholder_text="Buscar por placa, motorista, carga, loja, CT-e ou MDF-e", fg_color=v.CARTAO, border_color=v.BORDA,
                                  text_color=v.TEXTO, placeholder_text_color=v.SUAVE, border_width=1)
        self.busca.bind("<KeyRelease>", lambda e: self.atualizar())

        self.contadores = ctk.CTkFrame(meio, fg_color="transparent")
        self.contadores.pack(fill="x", pady=(12, 4))
        self.numeros = {}
        for i, (nome, codigos) in enumerate((("Prontas", ("pronta",)), ("XML pendente", ("baixar",)), ("Aguardando", ("aguarde", "lendo")), ("Requerem atenção", ("parada", "frete", "semxml", "cancelada")))):
            self.contadores.columnconfigure(i, weight=1, uniform="c")
            q = ctk.CTkFrame(self.contadores, fg_color=v.CARTAO, border_width=1, border_color=v.BORDA, corner_radius=10)
            q.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            n = v.texto(q, "0", 26, True)
            n.pack(side="left", padx=(16, 10), pady=8)
            v.texto(q, nome, 13, cor=v.SUAVE).pack(side="left")
            self.numeros[codigos] = n

        self.recado = v.texto(meio, "", 12, cor=v.SUAVE)
        self.recado.pack(side="bottom", fill="x", pady=(8, 0))
        self.lista = ctk.CTkScrollableFrame(meio, fg_color="transparent", corner_radius=0, scrollbar_button_color=v.BORDA, scrollbar_button_hover_color=v.SUAVE)
        self.lista.pack(fill="both", expand=True, pady=(8, 0))
        self.frota = frota.Tela(meio, r, self.base, self.frota_mudou, self.placa_seca)
        self.relatorio = relatorio.Tela(meio, self.base)
        self.vazio = v.texto(self.lista, "", 14, cor=v.SUAVE, anchor="center", justify="center", wraplength=560)
        r.protocol("WM_DELETE_WINDOW", self.fechar)

    def desenhar_lateral(self):
        lado = ctk.CTkFrame(self.raiz, width=224, corner_radius=0, fg_color=v.LATERAL)
        lado.pack(side="left", fill="y")
        lado.pack_propagate(False)
        v.texto(lado, "Central de Cargas", 17, True, cor="#FFFFFF").pack(fill="x", padx=18, pady=(22, 20))
        self.menu = {}
        for nome, icone, rotulo, acao in (("cargas", "\uE7B8", "Cargas", lambda: self.ir("cargas")), ("emitidas", "\uE73E", "Emitidas", lambda: self.ir("emitidas")),
                                          ("compl", "\uE710", "CT-e complementar", self.complementar), (None,) * 4,
                                          ("frota", "\uE77B", "Caminhões e motoristas", lambda: self.ir("frota")),
                                          ("relatorio", "\uE9D2", "Relatórios", lambda: self.ir("relatorio")), ("saude", "\uE95E", "Saúde da Central", self.abrir_saude),
                                          ("config", "\uE713", "Configurações", self.configuracoes)):
            if not nome:
                ctk.CTkFrame(lado, height=1, fg_color=v.LATERAL_ITEM).pack(fill="x", padx=18, pady=12)
                continue
            q = ctk.CTkFrame(lado, height=38, corner_radius=8, fg_color="transparent", cursor="hand2")
            q.pack(fill="x", padx=10, pady=1)
            q.pack_propagate(False)
            ctk.CTkLabel(q, text=icone, font=(v.ICONES, 15), text_color=v.LATERAL_TEXTO, width=22).pack(side="left", padx=(10, 8))
            t = v.texto(q, rotulo, 13, cor=v.LATERAL_TEXTO)
            t.pack(side="left")
            if nome == "emitidas":
                self.t_emitidas = t
            for w in (q, *q.winfo_children()):
                w.bind("<Button-1>", lambda e, a=acao: a())
                w.bind("<Enter>", lambda e, q=q, n=nome: n != self.pagina and v.animar(q, "fundo", 120, lambda x, q=q: q.configure(fg_color=v.misturar(v.LATERAL, v.LATERAL_ITEM, x))))
                w.bind("<Leave>", lambda e, q=q, n=nome: n != self.pagina and v.animar(q, "fundo", 160, lambda x, q=q: q.configure(fg_color=v.misturar(v.LATERAL_ITEM, v.LATERAL, x)),
                                                                                    lambda q=q, n=n: q.configure(fg_color=v.LATERAL_ITEM if n == self.pagina else "transparent")))
            self.menu[nome] = q
        self.menu["cargas"].configure(fg_color=v.LATERAL_ITEM)
        v.texto(lado, f"Versão {versao.VERSAO}", 11, cor=v.LATERAL_TEXTO).pack(side="bottom", anchor="w", padx=18, pady=(0, 12))
        self.escuro = ctk.CTkSwitch(lado, text="Modo escuro", command=self.trocar_tema, font=v.fonte(12), text_color=v.LATERAL_TEXTO, progress_color=v.ACAO)
        self.escuro.pack(side="bottom", anchor="w", padx=18, pady=(12, 8))
        self.b_versao = v.botao(lado, "Atualizar versão", self.pedir_versao)
        if ctk.get_appearance_mode() == "Dark":
            self.escuro.select()

    def trocar_tema(self):
        tema = "dark" if self.escuro.get() else "light"
        ctk.set_appearance_mode(tema)
        vigia.gravar(self.base / "Programa" / "visual.json", f'{{"tema": "{tema}"}}')

    def ir(self, pagina):
        self.pagina, self.sel = pagina, None
        for nome, q in self.menu.items():
            q.configure(fg_color=v.LATERAL_ITEM if nome == pagina else "transparent")
        self.titulo.configure(text={"cargas": "Cargas para emitir", "emitidas": "Cargas emitidas", "frota": "Caminhões e motoristas", "relatorio": "Relatórios"}[pagina])
        for peca in (self.busca, self.contadores, self.lista, self.frota.quadro, self.relatorio.quadro):
            peca.pack_forget()
        if pagina == "frota":
            self.frota.mostrar()
            self.frota.quadro.pack(fill="both", expand=True, pady=(14, 0))
        elif pagina == "relatorio":
            self.relatorio.mostrar()
            self.relatorio.quadro.pack(fill="both", expand=True, pady=(14, 0))
        else:
            if pagina == "cargas":
                self.contadores.pack(fill="x", pady=(12, 4), after=self.faixas)
            else:
                self.busca.pack(fill="x", pady=(12, 0))
            self.lista.pack(fill="both", expand=True, pady=(8, 0))
        self.atualizar()

    def placa_seca(self, placa, sim):
        self.aviso = f"{placa}: a próxima carga usará o frete de carga seca." if sim else f"{placa}: carga seca cancelada."
        if not sim:  # a carga que ja pegou a marca e ainda nao tem CT-e volta a ser fria
            for c in self.resumo:
                if c.get("Placa") == placa and c.get("Seca") and not emissao(self.base, c["Carga"]).get("cte"):
                    seca.marcar_carga(self.base, c["Carga"], False)
        self.conferir()
        self.atualizar()

    def frota_mudou(self):
        self.aviso = "Caminhões e motoristas: lista salva."
        self.conferir()  # empresa e cavalo das cargas podem ter mudado
        self.atualizar()

    def avisar(self, titulo, texto, som, celular):
        vigia.avisar(titulo, texto, som)
        avisos.celular(self.base, celular, som == CHAMANDO)

    def precisa(self):
        """{chave: frase} do que esta parado esperando a pessoa e nao tem outro aviso no celular."""
        r, auto = {}, limite_xml(self.base) is not None
        if self.falha_desde and time.time() - self.falha_desde >= FALHA_AVISAR and self.vigia_ligado():
            r["leitura"] = f"Fast Delivery sem leitura em uma das contas desde {datetime.fromtimestamp(self.falha_desde):%H:%M}. Novas cargas podem não aparecer."
        if self.vigia_ligado() and vigia.ler_json(self.base / "Programa" / "vigia_agora.json", {}).get("login"):
            r["login"] = "Login necessário no Fast Delivery. Novas cargas não serão exibidas até o acesso."
        if self.olhar_energia:  # 13/12 a 18/12/2026: o notebook dormiu 4 vezes por bateria fraca e a Central parou junto
            r.update(self.energia.avisos(time.time()))
        for n, (c, (codigo, _, falta)) in self.todas.items():
            if self.gw is not None and self.gw[0] == n:
                continue
            if codigo == "frete":
                falta, hora = vigia.sem_frete(c)[0], vigia.liberada_as(self.base, n)
                prazo = f" Liberação às {hora:%H:%M}." if hora > datetime.now() else ""
                if falta.startswith("Placa fora da frota"):  # nao e para cadastrar: a carga caiu na conta errada
                    r[n, codigo] = f"Carga {n}: placa fora da frota. Confira a carga com o Fast Delivery."
                else:
                    r[n, codigo] = f"Carga {n}: " + (f"{falta[0].lower()}{falta[1:]}. Corrija para liberar a emissão.{prazo}" if falta else "frete a verificar.")
            elif codigo == "semxml" and c["avisei"]:
                r[n, codigo] = f"Carga {n}: XMLs não disponíveis no Fast Delivery. Solicite pela Central."
            elif self.adiantar(n):
                hora = vigia.liberada_as(self.base, n)
                r[n, "baixar"] = f"Carga {n}: " + ("XML da nota principal pendente." if falta else "XMLs pendentes.") + (f" Liberação às {hora:%H:%M}." if codigo == "aguarde" else "")
            elif codigo == "pronta" and not self.presa(n) and (not (auto and c["Empresa"] in emitir.SOZINHAS) or vigia.antiga(self.base, n)):
                r[n, codigo] = f"Carga {n}: liberada para emissão. Clique em Emitir na Central."
        return r

    def dar_sinal(self):
        """A cada 15 minutos renova a mensagem agendada de Central parada. Se falhar, tenta em 2 minutos."""
        cfg = avisos.ler(self.base)
        if not cfg.get("celular") or not cfg.get("canal"):
            self.sinal_em = 0
            return
        if time.time() < self.sinal_em:
            return
        self.sinal_em = time.time() + avisos.RENOVAR

        def trabalho():
            try:
                avisos.sinal(cfg["canal"])
            except Exception:
                self.sinal_em = time.time() + 120

        threading.Thread(target=trabalho, daemon=True).start()

    def resumo_do_dia(self, agora=None):
        """So quantidades: o canal do celular e publico."""
        agora = agora or datetime.now()
        desde = (agora - timedelta(hours=24)).isoformat()
        feitas = sum(historico.quando(r) >= desde for r in self.hist.values())
        nomes = {"sefaz": "aguardando SEFAZ", "atencao": "com ação necessária", "baixar": "com XML pendente", "pronta": "para emitir", "aguarde": "aguardando liberação"}
        conta = dict.fromkeys(nomes, 0)
        for n, (c, (codigo, _, _)) in self.todas.items():
            if codigo != "feita":
                conta["sefaz" if codigo == "parada" and emissao(self.base, n).get("sefaz") else {"parada": "atencao", "frete": "atencao", "semxml": "atencao", "cancelada": "atencao", "lendo": "aguarde"}.get(codigo, codigo)] += 1
        pendentes = ", ".join(f"{q} {nomes[k]}" for k, q in conta.items() if q)
        envios = sum(s[0] == "feita" and self.envio(n, c)[0] in ("falta", "incerto") for n, (c, s) in self.todas.items())
        plural = lambda q, um, varios: f"{q} {um if q == 1 else varios}"
        return (f"Últimas 24 horas: {plural(feitas, 'carga emitida', 'cargas emitidas') if feitas else 'nenhuma carga emitida'}. "
                + (f"Pendentes: {pendentes}." if pendentes else "Nenhuma pendência.")
                + (f" {plural(envios, 'envio ao WhatsApp pendente', 'envios ao WhatsApp pendentes')}." if envios else "")
                + (" Emissões automáticas pausadas." if pausada(self.base) else ""))

    def mandar_resumo(self, agora=None):
        """Uma vez por dia, na hora escolhida em Configuracoes > Avisos. Se a Central estava ocupada ou fechada, ainda vai ate 2 horas depois, mesmo passando da meia-noite."""
        cfg, agora = avisos.ler(self.base), agora or datetime.now()
        hora = cfg.get("resumo", avisos.RESUMO)
        if not (cfg.get("celular") and cfg.get("canal") and hora):
            return
        marcado = datetime.combine(agora.date(), datetime.strptime(hora, "%H:%M").time())
        marcado -= timedelta(days=marcado > agora)
        dia = marcado.date().isoformat()
        if agora - marcado < timedelta(hours=2) and cfg.get("resumo_em", "") < dia:
            avisos.guardar(self.base, resumo_em=dia)
            avisos.celular(self.base, self.resumo_do_dia(agora))

    def ouvir_celular(self):
        """Botao Pausar emissoes dos avisos do celular: olha a cada minuto, sem travar a tela."""
        if self.ouvido is not None:
            lidos, self.ouvido = self.ouvido, None
            self.atender(lidos)
        cfg = avisos.ler(self.base)
        if not cfg.get("celular") or not cfg.get("canal") or time.time() - self.ouvi < OUVIR:
            return
        self.ouvi = time.time()
        if not cfg.get("comando_em"):  # primeira vez: o que foi apertado antes nao vale
            avisos.guardar(self.base, comando_em=int(time.time()), comando_ids=[])
            return

        def trabalho():
            try:
                self.ouvido = avisos.comandos(cfg["canal"], cfg["comando_em"])
            except Exception:
                pass  # sem internet: tenta no proximo minuto

        threading.Thread(target=trabalho, daemon=True).start()

    def atender(self, lidos):
        cfg = avisos.ler(self.base)
        em, ids = cfg.get("comando_em", 0), set(cfg.get("comando_ids", []))
        novos = [(t, i, texto) for t, i, texto in lidos if t > em or t == em and i not in ids]
        if not novos:
            return
        ultimo = max(t for t, _, _ in novos)
        avisos.guardar(self.base, comando_em=ultimo, comando_ids=[i for t, i, _ in lidos if t == ultimo])
        for n in dict.fromkeys(texto.split()[1] for _, _, texto in novos if len(texto.split()) == 2 and texto.split()[0] == avisos.EMITIR):
            self.emitir_sem_maior(n)
        if not any(texto == avisos.PAUSAR for _, _, texto in novos):
            return
        if pausada(self.base):
            avisos.celular(self.base, "As emissões já estavam pausadas. Para retomar, use Retomar emissões na Central.", pausar=False)
            return
        self.pausar()
        self.aviso = f"Emissões pausadas pelo celular às {datetime.now():%H:%M}." + (" A emissão em andamento será concluída." if self.gw is not None else "")
        vigia.avisar("Emissões pausadas", "Pausa solicitada pelo celular. Para retomar, clique em Retomar emissões.", CHAMANDO)
        avisos.celular(self.base, "Emissões pausadas." + (" A emissão em andamento será concluída." if self.gw is not None else "") + " Para retomar, use Retomar emissões na Central.", pausar=False)

    def emitir_sem_maior(self, n):
        """Botao Emitir sem o XML do celular: libera a carga para a emissao automatica sem o XML da maior nota.
        So vale para carga esperando esse XML e com algum XML; o resto (pausa, SEFAZ, cancelamento pendente) continua segurando."""
        if not self.sem_maior_possivel(n):
            ja = n in self.todas and self.todas[n][1][0] in ("feita", "pronta", "parada")
            vigia.registrar(self.base, f"Carga {n}: pedido do celular para emitir sem o XML da nota principal não aceito.")
            avisos.celular(self.base, f"Carga {n}: " + ("emissão já iniciada ou concluída." if ja else "não é possível emitir sem nenhum XML. Baixe no Meu Danfe."), pausar=False)
            return
        emitir.anotar(self.base, n, sem_maior=datetime.now().isoformat(timespec="seconds"))
        vigia.registrar(self.base, f"Carga {n}: liberada pelo celular para emitir sem o XML da nota principal.")
        self.aviso = f"Carga {n}: liberada pelo celular sem o XML da nota principal."
        self.atualizar()
        espera = " Emissões pausadas: retome na Central." if pausada(self.base) else ""
        avisos.celular(self.base, f"Carga {n}: liberada sem o XML da nota principal. A emissão começa em seguida.{espera}", pausar=False)

    def saude_central(self):
        """Linhas da janela Saude que so a Central sabe: [(nome, situacao, tom)]."""
        e, r = vigia.ler_json(self.base / "Programa" / "vigia_agora.json", {}), []
        if self.outro:
            r.append(("Monitoramento", f"Em espera: Central ativa em {self.outro}", "amarelo"))
        elif not self.vigia_ligado():
            r.append(("Monitoramento", "Desativado", "vermelho"))
        elif e.get("login"):
            r.append(("Monitoramento", "Login necessário: " + " e ".join(e["login"]), "vermelho"))
        elif e.get("falhou"):
            r.append(("Monitoramento", "Falha ao consultar: " + " e ".join(e["falhou"]), "amarelo"))
        else:
            r.append(("Monitoramento", "Ativo", "verde"))
        estado = self.estado_sefaz()
        nome, tom = {"fora": ("Indisponível", "vermelho"), "instavel": ("Instável", "amarelo")}.get(estado, ("Disponível", "verde") if estado else ("Sem consulta", "cinza"))
        r.append(("SEFAZ", nome, tom))
        if pausada(self.base):
            r.append(("Emissão automática", "Pausada", "amarelo"))
        else:
            r.append(("Emissão automática", "Ativada" if limite_xml(self.base) is not None else "Desativada", "verde" if limite_xml(self.base) is not None else "cinza"))
        r.append(("Emissão em andamento", "Nenhuma" if self.gw is None else "CT-e complementar" if self.gw[0] == COMPLEMENTAR else f"Carga {self.gw[0]}", "cinza" if self.gw is None else "verde"))
        r.append(("Modo de espera", "Bloqueado" if ACORDADO["sim"] else "Desbloqueado", "verde" if ACORDADO["sim"] else "amarelo"))
        return r

    def abrir_saude(self):
        if self.j_saude is not None and self.j_saude.winfo_exists():
            self.j_saude.lift()
            return
        self.j_saude = v.janela(self.raiz, "Saúde da Central")
        saude.Janela(self.j_saude, self.base, self.saude_central)

    def chamar_no_celular(self):
        """Avisa cada coisa que continua parada por 2 minutos e lembra a cada 15 minutos, ate 3 vezes, enquanto nao se resolve."""
        agora, lista = time.time(), self.precisa()
        self.parado = {k: self.parado.get(k, agora) for k in lista}
        self.chamei &= set(lista) | {k for k in self.chamei if isinstance(k, tuple)}  # login, tomada, bateria: podem voltar
        self.lembrei = {k: x for k, x in self.lembrei.items() if k in lista}  # resolvido: se voltar, comeca do zero
        cfg = avisos.ler(self.base)
        if not cfg.get("celular") or not cfg.get("canal"):
            return
        for k, frase in lista.items():
            if k in self.chamei:
                vezes, ultimo = self.lembrei.setdefault(k, [0, agora])
                if vezes < LEMBRETES and agora - ultimo >= LEMBRAR:
                    self.lembrei[k] = [vezes + 1, agora]
                    minutos = round((agora - self.parado[k]) / 60)
                    avisos.celular(self.base, f"Lembrete: {frase}" + (f" Aguardando há {minutos} minutos." if minutos >= 1 else ""), True, **self.botao_emitir(k))
                continue
            if agora - self.parado[k] < PARADO:
                continue
            self.lembrei[k] = [0, agora]
            self.chamei.add(k)
            if isinstance(k, tuple):  # de uma carga: (numero, codigo)
                n, codigo = k
                if codigo in emissao(self.base, n).get("celular", []):
                    continue  # ja avisei antes de a Central fechar
                emitir.anotar(self.base, n, celular=[*emissao(self.base, n).get("celular", []), codigo])
            avisos.celular(self.base, frase, True, **self.botao_emitir(k))

    def sem_maior_possivel(self, n):
        """A carga espera so o XML da maior nota e ja tem algum XML: da para emitir sem ele (como o Emitir assim mesmo da Central)."""
        if n not in self.todas:
            return False
        c, (codigo, _, falta) = self.todas[n]
        if not falta or codigo not in ("baixar", "aguarde"):
            return False
        notas = notas_principais(self.base, n)
        faltam = {x["chave"] for x in notas} & set(c.get("Faltam") or [])
        return len(faltam) < len(notas) and (limite_xml(self.base) is None or len(faltam) <= limite_xml(self.base))

    def botao_emitir(self, k):
        """{'emitir': carga} para o aviso do celular levar o botao Emitir sem o XML, ou {}. k: numero ou (numero, codigo)."""
        n = k[0] if isinstance(k, tuple) and k[1] == "baixar" else k if isinstance(k, str) and k.isdigit() else None
        return {"emitir": n} if n and limite_xml(self.base) is not None and self.sem_maior_possivel(n) else {}

    # ---------------------------------------------------------- vigia
    def _ligar_vigia(self):
        python = Path(sys.executable).with_name("python.exe")
        subprocess.Popen([str(python), str(PROGRAMA / "vigia.py"), "--base", str(self.base)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def vigia_preso(self):
        """Vigia aberto, mas sem terminar nenhuma leitura (16/12/2026: preso ao abrir o Edge logo depois do modo de espera, 1h48 sem leituras).
        Encerra o vigia e o Edge dele; o religar liga de novo 1 minuto depois. Depois do modo de espera, a contagem recomeca."""
        agora = time.time()
        if agora - self.passo > 60:
            self.vigia_desde = self.falha_desde = None  # a Central ficou parada (modo de espera): o vigia ganha tempo de novo
        self.passo = agora
        if not self.de_verdade or not self.vigia_ligado():
            self.vigia_desde = None
            return
        self.vigia_desde = self.vigia_desde or agora
        try:
            leu = (self.base / "Programa" / "vigia_agora.json").stat().st_mtime  # apagado quando o vigia abre, gravado a cada leitura
        except OSError:
            leu = None
        # 12/12/2026: a Empresa A falhou 4h20 seguidas enquanto a Empresa B lia (as leituras continuavam, entao nao contava como preso)
        if leu:
            if vigia.ler_json(self.base / "Programa" / "vigia_agora.json", {}).get("falhou"):
                self.falha_desde = self.falha_desde or agora
            else:
                self.falha_desde = None
        falhando = self.falha_desde and agora - self.falha_desde >= FALHA_REINICIAR and agora - self.reiniciei_falha >= FALHA_REINICIAR
        parado = agora - max(self.vigia_desde, leu or 0)
        if parado < (PRESO_LENDO if leu else PRESO_ABRINDO) and not falhando:
            return
        if falhando:
            self.reiniciei_falha = agora
            parado = agora - self.falha_desde
        self.vigia_desde = agora  # tenta de novo so depois de outro prazo inteiro
        minutos = round(parado / 60)
        try:
            pid = int((self.base / "Programa" / vigia.PID).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pid = None
        if not pid or not Path(vigia.programa_do_processo(pid)).name.lower().startswith("python"):
            vigia.registrar(self.base, f"Monitoramento sem leitura há {minutos} minutos, mas não foi possível reiniciá-lo.")
            self.aviso = "Monitoramento sem leitura. Feche e abra a Central."
            return
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        oque = "Fast Delivery com falha de leitura" if falhando else "Monitoramento sem leitura"
        vigia.registrar(self.base, f"{oque} há {minutos} minutos: a Central encerrou o vigia e liga de novo em 1 minuto.")
        self.aviso = f"Monitoramento travado: reiniciando ({datetime.now():%H:%M})."

    def religar(self):
        """Vigia caiu (internet, janela do navegador fechada): liga de novo 1 minuto depois. 5 vezes em 1 hora = desiste e avisa."""
        agora = time.time()
        if self.vigia_ligado():
            self.caiu = None
        elif self.caiu is None:
            self.caiu = agora
        elif agora - self.caiu >= 60:
            self.religadas = [t for t in self.religadas if agora - t < 3600]
            if len(self.religadas) < 5:
                self.religadas.append(agora)
                self.caiu = agora
                vigia.registrar(self.base, "O vigia tinha parado. A Central ligou de novo.")
                self.aviso = f"Monitoramento reiniciado às {datetime.now():%H:%M}."
                self.ligar_fn()
            elif self.caiu != float("inf"):
                self.caiu = float("inf")  # avisa uma vez so
                self.avisar("Monitoramento interrompido", "Novas cargas não estão sendo exibidas. Verifique a Central.", CHAMANDO, "Monitoramento interrompido. Novas cargas não estão sendo exibidas. Verifique a Central.")

    def verificar_agora(self):
        if not self.vigia_ligado():
            self.ligar_fn()
            self.aviso = "Ativando o monitoramento..."
        else:
            (self.base / "Programa" / vigia.VERIFICAR).touch()
            self.aviso = "Atualizando as cargas do Fast Delivery..."
            self.conferir()
        self.luz_do_vigia()

    def luz_do_vigia(self):
        e = vigia.ler_json(self.base / "Programa" / "vigia_agora.json", {})
        if self.outro:
            texto, tom = f"Central ativa em {self.outro}  •  Monitoramento e emissões em espera neste computador", "amarelo"
        elif not self.vigia_ligado():
            texto, tom = "Monitoramento desativado. Novas cargas não serão exibidas.", "vermelho"
        elif e.get("login"):
            texto, tom = f"Login necessário no Fast Delivery: {' e '.join(e['login'])}. Acesse pela janela do navegador ou cadastre a conta em Contas.", "vermelho"
        elif e.get("falhou"):
            texto, tom = f"Falha ao consultar o Fast Delivery ({' e '.join(e['falhou'])})  •  Última tentativa: {e.get('hora', '')}  •  Nova tentativa em 2 minutos", "amarelo"
        elif e.get("hora"):
            texto, tom = f"Monitoramento ativo  •  Última atualização: {e['hora']}  •  Emissão automática {'desativada' if limite_xml(self.base) is None else 'ativada'}", "verde"
        else:
            texto, tom = "Monitoramento ativo  •  Consultando o Fast Delivery...", "verde"
        if pausada(self.base):
            texto, tom = f"Emissões pausadas desde {pausada(self.base)[11:16]}  •  " + (f"Última atualização: {e['hora']}" if tom == "verde" and e.get("hora") else texto), tom if tom == "vermelho" else "amarelo"
        self.por(self.b_pausa, text="Retomar emissões" if pausada(self.base) else "Pausar emissões")
        fundo, letra = v.TONS[tom]
        self.por(self.faixa, fg_color=fundo)
        self.por(self.luz, text=texto, text_color=letra)
        self.ponto.fundo, self.ponto.tom = fundo, letra if tom == "verde" else None  # so pulsa com tudo em dia
        if tom != "verde":
            self.por(self.ponto, text_color=letra)
        if tom == "vermelho" and e.get("login") and self.vigia_ligado():
            self.b_login.pack(side="right", padx=8)
        else:
            self.b_login.pack_forget()
        self.por(self.b_vigia, text="Atualizar" if self.vigia_ligado() else "Ativar monitoramento")

    def pausar(self):
        """Pausar vale ate a pessoa voltar, mesmo fechando a Central. A emissao que ja comecou vai ate o fim."""
        arq = self.base / "Programa" / "vigia.json"
        agora = "" if pausada(self.base) else datetime.now().isoformat(timespec="seconds")
        vigia.gravar(arq, json.dumps({**vigia.ler_json(arq, {}), "pausada": agora}, ensure_ascii=False))
        self.aviso = "Emissões retomadas." if not agora else "Emissões pausadas." if self.gw is None else "Emissões pausadas. A emissão em andamento será concluída."
        self.atualizar()

    def em_espera(self):
        if self.outro:
            messagebox.showinfo("Central em espera", f"A Central está ativa em {self.outro}.\n\nPara emitir neste computador, feche a Central de lá.", parent=self.raiz)
        return bool(self.outro)

    def pode_emitir(self):
        if self.em_espera():
            return False
        return not pausada(self.base) or messagebox.askyesno("Emissões pausadas", "As emissões estão pausadas.\n\nDeseja emitir somente esta carga?", parent=self.raiz)

    # ---------------------------------------------------------- SEFAZ
    def esperando(self):
        """Cargas com o CT-e parado so porque a SEFAZ caiu."""
        return [n for n in sorted(self.todas, key=int) if self.todas[n][1][0] == "parada" and emissao(self.base, n).get("sefaz")]

    def ver_portal(self):
        """Olha o portal da SEFAZ a cada 5 minutos, sem travar a tela."""
        if self.lido is not None:
            (estado, svc), self.lido, self.olhou = self.lido, None, True
            antes, agora = self.portal.get("estado"), datetime.now().isoformat(timespec="seconds")
            if estado is None:
                self.portal = {**self.portal, "falhou": agora}
            else:
                self.portal = {"estado": estado, "desde": self.portal["desde"] if estado == antes else agora, "visto": agora, "svc": svc}
                vigia.gravar(self.base / "Programa" / "sefaz.json", json.dumps(self.portal, ensure_ascii=False))
                if estado == "fora" and antes not in (None, "fora") and not self.esperando():  # a carga parada ja avisou
                    self.avisar("SEFAZ indisponível", "As emissões automáticas serão retomadas quando o serviço for restabelecido.", None, "SEFAZ indisponível. As emissões automáticas serão retomadas quando o serviço for restabelecido.")
                elif antes == "fora" and estado != "fora":
                    self.avisar("SEFAZ restabelecida", "As emissões estão pausadas. Clique em Retomar emissões." if pausada(self.base) else "Retomando as emissões pendentes." if self.esperando() else "Emissões liberadas.", PRONTO, "SEFAZ restabelecida." + (" As emissões estão pausadas na Central." if pausada(self.base) else ""))
                    for n in self.esperando():
                        emitir.anotar(self.base, n, sefaz=agora, **({"primeiro": agora} if emissao(self.base, n).get("primeiro") else {}))
        if time.time() - self.olhei >= OLHAR_SEFAZ:
            self.olhei = time.time()

            def olhar():
                self.lido = emitir.ler_sefaz()

            threading.Thread(target=olhar, daemon=True).start()

    def estado_sefaz(self):
        """O que o portal diz agora, ou None se a ultima olhada falhou."""
        return None if self.portal.get("falhou") else self.portal.get("estado")

    def luz_da_sefaz(self):
        p, hora = self.portal, lambda campo: self.portal[campo][11:16]
        estado = self.estado_sefaz()
        if p.get("falhou"):
            texto, tom = f"Não foi possível consultar a SEFAZ  •  Última tentativa: {hora('falhou')}" + (f"  •  Último status: {'indisponível' if p['estado'] == 'fora' else 'disponível'} às {hora('visto')}" if p.get("visto") else ""), "cinza"
        elif estado == "fora":
            texto, tom = f"SEFAZ indisponível  •  Última atualização: {hora('visto')}\nAs emissões automáticas serão retomadas quando o serviço for restabelecido.", "vermelho"
        elif estado == "instavel":
            texto, tom = f"SEFAZ instável  •  Última atualização: {hora('visto')}", "amarelo"
        elif estado:
            texto, tom = f"SEFAZ disponível  •  Última atualização: {hora('visto')}", "verde"
        else:
            texto, tom = "Consultando a SEFAZ...", "cinza"
        if tom in ("vermelho", "amarelo"):  # disponivel ou sem consulta: so na Saude da Central
            self.faixa_sefaz.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        else:
            self.faixa_sefaz.grid_remove()
        self.por(self.faixa_sefaz, fg_color=v.TONS[tom][0])
        self.por(self.luz_sefaz, text=texto, text_color=v.TONS[tom][1])

    # ---------------------------------------------------------- conferir
    def conferir(self):
        """Roda o Conferir XMLs sem travar a janela."""
        if self.conferindo:
            self.de_novo = True
            return
        self.conferindo, self.resultado = True, None

        def trabalho():
            try:
                self.conferir_fn()
                self.resultado = ""
            except Exception as e:
                self.resultado = f"Não foi possível conferir os XMLs: {str(e).splitlines()[0][:120]}"

        threading.Thread(target=trabalho, daemon=True).start()

    def ciclo(self):
        """A cada 2 segundos: ve o que chegou e atualiza a tela. Um erro numa volta nao para as proximas."""
        try:
            self.volta()
        finally:
            self.raiz.after(2000, self.ciclo)

    def volta(self):
        if self.conferindo and self.resultado is not None:
            self.conferindo = False
            if self.resultado or self.aviso.startswith(("XML recebido", "Não foi possível conferir")):
                self.aviso = self.resultado or "XML vinculado à carga."
            if self.de_novo:
                self.de_novo = False
                self.conferir()
        janela_aberta = self.todos is not None and self.todos.winfo_exists()
        if not self.conferindo and not janela_aberta:
            faltam = {k for c in self.resumo for k in (c.get("Faltam") or [])}
            chegou = (faltam - self.tentadas) & self.baixados.chaves() if faltam else set()
            if chegou:
                self.tentadas |= chegou  # um XML recusado nao fica sendo conferido sem parar
                threading.Thread(target=danfe.fechar_site, daemon=True).start()
                self.aviso = f"XML recebido: nota {', '.join(str(int(k[25:34])) for k in sorted(chegou))}. Vinculando à carga..."
                self.conferir()
        if self.gw is not None and self.gw[1].poll() is not None:
            numero, janela, auto = *self.gw, self.auto
            codigo = janela.returncode
            self.gw, self.auto = None, False
            e = emissao(self.base, numero)
            retomar, porque = False, "interrompida sem motivo conhecido"
            if auto and e.get("etapa") != "pronto" and not e.get("aviso"):
                if e.get("retomada") and not e.get("retomou"):  # a propria emissao marcou a nova tentativa (emitir.marcar_rota, marcar_gw)
                    retomar, porque = True, e.get("retomada_porque") or "interrompida porque o GW não carregou a rota do MDF-e,"
                elif e.get("cte") and not e.get("retomada"):  # CT-e autorizado: tenta de novo sozinha, uma vez (18/12/2026: a 0000 parou no CIOT e seguiu no clique)
                    e, retomar = emitir.anotar(self.base, numero, retomada=emitir.daqui_a(RETOMAR)), True
                else:
                    e = emitir.anotar(self.base, numero, aviso="emissão interrompida inesperadamente. Verifique no GW o que já foi concluído")
            if numero == COMPLEMENTAR:
                self.aviso = "CT-e autorizado. DACTE salvo na pasta da placa." if codigo == 0 else "O CT-e complementar não foi concluído."
                if not na_frente():
                    self.avisar("CT-e complementar", self.aviso, PRONTO if codigo == 0 else CHAMANDO, self.aviso)
            elif retomar:
                self.aviso = f"Carga {numero}: emissão interrompida. Nova tentativa às {e['retomada'][11:16]}."
                vigia.registrar(self.base, f"Carga {numero}: emissão {porque} depois do CT-e {e['cte']}. Nova tentativa automática às {e['retomada'][11:16]}.")
                janela.janela.destroy()
            elif e.get("etapa") == "pronto":
                gravar_feitas(self.base, ler_feitas(self.base) | {numero})
                if zap.ligado(self.base) and not e.get("whatsapp") and not e.get("zap"):
                    emitir.anotar(self.base, numero, zap="fila")
                fora = f" {len(e['fora'])} notas de outro CNPJ não foram incluídas." if e.get("fora") else ""
                self.aviso = f"Carga {numero}: CT-e {e.get('cte', '')} e MDF-e autorizados. " + (e.get("aviso") or ("Enviando os PDFs ao WhatsApp." if zap.ligado(self.base) else "PDFs salvos.")) + fora
                if auto or not na_frente():  # so o celular, sem som nem aviso do Windows (pedido do usuario em 16/12/2026)
                    avisos.celular(self.base, f"Carga {numero}: CT-e e MDF-e autorizados" + (f". Atenção: {avisos.motivo(e['aviso'])}." if e.get("aviso") else "."))
                if auto and not e.get("aviso"):
                    janela.janela.destroy()
                for n in self.esperando():  # a SEFAZ respondeu: as outras podem ir
                    if n != numero:
                        emitir.anotar(self.base, n, sefaz=emitir.daqui_a(0))
            elif e.get("sefaz"):
                self.aviso = f"Carga {numero}: SEFAZ indisponível. Nova tentativa às {e['sefaz'][11:16]}."
                for n in self.esperando():  # esta serviu de teste: as outras esperam a proxima vez
                    if n != numero and emissao(self.base, n)["sefaz"] < e["sefaz"]:
                        emitir.anotar(self.base, n, sefaz=e["sefaz"])
                if not e.get("sefaz_avisei"):  # um aviso so, nao um a cada tentativa
                    emitir.anotar(self.base, numero, sefaz_avisei=True)
                    self.avisar("SEFAZ indisponível", f"Carga {numero}: o CT-e está salvo e será transmitido automaticamente.", None, f"Carga {numero}: SEFAZ indisponível. O CT-e será transmitido automaticamente.")
                janela.janela.destroy()
            elif codigo != 0:
                self.aviso = f"Carga {numero}: emissão interrompida. Clique na carga para ver o motivo."
                if auto or not na_frente():
                    self.avisar("Ação necessária", f"Carga {numero}: {e.get('aviso') or 'emissão interrompida'}", CHAMANDO, f"Carga {numero}: {avisos.motivo(e.get('aviso'))}.")
            elif numero not in ler_feitas(self.base) and messagebox.askyesno(
                    "CT-e da carga " + numero, f"O CT-e da carga {numero} foi salvo e transmitido?\n\nSim: a carga vai para Emitidas.\nNão: continua em Cargas.", parent=self.raiz):
                gravar_feitas(self.base, ler_feitas(self.base) | {numero})
        self.ver_outro()
        self.ver_versao()
        self.mostrar_versao()
        if self.outro or self.atualizando:  # atualizando: nada novo comeca
            self.atualizar()
            return
        self.vigia_preso()
        self.religar()
        self.ver_coladas()
        self.ver_portal()
        self.atualizar()
        self.tentar_sefaz()
        self.sozinha()
        self.ver_zap()
        self.ver_dacte()
        self.ver_cancelamento()
        self.ver_correio()
        self.chamar_no_celular()
        self.dar_sinal()
        self.mandar_resumo()
        self.ouvir_celular()
        self.cuidar()

    def tentar_sefaz(self):
        """Cargas paradas porque a SEFAZ caiu: com ela fora no portal, espera. Senao tenta UMA na hora marcada; as outras dependem do resultado dela."""
        if self.gw is not None or self.correio is not None or self.cancelando is not None or self.conferindo or not self.olhou or pausada(self.base):
            return
        agora = datetime.now().isoformat(timespec="seconds")
        vez = [n for n in self.esperando() if not self.presa(n) and emissao(self.base, n)["sefaz"] <= agora and emitir.vigia_em_dia(self.base, self.todas[n][0]["Empresa"])]
        if not vez:
            return
        if self.estado_sefaz() == "fora":
            for n in vez:
                emitir.anotar(self.base, n, sefaz=emitir.daqui_a(5))
            self.aviso = ""
        else:  # a que tentou ha mais tempo, para uma carga com outro problema nao segurar a fila
            self.emitir(min(vez, key=lambda n: (not self.furou(n), emissao(self.base, n).get("auto", ""), int(n))), auto=True)

    def furou(self, n):
        """A pessoa clicou em Esta primeiro e ela ainda nao foi tentada depois disso?"""
        e = emissao(self.base, n)
        return e.get("primeiro", "") > e.get("auto", "")

    def na_fila(self):
        """Cargas que a Central vai emitir sozinha: as paradas pela SEFAZ e, com a automatica ligada, as prontas ou quase."""
        auto = limite_xml(self.base) is not None
        return [n for n, (c, s) in self.todas.items() if not self.presa(n) and (s[0] == "parada" and emissao(self.base, n).get("sefaz")
                or auto and s[0] in ("pronta", "aguarde") and c["Empresa"] in emitir.SOZINHAS and not emissao(self.base, n).get("auto") and not vigia.antiga(self.base, n))]

    # ---------------------------------------------------------- cancelada depois de emitida
    def ver_canceladas(self):
        """Cliente cancelou no Fast Delivery uma carga que ja tem CT-e: avisa na hora e segura a emissao seguinte do caminhao."""
        canceladas, tudo = vigia.ler_canceladas(self.base), self.desfazer
        fica = {n: x for n, x in tudo.items() if n in canceladas}  # voltou a valer: nada a desfazer
        novas = [n for n in sorted(canceladas - fica.keys(), key=int) if not (self.gw is not None and self.gw[0] == n) and vigia.emitida(self.base, n)]
        for n in novas:
            e, c = emissao(self.base, n), (self.todas.get(n) or (None,))[0]
            x = fica[n] = {**dados_da_cancelada(self.base, n, c, self.hist.get(n)), "em": datetime.now().isoformat(timespec="seconds"), "resolvida": ""}
            x.update({k: e.get(k) or x[k] for k in ("cte", "mdfe", "cte_em", "mdfe_em")})
        if fica != tudo:
            self.desfazer = fica
            vigia.gravar(arquivo_desfazer(self.base), json.dumps(fica, ensure_ascii=False, indent=1))
        for n in novas:
            vigia.registrar(self.base, f"Carga {n}: cancelada no Fast Delivery depois de emitida.")
            if emissao(self.base, n).get("zap") == "fila":
                emitir.anotar(self.base, n, zap="")  # PDF de carga cancelada nao vai para o grupo
            auto = self.sozinha_no_gw(fica[n])
            self.avisar("Carga cancelada após a emissão", f"Carga {n} ({fica[n]['placa']}). {self.o_que_cancelar(n)}", PRONTO if auto else CHAMANDO,
                        f"Carga {n}: cancelada no Fast Delivery após a emissão. " + ("CT-e e MDF-e serão cancelados no GW automaticamente." if auto else "Verifique o cancelamento do CT-e e do MDF-e no GW."))

    def o_que_cancelar(self, n):
        x, e = self.desfazer[n], emissao(self.base, n)
        docs = (f"MDF-e {x['mdfe']} e " if x.get("mdfe") else "") + f"CT-e {x.get('cte')}"
        if x.get("gw_cancelado"):
            return f"{docs} cancelados no GW em {datetime.fromisoformat(x['gw_cancelado']):%d/%m às %H:%M}."
        if self.sozinha_no_gw(x):
            return f"Cancelamento automático no GW: {docs}."
        if x.get("gw_erro"):
            return f"Cancelamento automático não concluído ({x['gw_erro']}). " + (f"Cancele no GW o MDF-e {x['mdfe']} e, em seguida, o CT-e {x['cte']}." if x["mdfe"] else f"Cancele no GW o CT-e {x['cte']}.")
        if x["mdfe"] and x["cte"]:
            return f"Cancele no GW o MDF-e {x['mdfe']} e, em seguida, o CT-e {x['cte']}."
        return f"Verifique no GW {('o CT-e ' + x['cte']) if x['cte'] else 'o CT-e'} e o MDF-e desta carga."

    def presa(self, n):
        """Numero da carga cancelada e ainda nao resolvida do mesmo caminhao, ou com notas em comum. Vazio se nao houver."""
        abertas = {a: x for a, x in self.desfazer.items() if not x["resolvida"] and a != n}
        if not abertas or n not in self.todas:
            return ""
        placa, chaves = self.todas[n][0]["Placa"], set(chaves_da_carga(self.base, n))
        return next((a for a, x in abertas.items() if x["placa"] == placa or chaves & set(x["chaves"])), "")

    def resolver(self):
        n = self.escolhida()
        if messagebox.askyesno("Carga cancelada", f"O CT-e e o MDF-e da carga {n} já foram cancelados no GW?\n\nAs emissões automáticas deste caminhão serão retomadas.", parent=self.raiz):
            self.desfazer[n]["resolvida"] = datetime.now().isoformat(timespec="seconds")
            vigia.gravar(arquivo_desfazer(self.base), json.dumps(self.desfazer, ensure_ascii=False, indent=1))
            self.aviso = f"Carga {n}: cancelamento confirmado."
            self.atualizar()

    def trocar_seca(self):
        """Carga seca <-> fria, so antes do CT-e. Confere de novo na hora: a emissao automatica espera a conferencia."""
        n = self.escolhida()
        c = self.linhas[n][0]
        if self.gw is not None and self.gw[0] == n or emissao(self.base, n).get("cte"):
            return
        agora_seca = not c.get("Seca")
        seca.marcar_carga(self.base, n, agora_seca)
        if not agora_seca:
            seca.marcar_placa(self.base, c["Placa"], False)  # a pessoa disse fria: a marca da placa nao vale mais
        self.aviso = f"Carga {n}: carga {'seca' if agora_seca else 'fria'}. Recalculando o frete..."
        self.conferir()
        self.atualizar()

    def primeiro(self):
        n = self.escolhida()
        for x in self.na_fila():
            if x != n and emissao(self.base, x).get("primeiro"):
                emitir.anotar(self.base, x, primeiro="")
        emitir.anotar(self.base, n, primeiro=datetime.now().isoformat(timespec="seconds"))
        self.aviso = f"Carga {n}: prioridade definida."
        self.atualizar()

    # ---------------------------------------------------------- WhatsApp sozinho
    def retomar_zap(self):
        """A Central fechou no meio de um envio: o que ainda nao tinha saido volta para a fila; o que pode ter saido fica com a pessoa."""
        for p in (self.base / "Programa" / "emissao").glob("*.json"):
            z = vigia.ler_json(p, {}).get("zap")
            if z in ("enviando", "pedi"):
                emitir.anotar(self.base, p.stem, zap="fila" if z == "enviando" else "incerto")  # o incerto entra nas novas tentativas

    def repetir_zap(self, e, mais=False):
        """Falhou ou nao confirmou e ainda tem tentativa: a proxima ja confere o grupo e manda so o que nao chegou. So cargas das ultimas 24 horas. mais=True: ainda cabe marcar outra tentativa."""
        try:
            recente = datetime.now() - datetime.fromisoformat(e.get("mdfe_em") or "") < timedelta(hours=24)
        except ValueError:
            recente = False
        return e.get("zap") in ("incerto", "falhou") and not e.get("whatsapp") and recente and int(e.get("zap_vez") or 0) < len(REPETIR) + (not mais) and zap.ligado(self.base)

    def rodar_zap(self, *args):
        return subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), str(PROGRAMA / "zap.py"), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    @staticmethod
    def resposta_zap(proc):
        try:
            return json.loads((proc.stdout.read() or "").strip().splitlines()[-1])
        except (IndexError, ValueError):
            return {"ok": False, "erro": "falha no envio"}

    def ver_zap(self):
        """Manda uma carga de cada vez no grupo. Falhou: tenta so uma vez e deixa com a pessoa, pelo botao de sempre."""
        if self.ensaio is not None:
            if self.ensaio.poll() is not None:
                r, self.ensaio = self.resposta_zap(self.ensaio), None
                self.fim_do_ensaio(r)
            return
        if self.zap is not None:
            n, proc = self.zap
            if proc.poll() is None:
                return
            self.zap, r = None, self.resposta_zap(proc)
            if r["ok"]:
                pass  # o cartao ja mostra "Enviada ao WhatsApp" (o usuario nao quis o recado embaixo, 13/12/2026)
            else:
                if emissao(self.base, n).get("zap") in ("enviando", "pedi"):  # o programa morreu sem dizer o que houve
                    emitir.anotar(self.base, n, zap="incerto" if emissao(self.base, n)["zap"] == "pedi" else "falhou")
                e = emissao(self.base, n)
                if self.repetir_zap(e, mais=True):  # sem chamar a pessoa: a proxima tentativa confere o grupo antes
                    vez = int(e.get("zap_vez") or 0)
                    quando = datetime.now() + timedelta(minutes=REPETIR[vez])
                    emitir.anotar(self.base, n, zap_vez=vez + 1, zap_quando=quando.isoformat(timespec="seconds"))
                    return
                emitir.anotar(self.base, n, zap_vez=len(REPETIR) + 1)  # acabaram as tentativas
                incerto = e.get("zap") == "incerto"
                motivo = "envio ao WhatsApp não confirmado. Verifique o grupo antes de reenviar" if incerto else f"PDFs não enviados ao WhatsApp: {r['erro']}"
                self.aviso = f"Carga {n}: {motivo}."
                self.avisar("WhatsApp", self.aviso, CHAMANDO, f"Carga {n}: " + ("envio ao WhatsApp não confirmado. Verifique o grupo antes de reenviar." if incerto else re.sub(r' "[^"]*"', "", f"PDFs não enviados ao WhatsApp: {r['erro']}.")))
            return
        if not zap.ligado(self.base):
            return
        agora = datetime.now().isoformat(timespec="seconds")
        def vez_de(e):
            return e.get("zap") == "fila" or (self.repetir_zap(e) and (e.get("zap_quando") or "") <= agora)
        for n in sorted((n for n in self.todas if n not in self.desfazer and vez_de(emissao(self.base, n))), key=int):
            if not self.envio(n, self.todas[n][0])[1]:
                emitir.anotar(self.base, n, zap="falhou", zap_vez=len(REPETIR) + 1)  # faltou um PDF: fica no botao de sempre, sem nova tentativa
                continue
            emitir.anotar(self.base, n, zap="enviando")
            self.zap = (n, self.rodar_zap("enviar", n))
            return

    def ver_dacte(self):
        """Confere o PDF do CT-e (e do MDF-e) de cada carga emitida pelo programa nas ultimas 24 horas, uma vez so (pedido do usuario em 18/12/2026).
        So le: divergencia vira aviso, linha no diario ("dacte") e cartao vermelho. Nada e corrigido no GW."""
        limite = (datetime.now() - timedelta(hours=24)).isoformat(timespec="seconds")
        for n in list(self.todas):
            e = emissao(self.base, n)
            if e.get("etapa") != "pronto" or "dacte" in e or (e.get("mdfe_em") or e.get("cte_em") or "") < limite:
                continue
            try:
                r = dacte.conferir(self.base, n)
            except Exception as erro:  # nunca derruba a Central
                r = {"ok": False, "erros": [["leitura", f"conferência do CT-e falhou ({type(erro).__name__})"]], "mdfe": False}
            if r is None:  # ainda sem PDF ou sem os dados da carga: tenta na proxima volta
                continue
            emitir.anotar(self.base, n, dacte={"em": datetime.now().isoformat(timespec="seconds"), **r})
            if r["ok"]:
                vigia.registrar(self.base, f"Carga {n}: CT-e {e.get('cte', '')} conferido pelo PDF.")
                continue
            if not dacte.divergente(r):  # PDF que nao deu para ler: nao chama a pessoa
                vigia.registrar(self.base, f"Carga {n}: conferência do CT-e {e.get('cte', '')} não realizada: " + " | ".join(t for _, t in r["erros"]))
                continue
            texto = dacte.texto_windows(n, r["erros"])
            vigia.registrar(self.base, f"DIVERGÊNCIA no CT-e {e.get('cte', '')}, carga {n}: " + " | ".join(t for _, t in r["erros"]))
            self.aviso = f"Carga {n}: divergência no CT-e {e.get('cte', '')}. Clique na carga para ver."
            self.avisar("Divergência no CT-e", texto, CHAMANDO, dacte.frase_celular(n, r["erros"]))

    def ver_correio(self):
        """CT-e de carga cancelada depois de emitida, ja cancelado no GW: PDF e e-mail ao cliente pelo Outlook da empresa (pedido do usuario em 15/12/2026)."""
        if self.correio is not None:
            if self.correio.poll() is None:
                return
            r, self.correio = self.resposta_zap(self.correio), None
            if self.correio_modo == "conferir":  # conferencia diaria: so avisa se desconectou (a Saude mostra)
                if not r.get("ok"):
                    self.avisar("E-mail", f"Outlook da Central desconectado: {r.get('erro') or 'sem resposta'}. Entre de novo nas contas.", CHAMANDO,
                                "Outlook da Central desconectado. Os e-mails de CT-e cancelado não serão enviados.")
                return
            if r.get("enviados"):
                self.aviso = "E-mail de cancelamento enviado: " + ", ".join(f"CT-e {x}" for x in r["enviados"]) + "."
            erro = "" if r.get("ok") else r.get("erro") or "falha no envio"
            if erro and erro != self.correio_erro:  # o mesmo erro a cada meia hora so avisa uma vez
                self.avisar("E-mail", f"E-mail de CT-e cancelado não enviado: {erro}.", CHAMANDO, "E-mail de CT-e cancelado não enviado. Verifique na Central.")
            self.correio_erro = erro
            return
        if self.gw is not None or self.cancelando is not None or self.outro or not self.de_verdade:
            return
        hoje = datetime.now().date().isoformat()
        if time.time() - self.correio_em >= CORREIO and correio.pendentes(self.base):
            self.correio_em = time.time()
            self.correio, self.correio_modo = self.rodar("correio.py", "cancelados"), "cancelados"
        elif self.correio_dia != hoje and vigia.ler_json(self.base / "Programa" / "correio_estado.json", {}).get("em", "")[:10] != hoje:
            self.correio_dia = hoje  # uma vez por dia: o Outlook continua conectado? (so a Saude mostra; nao usa o GW)
            self.correio, self.correio_modo = self.rodar("correio.py", "conferir"), "conferir"
        else:
            self.correio_dia = hoje

    def rodar(self, *args):
        if not self.de_verdade:
            raise RuntimeError("Central de teste: correio, cancelamento e encerramento usam o GW e o Outlook de verdade")
        return subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), str(PROGRAMA / args[0]), *args[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    @staticmethod
    def falta_gw(x):
        """Cancelamento automatico no GW ainda por fazer: nem feito, nem desistido, nem confirmado pela pessoa (Confirmar cancelamento)."""
        return bool(x.get("cte")) and not x.get("resolvida") and not x.get("gw_erro")

    def sozinha_no_gw(self, x):
        """So a Central de verdade cancela no GW: numa de teste a carga fica com o botao Confirmar cancelamento."""
        return self.de_verdade and self.falta_gw(x)

    def guardar_desfazer(self):
        vigia.gravar(arquivo_desfazer(self.base), json.dumps(self.desfazer, ensure_ascii=False, indent=1))

    def ver_cancelamento(self):
        """Carga cancelada no Fast Delivery depois de emitida: cancela sozinha no GW o MDF-e e o CT-e (pedido do usuario em 16/12/2026).
        Espera a leitura seguinte confirmar o cancelamento. Com "Vedado" (a SEFAZ ainda nao viu o MDF-e cancelado), tenta de novo."""
        if self.cancelando is not None:
            n, proc = self.cancelando
            if proc.poll() is None:
                return
            self.cancelando, r = None, self.resposta_zap(proc)
            if n == "encerrar":  # sem aviso (pedido do usuario em 16/12/2026); se falhar, o lembrete continua
                vigia.registrar(self.base, ("MDF-es abertos há 5 dias ou mais encerrados: " + ", ".join(r["encerrados"]) + "." if r.get("encerrados") else "")
                                + (f" Encerramento automático não concluído: {r['erro']}." if r.get("erro") else ""))
                self.atualizar()
                return
            x = self.desfazer.get(n)
            if x is None:
                return
            agora = datetime.now()
            if r.get("ok"):
                x.update(gw_cancelado=agora.isoformat(timespec="seconds"), resolvida=x.get("resolvida") or agora.isoformat(timespec="seconds"))
                self.correio_em = 0  # o e-mail ao cliente sai na proxima volta
                texto = f"Carga {n}: " + (f"MDF-e {x['mdfe']} e " if x.get("mdfe") else "") + f"CT-e {x['cte']} cancelados no GW."
                vigia.registrar(self.base, texto)
                self.aviso = texto
                self.avisar("Cancelamento no GW", texto, PRONTO, f"Carga {n}: CT-e e MDF-e cancelados no GW.")
            elif r.get("esperar") and int(x.get("gw_vez") or 0) < VEZES_GW:
                x.update(gw_vez=int(x.get("gw_vez") or 0) + 1, gw_quando=(agora + timedelta(minutes=DE_NOVO_GW)).isoformat(timespec="seconds"))
            else:
                self.desistir_gw(n, r.get("erro") or "falha no cancelamento")
            self.guardar_desfazer()
            self.atualizar()
            return
        if self.gw is not None or self.correio is not None and self.correio.poll() is None or self.outro or pausada(self.base) or not self.de_verdade:
            return
        canceladas, agora = vigia.ler_canceladas(self.base), datetime.now()
        for n, x in sorted(self.desfazer.items(), key=lambda i: int(i[0])):
            if not self.falta_gw(x) or n not in canceladas or (x.get("gw_quando") or "") > agora.isoformat(timespec="seconds"):
                continue
            try:
                if (agora - datetime.fromisoformat(x["em"])).total_seconds() < ESPERA_CANCELAR:
                    continue
                vencido = next((nome for nome, k, horas in (("MDF-e", "mdfe_em", 24), ("CT-e", "cte_em", 168))
                                if x.get(k) and agora - datetime.fromisoformat(x[k]) > timedelta(hours=horas)), "")
            except (KeyError, ValueError):
                vencido = ""
            if vencido:
                self.desistir_gw(n, f"o prazo de cancelamento do {vencido} terminou")
                self.guardar_desfazer()
                continue
            vigia.registrar(self.base, f"Carga {n}: cancelando no GW " + (f"o MDF-e {x['mdfe']} e " if x.get("mdfe") else "") + f"o CT-e {x['cte']}.")
            self.cancelando = (n, self.rodar("cancelar_gw.py", n))
            return
        if time.time() - self.encerrar_em >= ENCERRAR and encerrar_gw.velhos(self.base):
            self.encerrar_em = time.time()
            self.cancelando = ("encerrar", self.rodar("encerrar_gw.py"))

    def desistir_gw(self, n, erro):
        """O automatico nao conseguiu: fica com a pessoa (o botao Confirmar cancelamento volta a valer)."""
        self.desfazer[n]["gw_erro"] = erro
        vigia.registrar(self.base, f"Carga {n}: cancelamento automático no GW não concluído: {erro}.")
        self.avisar("Ação necessária", f"Carga {n}: cancelamento automático no GW não concluído: {erro}. Cancele no GW.", CHAMANDO,
                    f"Carga {n}: cancelamento automático no GW não concluído. Cancele no GW.")

    def whats_auto(self, j):
        """So o nome do grupo e o liga e desliga (pedido do usuario em 11/12/2026). Ligar conecta, confere o grupo e para antes de enviar."""
        self.j_zap = j
        q = v.cartao(j)
        q.pack(fill="x", padx=20, pady=20)
        v.texto(q, "Nome do grupo", 13, True).pack(fill="x", padx=16, pady=(16, 6))
        self.e_grupo = ctk.CTkEntry(q, width=400, height=38, font=v.fonte(14), fg_color=v.CAMPO, border_color=v.BORDA, text_color=v.TEXTO, border_width=1)
        self.e_grupo.insert(0, zap.ler(self.base).get("grupo", ""))
        self.e_grupo.pack(fill="x", padx=16)
        self.e_grupo.bind("<KeyRelease>", self.grupo_mudou)
        self.s_zap = ctk.CTkSwitch(q, text="Envio automático", font=v.fonte(14), text_color=v.TEXTO, progress_color=v.ACAO, command=self.ligar_zap)
        self.s_zap.pack(anchor="w", padx=16, pady=16)
        if zap.ligado(self.base):
            self.s_zap.select()
        self.t_zap = v.texto(q, "", 13, wraplength=400)  # so aparece com algo para dizer
        if self.ensaio is not None:
            self.testando(True)

    def dizer_zap(self, texto, tom="cinza"):
        if self.j_zap is not None and self.j_zap.winfo_exists():
            self.t_zap.configure(text=texto, text_color=v.TONS[tom][1])
            self.t_zap.pack(fill="x", padx=16, pady=(0, 16)) if texto else self.t_zap.pack_forget()

    def testando(self, sim):
        """Enquanto confere o grupo, a tela espera."""
        if self.j_zap is not None and self.j_zap.winfo_exists():
            self.s_zap.select() if sim or zap.ligado(self.base) else self.s_zap.deselect()
            for peca in (self.e_grupo, self.s_zap):
                peca.configure(state="disabled" if sim else "normal")
            self.dizer_zap("Verificando o grupo..." if sim else "")

    def grupo_mudou(self, evento=None):
        """Outro nome no campo: desliga, para nao continuar mandando no grupo antigo."""
        if self.s_zap.get() and self.ensaio is None and self.e_grupo.get().strip() != zap.ler(self.base).get("grupo"):
            self.s_zap.deselect()
            zap.guardar(self.base, ligado=False)

    def ligar_zap(self):
        grupo = self.e_grupo.get().strip()
        self.dizer_zap("")
        if not self.s_zap.get():
            zap.guardar(self.base, ligado=False)
        elif not grupo or self.zap is not None:
            self.s_zap.deselect()
            self.dizer_zap("Informe o nome do grupo." if not grupo else "Aguarde o envio em andamento.", "vermelho")
        else:  # confere sempre: o celular pode ter desconectado
            antes = zap.ler(self.base)
            zap.guardar(self.base, grupo=grupo, aprovado=antes.get("aprovado", "") if antes.get("aprovado") == grupo else "", ligado=False)
            self.ensaio = self.rodar_zap("ensaio")
            self.testando(True)

    def fim_do_ensaio(self, r):
        erro = "" if r["ok"] else f"Não foi possível ativar: {r['erro']}."
        if r["ok"]:
            certo = zap.ler(self.base).get("aprovado") == r["grupo"]  # so pergunta na primeira vez de cada grupo
            pai = self.j_zap if self.j_zap is not None and self.j_zap.winfo_exists() else self.raiz
            certo = certo or messagebox.askyesno("Confirmar grupo", f"{r['grupo']}\n{r.get('pessoas', '')[:300]}\n\nEnviar os PDFs neste grupo?", parent=pai)
            zap.guardar(self.base, aprovado=r["grupo"] if certo else "", ligado=certo)
        self.testando(False)
        self.dizer_zap(erro, "vermelho")

    # ---------------------------------------------------------- lembretes e copia
    def cuidar(self):
        """De hora em hora: certificado, MDF-e esquecido e a copia de seguranca do dia."""
        if self.alertei and time.time() - self.alertei < 3600:
            return
        self.alertei = time.time()
        lista, hoje = avisos.alertas(self.base), datetime.now().date().isoformat()
        texto = "\n".join(t for _, t in lista)
        self.por(self.luz_alerta, text=texto)
        if texto:
            self.faixa_alerta.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        else:
            self.faixa_alerta.grid_remove()
        ja = avisos.ler(self.base).get("avisou", {})
        novos = {k: t for k, t in lista if ja.get(k) != hoje}
        if novos:
            avisos.guardar(self.base, avisou={**ja, **dict.fromkeys(novos, hoje)})
            self.avisar("Lembrete", " ".join(novos.values()), CHAMANDO, "Lembrete: " + " e ".join("certificado digital próximo do vencimento" if k.startswith("cert") else "cópia de segurança externa desatualizada" if k == "copia" else "MDF-e em aberto há dias" for k in novos) + ". Veja na Central.")
        primeira, self.copiei = self.copiei != hoje, hoje

        def copiar():
            if primeira:
                try:
                    historico.copiar(self.base)
                except OSError:
                    vigia.registrar(self.base, "Não consegui fazer a cópia de segurança de hoje.")
            if primeira or pacote.mudou(self.base):  # programa novo neste computador: o outro se atualiza pelo pacote
                try:
                    pacote.montar(self.base)  # o instalador no OneDrive sempre com o programa de hoje
                except OSError:
                    vigia.registrar(self.base, "Não consegui atualizar o pacote de instalação.")
            try:
                historico.levar(self.base)  # de hora em hora, na pasta escolhida pela pessoa
            except OSError:
                if primeira:  # pendrive fora: o lembrete aparece depois de alguns dias
                    vigia.registrar(self.base, "Não consegui gravar a cópia de segurança externa.")

        threading.Thread(target=copiar, daemon=True).start()

    def abrir_copia(self, j):
        self.j_copia = j

        def mudou():
            self.alertei = 0  # tira ou poe a faixa de lembrete

        self.f_copia = historico.JanelaCopia(self.j_copia, self.base, mudou)

    def abrir_avisos(self, j):
        self.j_avisos = j

        def salvou():
            self.alertei, self.aviso = 0, "Avisos salvos."

        self.f_avisos = avisos.Janela(self.j_avisos, self.base, salvou, self.j_config.destroy)

    def sozinha(self):
        """Emissao automatica: a proxima carga liberada comeca sozinha; com XML demais faltando, abre a pagina de baixar."""
        if limite_xml(self.base) is None or self.conferindo or not self.vigia_ligado():
            return
        estado = self.estado_sefaz()
        segura = not self.olhou or pausada(self.base) or estado == "fora" or estado is None and any(not self.presa(x) for x in self.esperando())  # com a SEFAZ caida, carga nova espera o teste
        ordem = sorted(self.todas, key=lambda n: (not self.furou(n), int(n)))  # a escolhida pela pessoa, depois a mais antiga
        if not segura and self.gw is None and self.correio is None and self.cancelando is None:
            for n in ordem:  # interrompida depois do CT-e: a segunda tentativa (a ultima sozinha) ou, sem a rota na tela do GW, ate 3 (emitir.RETOMAR_ROTA)
                e = emissao(self.base, n)
                if e.get("retomada") and not e.get("retomou") and e.get("etapa") != "pronto" and not e.get("aviso") and e["retomada"] <= emitir.daqui_a(0):
                    emitir.anotar(self.base, n, retomou=emitir.daqui_a(0))
                    vigia.registrar(self.base, f"Carga {n}: nova tentativa automática da emissão.")
                    self.emitir(n, auto=True)
                    return
        for n in ordem if self.gw is None and self.correio is None and self.cancelando is None else []:  # o e-mail de cancelamento usa o mesmo GW  # primeiro o que pode sair agora: carga esperando XML nao segura a fila
            c, (codigo, _, falta) = self.todas[n]
            e = emissao(self.base, n)
            if codigo != "pronta" or vigia.antiga(self.base, n) or self.presa(n):
                continue  # quem decide e a pessoa
            if not segura and not e.get("auto") and c["Empresa"] in emitir.SOZINHAS and emitir.vigia_em_dia(self.base, c["Empresa"]):
                self.emitir(n, auto=True)
                return
        aberta = self.todos is not None and self.todos.winfo_exists()
        if aberta and (self.j_danfe is None or self.j_danfe.terminou):
            return  # a janela esta fechando: na proxima volta abre outra
        novas = [n for n in ordem if self.adiantar(n) and not emissao(self.base, n).get("baixar") and not vigia.antiga(self.base, n)]
        itens, linhas = [], []
        for n in novas:
            c, (codigo, _, falta) = self.todas[n]
            emitir.anotar(self.base, n, baixar=datetime.now().isoformat(timespec="seconds"))  # pede uma vez so
            minhas = {x["chave"] for x in notas_principais(self.base, n)}
            chaves = [k for k in c["Faltam"] if k in minhas]
            if falta and len(chaves) <= limite_xml(self.base):
                chaves = [falta]  # as outras podem faltar
            hora = f", liberação às {vigia.liberada_as(self.base, n):%H:%M}" if codigo == "aguarde" else ""
            # celular na hora, com o botao Abrir notebook (15/12/2026: a 0000 foi resolvida em 1 minuto e o aviso de 2 minutos parado nunca saiu)
            self.chamei.add((n, "baixar"))
            self.lembrei[n, "baixar"] = [0, time.time()]
            emitir.anotar(self.base, n, celular=[*emissao(self.base, n).get("celular", []), "baixar"])
            avisos.celular(self.base, f"Carga {n}: " + ("XML da nota principal pendente" if falta else "XMLs pendentes") + (f". Liberação às {vigia.liberada_as(self.base, n):%H:%M}" if codigo == "aguarde" else "") + ". Baixe no Meu Danfe.", True, **self.botao_emitir(n))
            linhas.append(f"Carga {n} ({c['Placa']}): " + (f"XML da nota {int(chaves[0][25:34])}" if len(chaves) == 1 else f"{len(chaves)} XMLs") + hora)
            itens += [(n, c["Placa"], k) for k in chaves]
        if not itens:
            return
        vigia.avisar("XML pendente" if len(itens) == 1 else "XMLs pendentes", "Baixe no Meu Danfe. " + "; ".join(linhas) + ".")
        if aberta:
            self.j_danfe.acrescentar(itens)
            self.todos.lift()
        else:
            self.abrir_lista(itens)

    def adiantar(self, n):
        """Hora de pedir o XML desta carga: ja liberada sem ele, ou faltando ADIANTAR minutos para liberar sem o da nota principal."""
        c, (codigo, _, falta) = self.todas[n]
        return codigo == "baixar" or codigo == "aguarde" and bool(falta) and datetime.now() >= vigia.liberada_as(self.base, n) - timedelta(minutes=ADIANTAR)

    # ---------------------------------------------------------- tela
    def atualizar(self):
        # se o arquivo estiver sendo gravado neste instante, fica com o que ja tinha
        self.resumo = vigia.ler_json(self.base / "Programa" / "resumo.json", self.resumo)
        feitas, limite = ler_feitas(self.base), limite_xml(self.base)
        todas = self.todas = {}
        for c in self.resumo:
            try:
                todas[str(c["Carga"])] = (c, situacao(c, self.base, feitas, limite=limite))
            except OSError:
                continue
        for n, x in vigia.ler_json(vigia.arquivo_sem_xml(self.base), {}).items():  # o Fast Delivery mostra a carga, mas sem as chaves
            if n not in todas:
                todas[n] = ({"Carga": n, "Placa": x["placa"], "Motorista": x["motorista"], "Empresa": x["conta"], "Total": 0, "Tem": 0, "Faltam": [], "Frete": "VERIFICAR", "Avisos": [], "Lojas": x["lojas"], "avisei": x["avisei"]},
                            ("semxml", "XMLs não disponíveis", None))
        self.ver_canceladas()
        for n, x in self.desfazer.items():
            if not x["resolvida"]:
                todas[n] = ({"Carga": n, "Placa": x["placa"], "Motorista": x["motorista"], "Empresa": x["empresa"], "Total": 0, "Tem": 0, "Faltam": [], "Frete": x["frete"] or "VERIFICAR", "Avisos": [], "Lojas": []},
                            ("cancelada", "Cancelada após a emissão", None))
        self.lembrar()
        self.linhas = {n: x for n, x in todas.items() if (x[1][0] == "feita") == (self.pagina == "emitidas")}
        busca = self.busca.get().strip() if self.pagina == "emitidas" else ""
        if busca:  # procura em tudo o que ja foi emitido, mesmo o que a limpeza ja tirou da lista
            self.linhas = {n: self.linhas.get(n) or (historico.como_carga(r), ("feita", "CT-e e MDF-e emitidos" if r["mdfe"] else "CT-e emitido", None)) for n, r in self.hist.items() if historico.combina(r, busca)}
        for codigos, rotulo in self.numeros.items():
            self.por(rotulo, text=str(sum(self.quadro(n, x[1]) in codigos for n, x in todas.items())))
        falta = sum(x[1][0] == "feita" and self.envio(n, x[0])[0] in ("falta", "incerto") for n, x in todas.items())
        self.por(self.t_emitidas, text="Emitidas" + (f"  ({falta} pendente{'s' * (falta != 1)})" if falta else ""))
        ordem = sorted(self.linhas, key=lambda n: (ORDEM.index(self.linhas[n][1][0]), -int(n)))
        if self.sel not in self.linhas:
            self.sel = None  # nada abre sozinho (pedido do usuario em 11/12/2026)
        self.mostrar(ordem)
        self.luz_do_vigia()
        self.luz_da_sefaz()
        self.por(self.recado, text=self.aviso)

    def lembrar(self):
        """Guarda no historico as emitidas que ainda nao estao la, e tira a que a pessoa desmarcou."""
        mudou = False
        for n, (c, s) in self.todas.items():
            e, r = emissao(self.base, n), self.hist.get(n)
            if n in self.desfazer:
                continue  # os documentos existem: continua no historico
            if s[0] != "feita":
                mudou = self.hist.pop(n, None) is not None or mudou
            elif not r or any(r.get(k, "") != e.get(k, "") for k in ("cte", "mdfe", "whatsapp")):
                self.hist[n], mudou = historico.registro(self.base, c, e), True
        if mudou:
            historico.gravar(self.base, self.hist)

    def quadro(self, n, situ):
        """Em qual dos quatro quadros de cima a carga conta."""
        codigo, texto, falta = situ
        if codigo == "parada" and texto in ("Aguardando SEFAZ", "Emissões pausadas"):
            return "aguarde"  # tenta de novo sozinha: nao precisa da pessoa
        if self.gw is not None and self.gw[0] == n and codigo != "feita":
            return "pronta"  # esta sendo emitida: nao precisa da pessoa
        return "baixar" if codigo == "aguarde" and falta else codigo

    @staticmethod
    def por(peca, **k):
        """So mexe na peca se mudou, para a tela nao piscar."""
        if any(peca.cget(c) != x for c, x in k.items()):
            peca.configure(**k)

    def escolhida(self):
        return self.sel

    def escolher(self, n):
        if n in self.linhas:
            self.sel = n
            self.mostrar(self.ordem)

    def clicar(self, n):
        """Clique no cartao: abre, e clicando de novo fecha. O segundo clique de um clique duplo nao conta."""
        if time.time() - self.cliquei < 0.5:
            return
        self.cliquei = time.time()
        if n == self.sel:
            self.sem_pular(n, lambda: (setattr(self, "sel", None), self.mostrar(self.ordem)))
        else:
            self.sem_pular(n, lambda: self.escolher(n))

    def sem_pular(self, n, mudar):
        """Abre ou fecha sem animar (o cartao crescendo fazia a lista tremer, 13/12/2026) e sem a lista pular: o cartao clicado fica no mesmo lugar da tela."""
        q, tela = self.cartoes.get(n, (None,))[0], self.lista._parent_canvas
        try:
            antes = q.winfo_rooty() - tela.winfo_rooty()
        except Exception:
            antes = None
        mudar()
        q = self.cartoes.get(n, (None,))[0]
        if antes is None or q is None or not q.winfo_exists():
            return
        self.lista.update_idletasks()
        altura = self.lista.winfo_reqheight()
        if altura > tela.winfo_height():
            tela.configure(scrollregion=tela.bbox("all"))
            tela.yview_moveto(max(0, q.winfo_y() - antes) / altura)

    def mostrar(self, ordem):
        """Um cartao por carga. So refaz o cartao que mudou."""
        self.fila_da_vez = None
        if self.sel is None:
            self.acoes, self.detalhe = {}, ""
        for n in [n for n in self.cartoes if n not in ordem]:
            self.cartoes.pop(n)[0].destroy()
        for n in ordem:
            conteudo = self.conteudo(n)
            if n not in self.cartoes:
                q = ctk.CTkFrame(self.lista, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
                q.passar = v.destacar_ao_passar(q, ativo=lambda n=n, q=q: n != self.sel and not getattr(q, "piscando", False))
                self.cartoes[n] = (q, None)
            q, antes = self.cartoes[n]
            if antes != conteudo:
                self.cartoes[n] = (q, conteudo)
                self.desenhar_cartao(q, n, conteudo)
        if ordem != self.ordem or any(not self.cartoes[n][0].winfo_manager() for n in ordem):
            for n in ordem:
                self.cartoes[n][0].pack_forget()
            for n in ordem:
                self.cartoes[n][0].pack(fill="x", pady=(0, 10), padx=(0, 8))
        self.ordem = ordem
        for n in ordem:  # acabou de ficar pronta: a borda acende em verde uma vez
            codigo = self.linhas[n][1][0]
            if self.codigos.get(n) not in (None, "pronta", "feita") and codigo == "pronta" and n != self.sel:
                v.piscar(self.cartoes[n][0])
            self.codigos[n] = codigo
        if ordem:
            self.vazio.pack_forget()
        else:
            self.por(self.vazio, text="Nenhum resultado encontrado." if self.pagina == "emitidas" and self.busca.get().strip() else "Nenhuma carga pendente." if self.pagina == "cargas"
                     else "Nenhuma carga emitida.")
            self.vazio.pack(pady=60)

    def conteudo(self, n):
        """Tudo o que o cartao mostra: (etiqueta, tom, linha de dados, avisos, botoes). So o escolhido tem avisos e botoes."""
        c, (codigo, situ, falta) = self.linhas[n]
        emitindo = self.gw is not None and self.gw[0] == n
        envio = self.envio(n, c)[0] if codigo == "feita" and n not in self.desfazer else ""
        rotulo, tom = ("Emitindo", "amarelo") if emitindo else {"falta": ("Envio pendente", "amarelo"), "enviada": ("Enviada ao WhatsApp", "verde"), "grupo": ("Enviada ao WhatsApp", "verde"),
                                                                                  "indo": ("Enviando ao WhatsApp", "amarelo"), "incerto": ("Verificar envio", "amarelo")}.get(envio, (situ, TONS[codigo]))
        if codigo != "feita" and self.fila_da_vez is None:
            self.fila_da_vez = self.na_fila()  # uma leitura por desenho da lista, nao uma por cartao
        fila = self.fila_da_vez if codigo != "feita" else []
        if n in fila and self.furou(n) and len(fila) > 1 and not emitindo:
            rotulo = f'Prioridade  •  {rotulo}'
        presa = self.presa(n) if codigo in ("pronta", "aguarde", "parada", "baixar") and not emitindo else ""
        tardia = codigo in ("pronta", "aguarde", "baixar") and not emitindo and vigia.antiga(self.base, n)
        if presa:
            rotulo, tom = "Emissão suspensa", "vermelho"
        elif tardia and codigo == "pronta":
            rotulo, tom = "Confirmar emissão", "amarelo"
        elif codigo == "feita" and n in self.desfazer:
            rotulo, tom = "Cancelada no Fast Delivery", "vermelho"
        elif codigo == "feita" and dacte.divergente(emissao(self.base, n).get("dacte")):
            rotulo, tom = "Divergência no CT-e", "vermelho"  # conferencia do PDF (dacte.py)
        frete = "a verificar" if c["Frete"] == "VERIFICAR" else "R$ " + f"{Decimal(c['Frete'].replace(',', '.')):,.2f}".translate(str.maketrans(",.", ".,"))
        notas = "" if codigo == "feita" else f"{c['Total']} notas   •   "
        dados = (c["Placa"], c["Motorista"], f"Carga {n}   •   {notas}Frete {frete}{' (carga seca)' if c.get('Seca') else ''}   •   {c['Empresa']}")
        if codigo == "semxml":
            dados = (*dados[:2], f"Carga {n}   •   {c['Empresa']}")
            return rotulo, tom, dados, *((("O Fast Delivery não mostra as chaves das notas desta carga. Assim que elas aparecerem, a carga será atualizada automaticamente.", pedido_de_xml(c)), ("pedir",)) if n == self.sel else (None, None))
        if codigo == "cancelada":
            dados = (*dados[:2], f"Carga {n}   •   {c['Empresa']}")
            if n != self.sel:
                return rotulo, tom, dados, None, None
            x, br = self.desfazer[n], lambda t, horas: f"{datetime.fromisoformat(t) + timedelta(hours=horas):%d/%m às %H:%M}"
            prazos = [f"{nome} até {br(x[k], horas)}" for nome, k, horas in (("MDF-e", "mdfe_em", 24), ("CT-e", "cte_em", 168)) if x[k]]
            textos = [f"Cancelada no Fast Delivery em {br(x['em'], 0)}. {self.o_que_cancelar(n)}"] + (["Prazo usual de cancelamento: " + "; ".join(prazos) + "."] if prazos else [])
            if self.sozinha_no_gw(x) or x.get("gw_cancelado"):  # o automatico cuida: sem botao de confirmar
                fim = "As emissões automáticas deste caminhão voltam depois do cancelamento no GW." if self.sozinha_no_gw(x) else ""
                return rotulo, tom, dados, (*textos[:1 if x.get("gw_cancelado") else 2], *([fim] if fim else [])), (("pasta",) if any(self.pasta_placa().glob("*.pdf")) else ())
            return rotulo, tom, dados, (*textos, "As emissões automáticas deste caminhão estão suspensas até a confirmação."), ("resolvida",) + (("pasta",) if any(self.pasta_placa().glob("*.pdf")) else ())
        if n != self.sel:
            return rotulo, tom, dados, None, None
        avisos, faltam = [], len(c.get("Faltam") or [])
        e = emissao(self.base, n)
        if codigo == "feita":
            r = self.hist.get(n) or historico.registro(self.base, c, e)
            tempo = historico.resumo_do_tempo(r)
        else:
            tempo = historico.linha_do_tempo(historico.momentos(self.base, c, e), e.get("sefaz_desde", ""))
        if tempo:
            avisos.append(tempo)
        if codigo == "feita" and e.get("dacte") and not e["dacte"].get("ok", True):
            avisos.append(("Divergência no CT-e: " if dacte.divergente(e["dacte"]) else "Conferência automática do CT-e não realizada: ")
                          + "; ".join(t for _, t in e["dacte"].get("erros", [])) + ". Nada foi alterado no GW.")
        if presa:
            avisos.append(f"A carga {presa} deste caminhão foi cancelada após a emissão. Confirme o cancelamento dos documentos para liberar esta carga.")
        if tardia:
            avisos.append("Carga recebida com atraso. Verifique no GW se o CT-e já foi emitido.")
        parou = emissao(self.base, n).get("aviso")
        if e.get("sefaz") and codigo != "feita" and not emitindo:
            avisos.append((f"CT-e {e['cte']} salvo. " if e.get("cte") else "") + ("A transmissão será feita quando as emissões forem retomadas." if pausada(self.base)
                                                                                 else "A transmissão será feita automaticamente quando a SEFAZ for restabelecida."))
        elif parou and codigo != "feita" and not emitindo:
            avisos.append(parou[:1].upper() + parou[1:])
        if emissao(self.base, n).get("fora") and codigo != "feita":
            avisos.append(f"Notas de outro CNPJ, não incluídas: {', '.join(emissao(self.base, n)['fora'])}")
        if falta:
            avisos.append("Clique em Baixar XML, cole a chave no Meu Danfe (Ctrl+V), clique em BUSCAR e baixe o arquivo.")
        if codigo != "feita":  # placa e transportadora da nota: no cartao aberto desde 15/12/2026 (o Resumo das notas saiu do menu)
            avisos += [a for a in (c.get("Avisos") or []) if not any(x in a for x in ("nota(s) sem XML", "NÃO EMITA"))]
        livre, b = self.gw is None, []
        if envio == "falta":
            avisos.append("Clique em Enviar ao WhatsApp, abra o grupo, cole com Ctrl+V e envie.")
            b.append("whats")
        elif envio == "incerto":
            avisos.append("Envio não confirmado. Verifique o grupo: se os PDFs chegaram, clique em Confirmar envio.")
            b += ["whats", "chegou"]
        if codigo == "parada" and livre:
            b.append("continuar")
        elif codigo == "pronta" and livre:
            b.append("emitir")
        if n in fila and len(fila) > 1 and not self.furou(n) and not emitindo:
            b.append("primeiro")
        if codigo != "feita" and not emitindo and not e.get("cte") and seca.de_frio(frota.ler(self.base).get(c["Placa"], {}).get("veiculo")):
            b.append("fria" if c.get("Seca") else "seca")  # caminhao de frio com carga seca: frete da tabela seca (16/12/2026)
        if falta and codigo != "feita":
            b += ["baixar", "pedir"]
        if faltam and codigo == "baixar":  # com o XML da maior nota os outros nao fazem falta
            b.append("todos")
        if codigo == "baixar" and livre and {x["chave"] for x in notas_principais(self.base, n)} - set(c.get("Faltam") or []):
            b.append("mesmo")  # ja ha pelo menos um XML
        if any(self.pasta_placa().glob("*.pdf")):
            b.append("pasta")
        if not emitindo and n in self.todas and n not in self.desfazer and e.get("etapa") != "pronto":  # a emitida pelo programa nao tem o que desfazer
            b.append("desfazer" if codigo == "feita" else "feita")
        return rotulo, tom, dados, tuple(avisos[:7]), tuple(b)

    def desenhar_cartao(self, q, n, conteudo):
        rotulo, tom, (placa, motorista, linha), avisos, botoes = conteudo
        for w in q.winfo_children():
            w.destroy()
        aberto = botoes is not None
        v.animar(q, "borda", 0, lambda x: None)  # para o brilho da borda: quem manda agora e o cartao
        q.piscando = False
        q.configure(border_width=2 if aberto else 1, border_color=v.ACAO if aberto else v.BORDA)
        cima = ctk.CTkFrame(q, fg_color="transparent", cursor="hand2")
        cima.pack(fill="x", padx=16, pady=12)
        v.placa(cima, placa).pack(side="left", padx=(0, 14))
        v.etiqueta(cima, rotulo, tom).pack(side="right")
        nomes = ctk.CTkFrame(cima, fg_color="transparent")
        nomes.pack(side="left", fill="x", expand=True)
        v.texto(nomes, motorista, 15, True).pack(fill="x")
        v.texto(nomes, linha, 12, cor=v.SUAVE).pack(fill="x", pady=(2, 0))
        self.clicavel(cima, lambda e: self.clicar(n))
        for w in self.partes(cima):
            w.bind("<Enter>", q.passar[0], add="+")
            w.bind("<Leave>", q.passar[1], add="+")
        if not aberto:
            return
        self.detalhe, self.acoes = "\n".join(avisos), {}
        corpo = ctk.CTkFrame(q, fg_color="transparent", corner_radius=0)
        corpo.pack(fill="x", padx=3, pady=(0, 12))  # longe dos cantos arredondados: o quadro cobria a borda neles
        for a in avisos:
            v.texto(corpo, a, 13, cor=v.SUAVE, wraplength=700).pack(fill="x", padx=16, pady=(0, 6))
        baixo = ctk.CTkFrame(corpo, fg_color="transparent", height=1)
        baixo.pack(fill="x", padx=14, pady=(4, 2))
        rotulos = {"continuar": ("Continuar emissão", self.preencher), "emitir": ("Emitir CT-e e MDF-e", self.preencher), "mesmo": ("Emitir mesmo assim", self.preencher), "baixar": ("Baixar XML", self.baixar),
                   "todos": ("Baixar todos os XMLs", self.baixar_todos), "pasta": ("Abrir PDFs", lambda: os.startfile(self.pasta_placa())),
                   "whats": ("Enviar ao WhatsApp", self.whats), "chegou": ("Confirmar envio", self.chegou), "primeiro": ("Priorizar", self.primeiro), "seca": ("Carga seca", self.trocar_seca), "fria": ("Carga fria", self.trocar_seca), "pedir": ("Solicitar XMLs", self.pedir_xmls), "resolvida": ("Confirmar cancelamento", self.resolver),
                   "feita": ("Marcar como emitida", self.marcar), "desfazer": ("Marcar como não emitida", self.marcar)}
        for i, nome in enumerate(botoes):
            t, acao = rotulos[nome]
            self.acoes[nome] = v.botao(baixo, t, acao, principal=i == 0 and nome in ("continuar", "emitir", "baixar", "whats", "pedir", "resolvida"), height=36)
            self.acoes[nome].pack(side="left", padx=(0, 8))

    def partes(self, peca):
        return [peca] + [x for w in peca.winfo_children() for x in self.partes(w)]

    def clicavel(self, peca, acao):
        peca.bind("<Button-1>", acao)
        for w in peca.winfo_children():
            self.clicavel(w, acao)
    # ---------------------------------------------------------- botoes
    def pasta_placa(self):
        c = self.linhas[self.escolhida()][0]
        return self.base / c["Empresa"] / c["Placa"]

    def baixar(self):
        falta = self.linhas[self.escolhida()][1][2]
        if not falta:
            return
        self.tentadas.discard(falta)
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(falta)
        self.raiz.update()
        danfe.abrir_site()
        self.aviso = f"Chave da nota {int(falta[25:34])} copiada. Aguardando o XML em Downloads..."
        self.por(self.recado, text=self.aviso)

    def pedir_xmls(self):
        """Copia o pedido e mostra o WhatsApp. A pessoa escolhe a conversa e envia."""
        self.raiz.clipboard_clear()
        c, (codigo, _, _) = self.linhas[self.escolhida()]
        self.raiz.clipboard_append(pedido_de_xml(c) if codigo == "semxml" else pedido_da_maior(self.base, c))
        self.raiz.update()
        whatsapp.abrir()
        self.aviso = "Mensagem copiada. No WhatsApp, abra a conversa, cole com Ctrl+V e envie."
        self.por(self.recado, text=self.aviso)

    def baixar_todos(self):
        n = self.escolhida()
        if self.todos is not None and self.todos.winfo_exists():
            if self.j_danfe is not None and not self.j_danfe.terminou:
                self.j_danfe.acrescentar([(n, self.todas[n][0]["Placa"], k) for k in self.linhas[n][0]["Faltam"]])
            self.todos.lift()
            return
        self.abrir_baixar(n, self.linhas[n][0]["Faltam"])

    def abrir_baixar(self, n, chaves):
        self.abrir_lista([(n, self.todas[n][0]["Placa"], k) for k in chaves])

    def abrir_lista(self, itens):
        """Uma janela so para os XMLs de todas as cargas paradas."""
        self.todos = v.janela(self.raiz, "Baixar no Meu Danfe", solta=True)
        self.j_danfe = danfe.Janela(self.todos, itens, self.baixados, ao_terminar=lambda: (self.conferir_fn(), True)[1])
        danfe.abrir_site()

    def preencher(self):
        n = self.escolhida()
        presa = self.presa(n)
        if presa and not messagebox.askyesno("Emissão suspensa", f"A carga {presa} deste caminhão foi cancelada após a emissão e o cancelamento ainda não foi confirmado.\n\nDeseja emitir a carga {n} mesmo assim?", parent=self.raiz):
            return
        if self.gw is None and n in self.linhas and self.pode_emitir() and self.gw is None:
            self.emitir(n)

    def emitir(self, n, auto=False):
        if self.correio is not None and self.correio.poll() is None or self.cancelando is not None:  # usam o mesmo GW: juntos travariam
            if not auto:
                messagebox.showinfo("Emissão", "Aguarde o cancelamento ou o e-mail de CT-e cancelado em andamento (1 a 3 minutos) e clique de novo.", parent=self.raiz)
            return
        c = self.todas[n][0]
        # marca antes de comecar: se a Central fechar no meio, nao recomeca sozinha
        emitir.anotar(self.base, n, aviso="", sefaz="", **({"auto": datetime.now().isoformat(timespec="seconds")} if auto else {}))
        chamar = lambda texto: (auto or not na_frente()) and self.avisar("Ação necessária", f"Carga {n}: {texto}", CHAMANDO, f"Carga {n}: {avisos.motivo(texto)}.")
        self.auto = auto
        self.gw = (n, conversa.Janela(self.raiz, f"Carga {n} - {c['Placa']}", [PROGRAMA / "gw.py", n], None, auto, chamar))
        self.aviso = f"Emitindo a carga {n}..."
        self.atualizar()

    def configuracoes(self, aba=None):
        """Os ajustes numa janela so, uma aba para cada (15/12/2026: eram cinco itens no menu)."""
        if self.j_config is not None and self.j_config.winfo_exists():
            if aba:
                self.mostrar_aba(aba)
            self.j_config.lift()
            return
        j = self.j_config = v.janela(self.raiz, "Configurações")
        self.s_abas = v.escolha(j, list(ABAS), self.mostrar_aba)
        self.s_abas.pack(fill="x", padx=20, pady=(20, 0))
        self.abas = {}
        for nome, montar in zip(ABAS, (self.automatica, self.whats_auto, self.abrir_avisos, self.abrir_copia, self.contas)):
            montar(self.abas.setdefault(nome, ctk.CTkFrame(j, fg_color="transparent")))
        self.mostrar_aba(aba or ABAS[0])

    def mostrar_aba(self, aba):
        for f in self.abas.values():
            f.pack_forget()
        self.abas[aba].pack(fill="both", expand=True)
        self.s_abas.escolher(aba)

    def automatica(self, j):
        """Aba para ligar, desligar e escolher quantos XMLs podem faltar."""
        arq = self.base / "Programa" / "vigia.json"
        cfg = vigia.ler_json(arq, {})
        self.j_auto = j
        q = v.cartao(j)
        q.pack(fill="x", padx=20, pady=(20, 14))
        liga = self.s_auto = ctk.CTkSwitch(v.ajuste(q, "Emitir automaticamente", "CT-e e MDF-e, assim que a carga é liberada", 290), text="", width=44, progress_color=v.ACAO)
        liga.pack()
        if cfg.get("emissao_automatica"):
            liga.select()
        campo = self.e_auto = ctk.CTkEntry(v.ajuste(q, "Limite de XMLs pendentes", "O XML da nota de maior valor é obrigatório quando define o produto.", 290), width=64, height=34, justify="center", font=v.fonte(14), fg_color=v.CAMPO, border_color=v.BORDA, text_color=v.TEXTO, border_width=1)
        campo.insert(0, str(cfg.get("max_xml_faltando", FALTAR)))
        campo.pack()
        erro = v.texto(j, "", 12, cor=v.TONS["vermelho"][1])

        def salvar():
            if not campo.get().strip().isdigit():
                erro.configure(text="Informe apenas números.")
                erro.pack(fill="x", padx=24, pady=(0, 14))
                return
            novo = {**vigia.ler_json(arq, {}), "emissao_automatica": bool(liga.get()), "max_xml_faltando": int(campo.get())}
            vigia.gravar(arq, json.dumps(novo, ensure_ascii=False))
            self.j_config.destroy()
            self.aviso = "Emissão automática " + ("ativada." if novo["emissao_automatica"] else "desativada.")
            self.atualizar()

        self.b_auto = v.botao(j, "Salvar", salvar, principal=True, width=120)
        self.b_auto.pack(side="bottom", anchor="e", padx=24, pady=(0, 20))

    def complementar(self):
        """Nao depende da carga escolhida: o formulario pergunta a empresa e o CT-e original."""
        if self.em_espera():
            pass
        elif self.gw is not None:
            self.aviso = "Aguarde a conclusão da emissão em andamento."
            self.por(self.recado, text=self.aviso)
        elif self.j_compl is not None and self.j_compl.winfo_exists():
            self.j_compl.lift()
        else:
            self.j_compl = v.janela(self.raiz, complementar.TITULO)
            self.f_compl = complementar.Formulario(self.j_compl, gw.lojas_conhecidas(self.base), self.abrir_complementar)

    def abrir_complementar(self, dados):
        if self.gw is None and self.pode_emitir() and self.gw is None:
            self.gw = (COMPLEMENTAR, conversa.Janela(self.raiz, f"CT-e complementar do {dados['original']} - {dados['empresa']}", [PROGRAMA / "complementar.py"], dados))
            self.aviso = f"Emitindo o CT-e complementar do {dados['original']}, {dados['empresa']}..."
        self.atualizar()

    def contas(self, j):
        self.j_contas = j
        cofre.Janela(j, vigia.ler_json(self.base / "Programa" / "vigia.json", {}).get("contas", ["Empresa A"]), self.contas_salvas, self.j_config.destroy)

    def contas_salvas(self):
        self.aviso = "Contas salvas no cofre do Windows."
        if self.vigia_ligado():
            (self.base / "Programa" / vigia.VERIFICAR).touch()  # se esperava login, entra agora
        self.atualizar()

    def envio(self, n, c):
        """('falta' ou 'enviada', PDFs) de uma carga emitida; ('', []) se os dois PDFs nao estiverem na pasta."""
        e = emissao(self.base, n)
        arquivos = whatsapp.pdfs(self.base, c, e)
        z = e.get("zap")
        indo = z in ("fila", "enviando", "pedi") and zap.ligado(self.base) or self.repetir_zap(e)
        return ("grupo" if z == "enviado" else "enviada" if e.get("whatsapp") else "indo" if indo else "incerto" if z == "incerto" else "falta") if arquivos else "", arquivos

    def chegou(self):
        n = self.escolhida()
        emitir.anotar(self.base, n, zap="enviado", whatsapp=datetime.now().isoformat(timespec="seconds"))
        self.atualizar()

    def whats(self):
        """So copia os PDFs e mostra o WhatsApp: o grupo e o envio sao da pessoa."""
        n = self.escolhida()
        arquivos = self.envio(n, self.linhas[n][0])[1]
        try:
            whatsapp.copiar(arquivos, lambda: self.coladas.append(n))
        except OSError as x:
            self.aviso = f"Não foi possível copiar os PDFs: {x}."
        else:
            self.aviso = "PDFs copiados. No WhatsApp, abra o grupo, cole com Ctrl+V e envie."
            whatsapp.abrir()
        self.atualizar()

    def ver_coladas(self):
        while self.coladas:
            n = self.coladas.pop(0)
            emitir.anotar(self.base, n, whatsapp=datetime.now().isoformat(timespec="seconds"))
            self.aviso = f"Carga {n}: PDFs colados no WhatsApp. Confirme o envio no grupo."

    def marcar(self):
        n = self.escolhida()
        feitas = ler_feitas(self.base)
        if n in feitas:
            feitas.discard(n)
        elif messagebox.askyesno("CT-e emitido", f"O CT-e da carga {n} ({self.linhas[n][0]['Placa']}) já foi transmitido?", parent=self.raiz):
            feitas.add(n)
        gravar_feitas(self.base, feitas)
        self.atualizar()

    def fechar(self):
        if self.zap is not None or self.ensaio is not None:
            messagebox.showinfo("WhatsApp", "Aguarde a conclusão do envio ao WhatsApp.", parent=self.raiz)
            return
        if self.gw is not None:  # a emissao conversa com esta janela: fechar no meio a cortaria
            messagebox.showinfo("Emissão em andamento", "Conclua ou interrompa a emissão antes de fechar a Central.", parent=self.raiz)
            return
        if not messagebox.askokcancel("Fechar a Central", "O monitoramento e as emissões automáticas serão interrompidos.\n\nPara mantê-los ativos, minimize a janela.\n\nDeseja fechar?", parent=self.raiz):
            return
        if self.vigia_ligado():
            (self.base / "Programa" / vigia.PARAR).touch()
        computador.sair(self.base, self.desde, apagar=not self.outro)  # o outro computador ja pode assumir; a Saude dele ve esta como fechada
        self.raiz.destroy()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, default=PROGRAMA.parent)
    ap.add_argument("--atualizada", action="store_true")  # reaberta pela atualizacao automatica: espera a anterior fechar
    args = ap.parse_args()
    base = args.base
    if args.atualizada:
        atualizar.esperar_fechar("Local\\CentralDeCargas", vigia.ligado)
    elif Path(base).resolve() == PROGRAMA.parent.resolve() and not vigia.ligado("Local\\CentralDeCargas"):
        try:  # ao abrir: se o pacote no OneDrive tem programa mais novo, troca antes de comecar
            pasta = pacote.destino(base)
            m = atualizar.nova(base, pasta / "arquivos.zip") if pasta else None
            if m:
                mudou = atualizar.aplicar(base, pasta / "arquivos.zip", m)
                vigia.registrar(base, f"Programa atualizado pelo pacote ao abrir ({len(mudou)} arquivos).")
                atualizar.reabrir(base)
                return 0
        except (OSError, ValueError, KeyError) as e:
            vigia.registrar(base, f"Atualização automática não aplicada: {e}")
    ctk.set_appearance_mode(vigia.ler_json(base / "Programa" / "visual.json", {}).get("tema", "light"))
    raiz = ctk.CTk()
    if (PROGRAMA / "central.ico").exists():
        raiz.iconbitmap(PROGRAMA / "central.ico")
    if not vigia.travar("Local\\CentralDeCargas"):
        raiz.withdraw()
        messagebox.showinfo("Central de Cargas", "A Central já está aberta na barra de tarefas.")
        return 0
    manter_acordado()
    Central(raiz, base, danfe.Baixados(danfe.PASTAS))
    raiz.after(100, lambda: raiz.state("zoomed"))  # depois que a janela aparece: antes, o CustomTkinter desfaz
    raiz.mainloop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        messagebox.showerror("Central de Cargas", f"A Central não abriu:\n{e}")
        raise
