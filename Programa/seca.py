"""Carga seca (pedido do usuario em 16/12/2026): de vez em quando um caminhao de frio leva carga seca, e o frete e o da tabela seca
(CARRETA_FRIO -> CARRETA). O Fast Delivery nao diz isso: a pessoa marca a placa antes ("Proxima carga seca", em Caminhoes e
motoristas) e a proxima carga dela, ainda sem CT-e, fica seca; no cartao da carga da para trocar enquanto o CT-e nao foi salvo.
secas.json: {"placas": {placa: quando marcou}, "cargas": {carga: "seca" ou "fria"}}. O conferir.ps1 le as cargas."""
import json
import re
from datetime import datetime, timedelta

import vigia

ARQ = "secas.json"
ANTES = timedelta(hours=12)  # carga criada ate 12 horas antes da marca ainda pega a marca (a pessoa marcou depois de a carga aparecer)


def arquivo(base):
    return base / "Programa" / ARQ


def ler(base):
    d = vigia.ler_json(arquivo(base), {})
    return {"placas": dict(d.get("placas") or {}), "cargas": dict(d.get("cargas") or {})}


def gravar(base, d):
    vigia.gravar(arquivo(base), json.dumps(d, ensure_ascii=False, indent=1))


def seca_do_tipo(veiculo):
    """Tipo da tabela de frete para carga seca: CARRETA_FRIO -> CARRETA. Sem _FRIO, ja e seco."""
    return re.sub(r"_FRIO$", "", (veiculo or "").strip().upper())


def de_frio(veiculo):
    return (veiculo or "").strip().upper().endswith("_FRIO")


def placa_marcada(base, placa):
    return placa.upper() in ler(base)["placas"]


def marcar_placa(base, placa, sim, agora=None):
    d = ler(base)
    if sim:
        d["placas"][placa.upper()] = (agora or datetime.now()).isoformat(timespec="seconds")
    else:
        d["placas"].pop(placa.upper(), None)
    gravar(base, d)


def e_seca(base, numero):
    return ler(base)["cargas"].get(str(numero)) == "seca"


def marcar_carga(base, numero, seca):
    d = ler(base)
    d["cargas"][str(numero)] = "seca" if seca else "fria"
    gravar(base, d)


def cargas_da_pasta(base):
    """[(numero, placa, criada)] das cargas em Cargas, da mais antiga para a mais nova."""
    r = []
    for f in vigia.pasta_cargas(base).glob("*.txt"):
        try:
            t = f.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        placa = re.search(r"(?m)^placa=(\S+)", t)
        criada = re.search(r"(?m)^criada=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", t)
        quando = datetime.strptime(criada.group(1), "%Y-%m-%d %H:%M:%S") if criada else datetime.fromtimestamp(f.stat().st_mtime)
        if placa:
            r.append((f.stem, placa.group(1).upper(), quando))
    return sorted(r, key=lambda x: (x[2], x[0]))


def atribuir(base, tem_cte):
    """Cargas da placa marcada, ainda sem CT-e e criadas no maximo 12 horas antes da marca, ficam secas. A marca continua ate uma
    delas ter CT-e: se o cliente cancelar e refizer a carga, a nova tambem fica seca. Devolve as cargas que ficaram secas agora.
    tem_cte(numero) -> True se a carga ja tem CT-e (essa nao muda mais)."""
    d = ler(base)
    if not d["placas"]:
        return []
    feitas, mudou = [], False
    for numero, placa, criada in cargas_da_pasta(base):
        marca = d["placas"].get(placa)
        if marca is None or criada < datetime.fromisoformat(marca) - ANTES:
            continue
        if tem_cte(numero):
            if d["cargas"].get(numero) == "seca":
                del d["placas"][placa]  # a carga seca saiu: a marca cumpriu o papel
                mudou = True
            continue
        if numero not in d["cargas"]:
            d["cargas"][numero] = "seca"
            feitas.append(numero)
    if feitas or mudou:
        gravar(base, d)
    return feitas
