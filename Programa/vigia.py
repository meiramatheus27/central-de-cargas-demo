"""Vigia de cargas: olha o Fast Delivery de tempos em tempos e cadastra as cargas novas.

So LE o Fast Delivery. Os unicos itens de menu que ele clica sao "Dados do Romaneio" e "Lista de atendimentos".
Entra com a conta do cofre (cofre.py); sem ela, o login e feito por voce na janela do navegador.
"""
import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import navegador

PROGRAMA = Path(__file__).resolve().parent
INICIO = "https://app.fastdeliverytech.com/home"
CONFIG_PADRAO = {"intervalo_minutos": 10, "contas": ["Empresa A"]}
TRAVA = "Local\\VigiaDeCargas"
VERIFICAR, PARAR = "verificar.agora", "parar.agora"  # pedidos da Central de Cargas, em Programa
PID = "vigia.pid"  # numero do processo do vigia: a Central encerra o vigia preso (16/12/2026)


class PrecisaLogin(Exception):
    pass


entrou_em = {}  # dia em que cada janela entrou na Torre de Controle; na virada do dia, entra de novo


# ---------------------------------------------------------------- utilidades
def agora():
    return datetime.now().strftime("%d/%m %H:%M:%S")


def registrar(base, texto):
    linha = f"[{agora()}] {texto}"
    print(linha, flush=True)
    with open(base / "Programa" / "vigia.log", "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def avisar(titulo, texto, som=None):
    """Balao de aviso do Windows, com um som (arquivo de C:\\Windows\\Media) se pedido. Se falhar, o registro na tela ja basta."""
    if som:
        try:
            import winsound
            winsound.PlaySound(str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Media" / som), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (ImportError, RuntimeError):
            pass
    script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$n=New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
        "$n.ShowBalloonTip(15000,$env:VIGIA_TITULO,$env:VIGIA_TEXTO,'Info');"
        "Start-Sleep 16;$n.Dispose()"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            env={**os.environ, "VIGIA_TITULO": titulo, "VIGIA_TEXTO": texto[:240]},
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        pass


def travar(nome):
    """True se este e o unico programa aberto com esse nome. A trava some sozinha quando ele fecha."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    return bool(k.CreateMutexW(None, False, nome)) and ctypes.get_last_error() != 183


def ligado(nome):
    """True se outro programa esta com a trava."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenMutexW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    h = k.OpenMutexW(0x00100000, False, nome)
    if h:
        k.CloseHandle(h)
    return bool(h)


def pedido(base, nome):
    """A Central pede pelo arquivo; ler o pedido o apaga."""
    arq = base / "Programa" / nome
    if not arq.exists():
        return False
    arq.unlink(missing_ok=True)
    return True


def ler_json(caminho, padrao):
    try:
        return json.loads(caminho.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def programa_do_processo(pid):
    """Caminho do executavel do processo, ou '' se ele nao existir mais."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    k.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
    h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
        return buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(h)


def gravar(caminho, texto, codificacao="utf-8"):
    """Grava em arquivo temporario e troca, para nunca deixar arquivo pela metade."""
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    tmp.write_text(texto, encoding=codificacao)
    tmp.replace(caminho)


def pasta_cargas(base):
    """Cadastro das cargas. Ficava na pasta principal ate a Central arrumar a pasta."""
    nova, velha = base / "Programa" / "Cargas", base / "Cargas"
    return velha if velha.exists() and not nova.exists() else nova


def cadastro(base, nome):
    """motoristas.csv, placas.csv e Resumo.html: em Programa, ou na pasta principal se ainda estiverem la."""
    return base / nome if (base / nome).exists() else base / "Programa" / nome


def liberada_as(base, numero):
    """Hora a partir da qual pode emitir: criacao no Fast Delivery + espera (o cliente costuma cancelar e refazer a carga)."""
    arq = pasta_cargas(base) / f"{numero}.txt"
    m = re.search(r"(?m)^criada=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", arq.read_text(encoding="utf-8-sig"))
    criada = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") if m else datetime.fromtimestamp(arq.stat().st_mtime)
    minutos = ler_json(base / "Programa" / "vigia.json", {}).get("espera_emissao_minutos", 10)  # 10 desde 13/12/2026, pedido do usuario (antes 20)
    return criada + timedelta(minutes=float(minutos))


# ------------------------------------------------------- leitura dos dados
def antiga(base, numero):
    """Carga de antes de ontem que so agora foi vista (a Central estava desligada): pode ja ter sido emitida a mao, entao quem decide e a pessoa."""
    arq = pasta_cargas(base) / f"{numero}.txt"
    return arq.exists() and re.search(r"(?m)^antiga=sim", arq.read_text(encoding="utf-8-sig")) is not None


def emitida(base, numero):
    """Ha documento desta carga no GW? Marcada como emitida, ou o programa ja mandou salvar o CT-e."""
    e = ler_json(base / "Programa" / "emissao" / f"{numero}.json", {})
    arq = base / "Programa" / "emitidas.txt"
    return bool(e.get("cte") or e.get("pedido") or e.get("etapa") not in (None, "cte")) or arq.exists() and numero in arq.read_text(encoding="utf-8-sig").split()


def digito_ok(chave):
    soma = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(chave[:43])))
    resto = soma % 11
    return int(chave[43]) == (0 if resto < 2 else 11 - resto)


class SemChaves(ValueError):
    """O Fast Delivery mostrou a carga, mas sem as chaves das notas (aparece "null"): a pessoa tem que pedir os XMLs."""


def interpretar_romaneio(numero, texto):
    """Texto da janela 'Dados do Romaneio' -> dados conferidos. Erro se algo nao bater."""
    if not re.search(rf"Dados do Romaneio\s*-\s*{re.escape(numero)}\b", texto):
        raise ValueError("a janela aberta não é desta carga")
    valor = re.search(r"Valor Total\s*R\$\s*([\d.]+,\d{2})", texto)
    partes = re.search(r"Notas Fiscais\s*(.*?)\s*Chaves NFs\s*(.*)", texto, re.S)
    if not valor or not partes:
        raise ValueError("a janela ainda não mostrou todos os dados")
    notas = [int(n) for n in re.findall(r"\d+", partes.group(1))]
    chaves = list(dict.fromkeys(re.findall(r"(?<!\d)\d{44}(?!\d)", partes.group(2))))
    if not chaves:
        raise SemChaves("nenhuma chave na carga")
    faltam = sorted(set(notas) - {int(c[25:34]) for c in chaves})
    if faltam and not do_outro_cnpj(faltam, chaves):
        raise SemChaves(f"{len(chaves)} chaves para {len(set(notas))} notas")
    if sorted(set(notas) - set(faltam)) != sorted({int(c[25:34]) for c in chaves}):
        raise ValueError(f"{len(set(notas))} notas e {len(chaves)} chaves não batem")
    ruins = [c for c in chaves if not digito_ok(c)]
    if ruins:
        raise ValueError(f"chave com dígito inválido: {ruins[0]}")
    return {"valor": valor.group(1).replace(".", "").replace(",", "."), "chaves": chaves, "sem_chave": faltam}


PERTO = 5000  # notas do mesmo emitente e serie saem em sequencia: numeros proximos


def do_outro_cnpj(faltam, chaves):
    """As notas sem chave sao do CNPJ que fica de fora do CT-e (o que tem menos notas)? Pedido do usuario em 15/12/2026: a 0000 tinha
    3 notas sem chave (1877178 a 1877180) perto da 1876592, do outro CNPJ, e parava a carga. So quando nao ha duvida: cada uma perto de
    nota de outro CNPJ e longe das do principal, e o principal continua com mais notas mesmo contando todas elas."""
    grupos = {}
    for c in chaves:
        grupos.setdefault(c[6:20], []).append(int(c[25:34]))
    if len(grupos) < 2:
        return False
    principal = max(grupos, key=lambda c: len(grupos[c]))
    outros = [x for c, xs in grupos.items() if c != principal for x in xs]
    if len(grupos[principal]) <= len(outros) + len(faltam):
        return False
    perto = lambda m, xs: any(abs(m - x) <= PERTO for x in xs)
    return all(perto(m, outros) and not perto(m, grupos[principal]) for m in faltam)


def interpretar_atendimentos(numero, texto, chaves, sem_chave=()):
    """Texto da 'Lista de Atendimentos' com tudo aberto -> valor, peso e loja de cada nota. Erro se algo nao bater.
    sem_chave: notas do outro CNPJ sem chave no Fast Delivery; vao em "sem_chave", fora das notas, mas contam nos totais e na rota."""
    if not re.search(rf"Lista de Atendimentos\s*-\s*Romaneio:\s*{re.escape(numero)}\b", texto):
        raise ValueError("a lista aberta não é desta carga")
    topo, *blocos = re.split(r"\n(?=\d+\nEntrega\n)", texto)
    qtd = re.search(r"(\d+) Atendimentos? Cadastrados?", topo)
    peso_total = re.search(r"Peso Total:\s*(\d+(?:\.\d+)?)\s*Kg", topo, re.I)
    valor_total = re.search(r"Valor:\s*R\$\s*([\d.]+,\d{2})", topo)
    if not qtd or not peso_total or not valor_total or len(blocos) != int(qtd.group(1)):
        raise ValueError("a lista de atendimentos ainda não mostrou todas as notas")
    reais = lambda t: Decimal(t.replace(".", "").replace(",", "."))
    por_numero = {int(c[25:34]): c for c in chaves}
    notas, cidades, fora, rota = [], set(), [], []
    for b in blocos:
        campos = [re.search(p, b) for p in (r"^\d+\nEntrega\n(\d+)\n", r"CLIENTE:\s*\n(\d+)\s*-\s*(.+)", r"\nPeso\n(\d+(?:\.\d+)?) KG\n",
                                            r"\nValor:\nR\$\s*([\d.]+,\d{2})\n", r"Cidade filial origem\n[A-Z]{2} - (.+)")]
        if not all(campos):
            raise ValueError("uma nota da lista está sem peso, valor, loja ou origem")
        num, cliente, peso, valor, cidade = campos
        cidades.add(cidade.group(1).strip().upper())
        rota += [int(cliente.group(1))] if int(cliente.group(1)) not in rota else []
        if int(num.group(1)) in sem_chave:
            fora.append({"numero": str(int(num.group(1))), "valor": str(reais(valor.group(1))), "peso": peso.group(1),
                         "loja": int(cliente.group(1)), "nome_loja": cliente.group(2).strip().upper()})
            continue
        chave = por_numero.get(int(num.group(1)))
        if not chave:
            raise ValueError(f"a nota {num.group(1)} da lista não está em Dados do Romaneio")
        notas.append({"numero": str(int(num.group(1))), "chave": chave, "valor": str(reais(valor.group(1))), "peso": peso.group(1),
                      "loja": int(cliente.group(1)), "nome_loja": cliente.group(2).strip().upper()})
    if len(por_numero) != len(chaves) or sorted(n["chave"] for n in notas) != sorted(chaves):
        raise ValueError("as notas da lista não são as mesmas de Dados do Romaneio")
    if sorted(int(n["numero"]) for n in fora) != sorted(sem_chave):
        raise ValueError("as notas sem chave não estão na lista de atendimentos")
    if sum(Decimal(n["valor"]) for n in notas + fora) != reais(valor_total.group(1)):
        raise ValueError("a soma dos valores não bate com o total da lista")
    if abs(sum(Decimal(n["peso"]) for n in notas + fora) - Decimal(peso_total.group(1))) > Decimal("0.05"):
        raise ValueError("a soma dos pesos não bate com o total da lista")
    if len(cidades) != 1:
        raise ValueError("a carga tem mais de uma cidade de origem")
    return {"origem": cidades.pop(), "notas": notas, **({"sem_chave": fora, "rota": rota} if fora else {})}


def texto_da_carga(linha, dados):
    d, m, a = linha["data"].split("/")
    return "\n".join(
        [f"placa={linha['placa']}", f"motorista={linha['motorista']}", f"data={a}-{m}-{d}", f"valor={dados['valor']}"]
        + ([f"criada={linha['criada']}"] if linha.get("criada") else [])
        + (["antiga=sim"] if linha.get("antiga") else [])
        + ([f"sem_chave={','.join(map(str, dados['sem_chave']))}"] if dados.get("sem_chave") else [])
        + dados["chaves"]
    ) + "\n"


# --------------------------------------------------------- Fast Delivery
LER_LINHAS = """() => {
  const txt = (linha, campo) => {
    const c = linha && linha.querySelector(`[col-id="${campo}"]`);
    return c ? c.innerText.trim() : '';
  };
  return [...document.querySelectorAll('.ag-center-cols-container [role=row]')].map(r => {
    const i = r.getAttribute('row-index');
    const esq = document.querySelector(`.ag-pinned-left-cols-container [role=row][row-index="${i}"]`);
    const dir = document.querySelector(`.ag-pinned-right-cols-container [role=row][row-index="${i}"]`);
    return {indice: i, numero: txt(r, 'romaneio.numero'), data: txt(r, 'romaneio.data'),
            motorista: txt(r, 'romaneio.motorista.nome'), placa: txt(esq, 'romaneio.veiculo.placa'),
            cancelada: r.classList.contains('fd-row-cancel') || (!!dir && !dir.querySelector('button[aria-label="Ações do romaneio"]'))};
  });
}"""


def limpar_linha(l):
    placa = re.search(r"\b[A-Z]{3}\d[A-Z0-9]\d{2}\b", l["placa"].upper())
    # o nome vem depois das iniciais do motorista ("ES\nERALDO ...")
    nome = re.sub(r"^\S{1,2}\s+", "", " ".join(l["motorista"].split()))
    if not re.fullmatch(r"\d+", l["numero"]) or not placa or not re.fullmatch(r"\d\d/\d\d/\d{4}", l["data"]):
        return None
    return {**l, "placa": placa.group(0), "motorista": nome.upper()}


def tela_de_login(pagina):
    return pagina.locator("input[type=password]").count() > 0 or "/login" in pagina.url


def esperar(pagina, pronto, segundos, oque):
    """Espera pronto() dar resultado. Se a tela de login ficar 10 s na tela, pede login."""
    fim, senha_desde = time.time() + segundos, None
    while time.time() < fim:
        # a tela de login pode piscar enquanto o site recupera a sessao
        if tela_de_login(pagina):
            senha_desde = senha_desde or time.time()
            if time.time() - senha_desde > 3:
                if not navegador.entrar_sozinho(pagina):
                    raise PrecisaLogin()
                senha_desde, fim = None, max(fim, time.time() + segundos)
        else:
            senha_desde = None
            r = pronto()
            if r is not None:
                return r
        pagina.wait_for_timeout(400)
    raise RuntimeError(f"{oque} não carregou")


def preparar(paginas):
    """Ao ligar: abre e entra em todas as contas, uma carregando enquanto a outra entra. Se algo falhar aqui, a rodada cuida."""
    for pagina in paginas.values():
        try:
            pagina.goto(INICIO, wait_until="commit", timeout=60000)
        except Exception:
            pass
    for pagina in paginas.values():
        try:
            fim, senha_desde = time.time() + 6, None
            while time.time() < fim:
                senha_desde = (senha_desde or time.time()) if tela_de_login(pagina) else None
                if senha_desde and time.time() - senha_desde > 2:
                    navegador.entrar_sozinho(pagina)
                    break
                pagina.wait_for_timeout(300)
        except Exception:
            pass


def total_da_lista(pagina):
    """Total de cargas mostrado na tela, ou None se a lista ainda nao esta pronta."""
    corpo = pagina.locator("body").inner_text()
    total = re.search(r"Mostrando .*? de (\d+) romaneios", corpo)
    if "Filtrando" in corpo:
        return None
    if "Nenhum romaneio encontrado" in corpo:
        return 0
    if not total:
        return None
    if int(total.group(1)) and not pagina.locator(".ag-center-cols-container [role=row]").count():
        return None
    return int(total.group(1))


def menu_livre(pagina):
    """O aviso 'Carregando' cobre o menu por cerca de 1 minuto na entrada."""
    if pagina.get_by_role("status").filter(has_text="Carregando", visible=True).count():
        return None
    return True if pagina.get_by_role("button", name="Monitoramento", exact=True).count() else None


def aba_da_torre(principal):
    """O site costuma abrir a Torre de Controle em outra aba da mesma janela."""
    abas = [a for a in principal.context.pages if not a.is_closed() and a.url.endswith("/controlTower")]
    return abas[-1] if abas else None


MESES = "Janeiro Fevereiro Março Abril Maio Junho Julho Agosto Setembro Outubro Novembro Dezembro".split()


TRAVADA = 120  # segundos com o 'Carregando' na frente do menu antes de recarregar (o normal e cerca de 1 minuto)
VOLTAR, INSISTIR = 25, 7  # dias: ate onde procurar depois de ficar desligado (25 cabem nos dois meses do calendario); por quanto tempo insistir numa carga que nao abre
sem_filtro = set()  # janelas em que o filtro de datas falhou na ultima leitura


def arquivo_visto(base):
    return base / "Programa" / "visto.json"


def procurar_desde(base, conta, hoje):
    """Dia da ultima leitura completa desta conta; no minimo, ontem."""
    try:
        visto = date.fromisoformat(ler_json(arquivo_visto(base), {})[conta])
    except (KeyError, ValueError):
        visto = hoje
    return max(min(visto, hoje - timedelta(days=1)), hoje - timedelta(days=VOLTAR))


def filtrar_datas(aba, hoje, desde):
    """Sem filtro a Torre so mostra as cargas de hoje, e na virada do dia as de ontem sumiam (pedido do usuario em 11/12/2026).
    O filtro continua valendo depois do Atualizar. Devolve True se mexeu nele."""
    datas = aba.get_by_role("button").filter(has_text="→").first
    certo = lambda: re.findall(r"\d\d/\d\d/\d{4}", datas.inner_text(timeout=8000)) == [f"{d:%d/%m/%Y}" for d in (desde, hoje)]
    if certo():
        return False
    anterior = aba.get_by_role("button", name="Mês anterior", exact=True)
    if not anterior.count():
        datas.click(timeout=10000)
    try:
        for d in (desde, hoje):
            # o mes: titulo "Dezembro 2026" e, duas caixas acima dele, os dias. Os dias dos meses vizinhos vem desligados
            mes = aba.locator(f"xpath=//span[normalize-space()='{MESES[d.month - 1]} {d.year}']/../..")
            anterior.wait_for(timeout=10000)
            for _ in range(12):
                if mes.count():
                    break
                anterior.click(timeout=5000)
                aba.wait_for_timeout(300)
            mes.locator("button:enabled").filter(has_text=re.compile(rf"^\s*{d.day}\s*$")).click(timeout=5000)
            aba.wait_for_timeout(300)
        if not certo():
            raise RuntimeError("as datas não ficaram certas")
        aba.get_by_role("button", name="Aplicar Intervalo").click(timeout=5000)
        aba.wait_for_timeout(3000)
        return True
    finally:
        if anterior.count():  # Esc nao fecha o calendario; clicar de novo nas datas fecha
            datas.click(timeout=5000)


def abrir_lista(principal, base=None, desde=None):
    """Devolve (aba onde esta a lista, total de cargas)."""
    hoje = datetime.now().date()
    desde = desde or hoje - timedelta(days=1)
    sem_filtro.discard(principal)
    aba = aba_da_torre(principal)
    if aba and entrou_em.get(principal) == hoje and total_da_lista(aba) is not None:
        entrou_em.pop(principal)  # se falhar, a proxima rodada entra de novo pelo menu
        aba.get_by_role("button", name="Atualizar", exact=True).first.click(timeout=15000)
        aba.wait_for_timeout(4000)
        try:
            total = esperar(aba, lambda: total_da_lista(aba), 120, "a lista de romaneios")
        except PrecisaLogin:
            # leva o pedido de login para a aba principal, que e a que o vigia acompanha
            if aba != principal:
                aba.close()
            principal.goto(INICIO, wait_until="domcontentloaded", timeout=60000)
            raise
    else:
        for a in principal.context.pages:
            if a != principal and a.url.endswith("/controlTower"):
                a.close()
        # o endereco direto da Torre de Controle da erro: entra pela tela inicial e pelo menu
        if not principal.url.endswith("/home"):
            principal.goto(INICIO, wait_until="domcontentloaded", timeout=60000)
        try:
            esperar(principal, lambda: menu_livre(principal), TRAVADA, "o menu do Fast Delivery")
        except RuntimeError:  # o aviso 'Carregando' pode ficar preso (as duas contas, 11/12/2026): recarrega a pagina
            principal.goto(INICIO, wait_until="domcontentloaded", timeout=60000)
            esperar(principal, lambda: menu_livre(principal), 240, "o menu do Fast Delivery")
        grupo = principal.get_by_role("button", name="Monitoramento", exact=True)
        if grupo.get_attribute("aria-expanded") != "true":
            grupo.click(timeout=15000)
        principal.get_by_role("button", name="Torre de Controle", exact=True).click(timeout=15000)

        def pronta():
            a = aba_da_torre(principal)
            if a is None:
                return None
            navegador.tela_cheia(a)
            return total_da_lista(a)

        total = esperar(principal, pronta, 180, "a lista de romaneios")
        aba = aba_da_torre(principal)
    aba.wait_for_timeout(1500)
    try:
        if filtrar_datas(aba, hoje, desde):
            total = esperar(aba, lambda: total_da_lista(aba), 120, "a lista de romaneios")
    except PrecisaLogin:
        raise
    except Exception as e:  # sem o filtro ainda ha as cargas de hoje
        sem_filtro.add(principal)
        if base:
            registrar(base, f"ATENÇÃO: não consegui filtrar desde {desde:%d/%m} no Fast Delivery ({str(e).splitlines()[0]}). As cargas dos dias anteriores podem não aparecer.")
        total = esperar(aba, lambda: total_da_lista(aba), 120, "a lista de romaneios")
    entrou_em[principal] = hoje
    return aba, total


def ler_pagina(pagina):
    achadas = {}
    for l in map(limpar_linha, pagina.evaluate(LER_LINHAS)):
        if l:
            achadas[l["numero"]] = l
    return achadas


def abrir_janela(pagina, linha, item, titulo, ler):
    """Abre um item de consulta do menu da carga e devolve ler(janela). Fecha tudo no fim."""
    botao = pagina.locator(
        f'.ag-pinned-right-cols-container [role=row][row-index="{linha["indice"]}"] button[aria-label="Ações do romaneio"]'
    )
    botao.click(timeout=10000)
    try:
        # confere no cabecalho do menu que e a carga certa antes de clicar
        menu = pagina.get_by_role("menu").filter(has_text=re.compile(rf"Carga\s+{linha['numero']}(?!\d)"))
        menu.wait_for(timeout=8000)
        menu.get_by_role("menuitem", name=item, exact=True).click(timeout=8000)
        janela = pagina.get_by_role("dialog").filter(has_text=titulo)
        janela.wait_for(timeout=15000)
        erro = None
        for _ in range(15):
            try:
                return ler(janela)
            except ValueError as e:
                erro = e
                pagina.wait_for_timeout(1000)
        raise erro
    finally:
        for _ in range(2):
            pagina.keyboard.press("Escape")
            pagina.wait_for_timeout(400)


def ler_criacao(pagina, linha):
    """Data e hora de criacao, da caixinha que aparece com o mouse em cima da emissao. Se nao der, vale a hora de agora."""
    caixa = pagina.get_by_role("tooltip").filter(has_text=re.compile("data de cria", re.I))
    try:
        pagina.mouse.move(2, 2)
        caixa.first.wait_for(state="hidden", timeout=5000)  # a caixinha de outra linha
        pagina.locator(f'.ag-center-cols-container [role=row][row-index="{linha["indice"]}"] [col-id="romaneio.data"]').get_by_text(linha["data"]).hover(timeout=8000)
        caixa.first.wait_for(timeout=8000)
        m = re.search(r"(\d\d/\d\d/\d{4} \d\d:\d\d:\d\d)", caixa.first.inner_text())
        return str(datetime.strptime(m.group(1), "%d/%m/%Y %H:%M:%S"))
    except Exception:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    finally:
        pagina.mouse.move(2, 2)


def abrir_dados(pagina, linha):
    n = linha["numero"]

    def ler(janela):
        texto = janela.inner_text()
        try:
            return interpretar_romaneio(n, texto)
        except SemChaves:  # guarda o que o site mostrou, para conferir depois (15/12/2026: a 0000 tinha 13 chaves para 16 notas)
            try:
                (PROGRAMA / "sem_chaves.txt").write_text(f"Carga {n}\n\n{texto}", encoding="utf-8")
            except OSError:
                pass
            raise

    return abrir_janela(pagina, linha, "Dados do Romaneio", f"Dados do Romaneio - {n}", ler)


def abrir_atendimentos(pagina, linha, chaves, sem_chave=()):
    """Valor, peso e loja de cada nota. chaves=None: so o nome das lojas."""
    n = linha["numero"]

    def ler(janela):
        mais = janela.get_by_role("button", name="MOSTRAR MAIS", exact=True)
        for _ in range(mais.count()):  # cada clique troca o botao para MOSTRAR MENOS
            if not mais.count():
                break
            mais.first.click(timeout=8000)
        pagina.wait_for_timeout(500)
        return nomes_das_lojas(n, janela.inner_text()) if chaves is None else interpretar_atendimentos(n, janela.inner_text(), chaves, sem_chave)

    return abrir_janela(pagina, linha, "Lista de atendimentos", f"Lista de Atendimentos - Romaneio: {n}", ler)


def arquivo_sem_xml(base):
    return base / "Programa" / "sem_xml.json"


def nomes_das_lojas(numero, texto):
    """Lojas da 'Lista de Atendimentos', na ordem das entregas. Serve mesmo sem as chaves."""
    if not re.search(rf"Lista de Atendimentos\s*-\s*Romaneio:\s*{re.escape(numero)}\b", texto):
        raise ValueError("a lista aberta não é desta carga")
    qtd, nomes = re.search(r"(\d+) Atendimentos? Cadastrados?", texto), re.findall(r"CLIENTE:\s*\n\d+\s*-\s*(.+)", texto)
    if not qtd or len(nomes) < int(qtd[1]):
        raise ValueError("a lista de atendimentos ainda não mostrou todas as notas")
    return list(dict.fromkeys(n.strip().upper() for n in nomes))


def marcar_sem_xml(pagina, base, linha, conta):
    """Guarda a carga sem chaves para a Central mostrar. Na segunda vez seguida avisa: na primeira as notas podem estar chegando."""
    n, arq = linha["numero"], arquivo_sem_xml(base)
    tudo = ler_json(arq, {})
    antes = tudo.get(n, {})
    lojas = antes.get("lojas") or []
    if not lojas:
        try:
            lojas = abrir_atendimentos(pagina, linha, None)
        except Exception:
            pass  # o pedido vai sem o nome das lojas
    tudo[n] = {"placa": linha["placa"], "motorista": linha["motorista"], "conta": conta, "lojas": lojas, "avisei": bool(antes)}
    gravar(arq, json.dumps(tudo, ensure_ascii=False, indent=1))
    if antes and not antes["avisei"]:
        registrar(base, f"Carga {n} ({linha['placa']}): continua sem as chaves das notas. Avisei para pedir os XMLs.")
        avisar("XMLs não disponíveis", f"Carga {n} ({linha['placa']}): solicite os XMLs pela Central.")


def tirar_sem_xml(base, sai):
    """Tira da lista as cargas em que sai(numero, dados) for verdade."""
    tudo = ler_json(arquivo_sem_xml(base), {})
    fica = {n: x for n, x in tudo.items() if not sai(n, x)}
    if fica != tudo:
        gravar(arquivo_sem_xml(base), json.dumps(fica, ensure_ascii=False, indent=1))


sem_notas = set()  # cargas cuja falha ao ler as notas ja foi registrada


def completar_notas(pagina, base, linha):
    """Grava Cargas/<n>.json (valor, peso e loja por nota), que a emissao usa no lugar dos XMLs."""
    n = linha["numero"]
    txt, arq = pasta_cargas(base) / f"{n}.txt", pasta_cargas(base) / f"{n}.json"
    if linha["cancelada"] or arq.exists() or not txt.exists():
        return
    try:
        texto = txt.read_text(encoding="utf-8-sig")
        sem = re.search(r"(?m)^sem_chave=([\d,]+)$", texto)
        dados = abrir_atendimentos(pagina, linha, re.findall(r"(?m)^\d{44}$", texto), [int(x) for x in sem[1].split(",")] if sem else ())
    except Exception as e:
        if n not in sem_notas:
            registrar(base, f"Carga {n}: não consegui ler valor e peso das notas ({str(e).splitlines()[0]}). Continuo tentando.")
            sem_notas.add(n)
        return
    gravar(arq, json.dumps(dados, ensure_ascii=False, indent=1))
    registrar(base, f"Carga {n} ({linha['placa']}): li valor e peso de {len(dados['notas'])} notas."
                    + (f" {len(dados['sem_chave'])} nota(s) do outro CNPJ sem chave no Fast Delivery ficam de fora." if dados.get("sem_chave") else ""))


def ler_canceladas(base):
    arq = base / "Programa" / "canceladas.txt"
    return set(re.findall(r"^\d+", arq.read_text(encoding="utf-8-sig"), re.M)) if arq.exists() else set()


def gravar_canceladas(base, numeros):
    gravar(base / "Programa" / "canceladas.txt", "".join(f"{n}\n" for n in sorted(numeros)))


def atualizar_canceladas(base, linhas, conhecidas):
    """Linha riscada ou sem os tres pontinhos = o cliente cancelou e vai mandar outra com dados novos."""
    antes = ler_canceladas(base)
    agora_sim = {n for n, l in linhas.items() if l["cancelada"]}
    for n in sorted(agora_sim - antes):
        registrar(base, f"Carga {n} ({linhas[n]['placa']}): CANCELADA no Fast Delivery. Espere a carga nova.")
        if (pasta_cargas(base) / f"{n}.txt").exists() and not emitida(base, n):  # da emitida quem avisa e a Central
            avisar("Carga cancelada", f"Carga {n} ({linhas[n]['placa']}) cancelada no Fast Delivery. Aguarde a nova carga.")
    voltaram = {n for n in antes if n in linhas and not linhas[n]["cancelada"]}
    for n in sorted(voltaram):
        (pasta_cargas(base) / f"{n}.json").unlink(missing_ok=True)  # pode ter mudado: le de novo
        registrar(base, f"Carga {n} ({linhas[n]['placa']}): voltou a valer no Fast Delivery. Vou ler de novo.")
        conhecidas.discard(n)
    if agora_sim - antes or voltaram:
        gravar_canceladas(base, (antes | agora_sim) - voltaram)


def comparar_com_cancelada(base, linha, chaves):
    """Diz o que mudou em relacao a ultima carga cancelada da mesma placa, se houver."""
    for n in sorted(ler_canceladas(base), key=int, reverse=True):
        arq = pasta_cargas(base) / f"{n}.txt"
        t = arq.read_text(encoding="utf-8-sig") if arq.exists() else ""
        if n == linha["numero"] or f"placa={linha['placa']}\n" not in t:
            continue
        velhas, novas = set(re.findall(r"(?m)^\d{44}$", t)), set(chaves)
        if not velhas & novas:
            continue  # outra viagem do mesmo caminhao
        lista = lambda ks: f"{len(ks)} ({', '.join(str(int(k[25:34])) for k in sorted(ks))})" if ks else "nenhuma"
        txt = f"Carga {linha['numero']} ({linha['placa']}) substitui a {n}: notas a mais: {lista(novas - velhas)}; notas a menos: {lista(velhas - novas)}."
        registrar(base, txt)
        avisar("Carga substituída", txt)
        return


def procurar_novas(principal, base, conhecidas, conta=""):
    """Devolve (total na lista, linhas novas cadastradas)."""
    hoje = datetime.now().date()
    desde = procurar_desde(base, conta, hoje)
    if desde < hoje - timedelta(days=1):
        registrar(base, f"{conta}: procurando as cargas desde {desde:%d/%m}.")
    pagina, total = abrir_lista(principal, base, desde)
    novas, vistas, faltou = [], set(), []  # faltou: dias das cargas que nao deu para ler
    dia = lambda l: datetime.strptime(l["data"], "%d/%m/%Y").date()
    while total:
        linhas = ler_pagina(pagina)
        for _ in range(10):  # o total aparece antes das linhas (11/12/2026: 12 cargas na lista e nenhuma desenhada)
            if linhas:
                break
            pagina.wait_for_timeout(3000)
            linhas = ler_pagina(pagina)
        if any(l["cancelada"] for l in linhas.values()):
            pagina.wait_for_timeout(3000)  # confirma: o menu pode ainda estar aparecendo
            linhas = ler_pagina(pagina)
        vistas |= set(linhas)
        atualizar_canceladas(base, linhas, conhecidas)
        for linha in linhas.values():
            if linha["numero"] in conhecidas or linha["cancelada"]:
                continue
            linha["antiga"] = dia(linha) < hoje - timedelta(days=1)
            try:
                dados = abrir_dados(pagina, linha)
                linha["criada"] = ler_criacao(pagina, linha)
            except SemChaves as e:
                registrar(base, f"Carga {linha['numero']}: o Fast Delivery está sem as chaves das notas ({e}). Tento na próxima.")
                marcar_sem_xml(pagina, base, linha, conta)
                faltou.append(dia(linha))
                continue
            except Exception as e:  # uma carga com problema nao impede as outras
                registrar(base, f"Carga {linha['numero']}: não consegui ler ({str(e).splitlines()[0]}). Tento na próxima.")
                faltou.append(dia(linha))
                continue
            gravar(pasta_cargas(base) / f"{linha['numero']}.txt", texto_da_carga(linha, dados), "utf-8-sig")
            registrar(base, f"CARGA NOVA {linha['numero']} - {linha['placa']} - {len(dados['chaves'])} notas")
            comparar_com_cancelada(base, linha, dados["chaves"])
            conhecidas.add(linha["numero"])
            novas.append(linha)
        for linha in linhas.values():
            completar_notas(pagina, base, linha)
            if not linha["cancelada"] and (pasta_cargas(base) / f"{linha['numero']}.txt").exists() and not (pasta_cargas(base) / f"{linha['numero']}.json").exists():
                faltou.append(dia(linha))
        proxima = pagina.get_by_role("button", name="Go to next page", exact=True)
        if len(vistas) >= total or not proxima.count() or not proxima.first.is_enabled():
            break
        proxima.first.click(timeout=10000)
        pagina.wait_for_timeout(3000)
    primeira = pagina.get_by_role("button", name=re.compile(r"^(Go to )?page 1$"))
    if primeira.count() and total > len(ler_pagina(pagina)):
        primeira.first.click(timeout=10000)
        pagina.wait_for_timeout(2000)
    tirar_sem_xml(base, lambda n, x: n in conhecidas or n in ler_canceladas(base) or x["conta"] == conta and len(vistas) >= total and n not in vistas)
    if total and not vistas:
        raise RuntimeError(f"a lista tem {total} cargas e nenhuma apareceu")  # tenta de novo em 2 minutos
    if len(vistas) < total:
        registrar(base, f"ATENÇÃO: a lista tem {total} cargas e só consegui ver {len(vistas)}.")
    elif principal not in sem_filtro:  # viu tudo: na proxima basta olhar desde hoje, ou desde a carga que ficou para tras
        ate = min([hoje] + [d for d in faltou if d >= hoje - timedelta(days=INSISTIR)])
        tudo = ler_json(arquivo_visto(base), {})
        if tudo.get(conta) != ate.isoformat():
            gravar(arquivo_visto(base), json.dumps({**tudo, conta: ate.isoformat()}, ensure_ascii=False))
    return total, novas


# ------------------------------------------------------- conferir e avisar
TABELA_ONEDRIVE = Path.home() / "OneDrive" / "tabelafreteantt.xlsx"
_copiando_tabela = []


def tabela_local(base, espera=20):
    """O conferir.ps1 le a tabela de frete de Programa\\tabela_frete.xlsx (pedido do usuario em 13/12/2026: a leitura pelo OneDrive falhou depois
    de uma queda de internet). Aqui so se traz a versao nova do OneDrive, numa linha separada: se o OneDrive travar, a conferencia segue com a copia local."""
    import shutil
    import threading
    import zipfile
    local = base / "Programa" / "tabela_frete.xlsx"

    def copiar():
        try:
            o = TABELA_ONEDRIVE.stat()
            if local.exists() and local.stat().st_size == o.st_size and local.stat().st_mtime >= o.st_mtime:
                return
            tmp = local.with_name("tabela_frete.tmp")
            shutil.copy2(TABELA_ONEDRIVE, tmp)
            if zipfile.is_zipfile(tmp):
                os.replace(tmp, local)
            else:
                tmp.unlink(missing_ok=True)
        except Exception:
            pass
        finally:
            _copiando_tabela.clear()

    if _copiando_tabela:  # a copia anterior ainda esta presa no OneDrive
        return
    _copiando_tabela.append(1)
    linha = threading.Thread(target=copiar, daemon=True)
    linha.start()
    linha.join(espera)


def conferir(base):
    tabela_local(base)
    try:
        import emitir
        import seca
        seca.atribuir(base, lambda n: bool(emitir.ler(base, n).get("cte")))  # placa marcada para carga seca (16/12/2026)
    except Exception as e:
        registrar(base, f"Não consegui marcar as cargas secas ({str(e).splitlines()[0]}).")
    try:
        import limpeza
        limpeza.limpar(base)
    except Exception as e:  # limpar e secundario: nao pode impedir a conferencia
        registrar(base, f"Não consegui limpar as cargas antigas ({str(e).splitlines()[0]}).")
    r = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PROGRAMA / "conferir.ps1"),
         "-Base", str(base), "-NaoAbrir"],
        capture_output=True, timeout=600, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if r.returncode:
        raise RuntimeError("o programa de conferência falhou: " + r.stderr.decode("cp850", "replace").strip()[:300])
    return ler_json(base / "Programa" / "resumo.json", [])


SEM_FRETE = (("sem frete na tabela", "Loja sem frete na tabela"), ("Frete inválido na tabela", "Frete inválido na tabela"), ("Tipo de veículo não informado", "Tipo de veículo não informado"), ("Placa fora da frota", "Placa fora da frota"))


def sem_frete(c):
    """(o que falta, o aviso inteiro) quando o frete nao sai por falta de cadastro, e nao porque a carga ainda esta chegando."""
    avisos = (c.get("Avisos") or []) if c["Frete"] == "VERIFICAR" else []
    return next(((curto, a) for procura, curto in SEM_FRETE for a in avisos if procura in a), ("", ""))


def mudancas(resumo, estado, espera=lambda numero: ""):
    """Compara com a rodada anterior e devolve so o que merece aviso. espera(n) = 'HH:MM' se ainda nao pode emitir."""
    avisos = []
    for c in resumo:
        pronta = c["Frete"] != "VERIFICAR"
        # carga pronta sem todos os XMLs: um XML que chega depois nao merece outro aviso
        novo = f"{'sem XML' if pronta and c['Faltam'] else len(c['Faltam'])}|{c['Frete']}"
        ate = espera(c["Carga"]) if pronta else ""
        if ate:
            novo = f"espera|{ate}|{c['Frete']}"
        cadastro = sem_frete(c)[1]
        if cadastro:
            novo = f"cadastro|{cadastro}"
        if estado.get(c["Carga"]) != novo:
            if cadastro:
                txt = cadastro if cadastro.startswith("Placa fora da frota") else f"{cadastro}. Corrija para liberar a emissão"  # placa estranha: nao e para cadastrar
            elif ate:
                txt = f"nova carga com {c['Total']} notas. Liberação às {ate}"
            elif pronta:
                txt = f"pronta para emitir. {c['Total']} notas, frete {c['Frete']}"
            elif c["Faltam"]:
                txt = f"{len(c['Faltam'])} de {c['Total']} XMLs pendentes"
            else:
                txt = "frete a verificar"
            avisos.append(f"Carga {c['Carga']} ({c['Placa']}): {txt}")
            estado[c["Carga"]] = novo
    return avisos


def fotografar(principal, base, conta):
    """Guarda a tela do problema em Programa, para dar para entender depois."""
    try:
        (aba_da_torre(principal) or principal).screenshot(path=str(base / "Programa" / f"erro {conta}.png"), timeout=15000)
    except Exception:
        pass


falharam = []  # contas que a ultima rodada nao conseguiu consultar
seguidas_conta = {}  # conta -> rodadas seguidas sem conseguir consultar
RECARREGAR = 3  # falhas seguidas da mesma conta antes de recarregar a pagina dela


def rodada(paginas, base, esperando=()):
    falharam.clear()
    ignoradas = base / "Programa" / "ignorar.txt"
    conhecidas = {p.stem for p in pasta_cargas(base).glob("*.txt")}
    if ignoradas.exists():
        conhecidas |= set(re.findall(r"^\d+", ignoradas.read_text(encoding="utf-8-sig"), re.M))
    sem_login = []
    for conta, pagina in paginas.items():
        if conta in esperando and tela_de_login(pagina) and not navegador.entrar_sozinho(pagina):
            sem_login.append(conta)  # nao recarrega: voce pode estar digitando
            continue
        try:
            total, novas = procurar_novas(pagina, base, conhecidas, conta)
            registrar(base, f"{conta}: {total} cargas na lista, {len(novas)} nova(s).")
        except PrecisaLogin:
            sem_login.append(conta)
        except Exception as e:
            registrar(base, f"{conta}: não consegui consultar ({str(e).splitlines()[0]}).")
            falharam.append(conta)
            fotografar(pagina, base, conta)
            # 12/12/2026: a Empresa A ficou 4h20 com "a lista tem 10 cargas e nenhuma apareceu", porque cada rodada so clicava em Atualizar
            # na mesma aba da Torre. Agora a proxima entra de novo pelo menu, e da 3a falha seguida em diante a pagina e recarregada.
            entrou_em.pop(pagina, None)
            seguidas_conta[conta] = seguidas_conta.get(conta, 0) + 1
            if seguidas_conta[conta] >= RECARREGAR:
                try:
                    pagina.goto(INICIO, wait_until="domcontentloaded", timeout=60000)
                    registrar(base, f"{conta}: página do Fast Delivery recarregada depois de {seguidas_conta[conta]} falhas seguidas.")
                except Exception:
                    pass
        else:
            seguidas_conta.pop(conta, None)
    arq = base / "Programa" / "estado.json"
    estado = ler_json(arq, {})

    def espera(numero):
        hora = liberada_as(base, numero)
        return hora.strftime("%H:%M") if hora > datetime.now() else ""

    avisos = mudancas(conferir(base), estado, espera)
    for a in avisos:
        registrar(base, a)
    if avisos:
        avisar("Central de Cargas", "\n".join(avisos))
    gravar(arq, json.dumps(estado, indent=1))
    return sem_login


def pedir_login(conta, base, lado):
    registrar(base, f"{conta}: ENTRE NO FAST DELIVERY na janela do navegador{lado}. {navegador.DICA}")
    avisar("Central de Cargas", f"Login necessário no Fast Delivery: {conta}{lado}. {navegador.DICA}")


def aguardar(paginas, esperando, base, segundos):
    """Espera a proxima rodada. Termina antes se uma conta desconectada voltar ou a Central pedir. Devolve False para encerrar."""
    fim, fora_desde = time.time() + segundos, {}
    while time.time() < fim:
        if pedido(base, PARAR):
            return False
        if pedido(base, VERIFICAR):
            return True
        next(iter(paginas.values())).wait_for_timeout(2000)
        if any(p.is_closed() for p in paginas.values()):
            return True
        for conta in esperando:
            # 20 s seguidos fora da tela de login, para o login terminar sem ser interrompido
            if tela_de_login(paginas[conta]):
                fora_desde.pop(conta, None)
            elif time.time() - fora_desde.setdefault(conta, time.time()) >= 20:
                registrar(base, f"{conta}: conectado.")
                return True
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, default=PROGRAMA.parent)
    ap.add_argument("--uma-vez", action="store_true", help="faz uma verificação e encerra")
    args = ap.parse_args()
    base = args.base
    pasta_cargas(base).mkdir(parents=True, exist_ok=True)
    cfg = {**CONFIG_PADRAO, **ler_json(PROGRAMA / "vigia.json", {})}
    espera = max(5, int(cfg["intervalo_minutos"])) * 60
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Falta instalar o componente do navegador (playwright).")
        return 1
    if not travar(TRAVA):
        print("O vigia já está ligado em outra janela.")
        return 2
    for nome in (PARAR, VERIFICAR, "vigia_agora.json"):  # sobras da vez anterior
        (base / "Programa" / nome).unlink(missing_ok=True)
    gravar(base / "Programa" / PID, str(os.getpid()))
    # impede o Windows de suspender enquanto o vigia estiver aberto
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    with sync_playwright() as p:
        contextos, paginas, lados = [], {}, {}
        for n, conta in enumerate(cfg["contas"]):
            ctx = navegador.abrir(p, re.sub(r"\W+", "-", conta.lower()), "Fast Delivery", conta, viewport={"width": 1400, "height": 1300},
                                  args=[f"--window-position={n * 500},{n * 60}"])
            contextos.append(ctx)
            paginas[conta] = ctx.pages[0] if ctx.pages else ctx.new_page()
            for sobra in ctx.pages[1:]:  # abas restauradas pelo Edge depois de fechado a forca (13/12/2026): so uma e usada
                try:
                    sobra.close()
                except Exception:
                    pass
            navegador.tela_cheia(paginas[conta])
            if len(cfg["contas"]) > 1:
                lados[conta] = f" ({n + 1}ª janela que abriu)"
        registrar(base, f"Vigia ligado para: {', '.join(paginas)}. Verifico a cada {espera // 60} minutos.")
        esperando, ultimo_pedido, seguidas = [], {}, 0
        preparar(paginas)
        while True:
            try:
                esperando = rodada(paginas, base, esperando)
                gravar(base / "Programa" / "vigia_agora.json", json.dumps({"hora": datetime.now().strftime("%H:%M"), "login": esperando, "falhou": falharam}, ensure_ascii=False))
                for conta in paginas:
                    if conta not in esperando:
                        ultimo_pedido.pop(conta, None)
                    elif time.time() - ultimo_pedido.get(conta, 0) > 3600:
                        pedir_login(conta, base, lados.get(conta, ""))
                        ultimo_pedido[conta] = time.time()
                if args.uma_vez and not esperando:
                    break
                seguidas = seguidas + 1 if falharam else 0
                # site ou internet falhou: tenta logo, em 2 minutos; depois de 3 vezes volta ao tempo normal
                if not aguardar(paginas, esperando, base, 120 if 0 < seguidas <= 3 else espera):
                    registrar(base, "Vigia desligado pela Central de Cargas.")
                    break
            except Exception as e:
                registrar(base, f"Erro nesta rodada: {str(e).splitlines()[0]}")
                time.sleep(30)
            if any(pg.is_closed() for pg in paginas.values()):
                registrar(base, "Uma janela do navegador foi fechada. A Central liga o vigia de novo em 1 minuto.")
                avisar("Central de Cargas", "Navegador fechado. O monitoramento será reiniciado em 1 minuto.")
                return 1
        for ctx in contextos:
            ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
