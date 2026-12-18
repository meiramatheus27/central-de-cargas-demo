"""Linha do tempo de uma carga, para entender o que aconteceu sem ler os arquivos um por um.
Uso: py -3 explicar_carga.py 116981
Junta o vigia.log, o diario da emissao, o historico, o cadastro da carga, os tempos e as mensagens do celular (ntfy, ultimas 24 horas).
So le: nao muda nada."""
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

PROGRAMA = Path(__file__).resolve().parent
# campos do diario que sao horas: (campo, o que aconteceu)
HORAS = [("baixar", "XML pedido (Meu Danfe)"), ("auto", "emissão automática começou"), ("primeiro", "priorizada"),
         ("cte_em", "CT-e autorizado"), ("mdfe_em", "MDF-e autorizado"), ("whatsapp", "PDFs enviados ao WhatsApp"),
         ("sefaz", "esperando a SEFAZ"), ("zap_quando", "nova tentativa no WhatsApp")]


def ler_json(p, padrao=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return padrao


def hora_log(texto, ano):
    """'[16/12 18:07:08] ...' -> datetime"""
    m = re.match(r"\[(\d\d)/(\d\d) (\d\d:\d\d:\d\d)\]", texto)
    if m:
        return datetime.strptime(f"{ano}-{m[2]}-{m[1]} {m[3]}", "%Y-%m-%d %H:%M:%S")


def quando(t):
    try:
        return datetime.fromisoformat(str(t))
    except ValueError:
        return None


def celular(numero):
    """Mensagens do canal do ntfy que citam a carga (o ntfy guarda umas 12 horas)."""
    canal = (ler_json(PROGRAMA / "avisos.json", {}) or {}).get("canal")
    if not canal:
        return [], "celular desligado"
    try:
        pedido = urllib.request.Request(f"https://ntfy.sh/{canal}/json?poll=1&since=24h", headers={"User-Agent": "Mozilla/5.0"})
        linhas = urllib.request.urlopen(pedido, timeout=20).read().decode("utf-8").splitlines()
    except Exception as erro:
        return [], f"não foi possível ler o ntfy ({type(erro).__name__})"
    saida = []
    for x in linhas:
        m = json.loads(x)
        if m.get("event") == "message" and numero in m.get("message", ""):
            saida.append((datetime.fromtimestamp(m["time"]), "celular: " + m["message"]))
    return saida, ""


def main(numero):
    ano = datetime.now().year
    eventos, info = [], []
    hist = (ler_json(PROGRAMA / "historico.json", {}) or {}).get(numero, {})
    diario = ler_json(PROGRAMA / "emissao" / f"{numero}.json", {}) or {}
    cadastro = PROGRAMA / "Cargas" / f"{numero}.txt"
    if cadastro.exists():
        for linha in cadastro.read_text(encoding="utf-8-sig").splitlines():
            if "=" in linha:
                k, v = linha.split("=", 1)
                if k in ("placa", "motorista", "criada", "antiga"):
                    info.append(f"{k}: {v}")
    elif hist:
        info += [f"{k}: {hist[k]}" for k in ("placa", "motorista", "empresa", "notas", "frete", "lojas") if hist.get(k)]
    if hist.get("criada"):
        eventos.append((quando(hist["criada"]), "carga criada no Fast Delivery"))
    for campo, texto in HORAS:
        t = quando(diario.get(campo, "")) if isinstance(diario.get(campo), str) else None
        if t:
            eventos.append((t, texto + (f" (CT-e {diario['cte']})" if campo == "cte_em" and diario.get("cte") else "") + (f" (MDF-e {diario['mdfe']})" if campo == "mdfe_em" and diario.get("mdfe") else "")))
    log = PROGRAMA / "vigia.log"
    if log.exists():
        for linha in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if numero in linha:
                t = hora_log(linha, ano)
                if t:
                    eventos.append((t, linha.split("] ", 1)[1]))
    tempos = PROGRAMA / "tempos.log"
    if tempos.exists():
        for linha in tempos.read_text(encoding="utf-8", errors="replace").splitlines():
            if f"carga {numero}:" in linha:
                info.append("tempos da emissão: " + linha.split(": ", 1)[1])
    cel, problema = celular(numero)
    eventos += cel
    cancelada = (ler_json(PROGRAMA / "canceladas_emitidas.json", {}) or {}).get(numero)

    print(f"=== Carga {numero} ===")
    for x in info:
        print(x)
    situacao = {k: diario[k] for k in ("etapa", "aviso", "pedido", "zap", "fora", "celular", "gw_erro") if diario.get(k) not in (None, "", [], False)}
    if situacao:
        print("diário:", json.dumps(situacao, ensure_ascii=False))
    if cancelada:
        print("cancelada depois de emitida:", json.dumps(cancelada, ensure_ascii=False))
    if problema:
        print("celular:", problema)
    if not eventos and not info:
        print("Nada encontrado para esta carga (o vigia.log e o ntfy guardam só os dias mais recentes).")
        return 1
    print("\n--- linha do tempo ---")
    anterior = None
    for t, texto in sorted(eventos, key=lambda x: x[0]):
        espera = f"  (+{round((t - anterior).total_seconds() / 60)} min)" if anterior and (t - anterior).total_seconds() >= 600 else ""
        print(f"{t:%d/%m %H:%M:%S}  {texto}{espera}")
        anterior = t
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        print("Uso: py -3 explicar_carga.py <número da carga>")
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
