"""Janela Saude da Central (pedido do usuario em 15/12/2026): numa tela so, tudo de que a Central depende. Atualiza a cada 5 segundos.
A Central manda as linhas que so ela sabe (monitoramento, SEFAZ, emissoes); aqui ficam as que saem dos arquivos."""
import re
import shutil
from datetime import date, datetime, timedelta

import customtkinter as ctk

import avisos
import computador
import limpeza
import vigia
import visual as v
import zap

CONTAS = ("Empresa A", "Empresa B")
LEITURA_VELHA = 25  # minutos sem leitura de uma conta: amarelo (a leitura e a cada 10)
DISCO_POUCO = 5  # GB livres
SEM_SINAL = 3  # dias sem sinal do outro computador: amarelo


def quando_log(dia, mes, hora, agora):
    t = datetime.strptime(f"{agora.year}-{mes}-{dia} {hora}", "%Y-%m-%d %H:%M")
    return t.replace(year=t.year - 1) if t > agora + timedelta(days=1) else t  # virada do ano


def leituras(base, agora=None):
    """{conta: (hora, cargas na lista)} da ultima leitura de cada conta no vigia.log."""
    agora, r = agora or datetime.now(), {}
    try:
        with open(base / "Programa" / "vigia.log", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            linhas = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return r
    for linha in linhas:
        m = re.match(r"\[(\d\d)/(\d\d) (\d\d:\d\d):\d\d\] (.+?): (\d+) cargas? na lista", linha)
        if m:
            r[m[4]] = (quando_log(m[1], m[2], m[3], agora), int(m[5]))
    return r


def hora_ou_dia(t, agora):
    return f"{t:%H:%M}" if t.date() == agora.date() else f"{t:%d/%m %H:%M}"


def outro_computador(base, agora=None):
    """[(nome, situacao, tom)] da Central de outro computador (18/12/2026): estado, ultimo sinal e versao comparada com a daqui."""
    agora = agora or datetime.now()
    lista = computador.outros(base)
    if lista is None:
        return [("Outro computador", "Sem cópia externa", "cinza")]
    if not lista:
        return [("Outro computador", "Nenhum", "cinza")]
    aqui, hora_aqui = computador.versao(base)
    saida = []
    for x in lista:
        ultimo = max(x["sinal"], x["em"])
        t, viva = datetime.fromtimestamp(ultimo), agora.timestamp() - ultimo < computador.VALE
        dias = (agora - t).days
        if viva:
            estado = f"{'Em espera' if x.get('estado') == 'espera' and agora.timestamp() - x['em'] < computador.VALE else 'Ativa'}, sinal às {t:%H:%M}"
        elif dias >= SEM_SINAL:
            estado = f"Sem sinal há {dias} dias"
        elif x.get("estado") == "fechada":
            estado = f"Fechada em {hora_ou_dia(t, agora)}"
        else:
            estado = f"Sem sinal desde {hora_ou_dia(t, agora)}"
        if not x.get("versao"):
            versao, igual = "Versão desconhecida", False  # programa de antes desta linha: ainda sem a atualizacao automatica, ou ainda por atualizar
        elif x["versao"] == aqui:
            versao, igual = "Mesma versão", True
        else:
            versao, igual = ("Programa mais novo" if float(x.get("versao_hora") or 0) > hora_aqui + 2 else "Programa mais antigo"), False
        tom = "amarelo" if not igual or dias >= SEM_SINAL else "verde" if viva else "cinza"
        nome = "Outro computador" if len(lista) == 1 else f"Computador {x['pc']}"
        saida.append((nome, f"{x['pc']}  •  {estado}  •  {versao}", tom))
    return saida


def itens(base, agora=None):
    """[(nome, situacao, tom)] do que sai dos arquivos."""
    agora, saida, prog = agora or datetime.now(), [], base / "Programa"
    lidas = leituras(base, agora)
    for conta in CONTAS:
        if conta in lidas:
            t, q = lidas[conta]
            velha = agora - t > timedelta(minutes=LEITURA_VELHA)
            saida.append((f"Fast Delivery: {conta}", f"Lida às {hora_ou_dia(t, agora)}  •  {q} carga{'s' * (q != 1)}", "amarelo" if velha else "verde"))
        else:
            saida.append((f"Fast Delivery: {conta}", "Sem leitura", "cinza"))

    saida += outro_computador(base, agora)
    cfg = avisos.ler(base)
    saida.append(("Notificações no celular", "Ativadas" if cfg.get("celular") and cfg.get("canal") else "Desativadas", "verde" if cfg.get("celular") else "amarelo"))
    saida.append(("WhatsApp automático", "Ativado" if zap.ligado(base) else "Desativado", "verde" if zap.ligado(base) else "cinza"))
    o = vigia.ler_json(base / "Programa" / "correio_estado.json", {})  # 16/12/2026: Outlook do e-mail de CT-e cancelado
    saida.append(("E-mail (Outlook)", ("Conectado" if o["conectado"] else "Desconectado") if o else "Não verificado", ("verde" if o["conectado"] else "vermelho") if o else "cinza"))

    for empresa in CONTAS:
        d = cfg.get("certificados", {}).get(empresa)
        if not d:
            saida.append((f"Certificado digital: {empresa}", "Não informado", "cinza"))
            continue
        dias = (date.fromisoformat(d) - agora.date()).days
        texto = f"Vence em {dias} dia{'s' * (dias != 1)}" if dias > 0 else "Vence hoje" if dias == 0 else "Vencido"
        saida.append((f"Certificado digital: {empresa}", texto, "vermelho" if dias <= 7 else "amarelo" if dias <= avisos.ANTES else "verde"))

    abertos = vigia.ler_json(prog / "mdfe_abertos.json", {})
    for empresa in CONTAS:
        x = abertos.get(empresa)
        if not x:
            continue
        velhos = [m for m in x["abertos"] if (agora.date() - date.fromisoformat(m["data"])).days >= avisos.ABERTO]
        texto = f"{len(x['abertos'])} em aberto" + (f"  •  {len(velhos)} há {avisos.ABERTO} dias ou mais" if velhos else "")
        saida.append((f"MDF-e em aberto: {empresa}", texto, "amarelo" if velhos else "verde"))

    local = base / "Copias de seguranca" / f"Dados {agora:%Y-%m-%d}.zip"
    copia = vigia.ler_json(prog / "copia.json", {})
    atrasada = copia.get("pasta") and copia.get("em") and agora - datetime.fromisoformat(copia["em"]) > timedelta(days=1)
    saida.append(("Cópia de segurança", "Atrasada" if atrasada or not local.exists() else "Em dia", "amarelo" if atrasada or not local.exists() else "verde"))

    tabela = prog / "tabela_frete.xlsx"
    if tabela.exists():
        saida.append(("Tabela de frete", f"Versão de {datetime.fromtimestamp(tabela.stat().st_mtime):%d/%m}", "verde"))
    else:
        saida.append(("Tabela de frete", "Sem cópia local", "amarelo"))

    try:
        xmls = sum(1 for _ in limpeza.XMLS.rglob("*.xml"))
        saida.append(("XMLs no OneDrive", f"{xmls} arquivo{'s' * (xmls != 1)}", "verde"))
    except OSError:
        saida.append(("XMLs no OneDrive", "Pasta não encontrada", "vermelho"))

    soltos = sum(1 for _ in (prog / "Sem carga").glob("*/*/*.xml"))  # antes no Resumo das notas, que saiu do menu em 15/12/2026
    saida.append(("XMLs sem carga", f"{soltos} arquivo{'s' * (soltos != 1)}" if soltos else "Nenhum", "cinza" if soltos else "verde"))

    livre = shutil.disk_usage(base).free / 1024 ** 3
    saida.append(("Espaço livre no disco", f"{livre:.0f} GB".replace(".", ","), "amarelo" if livre < DISCO_POUCO else "verde"))
    return saida


DIREITA = ("Certificado", "MDF-e", "Cópia", "Tabela", "XMLs", "Espaço")  # coluna Prazos e arquivos; o resto fica em Funcionamento


class Janela:
    def __init__(self, janela, base, da_central):
        """da_central: funcao que devolve as linhas que so a Central sabe."""
        self.janela, self.base, self.da_central = janela, base, da_central
        corpo = ctk.CTkFrame(janela, fg_color="transparent")
        corpo.pack(fill="both", padx=20, pady=20)
        self.colunas = []
        for i, titulo in enumerate(("Funcionamento", "Prazos e arquivos")):
            lado = ctk.CTkFrame(corpo, fg_color="transparent")
            lado.grid(row=0, column=i, sticky="n", padx=(0 if i == 0 else 16, 0))
            v.texto(lado, titulo, 13, True, cor=v.SUAVE).pack(fill="x", padx=4, pady=(0, 6))
            q = v.cartao(lado)
            q.pack(fill="x")
            q.columnconfigure(1, weight=1)
            self.colunas.append(q)
        self.linhas = {}
        self.atualizar()

    def atualizar(self):
        if not self.janela.winfo_exists():
            return
        try:
            tudo = self.da_central() + itens(self.base)
        except Exception as e:  # um arquivo sendo gravado agora: tenta na proxima volta
            vigia.registrar(self.base, f"Saúde da Central: {str(e)[:100]}")
            tudo = []
        for nome, texto, tom in tudo:
            if nome not in self.linhas:
                q = self.colunas[nome.startswith(DIREITA)]
                linha = len(q.grid_slaves(column=0))
                v.texto(q, nome, 13).grid(row=linha, column=0, sticky="w", padx=(14, 12), pady=(10 if linha == 0 else 4, 4))
                self.linhas[nome] = v.etiqueta(q, "", tom)
                self.linhas[nome].grid(row=linha, column=1, sticky="e", padx=(0, 12), pady=(10 if linha == 0 else 4, 4))
            fundo, letra = v.TONS[tom]
            if self.linhas[nome].cget("text") != texto or self.linhas[nome].cget("fg_color") != fundo:
                self.linhas[nome].configure(text=texto, fg_color=fundo, text_color=letra)
        for q in self.colunas:
            q.grid_rowconfigure(len(q.grid_slaves(column=0)), minsize=8)
        self.janela.after(5000, self.atualizar)
