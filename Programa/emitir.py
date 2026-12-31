"""Emite no GW, depois que o CT-e foi preenchido e conferido pelo gw.py:
CT-e (salvar e transmitir) -> DACTE em PDF -> MDF-e (salvar) -> CIOT (gerar e consultar) -> MDF-e (transmitir).

Regras:
- nunca emite duas vezes: antes de cada envio olha no GW se o documento ja existe, e anota em
  Programa/emissao/<carga>.json em que passo parou. Rodar de novo continua dali.
- SEFAZ negou, algo nao bateu ou nao deu para saber: para e chama a pessoa. Nao tenta de novo sozinho.
- perguntas do GW (confirm) ficam na tela para a pessoa responder.
"""
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from html.parser import HTMLParser

import conversa
import gw
import rota
import vigia
from gw import GW, Problema, SemResposta, so_digitos, valor_de

# contas em que o programa vai ate o fim: {empresa: CNPJ que sai na chave do CT-e}
CONTAS = {"Empresa A": "11111111000111", "Empresa B": "22222222000122"}
CNPJS = dict(CONTAS)  # para saber se o GW aberto e o da empresa certa
SOZINHAS = ("Empresa A", "Empresa B")  # as que a emissao automatica comeca sem clique (Empresa B: pedido do usuario em 11/12/2026)
SERIES_MDFE = {"Empresa A": "2"}  # as outras: ver serie_mdfe
MODELO_DACTE = "9"
CONSULTA = "/ConsultaControlador?codTela=28"
STATUS = {"P": "pendente", "E": "enviado, sem resposta", "C": "confirmado", "N": "NEGADO", "F": "em contingência"}


# ------------------------------------------------------------------ diario
def arquivo(base, numero):
    return base / "Programa" / "emissao" / f"{numero}.json"


def ler(base, numero):
    return vigia.ler_json(arquivo(base, numero), {})


def anotar(base, numero, **dados):
    import json
    tudo = {**ler(base, numero), **dados}
    arquivo(base, numero).parent.mkdir(exist_ok=True)
    vigia.gravar(arquivo(base, numero), json.dumps(tudo, ensure_ascii=False, indent=1))
    return tudo


# ------------------------------------------------------------ leituras no GW
class Leitor(HTMLParser):
    """Campos por id e o texto da pagina, com a posicao em que cada campo aparece."""

    def __init__(self, t):
        super().__init__()
        self.campos, self.onde, self.texto, self.pular = {}, {}, [], 0
        self.feed(t)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.pular += 1
        if tag == "input" and a.get("id"):
            self.campos[a["id"]], self.onde[a["id"]] = a.get("value") or "", len(self.texto)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.pular = max(0, self.pular - 1)

    def handle_data(self, d):
        if not self.pular:
            self.texto.append(d)

    def linhas(self, prefixo):
        """[(i, texto da linha i)] de uma lista do GW, cortada pelos campos prefixo0, prefixo1..."""
        ids = sorted((self.onde[c], int(c[len(prefixo):])) for c in self.campos if re.fullmatch(prefixo + r"\d+", c))
        fins = [p for p, _ in ids[1:]] + [len(self.texto)]
        return [(i, " ".join(" ".join(self.texto[p:f]).split())) for (p, i), f in zip(ids, fins)]


def buscar(ctx, caminho, marca):
    """Le uma pagina do GW sem mexer na tela (funciona ate com um aviso aberto na janela)."""
    from playwright.sync_api import Error
    for espera in (2, 5, 0):  # e so leitura: pode repetir quando a internet ou o GW falham
        try:
            t = ctx.request.get(GW + caminho, timeout=60000).body().decode("latin-1")
            if marca in t:
                return t
        except Error:
            if not ctx.pages:
                raise  # fecharam o navegador
        time.sleep(espera)
    raise SemResposta("o GW saiu do ar ou pediu login de novo")


def dia(d):
    return d.strftime("%d/%m/%Y")


def caminho_ctes(status, desde):
    return (f"/CTeControlador?campo=s.emissao_em&ope=&valor=0&operadorConsulta=1&dtemissao1={dia(desde)}&dtemissao2={dia(date.today())}"
            f"&limite=100&acao=listar&statusCte={status}&filial=1&ordenacao=numero&tipoOrdenacao=&tipoTransporte=r&mostrarMeusCts=false"
            "&apenasNaoImpressos=false&remetente=Todos&idRemetente=0&destinatario=Todos&idDestinatario=0&consignatario=Todos&idConsignatario=0"
            "&grupo=&idGrupo=0&serie=&idmotorista=0&motor_nome=Todos&valor_consulta2=0&documentoAverbacao=t&idSetor=&setorEntrega=&uf="
            "&cteF=false&tipo-conhecimento=todos&idfilialEntrega=0")


def lista_ctes(ctx, status, desde):
    t = buscar(ctx, caminho_ctes(status, desde), "popCTe")
    p, achados = Leitor(t), []
    for i, texto in p.linhas("ck"):
        notas = re.search(r"Notas Fiscais:\s*([\d,\s]+)", texto)
        motivo = re.search(r"Status:\s*(.*?)\s*(?:Usu.rio Envio|Averbado|$)", texto)
        envio = re.search(r"Data/Hora de Envio:\s*([\d/]+ [\d:]+)", texto)
        achados.append({"envio": envio[1] if envio else "", "preso": p.campos.get(f"podeEnviarCTePresoEnviado{i}") == "true", "id": p.campos[f"ck{i}"], "numero": p.campos.get(f"numeroCTRC_{i}", ""), "status": status,
                        "notas": {int(n) for n in re.findall(r"\d+", notas[1])} if notas else set(),
                        "motivo": motivo[1] if motivo else "", "tipo": p.campos.get(f"tipoConhecimento_{i}", "n"),
                        "valor": dinheiro(next(iter(re.findall(r"\b[\d.]*\d,\d\d\b", re.split(r"Ver notas|Notas Fiscais", texto)[0])[-1:]), "0")), "imprime": p.campos.get(f"imprimirAverbado_{i}") != "false"})
    return achados


def procurar_cte(ctx, d, onde=STATUS):
    """O CT-e (nao cancelado) que leva exatamente as notas desta carga, ou None. Erro se houver mais de um ou um parecido."""
    minhas = {int(n["numero"]) for n in d["notas"]}
    for _ in range(5):
        achados = [c for s in onde for c in lista_ctes(ctx, s, date.today() - timedelta(days=5)) if c["notas"] & minhas and c["tipo"] not in ("c", "r")]  # complementar e reentrega repetem as notas do original
        if len({c["id"] for c in achados}) == len(achados):
            break
        time.sleep(2)  # o MESMO CT-e em duas listas: mudou de situacao entre uma leitura e outra (0000 e 0000, em 11/12/2026)
    else:
        raise SemResposta("o CT-e está mudando de situação no GW")
    if any(c["notas"] != minhas for c in achados) or len(achados) > 1:
        raise Problema("já existe CT-e no GW com notas desta carga: " + ", ".join(f"{c['numero']} ({STATUS[c['status']]})" for c in achados))
    return achados[0] if achados else None


def dono_do_cte(base, numero, cte):
    """Outra carga que ja tem este CT-e no diario (a cancelada que esta foi substituir). Vazio se for desta carga ou de ninguem."""
    for arq in sorted((base / "Programa" / "emissao").glob("*.json")):
        if arq.stem != str(numero) and arq.stem.isdigit() and str(vigia.ler_json(arq, {}).get("cte") or "").lstrip("0") == str(int(cte)):
            return arq.stem
    return ""


def conta_certa(ctx, empresa):
    """Os CT-es recentes desta conta tem que ser da empresa da carga (evita emitir pela empresa errada)."""
    for dias in (20, 180):  # conta que emite pouco: olha mais para tras
        cnpjs = {k[6:20] for k in re.findall(r"\b(\d{44})-cte\.xml", buscar_confirmados(ctx, dias))}
        if cnpjs:
            break
    if cnpjs != {CNPJS[empresa]}:
        raise Problema(f"não consegui confirmar que o GW aberto é o da {empresa}" + (" (os CT-es recentes são de outro CNPJ)" if cnpjs else ""))


def buscar_confirmados(ctx, dias=20):
    return buscar(ctx, f"/CTeControlador?campo=s.emissao_em&ope=&valor=0&operadorConsulta=1&dtemissao1={dia(date.today() - timedelta(days=dias))}"
                  f"&dtemissao2={dia(date.today())}&limite=20&acao=listar&statusCte=C&filial=1&ordenacao=numero&tipoOrdenacao=&tipoTransporte=r"
                  "&mostrarMeusCts=false&apenasNaoImpressos=false&remetente=Todos&idRemetente=0&destinatario=Todos&idDestinatario=0&consignatario=Todos"
                  "&idConsignatario=0&grupo=&idGrupo=0&serie=&idmotorista=0&motor_nome=Todos&valor_consulta2=0&documentoAverbacao=t&idSetor="
                  "&setorEntrega=&uf=&cteF=false&tipo-conhecimento=todos&idfilialEntrega=0", "popCTe")


OUTROS = set()  # (manifesto, CT-e) ja abertos que nao combinam


def procurar_manifesto(ctx, d, c, onde="PENC"):
    """O MDF-e (nao cancelado) que leva este CT-e, ou None: {id, status, ciot, motivo}.
    Vai pela lista de MDF-e, com datas, porque a Consulta de Manifesto abre com o ultimo filtro usado."""
    achados = {}
    for status in onde:
        p = Leitor(buscar(ctx, lista_mdfe(status), "formulario"))
        for i, texto in p.linhas("mdfe_"):
            idm = p.campos[f"mdfe_{i}"]
            if d["placa"] not in texto or (idm, c["id"]) in OUTROS:
                continue
            t = buscar(ctx, f"/cadmanifesto?acao=editar&id={idm}", "nmanifesto")
            if not re.search(rf"new CTeManifesto\(\s*'?{c['id']}'?\s*,", t):
                OUTROS.add((idm, c["id"]))
                continue
            motivo = re.search(r"Status\s*:\s*(.*?)\s*(?:Usu.rio|Chave|$)", texto)
            campos = Leitor(t).campos
            achados[idm] = {"id": idm, "status": status, "numero": (campos.get("nmanifesto") or "").strip().lstrip("0") or idm, "ciot": campos.get("ciot", "").strip(), "motivo": motivo[1] if motivo else ""}
    if len(achados) > 1:
        raise Problema(f"há {len(achados)} manifestos com o CT-e {int(c['numero'])}: resolva na Consulta de Manifesto")
    return next(iter(achados.values()), None)

# ------------------------------------------------------------- ajudas
def acompanhar(pagina, avisos, olhar, segundos=240, cada=2):
    """Repete olhar() ate vir resposta. Da mais tempo quando o GW fez uma pergunta e a pessoa precisa responder."""
    from playwright.sync_api import Error
    inicio = time.time()
    while time.time() - inicio < (max(segundos, 900) if avisos.perguntas else segundos):
        pagina.wait_for_timeout(cada * 1000)
        try:
            r = olhar()
        except Error:
            if pagina.is_closed():
                raise
            continue  # falha de internet numa leitura: tenta de novo
        except SemResposta:
            continue
        if r:
            return r
    return None


def clicar(alvo):
    """Clica sem ficar preso se o GW abrir uma pergunta no meio do clique."""
    alvo.evaluate("e => { setTimeout(() => e.click(), 0); }")


def recusa(avisos):
    return f" O GW avisou: {avisos.emissao[-1]}" if avisos.emissao else ""


def incerto(base, numero, oque):
    """Ja foi pedido antes e nao apareceu no GW: so a pessoa sabe se pode pedir de novo."""
    if gw.perguntar(f"Da outra vez eu mandei {oque} e não vi o resultado. Olhe no GW: ele foi feito?",
                    ["Não foi feito, pode fazer agora", "Foi feito, ou não sei: parar aqui"]):
        raise Problema(f"parei para não duplicar {oque}")


ESPERA_LEITURA = 15 * 60  # segundos esperando a proxima leitura do Fast Delivery antes de parar (o vigia tenta de novo em 2 minutos quando falha)


def vigia_em_dia(base, empresa):
    """O vigia olhou a lista desta empresa no Fast Delivery ha menos de 20 minutos?"""
    olhou = base / "Programa" / "vigia_agora.json"
    e = vigia.ler_json(olhou, {})
    return olhou.exists() and time.time() - olhou.stat().st_mtime <= 20 * 60 and empresa not in (e.get("login") or []) + (e.get("falhou") or [])


def ainda_vale(base, numero, empresa):
    cancel = base / "Programa" / "canceladas.txt"
    if cancel.exists() and numero in cancel.read_text(encoding="utf-8-sig").split():
        raise Problema(f"a carga {numero} foi CANCELADA no Fast Delivery")
    if not vigia_em_dia(base, empresa):
        # a leitura pode so estar atrasada (site lento, login): espera a proxima antes de envolver a pessoa (pedido do usuario em 11/12/2026)
        print("Aguardando a próxima leitura do Fast Delivery para confirmar a carga...", flush=True)
        fim = time.time() + ESPERA_LEITURA
        while time.time() < fim and not vigia_em_dia(base, empresa):
            time.sleep(10)
        if vigia_em_dia(base, empresa):
            print("Leitura em dia. Continuando.", flush=True)
            return ainda_vale(base, numero, empresa)  # a leitura nova pode ter achado a carga cancelada
        if conversa.AUTO:
            raise Problema("o Fast Delivery não foi lido nos últimos 20 minutos. Confira a carga no Fast Delivery e clique em Continuar emissão")
        if gw.perguntar("O vigia não olhou o Fast Delivery nos últimos 20 minutos. Olhe lá: a carga está normal (sem risco)?",
                        ["Está normal, pode continuar", "Está riscada, ou não sei: parar aqui"]):
            raise Problema("confira a carga no Fast Delivery antes de emitir")


# --------------------------------------------------------------- passo 1: CT-e
def botao_transmitir(pagina):
    for q in pagina.frames:
        b = q.locator("#salvaTransmiteSefaz")
        if b.count() == 1:
            return b
    raise Problema("não achei o botão Salvar e Transmitir")


def ler_agora(base, segundos=150):
    """Pede ao vigia uma leitura do Fast Delivery agora e espera ela terminar (15/12/2026: a 0000 foi cancelada 1 minuto depois do CT-e).
    Se o vigia nao responder no prazo, segue com a ultima leitura."""
    olhou = base / "Programa" / "vigia_agora.json"
    if not olhou.exists() or time.time() - olhou.stat().st_mtime > 20 * 60:
        return False  # vigia parado: ainda_vale cuida
    antes, pedido = olhou.stat().st_mtime, base / "Programa" / vigia.VERIFICAR
    pedido.touch()
    print("Conferindo a carga no Fast Delivery antes de transmitir...", flush=True)
    inicio = time.time()
    while time.time() < inicio + segundos:
        if olhou.exists() and olhou.stat().st_mtime > antes:
            return True
        if pedido.exists() and time.time() - inicio > 30 and not vigia.ligado(vigia.TRAVA):
            pedido.unlink(missing_ok=True)
            return False  # monitoramento desligado: ninguem vai atender o pedido
        time.sleep(3)
    return False


def virou_o_dia(f, d, hoje):
    """A emissao atravessou a meia-noite (24/12/2026, carga 0000: tela preenchida 23:59, conferida 00:00): a previsao de entrega passa
    para hoje. So troca a data que o proprio programa escreveu; qualquer outra na tela continua parando na conferencia."""
    antes = d.get("previsao")
    if not antes or antes == hoje or gw.valor_de(f, "dtprevisao") != antes:
        return
    gw.por(f, "dtprevisao", hoje)
    d["previsao"] = hoje
    print(f"O dia virou durante a emissão: previsão de entrega atualizada de {antes} para {hoje}.", flush=True)


def transmitir_cte(ctx, pagina, f, d, base, avisos):
    ler_agora(base)
    ainda_vale(base, d["numero"], d["empresa"])
    # sem pergunta (pedido do usuario em 11/12/2026): a conferencia logo abaixo e que decide
    print(f"CT-e: {len(d['notas'])} notas, R$ {d['valor']}, frete {d['frete']}, {d['placa']}, para {d['nome_destino']}", flush=True)
    hoje = gw.date.today().strftime("%d/%m/%Y")
    virou_o_dia(f, d, hoje)
    erros = gw.conferir(f, d, d["destino"], hoje) + gw.conferir_cobranca(pagina, f, d["frete"], d["empresa"])
    if erros:
        raise Problema("a tela mudou depois da conferência: " + "; ".join(erros))
    botao = botao_transmitir(pagina)
    print("Salvando e transmitindo o CT-e...", flush=True)
    avisos.comecar()
    anotar(base, d["numero"], etapa="cte", pedido=True, fiz_cte=True)
    clicar(botao)

    def olhar():
        # so as listas que encerram a espera; quando aparecer, confere em todas
        c = procurar_cte(ctx, d, "CN") and procurar_cte(ctx, d)
        return c if c and c["status"] in "CN" else None

    return acompanhar(pagina, avisos, olhar) or procurar_cte(ctx, d)


# O GW nem conseguiu ligar para a SEFAZ: o CT-e nao chegou la, entao enviar o MESMO de novo nao duplica nada.
# "Read timed out" fica de fora de proposito: nesse a SEFAZ pode ter recebido.
SEM_LIGACAO = re.compile(r"peer not authenticated|connection refused|connect timed out|timeout waiting for connection|unknownhost", re.I)
ESPERA, MINUTOS, DESISTE = 15, 10, 24  # segundos antes do reenvio; minutos ate a Central tentar de novo; horas ate desistir
PORTAL = "https://www.cte.fazenda.gov.br/portal/disponibilidade.aspx?versao=1.00&tipoConteudo=XbSeqxE8pl8="
PORTAL_SVC = "https://dfe-portal.svrs.rs.gov.br/CTE/SituacaoSvc"


class SefazFora(gw.Problema):
    """A SEFAZ caiu: nao ha o que corrigir. A Central tenta de novo sozinha (pedido do usuario em 11/12/2026)."""


def ler_sefaz():
    """(situacao, contingencia). Situacao da SVSP, que autoriza os CT-es de PE, no portal nacional: "fora", "instavel", "no ar" ou None se nao deu para ler.
    Contingencia: a SVC-RS, que atende PE quando a SVSP cai, esta ativada? So olha com ela fora; None se nao souber."""
    luzes = [next((s for cor, s in (("vermelh", "fora"), ("amarel", "instavel"), ("verde", "no ar")) if cor in c), "") for c in linha_svsp(PORTAL)]
    estado = luzes[0] if luzes and luzes[0] else None
    if estado == "no ar" and {"fora", "instavel"} & set(luzes):
        estado = "instavel"
    if estado != "fora":
        return estado, None
    svc = " ".join(linha_svsp(PORTAL_SVC)).lower()
    return estado, "desativado" not in svc if "ativado" in svc else None


def linha_svsp(endereco):
    """As colunas da linha SVSP de uma tabela da SEFAZ, ou [] se o site nao abrir."""
    import urllib.request
    try:
        t = urllib.request.urlopen(urllib.request.Request(endereco, headers={"User-Agent": "Mozilla/5.0"}), timeout=20).read().decode("utf-8", "replace")
    except Exception:
        return []
    linha = re.search(r"<tr[^>]*>\s*<td[^>]*>\s*SVSP\s*</td>(.*?)</tr>", t, re.S)
    return re.findall(r"<td[^>]*>(.*?)</td>", linha[1], re.S) if linha else []


def daqui_a(minutos):
    return (datetime.now() + timedelta(minutes=minutos)).isoformat(timespec="seconds")


RETOMAR_ROTA = (2, 5, 10)  # minutos ate cada nova tentativa sozinha quando o GW nao carrega a rota do MDF-e (22/12/2026, carga 0000)


def marcar_rota(base, numero, motivo):
    """O GW nao carregou a rota, com o CT-e autorizado e o MDF-e ainda nao mandado salvar: a Central continua sozinha. Depois da ultima vez, chama a pessoa."""
    e = ler(base, numero)
    vez = e.get("rota_vez") or 0
    if e.get("cte") and e.get("etapa") in (None, "mdfe") and not e.get("pedido") and vez < len(RETOMAR_ROTA):
        anotar(base, numero, retomada=daqui_a(RETOMAR_ROTA[vez]), retomou="", retomada_porque="", rota_vez=vez + 1)
    else:
        anotar(base, numero, aviso=motivo)


RETOMAR_GW = (2, 5, 10)  # minutos ate cada nova tentativa sozinha quando o GW para de responder (31/12/2026, carga 0000: o notebook dormiu no meio)


def marcar_gw(base, numero, motivo):
    """O GW saiu do ar, pediu login ou demorou demais, com o CT-e autorizado e nada mandado sem resposta: a Central continua sozinha. Depois da ultima
    vez, chama a pessoa."""
    e = ler(base, numero)
    vez = e.get("gw_vez") or 0
    if e.get("cte") and e.get("etapa") != "pronto" and not e.get("pedido") and vez < len(RETOMAR_GW):
        anotar(base, numero, retomada=daqui_a(RETOMAR_GW[vez]), retomou="", retomada_porque="interrompida porque o GW não respondeu,", gw_vez=vez + 1)
    else:
        anotar(base, numero, aviso=motivo)


def marcar_sefaz(base, numero, motivo):
    """Guarda quando a Central tenta de novo. Depois de um dia inteiro, para e deixa com a pessoa."""
    desde = ler(base, numero).get("sefaz_desde") or daqui_a(0)
    desiste = datetime.now() - datetime.fromisoformat(desde) > timedelta(hours=DESISTE)
    anotar(base, numero, sefaz_desde=desde, sefaz="" if desiste else daqui_a(MINUTOS), aviso=motivo + (". Tentei por um dia inteiro e parei" if desiste else ""))


def insistir_cte(ctx, pagina, d, c, base, avisos):
    """CT-e parado so porque a SEFAZ caiu (0000, em 11/12/2026): envia o MESMO de novo, uma vez, pela Consulta de CT-e(s).
    Negado por falta de conexao, ou "enviado" sem resposta quando o proprio GW ja libera o reenvio (uns 5 minutos depois)."""
    caiu = lambda c: bool(c) and (c["status"] == "E" or c["status"] == "N" and bool(SEM_LIGACAO.search(c["motivo"])))
    if not caiu(c):
        return c
    if c["status"] == "N" or c["preso"]:
        print(f"O GW não conseguiu falar com a SEFAZ. Envio o CT-e {int(c['numero'])} de novo em {ESPERA} segundos...", flush=True)
        pagina.wait_for_timeout(ESPERA * 1000)
        ainda_vale(base, d["numero"], d["empresa"])
        agora = procurar_cte(ctx, d)
        if agora and (agora["id"], agora["status"], agora["envio"]) == (c["id"], c["status"], c["envio"]):  # senao alguem ja mexeu nele no GW
            reenviar_cte(pagina, c, avisos)

            def olhar():
                x = procurar_cte(ctx, d)
                return x if x and (x["status"] == "C" or x["status"] == "N" and x["envio"] != c["envio"]) else None

            agora = acompanhar(pagina, avisos, olhar) or procurar_cte(ctx, d)
        for _ in range(3):  # passou de uma lista para outra no meio da leitura
            if agora:
                break
            pagina.wait_for_timeout(3000)
            agora = procurar_cte(ctx, d)
        c = agora
    if caiu(c):
        raise SefazFora(f"a SEFAZ está fora do ar. O CT-e {int(c['numero'])} está salvo e não há nada para corrigir: eu tento de novo sozinho")
    return c


def reenviar_cte(pagina, c, avisos):
    gw.ir(pagina, GW + caminho_ctes(c["status"], date.today() - timedelta(days=5)))
    caixa = pagina.locator(f"input[name^=ck][value='{c['id']}']")
    gw.esperar(pagina, lambda: caixa.count() == 1 and pagina.locator("#botEnviar").count() == 1, 30, "a lista de CT-es")
    if pagina.locator("#statusCte").input_value() != c["status"]:
        pagina.locator("#statusCte").evaluate("(e, s) => { e.value = s; }", c["status"])
    caixa.check()
    marcados = pagina.evaluate(r"() => [...document.querySelectorAll('input:checked')].filter(e => /^ck\d+$/.test(e.id)).map(e => e.value)")
    if marcados != [c["id"]]:
        raise Problema("a lista de CT-es ficou com outro marcado, então não enviei")
    avisos.comecar()
    clicar(pagina.locator("#botEnviar"))


def aceitar_cte(c, avisos):
    if not c:
        raise Problema("não vi o CT-e aparecer no GW. Olhe na Consulta de CT-e(s) antes de qualquer coisa." + recusa(avisos))
    if c["status"] == "N":
        raise Problema(f"a SEFAZ NEGOU o CT-e {int(c['numero'])}: {c['motivo'] or 'veja o motivo na Consulta de CT-e(s)'}. Corrija e transmita no GW; depois clique de novo em Emitir que eu sigo para o MDF-e")
    if c["status"] != "C":
        raise Problema(f"o CT-e {int(c['numero'])} está {STATUS[c['status']]}. Resolva na Consulta de CT-e(s); depois clique de novo em Emitir que eu sigo para o MDF-e")


# --------------------------------------------------------------- passo 2: DACTE
def baixar_pdf(ctx, caminho, destino):
    """O GW mostra 'Aguardando relatorio' e, quando o PDF fica pronto, leva a pagina ate ele: pega esse endereco e baixa."""
    if destino.exists() and destino.stat().st_size > 1000:
        return destino
    achado = []

    def pedido(r):
        if r.is_navigation_request() and re.search(r"\.pdf(\?|$)", r.url):
            achado.append(r.url)

    aba = ctx.new_page()
    try:
        aba.on("request", pedido)
        aba.goto(GW + caminho, timeout=60000)
        fim = time.time() + 200
        while not achado and time.time() < fim:
            aba.wait_for_timeout(500)
            if not achado and aba.get_by_text("Ocorreu erro").count():
                break
    finally:
        if not aba.is_closed():
            aba.close()
    if not achado:
        raise Problema("o GW não gerou o PDF")
    pdf = ctx.request.get(achado[0], timeout=60000).body()
    if not pdf.startswith(b"%PDF") or b"%%EOF" not in pdf[-2048:]:
        raise Problema("o PDF veio incompleto")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(pdf)
    return destino


def baixar_dacte(ctx, d, c, base):
    if not c["imprime"]:
        raise Problema("o GW ainda não deixa imprimir (CT-e não averbado)")
    print("Baixando o DACTE...", flush=True)
    return baixar_pdf(ctx, f"/listar_cte.jsp?acao=exportar&modelo={MODELO_DACTE}&idCte={c['id']}&ordenacao=numero&tipoOrdenacao=",
                      base / d["empresa"] / d["placa"] / f"CTE {int(c['numero'])} {d['placa']}.pdf")

def baixar_damdfe(ctx, d, m, base):
    print("Baixando o PDF do MDF-e...", flush=True)
    return baixar_pdf(ctx, f"/MDFeControlador?acao=imprimirDamdfe&modelo=1&idManifestos={m['id']}",
                      base / d["empresa"] / d["placa"] / f"MDFE {m['numero']} {d['placa']}.pdf")


# --------------------------------------------------------------- passo 3: MDF-e
def dinheiro(t):
    t = (t or "").strip()
    return Decimal((t.replace(".", "").replace(",", ".") if "," in t else t) or "0")


def serie_mdfe(ctx, empresa):
    """Serie do MDF-e desta empresa: a do manifesto autorizado mais recente, tirada da chave dele. Sem nenhum, pergunta."""
    if empresa not in SERIES_MDFE:
        hoje, achadas = date.today(), []
        for n in range(0, 180, 30):
            t = buscar(ctx, lista_mdfe("C", hoje - timedelta(days=n + 30), hoje - timedelta(days=n)), "formulario")
            achadas = re.findall(rf"(?<!\d)\d\d(\d{{4}}){CNPJS[empresa]}58(\d{{3}})(\d{{9}})\d{{10}}(?!\d)", t)
            if achadas:
                break
        if achadas:
            SERIES_MDFE[empresa] = str(int(max(achadas, key=lambda a: (a[0], a[2]))[1]))
            print(f"Série do MDF-e da {empresa}: {SERIES_MDFE[empresa]} (a do último manifesto).", flush=True)
        else:
            opcoes = ["2", "1", "Não sei: parar aqui"]
            r = gw.perguntar(f"Não achei MDF-e anterior da {empresa}. Qual é a série do MDF-e dela?", opcoes)
            if r == 2:
                raise Problema(f"falta saber a série do MDF-e da {empresa}. O MDF-e não foi feito")
            SERIES_MDFE[empresa] = opcoes[r]
    return SERIES_MDFE[empresa]


def preencher_mdfe(pagina, d, c):
    print("Preenchendo o MDF-e...", flush=True)
    gw.ir(pagina, f"{GW}/cadmanifesto?acao=iniciar")
    pagina.locator("#serieMdfe").wait_for(timeout=40000)
    pagina.wait_for_timeout(2500)
    pagina.evaluate("id => { setTimeout(() => carregarCTeManifestoAjax(id, 'localiza', '', false), 0); }", c["id"])
    gw.esperar(pagina, lambda: ctes_da_tela(pagina) == [c["id"]] and valor_de(pagina, "carretaPlaca").strip(), 40, "a escolha do CT-e no manifesto")
    pagina.wait_for_timeout(2500)
    gw.por(pagina, "serieMdfe", SERIES_MDFE[d["empresa"]])
    pagina.wait_for_timeout(2500)  # o GW busca o proximo numero da serie
    por_js(pagina, "motoristaLiberacao", "OK")  # fica travado na tela; o GW libera ao salvar
    gw.por(pagina, "obs", " ".join(d["obs"]))
    # vazios fazem a SEFAZ negar (215, xProd)
    if not valor_de(pagina, "produto_predominante").strip():
        por_js(pagina, "produto_predominante", d["notas"][0]["conteudo"])
    if len(so_digitos(valor_de(pagina, "codigo_ncm"))) != 8:
        por_js(pagina, "codigo_ncm", d["notas"][0]["ncm"])
    pagina.locator("#tdAbaInfPag").click()
    v = pagina.locator("#vlContratoInfPag")
    v.fill("")
    v.press_sequentially(str(int(Decimal(d["frete"]) * 100)), delay=60)  # a mascara do GW poe ponto e virgula
    v.press("Tab")
    pagina.locator("#isCargaAltoDesempenho").check()
    pagina.wait_for_timeout(800)


def por_js(pagina, campo, texto):
    pagina.evaluate("([c, v]) => { const e = document.getElementById(c); e.value = v; e.dispatchEvent(new Event('change', {bubbles: true})); }", [campo, texto])


def ctes_da_tela(pagina):
    return pagina.evaluate(r"() => [...document.querySelectorAll('input')].filter(e => /^idCTe_\d+$/.test(e.id) && +e.value > 0).map(e => e.value)")


def conferir_mdfe(pagina, d, c):
    erros = []

    def igual(oque, tela, certo):
        if tela != certo:
            erros.append(f"{oque}: está {tela or 'vazio'}, deveria ser {certo}")

    v = lambda campo: valor_de(pagina, campo).strip()
    igual("CT-e do manifesto", ctes_da_tela(pagina), [c["id"]])
    igual("Série do MDF-e", v("serieMdfe"), SERIES_MDFE[d["empresa"]])
    if so_digitos(v("nmanifesto")).lstrip("0") == "1":
        erros.append("Número do MDF-e: está 1, sinal de série errada")
    igual("Liberação", v("motoristaLiberacao"), "OK")
    igual("OBS", " ".join(v("obs").split()), " ".join(d["obs"]))
    igual("Carreta", v("carretaPlaca"), d["placa"])
    if d.get("cavalo"):
        igual("Veículo", v("veiculoPlaca"), d["cavalo"])
    if d.get("motorista_gw"):
        igual("Motorista", v("nomeMotorista"), d["motorista_gw"])
    igual("Valor do frete", dinheiro(v("vlContratoInfPag")), Decimal(d["frete"]))
    igual("Carga de Alto Desempenho marcada", pagina.locator("#isCargaAltoDesempenho").is_checked(), True)
    if not v("produto_predominante"):
        erros.append("Produto predominante: está vazio, e assim a SEFAZ nega")
    if len(so_digitos(v("codigo_ncm"))) != 8:
        erros.append("NCM: está vazio ou incompleto, e assim a SEFAZ nega")
    return erros


PREENCHER = 4  # vezes que o manifesto e preenchido quando a tela do GW nao traz a rota que existe


def preencher_com_rota(ctx, pagina, d, c, base, avisos):
    """Preenche o manifesto. Sem rota para o destino, resolve e preenche de novo, para o GW ja trazer a rota."""
    falhas = 0
    while True:
        preencher_mdfe(pagina, d, c)
        t = rota.da_tela(pagina)
        try:
            if not t["rota"] and rota.resolver(ctx, pagina, d, t, base, avisos):
                t = rota.da_tela(pagina)
        except rota.NaoCarregou:
            falhas += 1
            if falhas >= PREENCHER:
                raise
            print(f"O GW não trouxe a rota no manifesto. Preenchendo de novo ({falhas + 1} de {PREENCHER}).", flush=True)
            continue
        if t["rota"]:
            d["rota_gw"] = f"{t['rota']} (destino {t['destino']}/{t['uf_destino']})"
            print(f"Rota: {d['rota_gw']}", flush=True)
            return


def salvar_mdfe(ctx, pagina, d, c, base, avisos):
    from playwright.sync_api import Error
    serie_mdfe(ctx, d["empresa"])
    for vez in (1, 2):  # ate aqui nada foi salvo: se nao bater, refaz uma vez do zero
        avisos.comecar()
        try:
            preencher_com_rota(ctx, pagina, d, c, base, avisos)
            erros = conferir_mdfe(pagina, d, c)
        except rota.SemRota:
            raise
        except (Problema, Error) as e:
            if pagina.is_closed():
                raise
            erros = [str(e).splitlines()[0]]
            if isinstance(e, Error):  # o texto em ingles fica so no log
                print(f"Erro do navegador: {erros[0]}", flush=True)
                erros = ["o GW não respondeu durante o preenchimento"]
        if not erros:
            break
        if vez == 1:
            print(f"O MDF-e não bateu na primeira vez ({'; '.join(erros[:3])}). Vou refazer.", flush=True)
    if erros:
        raise Problema("o MDF-e NÃO foi salvo, porque não bateu: " + "; ".join(erros)
                       + ". Corrija e clique em Salvar no GW; depois clique de novo em Emitir que eu sigo para o CIOT")
    # sem pergunta (pedido do usuario em 11/12/2026): o conferir_mdfe acima e que decide
    print(f"MDF-e: rota {d.get('rota_gw', '')}, motorista {d.get('motorista_gw') or d['motorista']}, placas {d.get('cavalo') or '-'} e {d['placa']}, frete {d['frete']}", flush=True)
    print("Salvando o MDF-e...", flush=True)
    avisos.comecar()
    anotar(base, d["numero"], etapa="mdfe", pedido=True)
    clicar(pagina.locator("#salvar"))
    m = acompanhar(pagina, avisos, lambda: procurar_manifesto(ctx, d, c), 120)
    if not m:
        raise Problema("não vi o MDF-e aparecer na Consulta de Manifesto." + recusa(avisos))
    return m


# ------------------------------------------- antes do CIOT: manifesto aberto da mesma placa
def abertos_da_placa(ctx, placas, menos, dias=30, so=None, textos=None):
    """MDF-es confirmados e ainda nao encerrados com uma destas placas: {id: (numero, data da lista)}.
    A placa nao pode ter dois manifestos confirmados ao mesmo tempo (regra do usuario e da SEFAZ)."""
    abertos, hoje = {}, date.today()
    janelas = [so] if so else [(hoje - timedelta(days=n + 2), hoje - timedelta(days=n)) for n in range(0, dias, 3)]
    for de, ate in janelas:  # curtas: a lista do GW mostra no maximo 50
        p = Leitor(buscar(ctx, lista_mdfe("C", de, ate), "formulario"))
        linhas = p.linhas("mdfe_")
        if len(linhas) >= 50:
            raise Problema(f"há mais de 50 MDF-es entre {dia(de)} e {dia(ate)}: confira à mão se a placa tem manifesto aberto")
        for i, texto in linhas:
            idm = p.campos[f"mdfe_{i}"]
            if idm != menos and any(x in texto for x in placas) and not re.search(r"Encerramento de MDF-e homologado", texto, re.I):
                numero = re.search(r"\b(\d{6})\b", texto)
                abertos[idm] = (numero[1] if numero else idm, de, ate)
                if textos is not None:
                    textos[idm] = texto
    return abertos


SIM = re.compile(r"^\s*Sim\s*$", re.I)


def botao_sim(ctx):
    """O 'Sim' visivel de uma janelinha do GW e o texto dela, em qualquer pagina aberta."""
    for pg in ctx.pages:
        for q in pg.frames:
            for b in q.get_by_role("button", name=SIM).all():
                if b.is_visible():
                    texto = b.evaluate("""b => { let e = b; while (e.parentElement && e.parentElement !== document.body && !/encerr|tem certeza/i.test(e.innerText || '')) e = e.parentElement; return e.innerText || ''; }""")
                    return b, " ".join(texto.split())
    return None, ""


def clicar_encerrar(ctx, pagina, idm, avisos):
    """Encerrar Manifesto -> Sim -> Sim (passo a passo do usuario). So confirma janelinha que fale em encerrar;
    a segunda pode ser so "Tem certeza?" (tela real, 10/12/2026), e so vale logo depois da primeira."""
    from playwright.sync_api import Error
    avisos.comecar()
    achou = pagina.evaluate(r"""id => {
        const caixas = [...document.querySelectorAll('input')].filter(e => /^mdfe_\d+$/.test(e.id));
        const i = caixas.findIndex(e => e.value === id);
        if (i < 0) return false;
        const depois = (a, b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
        const links = [...document.querySelectorAll('td *, td')].filter(e => /^\s*Encerrar\s+Manifesto\s*$/i.test(e.textContent)
            && depois(caixas[i], e) && (!caixas[i + 1] || depois(e, caixas[i + 1])));
        if (!links.length) return false;
        setTimeout(() => links[links.length - 1].click(), 0);  // o mais de dentro
        return true;
    }""", idm)
    if not achou:
        return
    cliques, fim = 0, time.time() + 30
    while cliques < 2 and time.time() < fim:
        pagina.wait_for_timeout(1000)
        try:
            b, texto = botao_sim(ctx)
            if b and (re.search(r"encerr", texto, re.I) or cliques and re.fullmatch(r"\W*Tem certeza\W*(N[ãa]o)?\W*(Sim)?\W*", texto, re.I)):
                print(f"  GW: {texto[:200]} -> Sim", flush=True)
                clicar(b)
                cliques += 1
                pagina.wait_for_timeout(1500)
        except Error:
            if pagina.is_closed():
                raise  # a janelinha fechou enquanto era lida: olha de novo


def encerrar_anteriores(ctx, pagina, d, m, base, avisos):
    """Antes do CIOT a placa tem que estar livre. Encerra sem perguntar (pedido do usuario em 11/12/2026) e so segue vendo encerrado."""
    placas, tentados = [x for x in (d["placa"], d.get("cavalo")) if x], set()
    while True:
        print(f"Vendo se há manifesto aberto de {' e '.join(placas)}...", flush=True)
        abertos = abertos_da_placa(ctx, placas, m["id"])
        if not abertos:
            return
        idm, (numero, de, ate) = next(iter(abertos.items()))
        gw.ir(pagina, GW + lista_mdfe("C", de, ate))
        pagina.wait_for_timeout(1500)
        if idm not in tentados:
            tentados.add(idm)
            print(f"A placa ainda tem o MDF-e {numero} aberto. Encerrando o MDF-e {numero}...", flush=True)
            clicar_encerrar(ctx, pagina, idm, avisos)
            if acompanhar(pagina, avisos, lambda: idm not in abertos_da_placa(ctx, placas, m["id"], so=(de, ate)), 60):
                print(f"MDF-e {numero} encerrado.", flush=True)
            continue
        avisos.emitindo = avisos.automatico = False  # nao deu sozinho: as janelas ficam para a pessoa
        if gw.perguntar(f"Não vi o MDF-e {numero} ficar encerrado.{recusa(avisos)} Encerre na janela do GW (link Encerrar Manifesto).",
                        ["Já encerrei, pode continuar", "Parar aqui"]):
            raise Problema(f"falta encerrar o MDF-e {numero} da mesma placa. O CIOT não foi gerado")

# --------------------------------------------------------------- passo 4: CIOT
# O calendario do GW (datebox) guarda a data num campo escondido: escrever em #dataDe nao muda a pesquisa (visto em 10/12/2026).
FILTRAR = """([de, ate]) => {
    jQuery('#select-abrev option[value=data_saida]').prop('selected', true);
    try { jQuery('#select-abrev').selectmenu('refresh'); } catch (e) {}
    for (const [campo, data] of [['#dataDe', de], ['#dataAte', ate]]) jQuery(campo).datebox({disabled: false}).datebox('setValue', data);
    const limite = document.getElementById('select-limite');
    if (limite) limite.value = [...limite.options].map(o => o.value).filter(v => +v).sort((a, b) => b - a)[0] || limite.value;
    // um motorista, veiculo ou numero que ficou da ultima pesquisa esconderia o manifesto
    for (const c of ['inpSelectVal', 'inptMotorista', 'inptVeiculo', 'inptCarreta', 'inptRota']) try { removerValorInput(c); } catch (e) {}
    return [jQuery('#dataDe').datebox('getValue'), jQuery('#dataAte').datebox('getValue')];
}"""


def linha_na_consulta(pagina, m):
    """Abre a Consulta de Manifesto e devolve a linha do manifesto. A tela abre com a ultima pesquisa feita:
    se ele nao estiver nela, pesquisa pela data de hoje e, por ultimo, pelos ultimos 5 dias."""
    from playwright.sync_api import Error
    achar = r"id => { const e = [...document.querySelectorAll('input')].find(e => /^hi_row_id_\d+$/.test(e.id) && e.value === id); return e ? e.id.split('_').pop() : ''; }"

    def procurar():
        try:
            return pagina.evaluate(achar, m["id"])
        except Error:
            if pagina.is_closed():
                raise
            return ""  # a pagina estava trocando

    gw.ir(pagina, GW + CONSULTA)
    hoje, problema = date.today(), ""
    for de in (None, hoje, hoje - timedelta(days=5)):
        if de:
            print(f"Pesquisando o manifesto de {dia(de)} a {dia(hoje)}...", flush=True)
            try:
                pagina.wait_for_timeout(1500)  # o GW ainda esta pondo a ultima pesquisa na tela
                ficou = pagina.evaluate(FILTRAR, [dia(de), dia(hoje)])
                if ficou != [dia(de), dia(hoje)]:
                    raise Problema(f"a data do filtro ficou {ficou}")
                with pagina.expect_navigation(timeout=60000):
                    clicar(pagina.locator("#search"))
            except (Problema, Error) as e:
                if pagina.is_closed():
                    raise
                problema = f" ({str(e).splitlines()[0]})"
                gw.ir(pagina, GW + CONSULTA)
                continue
        try:
            return int(gw.esperar(pagina, procurar, 10 if de else 6, "a Consulta de Manifesto"))
        except Problema:
            pass
    raise Problema(f"não achei o MDF-e {m.get('numero', '')} na Consulta de Manifesto, nem pela data de hoje{problema}. O CIOT não foi pedido")


def acao_ciot(pagina, linha, acao, avisos):
    """Gerar ou consultar o CIOT de UM manifesto. Devolve a resposta que o GW mostra."""
    avisos.comecar()
    pagina.evaluate("([i, a]) => { setTimeout(() => gerarCiotFrotaPropria(i, a), 0); }", [linha, acao])
    gw.esperar(pagina, lambda: avisos.emissao, 120, "o CIOT")
    return avisos.emissao[-1]


def consultar_ciot(ctx, pagina, linha, d, c, avisos, vezes=5):
    """Consulta ate o numero estar no manifesto. Devolve (manifesto, ultima resposta)."""
    for _ in range(vezes):
        pagina.wait_for_timeout(8000)
        resposta = acao_ciot(pagina, linha, "consultar", avisos)
        pagina.wait_for_timeout(1500)
        m = procurar_manifesto(ctx, d, c)
        if m and tem_ciot(m):
            break
    return m, resposta


def fazer_ciot(ctx, pagina, d, c, m, base, avisos):
    """Gerar -> esperar -> consultar a resposta. So devolve o manifesto se o CIOT estiver nele."""
    numero, antes = d["numero"], ler(base, d["numero"])
    linha = linha_na_consulta(pagina, m)
    pedido = antes.get("etapa") == "ciot" and antes.get("pedido")
    resposta = ""
    if pedido or tem_ciot(m):
        print("Consultando o CIOT...", flush=True)
        m, resposta = consultar_ciot(ctx, pagina, linha, d, c, avisos, 1)
        if not tem_ciot(m):
            incerto(base, numero, "gerar o CIOT")
    if not tem_ciot(m):
        encerrar_anteriores(ctx, pagina, d, m, base, avisos)
        linha = linha_na_consulta(pagina, m)
        print("Gerando o CIOT...", flush=True)
        anotar(base, numero, etapa="ciot", pedido=True)
        acao_ciot(pagina, linha, "gerar", avisos)
        print("Consultando a resposta do CIOT...", flush=True)
        m, resposta = consultar_ciot(ctx, pagina, linha, d, c, avisos)
    if not m or not tem_ciot(m):
        raise Problema(f"o CIOT não apareceu no manifesto, então o MDF-e NÃO foi transmitido. O GW respondeu: {resposta}")
    if re.search(r"erro|rejei|inv[aá]lid|falh|cancelad|n[aã]o ", resposta, re.I):
        if gw.perguntar(f"O CIOT {m['ciot']} está no manifesto, mas a consulta respondeu: {resposta}\nPosso transmitir o MDF-e assim?", ["Sim, o CIOT está certo", "Não, parar aqui"]):
            raise Problema("confira o CIOT na Consulta de Manifesto. O MDF-e NÃO foi transmitido")
    return m

def tem_ciot(m):
    return bool(re.fullmatch(r"\d{12}", m.get("ciot", "")))


# --------------------------------------------------------------- passo 5: transmitir o MDF-e
def lista_mdfe(status, de=None, ate=None):
    return (f"/MDFeControlador?acao=listarMDFe&campoConsulta=m.dt_emissao&valorConsulta=&operadorConsulta=10&dtInicial={dia(de or date.today() - timedelta(days=5))}"
            f"&dtFinal={dia(ate or date.today())}&status={status}&statusMDFe=T&limiteResultados=50&filial=0&numeroPedido=&serie=")


def transmitir_mdfe(ctx, pagina, d, c, m, base, avisos):
    ainda_vale(base, d["numero"], d["empresa"])
    print(f"Transmitindo o MDF-e (CIOT {m['ciot']})...", flush=True)
    gw.ir(pagina, GW + lista_mdfe("P"))
    caixas = pagina.locator(f"input[id^=mdfe_][value='{m['id']}']")
    gw.esperar(pagina, lambda: caixas.count() == 1 and pagina.locator("#botaoEnviar").count() == 1, 30, "a lista de MDF-e pendentes")
    caixas.check()
    marcados = pagina.evaluate(r"() => [...document.querySelectorAll('input:checked')].filter(e => /^mdfe_\d+$/.test(e.id)).map(e => e.value)")
    if marcados != [m["id"]]:
        raise Problema("a lista de MDF-e ficou com outro manifesto marcado, então não transmiti")
    avisos.comecar()
    anotar(base, d["numero"], etapa="transmitir", pedido=True, fiz_mdfe=True)
    clicar(pagina.locator("#botaoEnviar"))

    def olhar():
        x = procurar_manifesto(ctx, d, c, "CN") and procurar_manifesto(ctx, d, c)
        return x if x and x["status"] in "CN" else None

    return acompanhar(pagina, avisos, olhar) or procurar_manifesto(ctx, d, c) or m


# ------------------------------------------------------------------ tudo
def guardar_abertos(ctx, empresa, menos, base, dias=30):
    """Uma vez por dia, com o GW ja aberto: anota os MDF-es da frota ainda abertos, para a Central avisar (avisos.py). So le. Nunca atrapalha a emissao."""
    import csv
    import json
    arq = base / "Programa" / "mdfe_abertos.json"
    try:
        tudo, hoje = vigia.ler_json(arq, {}), date.today()
        if tudo.get(empresa, {}).get("visto", "") >= hoje.isoformat():
            return
        with open(vigia.cadastro(base, "placas.csv"), encoding="utf-8-sig", newline="") as f:
            frota = {l["placa"].strip().upper() for l in csv.DictReader(f, delimiter=";") if l["empresa"] == empresa}
        abertos = [{k: m[k] for k in ("placa", "numero", "data")} for m in abertos_da_frota(ctx, frota, menos, dias)]
        vigia.gravar(arq, json.dumps({**tudo, empresa: {"visto": hoje.isoformat(), "abertos": abertos}}, ensure_ascii=False, indent=1))
    except Exception:
        pass


def abertos_da_frota(ctx, frota, menos="", dias=30):
    """MDF-es ainda abertos destas placas, do mais antigo ao mais novo: [{placa, numero, data, id, de, ate}]. So le."""
    textos, abertos = {}, []
    for idm, (numero, de, ate) in abertos_da_placa(ctx, sorted(frota), menos, dias, textos=textos).items():
        datas = [f"{a}-{m}-{x}" for x, m, a in re.findall(r"\b(\d\d)/(\d\d)/(\d{4})\b", textos[idm])]
        data = next((x for x in datas if de.isoformat() <= x <= ate.isoformat()), ate.isoformat())
        abertos.append({"placa": next(x for x in sorted(frota) if x in textos[idm]), "numero": numero.lstrip("0"), "data": data, "id": idm, "de": de, "ate": ate})
    return sorted(abertos, key=lambda x: x["data"])


def depois_do_cte(ctx, pagina, d, c, base, avisos):
    """Com o CT-e autorizado: DACTE, MDF-e, CIOT e transmissao. Cada passo e pulado se ja estiver feito no GW."""
    numero = d["numero"]
    c = insistir_cte(ctx, pagina, d, c, base, avisos)
    gw.tempo.passo("CT-e na SEFAZ")
    aceitar_cte(c, avisos)
    antes = ler(base, numero)
    if antes.get("etapa") == "cte":
        antes = anotar(base, numero, etapa="mdfe", pedido=False, cte=str(int(c["numero"])), cte_em=daqui_a(0))
    elif not antes.get("cte"):  # CT-e ja autorizado achado no GW (15/12/2026: a 0000 reaproveitou o 3026 da 0000 cancelada, sem anotar, e o WhatsApp nao achou o PDF)
        antes = anotar(base, numero, cte=str(int(c["numero"])), cte_em=antes.get("cte_em") or daqui_a(0))
    print(f"CT-e {int(c['numero'])} AUTORIZADO.", flush=True)
    sem_pdf = ""
    try:
        print(f"DACTE salvo em {baixar_dacte(ctx, d, c, base)}", flush=True)
    except Exception as e:  # o PDF nao pode impedir o MDF-e
        sem_pdf = f"Não consegui baixar o DACTE ({str(e).splitlines()[0]}): baixe pelo GW."
        print(sem_pdf, flush=True)

    gw.tempo.passo("DACTE")
    m = procurar_manifesto(ctx, d, c)
    if not m:
        if antes.get("etapa") not in (None, "mdfe") or antes.get("pedido"):
            incerto(base, numero, "salvar o MDF-e")
        m = salvar_mdfe(ctx, pagina, d, c, base, avisos)
        gw.tempo.passo("salvar MDF-e")
    if m["status"] == "P":
        if ler(base, numero).get("etapa") not in ("ciot", "transmitir"):
            anotar(base, numero, etapa="ciot", pedido=False)
        if ler(base, numero)["etapa"] == "ciot" or not tem_ciot(m):
            m = fazer_ciot(ctx, pagina, d, c, m, base, avisos)
            anotar(base, numero, etapa="transmitir", pedido=False, ciot=m["ciot"])
            gw.tempo.passo("CIOT")
        if ler(base, numero).get("pedido"):
            incerto(base, numero, "transmitir o MDF-e")
        m = transmitir_mdfe(ctx, pagina, d, c, m, base, avisos)
    gw.tempo.passo("MDF-e na SEFAZ")
    s = m["status"]
    if s == "N":
        raise Problema(f"a SEFAZ NEGOU o MDF-e: {m['motivo'] or 'veja o motivo na tela de MDF-e'}. Corrija e transmita no GW")
    if s != "C":
        raise Problema("o MDF-e foi enviado, mas ainda não vi a confirmação. Olhe na tela de MDF-e antes de enviar outra vez." + recusa(avisos))
    try:
        print(f"MDF-e salvo em {baixar_damdfe(ctx, d, m, base)}", flush=True)
    except Exception as e:
        sem_pdf = (sem_pdf + f" Não consegui baixar o PDF do MDF-e ({str(e).splitlines()[0]}): baixe pelo GW.").strip()
    anotar(base, numero, etapa="pronto", pedido=False, ciot=m.get("ciot", ""), mdfe=m["numero"], mdfe_em=daqui_a(0), aviso=sem_pdf)
    guardar_abertos(ctx, d["empresa"], m["id"], base)
    return m, sem_pdf
