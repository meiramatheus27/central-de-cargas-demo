"""Preenche um CT-e no GW Webtrans com as notas da carga, pela chave (nao precisa do XML).

Se tudo bater, o emitir.py salva, transmite e segue para o MDF-e (so nas contas listadas la).
Nas outras contas para ANTES de salvar, e salvar e transmitir e com a pessoa.
Entra com a conta do cofre (cofre.py); sem ela, o login e da pessoa.
"""
import csv
import html
import json
import os
import re
import sys
import time
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import conversa
import navegador
from vigia import cadastro, liberada_as, pasta_cargas

BASE = Path(__file__).resolve().parent.parent
GW = "https://webtrans.saas2.gwsistemas.com.br"
XMLS = Path(os.environ.get("USERPROFILE", "")) / "OneDrive" / "XMLs"


SERIES = {"Empresa A": "2"}  # serie de todos os CT-es desta conta em 2026


class Problema(Exception):
    pass


class SemResposta(Problema):
    """O GW nao respondeu a uma leitura: vale tentar de novo."""


class Cronometro:
    """Quanto tempo levou cada passo. Fica em Programa/tempos.log, para saber onde melhorar."""

    def __init__(self):
        self.passos, self.antes = [], time.time()

    def passo(self, nome):
        self.passos.append(f"{nome} {time.time() - self.antes:.0f}s")
        self.antes = time.time()

    def gravar(self, base, numero):
        with open(base / "Programa" / "tempos.log", "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%d/%m %H:%M}] carga {numero}: {', '.join(self.passos)}\n")


tempo = Cronometro()


def ir(pagina, endereco):
    """Abre a pagina; se a internet falhar, tenta mais uma vez."""
    from playwright.sync_api import Error
    try:
        pagina.goto(endereco, wait_until="domcontentloaded", timeout=60000)
    except Error:
        if pagina.is_closed():
            raise
        pagina.wait_for_timeout(3000)
        pagina.goto(endereco, wait_until="domcontentloaded", timeout=60000)


# --------------------------------------------------------------- perguntas
def digitar(texto, opcoes=None, no_automatico=False):
    if conversa.AUTO and not no_automatico:
        raise Problema(f"precisei de uma resposta sua: {' '.join(texto.split())}")
    try:
        return conversa.pedir(texto, opcoes)
    except EOFError:
        raise Problema("você pediu para parar")


def perguntar(titulo, opcoes):
    return digitar(titulo, opcoes)


# ------------------------------------------------------------------ dados
def so_digitos(t):
    return re.sub(r"\D", "", t or "")


def peso_no_gw(peso):
    """O GW guarda o peso com 3 casas; o Fast Delivery as vezes manda 4 (carga 0000, 10/12/2026), e a conferencia nao batia."""
    p = Decimal(peso)
    return str(max(p.quantize(Decimal("0.001"), ROUND_HALF_UP), Decimal("0.001"))) if p.as_tuple().exponent < -3 else peso


def resumo_do_motivo(texto, quantos=3):
    """Uma linha so, com o que nao bateu: e o que fica guardado na carga e aparece na Central."""
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    itens = [l[2:] for l in linhas[1:] if l.startswith("- ")]
    mais = f"; e mais {len(itens) - quantos}" if len(itens) > quantos else ""
    return linhas[0] + (" " + "; ".join(itens[:quantos]) + mais if itens else "")


def lojas_conhecidas(base=BASE, fonte=XMLS):
    """{numero da loja: CNPJ}, aprendido dos XMLs. Guarda em Programa/lojas.csv."""
    arq = base / "Programa" / "lojas.csv"
    lojas = {}
    if arq.exists():
        with open(arq, encoding="utf-8-sig", newline="") as f:
            lojas = {int(l["loja"]): l["cnpj"] for l in csv.DictReader(f, delimiter=";")}
    confusas = set()
    pastas = [p for p in (fonte, base / "Empresa A", base / "Empresa B", base / "Programa" / "Sem carga") if p.is_dir()]
    for x in (x for p in pastas for x in p.rglob("*.xml")):
        t = x.read_text(encoding="utf-8", errors="replace")
        n = re.search(r"Cliente:[^<]{0,40}?LJ\s*(\d+)", t)
        c = re.search(r"<dest>.*?<CNPJ>(\d{14})</CNPJ>", t, re.S)
        if n and c and lojas.setdefault(int(n[1]), c[1]) != c[1]:
            confusas.add(int(n[1]))
    for n in confusas:
        lojas.pop(n)  # dois CNPJs para a mesma loja: melhor perguntar do que errar
    with open(arq, "w", encoding="utf-8-sig", newline="") as f:
        f.write("loja;cnpj\n" + "".join(f"{n};{c}\n" for n, c in sorted(lojas.items())))
    return lojas


VASILHAME = {"920", "921"}  # fim do CFOP de remessa e devolucao de embalagem (container, palete, caixa IFCO): vale muito e nao e mercadoria


def maior_produto(itens):
    """(nome, NCM) do produto que soma mais valor; embalagem so se nao houver mais nada."""
    soma = {}
    for i in [i for i in itens if i["cfop"][1:] not in VASILHAME] or itens:
        soma[i["nome"], i["ncm"]] = soma.get((i["nome"], i["ncm"]), 0) + i["valor"]
    return max(soma, key=soma.get, default=("", ""))


def do_xml(pasta, chave):
    """Itens da nota, o produto principal dela e o volume, se o XML ja chegou. Nada disso e obrigatorio."""
    x = pasta / f"{chave}.xml"
    if not x.exists():
        return {}
    t = x.read_text(encoding="utf-8", errors="replace")
    itens = []
    for det in re.findall(r"<det\b.*?</det>", t, re.S):
        campo = lambda nome: (re.search(rf"<{nome}>([^<]+)", det) or ["", ""])[1]
        i = {"nome": " ".join(html.unescape(campo("xProd")).split())[:60].strip(), "ncm": campo("NCM"), "cfop": campo("CFOP"), "valor": Decimal(campo("vProd") or "0")}
        if i["nome"] and re.fullmatch(r"\d{8}", i["ncm"]):
            itens.append(i)
    nome, ncm = maior_produto(itens)
    vol = sum(int(v) for v in re.findall(r"<qVol>(\d+)", t))
    return {"itens": itens, "conteudo": nome, "ncm": ncm, "volume": str(vol) if vol else ""}

def motorista_no_gw(placa, nome, base=BASE):
    """(nome como esta escrito no GW, cavalo habitual ou '' se nao for o motorista de sempre)."""
    with open(cadastro(base, "motoristas.csv"), encoding="utf-8-sig", newline="") as f:
        for l in csv.DictReader(f, delimiter=";"):
            if l["carreta"].strip() == placa and l["motorista"].strip() == nome:
                return (l.get("nome_no_gw") or "").strip() or nome, l["cavalo"].strip()
    return nome, ""


def carregar(numero, base=BASE):
    """Junta o que veio do Fast Delivery com frete e OBS ja calculados. Erro se algo nao bater."""
    arq = pasta_cargas(base) / f"{numero}.json"
    if not arq.exists():
        raise Problema(f"a carga {numero} ainda não tem valor e peso por nota (falta {arq.name})")
    canceladas = base / "Programa" / "canceladas.txt"
    if canceladas.exists() and str(numero) in canceladas.read_text(encoding="utf-8-sig").split():
        raise Problema(f"a carga {numero} foi CANCELADA no Fast Delivery: use a carga nova que entrou no lugar")
    d = json.loads(arq.read_text(encoding="utf-8-sig"))
    txt = (pasta_cargas(base) / f"{numero}.txt").read_text(encoding="utf-8-sig")
    chaves = re.findall(r"(?m)^\d{44}$", txt)
    valor = Decimal(re.search(r"(?m)^valor=(.+)$", txt)[1])
    if sorted(chaves) != sorted(n["chave"] for n in d["notas"]):
        raise Problema("as notas com valor e peso não são as mesmas da carga")
    soma = sum(Decimal(n["valor"]) for n in d["notas"])
    if soma + sum(Decimal(n["valor"]) for n in d.get("sem_chave", [])) != valor:  # sem_chave: do outro CNPJ, ficam de fora (vigia.do_outro_cnpj)
        raise Problema(f"a soma das notas ({soma}) não bate com o total do Fast Delivery ({valor})")
    for n in d["notas"]:
        if int(n["chave"][25:34]) != int(n["numero"]) or Decimal(n["peso"]) <= 0:
            raise Problema(f"nota {n['numero']} com dados inconsistentes")
        n["peso"] = peso_no_gw(n["peso"])
    resumo = json.loads((base / "Programa" / "resumo.json").read_text(encoding="utf-8-sig"))
    r = next((c for c in resumo if str(c["Carga"]) == str(numero)), None)
    if not r or not re.fullmatch(r"\d+,\d\d", r["Frete"]):
        raise Problema("o frete desta carga ainda está como VERIFICAR")
    pasta = base / r["Empresa"] / r["Placa"]
    textos = [p / "Textos" / f"{numero} - obs-cte.txt" for p in (base / "Programa", pasta)]  # o segundo e o lugar antigo
    obs = next((p for p in textos if p.exists()), textos[0]).read_text(encoding="utf-8-sig")
    rota = d.get("rota") or list(dict.fromkeys(int(n["loja"]) for n in d["notas"]))  # o Fast Delivery lista na ordem das entregas
    d["notas"].sort(key=lambda n: -Decimal(n["valor"]))
    for n in d["notas"]:
        n.update(do_xml(pasta / f"Carga {numero}", n["chave"]))
    return {"numero": str(numero), "placa": r["Placa"], "empresa": r["Empresa"], "motorista": r["Motorista"],
            "frete": r["Frete"].replace(",", "."), "obs": [" ".join(obs.split())],  # tudo na primeira linha
            "rota": rota,
            "notas": d["notas"], "valor": soma, "sem_chave": d.get("sem_chave", []), "peso": sum(Decimal(n["peso"]) for n in d["notas"])}


# ------------------------------------------------------------ formulario
def formulario(pagina):
    for f in pagina.frames:
        if "cadconhecimento" in f.url:
            return f
    return None


def esperar(pagina, pronto, segundos, oque):
    fim = time.time() + segundos
    while time.time() < fim:
        r = pronto()
        if r:
            return r
        pagina.wait_for_timeout(250)
    raise Problema(f"{oque} não respondeu")


def pede_senha(pagina):
    """Espera aparecer o login ou a tela do CT-e, o que vier primeiro."""
    from playwright.sync_api import Error
    fim = time.time() + 20
    while time.time() < fim:
        try:
            if pagina.locator("input[type=password]").count():
                return True
            f = formulario(pagina)
            if f and f.locator("#rem_cnpj").count():
                return False
        except Error:
            if pagina.is_closed():
                raise  # senao foi so a pagina trocando no meio da leitura
        pagina.wait_for_timeout(200)
    return False


def entrar(pagina):
    """Passa pelo login e para na tela do CT-e, sem esperar ela terminar de calcular."""
    avisou = False
    while True:
        ir(pagina, f"{GW}/frameset_conhecimento?acao=iniciar")
        if not pede_senha(pagina):
            return
        if navegador.entrar_sozinho(pagina):
            print("Entrei no GW com a conta do cofre.", flush=True)
            continue
        if not avisou:
            print(f"\n>>> ENTRE NO GW na janela do navegador. Depois do login eu continuo sozinho.\n{navegador.DICA}", flush=True)
            avisou = True
        # so continua depois de 5 s seguidos fora da tela de login
        fora, fim = None, time.time() + 15 * 60
        while fora is None or time.time() - fora < 5:
            if conversa.AUTO and time.time() > fim:
                raise Problema("o GW pediu login e ninguém entrou em 15 minutos. Cadastre a conta no botão Contas")
            pagina.wait_for_timeout(500)
            fora = None if pagina.locator("input[type=password]").count() else (fora or time.time())


def abrir_formulario(pagina):
    entrar(pagina)
    f = esperar(pagina, lambda: formulario(pagina), 40, "a tela do CT-e")
    f.locator("#rem_cnpj").wait_for(timeout=40000)
    # a tela nasce com serie 1 e so depois o GW troca para a serie certa: antes disso nao da para comecar
    esperar(pagina, lambda: not serie_certa(f) or valor_de(f, "serie") == serie_certa(f), 30, "a série do CT-e, na abertura da tela,")
    pagina.wait_for_timeout(2500)
    return f


def serie_certa(f):
    return f.evaluate("() => (document.getElementById('serie_padrao_cte_rodoviario') || {value: ''}).value.trim()")


def conferir_cobranca(pagina, f, total, empresa):
    """Serie, numero, ICMS, duplicatas e apropriacao. Em 10/12/2026 a tela apareceu com serie 1, numero 000001 e duplicata zerada."""
    erros = []
    serie = SERIES.get(empresa) or serie_certa(f)
    if not serie or valor_de(f, "serie") != serie:
        erros.append(f"Série: está {valor_de(f, 'serie') or 'vazia'}, deveria ser {serie or 'a da conta'}")
    if int(so_digitos(valor_de(f, "nfiscal")) or 0) <= 1:
        erros.append(f"Número do CT-e: está {valor_de(f, 'nfiscal') or 'vazio'}")
    num = lambda t: Decimal(t or "0")
    icms = num(valor_de(f, "icms"))
    if icms < 0 or (icms and not num(valor_de(f, "aliquota"))):
        erros.append(f"Valor do ICMS: está {icms}")
    baixo = next((q for q in pagina.frames if "editor_parcela" in q.url), None)
    for oque, campo in (("duplicatas", "vlr"), ("apropriação", "aprop_vlr")):
        soma = sum(map(num, baixo.evaluate(r"c => [...document.querySelectorAll('input')].filter(e => new RegExp('^' + c + '\\d+$').test(e.id)).map(e => e.value)", campo))) if baixo else 0
        if soma != Decimal(total):
            erros.append(f"Valor das {oque}: está {soma}, deveria ser {total}" if campo == "vlr" else f"Valor da {oque}: está {soma}, deveria ser {total}")
    return erros


def valor_de(f, campo):
    return f.locator(f"#{campo}").input_value()


def por(f, campo, texto):
    c = f.locator(f"#{campo}")
    c.fill(str(texto))
    c.press("Tab")


def cliente(pagina, f, campo, campo_id, cnpj, oque):
    c = f.locator(f"#{campo}")
    c.click()
    c.fill(cnpj)
    c.press("Enter")
    esperar(pagina, lambda: re.fullmatch(r"[1-9]\d*", valor_de(f, campo_id)), 25, f"a busca do {oque}")
    pagina.wait_for_timeout(1500)
    if so_digitos(valor_de(f, campo)) != cnpj:
        raise Problema(f"o GW trouxe outro {oque}: {valor_de(f, campo)}")


def escolher_motorista(pagina, f, d):
    """Escolhe pelo nome na janela Localizar Motorista. Devolve o que a pessoa precisa resolver, ou ''."""
    nome, cavalo = motorista_no_gw(d["placa"], d["motorista"])
    print(f"Motorista {nome}...", flush=True)
    with pagina.expect_popup(timeout=15000) as aberta:
        f.locator("#localiza_motorista").click()
    janela = aberta.value
    try:
        janela.locator("#valor_consulta").fill(nome, timeout=20000)
        janela.wait_for_timeout(500)
        janela.locator("#pesquisar").click()
        achados = janela.locator("div.linkEditar[id^=motor_nome]").filter(has_text=re.compile(rf"^\s*{re.escape(nome)}\s*$"))
        try:
            achados.first.wait_for(timeout=15000)
        except Exception:
            return f"não achei {nome} no cadastro do GW: escolha o motorista"
        if achados.count() != 1:
            return f"há {achados.count()} cadastros de {nome}: escolha o motorista"
        achados.click()
        esperar(pagina, lambda: re.fullmatch(r"[1-9]\d*", valor_de(f, "idmotorista")), 15, "a escolha do motorista")
        pagina.wait_for_timeout(1500)
    finally:
        if not janela.is_closed():
            janela.close()
    if valor_de(f, "motor_nome").strip() != nome:
        return f"o GW trouxe o motorista {valor_de(f, 'motor_nome')}: confira"
    vei, car = valor_de(f, "vei_placa").strip(), valor_de(f, "car_placa").strip()
    if car != d["placa"]:
        return f"a carreta ficou {car or 'vazia'}, mas a carga é da {d['placa']}: corrija veículo e carreta"
    if not cavalo:
        return f"{nome} não é o motorista de sempre da {d['placa']}: confira o veículo {vei or '(vazio)'}"
    if vei != cavalo:
        return f"o veículo ficou {vei or 'vazio'}, mas o cavalo de sempre é {cavalo}: confira"
    return ""


def respeitar_espera(numero, base=BASE):
    hora = liberada_as(base, numero)
    if hora > datetime.now():
        raise Problema(f"a carga {numero} é muito nova e o cliente ainda pode cancelar. Espere até as {hora:%H:%M} e abra de novo")


def produto_principal(d):
    """O produto que soma mais valor nas notas com XML. Nunca pergunta: a pessoa nao tem como saber.
    Nao pode ficar vazio: o manifesto copia produto e NCM do CT-e, e a SEFAZ rejeita o MDF-e sem eles (215, campo xProd)."""
    com = [n for n in d["notas"] if n.get("itens")]
    if not com:
        raise Problema(f"ainda não chegou o XML de nenhuma nota desta carga, e é dele que sai o produto. Baixe só a nota {d['notas'][0]['numero']} e tente de novo")
    nome, ncm = maior_produto([i for n in com for i in n["itens"]])
    print(f"Produto principal: {nome} (NCM {ncm}), o de maior valor em {len(com)} de {len(d['notas'])} notas", flush=True)
    d["notas"][0].update(conteudo=nome, ncm=ncm)


def ordem_de_impressao(notas):
    """O GW imprime 16 notas por folha, em blocos pela ordem do NUMERO, mas na ordem em que foram lancadas:
    cada troca de bloco vira folha nova. Entao cada bloco vai inteiro, e a maior nota (produto principal) e a primeira."""
    bloco = {n["chave"]: i // 16 for i, n in enumerate(sorted(notas, key=lambda n: int(n["numero"])))}
    maior = max(notas, key=lambda n: Decimal(n["valor"]))
    return sorted(notas, key=lambda n: (bloco[n["chave"]] != bloco[maior["chave"]], bloco[n["chave"]], n is not maior, int(n["numero"])))


def separar_emitente(d, escolher=None):
    """O GW so aceita notas cujo emitente seja o remetente do CT-e. Com mais de um emitente,
    vai o que tem mais notas (regra do usuario em 10/12/2026); as outras ficam de fora e sao listadas."""
    grupos = {}
    for n in d["notas"]:
        grupos.setdefault(n["chave"][6:20], []).append(n)
    total = lambda ns: sum(Decimal(n["valor"]) for n in ns)
    op = sorted(grupos, key=lambda c: (-len(grupos[c]), -total(grupos[c])))
    i = 0
    if len(op) > 1 and escolher:
        i = escolher("Quais notas vão neste CT-e?", [f"{len(grupos[c])} notas do CNPJ {c} (R$ {total(grupos[c])})" for c in op])
    d["remetente"], d["notas"] = op[i], ordem_de_impressao(grupos[op[i]])
    d["fora"] = [n for c in op if c != op[i] for n in grupos[c]]
    d["valor"] = sum(Decimal(n["valor"]) for n in d["notas"])
    d["peso"] = sum(Decimal(n["peso"]) for n in d["notas"])


def campos_da_nota(d, i, n):
    """[(campo, texto)] na ordem em que sao escritos."""
    s = f"{i}_id0"
    return [(f"nf_numero{s}", n["numero"]), (f"nf_serie{s}", int(n["chave"][22:25])), (f"nf_emissao{s}", n.get("emissao") or d["emissao"]),
            (f"nf_valor{s}", n["valor"]), (f"nf_peso{s}", n["peso"]), *([(f"nf_volume{s}", n["volume"])] if n.get("volume") else []),
            # o GW repete o conteudo da linha de cima: escreve sempre, mesmo vazio
            (f"nf_conteudo{s}", n.get("conteudo", "")), *([(f"nf_ncm{s}", n["ncm"])] if n.get("ncm") else []), (f"nf_chave_nf{s}", n["chave"])]


def mesmo(tela, certo):
    """O GW pode mudar o jeito de escrever (2849.53 -> 2.849,53; 1 -> 001; corta texto comprido)."""
    import emitir
    tela, certo = " ".join(tela.upper().split()), " ".join(str(certo).upper().split())
    if tela == certo or (len(tela) >= 20 and certo.startswith(tela)):
        return True
    try:
        return emitir.dinheiro(tela) == emitir.dinheiro(certo) if tela and certo else False
    except ArithmeticError:  # nao e numero
        return False


def arrumar(f, campos):
    """Le tudo de volta de uma vez e reescreve so o que ficou diferente. Quem decide se pode salvar e o conferir."""
    tela = f.evaluate("ids => ids.map(i => document.getElementById(i).value)", [c for c, _ in campos])
    ruins = [c for c, agora in zip(campos, tela) if not mesmo(agora, c[1])]
    for campo, texto in ruins:
        por(f, campo, texto)
    if ruins:
        print(f"\nO GW mudou {len(ruins)} campo(s) das notas. Escrevi de novo.", flush=True)


# Dentro do estado: 40 - Isenta (decisao do usuario em 09/12/2026). Para fora: como em 50 dos 51 CT-es de PE para AL e PB
# autorizados entre 12/2025 e 12/2026, olhados no GW a pedido dele em 11/12/2026. Ele confirmou: 12 fora de PE.
# Estado que ainda nao teve CT-e: so vale se o proprio GW puser 12.
ISENTA, TRIBUTADA = ("5", "40 - Isenta"), ("1", "00 - Tributada integralmente")
ICMS_FORA, JA_FOMOS = Decimal(12), ("AL", "PB")


def icms_certo(f):
    """((opcao, nome) da situacao do ICMS, aliquota) pelos estados de origem e destino que o GW pos na tela."""
    ler = lambda *campos: next((x for x in (f.evaluate("c => (document.getElementById(c) || {value: ''}).value.trim().toUpperCase()", c) for c in campos) if x), "")
    de, para = ler("uf_origem", "rem_uf"), ler("uf_destino", "dest_uf")
    if not de or not para:
        if Decimal(valor_de(f, "aliquota") or "0") or ler("cfop_ctrc").startswith("6"):
            raise Problema("a carga vai para outro estado e não consegui ver qual, para pôr o ICMS")
        return ISENTA, Decimal(0)
    if de == para == "PE":
        return ISENTA, Decimal(0)
    if de != "PE" or para not in JA_FOMOS and Decimal(valor_de(f, "aliquota") or "0") != ICMS_FORA:
        raise Problema(f"ainda não sei o ICMS de {de} para {para}. O CT-e não foi salvo")
    return TRIBUTADA, ICMS_FORA


def por_icms(pagina, f):
    """Por ultimo, porque clicar em CIF volta a situacao para "00"."""
    (opcao, _), aliquota = icms_certo(f)
    mudar = "([c, v]) => { const e = document.getElementById(c); e.value = v; e.dispatchEvent(new Event('change', {bubbles: true})); }"
    f.evaluate(mudar, ["stIcms", opcao])
    pagina.wait_for_timeout(1000)
    if aliquota:
        if Decimal(valor_de(f, "aliquota") or "0") != aliquota:
            f.evaluate(mudar, ["aliquota", f"{aliquota}.00"])
        f.evaluate("recalcular(false)")  # acerta o valor do imposto
        pagina.wait_for_timeout(800)


def preencher(pagina, f, d, destino, hoje):
    print("Remetente e destinatário...", flush=True)
    cliente(pagina, f, "rem_cnpj", "idremetente", d["remetente"], "remetente")
    cliente(pagina, f, "dest_cnpj", "iddestinatario", destino, "destinatário")
    f.locator("#fretepago_sim").click()
    esperar(pagina, lambda: so_digitos(valor_de(f, "con_cnpj")) == d["remetente"], 25, "o pagador do frete")
    pagina.wait_for_timeout(1000)
    if f.evaluate("countNotes(0)"):
        raise Problema("o formulário já tinha notas")
    for i, n in enumerate(d["notas"], 1):
        print(f"\rNota {i} de {len(d['notas'])}...   ", end="", flush=True)
        f.locator('[onclick="incluiNF();"]').click()
        esperar(pagina, lambda: f.evaluate("countNotes(0)") == i, 15, f"a linha da nota {n['numero']}")
        for campo, texto in campos_da_nota(d, i, n):
            por(f, campo, texto)
    arrumar(f, [c for i, n in enumerate(d["notas"], 1) for c in campos_da_nota(d, i, n)])
    print("\nFrete, previsão e OBS...", flush=True)
    f.locator("#tipotaxa").select_option("3")  # Combinado
    pagina.wait_for_timeout(1000)
    # seguro por conta da Transportadora, como nos CT-es importados por XML (o campo fica em outra aba da tela)
    f.evaluate("() => { const e = document.getElementById('respseg'); e.value = '4'; e.dispatchEvent(new Event('change', {bubbles: true})); }")
    por(f, "valor_frete", d["frete"])
    por(f, "dtprevisao", hoje)
    d["previsao"] = hoje  # emitir.virou_o_dia: a emissao pode atravessar a meia-noite
    for i, linha in enumerate(d["obs"][:3], 1):
        por(f, f"obs_lin{i}", linha)
    pagina.wait_for_timeout(1000)
    por_icms(pagina, f)


def conferir(f, d, destino, hoje):
    """Le de volta tudo o que foi escrito e devolve a lista do que nao bateu."""
    erros = []

    def igual(oque, tela, certo):
        if tela != certo:
            erros.append(f"{oque}: está {tela}, deveria ser {certo}")

    num = lambda campo: Decimal(valor_de(f, campo) or "0")
    igual("Quantidade de notas", f.evaluate("countNotes(0)"), len(d["notas"]))
    for i, n in enumerate(d["notas"], 1):
        s = f"{i}_id0"
        igual(f"Chave da nota {n['numero']}", valor_de(f, f"nf_chave_nf{s}"), n["chave"])
        igual(f"Número da nota {n['numero']}", valor_de(f, f"nf_numero{s}"), str(n["numero"]))
        igual(f"Valor da nota {n['numero']}", num(f"nf_valor{s}"), Decimal(n["valor"]))
        igual(f"Peso da nota {n['numero']}", num(f"nf_peso{s}"), Decimal(n["peso"]))
    if not valor_de(f, "nf_conteudo1_id0").strip():
        erros.append("Produto da primeira nota: está vazio, e assim o MDF-e é rejeitado")
    if len(so_digitos(valor_de(f, "nf_ncm1_id0"))) != 8:
        erros.append("NCM da primeira nota: está vazio ou incompleto, e assim o MDF-e é rejeitado")
    igual("Soma das notas", num("vlmercadoria"), d["valor"])
    igual("Peso total", num("peso"), d["peso"])
    igual("Remetente", so_digitos(valor_de(f, "rem_cnpj")), d["remetente"])
    igual("Destinatário", so_digitos(valor_de(f, "dest_cnpj")), destino)
    igual("Pagador", so_digitos(valor_de(f, "con_cnpj")), d["remetente"])
    igual("Tipo de frete", valor_de(f, "tipotaxa"), "3")
    igual("Seguro", valor_de(f, "respseg"), "4")
    (_, situacao), aliquota = icms_certo(f)
    igual("ICMS", f.evaluate("() => { const e = document.getElementById('stIcms'); return e.selectedOptions.length ? e.selectedOptions[0].text.trim() : ''; }"), situacao)
    igual("Alíquota do ICMS", num("aliquota"), aliquota)
    if aliquota:
        igual("Valor do ICMS", num("icms"), (Decimal(d["frete"]) * aliquota / 100).quantize(Decimal("0.01")))
    igual("CIF marcado", f.locator("#fretepago_sim").is_checked(), True)
    igual("Frete", num("valor_frete"), Decimal(d["frete"]))
    igual("Total", num("total"), Decimal(d["frete"]))
    igual("Previsão de entrega", valor_de(f, "dtprevisao"), hoje)
    igual("OBS", [valor_de(f, f"obs_lin{i}") for i in (1, 2, 3)][: len(d["obs"])], d["obs"][:3])
    return erros


# --------------------------------------------------------------- programa
def cnpj_ok(c):
    """Confere os dois digitos verificadores."""
    if len(c) != 14 or len(set(c)) == 1:
        return False
    for n in (12, 13):
        resto = sum(int(x) * (2 + i % 8) for i, x in enumerate(reversed(c[:n]))) % 11
        if int(c[n]) != (0 if resto < 2 else 11 - resto):
            return False
    return True


def guardar_loja(num, cnpj, base):
    arq = base / "Programa" / "lojas.csv"
    texto = arq.read_text(encoding="utf-8-sig") if arq.exists() else "loja;cnpj\n"
    arq.write_text(texto + f"{num};{cnpj}\n", encoding="utf-8-sig")


def ultima_loja(d):
    """(numero, nome). Com mais de uma loja, o destinatario final e sempre a ultima da rota (regra do usuario em 10/12/2026)."""
    rota = d.get("rota", [])
    na_carga = dict.fromkeys((int(n["loja"]), n["nome_loja"]) for n in d["notas"])
    return max(na_carga, key=lambda l: rota.index(l[0]) if l[0] in rota else -1)


def escolher_destino(d, lojas, base=BASE):
    num, nome = ultima_loja(d)
    cnpj = lojas.get(num)
    while not cnpj:
        c = so_digitos(digitar(f"Não conheço o CNPJ da loja {num} {nome}. Digite o CNPJ (só desta vez, eu guardo): "))
        if cnpj_ok(c):
            cnpj = c
            guardar_loja(num, c, base)
        else:
            print("Esse CNPJ não é válido. Confira os 14 números.")
    return cnpj, nome


class Avisos:
    """Durante o preenchimento responde os avisos do GW; depois deixa todos para a pessoa."""

    def __init__(self):
        self.automatico, self.lista = True, []
        self.emitindo, self.emissao, self.perguntas = False, [], 0

    def comecar(self):
        """Emissao: avisos simples sao lidos e fechados; perguntas ficam na tela para a pessoa."""
        self.emitindo, self.automatico, self.emissao, self.perguntas = True, False, [], 0

    def __call__(self, dialogo):
        if self.emitindo:
            texto = " ".join(dialogo.message.split())
            if dialogo.type == "alert":
                self.emissao.append(texto)
                print(f"  Aviso do GW: {texto}", flush=True)
                dialogo.accept()
            elif dialogo.type == "beforeunload":
                dialogo.accept()
            else:
                self.perguntas += 1
                print(f"\n>>> O GW ESTÁ PERGUNTANDO (responda na janela do navegador): {texto}", flush=True)
            return
        if self.automatico:
            self.lista.append(dialogo.message)
            dialogo.accept()


def escolher_carga():
    canceladas = BASE / "Programa" / "canceladas.txt"
    fora = canceladas.read_text(encoding="utf-8-sig").split() if canceladas.exists() else []
    op = sorted((p.stem for p in pasta_cargas(BASE).glob("*.json") if p.stem not in fora), key=int, reverse=True)[:15]
    if not op:
        raise Problema("nenhuma carga com valor e peso por nota")
    placa = lambda n: re.search(r"(?m)^placa=(.+)$", (pasta_cargas(BASE) / f"{n}.txt").read_text(encoding="utf-8-sig"))[1].strip()
    return op[perguntar("Qual carga?", [f"{n} - {placa(n)}" for n in op])]


def respostas(d, guardadas):
    """Emitente, produto e destinatario. Numa emissao que parou no meio, usa as mesmas respostas da primeira vez."""
    if guardadas:
        separar_emitente(d, lambda titulo, op: next(i for i, o in enumerate(op) if guardadas["remetente"] in o))
        d["notas"][0].update(conteudo=guardadas["conteudo"], ncm=guardadas["ncm"])
        d["destino"], d["nome_destino"] = guardadas["destino"], guardadas["nome_destino"]
        return
    separar_emitente(d)
    produto_principal(d)
    d["destino"], d["nome_destino"] = escolher_destino(d, lojas_conhecidas())


def preencher_e_conferir(pagina, d, hoje, avisos):
    """(tela, o que nao bateu, o que falta no motorista). Nao salva nada, entao se nao bater refaz uma vez do zero."""
    r = tentar_preencher(pagina, d, hoje)
    if r[1] and not pagina.is_closed():
        print("\nNão bateu na primeira vez: " + "; ".join(r[1][:3]) + ".\nVou abrir a tela de novo e refazer.", flush=True)
        avisos.lista.clear()
        r = tentar_preencher(pagina, d, hoje)
    return r


def tentar_preencher(pagina, d, hoje):
    from playwright.sync_api import Error
    f, falta = None, ""
    try:
        f = abrir_formulario(pagina)
        tempo.passo("abrir CT-e")
        preencher(pagina, f, d, d["destino"], hoje)
        tempo.passo(f"preencher {len(d['notas'])} notas")
        erros = conferir(f, d, d["destino"], hoje) + conferir_cobranca(pagina, f, d["frete"], d["empresa"])
    except (Problema, Error) as e:
        return f, [str(e).splitlines()[0]], ""
    if not erros:
        try:
            try:
                falta = escolher_motorista(pagina, f, d)
            except (Problema, Error):  # a janela do motorista nao abriu ou nao respondeu
                if pagina.is_closed():
                    raise
                falta = escolher_motorista(pagina, f, d)
            tempo.passo("motorista")
            erros = conferir(f, d, d["destino"], hoje) + conferir_cobranca(pagina, f, d["frete"], d["empresa"])  # a escolha do motorista nao pode ter mexido no resto
        except (Problema, Error) as e:
            falta = f"não consegui escolher o motorista ({str(e).splitlines()[0]}): escolha {d['motorista']}"
    return f, erros, falta


def resolver_motorista(f, d, falta, enter=lambda t: perguntar(t, ["Já resolvi, pode continuar"])):
    """A pessoa acerta o motorista na tela e avisa; a carreta tem que ser a da carga."""
    while falta:
        enter(f"MOTORISTA: {falta}.\nResolva na janela do GW e depois me avise aqui.")
        if not re.fullmatch(r"[1-9]\d*", valor_de(f, "idmotorista")) or not valor_de(f, "vei_placa").strip():
            falta = "falta o motorista ou o veículo"
        elif valor_de(f, "car_placa").strip() != d["placa"]:
            falta = f"a carreta está {valor_de(f, 'car_placa') or 'vazia'}, mas a carga é da {d['placa']}"
        else:
            falta = ""
    d["motorista_gw"], d["cavalo"] = valor_de(f, "motor_nome").strip(), valor_de(f, "vei_placa").strip()


def emitir_tudo(ctx, pagina, d, hoje, avisos):
    """CT-e, DACTE, MDF-e e CIOT. Se o CT-e desta carga ja existe no GW, continua dele."""
    import emitir
    numero = d["numero"]
    entrar(pagina)
    tempo.passo("login")
    emitir.conta_certa(ctx, d["empresa"])
    diario = emitir.ler(BASE, numero)
    cte = emitir.procurar_cte(ctx, d)
    tempo.passo("procurar CT-e")
    if cte:
        dono = emitir.dono_do_cte(BASE, numero, cte["numero"])
        if dono:  # 15/12/2026: a 0000 reaproveitou o CT-e 3026 da 0000 cancelada, com romaneio, ordem das lojas e destino da outra
            raise Problema(f"o CT-e {int(cte['numero'])} foi emitido para a carga {dono}, cancelada no Fast Delivery, e tem as mesmas notas. "
                           f"Ele precisa ser cancelado no GW antes de emitir esta carga")
        print(f"O CT-e {int(cte['numero'])} desta carga já está no GW ({emitir.STATUS[cte['status']]}). Vou continuar dele.", flush=True)
        d.update({k: diario[k] for k in ("motorista_gw", "cavalo") if diario.get(k)})
        if not d.get("cavalo"):  # o CT-e foi salvo pela pessoa: o manifesto tem que vir com o motorista e o cavalo de sempre
            nome, cavalo = motorista_no_gw(d["placa"], d["motorista"], BASE)
            d.update({"motorista_gw": nome, "cavalo": cavalo} if cavalo else {})
    else:
        if diario.get("pedido") or diario.get("etapa") not in (None, "cte"):
            emitir.incerto(BASE, numero, "transmitir o CT-e")
        f, erros, falta = preencher_e_conferir(pagina, d, hoje, avisos)
        for a in dict.fromkeys(avisos.lista):
            print(f"Aviso que o GW mostrou: {a}")
        if erros:
            raise Problema("o CT-e NÃO foi salvo, porque não bateu:\n  - " + "\n  - ".join(erros) + "\nNÃO SALVE este CT-e")
        print(f"\nTUDO CONFERIDO: {len(d['notas'])} notas, R$ {d['valor']}, {d['peso']} kg, frete {d['frete']}.")
        avisos.automatico = False
        resolver_motorista(f, d, falta)
        erros = conferir_cobranca(pagina, f, d["frete"], d["empresa"])
        if erros:
            raise Problema("o CT-e NÃO foi salvo: " + "; ".join(erros) + ". NÃO SALVE este CT-e")
        print(f"Motorista {d['motorista_gw']}, veículo {d['cavalo']}, carreta {d['placa']}.", flush=True)
        n = d["notas"][0]
        emitir.anotar(BASE, numero, etapa="cte", pedido=False, remetente=d["remetente"], conteudo=n["conteudo"], ncm=n["ncm"],
                      destino=d["destino"], nome_destino=d["nome_destino"], motorista_gw=d["motorista_gw"], cavalo=d["cavalo"])
        cte = emitir.transmitir_cte(ctx, pagina, f, d, BASE, avisos)
    mdfe, sem_pdf = emitir.depois_do_cte(ctx, pagina, d, cte, BASE, avisos)
    print(f"\n*** TUDO PRONTO: CT-e {int(cte['numero'])} e MDF-e autorizados, CIOT {mdfe['ciot']}. ***" + (f"\n{sem_pdf}" if sem_pdf else ""))


def so_preencher(pagina, d, hoje, avisos):
    """Contas em que a emissao automatica ainda nao foi vista funcionando: para antes de salvar."""
    f, erros, falta = preencher_e_conferir(pagina, d, hoje, avisos)
    avisos.automatico = False
    for a in dict.fromkeys(avisos.lista):
        print(f"Aviso que o GW mostrou: {a}")
    if erros:
        print("\n*** NÃO SALVE ESTE CT-e. Não bateu: ***\n  - " + "\n  - ".join(erros))
    else:
        print(f"\nTUDO CONFERIDO: {len(d['notas'])} notas, R$ {d['valor']}, {d['peso']} kg, frete {d['frete']}."
              + (f"\n\n*** MOTORISTA: {falta}. ***" if falta else f"\nMotorista {valor_de(f, 'motor_nome')}, veículo {valor_de(f, 'vei_placa')}, carreta {valor_de(f, 'car_placa')}.")
              + "\n\nAgora é com você: confira a tela e clique em Salvar."
              + "\nAntes de transmitir, olhe no Fast Delivery se a carga não ficou riscada (cancelada).")
    return 1 if erros else 0


def abrir_navegador(p, empresa, avisos):
    ctx = navegador.abrir(p, "gw-" + re.sub(r"\W+", "-", empresa.lower()), "GW", empresa, no_viewport=True, args=["--start-maximized"])
    ctx.on("dialog", avisos)
    return ctx, ctx.pages[0] if ctx.pages else ctx.new_page()


def esperar_fechar(ctx):
    from playwright.sync_api import Error
    if conversa.NA_CENTRAL:
        try:
            # no automatico fecha logo, para as outras cargas nao ficarem esperando
            conversa.AUTO or conversa.pedir("Olhe a tela do GW, se precisar. Quando terminar, eu fecho o navegador.", ["Fechar o navegador"])
        except EOFError:
            pass
        try:
            ctx.close()
        except Error:
            pass  # a pessoa ja tinha fechado
        return
    print("\nQuando terminar, feche a janela do navegador.", flush=True)
    try:
        while ctx.pages:
            ctx.pages[0].wait_for_timeout(1000)
    except Error:
        pass


def main():
    from playwright.sync_api import Error, TimeoutError as Demorou, sync_playwright
    import emitir

    numero = sys.argv[1] if len(sys.argv) > 1 else escolher_carga()
    d = carregar(numero)
    respeitar_espera(numero)
    ano, mes, dia = re.search(r"(?m)^data=(\d{4})-(\d\d)-(\d\d)", (pasta_cargas(BASE) / f"{numero}.txt").read_text(encoding="utf-8-sig")).groups()
    d["emissao"] = f"{dia}/{mes}/{ano}"
    print(f"\nCarga {d['numero']} | {d['placa']} | {d['motorista']} | {len(d['notas'])} notas | R$ {d['valor']} | {d['peso']} kg | frete {d['frete']}")
    diario = emitir.ler(BASE, numero)
    respostas(d, diario if diario.get("destino") and (diario.get("pedido") or diario["etapa"] != "cte") else None)
    hoje = date.today().strftime("%d/%m/%Y")
    print(f"Destinatário: {d['nome_destino']} ({d['destino']})\nEmpresa: {d['empresa']}", flush=True)

    avisos, codigo = Avisos(), 1
    with sync_playwright() as p:
        ctx, pagina = abrir_navegador(p, d["empresa"], avisos)
        tempo.passo("abrir navegador")
        try:
            if d["empresa"] in emitir.CONTAS:
                emitir_tudo(ctx, pagina, d, hoje, avisos)
                codigo = 0
                emitir.anotar(BASE, numero, fora=[n["numero"] for n in d["fora"] + d.get("sem_chave", [])])
                if not emitir.ler(BASE, numero).get("aviso"):
                    ctx.close()  # deu tudo certo: nao ha o que olhar, a Central avisa
                    return 0
            else:
                codigo = so_preencher(pagina, d, hoje, avisos)
        except (Problema, Error) as e:
            motivo = str(e) if isinstance(e, Problema) else f"o navegador foi fechado ou falhou ({str(e).splitlines()[0]})"
            print(f"\n*** PAREI: {motivo}. ***")
            if isinstance(e, emitir.SefazFora):
                emitir.marcar_sefaz(BASE, numero, motivo)
            elif conversa.AUTO and isinstance(e, emitir.rota.NaoCarregou):
                emitir.marcar_rota(BASE, numero, motivo)
            elif conversa.AUTO and d["empresa"] in emitir.CONTAS and isinstance(e, (SemResposta, Demorou)):
                emitir.marcar_gw(BASE, numero, resumo_do_motivo(motivo))
            elif d["empresa"] in emitir.CONTAS:
                emitir.anotar(BASE, numero, aviso=resumo_do_motivo(motivo))
        finally:
            tempo.gravar(BASE, numero)
        avisos.emitindo = avisos.automatico = False
        fora = d["fora"] + d.get("sem_chave", [])
        if fora:
            print(f"\n*** FICARAM DE FORA {len(fora)} notas de outro CNPJ: {', '.join(n['numero'] for n in fora)}"
                  f" (R$ {sum(Decimal(n['valor']) for n in fora)}) ***")
        if emitir.ler(BASE, numero).get("sefaz"):
            ctx.close()  # a Central tenta de novo sozinha: nao ha o que a pessoa olhar
        else:
            esperar_fechar(ctx)
    return codigo


class _EmDois:
    """Escreve na janela da emissao e no arquivo da carga."""

    def __init__(self, tela, arquivo):
        self.tela, self.arquivo = tela, arquivo

    def write(self, texto):
        n = self.tela.write(texto)
        try:
            self.arquivo.write(texto)
            self.arquivo.flush()
        except Exception:
            pass
        return n

    def flush(self):
        self.tela.flush()

    def __getattr__(self, nome):
        return getattr(self.tela, nome)


def guardar_saida():
    """Tudo o que a emissao escreve, inclusive um erro desconhecido, fica em Programa\\emissao\\<carga>.log
    (18/12/2026: a 117570 parou no CIOT e o motivo so apareceu na janela, que fecha)."""
    if len(sys.argv) < 2 or not sys.argv[1].isdigit():
        return
    arq = BASE / "Programa" / "emissao" / f"{sys.argv[1]}.log"
    try:
        arq.parent.mkdir(exist_ok=True)
        if arq.exists() and arq.stat().st_size > 2_000_000:
            arq.unlink()  # nao cresce sem fim
        f = open(arq, "a", encoding="utf-8")
        f.write(f"\n===== {datetime.now():%d/%m/%Y %H:%M:%S} =====\n")
        f.flush()
    except OSError:
        return
    sys.stdout, sys.stderr = _EmDois(sys.stdout, f), _EmDois(sys.stderr, f)


def executar():
    guardar_saida()
    try:
        return main()
    except Problema as e:
        print(f"\nNão deu para continuar: {e}.")
        if len(sys.argv) > 1:
            import emitir
            emitir.anotar(BASE, sys.argv[1], aviso=resumo_do_motivo(str(e)))
        return 1


if __name__ == "__main__":
    import gw  # o emitir.py usa o modulo gw: tem que ser o mesmo, senao Problema vira outra classe
    sys.exit(gw.executar())
