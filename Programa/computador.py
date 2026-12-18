"""Uma Central ligada por vez, tambem entre computadores. Cada Central deixa na pasta da copia de seguranca externa (OneDrive)
um arquivo com o nome do computador, renovado a cada minuto. Se outra ligou antes e ainda esta renovando, esta fica em espera:
sem monitoramento, sem emissoes e sem WhatsApp, para a mesma carga nao ser emitida duas vezes (pedido do usuario em 12/12/2026)."""
import json
import os
import time
from pathlib import Path

import atualizar
import vigia

VALE = 300  # segundos sem renovar = aquela Central fechou (o OneDrive pode levar 1 ou 2 minutos para trazer o arquivo)
RENOVAR = 60
SUBPASTA = "Central de Cargas - Copias"
INFO = ".info"  # ao lado do sinal: versao e estado (18/12/2026). Outra extensao: a trava (e a Central antiga) so le os .json
VERSAO = 600  # segundos entre uma conta da versao e outra
_versao = {}


def eu():
    return os.environ.get("COMPUTERNAME") or "este computador"


def pasta(base):
    """Pasta dos sinais, ou None se a copia externa nao estiver ligada (sem ela nao ha como ver o outro computador)."""
    p = vigia.ler_json(base / "Programa" / "copia.json", {}).get("pasta")
    return Path(p) / SUBPASTA / "Ligada" if p and Path(p).is_dir() else None


def bater(base, desde, agora=None):
    """Renova o sinal deste computador. Devolve o nome do outro computador que esta com a Central ligada desde antes, ou None."""
    d = pasta(base)
    if d is None:
        return None
    agora = agora or time.time()
    outro = None
    for f in d.glob("*.json"):
        if f.stem.upper() == eu().upper():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
            if agora - float(j["em"]) < VALE and float(j["desde"]) < desde:
                outro = j.get("pc") or f.stem
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if outro is None:
        d.mkdir(parents=True, exist_ok=True)
        vigia.gravar(d / f"{eu()}.json", json.dumps({"pc": eu(), "desde": desde, "em": agora}))
    informar(base, d, desde, agora, "espera" if outro else "ativa")
    return outro


def versao(base, agora=None):
    """(assinatura, hora do arquivo mais novo) do programa deste computador, refeita no maximo de 10 em 10 minutos."""
    agora, chave = agora or time.time(), str(base)
    if chave not in _versao or agora - _versao[chave][0] > VERSAO:
        m = atualizar.manifesto(base)
        _versao[chave] = (agora, atualizar.assinatura(m), atualizar.mais_novo(m))
    return _versao[chave][1:]


def informar(base, d, desde, agora, estado):
    """Grava <computador>.info: quando abriu, ultimo sinal, estado e versao. Falha aqui nunca atrapalha a trava."""
    try:
        sig, hora = versao(base, agora)
        d.mkdir(parents=True, exist_ok=True)
        vigia.gravar(d / f"{eu()}{INFO}", json.dumps({"pc": eu(), "abriu": desde, "em": agora, "estado": estado, "versao": sig, "versao_hora": hora}))
    except OSError:
        pass


def outros(base):
    """None sem copia externa; senao [{pc, sinal, em, estado?, versao?, versao_hora?, abriu?}] dos outros computadores.
    sinal: hora do .json da trava; em: do .info. Sem .info (programa antigo): so o .json, e so enquanto ativa."""
    d = pasta(base)
    if d is None:
        return None
    r = {}
    for f in list(d.glob("*.json")) + list(d.glob(f"*{INFO}")):
        if f.stem.upper() == eu().upper():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
            pc, em = str(j.get("pc") or f.stem), float(j["em"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        x = r.setdefault(pc.upper(), {"pc": pc, "sinal": 0, "em": 0})
        if f.suffix == INFO:
            x.update({k: j[k] for k in ("abriu", "estado", "versao", "versao_hora") if k in j}, em=em)
        else:
            x["sinal"] = em
    return sorted(r.values(), key=lambda x: x["pc"].upper())


def sair(base, desde=None, apagar=True):
    """Fechando: apaga o sinal (o outro computador ja pode assumir; em espera nao ha o que apagar) e marca o .info como fechada."""
    d = pasta(base)
    if d is not None and apagar:
        try:
            (d / f"{eu()}.json").unlink(missing_ok=True)
        except OSError:
            pass
    if d is not None and desde is not None:
        informar(base, d, desde, time.time(), "fechada")
