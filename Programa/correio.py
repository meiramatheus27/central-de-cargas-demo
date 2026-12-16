"""E-mail de CT-e cancelado pelo Outlook da empresa, num Edge so da Central (pedido do usuario em 15/12/2026).

Modelo dado pelo usuario (e-mail do CT-e 3019, 03/12/2026): da conta da empresa da carga para cliente@exemplo.invalid,
assunto "CTE <n> cancelado", importancia alta, PDF "CTE <n> <placa> cancelado.pdf" anexado, sem texto.
A pessoa entra na conta uma vez em cada perfil (a Central nunca ve a senha).

    correio.py entrar     abre o Outlook no Chrome da Central; a pessoa entra nas duas contas e fecha a janela (ate 30 minutos)
    correio.py ensaio <empresa> <assunto> <pdf>   monta o e-mail, fotografa e descarta, SEM enviar
    correio.py enviar <empresa> <assunto> <pdf>   envia e confere em Itens Enviados
    correio.py conferir      uma vez por dia: o Outlook abre conectado e as duas contas estao la (nao troca de conta)
    correio.py cancelados     CT-es de cargas canceladas depois de emitidas: se ja cancelados no GW, baixa o PDF e manda o e-mail (um por CT-e)
A ultima linha escrita e um JSON com o resultado.
"""
import json
import re
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SITE = "https://outlook.live.com/mail/0/"
LOGIN = "https://outlook.live.com/owa/?nlp=1"  # sem conta, o SITE cai na pagina de propaganda; este abre direto o login
ENTRADA = "button[aria-label='Novo'], button[aria-label='Novo e-mail'], button[aria-label='Nova mensagem'], button[aria-label='New mail']"


class Parou(Exception):
    """Nada foi enviado."""


PERFIL = Path.home() / ".vigia-cargas" / "outlook-chrome"  # um Chrome so da Central com as DUAS contas (Empresa A e Empresa B), pedido do usuario em 15/12/2026


def abrir(p, empresa=None):
    return p.chromium.launch_persistent_context(str(PERFIL), channel="chrome", headless=False, chromium_sandbox=True, no_viewport=True, args=["--start-maximized"])


def ate(pagina, pronto, segundos, erro):
    fim = time.time() + segundos
    while time.time() < fim:
        r = pronto()
        if r:
            return r
        pagina.wait_for_timeout(500)
    raise Parou(erro)


def conectado(pagina):
    from playwright.sync_api import Error
    try:
        return pagina.url.startswith("https://outlook.live.com/mail") and pagina.locator(ENTRADA).count() > 0
    except Error:
        if pagina.is_closed():
            raise
        return False  # a pagina estava trocando (login, redirecionamento)


def arquivo_estado(base):
    return base / "Programa" / "correio_estado.json"  # {"em", "conectado", "erro"}: a Saude da Central mostra


def guardar_estado(base, conectado, erro=""):
    import vigia
    from datetime import datetime
    vigia.gravar(arquivo_estado(base), json.dumps({"em": datetime.now().isoformat(timespec="seconds"), "conectado": conectado, "erro": erro}, ensure_ascii=False))


def conferir(pagina):
    """Uma vez por dia: o Outlook abre conectado e as duas contas estao no Gestor de contas. Nao troca de conta nem abre e-mail."""
    pagina.goto(SITE, wait_until="domcontentloaded")
    ate(pagina, lambda: conectado(pagina), 90, "o Outlook não abriu conectado: entre de novo nas contas")
    ate(pagina, lambda: conta_aberta(pagina), 60, "o Outlook não mostrou a conta aberta")
    atual = conta_aberta(pagina)
    botao = next(x for x in CONTAS.values() if x[0] == atual)
    pagina.locator(f"button[aria-label='{botao[0]}'], button[aria-label='{botao[1] or botao[0]}']").first.click()
    for email, _ in CONTAS.values():
        if email != atual:
            alvo = pagina.locator(f"a[id^='mectrl_rememberedAccount_'][id$='_switch'][aria-label*='{email}']")
            ate(pagina, lambda: alvo.count(), 20, f"a conta {email} não está entrada no Chrome da Central")
    pagina.keyboard.press("Escape")
    return {"ok": True}


def entrar(pagina, segundos=1800):
    """A pessoa entra numa conta e adiciona a outra pelo proprio Outlook. Termina quando ela fecha a janela."""
    from playwright.sync_api import Error
    pagina.goto(LOGIN, wait_until="domcontentloaded")
    ctx, visto, fim = pagina.context, False, time.time() + segundos
    try:
        while time.time() < fim and any(not x.is_closed() for x in ctx.pages):
            visto = visto or any(conectado(x) for x in ctx.pages if not x.is_closed())
            time.sleep(1)
    except Error:
        pass  # fechou a janela
    return {"ok": visto} if visto else {"ok": False, "erro": "a conta não foi conectada"}


# e-mail e nome de cada conta no Chrome da Central (15/12/2026). A da Empresa B esta em portugues de Portugal: os botoes mudam de nome
CONTAS = {"Empresa B": ("empresa-b@exemplo.invalid", "EMPRESA B"), "Empresa A": ("empresa-a@exemplo.invalid", "")}
PARA = "cliente@exemplo.invalid"
NOVO = "button[aria-label='Novo'], button[aria-label='Novo e-mail'], button[aria-label='Nova mensagem']"
ALTA = "button[aria-label='Alta prioridade'], button[aria-label='Importância alta']"
ANEXAR = "button[aria-label='Anexar arquivo'], button[aria-label='Anexar ficheiro']"
DESCARTAR = "button[aria-label='Descartar'], button[aria-label='Rejeitar'], button[aria-label='Eliminar rascunho']"
CAMPO_PARA = "div[aria-label='Para'][contenteditable=true]"


def conta_aberta(pagina):
    """O e-mail da conta aberta, pelo titulo da aba ('Correio – NOME – Outlook') ou pelo botao da conta. '' se ainda nao carregou."""
    from playwright.sync_api import Error
    try:
        titulo, nomes = pagina.title(), pagina.locator("button[aria-label]").evaluate_all("l => l.map(e => e.getAttribute('aria-label'))")
    except Error:
        return ""
    for email, nome in CONTAS.values():
        if email in nomes or nome and (nome in nomes or f" {nome} " in titulo):
            return email
    return ""


def trocar_conta(pagina, email):
    """Muda para a conta pelo proprio Outlook (Gestor de contas > Mudar para conta)."""
    ate(pagina, lambda: conta_aberta(pagina), 60, "o Outlook não mostrou a conta aberta")  # o botao da conta aparece depois do resto
    atual = conta_aberta(pagina)
    if atual == email:
        return
    botao = next(x for x in CONTAS.values() if x[0] == atual)
    pagina.locator(f"button[aria-label='{botao[0]}'], button[aria-label='{botao[1] or botao[0]}']").first.click()
    alvo = pagina.locator(f"a[id^='mectrl_rememberedAccount_'][id$='_switch'][aria-label*='{email}']")
    ate(pagina, lambda: alvo.count(), 20, f"a conta {email} não está entrada no Chrome da Central")
    alvo.first.click()
    ate(pagina, lambda: conectado(pagina) and conta_aberta(pagina) == email, 90, f"não foi possível abrir a conta {email}")


def montar(pagina, empresa, assunto, anexo):
    """Abre um novo e-mail ja com tudo: para, assunto, alta prioridade e o PDF. Nao envia."""
    email = CONTAS[empresa][0]
    pagina.goto(SITE, wait_until="domcontentloaded")
    ate(pagina, lambda: conectado(pagina), 90, "o Outlook não abriu conectado: entre de novo nas contas")
    trocar_conta(pagina, email)
    pagina.locator(NOVO).first.click()
    para = pagina.locator(CAMPO_PARA)
    ate(pagina, lambda: para.count(), 30, "a tela de novo e-mail não abriu")
    para.first.click()
    pagina.keyboard.type(PARA)
    pagina.keyboard.press(";")
    pagina.locator("input[aria-label='Assunto']").first.fill(assunto)
    alta = pagina.locator(ALTA).first
    if alta.get_attribute("aria-pressed") != "true":
        alta.click()
    with pagina.expect_file_chooser(timeout=20000) as escolha:
        pagina.locator(ANEXAR).first.click()
        pagina.wait_for_timeout(1000)
        menu = pagina.locator("[role=menuitem]:has-text('computador')")
        if menu.count():
            menu.first.click()
    escolha.value.set_files(str(anexo))
    nome = Path(anexo).name
    ate(pagina, lambda: pagina.get_by_text(nome, exact=False).count(), 60, "o PDF não foi anexado")
    pagina.wait_for_timeout(4000)  # termina de subir o arquivo
    # o endereco digitado vira UMA etiqueta valida (aparece com o nome do contato: "Nome do Contato")
    etiquetas = pagina.locator(f"{CAMPO_PARA} span._EType_RECIPIENT_ENTITY")
    ate(pagina, lambda: etiquetas.count() == 1 and etiquetas.first.locator("[class*=validPill]").count() == 1, 15, "o destinatário não foi aceito")
    if pagina.locator(ALTA).first.get_attribute("aria-pressed") != "true":
        raise Parou("a importância alta não ficou marcada")
    return email


def descartar(pagina):
    """Joga fora o e-mail montado (botao Descartar/Rejeitar e OK) e espera a tela fechar: senao fica em Rascunhos."""
    d = pagina.locator(DESCARTAR)
    if not d.count():
        raise Parou("não achei o botão de descartar: o rascunho ficou em Rascunhos")
    d.first.click()
    b = pagina.locator("[role=dialog] button:has-text('OK'), [role=dialog] button:has-text('Descartar'), [role=dialog] button:has-text('Rejeitar')")
    ate(pagina, lambda: b.count(), 10, "o rascunho não foi descartado")
    b.first.click()
    ate(pagina, lambda: not pagina.locator(CAMPO_PARA).count(), 20, "o rascunho não foi descartado")
    pagina.wait_for_timeout(3000)


def enviar(pagina, empresa, assunto, anexo, de_verdade):
    email = montar(pagina, empresa, assunto, anexo)
    if not de_verdade:
        pagina.wait_for_timeout(1500)
        foto = Path(anexo).with_name("ensaio_email.png")
        pagina.locator("[role=main]").first.screenshot(path=str(foto))  # so a janela do e-mail
        descartar(pagina)
        return {"ok": True, "de": email, "foto": str(foto)}
    pagina.locator("button[aria-label='Enviar']").first.click()
    ate(pagina, lambda: not pagina.locator(CAMPO_PARA).count(), 60, "o e-mail não saiu da tela de envio")
    pagina.goto("https://outlook.live.com/mail/0/sentitems", wait_until="domcontentloaded")
    ate(pagina, lambda: pagina.get_by_text(assunto, exact=True).count(), 90, "o e-mail não apareceu em Itens Enviados")
    return {"ok": True, "de": email, "enviado": True}


# ------------------------------------------------ CT-e de carga cancelada depois de emitida (pedido do usuario em 15/12/2026)
DIAS = 7  # prazo geral para cancelar CT-e: depois disso, nao procura mais


def arquivo_enviados(base):
    return base / "Programa" / "emails.json"  # {"<empresa>:<cte>": quando}: um e-mail por CT-e, para sempre


def pendentes(base, agora=None):
    """CT-es das cargas canceladas no Fast Delivery depois de emitidas, ainda sem e-mail: [(empresa, cte, placa)]."""
    import vigia
    from datetime import datetime, timedelta
    agora = agora or datetime.now()
    feitos = vigia.ler_json(arquivo_enviados(base), {})
    vistos, r = set(), []
    for n, x in vigia.ler_json(base / "Programa" / "canceladas_emitidas.json", {}).items():
        if not isinstance(x, dict) or not x.get("cte") or x.get("empresa") not in CONTAS:
            continue
        try:
            recente = agora - datetime.fromisoformat(x.get("cte_em") or x.get("em") or "") < timedelta(days=DIAS)
        except ValueError:
            recente = False
        chave = f"{x['empresa']}:{int(x['cte'])}"
        if recente and chave not in feitos and chave not in vistos:
            vistos.add(chave)
            r.append((x["empresa"], str(int(x["cte"])), x.get("placa", "")))
    return r


def anotar_enviado(base, empresa, cte):
    import vigia
    from datetime import datetime
    arq = arquivo_enviados(base)
    vigia.gravar(arq, json.dumps({**vigia.ler_json(arq, {}), f"{empresa}:{cte}": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1))


def pdfs_cancelados(p, base, lista):
    """Abre o GW de cada empresa e baixa o DACTE dos que ja estao CANCELADOS (lista 'L'). Devolve [(empresa, cte, placa, pdf)]."""
    from datetime import date, timedelta
    import conversa
    conversa.AUTO = True  # sem ninguem para entrar no GW: para em vez de esperar
    import emitir
    import gw
    prontos = []
    for empresa in sorted({e for e, _, _ in lista}):
        ctx, pagina = gw.abrir_navegador(p, empresa, gw.Avisos())
        try:
            gw.entrar(pagina)
            emitir.conta_certa(ctx, empresa)
            cancelados = {str(int(c["numero"])): c for c in emitir.lista_ctes(ctx, "L", date.today() - timedelta(days=DIAS + 3)) if c["numero"]}
            for e, cte, placa in lista:
                if e == empresa and cte in cancelados:
                    destino = base / empresa / placa / f"CTE {cte} {placa} cancelado.pdf"
                    emitir.baixar_pdf(ctx, f"/listar_cte.jsp?acao=exportar&modelo={emitir.MODELO_DACTE}&idCte={cancelados[cte]['id']}&ordenacao=numero&tipoOrdenacao=", destino)
                    prontos.append((e, cte, placa, destino))
        finally:
            ctx.close()
    return prontos


def cancelados(p, base):
    lista = pendentes(base)
    if not lista:
        return {"ok": True, "enviados": []}
    prontos = pdfs_cancelados(p, base, lista)  # os que ainda nao foram cancelados no GW ficam para a proxima volta
    if not prontos:
        return {"ok": True, "enviados": []}
    ctx = abrir(p)
    enviados = []
    try:
        pagina = ctx.pages[0] if ctx.pages else ctx.new_page()
        for empresa, cte, placa, pdf in prontos:
            enviar(pagina, empresa, f"CTE {cte} cancelado", pdf, True)
            anotar_enviado(base, empresa, cte)
            enviados.append(cte)
    except Exception as e:
        erro = str(e) if isinstance(e, Parou) else "o Outlook não respondeu"
        guardar_estado(base, False, erro)
        return {"ok": False, "enviados": enviados, "erro": erro}
    finally:
        ctx.close()
    guardar_estado(base, True)
    return {"ok": True, "enviados": enviados}


def main(modo, empresa=None, assunto=None, anexo=None):
    from playwright.sync_api import Error, sync_playwright
    r = {}
    if modo == "cancelados":  # o GW e o Outlook abrem e fecham dentro
        try:
            with sync_playwright() as p:
                r = cancelados(p, BASE)
        except Exception as e:
            r = {"ok": False, "erro": str(e) if isinstance(e, Parou) else "o GW ou o Outlook não respondeu"}
        print(json.dumps(r, ensure_ascii=False), flush=True)
        return 0 if r.get("ok") else 1
    try:
        with sync_playwright() as p:
            ctx = abrir(p, empresa)
            try:
                pagina = ctx.pages[0] if ctx.pages else ctx.new_page()
                if modo == "entrar":
                    r = entrar(pagina)
                elif modo in ("ensaio", "enviar"):
                    r = enviar(pagina, empresa, assunto, anexo, modo == "enviar")
                elif modo == "conferir":
                    r = conferir(pagina)
                elif modo == "olhar":  # so para mapear a tela: endereco e nomes dos botoes, sem conteudo dos e-mails
                    pagina.goto(SITE, wait_until="domcontentloaded")
                    pagina.wait_for_timeout(20000)
                    nomes = pagina.locator("button[aria-label], [role=button][aria-label]").evaluate_all("l => l.map(e => e.getAttribute('aria-label')).slice(0, 40)")
                    r = {"ok": conectado(pagina), "url": pagina.url.split("?")[0], "botoes": nomes}
            finally:
                try:
                    ctx.close()
                except Error:
                    pass
    except Exception as e:
        r = r or {"ok": False, "erro": str(e) if isinstance(e, Parou) else "o navegador foi fechado ou o Outlook não respondeu"}
    if modo in ("entrar", "conferir", "enviar"):
        guardar_estado(BASE, bool(r.get("ok")), r.get("erro", ""))
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
