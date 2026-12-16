"""Encerra no GW os MDF-es da frota abertos ha 5 dias ou mais (avisos.ABERTO), sem avisar ninguem
(pedido do usuario em 16/12/2026: "todos os mdfes podem ser encerrados sem me avisar depois de tantos dias assim").
A Central chama quando o GW esta livre. Usa o mesmo encerramento da emissao (Encerrar Manifesto -> Sim -> Sim).
Atualiza mdfe_abertos.json com o que ficou aberto. A ultima linha escrita e um JSON: {"ok", "encerrados": [...], "erro"}.
"""
import csv
import json
import sys
from datetime import date
from pathlib import Path

import conversa
conversa.AUTO = True
import avisos as lembretes
import emitir
import gw
import vigia
from emitir import Problema

BASE = Path(__file__).resolve().parent.parent


def velhos(base, hoje=None):
    """{empresa: [MDF-es]} da ultima consulta guardada com 5 dias ou mais. A Central so chama quando ha algum."""
    hoje = hoje or date.today()
    return {e: v for e, x in vigia.ler_json(base / "Programa" / "mdfe_abertos.json", {}).items()
            if (v := [m for m in x.get("abertos", []) if (hoje - date.fromisoformat(m["data"])).days >= lembretes.ABERTO])}


def frota(base, empresa):
    with open(vigia.cadastro(base, "placas.csv"), encoding="utf-8-sig", newline="") as f:
        return {l["placa"].strip().upper() for l in csv.DictReader(f, delimiter=";") if l["empresa"] == empresa}


def encerrar_empresa(p, base, empresa, encerrados, falhas):
    hoje = date.today()
    a = gw.Avisos()
    ctx, pagina = gw.abrir_navegador(p, empresa, a)
    try:
        gw.entrar(pagina)
        emitir.conta_certa(ctx, empresa)
        placas = frota(base, empresa)
        for m in emitir.abertos_da_frota(ctx, placas):  # a lista de agora, nao a guardada
            if (hoje - date.fromisoformat(m["data"])).days < lembretes.ABERTO:
                continue
            gw.ir(pagina, emitir.GW + emitir.lista_mdfe("C", m["de"], m["ate"]))
            pagina.wait_for_timeout(1500)
            print(f"Encerrando o MDF-e {m['numero']} ({empresa}, {m['data']})...", flush=True)
            emitir.clicar_encerrar(ctx, pagina, m["id"], a)
            a.emitindo, a.automatico = False, True
            if emitir.acompanhar(pagina, a, lambda: m["id"] not in emitir.abertos_da_placa(ctx, [m["placa"]], "", so=(m["de"], m["ate"])), 60):
                encerrados.append(m["numero"])
            else:
                falhas.append(m["numero"])
            if a.perguntas:
                raise Problema("o GW fez uma pergunta inesperada no encerramento")
        # o que ficou aberto, para o lembrete e a Saude
        arq = base / "Programa" / "mdfe_abertos.json"
        restam = [{k: x[k] for k in ("placa", "numero", "data")} for x in emitir.abertos_da_frota(ctx, placas)]
        vigia.gravar(arq, json.dumps({**vigia.ler_json(arq, {}), empresa: {"visto": hoje.isoformat(), "abertos": restam}}, ensure_ascii=False, indent=1))
    finally:
        ctx.close()


def main(base=BASE):
    from playwright.sync_api import sync_playwright
    encerrados, erro, arq = [], "", base / "Programa" / "mdfe_abertos.json"
    for empresa in velhos(base):
        falhas = []
        try:
            with sync_playwright() as p:
                encerrar_empresa(p, base, empresa, encerrados, falhas)
            e = "MDF-e não ficou encerrado: " + ", ".join(falhas) if falhas else ""
        except Problema as x:
            e = str(x)
        except Exception:
            e = "o GW não respondeu"
        if e:  # so entao o lembrete da Central aparece (avisos.lembretes)
            erro = f"{empresa}: {e}"
            tudo = vigia.ler_json(arq, {})
            tudo.setdefault(empresa, {"visto": date.today().isoformat(), "abertos": []})["falhou"] = e
            vigia.gravar(arq, json.dumps(tudo, ensure_ascii=False, indent=1))
    r = {"ok": not erro, "encerrados": encerrados, "erro": erro}
    print(json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
