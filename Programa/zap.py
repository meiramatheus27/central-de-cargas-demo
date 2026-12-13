"""Manda os PDFs do CT-e e do MDF-e para UM grupo do WhatsApp, pelo WhatsApp Web, num Edge so da Central (pedido do usuario em 11/12/2026).

O usuario sabe que programa no WhatsApp vai contra as regras deles e pode bloquear o numero; por isso e so um grupo, so a carga que acabou de ser emitida.
Regras: so manda se houver UMA conversa com EXATAMENTE o nome cadastrado e ela for um grupo. Antes de enviar, olha o grupo: o PDF que ja
esta la (enviado ou ainda saindo) nao vai de novo. Assim a Central pode tentar outra vez quando o envio nao foi confirmado (pedido do usuario
em 13/12/2026: ate 3 vezes; antes ficava com a pessoa).

    zap.py ensaio            conecta, abre o grupo e vai ate a hora de enviar um PDF de teste, SEM enviar
    zap.py enviar <carga>    manda os dois PDFs
A ultima linha escrita e um JSON com o resultado.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import emitir
import vigia
import whatsapp

BASE = Path(__file__).resolve().parent.parent
SITE, PERFIL = "https://web.whatsapp.com/", Path.home() / ".vigia-cargas" / "whatsapp"
ANEXAR = ", ".join(f"#main footer {x}" for x in ("[data-icon^='plus']", "[data-icon*='clip']", "[data-icon*='attach']", "button[aria-label='Anexar']", "[role=button][aria-label='Anexar']", "button[title='Anexar']"))
ENVIAR = "[aria-label^='Enviar '][aria-label*=' ite'], [data-icon='wds-ic-send-filled'], [data-icon='send'], [role=button][aria-label='Enviar'], button[aria-label='Enviar']"  # hoje: "Enviar 2 itens selecionados"
SAIU = re.compile(r"^\s*(Enviada|Entregue|Lida|Reproduzida)\s*$")  # marca das mensagens da propria pessoa; antes de sair e "Pendente"
DOCUMENTO = re.compile(r"^\s*(Documento|Document)\s*$")
# o texto como a pessoa ve: o WhatsApp desenha os emojis como imagem
TEXTO = "e => { const t = n => n.nodeType === 3 ? n.data : n.tagName === 'IMG' ? (n.alt || '') : [...n.childNodes].map(t).join(''); return t(e).trim(); }"
PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


class Parou(Exception):
    """Nada foi enviado."""


def arquivo(base):
    return base / "Programa" / "zap.json"


def ler(base):
    return vigia.ler_json(arquivo(base), {})


def guardar(base, **dados):
    tudo = {**ler(base), **dados}
    vigia.gravar(arquivo(base), json.dumps(tudo, ensure_ascii=False, indent=1))
    return tudo


def ligado(base):
    """So com o ensaio deste mesmo grupo aprovado pela pessoa."""
    c = ler(base)
    return bool(c.get("ligado") and c.get("grupo") and c.get("aprovado") == c["grupo"])


def ate(pagina, pronto, segundos, erro):
    fim = time.time() + segundos
    while time.time() < fim:
        r = pronto()
        if r:
            return r
        pagina.wait_for_timeout(300)
    raise Parou(erro)


def conectar(pagina, segundos):
    pagina.goto(SITE, wait_until="domcontentloaded")
    ate(pagina, lambda: pagina.locator("#pane-side").count(), segundos, "WhatsApp não está conectado. Na tela WhatsApp, desative e ative o envio automático")


def aberto(pagina):
    """(nome da conversa aberta, resto do cabecalho)"""
    topo = pagina.locator("#main header")
    if not topo.count():
        return "", ""
    textos = [t for t in topo.first.locator("span[title], span[dir=auto]").evaluate_all(f"l => l.map({TEXTO})") if t]
    return (textos[0], " ".join(dict.fromkeys(textos[1:]))) if textos else ("", "")


def abrir_grupo(pagina, grupo):
    """O WhatsApp de hoje nao mostra o numero interno do grupo: a garantia e o nome exato, ser uma conversa so e ter a lista de participantes no alto."""
    caixa = pagina.locator("#side [contenteditable=true], #side input[type=text], #side [role=textbox]").first
    caixa.click()
    pagina.keyboard.press("Control+A")
    pagina.keyboard.press("Backspace")
    pagina.keyboard.insert_text(grupo)
    linhas = pagina.locator("#side span[title]")
    titulos = lambda: linhas.evaluate_all("l => l.map(e => e.title)")
    antes, igual = None, time.time()

    def achar():  # a lista muda de ordem enquanto a busca responde: so clica depois de 1,5 s parada
        nonlocal antes, igual
        agora = titulos()
        if agora != antes:
            antes, igual = agora, time.time()
        return [t for t in agora if t.strip() == grupo] if time.time() - igual > 1.5 else []

    certo = lambda: aberto(pagina)[0] == grupo
    for vez in (1, 2, 3):  # clicar de novo so abre a conversa
        certos = ate(pagina, achar, 20, f'não achei o grupo "{grupo}" no WhatsApp. O nome precisa ser igualzinho')
        if len(certos) > 1:
            raise Parou(f'há mais de uma conversa chamada "{grupo}". Mude o nome de uma delas')
        pagina.locator(f"#side span[title={json.dumps(certos[0], ensure_ascii=False)}]").first.click()
        try:
            ate(pagina, certo, 8, f'abri a conversa, mas o nome no alto não é "{grupo}"')
            break
        except Parou:
            if vez == 3:
                raise
    ate(pagina, lambda: "," in aberto(pagina)[1], 20, "a conversa com esse nome não mostrou participantes: pode ser uma pessoa, não um grupo")
    pagina.wait_for_timeout(1500)  # as mensagens aparecem depois do cabecalho


def anexar(pagina, arquivos):
    """Escolhe os arquivos e para na tela de conferir, antes de enviar. Devolve o botao Enviar."""
    botao = pagina.locator(ANEXAR)
    ate(pagina, botao.count, 15, "não achei o botão de anexar. O WhatsApp pode ter mudado a tela, ou só administradores mandam mensagem nesse grupo")
    botao.first.click()
    menu = pagina.get_by_text(DOCUMENTO)
    ate(pagina, menu.count, 10, "não achei a opção Documento. O WhatsApp pode ter mudado a tela")
    with pagina.expect_file_chooser(timeout=10000) as escolha:
        menu.first.click()
    escolha.value.set_files([str(a) for a in arquivos])
    nome, botao = arquivos[0].stem, pagina.locator(ENVIAR)
    ate(pagina, lambda: pagina.get_by_text(nome).count(), 30, "o WhatsApp não mostrou os arquivos para enviar")
    ate(pagina, botao.count, 15, "não achei o botão de enviar. O WhatsApp pode ter mudado a tela")
    quantos = re.search(r"\d+", botao.last.get_attribute("aria-label") or "")
    if quantos and int(quantos[0]) != len(arquivos):
        raise Parou(f"o WhatsApp separou {quantos[0]} arquivo(s) em vez de {len(arquivos)}")
    return botao.last


def no_grupo(pagina, nome):
    """0 = nao esta; 1 = esta saindo; 2 = saiu (tem o tracinho de enviado)"""
    linhas = pagina.locator("#main [role=row]").filter(has_text=nome)
    marcas = linhas.locator("[data-testid=msg-meta] [aria-label]").evaluate_all("l => l.map(e => e.getAttribute('aria-label'))")
    return 2 if any(SAIU.match(m) for m in marcas) else 1 if any(m.strip() == "Pendente" for m in marcas) else 0


def enviar(pagina, base, numero, arquivos, grupo):
    nomes = [a.stem for a in arquivos]
    abrir_grupo(pagina, grupo)
    if any(no_grupo(pagina, n) == 1 for n in nomes):  # de uma tentativa anterior, ainda saindo: espera antes de decidir
        emitir.anotar(base, numero, zap="pedi")
        fim = time.time() + 120
        while time.time() < fim and any(no_grupo(pagina, n) == 1 for n in nomes):
            pagina.wait_for_timeout(500)
    faltam = [a for a in arquivos if not no_grupo(pagina, a.stem)]
    if not faltam:
        if all(no_grupo(pagina, n) == 2 for n in nomes):
            return  # ja estao la
        raise TimeoutError
    nomes = [a.stem for a in faltam]
    botao = anexar(pagina, faltam)
    if aberto(pagina)[0] != grupo:
        raise Parou("a conversa mudou antes de enviar")
    emitir.anotar(base, numero, zap="pedi")  # daqui em diante pode ter ido
    botao.click()
    fim = time.time() + 120
    while time.time() < fim:
        if all(no_grupo(pagina, n) == 2 for n in nomes):
            return
        pagina.wait_for_timeout(500)
    raise TimeoutError


def trabalhar(pagina, base, modo, numero=None):
    c = ler(base)
    grupo = c.get("grupo", "").strip()
    if not grupo:
        raise Parou("falta o nome do grupo")
    if modo == "ensaio":
        conectar(pagina, 300)  # tempo para a pessoa ler o QR code
        abrir_grupo(pagina, grupo)
        resto = aberto(pagina)[1]
        teste = base / "Programa" / "teste da Central.pdf"
        teste.write_bytes(PDF)
        try:
            anexar(pagina, [teste])
            pagina.keyboard.press("Escape")  # nao envia: o navegador fecha em seguida
        finally:
            teste.unlink(missing_ok=True)
        return {"ok": True, "grupo": grupo, "pessoas": resto}
    carga = next((x for x in vigia.ler_json(base / "Programa" / "resumo.json", []) if str(x["Carga"]) == numero), None)
    arquivos = whatsapp.pdfs(base, carga, emitir.ler(base, numero)) if carga else []
    if not arquivos:
        raise Parou("os dois PDFs não estão na pasta")
    conectar(pagina, 90)
    enviar(pagina, base, numero, arquivos, grupo)
    emitir.anotar(base, numero, zap="enviado", whatsapp=datetime.now().isoformat(timespec="seconds"))
    return {"ok": True}


def abrir(p):
    return p.chromium.launch_persistent_context(str(PERFIL), channel="msedge", headless=False, chromium_sandbox=True, no_viewport=True, args=["--start-maximized"])


def main(modo, numero=None, base=BASE):
    from playwright.sync_api import Error, sync_playwright
    r = {}
    try:
        with sync_playwright() as p:
            ctx = abrir(p)
            try:
                r = trabalhar(ctx.pages[0] if ctx.pages else ctx.new_page(), base, modo, numero)
            finally:
                try:
                    ctx.close()
                except Error:
                    pass
    except Exception as e:  # o texto do erro pode ter o que estava na conversa: so o dos erros daqui e mostrado
        r = r or {"ok": False, "erro": str(e) if isinstance(e, Parou) else "o navegador foi fechado ou o WhatsApp não respondeu"}
    if numero and not r["ok"]:
        foi = emitir.ler(base, numero).get("zap") == "pedi"
        r["incerto"] = foi
        emitir.anotar(base, numero, zap="incerto" if foi else "falhou")
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
