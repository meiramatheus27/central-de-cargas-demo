"""Pagina Relatorios: as cargas emitidas (historico.json) com filtros, totais, agrupamentos e planilha do Excel.
Conta o dia do CT-e. Carga cancelada depois de emitida aparece na lista, mas fica fora dos totais."""
import os
import re
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
from xml.sax.saxutils import escape

import customtkinter as ctk

import historico
import vigia
import visual as v
from historico import quando, reais, valor

PERIODOS = ("Hoje", "Ontem", "Últimos 7 dias", "Este mês", "Mês passado", "Este ano", "Todo o período", "Personalizado")
FILTROS = (("empresa", "Todas"), ("motorista", "Todos"), ("placa", "Todas"), ("loja", "Todas"))
VISOES = {"Cargas": "", "Empresas": "empresa", "Motoristas": "motorista", "Placas": "placa", "Destinos": "destino"}
COLUNAS = (("Data", 80, "w", quando), ("Carga", 70, "w", lambda r: int(r["carga"])), ("Placa", 80, "w", lambda r: r["placa"]), ("Motorista", 190, "w", lambda r: r["motorista"]), ("Destino", 120, "w", lambda r: r["destino"]),
           ("CT-e", 60, "w", lambda r: int(r["cte"] or 0)), ("MDF-e", 60, "w", lambda r: int(r["mdfe"] or 0)), ("Frete", 110, "e", lambda r: -1 if r["cancelada"] else valor(r)))  # nome, largura, lado, ordem ao clicar no titulo


# ------------------------------------------------------------------ dados
def lojas(r):
    """Lojas na ordem das entregas: '8 NFS LJ A ; 13 NFS LJ B' -> [A, B]"""
    return [re.sub(r"^\d+\s+NFS?\s+LJ\s+", "", x.strip()) for x in str(r.get("lojas", "")).split(";") if x.strip()]


def preparar(base):
    """Os registros do historico, do mais novo para o mais antigo, com destino e cancelamento."""
    canceladas = vigia.ler_json(base / "Programa" / "canceladas_emitidas.json", {})
    tudo = [{**r, "destino": (lojas(r) or ["Não informado"])[-1], "cancelada": r["carga"] in canceladas} for r in historico.ler(base).values()]
    return sorted(tudo, key=lambda r: (quando(r), r["carga"]), reverse=True)


def periodo(nome, hoje):
    """(primeiro dia, ultimo dia); None = sem limite."""
    mes = hoje.replace(day=1)
    return {"Hoje": (hoje, hoje), "Ontem": (hoje - timedelta(days=1),) * 2, "Últimos 7 dias": (hoje - timedelta(days=6), hoje), "Este mês": (mes, hoje),
            "Mês passado": ((mes - timedelta(days=1)).replace(day=1), mes - timedelta(days=1)), "Este ano": (hoje.replace(month=1, day=1), hoje)}.get(nome, (None, None))


def filtrar(registros, de=None, ate=None, loja="", **iguais):
    dia = lambda r: quando(r)[:10]
    return [r for r in registros if (not de or dia(r) >= de.isoformat()) and (not ate or dia(r) <= ate.isoformat())
            and (not loja or loja in lojas(r)) and all(not x or r[campo] == x for campo, x in iguais.items())]


def agrupar(registros, campo):
    """Do maior frete para o menor; nas empresas, a Empresa B sempre por ultimo (regra do usuario)."""
    return sorted(historico.somar(registros, campo), key=lambda x: x[0] == "Empresa B") if campo == "empresa" else historico.somar(registros, campo)


def opcoes(registros, campo):
    return sorted({x for r in registros for x in (lojas(r) if campo == "loja" else [r[campo]]) if x})


def dia_br(r, formato="%d/%m/%Y"):
    q = quando(r)[:10]
    return f"{date.fromisoformat(q):{formato}}" if q else ""


# --------------------------------------------------------------- planilha
# estilos: 0 normal, 1 cabecalho, 2 dinheiro, 3 data, 4 negrito, 5 dinheiro em negrito, 6 titulo
ESTILOS = """<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="2"><numFmt numFmtId="164" formatCode="&quot;R$&quot;\\ #,##0.00"/><numFmt numFmtId="165" formatCode="dd/mm/yyyy"/></numFmts>
<fonts count="4"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="14"/><name val="Calibri"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF0B746F"/></patternFill></fill></fills>
<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="7"><xf/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/><xf numFmtId="164" applyNumberFormat="1"/><xf numFmtId="165" applyNumberFormat="1"/>
<xf fontId="2" applyFont="1"/><xf numFmtId="164" fontId="2" applyNumberFormat="1" applyFont="1"/><xf fontId="3" applyFont="1"/></cellXfs></styleSheet>"""


def _aba(linhas, larguras, cabecalho=0):
    """linhas: [[(valor, estilo), ...]]. cabecalho: linha que fica parada no alto e ganha os filtros do Excel."""
    xml = []
    for i, linha in enumerate(linhas, 1):
        celulas = []
        for j, (x, estilo) in enumerate(linha):
            ref = f"{chr(65 + j)}{i}"
            if isinstance(x, date):
                x = (x - date(1899, 12, 30)).days
            if x is None or x == "":
                continue
            celulas.append(f'<c r="{ref}" s="{estilo}"><v>{x}</v></c>' if isinstance(x, (int, Decimal)) else f'<c r="{ref}" s="{estilo}" t="inlineStr"><is><t xml:space="preserve">{escape(str(x))}</t></is></c>')
        xml.append(f'<row r="{i}">{"".join(celulas)}</row>')
    ultima = chr(64 + len(larguras))
    parada = f'<sheetViews><sheetView workbookViewId="0"><pane ySplit="{cabecalho}" topLeftCell="A{cabecalho + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>' if cabecalho else ""
    filtro = f'<autoFilter ref="A{cabecalho}:{ultima}{max(len(linhas) - 2, cabecalho)}"/>' if cabecalho else ""  # sem a linha em branco e a do total
    colunas = "".join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(larguras, 1))
    return f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{parada}<cols>{colunas}</cols><sheetData>{"".join(xml)}</sheetData>{filtro}</worksheet>'


def planilha(arq, registros, descricao):
    """Duas abas: Cargas (uma linha por carga, com filtros do Excel) e Resumo (os totais de cada agrupamento)."""
    validas = [r for r in registros if not r["cancelada"]]
    total = sum((valor(r) for r in validas), Decimal(0))
    nomes = ("Data", "Carga", "Empresa", "Placa", "Motorista", "Lojas", "Destino", "Notas", "Frete", "CT-e", "MDF-e", "Situação")
    cargas = [[(n, 1) for n in nomes]]
    numero = lambda x: int(x) if str(x).isdigit() else x
    for r in registros:
        q = quando(r)[:10]
        cargas.append([(date.fromisoformat(q) if q else "", 3), (numero(r["carga"]), 0), (r["empresa"], 0), (r["placa"], 0), (r["motorista"], 0), (", ".join(lojas(r)), 0), (r["destino"], 0), (r["notas"], 0),
                       (valor(r), 2), (numero(r["cte"]), 0), (numero(r["mdfe"]), 0), ("Cancelada" if r["cancelada"] else "Emitida", 0)])
    cargas += [[], [("Total sem canceladas", 4), *[("", 0)] * 6, (sum(r["notas"] for r in validas), 4), (total, 5)]]
    resumo = [[("Relatório de cargas", 6)], [(descricao, 0)], [(f"Gerado em {datetime.now():%d/%m/%Y às %H:%M}", 0)], []]
    for titulo, campo in list(VISOES.items())[1:]:
        resumo += [[(titulo, 1), ("Cargas", 1), ("Frete", 1)], *[[(n, 0), (q, 0), (t, 2)] for n, q, t in agrupar(validas, campo)], []]
    resumo.append([("Total", 4), (len(validas), 4), (total, 5)])
    arq.parent.mkdir(exist_ok=True)
    rel, pacote = "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "http://schemas.openxmlformats.org/package/2006"
    planilhas = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    partes = {
        "[Content_Types].xml": f'<Types xmlns="{pacote}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                               f'<Override PartName="/xl/workbook.xml" ContentType="{planilhas}sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{planilhas}styles+xml"/>'
                               + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{planilhas}worksheet+xml"/>' for i in (1, 2)) + "</Types>",
        "_rels/.rels": f'<Relationships xmlns="{pacote}/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{rel}"><sheets><sheet name="Cargas" sheetId="1" r:id="rId1"/><sheet name="Resumo" sheetId="2" r:id="rId2"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{pacote}/relationships">' + "".join(f'<Relationship Id="rId{i}" Type="{rel}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in (1, 2)) + f'<Relationship Id="rId3" Type="{rel}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": ESTILOS,
        "xl/worksheets/sheet1.xml": _aba(cargas, (12, 10, 14, 11, 36, 44, 20, 8, 15, 9, 9, 12), 1),
        "xl/worksheets/sheet2.xml": _aba(resumo, (40, 10, 16))}
    with zipfile.ZipFile(arq, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, x in partes.items():
            z.writestr(nome, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + x)
    return arq


# ------------------------------------------------------------------- tela
class Tela:
    def __init__(self, pai, base):
        self.base, self.registros, self.tudo = base, [], []
        self.quadro = ctk.CTkFrame(pai, fg_color="transparent")
        caixa = ctk.CTkFrame(self.quadro, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
        caixa.pack(fill="x")
        topo = ctk.CTkFrame(caixa, fg_color="transparent")
        topo.pack(fill="x", padx=12, pady=12)
        topo.columnconfigure(tuple(range(5)), weight=1, uniform="f")
        self.menus = {}
        for i, (campo, todos) in enumerate((("periodo", ""), *FILTROS)):
            v.texto(topo, {"periodo": "Período"}.get(campo, campo.capitalize()), 12, cor=v.SUAVE).grid(row=0, column=i, sticky="w", padx=4, pady=(0, 4))
            m = self.menus[campo] = v.lista(topo, list(PERIODOS) if campo == "periodo" else [todos], lambda _: self.aplicar())
            m.grid(row=1, column=i, sticky="ew", padx=4)
        self.menus["periodo"].set("Este mês")
        self.datas = ctk.CTkFrame(topo, fg_color="transparent")
        self.campos = []
        for rotulo in ("De", "Até"):
            v.texto(self.datas, rotulo, 13, cor=v.SUAVE).pack(side="left", padx=(0, 8))
            e = ctk.CTkEntry(self.datas, width=110, height=32, font=v.fonte(13), fg_color=v.CAMPO, border_color=v.BORDA, text_color=v.TEXTO, border_width=1)
            e.pack(side="left", padx=(0, 16))
            e.bind("<Return>", lambda _: self.aplicar())
            self.campos.append(e)
        self.b_datas = v.botao(self.datas, "Aplicar", self.aplicar, height=32)
        self.b_datas.pack(side="left")
        self.erro = v.texto(self.datas, "", 12, cor=v.TONS["vermelho"][1])
        self.erro.pack(side="left", padx=12)

        numeros = ctk.CTkFrame(self.quadro, fg_color="transparent")
        numeros.pack(fill="x", pady=10)
        self.numeros = {}
        for i, nome in enumerate(("Frete total", "Cargas", "Frete médio", "Notas")):
            numeros.columnconfigure(i, weight=1, uniform="n")
            q = ctk.CTkFrame(numeros, fg_color=v.CARTAO, corner_radius=10, border_width=1, border_color=v.BORDA)
            q.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            v.texto(q, nome, 12, cor=v.SUAVE).pack(fill="x", padx=14, pady=(10, 0))
            self.numeros[nome] = v.texto(q, "", 19, True)
            self.numeros[nome].pack(fill="x", padx=14, pady=(2, 10))

        barra = ctk.CTkFrame(self.quadro, fg_color="transparent")
        barra.pack(fill="x", pady=(0, 10))
        self.visao = v.escolha(barra, list(VISOES), lambda _: self.desenhar())
        self.visao.escolher("Cargas")
        self.visao.pack(side="left")
        self.b_excel = v.botao(barra, "Exportar para Excel", self.excel, principal=True, height=36)
        self.b_excel.pack(side="right")
        self.b_limpar = v.botao(barra, "Limpar filtros", self.limpar, height=36)
        self.rodape = v.texto(self.quadro, "", 12, cor=v.SUAVE)
        self.rodape.pack(side="bottom", fill="x", pady=(6, 0))
        self.lista = ctk.CTkScrollableFrame(self.quadro, fg_color="transparent", corner_radius=0, scrollbar_button_color=v.BORDA, scrollbar_button_hover_color=v.SUAVE)
        self.lista.pack(fill="both", expand=True)
        # as cargas ficam numa tabela do proprio Windows: com 100 linhas, as pecas do CustomTkinter levavam 4 segundos
        self.q_tabela = ctk.CTkFrame(self.quadro, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
        self.tabela = ttk.Treeview(self.q_tabela, style="Cargas.Treeview", columns=[c[0] for c in COLUNAS], show="headings", selectmode="browse")
        rolar = ctk.CTkScrollbar(self.q_tabela, command=self.tabela.yview, button_color=v.BORDA, button_hover_color=v.SUAVE)
        rolar.pack(side="right", fill="y", padx=(0, 4), pady=10)
        self.tabela.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)
        self.tabela.configure(yscrollcommand=rolar.set)
        for nome, _, lado, _ in COLUNAS:
            self.tabela.heading(nome, text=nome, anchor=lado, command=lambda n=nome: self.ordenar(n))
        self.ordem, self.ao_contrario = "Data", True
        self.pintar_tabela()
        ctk.AppearanceModeTracker.add(lambda modo: self.pintar_tabela(), self.quadro)

    def pintar_tabela(self):
        """Cores e tamanhos da tabela no modo claro ou escuro."""
        i, e = int(ctk.get_appearance_mode() == "Dark"), ttk.Style(self.quadro)
        if e.theme_use() != "clam":  # o tema do Windows nao aceita outras cores
            e.theme_use("clam")
        x = self.quadro._get_widget_scaling()  # a escala da tela (125%, 150%) que o CustomTkinter usa no resto
        fonte = lambda t, forte=False: (v.fonte(t, forte)[0], -round(t * x))
        e.layout("Cargas.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # sem a moldura
        e.configure("Cargas.Treeview", background=v.CARTAO[i], fieldbackground=v.CARTAO[i], foreground=v.TEXTO[i], font=fonte(13), rowheight=round(30 * x), borderwidth=0)
        e.map("Cargas.Treeview", background=[("selected", v.TONS["cinza"][0][i])], foreground=[("selected", v.TEXTO[i])])
        e.configure("Cargas.Treeview.Heading", background=v.CARTAO[i], foreground=v.SUAVE[i], font=fonte(12), relief="flat", borderwidth=0, padding=(4, round(4 * x)))
        e.map("Cargas.Treeview.Heading", background=[("active", v.TONS["cinza"][0][i])])
        for nome, largura, lado, _ in COLUNAS:
            self.tabela.column(nome, width=round(largura * x), minwidth=round(50 * x), anchor=lado, stretch=nome in ("Motorista", "Destino"))
        self.tabela.tag_configure("cancelada", foreground=v.TONS["vermelho"][1][i])

    def ordenar(self, nome):
        self.ordem, self.ao_contrario = nome, not self.ao_contrario if nome == self.ordem else nome in ("Data", "Frete")
        self.desenhar()

    def mostrar(self):
        """Chamado ao abrir a pagina. Os filtros escolhidos continuam."""
        self.tudo = preparar(self.base)
        for campo, todos in FILTROS:
            m, nomes = self.menus[campo], [todos, *opcoes(self.tudo, campo)]
            m.configure(values=nomes)
            if m.get() not in nomes:
                m.set(todos)
        self.aplicar()

    def intervalo(self):
        """(de, ate), ou None se as datas digitadas nao servem."""
        nome = self.menus["periodo"].get()
        if nome != "Personalizado":
            self.datas.grid_forget()
            return periodo(nome, date.today())
        if not self.datas.winfo_manager():
            self.datas.grid(row=2, column=0, columnspan=5, sticky="w", padx=4, pady=(12, 0))
            if not any(e.get() for e in self.campos):
                for e, d in zip(self.campos, periodo("Este mês", date.today())):
                    e.insert(0, f"{d:%d/%m/%Y}")
        try:
            de, ate = (datetime.strptime(e.get().strip(), "%d/%m/%Y").date() for e in self.campos)
        except ValueError:
            self.erro.configure(text="Use o formato dd/mm/aaaa.")
            return None
        self.erro.configure(text="A data inicial é posterior à final." if de > ate else "")
        return None if de > ate else (de, ate)

    def escolhidos(self):
        return {campo: "" if self.menus[campo].get() == todos else self.menus[campo].get() for campo, todos in FILTROS}

    def aplicar(self):
        datas = self.intervalo()
        if datas is None:
            return
        self.de, self.ate = datas
        self.registros = filtrar(self.tudo, self.de, self.ate, **self.escolhidos())
        validas = [r for r in self.registros if not r["cancelada"]]
        total = sum((valor(r) for r in validas), Decimal(0))
        dinheiro = lambda x: "–" if x is None else reais(Decimal(str(round(x, 2))))
        inteiro = lambda x: "–" if x is None else str(round(x))
        for nome, x, formato in (("Frete total", float(total), dinheiro), ("Cargas", len(validas), inteiro),
                                 ("Frete médio", float(total / len(validas)) if validas else None, dinheiro), ("Notas", sum(r["notas"] for r in validas), inteiro)):
            v.contar(self.numeros[nome], x, formato)  # o numero corre ate o valor novo
        if any(self.escolhidos().values()) or self.menus["periodo"].get() != "Este mês":
            self.b_limpar.pack(side="right", padx=(0, 8))
        else:
            self.b_limpar.pack_forget()
        self.desenhar()

    def limpar(self):
        self.menus["periodo"].set("Este mês")
        for campo, todos in FILTROS:
            self.menus[campo].set(todos)
        self.aplicar()

    def desenhar(self):
        for w in self.lista.winfo_children():
            w.destroy()
        campo, validas = VISOES[self.visao.get()], [r for r in self.registros if not r["cancelada"]]
        fora = len(self.registros) - len(validas)
        notas = ["Não inclui reentregas nem CT-es complementares."]
        if fora:
            notas.insert(0, f"{fora} carga{'s' * (fora != 1)} cancelada{'s' * (fora != 1)} fora dos totais.")
        self.b_excel.configure(state="normal" if self.registros else "disabled")
        tabela = bool(self.registros) and not campo
        (self.lista if tabela else self.q_tabela).pack_forget()
        (self.q_tabela if tabela else self.lista).pack(fill="both", expand=True)
        if tabela:
            self.cargas()
        elif not self.registros:
            v.texto(self.lista, "Nenhuma carga encontrada com estes filtros.", 14, cor=v.SUAVE, anchor="center").pack(pady=50)
        else:
            q = ctk.CTkFrame(self.lista, fg_color=v.CARTAO, corner_radius=12, border_width=1, border_color=v.BORDA)
            q.pack(fill="x", padx=(0, 8))
            self.grupos(q, campo, validas)
        self.rodape.configure(text="  ".join(notas))

    def titulos(self, q, nomes):
        """nomes: [(texto, lado)]"""
        for i, (nome, lado) in enumerate(nomes):
            v.texto(q, nome, 12, cor=v.SUAVE).grid(row=0, column=i, sticky=lado, padx=(16 if i == 0 else 8, 16 if i == len(nomes) - 1 else 8), pady=(12, 6))

    def cargas(self):
        self.tabela.delete(*self.tabela.get_children())
        for nome, *_ in COLUNAS:
            self.tabela.heading(nome, text=nome + ("  ▼" if self.ao_contrario else "  ▲") * (nome == self.ordem))
        chave = next(c[3] for c in COLUNAS if c[0] == self.ordem)
        for r in sorted(self.registros, key=chave, reverse=self.ao_contrario):
            self.tabela.insert("", "end", tags=("cancelada",) if r["cancelada"] else (), values=(dia_br(r), r["carga"], r["placa"], r["motorista"], r["destino"], r["cte"], r["mdfe"], "Cancelada" if r["cancelada"] else reais(valor(r))))

    def grupos(self, q, campo, validas):
        linhas = agrupar(validas, campo)
        total = sum((t for _, _, t in linhas), Decimal(0))
        self.titulos(q, [(campo.capitalize(), "w"), ("", "w"), ("Cargas", "e"), ("Participação", "e"), ("Frete", "e")])
        q.columnconfigure(1, weight=1)
        for i, (nome, quantas, t) in enumerate(linhas, 1):
            parte = float(t / total) if total else 0
            v.texto(q, nome, 13).grid(row=i, column=0, sticky="w", padx=(16, 8), pady=5)
            b = ctk.CTkProgressBar(q, height=8, corner_radius=4, fg_color=v.TONS["cinza"][0], progress_color=v.ACAO)
            b.set(parte)
            b.grid(row=i, column=1, sticky="ew", padx=8)
            v.texto(q, str(quantas), 13).grid(row=i, column=2, sticky="e", padx=8)
            v.texto(q, f"{parte * 100:.1f}%".replace(".", ","), 13, cor=v.SUAVE).grid(row=i, column=3, sticky="e", padx=8)
            v.texto(q, reais(t), 13, True).grid(row=i, column=4, sticky="e", padx=(8, 16))
        q.grid_rowconfigure(len(linhas) + 1, minsize=10)

    def descricao(self):
        """Os filtros por extenso, para a planilha."""
        datas = f"{self.de:%d/%m/%Y} a {self.ate:%d/%m/%Y}" if self.de else "Todo o período"
        return "  |  ".join(["Período: " + datas, *(f"{c.capitalize()}: {x}" for c, x in self.escolhidos().items() if x)])

    def excel(self):
        nome = f"Cargas {self.de:%Y-%m-%d} a {self.ate:%Y-%m-%d}" if self.de else "Cargas - todo o periodo"
        extra = re.sub(r"[^\w .-]", " ", " ".join(x for x in self.escolhidos().values() if x))[:60].strip()
        try:
            os.startfile(planilha(self.base / "Programa" / "Relatorios" / f"{nome}{' - ' * bool(extra)}{extra}.xlsx", self.registros, self.descricao()))
        except OSError:
            messagebox.showinfo("Relatórios", "Não foi possível abrir a planilha. Se ela já estiver aberta no Excel, feche-a e tente novamente.", parent=self.quadro)
