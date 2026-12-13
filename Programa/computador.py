"""Uma Central ligada por vez, tambem entre computadores. Cada Central deixa na pasta da copia de seguranca externa (OneDrive)
um arquivo com o nome do computador, renovado a cada minuto. Se outra ligou antes e ainda esta renovando, esta fica em espera:
sem monitoramento, sem emissoes e sem WhatsApp, para a mesma carga nao ser emitida duas vezes (pedido do usuario em 12/12/2026)."""
import json
import os
import time
from pathlib import Path

import vigia

VALE = 300  # segundos sem renovar = aquela Central fechou (o OneDrive pode levar 1 ou 2 minutos para trazer o arquivo)
RENOVAR = 60
SUBPASTA = "Central de Cargas - Copias"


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
    return outro


def sair(base):
    d = pasta(base)
    if d is not None:
        try:
            (d / f"{eu()}.json").unlink(missing_ok=True)
        except OSError:
            pass
