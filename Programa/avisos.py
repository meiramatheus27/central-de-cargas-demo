"""Avisos no celular (aplicativo gratuito ntfy), lembrete do certificado digital e MDF-e esquecido aberto.

O canal do celular e publico para quem souber o nome dele: por isso o nome e sorteado, e so vai o numero da carga com uma frase pronta daqui (motivo), nunca placa, motorista, valor ou loja."""
import json
import re
import secrets
import threading
import time
import urllib.request
from datetime import date, datetime

import customtkinter as ctk

import emitir
import vigia
import visual as v

SERVIDOR = "https://ntfy.sh"
RENOVAR, SILENCIO = 15 * 60, 40  # de quanto em quanto tempo a Central da sinal de vida (s); minutos sem sinal ate o celular avisar
RESUMO = "23:59"
REENVIAR = (60, 120, 300, 600)  # segundos de espera entre as tentativas de um aviso que nao saiu
ANTES, ABERTO, SEM_COPIA = 30, 5, 3  # dias antes do vencimento do certificado; dias com o MDF-e aberto; dias sem a copia de seguranca externa


def arquivo(base):
    return base / "Programa" / "avisos.json"


def ler(base):
    return vigia.ler_json(arquivo(base), {})


def guardar(base, **dados):
    tudo = {**ler(base), **dados}
    vigia.gravar(arquivo(base), json.dumps(tudo, ensure_ascii=False, indent=1))
    return tudo


# (o que procurar no texto da Central, a frase que vai para o celular). A primeira que servir
FRASES = [(re.compile(a, re.I | re.S), b) for a, b in (
    # perguntas
    (r"n[ãa]o vi o resultado", "envio anterior sem confirmação. Verifique no GW e responda na Central"),
    (r"nos últimos 20 minutos", "confirme a situação da carga no Fast Delivery e responda na Central"),
    (r"qual é a série|saber a série", "série do MDF-e não informada. Responda na Central"),
    (r"falta encerrar o MDF-e|ficar encerrado", "MDF-e anterior do caminhão não foi encerrado. Encerre no GW"),
    (r"CIOT.*(consulta respondeu|confira o CIOT)|confira o CIOT", "CIOT com resposta inesperada. Verifique na Central"),
    (r"não carregou a rota", "o GW não carregou a rota do MDF-e. Clique em Continuar emissão na Central"),
    (r"mais de uma rota", "mais de uma rota para o destino. Escolha na Central"),
    (r"\brota\b", "rota não cadastrada no GW. Responda na Central"),
    (r"MOTORISTA:", "motorista não informado no CT-e. Resolva na janela do GW"),
    (r"pediu login|entre no gw", "login necessário no GW"),
    # erros
    (r"divergência no CT-e", "divergência no CT-e. Confira na Central"),
    (r"foi emitido para a carga", "CT-e com as mesmas notas emitido para carga cancelada. Aguarde o cancelamento no GW"),
    (r"CANCELADA", "cancelada no Fast Delivery. Use a nova carga"),
    (r"já existe CT-e no GW", "já existe CT-e no GW com as mesmas notas. Verifique antes de emitir"),
    (r"mais de 50 MDF-es|manifestos com o CT-e", "há manifestos a verificar no GW"),
    (r"VERIFICAR", "frete a verificar"),
    (r"soma das notas|dados inconsistentes|não são as mesmas da carga|não tem valor e peso", "notas divergentes do Fast Delivery"),
    (r"XML de nenhuma nota", "XML da nota principal pendente"),
    (r"ICMS de |qual, para pôr o ICMS", "ICMS não definido para o estado de destino. O CT-e não foi salvo"),
    (r"CIOT não apareceu", "CIOT não gerado. O MDF-e não foi transmitido"),
    (r"não vi o CT-e aparecer", "CT-e não localizado no GW. Verifique antes de tentar novamente"),
    (r"não vi o MDF-e aparecer|ainda não vi a confirmação|não achei o MDF-e", "MDF-e sem confirmação. Verifique no GW antes de tentar novamente"),
    (r"o CT-e \d+ está ", "CT-e ainda não autorizado. Verifique na Central"),
    (r"não duplicar", "emissão interrompida para evitar duplicidade. Verifique no GW"),
    (r"PDF|DACTE|deixa imprimir", "PDF não foi salvo"),
    (r"um dia inteiro", "SEFAZ indisponível há 24 horas. Tentativas automáticas encerradas"),
    (r"não consegui confirmar que o GW", "empresa aberta no GW não confirmada"),
    (r"você pediu para parar", "emissão interrompida na Central"),
    (r"falhou no meio|interrompida inesperadamente", "emissão interrompida inesperadamente. Verifique no GW o que já foi concluído"),
    (r"não respondeu|timeout|timed out|net::", "o GW não respondeu"),
    (r"a tela mudou|outro (CT-e |manifesto )?marcado", "tela do GW alterada durante o envio. Emissão interrompida"),
)]
NEGOU = re.compile(r"SEFAZ NEGOU o (CT-e|MDF-e|[^:]{0,40}?)(?: (\d{1,6}))?: (.*)", re.I | re.S)
NAO_BATEU = re.compile(r"(CT-e|MDF-e) NÃO foi salvo")  # so em maiusculas: "nao foi salvo" aparece em outros erros


def motivo(texto):
    """O problema dito sem nada da carga. O que nao conheco vira uma frase geral: o texto original nunca e mandado."""
    texto = " ".join(str(texto or "").split())
    m = NEGOU.search(texto)
    if m:
        codigo = re.search(r"\b(\d{3})\b", m[3])
        return f"SEFAZ rejeitou o {'MDF-e' if 'MDF' in m[1].upper() else 'CT-e'}" + (f" {m[2]}" if m[2] else "") + (f" (rejeição {codigo[1]})" if codigo else "") + ". Veja o motivo na Central"
    m = NAO_BATEU.search(texto)
    if m:
        return f"{m[1]} não foi salvo: dados divergentes. Veja os detalhes na Central"
    return next((frase for procura, frase in FRASES if procura.search(texto)), "emissão interrompida. Veja o motivo na Central")


# Botao dos avisos urgentes: abre a Area de Trabalho Remota do Chrome no celular, para resolver no notebook (ex.: baixar o XML no Meu Danfe)
ACESSO = "https://remotedesktop.google.com/access"
# Botao Pausar emissoes (15/12/2026): o celular manda "pausar" num canal irmao, que a Central le a cada minuto (comandos).
# So pausa: quem souber o nome do canal nao consegue emitir nem retomar nada. Retomar e na Central.
PAUSAR = "pausar"
# Botao Emitir sem o XML (18/12/2026, pedido do usuario): o mesmo que "Emitir assim mesmo" na Central, para a carga que espera o XML da maior nota
# e ja tem algum XML. Manda "emitir <carga>" no canal irmao; a Central so aceita para carga nessa situacao e emite pela emissao automatica
# (pausa, SEFAZ e caminhao com cancelamento pendente continuam segurando). Quem souber o nome do canal tambem poderia apertar: o usuario aceitou.
EMITIR = "emitir"


def canal_comando(canal):
    return f"{canal}-comando"


def mandar(canal, texto, urgente=False, pausar=False, emitir=None):
    """urgente: mostra o sinal de atencao e o botao Abrir notebook. So para o que depende da pessoa.
    Prioridade normal (16/12/2026, pedido do usuario): no celular dele as de prioridade alta chegam ao ntfy mas nao aparecem.
    pausar: poe o botao Pausar emissoes. Vai em JSON para os acentos dos botoes chegarem certos."""
    acoes = [{"action": "view", "label": "Abrir notebook", "url": ACESSO, "clear": True}] if urgente else []
    if pausar:
        acoes.append({"action": "http", "label": "Pausar emissões", "url": f"{SERVIDOR}/{canal_comando(canal)}", "method": "POST", "body": PAUSAR, "clear": True})
    if emitir:
        acoes.append({"action": "http", "label": "Emitir sem o XML", "url": f"{SERVIDOR}/{canal_comando(canal)}", "method": "POST", "body": f"{EMITIR} {emitir}", "clear": True})
    dados = {"topic": canal, "title": "Central de Cargas", "message": texto, **({"tags": ["warning"]} if urgente else {}), **({"actions": acoes} if acoes else {})}
    pedido = urllib.request.Request(SERVIDOR, data=json.dumps(dados, ensure_ascii=False).encode("utf-8"), headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"})
    urllib.request.urlopen(pedido, timeout=20).read()


def comandos(canal, desde):
    """Botoes apertados no celular desde 'desde' (hora unix): [(hora, id, texto)], do mais antigo para o mais novo."""
    pedido = urllib.request.Request(f"{SERVIDOR}/{canal_comando(canal)}/json?poll=1&since={int(desde)}", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(pedido, timeout=20) as r:
        linhas = [json.loads(x) for x in r.read().decode("utf-8").splitlines() if x.strip()]
    return sorted((int(m.get("time", 0)), m.get("id", ""), str(m.get("message", "")).strip().lower()) for m in linhas if m.get("event") == "message")


def sinal(canal, vivo=True):
    """Aviso de Central parada: fica agendada no ntfy uma mensagem para daqui a 40 minutos, e cada sinal de vida troca a anterior por outra.
    Se o computador desligar, a internet cair ou a Central fechar, ninguem renova e ela chega. O ntfy gratuito aceita 250 mensagens por dia: 15 minutos da 96."""
    texto = f"Central sem resposta desde {datetime.now():%H:%M}. O monitoramento e as emissões estão parados. Verifique o computador."
    cabecalho = {"Title": "Central de Cargas", "User-Agent": "Mozilla/5.0", **({"At": f"{SILENCIO}m", "Tags": "warning"} if vivo else {})}
    pedido = urllib.request.Request(f"{SERVIDOR}/{canal}/central-parada", data=texto.encode("utf-8") if vivo else None, headers=cabecalho, method="POST" if vivo else "DELETE")
    urllib.request.urlopen(pedido, timeout=20).read()


def hora(t):
    """'HH:MM', '' se vazio ou None se nao for uma hora."""
    try:
        return datetime.strptime(t.strip(), "%H:%M").strftime("%H:%M") if t.strip() else ""
    except ValueError:
        return None


def celular(base, texto, urgente=False, pausar=None, emitir=None):
    """Manda sem travar a tela. Se falhar, o aviso do Windows ja foi dado. pausar=None: o botao Pausar vai se as emissoes nao estiverem pausadas."""
    c = ler(base)
    if not c.get("celular") or not c.get("canal"):
        return
    if pausar is None:
        pausar = not vigia.ler_json(base / "Programa" / "vigia.json", {}).get("pausada")

    def trabalho():
        # 17/12/2026: logo depois de o notebook voltar do modo de espera a internet ainda nao estava pronta e 2 avisos se perderam.
        # Tenta de novo 1, 2, 5 e 10 minutos depois; o atrasado leva a hora em que aconteceu.
        feito = datetime.now()
        for espera in (0,) + REENVIAR:
            time.sleep(espera)
            try:
                mandar(c["canal"], texto if espera == 0 else f"{texto} (aviso das {feito:%H:%M})", urgente, pausar, **({"emitir": emitir} if emitir else {}))
                return
            except Exception:
                pass
        vigia.registrar(base, "Não consegui mandar o aviso para o celular.")

    threading.Thread(target=trabalho, daemon=True).start()


def data_br(t):
    try:
        return datetime.strptime(t.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def alertas(base, hoje=None):
    """[(chave, texto)] do que a pessoa precisa resolver fora da Central."""
    hoje, saida = hoje or date.today(), []
    for empresa, d in ler(base).get("certificados", {}).items():
        dias = (date.fromisoformat(d) - hoje).days
        if dias <= ANTES:
            quando = f"vence em {dias} dia{'s' * (dias != 1)}" if dias > 0 else "vence HOJE" if dias == 0 else "está VENCIDO"
            saida.append((f"certificado {empresa}", f"O certificado digital da {empresa} {quando} ({date.fromisoformat(d):%d/%m/%Y}). Renove para continuar emitindo."))
    for empresa, x in vigia.ler_json(base / "Programa" / "mdfe_abertos.json", {}).items():
        velhos = [m for m in x["abertos"] if (hoje - date.fromisoformat(m["data"])).days >= ABERTO]
        if velhos and x.get("falhou"):  # 16/12/2026: a Central encerra sozinha; o lembrete e so para quando nao conseguiu
            saida.append((f"mdfe {empresa}", f"MDF-e em aberto há {ABERTO} dias ou mais ({empresa}): " + ", ".join(f"{m['numero']} ({m['placa']}, {date.fromisoformat(m['data']):%d/%m})" for m in velhos[:4])
                          + (f" e mais {len(velhos) - 4}" if len(velhos) > 4 else "") + f". Consulta de {x['visto'][8:10]}/{x['visto'][5:7]}. O encerramento automático não foi concluído: encerre no GW."))
    copia = vigia.ler_json(base / "Programa" / "copia.json", {})
    if copia.get("pasta") and (hoje - date.fromisoformat(copia["em"][:10])).days >= SEM_COPIA:
        saida.append(("copia", f"Cópia de segurança externa sem atualização desde {date.fromisoformat(copia['em'][:10]):%d/%m}. Conecte o pendrive ou verifique a pasta em Configurações."))
    return saida


class Janela:
    def __init__(self, janela, base, ao_salvar=lambda: None, fechar=None):
        self.janela, self.base, self.ao_salvar, self.fechar = janela, base, ao_salvar, fechar or janela.destroy
        c = ler(base)
        self.canal = c.get("canal") or "central-" + "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(14))
        q = v.cartao(janela)
        q.pack(fill="x", padx=20, pady=(20, 12))
        self.liga = ctk.CTkSwitch(v.ajuste(q, "Notificações no celular", "Pelo aplicativo gratuito ntfy"), text="", width=44, progress_color=v.ACAO)
        self.estava = bool(c.get("celular"))
        self.liga.pack()
        if self.estava:
            self.liga.select()
        self.b_teste = v.botao(v.ajuste(q, self.canal, "Canal para assinar no ntfy. Não compartilhe."), "Enviar teste", self.testar, width=120)
        self.b_teste.pack()
        campo = {"width": 120, "height": 34, "justify": "center", "font": v.fonte(14), "fg_color": v.CAMPO, "border_color": v.BORDA, "text_color": v.TEXTO, "border_width": 1}
        self.resumo = ctk.CTkEntry(v.ajuste(q, "Resumo diário", "Horário do envio. Em branco, desativado."), **campo)
        self.resumo.insert(0, c.get("resumo", RESUMO))
        self.resumo.pack()
        v.texto(janela, "Vencimento do certificado digital", 13, True, cor=v.SUAVE).pack(fill="x", padx=24, pady=(4, 6))
        q = v.cartao(janela)
        q.pack(fill="x", padx=20)
        self.datas = {}
        for empresa in emitir.CNPJS:
            e = self.datas[empresa] = ctk.CTkEntry(v.ajuste(q, empresa), **campo)
            d = c.get("certificados", {}).get(empresa)
            e.insert(0, f"{date.fromisoformat(d):%d/%m/%Y}" if d else "")
            e.pack()
        baixo = ctk.CTkFrame(janela, fg_color="transparent")
        baixo.pack(fill="x", padx=20, pady=16)
        self.b_salvar = v.botao(baixo, "Salvar", self.salvar, principal=True, width=110)
        self.b_salvar.pack(side="right")
        v.botao(baixo, "Cancelar", self.fechar, height=38, width=100).pack(side="right", padx=8)
        self.recado = v.texto(baixo, "", 12, wraplength=210)
        self.recado.pack(side="left", padx=4)

    def dizer(self, texto, tom):
        self.recado.configure(text=texto, text_color=v.TONS[tom][1])

    def testar(self):
        guardar(self.base, canal=self.canal)  # o nome nao pode mudar depois de digitado no celular
        self.b_teste.configure(state="disabled")
        self.dizer("Enviando...", "cinza")
        r = []

        def trabalho():
            try:
                mandar(self.canal, "Teste de notificação da Central de Cargas.")
                r.append(("Teste enviado.", "verde"))
            except Exception:
                r.append(("Falha no envio. Verifique a conexão e tente novamente.", "vermelho"))

        def olhar():
            if not self.janela.winfo_exists():
                return
            if not r:
                self.janela.after(200, olhar)
                return
            self.dizer(*r[0])
            self.b_teste.configure(state="normal")

        threading.Thread(target=trabalho, daemon=True).start()
        olhar()

    def salvar(self):
        datas = {}
        for empresa, e in self.datas.items():
            if e.get().strip():
                d = data_br(e.get())
                if not d:
                    self.dizer(f"Data inválida ({empresa}). Use o formato dd/mm/aaaa.", "vermelho")
                    return
                datas[empresa] = d.isoformat()
        resumo = hora(self.resumo.get())
        if resumo is None:
            self.dizer("Horário do resumo inválido. Use o formato hh:mm.", "vermelho")
            return
        guardar(self.base, celular=bool(self.liga.get()), canal=self.canal, resumo=resumo, certificados=datas, avisou={})
        if self.estava and not self.liga.get():  # desligou: nao pode sobrar a mensagem de Central parada
            def cancelar():
                try:
                    sinal(self.canal, False)
                except Exception:
                    vigia.registrar(self.base, "Não consegui cancelar o aviso de Central parada.")

            threading.Thread(target=cancelar, daemon=True).start()
        self.fechar()
        self.ao_salvar()
