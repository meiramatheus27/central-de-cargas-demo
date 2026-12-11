"""CT-e complementar no GW: puxa tudo do CT-e original e muda tomador, valor, data da entrega e OBS.

Com o tomador original sai como Complementar. Com outro tomador sai como REENTREGA: a SEFAZ nega o
complementar com tomador diferente (rejeicao 804, 10/12/2026) e o GW nao salva CT-e Normal com nota ja usada.
Confere tudo, SEMPRE pergunta antes de transmitir, e baixa o DACTE. Nao faz MDF-e.
"""
import json
import re
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import conversa
import emitir
import gw
from gw import Problema, so_digitos, valor_de

EMPRESAS = (("Empresa A", "Empresa A Logística"), ("Empresa B", "Empresa B"))  # (conta, nome na tela). So a Empresa A ja foi vista no GW real

TITULO = "CT-e Complementar/Reentrega"


# ------------------------------------------------------------- perguntas
def ler_valor(t):
    t = re.sub(r"[R$\s]", "", t)
    try:
        v = Decimal(t.replace(".", "").replace(",", ".") if "," in t else t)
    except InvalidOperation:
        return None
    return v if v > 0 and v == v.quantize(Decimal("0.01")) else None


def ler_data(t, hoje=None):
    """Data dd/mm/aaaa de hoje em diante; vazio = hoje."""
    hoje = hoje or date.today()
    try:
        d = datetime.strptime(t.strip(), "%d/%m/%Y").date() if t.strip() else hoje
    except ValueError:
        return None
    return d if d >= hoje else None


def ler_tomador(t, lojas):
    """CNPJ a partir do numero da loja ou do proprio CNPJ; '' = o mesmo do original; None = nao entendi."""
    n = so_digitos(t)
    if not t.strip():
        return ""
    return n if len(n) == 14 else lojas.get(int(n)) if n else None


def validar(t, lojas):
    """{campo: texto digitado} -> (dados, {campo: erro})."""
    numero, motivo = so_digitos(t["original"]), " ".join(t["motivo"].split())
    d = {"empresa": t["empresa"], "original": int(numero or 0), "valor": ler_valor(t["valor"]), "tomador": ler_tomador(t["tomador"], lojas), "entrega": ler_data(t["entrega"]), "motivo": motivo}
    erros = {}
    if d["empresa"] not in [e for e, _ in EMPRESAS]:
        erros["empresa"] = "Escolha a empresa."
    if not d["original"]:
        erros["original"] = "Digite o número, por exemplo 1234."
    if d["valor"] is None:
        erros["valor"] = "Valor inválido. Use vírgula nos centavos."
    if d["tomador"] is None:
        erros["tomador"] = "Não conheço essa loja. Digite o CNPJ dela, com 14 números."
    elif d["tomador"] and not gw.cnpj_ok(d["tomador"]):
        erros["tomador"] = "Esse CNPJ não é válido. Confira os 14 números."
    if d["entrega"] is None:
        erros["entrega"] = "Data inválida ou já passada."
    if not motivo:
        erros["motivo"] = "Escreva a observação."
    elif len(motivo) > 390:
        erros["motivo"] = f"O GW aceita 390 letras e a observação tem {len(motivo)}."
    if not erros:
        d.update(valor=str(d["valor"]), entrega=d["entrega"].strftime("%d/%m/%Y"))
    return d, erros


class Formulario:
    """Formulario da Central. Tudo preenchido e valido: chama ao_enviar(dados)."""

    def __init__(self, janela, lojas, ao_enviar):
        import customtkinter as ctk
        import visual as v
        self.janela, self.lojas, self.ao_enviar, self.erros = janela, lojas, ao_enviar, {}
        v.texto(janela, TITULO, 22, True).pack(fill="x", padx=28, pady=(24, 0))
        cartao = ctk.CTkFrame(janela, fg_color=v.CARTAO, corner_radius=14, border_width=1, border_color=v.BORDA)
        cartao.pack(fill="x", padx=28, pady=(16, 20))
        q = ctk.CTkFrame(cartao, fg_color="transparent")
        q.pack(fill="x", padx=12, pady=(0, 2))
        for i in range(3):  # tres colunas do mesmo tamanho
            q.grid_columnconfigure(i, weight=1, uniform="campo")
        estilo = {"font": v.fonte(15), "fg_color": v.CAMPO, "border_color": v.BORDA, "text_color": v.TEXTO, "border_width": 1, "corner_radius": 8}

        def lugar(nome, rotulo, linha, coluna=0, largura=3):
            f = ctk.CTkFrame(q, fg_color="transparent")
            f.grid(row=linha, column=coluna, columnspan=largura, sticky="new", padx=8, pady=(18, 0))
            v.texto(f, rotulo, 12, True, cor=v.SUAVE).pack(fill="x", pady=(0, 6))
            self.erros[nome] = v.texto(f, "", 12, cor=v.TONS["vermelho"][1], wraplength=640 if largura == 3 else 200)
            return f

        def destacar(c):
            """O campo em que a pessoa esta escrevendo fica com a borda colorida."""
            c.bind("<FocusIn>", lambda e: c.configure(border_color=v.ACAO), add="+")
            c.bind("<FocusOut>", lambda e: c.configure(border_color=v.BORDA), add="+")

        self.empresa = v.escolha(lugar("empresa", "Empresa", 0), [nome for _, nome in EMPRESAS])
        self.empresa.configure(height=40)
        self.empresa.pack(fill="x")
        self.campos = {}
        for nome, rotulo, linha, coluna, largura, dica in (("original", "Número do CT-e original", 1, 0, 1, None), ("valor", "Valor (R$)", 1, 1, 1, None), ("entrega", "Data da entrega", 1, 2, 1, None),
                                                           ("tomador", "Quem paga", 2, 0, 3, "Número da loja ou CNPJ. Vazio: o mesmo do CT-e original")):
            c = self.campos[nome] = ctk.CTkEntry(lugar(nome, rotulo, linha, coluna, largura), width=210, height=40, placeholder_text=dica, placeholder_text_color=v.SUAVE, **estilo)
            c.pack(fill="x")
            destacar(c)
        self.campos["entrega"].insert(0, date.today().strftime("%d/%m/%Y"))
        self.motivo = ctk.CTkTextbox(lugar("motivo", "Observação do CT-e", 3), height=140, wrap="word", **estilo)
        self.motivo.pack(fill="x")
        destacar(self.motivo)
        self.b_enviar = v.botao(q, "Continuar", self.enviar, principal=True, height=42)
        self.b_enviar.grid(row=4, column=0, columnspan=3, sticky="ew", padx=8, pady=20)

    def enviar(self):
        textos = {n: c.get() for n, c in self.campos.items()}
        textos.update(empresa=next((e for e, nome in EMPRESAS if nome == self.empresa.get()), ""), motivo=self.motivo.get("1.0", "end"))
        d, erros = validar(textos, self.lojas)
        for nome, rotulo in self.erros.items():
            rotulo.configure(text=erros.get(nome, ""))
            rotulo.pack(fill="x", pady=(3, 0)) if nome in erros else rotulo.pack_forget()
        if not erros:
            self.janela.destroy()
            self.ao_enviar(d)

# ------------------------------------------------------------- formulario
def notas_da_tela(f):
    return f.evaluate(r"() => [...document.querySelectorAll('input')].filter(e => /^nf_chave_nf\d+_id0$/.test(e.id)).map(e => e.value)")


def por_campo(f, campo, v):
    f.evaluate("([c, v]) => { const e = document.getElementById(c); e.value = v; e.dispatchEvent(new Event('change', {bubbles: true})); }", [campo, v])


def puxar_original(pagina, f, numero, tipo):
    """Tipo Complementar ou Reentrega -> tres pontinhos -> escolhe o CT-e. Devolve o que o GW trouxe do original."""
    print(f"Consultando o CT-e original {numero}...", flush=True)
    f.locator("#tipoConhecimento").select_option(tipo)
    with pagina.expect_popup(timeout=15000) as aberta:
        f.locator("#localiza_ctrc").click()
    janela = aberta.value
    try:
        janela.locator("#campo_consulta").wait_for(timeout=20000)
        janela.evaluate("n => { setTimeout(() => consulta('nfiscal', '4', n), 0); }", f"{numero:06d}")
        achados = janela.locator("[onclick*='retornapai']").filter(has_text=re.compile(rf"^\s*0*{numero}\s*$"))
        try:
            achados.first.wait_for(timeout=20000)
        except Exception:
            raise Problema(f"não achei o CT-e {numero} na janela do GW")
        if achados.count() != 1:
            raise Problema(f"há {achados.count()} CT-es com o número {numero}")
        idcte = re.search(r"retornapai\((\d+)", achados.get_attribute("onclick"))[1]
        emitir.clicar(achados)  # o GW pergunta se traz as notas; o Avisos responde que sim
        gw.esperar(pagina, lambda: valor_de(f, "id_dev_reen") == idcte and notas_da_tela(f), 40, "a escolha do CT-e original")
        antes = None
        while antes != notas_da_tela(f):  # as notas entram uma a uma
            antes = notas_da_tela(f)
            pagina.wait_for_timeout(2500)
    finally:
        if not janela.is_closed():
            janela.close()
    if not all(re.fullmatch(r"\d{44}", k) for k in antes):
        raise Problema("alguma nota veio sem a chave")
    return {"id": idcte, "notas": antes, "icms": valor_de(f, "stIcms"), "aliquota": valor_de(f, "aliquota"), "tipotaxa": valor_de(f, "tipotaxa"),
            "total": valor_de(f, "total"), "placa": valor_de(f, "car_placa").strip(), "veiculo": valor_de(f, "vei_placa").strip(),
            "motorista": valor_de(f, "motor_nome").strip(), **{c: so_digitos(valor_de(f, f"{c}_cnpj")) for c in ("rem", "dest", "con")}}


def trocar_tomador(pagina, f, cnpj):
    antes = valor_de(f, "idconsignatario")
    c = f.locator("#con_cnpj")
    c.click()
    c.fill(cnpj)
    c.press("Enter")
    gw.esperar(pagina, lambda: re.fullmatch(r"[1-9]\d*", valor_de(f, "idconsignatario")) and valor_de(f, "idconsignatario") != antes, 25, "a busca do tomador")
    pagina.wait_for_timeout(2500)


def obs1(d):
    return (f"Complemento do CTRC: {d['original']:06d}" if d["tipo"] == "c" else f"Reentrega do CTRC: {d['original']:06d}")


def preencher(pagina, f, d, o):
    if d["tomador"] != o["con"]:
        print("Alterando o tomador...", flush=True)
        trocar_tomador(pagina, f, d["tomador"])
    print("Preenchendo valor, data e OBS...", flush=True)
    # trocar o tomador zera o frete, tira o Combinado e volta o ICMS para 00: tudo e posto de novo
    f.locator("#tipotaxa").select_option("3")
    pagina.wait_for_timeout(1000)
    por_campo(f, "respseg", "4")
    gw.por(f, "valor_frete", d["valor"])
    gw.por(f, "dtprevisao", d["entrega"])
    gw.por(f, "obs_lin1", obs1(d))
    gw.por(f, "obs_lin2", d["motivo"])
    pagina.wait_for_timeout(1000)
    por_campo(f, "stIcms", o["icms"])
    pagina.wait_for_timeout(800)
    if Decimal(valor_de(f, "aliquota") or "0") != Decimal(o["aliquota"] or "0"):
        por_campo(f, "aliquota", o["aliquota"])
    f.evaluate("recalcular(false)")  # acerta valor do ICMS, duplicata e apropriacao
    pagina.wait_for_timeout(800)


def conferir(f, d, o):
    erros = []

    def igual(oque, tela, certo):
        if tela != certo:
            erros.append(f"{oque}: está {tela or 'vazio'}, deveria ser {certo}")

    num = lambda c: Decimal(valor_de(f, c) or "0")
    igual("Tipo", valor_de(f, "tipoConhecimento"), d["tipo"])
    igual("CT-e original", valor_de(f, "id_dev_reen"), o["id"])
    igual("Notas", sorted(notas_da_tela(f)), sorted(o["notas"]))
    igual("Remetente", so_digitos(valor_de(f, "rem_cnpj")), o["rem"])
    igual("Destinatário", so_digitos(valor_de(f, "dest_cnpj")), o["dest"])
    igual("Tomador", so_digitos(valor_de(f, "con_cnpj")), d["tomador"])
    igual("Tipo de frete", valor_de(f, "tipotaxa"), "3")
    igual("Valor", num("valor_frete"), d["valor"])
    igual("Total", num("total"), d["valor"])
    igual("ICMS", valor_de(f, "stIcms"), o["icms"])
    igual("Alíquota do ICMS", num("aliquota"), Decimal(o["aliquota"] or "0"))
    igual("Seguro", valor_de(f, "respseg"), "4")
    igual("CIF marcado", f.locator("#fretepago_sim").is_checked(), True)
    igual("Data da entrega", valor_de(f, "dtprevisao"), d["entrega"])
    igual("OBS", [valor_de(f, "obs_lin1"), valor_de(f, "obs_lin2")], [obs1(d), d["motivo"]])
    for oque, campo, certo in (("Motorista", "motor_nome", "motorista"), ("Veículo", "vei_placa", "veiculo"), ("Carreta", "car_placa", "placa")):
        igual(oque, valor_de(f, campo).strip(), o[certo])
    if not o["placa"]:
        erros.append("Carreta: o CT-e original está sem placa")
    return erros


# ------------------------------------------------------------- emissao
def iguais(ctx, d, o):
    """CT-es dos ultimos dias, do mesmo tipo, com as mesmas notas e o mesmo valor."""
    notas = {int(k[25:34]) for k in o["notas"]}
    return [c for s in emitir.STATUS for c in emitir.lista_ctes(ctx, s, date.today() - timedelta(days=5))
            if c["tipo"] == d["tipo"] and c["id"] != o["id"] and c["notas"] == notas and c["valor"] == d["valor"]]


def emitir_complementar(ctx, pagina, d, avisos, base):
    f = gw.abrir_formulario(pagina)
    emitir.conta_certa(ctx, d["empresa"])
    d["tipo"] = "r" if d["tomador"] else "c"
    o = puxar_original(pagina, f, d["original"], d["tipo"])
    if d["tomador"] == o["con"]:  # digitou o mesmo tomador do original: e complementar mesmo
        d["tipo"] = "c"
        f = gw.abrir_formulario(pagina)
        o = puxar_original(pagina, f, d["original"], "c")
    d["tomador"] = d["tomador"] or o["con"]
    nome = "CT-e complementar" if d["tipo"] == "c" else "CT-e de reentrega"
    if d["tipo"] == "r":
        print("O tomador é diferente do CT-e original: a SEFAZ não aceita como complementar, então vai como REENTREGA.")
    ja = iguais(ctx, d, o)
    if ja:
        nomes = ", ".join(f"{int(c['numero'])} ({emitir.STATUS[c['status']]})" for c in ja)
        if gw.perguntar(f"Já existe {nome} com estas notas e este mesmo valor: {nomes}. É para fazer mais um?", ["Não, parar aqui", "Sim, é outro"]) == 0:
            raise Problema(f"já existe o {nome} {nomes}")
    preencher(pagina, f, d, o)
    erros = conferir(f, d, o) + gw.conferir_cobranca(pagina, f, d["valor"], d["empresa"])
    if erros:
        raise Problema("o CT-e NÃO foi salvo, porque não bateu:\n  - " + "\n  - ".join(erros) + "\nNÃO SALVE este CT-e")
    print(f"\nTUDO CONFERIDO\n  Empresa: {d['empresa']}\n  Tipo: {nome.upper()}, com base no CT-e {d['original']}, com as mesmas {len(o['notas'])} notas"
          f"\n  Remetente    {o['rem']}\n  Destinatário {o['dest']}\n  Tomador      {d['tomador']}" + ("" if d["tomador"] == o["con"] else f"   <- mudou, era {o['con']}")
          + f"\n  Valor R$ {d['valor']} | entrega {d['entrega']} | {o['motorista']} | {o['veiculo']} / {o['placa']}\n  OBS: {d['motivo']}")
    print("\nNÃO CLIQUE em Salvar na tela do GW: responda aqui e eu salvo.")
    reais = f"{d['valor']:,.2f}".translate(str.maketrans(",.", ".,"))
    if gw.perguntar(f"Transmitir {nome}?\n\nEmpresa: {d['empresa']}\nCT-e original: {d['original']}\nValor: R$ {reais}\nTomador: {d['tomador']}" + ("" if d["tomador"] == o["con"] else " (diferente do original)"),
                    ["Transmitir", "Não, parar aqui"]):
        raise Problema("você pediu para parar. Nada foi enviado")
    erros = conferir(f, d, o) + gw.conferir_cobranca(pagina, f, d["valor"], d["empresa"])
    if erros:
        raise Problema("a tela mudou depois da conferência: " + "; ".join(erros))
    antigos = {c["id"] for c in ja}
    novo = lambda: next((c for c in iguais(ctx, d, o) if c["id"] not in antigos), None)
    print("Transmitindo...", flush=True)
    avisos.comecar()
    emitir.clicar(emitir.botao_transmitir(pagina))
    c = emitir.acompanhar(pagina, avisos, lambda: next((x for x in [novo()] if x and x["status"] in "CN"), None)) or novo()
    if not c:
        raise Problema("não vi o CT-e aparecer no GW. Olhe na Consulta de CT-e(s) antes de fazer de novo." + emitir.recusa(avisos))
    if c["status"] == "N":
        raise Problema(f"a SEFAZ NEGOU o {nome} {int(c['numero'])}: {c['motivo'] or 'veja o motivo na Consulta de CT-e(s)'}")
    if c["status"] != "C":
        raise Problema(f"o {nome} {int(c['numero'])} está {emitir.STATUS[c['status']]}: resolva na Consulta de CT-e(s)")
    print(f"\n*** {nome.upper()} {int(c['numero'])} AUTORIZADO. ***", flush=True)
    try:
        print(f"DACTE salvo em {emitir.baixar_dacte(ctx, {'empresa': d['empresa'], 'placa': o['placa']}, c, base)}")
    except Exception as e:  # o CT-e ja saiu: o PDF pode ser baixado depois
        d["sem_pdf"] = True
        print(f"Não consegui baixar o DACTE ({str(e).splitlines()[0]}): baixe pelo GW.")
    return c


def main():
    from playwright.sync_api import Error, sync_playwright
    if not conversa.NA_CENTRAL:
        print("Feche e abra a Central de Cargas, e use o botão CT-e complementar de lá.")
        return 1
    d = json.loads(sys.stdin.readline())  # o que a pessoa preencheu no Formulario
    d["valor"] = Decimal(d["valor"])
    print(f"Abrindo o GW da {d['empresa']}...", flush=True)
    avisos, codigo = gw.Avisos(), 1
    with sync_playwright() as p:
        ctx, pagina = gw.abrir_navegador(p, d["empresa"], avisos)
        try:
            c = emitir_complementar(ctx, pagina, d, avisos, gw.BASE)
            codigo = 0
            if not d.get("sem_pdf"):
                print(f"\n*** TUDO PRONTO: {'CT-e complementar' if d['tipo'] == 'c' else 'CT-e de reentrega'} {int(c['numero'])} autorizado. O PDF está na pasta da placa. ***", flush=True)
                ctx.close()
                return 0
        except (Problema, Error) as e:
            print(f"\n*** PAREI: {e if isinstance(e, Problema) else 'o navegador foi fechado ou falhou (' + str(e).splitlines()[0] + ')'}. ***")
        avisos.emitindo = avisos.automatico = False
        gw.esperar_fechar(ctx)
    return codigo


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Problema as e:
        print(f"\nNão deu para continuar: {e}.")
        sys.exit(1)
