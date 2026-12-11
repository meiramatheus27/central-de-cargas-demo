"""Abre o Edge dos programas e entra nos sites com a conta que a PESSOA cadastrou no cofre (cofre.py, botao Contas da Central)."""
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import cofre

CAMPO = "input[type=password]"
BOTAO = re.compile(r"^\s*(Entrar|Login)\s*$", re.I)
DICA = "Para eu entrar sozinho, cadastre a conta no botão Contas da Central."
contas = {}  # navegador aberto -> (site, conta do cofre)
cheias = set()  # abas que ja puseram a janela em tela cheia
falhou = {}  # pagina -> (versao da senha, hora): senha recusada nao pode ser repetida ate bloquear a conta


def abrir(p, perfil, site, empresa, **opcoes):
    ctx = p.chromium.launch_persistent_context(str(Path.home() / ".vigia-cargas" / perfil), channel="msedge", headless=False, chromium_sandbox=True, **opcoes)
    contas[ctx] = (site, cofre.nome(site, empresa))
    return ctx


def tela_cheia(pagina):
    """Aumenta a janela uma vez por aba (cada aba nova faz ela encolher). A pagina por dentro continua do tamanho combinado:
    o vigia so le as linhas da lista que estao desenhadas, e numa pagina mais baixa perderia cargas."""
    if pagina in cheias:
        return
    cheias.add(pagina)
    try:
        cdp = pagina.context.new_cdp_session(pagina)
        janela = cdp.send("Browser.getWindowForTarget")["windowId"]
        cdp.send("Browser.setWindowBounds", {"windowId": janela, "bounds": {"windowState": "maximized"}})
        cdp.detach()
    except Exception:
        pass  # e so aparencia: nunca pode parar o vigia


def entrar_sozinho(pagina):
    """True se entrou com a conta do cofre. False = a pessoa precisa entrar. So digita no endereco certo do site."""
    from playwright.sync_api import Error
    site, conta = contas.get(getattr(pagina, "context", None), (None, None))
    guardada = cofre.ler(conta) if conta else None
    if not guardada:
        return False
    usuario, senha, versao = guardada
    antes = falhou.get(pagina)
    if antes and antes[0] == versao and time.time() - antes[1] < 3600:
        return False
    campo, enviou = pagina.locator(CAMPO), False
    try:
        endereco = urlsplit(pagina.url)
        if endereco.scheme != "https" or endereco.hostname != cofre.SITES[site] or campo.count() != 1:
            return False
        pagina.locator("input[type=email]").fill(usuario, timeout=8000)
        campo.fill(senha, timeout=8000)
        falhou[pagina], enviou = (versao, time.time()), True  # daqui em diante a senha pode ter ido
        pagina.get_by_role("button", name=BOTAO).click(timeout=8000)
    except Error:  # o texto deste erro pode trazer o que foi digitado: nunca repassar
        if pagina.is_closed():
            raise Error("o navegador foi fechado durante o login") from None
    # entrou = 3 s seguidos fora da tela de login. Se nem enviou, a tela pode ter sumido porque o site lembrou da sessao
    fim, fora = time.time() + (40 if enviou else 6), None
    while time.time() < fim:
        try:
            pagina.wait_for_timeout(250)
            fora = None if campo.count() else (fora or time.time())
        except Error:
            if pagina.is_closed():
                raise Error("o navegador foi fechado durante o login") from None
            fora = None  # a pagina trocou no meio da leitura
        if fora and time.time() - fora >= 3:
            falhou.pop(pagina, None)
            return True
    return False
