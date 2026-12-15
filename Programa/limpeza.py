"""Tira da pasta o que ja cumpriu seu papel. Tudo vai para a LIXEIRA do Windows, nada e apagado de vez.

Carga emitida (ou cancelada): 1 dia depois saem os XMLs, os textos e o cadastro dela. Os PDFs de CT-e e MDF-e ficam.
XML que nunca entrou em carga nenhuma (Programa/Sem carga): sai 24 horas depois de chegar, ou na hora se for copia de um que ja esta numa carga.
Se a carga dele aparecer depois, o conferir.ps1 copia de novo do OneDrive.
OneDrive (pedido do usuario em 15/12/2026): o XML de nota de carga emitida sai tambem da pasta XMLs do OneDrive, junto com a limpeza da carga
(24 horas depois: se a carga for cancelada no Fast Delivery, a substituta usa as mesmas notas). Vai para a Lixeira do OneDrive.
Carga cancelada nao conta, e nota de carga ainda na lista nunca sai.
"""
import ctypes
import json
import re
import zipfile
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path

import vigia

HORAS_SEM_CARGA = 24
XMLS = Path.home() / "OneDrive" / "XMLs"
ATALHOS_VELHOS = ("Baixar no Meu Danfe.cmd", "Conferir XMLs.cmd", "Vigiar Cargas.cmd", "Preencher CT-e.cmd", "CT-e complementar.cmd", "Resumo.html",
                  "Programa/emitir.cmd", "Programa/complementar.cmd")


class _Operacao(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("de", wintypes.LPCWSTR), ("para", wintypes.LPCWSTR), ("flags", ctypes.c_ushort),
                ("abortou", wintypes.BOOL), ("nomes", ctypes.c_void_p), ("titulo", wintypes.LPCWSTR)]


def lixeira(caminho):
    """Manda um arquivo ou pasta para a Lixeira. True se saiu do lugar."""
    if not caminho.exists():
        return False
    # 3 = apagar; 0x40 = com Lixeira; 0x4000 = pergunta se nao couber na Lixeira; 0x10 sem perguntar; 0x4 sem janela; 0x400 sem janela de erro
    op = _Operacao(None, 3, str(caminho.resolve()) + "\0", None, 0x40 | 0x4000 | 0x10 | 0x4 | 0x400, False, None, None)
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return not caminho.exists()


def terminadas(base):
    """Cargas marcadas como emitidas na Central ou emitidas ate o fim pelo programa."""
    arq = base / "Programa" / "emitidas.txt"
    feitas = set(arq.read_text(encoding="utf-8-sig").split()) if arq.exists() else set()
    return feitas | {p.stem for p in (base / "Programa" / "emissao").glob("*.json") if vigia.ler_json(p, {}).get("etapa") == "pronto"}


def _acrescentar(arq, linhas):
    if linhas:
        with open(arq, "a", encoding="utf-8") as f:
            f.write("".join(f"{x}\n" for x in linhas))


def limpar(base, agora=None, tudo=False):
    """tudo=True nao espera 1 dia para as emitidas. Devolve quantas cargas sairam."""
    agora, prog, cargas = agora or datetime.now(), base / "Programa", vigia.pasta_cargas(base)
    horas = float(vigia.ler_json(prog / "vigia.json", {}).get("limpar_depois_de_horas", 24))
    emitidas, canceladas = terminadas(base), vigia.ler_canceladas(base)
    velhas = vigia.ler_json(prog / "limpeza.json", {})
    desde = {n: velhas.get(n) or agora.isoformat(timespec="seconds") for n in emitidas | canceladas}  # desmarcou: o prazo recomeca
    if desde != velhas:
        vigia.gravar(prog / "limpeza.json", json.dumps(desde, indent=1))
    vencidas = {n for n, d in desde.items() if agora - datetime.fromisoformat(d) >= timedelta(hours=horas)} | (emitidas if tudo else set())

    ignorar, limpas = prog / "ignorar.txt", prog / "limpas.txt"
    ignoradas = set(re.findall(r"^\d+", ignorar.read_text(encoding="utf-8-sig"), re.M)) if ignorar.exists() else set()
    chaves_limpas = set(limpas.read_text(encoding="utf-8-sig").split()) if limpas.exists() else set()
    fora, novas, usadas, quantas = [], set(), set(), 0
    for n in sorted(vencidas):
        pastas = [p for p in base.glob(f"*/*/Carga {n}") if p.is_dir()]
        achados = [p for p in (cargas / f"{n}.txt", cargas / f"{n}.json") if p.exists()] + pastas + list(prog.glob(f"Textos/{n} - *.txt"))
        if not achados:
            continue
        quantas += 1
        fora += achados
        estas = {x.stem for p in pastas for x in p.glob("*.xml")}
        txt = cargas / f"{n}.txt"
        if txt.exists():
            estas |= chaves_do_texto(txt.read_text(encoding="utf-8-sig"))
        novas |= estas
        if n in emitidas and n not in canceladas:
            usadas |= estas
        if n not in ignoradas:  # sem isto o vigia cadastraria a carga de novo
            _acrescentar(ignorar, [f"{n} limpa em {agora:%d/%m/%Y}"])
    em_carga = {x.stem for x in base.glob("*/*/Carga */*.xml") if x.parent.name.split()[-1] not in canceladas}
    for x in prog.glob("Sem carga/*/*/*.xml"):
        if x.stem in em_carga | novas | chaves_limpas:
            fora.append(x)
        elif agora - datetime.fromtimestamp(x.stat().st_mtime) >= timedelta(hours=HORAS_SEM_CARGA):
            fora.append(x)
            novas.add(x.stem)
    _acrescentar(limpas, sorted(novas - chaves_limpas))  # o conferir nao copia estas do OneDrive outra vez
    fora += [p for p in prog.glob("erro *.png") if agora - datetime.fromtimestamp(p.stat().st_mtime) >= timedelta(hours=horas)]
    if fora:
        try:  # aprende o CNPJ das lojas antes de o XML sair
            import gw
            gw.lojas_conhecidas(base)
        except Exception:
            pass
    sairam = sum(lixeira(p) for p in fora)
    if sairam:
        vigia.registrar(base, f"Limpeza: {quantas} carga(s) e {sairam} item(ns) foram para a Lixeira.")
    tirar_vazias(base)
    guardar_usadas(base, usadas)
    try:
        onedrive(base)
    except OSError as e:
        vigia.registrar(base, f"Não consegui limpar os XMLs do OneDrive ({e}).")
    return quantas


def chaves_do_texto(texto):
    return set(re.findall(r"(?m)^\d{44}\r?$", texto.replace("\r", "")))


def arquivo_usadas(base):
    return base / "Programa" / "usadas.txt"


def guardar_usadas(base, chaves):
    """usadas.txt: chaves das notas de cargas emitidas que ja foram limpas. Na primeira vez, comeca pelas cargas das copias de seguranca."""
    arq = arquivo_usadas(base)
    if not arq.exists():
        chaves = set(chaves) | das_copias(base)
        vigia.gravar(arq, "")
    velhas = set(arq.read_text(encoding="utf-8-sig").split())
    _acrescentar(arq, sorted(set(chaves) - velhas))


def das_copias(base):
    """Chaves das cargas emitidas (e nao canceladas) que aparecem nas copias de seguranca diarias."""
    feitas = terminadas(base) - vigia.ler_canceladas(base) - set(vigia.ler_json(base / "Programa" / "canceladas_emitidas.json", {}))
    chaves = set()
    for z in sorted((base / "Copias de seguranca").glob("Dados ????-??-??.zip")):
        try:
            with zipfile.ZipFile(z) as f:
                for nome in f.namelist():
                    m = re.search(r"Cargas/(\d+)\.txt$", nome)
                    if m and m[1] in feitas:
                        chaves |= chaves_do_texto(f.read(nome).decode("utf-8-sig"))
        except (OSError, zipfile.BadZipFile):
            pass
    return chaves


def onedrive(base, pasta=None):
    """Apaga do OneDrive os XMLs ja usados. Nunca os de uma carga que ainda esta na lista. Devolve quantos sairam."""
    pasta, arq = pasta or XMLS, arquivo_usadas(base)
    if not pasta.exists() or not arq.exists():
        return 0
    usadas = set(arq.read_text(encoding="utf-8-sig").split())
    vivas = set()
    for txt in vigia.pasta_cargas(base).glob("*.txt"):
        vivas |= chaves_do_texto(txt.read_text(encoding="utf-8-sig"))
    sairam = 0
    for x in pasta.rglob("*.xml"):
        m = re.search(r"\d{44}", x.name)
        if m and m[0] in usadas and m[0] not in vivas:
            try:
                x.unlink()  # na pasta do OneDrive, vai para a Lixeira do OneDrive na internet
                sairam += 1
            except OSError:
                pass  # aberto ou sincronizando: fica para a proxima limpeza
    if sairam:
        vigia.registrar(base, f"OneDrive: {sairam} XML(s) de cargas emitidas apagados (ficam na Lixeira do OneDrive).")
    return sairam


def pastas_das_placas(base):
    return [p for p in base.glob("*/*") if p.is_dir() and p.parent.name not in ("Programa", "Copias de seguranca")]


def tirar_vazias(base):
    """Apaga as pastas que ficaram vazias; a da empresa fica."""
    for raiz in pastas_das_placas(base) + list((base / "Programa" / "Sem carga").glob("*")) + [base / "Placa desconhecida"]:
        for p in sorted((d for d in raiz.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)) + [raiz]:
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()


def juntar(base):
    """Organizacao pedida em 10/12/2026: os PDFs direto na pasta da placa; a OBS e os XMLs sem carga dentro de Programa."""
    prog, sobras = base / "Programa", []

    def mover(de, para):
        if para.exists():
            if para.read_bytes() == de.read_bytes():
                sobras.append(de)
            return  # mesmo nome e conteudo diferente: nao mexe
        para.parent.mkdir(parents=True, exist_ok=True)
        de.rename(para)

    for placa in pastas_das_placas(base):
        destinos = [(x, placa / x.name) for sub in ("CT-e", "MDF-e") for x in placa.glob(f"{sub}/*.pdf")]
        destinos += [(x, prog / "Textos" / x.name) for x in placa.glob("Textos/* - obs-cte.txt")]
        destinos += [(x, prog / "Sem carga" / placa.name / x.parent.name / x.name) for x in placa.glob("Sem carga/*/*.xml")]
        for de, para in destinos:
            try:
                mover(de, para)
            except OSError:
                pass  # PDF aberto em outro programa: fica para a proxima vez que a Central abrir
        sobras += placa.glob("Textos/* - anotacao.txt")
    for x in sobras:
        lixeira(x)
    tirar_vazias(base)


def arrumar(base):
    """Deixa na pasta principal so a Central e as pastas das empresas. Chamado na abertura, com o vigia desligado."""
    prog = base / "Programa"
    for nome in ("Cargas", "motoristas.csv", "placas.csv"):
        if (base / nome).exists() and not (prog / nome).exists():
            (base / nome).rename(prog / nome)
    for nome in ATALHOS_VELHOS:
        lixeira(base / nome)
    juntar(base)
