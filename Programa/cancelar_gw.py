"""Cancela no GW o MDF-e e o CT-e de uma carga cancelada no Fast Delivery depois de emitida (pedido do usuario em 16/12/2026:
"quero cancelamento automatico quando identificado"). A Central chama; a pessoa nao clica.

    cancelar_gw.py <carga>

Ordem: MDF-e e depois CT-e (a SEFAZ recusa o CT-e com MDF-e autorizado). O CIOT fica (o usuario disse que nao precisa).
Logo depois do MDF-e, a SEFAZ ainda pode recusar o CT-e com "Vedado cancelamento se existir MDF-e autorizado" (15/12/2026:
o 3026 recusou por mais de 5 minutos): devolve "esperar" e a Central tenta de novo.
A ultima linha escrita e um JSON: {"ok": true, "mdfe": ..., "cte": ...} | {"ok": false, "esperar": true} | {"ok": false, "erro": ...}.
"""
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import conversa
conversa.AUTO = True  # ninguem olhando: na duvida, para
import emitir
import gw
import vigia
from emitir import Problema

BASE = Path(__file__).resolve().parent.parent
MOTIVO = "Carga alterada pelo cliente apos a emissao. Documento sera emitido novamente com os dados corretos"
CONFIRMA = re.compile(r"Deseja cancelar o (MDF-e|CT-e)|Tem certeza", re.I)


class Esperar(Exception):
    """A SEFAZ ainda nao viu o MDF-e cancelado."""


class Dialogos:
    """Responde so as perguntas do cancelamento; qualquer outra e recusada e vira erro."""

    def __init__(self):
        self.vistos = []

    def __call__(self, d):
        texto = " ".join(d.message.split())
        self.vistos.append((d.type, texto))
        if d.type == "prompt":
            d.accept(MOTIVO)
        elif d.type == "confirm":
            d.accept() if CONFIRMA.search(texto) else d.dismiss()
        else:
            d.accept()

    def alertas(self):
        return [t for tipo, t in self.vistos if tipo == "alert"]

    def estranhos(self):
        return [t for tipo, t in self.vistos if tipo == "confirm" and not CONFIRMA.search(t)]


def desde(quando):
    try:
        return datetime.fromisoformat(quando).date() - timedelta(days=1)
    except (TypeError, ValueError):
        return date.today() - timedelta(days=8)


def situacao_mdfe(ctx, numero, placa, de):
    """(id, texto da linha) do MDF-e pela lista de todos ('S'), ou (None, '')."""
    p = emitir.Leitor(emitir.buscar(ctx, emitir.lista_mdfe("S", de), "formulario"))
    for i, texto in p.linhas("mdfe_"):
        primeiro = (texto.split() or [""])[0]
        if primeiro.isdigit() and int(primeiro) == int(numero) and placa in texto:  # a linha comeca pelo numero: "001802 9262600..."
            return p.campos[f"mdfe_{i}"], " ".join(texto.split())
    return None, ""


def cancelado(texto):
    return bool(re.search(r"Cancelamento de MDF-e homologado|\b101-", texto))


def chamar(pagina, chamada, dialogos, segundos=60):
    """Roda a funcao de cancelar da propria tela do GW, como o clique no botao."""
    antes = len(dialogos.vistos)
    pagina.evaluate("c => { setTimeout(() => window.eval(c), 0); }", chamada)
    fim = time.time() + segundos
    while time.time() < fim:
        pagina.wait_for_timeout(1000)
        novos = dialogos.vistos[antes:]
        if any(t == "alert" for t, _ in novos) or len(novos) >= 4:
            pagina.wait_for_timeout(5000)
            break
    if dialogos.estranhos():
        raise Problema("o GW fez uma pergunta inesperada: " + dialogos.estranhos()[0][:150])


def cancelar_mdfe(ctx, pagina, x, dialogos):
    numero, placa, de = x["mdfe"], x["placa"], desde(x.get("mdfe_em"))
    idm, texto = situacao_mdfe(ctx, numero, placa, de)
    if not idm:
        raise Problema(f"não achei o MDF-e {numero} no GW")
    if cancelado(texto):
        return "já estava cancelado"
    if re.search(r"Encerramento|encerrad", texto, re.I):
        raise Problema(f"o MDF-e {numero} já foi encerrado e não pode mais ser cancelado")
    if not re.search(r"\b100-|Autorizado o uso", texto):
        raise Problema(f"o MDF-e {numero} não está autorizado no GW")
    html = emitir.buscar(ctx, emitir.lista_mdfe("C", de), "formulario")
    m = re.search(rf"cancelar\('\d+',\s*{idm}\s*,\s*(?:true|false)\s*\)", html)
    if not m:
        raise Problema(f"o GW não mostrou a opção de cancelar o MDF-e {numero}")
    gw.ir(pagina, emitir.GW + emitir.lista_mdfe("C", de))
    pagina.wait_for_timeout(3000)
    chamar(pagina, m[0], dialogos)
    for _ in range(24):  # ate 2 minutos para a SEFAZ responder
        _, texto = situacao_mdfe(ctx, numero, placa, de)
        if cancelado(texto):
            return "cancelado"
        time.sleep(5)
    recusa = next((a for a in dialogos.alertas() if re.search(r"rejei|erro|n[aã]o", a, re.I)), "")
    raise Problema(f"o MDF-e {numero} não ficou cancelado" + (f": {recusa[:200]}" if recusa else ""))


def cancelar_cte(ctx, pagina, x, dialogos):
    numero, de = str(int(x["cte"])), desde(x.get("cte_em"))
    achar = lambda status: next((c for c in emitir.lista_ctes(ctx, status, de) if c["numero"] and str(int(c["numero"])) == numero), None)
    if achar("L"):
        return "já estava cancelado"
    c = achar("C")
    if not c:
        raise Problema(f"o CT-e {numero} não está autorizado no GW")
    html = emitir.buscar(ctx, emitir.caminho_ctes("C", de), "popCTe")
    m = re.search(rf"cancelar\('{c['id']}',\s*'0*{numero}'[^)]*\)", html)
    if not m:
        raise Problema(f"o GW não mostrou a opção de cancelar o CT-e {numero}")
    gw.ir(pagina, emitir.GW + emitir.caminho_ctes("C", de))
    pagina.wait_for_timeout(3000)
    chamar(pagina, m[0], dialogos)
    if any("Vedado" in a for a in dialogos.alertas()):
        raise Esperar(f"a SEFAZ ainda não registrou o MDF-e cancelado do CT-e {numero}")
    for _ in range(24):
        if achar("L"):
            return "cancelado"
        time.sleep(5)
    recusa = next((a for a in dialogos.alertas() if re.search(r"rejei|erro", a, re.I)), "")
    raise Problema(f"o CT-e {numero} não ficou cancelado" + (f": {recusa[:200]}" if recusa else ""))


def trabalhar(p, base, carga):
    x = vigia.ler_json(base / "Programa" / "canceladas_emitidas.json", {}).get(carga)
    if not x or not x.get("cte") or x.get("empresa") not in emitir.CONTAS:
        raise Problema(f"carga {carga} sem CT-e para cancelar")
    if carga not in vigia.ler_canceladas(base):
        raise Problema(f"a carga {carga} não está mais cancelada no Fast Delivery")
    dialogos = Dialogos()
    padrao = gw.Avisos()
    ctx, pagina = gw.abrir_navegador(p, x["empresa"], padrao)
    ctx.remove_listener("dialog", padrao)  # aqui quem responde e o Dialogos
    ctx.on("dialog", dialogos)
    try:
        gw.entrar(pagina)
        emitir.conta_certa(ctx, x["empresa"])
        r = {"ok": True, "mdfe": cancelar_mdfe(ctx, pagina, x, dialogos) if x.get("mdfe") else "sem MDF-e"}
        r["cte"] = cancelar_cte(ctx, pagina, x, dialogos)
        return r
    finally:
        ctx.close()


def main(carga, base=BASE):
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            r = trabalhar(p, base, carga)
    except Esperar as e:
        r = {"ok": False, "esperar": True, "erro": str(e)}
    except Problema as e:
        r = {"ok": False, "erro": str(e)}
    except Exception:
        r = {"ok": False, "erro": "o GW não respondeu"}
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
