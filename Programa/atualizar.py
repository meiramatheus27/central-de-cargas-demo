"""Atualizacao automatica entre computadores (pedido do usuario em 16/12/2026): o pacote de instalacao no OneDrive leva a lista
dos arquivos do programa (versao.json). A Central de outro computador confere ao abrir e, em espera, a cada 10 minutos: se o pacote
tem programa mais novo, troca so os arquivos do programa (os dados ficam), guarda os antigos e se reabre.
Um computador com programa mais velho nunca regrava o pacote (pacote.montar pergunta aqui antes)."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

EXTENSOES = (".py", ".ps1", ".ico", ".cmd")
MANIFESTO = "Programa/versao.json"
FOLGA = 2  # segundos: o zip guarda a hora de 2 em 2 segundos
CONFERIR = 600  # em espera, de 10 em 10 minutos


def programa(base):
    """[(caminho no pacote, arquivo)] dos arquivos do programa: os .py/.ps1/.ico/.cmd da pasta Programa e o instalador."""
    prog = Path(base) / "Programa"
    r = [p for p in prog.glob("*") if p.is_file() and p.suffix.lower() in EXTENSOES]
    r += [p for p in (prog / "instalador").glob("*") if p.is_file()]
    return sorted((p.relative_to(base).as_posix(), p) for p in r)


def manifesto(base):
    """{caminho: [sha256, hora da ultima mudanca]}"""
    return {rel: [hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime] for rel, p in programa(base)}


def assinatura(m):
    return hashlib.sha256(json.dumps(sorted((k, v[0]) for k, v in m.items())).encode()).hexdigest()


def mais_novo(m):
    return max((v[1] for v in m.values()), default=0)


def do_pacote(zip_):
    """Manifesto gravado no pacote, ou None (pacote antigo, sem manifesto, ou ainda sincronizando)."""
    try:
        with zipfile.ZipFile(zip_) as z:
            return json.loads(z.read(MANIFESTO))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


def numero(zip_):
    """Numero da versao que esta no pacote (versao.py), ou "" se nao der para ler."""
    try:
        with zipfile.ZipFile(zip_) as z:
            achado = re.search(r'(?m)^VERSAO = "([\d.]+)"', z.read("Programa/versao.py").decode("utf-8"))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return ""
    return achado[1] if achado else ""


def comparar(local, pacote):
    """'igual', 'pacote' (o pacote tem programa mais novo) ou 'local' (este computador tem o mais novo, ou o pacote nao diz)."""
    if pacote is None:
        return "local"
    if assinatura(local) == assinatura(pacote):
        return "igual"
    return "pacote" if mais_novo(pacote) > mais_novo(local) + FOLGA else "local"


def nova(base, zip_):
    """Manifesto do pacote se ele tiver programa mais novo que o deste computador; senao None."""
    if not Path(zip_).is_file():
        return None
    m = do_pacote(zip_)
    return m if comparar(manifesto(base), m) == "pacote" else None


def aplicar(base, zip_, m, agora=None):
    """Troca os arquivos do programa pelos do pacote. Antes guarda os atuais em 'Copias de seguranca'. Devolve os que mudaram.
    Confere cada arquivo pelo sha256 antes de gravar: se algum nao bater (pacote mudando no meio), nao troca nenhum."""
    base, agora = Path(base), agora or datetime.now()
    atuais = manifesto(base)
    novos = {}
    with zipfile.ZipFile(zip_) as z:
        for rel, (sha, hora) in m.items():
            if atuais.get(rel, [None])[0] == sha:
                continue
            dados = z.read(rel)
            if hashlib.sha256(dados).hexdigest() != sha:
                raise ValueError(f"{rel} diferente do manifesto")
            novos[rel] = (dados, hora)
    if not novos:
        return []
    guarda = base / "Copias de seguranca" / f"Programa antes de atualizar {agora:%Y-%m-%d %H%M%S}"
    for rel, p in programa(base):
        (guarda / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, guarda / rel)
    for rel, (dados, hora) in novos.items():
        alvo = base / rel
        alvo.parent.mkdir(parents=True, exist_ok=True)
        tmp = alvo.with_name(alvo.name + ".novo")
        tmp.write_bytes(dados)
        os.utime(tmp, (hora, hora))
        tmp.replace(alvo)
    return sorted(novos)


def reabrir(base):
    """Abre outra Central, que espera esta fechar (--atualizada) antes de comecar."""
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and (exe.parent / "pythonw.exe").exists():
        exe = exe.parent / "pythonw.exe"
    prog = Path(base) / "Programa"
    subprocess.Popen([str(exe), str(prog / "central.py"), "--atualizada"], cwd=str(prog),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)


def esperar_fechar(nome, ligado, segundos=60):
    """A Central nova espera a antiga soltar a trava."""
    fim = time.time() + segundos
    while ligado(nome) and time.time() < fim:
        time.sleep(.5)
