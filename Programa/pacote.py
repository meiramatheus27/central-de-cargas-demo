"""Pacote de instalacao no OneDrive, refeito uma vez por dia pela Central (pedido do usuario em 12/12/2026).
Em outro computador: abrir INSTALAR.cmd. O instalador ainda puxa os dados da copia de seguranca de hora em hora, mais nova que o pacote.
Nao leva senhas nem logins dos navegadores: o Windows os tranca neste computador e o Claude nao mexe em senhas."""
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import atualizar
import vigia

NOME = "Central de Cargas - Instalacao"
FORA_PASTAS = {"GitHub", "__pycache__", "Copias de seguranca", "Sem carga"}
FORA_FIM = (".log", ".png", ".tmp", ".pyc", ".novo")
INSTALADOR = ("INSTALAR.cmd", "instalar.ps1", "LEIA-ME.txt")


def destino(base):
    """Raiz do OneDrive da empresa, se a copia externa estiver nele. Sem copia externa ligada, nao faz pacote."""
    p = vigia.ler_json(base / "Programa" / "copia.json", {}).get("pasta")
    if not p or not Path(p).is_dir():
        return None
    p = Path(p).resolve()
    for k, v in os.environ.items():
        if k.upper().startswith("ONEDRIVE") and v and (Path(v).resolve() == p or Path(v).resolve() in p.parents):
            return Path(v) / NOME
    return p / NOME


def arquivos(base):
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base)
        if p.is_file() and not set(rel.parts[:-1]) & FORA_PASTAS and not p.name.lower().endswith(FORA_FIM):
            yield p, rel.as_posix()


def montar(base, pasta=None, agora=None):
    """Grava o pacote. Devolve a pasta, ou None sem destino. Nunca apaga nada la alem do proprio arquivos.zip antigo."""
    pasta, agora = pasta or destino(base), agora or datetime.now()
    if pasta is None:
        return None
    if (pasta / "arquivos.zip").exists() and atualizar.comparar(atualizar.manifesto(base), atualizar.do_pacote(pasta / "arquivos.zip")) == "pacote":
        return None  # o pacote tem programa mais novo que este computador: nao volta o programa para tras
    pasta.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        zip_ = Path(t) / "arquivos.zip"
        with zipfile.ZipFile(zip_, "w", zipfile.ZIP_DEFLATED) as z:
            for p, rel in arquivos(base):
                try:
                    z.write(p, rel)
                except OSError:
                    continue  # sendo gravado agora: os dados chegam pela copia de hora em hora
            z.writestr(atualizar.MANIFESTO, json.dumps(atualizar.manifesto(base)))
            z.writestr("Programa/pacote.txt", agora.isoformat(timespec="seconds"))
        shutil.copyfile(zip_, pasta / "arquivos.zip.tmp")
        (pasta / "arquivos.zip.tmp").replace(pasta / "arquivos.zip")
    for f in INSTALADOR:
        origem = base / "Programa" / "instalador" / f
        if origem.exists() and (not (pasta / f).exists() or (pasta / f).read_bytes() != origem.read_bytes()):
            shutil.copyfile(origem, pasta / f)
    return pasta


def mudou(base, pasta=None):
    """True se o programa deste computador mudou e o pacote ainda tem o anterior: refazer agora, sem esperar o dia seguinte."""
    pasta = pasta or destino(base)
    if pasta is None or not (pasta / "arquivos.zip").exists():
        return pasta is not None
    return atualizar.comparar(atualizar.manifesto(base), atualizar.do_pacote(pasta / "arquivos.zip")) == "local"
