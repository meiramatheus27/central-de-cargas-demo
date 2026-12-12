"""A rota do MDF-e. O GW escolhe sozinho quando existe uma so para as duas cidades; se nao existe, o programa cadastra
(passo a passo do usuario em 10/12/2026): nome ORIGEM X LOJA, as cidades do manifesto e o Km Total da tabela de frete."""
import json
import re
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
    """[(id, nome)] das rotas que o GW tem entre as duas cidades. E a mesma consulta que a tela do manifesto faz."""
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


def pelo_nome(ha, t, loja=None):
    """A consulta do GW devolve todas as rotas, nao so as das duas cidades (32 em 11/12/2026, para Moreno-Recife).
    Escolhe a de nome ORIGEM X DESTINO ou, sem ela, ORIGEM X <loja da tabela>. So vale se for uma so."""
    origem = simples(t["origem"])
    for alvo in (t["destino"], loja):
        if alvo:
            certas = [r for r in ha if simples(r[1]) == f"{origem} X {simples(alvo)}"]
            if len(certas) == 1:
                return certas[0]
    return None


def perguntar(texto, opcoes):
    """Pergunta mesmo na emissao que comecou sozinha (pedido do usuario em 11/12/2026: so tirar quando ele vir uma rota criada e pedir)."""
    return gw.digitar(texto, opcoes, True) if conversa.AUTO else gw.perguntar(texto, opcoes)


def criar(ctx, t, nome, km, avisos):
    """Cadastra a rota numa aba a parte e so volta depois de ve-la no GW."""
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
        marcadas = all(aba.locator(f"#{c}_1").is_checked() for c in ("chkTransferencia", "chkAtiva"))
        if ruins or not marcadas or gw.valor_de(aba, "maxRota") != "1" or gw.valor_de(aba, "tipoRota_1") != "c":
            raise SemRota(f"a tela de cadastro da rota não ficou como devia ({', '.join(ruins) or 'caixinhas'}). Nada foi salvo")
        if cadastradas(ctx, t):
            return  # alguem cadastrou enquanto isso
        avisos.comecar()
        emitir.clicar(aba.locator("#gravar"))
        if not emitir.acompanhar(aba, avisos, lambda: cadastradas(ctx, t), 45):
            raise SemRota(f"mandei salvar a rota {nome} e não vi ela aparecer. Olhe em Cadastros > Operacional > Rotas. O MDF-e não foi salvo.{emitir.recusa(avisos)}")
        print(f"Rota {nome} criada ({km} km).", flush=True)
    finally:
        if not aba.is_closed():
            aba.close()


def resolver(ctx, pagina, d, t, base, avisos):
    """O manifesto ficou sem rota. Deixa uma escolhida (True) ou uma cadastrada, e o manifesto tem que ser preenchido de novo (False)."""
    origem, destino = f"{t['origem']}/{t['uf_origem']}", f"{t['destino']}/{t['uf_destino']}"
    ha = cadastradas(ctx, t)
    loja = (da_tabela(base, d, t["origem"]) or (None,))[0]
    if ha:  # a lista e de todas as rotas entre os dois estados (nao so das duas cidades): o nome diz qual liga as duas
        escolhida = pelo_nome(ha, t, loja)
        if escolhida:
            print(f"Rota escolhida pelo nome: {escolhida[1]}", flush=True)
            pagina.locator("#rota").select_option(escolhida[0])
            pagina.wait_for_timeout(2000)  # o GW busca os percursos da rota
            return True
        nomes = [simples(x) for x in (t["destino"], loja) if x]
        if not any(n in simples(r[1]) for r in ha for n in nomes) and not d.get("_sem_nome"):
            d["_sem_nome"] = 1  # uma vez so: se a rota criada tambem nao tiver o nome, pergunta qual e
            ha = []  # nenhuma fala do destino: e como se nao houvesse rota
    if len(ha) > 1:
        if conversa.AUTO:
            raise SemRota(f"há {len(ha)} rotas de {origem} para {destino} e alguém precisa escolher. O MDF-e não foi salvo")
        i = gw.perguntar(f"O GW tem mais de uma rota de {origem} para {destino}. Qual é a desta carga?", [n for _, n in ha] + ["Parar aqui"])
        if i == len(ha):
            raise SemRota("falta escolher a rota. O MDF-e não foi salvo")
        pagina.locator("#rota").select_option(ha[i][0])
        pagina.wait_for_timeout(2000)  # o GW busca os percursos da rota
        return True
    if ha:
        if d.get("_rota"):
            raise SemRota(f"a rota {ha[0][1]} existe, mas o manifesto não a escolheu. O MDF-e não foi salvo")
        d["_rota"] = 1
        return False
    loja = da_tabela(base, d, t["origem"])
    if loja:
        nome, km = f"{t['origem']} X {loja[0]}", loja[1]
        texto = f"O GW não tem rota para {destino}. Posso criar?\n\nNome: {nome}\nOrigem: {origem}\nDestino: {destino}\nDistância: {km} km (tabela de frete)"
        r = perguntar(texto, ["Sim, criar a rota", "Vou cadastrar eu mesmo", "Parar aqui"])
        if r == 2:
            raise SemRota(f"falta a rota de {origem} para {destino}. O MDF-e não foi salvo")
        if r == 0:
            criar(ctx, t, nome, km, avisos)
            return False
    if conversa.AUTO:
        raise SemRota(f"falta cadastrar no GW a rota de {origem} para {destino}, e a loja não está na tabela de frete. Cadastre e clique em Continuar emissão")
    if gw.perguntar(f"Cadastre no GW a rota de {origem} para {destino} e me avise aqui. O MDF-e ainda não foi salvo.", ["Já cadastrei, pode continuar", "Parar aqui"]):
        raise SemRota(f"falta a rota de {origem} para {destino}. O MDF-e não foi salvo")
    return False
