"""A rota do MDF-e. O GW escolhe sozinho quando existe uma so para as duas cidades; se nao existe, o programa cadastra
(passo a passo do usuario em 10/12/2026): nome ORIGEM X LOJA, as cidades do manifesto e o Km Total da tabela de frete."""
import json
import re
import time
import unicodedata

import conversa
import emitir
import gw
import vigia
from gw import Problema


class SemRota(Problema):
    """Parou por causa da rota: nao adianta refazer o manifesto."""


LER = r"""() => { const v = c => (document.getElementById(c) || {value: ''}).value.trim(), r = document.getElementById('rota');
    const o = r && +r.value > 0 && r.selectedOptions[0];
    return {rota: o ? o.text.trim() : '', origem: v('cidadeOrigem'), uf_origem: v('ufOrigem'), origem_id: v('cidadeOrigemId'),
            destino: v('cid_destino'), uf_destino: v('uf_destino'), destino_id: v('idcidadedestino')}; }"""


def da_tela(pagina):
    """Espera o GW escolher a rota no manifesto e devolve o que esta na tela."""
    try:
        gw.esperar(pagina, lambda: pagina.evaluate(LER)["rota"], 8, "a rota")
    except Problema:
        pass
    return pagina.evaluate(LER)


def cadastradas(ctx, t):
    """[(id, nome)] das rotas que o GW tem entre os dois ESTADOS (nao so entre as duas cidades: 24 em 22/12/2026, nenhuma do destino).
    E a mesma consulta que a tela do manifesto faz. Lista cheia nao quer dizer que a rota da carga existe: quem diz e o nome."""
    if not all(t[c].isdigit() and int(t[c]) for c in ("origem_id", "destino_id")):
        raise SemRota("o manifesto ficou sem a cidade de origem ou de destino. O MDF-e não foi salvo")
    r = emitir.buscar(ctx, f"/cadrota.jsp?acao=carregarRotasOrigemDestinoAjax&origem_id={t['origem_id']}&destino_id={t['destino_id']}"
                      f"&uf_origem={t['uf_origem']}&uf_destino={t['uf_destino']}", "[")
    try:
        return [(str(x["id"]), x["descricao"].strip()) for x in json.loads(r)]
    except (ValueError, KeyError, TypeError):
        raise SemRota("o GW não respondeu quais rotas existem. O MDF-e não foi salvo")


def da_tabela(base, d, origem):
    """(nome da loja, km) da ultima loja da carga na tabela de frete, ou None. Quem grava o arquivo e o conferir.ps1."""
    lojas = vigia.ler_json(base / "Programa" / "lojas_km.json", {})
    x = lojas.get(f"{origem.split()[0].upper()}|{gw.ultima_loja(d)[0]}") if origem else None
    return (x["nome"].strip().upper(), int(x["km"])) if x and x.get("nome") and int(x.get("km") or 0) > 0 else None


def simples(texto):
    """'São Lourenço-PE' -> 'SAO LOURENCO': para comparar nomes de rota e de cidade."""
    t = unicodedata.normalize("NFKD", texto.upper()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", re.sub(r"-[A-Z]{2}\s*$", "", t.strip()))).strip()


CORTE = 20  # a tabela de frete corta o nome da loja em 20 letras


def cortado(a, b, minimo=CORTE):
    """Um nome e o outro parado no meio de uma palavra? 'CIDADE DOS EXEMPLOS G' e 'CIDADE DOS EXEMPLOS GRANDES' sim; 'CIDADE' nao (palavra inteira)."""
    curto, longo = sorted((a, b), key=len)
    return minimo <= len(curto) < len(longo) and longo.startswith(curto) and longo[len(curto)] != " " and curto[-1] != " "


def pelo_nome(ha, t, loja=None):
    """A consulta do GW devolve todas as rotas, nao so as das duas cidades (32 em 11/12/2026, para Moreno-Recife).
    Escolhe a de nome ORIGEM X DESTINO ou, sem ela, ORIGEM X <loja da tabela>; sem nenhuma, a que so difere pelo corte do nome. So vale se for uma so."""
    inicio, alvos = f"{simples(t['origem'])} X ", [simples(x) for x in (t["destino"], loja) if x]
    nomes = [(r, simples(r[1])) for r in ha]
    iguais = [[r for r, n in nomes if n == inicio + alvo] for alvo in alvos]
    for certas in iguais:
        if len(certas) == 1:
            return certas[0]
    if any(iguais):
        return None
    certas = [r for r, n in nomes if n.startswith(inicio) and any(cortado(n[len(inicio):], alvo) for alvo in alvos)]
    return certas[0] if len(certas) == 1 else None


def parecidas(ha, t, loja=None):
    """As rotas que podem ser a da carga: falam do destino ou da loja, ou tem o nome cortado de um deles. Com alguma, nao se cria: pergunta."""
    alvos = [simples(x) for x in (t["destino"], loja) if x]
    return [r for r in ha if any(a in simples(r[1]) or cortado(simples(r[1]).split(" X ")[-1], a, 4) for a in alvos)]


def nova(ha, antes, nome):
    """A rota que acabou de ser criada: nao estava na lista e tem o nome pedido, inteiro ou cortado pelo GW. Outra rota nova nao vale."""
    alvo, novas = simples(nome), [(r, simples(r[1])) for r in ha if r[0] not in antes]
    certas = [r for r, n in novas if n == alvo]
    if not certas:
        certas = [r for r, n in novas if " X " in n and len(n.split(" X ", 1)[1]) >= 4 and alvo.startswith(n)]
    return certas[0] if len(certas) == 1 else None


def perguntar(texto, opcoes):
    """Pergunta mesmo na emissao que comecou sozinha (pedido do usuario em 11/12/2026: so tirar quando ele vir uma rota criada e pedir)."""
    return gw.digitar(texto, opcoes, True) if conversa.AUTO else gw.perguntar(texto, opcoes)


def criar(ctx, t, nome, km, loja, d, base, avisos):
    """Cadastra a rota numa aba a parte e so volta depois de ve-la no GW. Devolve (id, nome), ou None se surgiu uma parecida e a pessoa precisa escolher."""
    print(f"Criando a rota {nome}...", flush=True)
    certo = {"descricao_1": nome, "cidadeOrigemId_1": t["origem_id"], "cidadeOrigem_1": t["origem"], "ufOrigem_1": t["uf_origem"],
             "cidadeDestinoId_1": t["destino_id"], "cidadeDestino_1": t["destino"], "ufDestino_1": t["uf_destino"], "distancia_1": str(km)}
    aba = ctx.new_page()
    try:
        gw.ir(aba, f"{gw.GW}/cadrota.jsp?acao=iniciar")
        aba.locator("#descricao_1").wait_for(timeout=30000)
        aba.wait_for_timeout(1000)
        # as cidades vao com o codigo que ja esta no manifesto: e o que os 3 pontinhos gravam, sem risco de cidade com nome igual
        aba.evaluate("c => { for (const [k, v] of Object.entries(c)) if (/^cidade|^uf/.test(k)) document.getElementById(k).value = v; }", certo)
        gw.por(aba, "descricao_1", nome)
        gw.por(aba, "distancia_1", km)
        ruins = [c for c, v in certo.items() if gw.valor_de(aba, c).strip() != v]
        if "descricao_1" in ruins:  # o campo pode ter limite de letras: o nome cortado serve, a rota e reconhecida por ser nova
            ficou, limite = gw.valor_de(aba, "descricao_1"), int(aba.locator("#descricao_1").get_attribute("maxlength") or 0)
            if limite and len(ficou) == limite and nome.startswith(ficou) and len(ficou) >= len(f"{t['origem']} X ") + 4:
                ruins.remove("descricao_1")
        marcadas = all(aba.locator(f"#{c}_1").is_checked() for c in ("chkTransferencia", "chkAtiva"))
        if ruins or not marcadas or gw.valor_de(aba, "maxRota") != "1" or gw.valor_de(aba, "tipoRota_1") != "c":
            raise SemRota(f"a tela de cadastro da rota não ficou como devia ({', '.join(ruins) or 'caixinhas'}). Nada foi salvo")
        antes = cadastradas(ctx, t)
        ja = pelo_nome(antes, t, loja)
        if ja or parecidas(antes, t, loja):  # alguem cadastrou enquanto isso
            print(f"A rota {ja[1]} já foi cadastrada." if ja else "Surgiu uma rota parecida no GW. Nada foi criado.", flush=True)
            return ja
        ids = {r[0] for r in antes}

        def apareceu():
            try:
                return nova(cadastradas(ctx, t), ids, nome)
            except SemRota:
                return None  # resposta estranha depois de salvar: olha de novo

        avisos.comecar()
        d["_rota_enviada"] = nome
        emitir.anotar(base, d["numero"], rota_enviada=nome)  # antes do clique: se parar no meio, nao cria outra sem perguntar
        emitir.clicar(aba.locator("#gravar"))
        feita = emitir.acompanhar(aba, avisos, apareceu, 45)
        if not feita:
            raise SemRota(nao_apareceu(nome) + emitir.recusa(avisos))
        emitir.anotar(base, d["numero"], rota_enviada="")
        print(f"Rota {feita[1]} criada ({km} km).", flush=True)
        return feita
    finally:
        if not aba.is_closed():
            aba.close()


def nao_apareceu(nome):
    return f"a rota {nome} foi enviada ao GW, mas não apareceu. Confira em Cadastros > Operacional > Rotas. O MDF-e não foi salvo."


class NaoCarregou(SemRota):
    """Falha tecnica: a rota existe no GW, mas a tela do manifesto nao a trouxe. Nada foi salvo; vale preencher de novo (emitir.preencher_com_rota)."""

    def __init__(self):
        super().__init__("o GW não carregou a rota do MDF-e. O MDF-e não foi salvo. Clique em Continuar emissão")


CAMPO = r"""() => { const r = document.getElementById('rota'); if (!r) return null;
    return {opcoes: [...r.options].map(o => [o.value, o.text.trim()]), travado: r.matches(':disabled'),
            visivel: r.getClientRects().length > 0 && getComputedStyle(r).visibility !== 'hidden'}; }"""
# as funcoes da propria tela que fazem a consulta das rotas: [nome, quantos dados pedem]
FUNCOES = r"""() => Object.getOwnPropertyNames(window).flatMap(k => { try { const f = window[k];
    return typeof f === 'function' && Function.prototype.toString.call(f).includes('carregarRotasOrigemDestino') ? [[k, f.length]] : []; } catch (e) { return []; } })"""
ESPERA_ROTA = 12  # segundos esperando a opcao aparecer no campo; na metade, chama a funcao da propria tela


def na_lista(campo, rota):
    """O valor da opcao desta rota que o GW trouxe no campo (pelo codigo ou, sem ele, pelo nome), ou None."""
    opcoes = campo["opcoes"] if campo else []
    nomes = [v for v, texto in opcoes if simples(texto) == simples(rota[1])]
    return rota[0] if any(v == rota[0] for v, _ in opcoes) else nomes[0] if len(nomes) == 1 else None


def escolher(pagina, rota):
    """Escolhe a rota no manifesto, so entre as opcoes que o GW trouxe. Sem a opcao, anota no log como o campo estava e levanta NaoCarregou.
    (22/12/2026: nas cargas 117691, 117788, 118305 e 118349 o select_option esperou 30 segundos e falhou, 6 de 6.)"""
    from playwright.sync_api import Error
    inicio, funcoes = time.time(), None
    while True:
        if pagina.evaluate(LER)["rota"]:
            return  # o proprio GW escolheu enquanto isso
        campo = pagina.evaluate(CAMPO)
        valor = na_lista(campo, rota)
        if valor and not campo["travado"]:
            if not campo["visivel"]:
                print("O campo da rota está escondido na tela do GW: escolhendo a opção direto nele.", flush=True)
            # sem o select_option: ele so funciona com o campo a vista
            pagina.evaluate("v => { const r = document.getElementById('rota'); r.value = v; r.dispatchEvent(new Event('change', {bubbles: true})); }", valor)
            pagina.wait_for_timeout(2000)  # o GW busca os percursos da rota
            if pagina.evaluate(LER)["rota"]:
                return
        if time.time() - inicio >= ESPERA_ROTA:
            break
        if funcoes is None and time.time() - inicio >= ESPERA_ROTA / 2:
            funcoes = pagina.evaluate(FUNCOES)
            for nome in [n for n, dados in funcoes if not dados][:1]:  # so a que nao pede dados: as outras nao da para saber o que passar
                print(f"Pedindo as rotas de novo ao GW ({nome}).", flush=True)
                try:
                    pagina.evaluate("n => { window[n](); }", nome)
                except Error as e:
                    print(f"  {str(e).splitlines()[0]}", flush=True)
        pagina.wait_for_timeout(1000)
    if campo:
        estado = (f"{len(campo['opcoes'])} opções ({', '.join(f'{v}={t}' for v, t in campo['opcoes'][:6])}), {'travado' if campo['travado'] else 'liberado'}, "
                  f"{'visível' if campo['visivel'] else 'escondido'}, a rota {rota[0]}={rota[1]} {'está' if valor else 'não está'} entre elas")
    else:
        estado = "não existe na tela"
    print(f"Diagnóstico do campo da rota: {estado}. Funções da tela: {', '.join(f'{n}({q})' for n, q in funcoes or []) or 'nenhuma'}.", flush=True)
    raise NaoCarregou()


def resolver(ctx, pagina, d, t, base, avisos):
    """O manifesto ficou sem rota. Deixa uma escolhida (True) ou uma cadastrada, e o manifesto tem que ser preenchido de novo (False)."""
    origem, destino = f"{t['origem']}/{t['uf_origem']}", f"{t['destino']}/{t['uf_destino']}"
    if d.get("_rota_certa"):  # ja sabe qual e (criada agora, ou escolhida num preenchimento anterior), e o GW nao a trouxe escolhida
        print(f"Escolhendo a rota {d['_rota_certa'][1]}", flush=True)
        escolher(pagina, d["_rota_certa"])
        return True
    ha = cadastradas(ctx, t)
    tabela = da_tabela(base, d, t["origem"])
    loja = tabela[0] if tabela else None
    escolhida = pelo_nome(ha, t, loja)
    if escolhida:
        print(f"Rota escolhida pelo nome: {escolhida[1]}", flush=True)
        d["_rota_certa"] = escolhida
        escolher(pagina, escolhida)
        return True
    if d.get("_rota_enviada"):  # ja mandou salvar nesta emissao: nunca manda outra
        raise SemRota(nao_apareceu(d["_rota_enviada"]))
    perto = parecidas(ha, t, loja)
    if perto and len(ha) == 1 and not d.get("_rota"):
        d["_rota"] = 1  # so ha uma: preenche de novo, para o GW traze-la
        return False
    if perto or ha and d.get("_cadastrou"):
        if len(perto) > 1:
            texto = f"há mais de uma rota que pode ser a de {destino}"
        elif perto:
            texto = f"a rota {perto[0][1]} pode ser a de {destino}"
        else:
            texto = f"nenhuma rota do GW tem o nome de {destino}"
        if conversa.AUTO:
            raise SemRota(f"{texto} e alguém precisa escolher. O MDF-e não foi salvo")
        opcoes = perto + [r for r in ha if r not in perto]  # as mais provaveis primeiro
        i = gw.perguntar(f"{texto[0].upper()}{texto[1:]}. Qual é a desta carga?", [n for _, n in opcoes] + ["Parar aqui"])
        if i == len(opcoes):
            raise SemRota("falta escolher a rota. O MDF-e não foi salvo")
        d["_rota_certa"] = opcoes[i]
        escolher(pagina, opcoes[i])
        return True
    enviada = emitir.ler(base, d["numero"]).get("rota_enviada") if tabela else ""
    if enviada:  # outra emissao desta carga mandou salvar e nao viu a rota
        try:
            emitir.incerto(base, d["numero"], f"criar a rota {enviada}")
        except Problema as e:
            raise SemRota(str(e))
        emitir.anotar(base, d["numero"], rota_enviada="")
    if tabela:
        nome, km = f"{t['origem']} X {loja}", tabela[1]
        texto = f"O GW não tem rota para {destino}. Posso criar?\n\nNome: {nome}\nOrigem: {origem}\nDestino: {destino}\nDistância: {km} km (tabela de frete)"
        r = perguntar(texto, ["Sim, criar a rota", "Vou cadastrar eu mesmo", "Parar aqui"])
        if r == 2:
            raise SemRota(f"falta a rota de {origem} para {destino}. O MDF-e não foi salvo")
        if r == 0:
            d["_rota_certa"] = criar(ctx, t, nome, km, loja, d, base, avisos)
            return False
    if conversa.AUTO:
        raise SemRota(f"falta cadastrar no GW a rota de {origem} para {destino}, e a loja não está na tabela de frete. Cadastre e clique em Continuar emissão")
    if gw.perguntar(f"Cadastre no GW a rota de {origem} para {destino} e me avise aqui. O MDF-e ainda não foi salvo.", ["Já cadastrei, pode continuar", "Parar aqui"]):
        raise SemRota(f"falta a rota de {origem} para {destino}. O MDF-e não foi salvo")
    d["_cadastrou"] = 1
    return False
