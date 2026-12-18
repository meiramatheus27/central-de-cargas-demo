"""Confere o CT-e emitido lendo o PDF (DACTE) e o do MDF-e (DAMDFE) que a emissao ja baixou na pasta da placa.

Pedido do usuario (18/12/2026), depois de erros vistos tarde demais: um CT-e para a Paraiba saiu isento quando
deveria ter 12% de ICMS, e outro CT-e (e o MDF-e dele) saiu na OBS com o nome de uma loja no lugar de outra.
So le e compara: nunca corrige nada no GW. O resultado vai para o diario da carga (emissao/<n>.json, campo "dacte").

Compara com o que deveria ter saido:
- frete (resumo.json, ou historico.json) com VALOR FRETE e VALOR TOTAL DO SERVICO;
- ICMS: inicio e termino em PE = "ICMS com isencao" (40) e zerado; outro estado = "ICMS Normal" (00), 12% sobre o frete;
- destinatario: CNPJ da ultima loja da rota (lojas.csv) e UF igual a do termino;
- OBS: placa, romaneio e "<qtd> NFS LJ <nome>" na ordem e com os nomes do Fast Delivery (Cargas/<n>.json);
- notas: as chaves do CT-e sao as da carga, menos as do outro CNPJ deixadas de fora ("fora" no diario);
- MDF-e (se o PDF estiver la): placa, motorista, quantidade de notas e OBS.

O PDF do GW (JasperReports + iText) e lido sem biblioteca nova: so zlib, que vem com o Python.
Uso: py -3 dacte.py <carga> [pdf do CT-e] [pdf do MDF-e]   (so mostra; nao grava nada)
"""
import csv
import json
import re
import sys
import zlib
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ICMS_FORA = Decimal(12)
UF_CASA = "PE"
# nomes curtos (sem placa, valor, loja ou motorista) que podem ir para o celular
CAMPOS = {"frete": "frete", "icms": "ICMS", "destino": "destinatário", "obs": "OBS", "notas": "notas",
          "placa": "placa", "motorista": "motorista", "numero": "número do CT-e", "mdfe": "MDF-e", "leitura": "leitura do PDF"}


# ------------------------------------------------------------------ leitura do PDF
def _objetos(d):
    return {int(m.group(1)): m.group(2) for m in re.finditer(rb"(\d+) 0 obj(.*?)endobj", d, re.S)}


def _stream(b):
    m = re.search(rb"stream\r?\n", b)
    if not m:
        return b""
    bruto = b[m.end():]
    bruto = bruto[:bruto.rfind(b"endstream")]
    if b"FlateDecode" in b[:m.start()]:
        return zlib.decompressobj().decompress(bruto)
    return bruto


def _cmap(txt):
    """Tabela codigo -> letra da fonte (ToUnicode)."""
    mapa = {}
    for bloco in re.findall(rb"beginbfrange(.*?)endbfrange", txt, re.S):
        for a, b, c in re.findall(rb"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>", bloco):
            a, b, c = int(a, 16), int(b, 16), int(c, 16)
            for i in range(b - a + 1):
                mapa[a + i] = chr(c + i)
    for bloco in re.findall(rb"beginbfchar(.*?)endbfchar", txt, re.S):
        for a, c in re.findall(rb"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>", bloco):
            mapa[int(a, 16)] = bytes.fromhex(c.decode()).decode("utf-16-be", "replace")
    return mapa


ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f"}


def _literal(s, i):
    """Texto entre parenteses a partir de s[i] == '('. Devolve (bytes, posicao depois do ')')."""
    out, nivel, i = bytearray(), 1, i + 1
    while i < len(s):
        ch = s[i]
        if ch == 0x5C:  # barra invertida
            i += 1
            e = s[i]
            if e in b"01234567":
                j = i
                while j < i + 3 and j < len(s) and s[j] in b"01234567":
                    j += 1
                out.append(int(s[i:j], 8) & 255)
                i = j
                continue
            if e not in b"\r\n":
                out += ESCAPES.get(e, bytes([e]))
            i += 1
            continue
        if ch == 0x28:
            nivel += 1
        elif ch == 0x29:
            nivel -= 1
            if nivel == 0:
                return bytes(out), i + 1
        out.append(ch)
        i += 1
    return bytes(out), i


PALAVRA = re.compile(rb"/?[^\s()<>\[\]/]+")


def pedacos(caminho):
    """[(pagina, x, y, texto)] de cada texto escrito no PDF."""
    d = Path(caminho).read_bytes()
    objs = _objetos(d)
    fontes = {}
    for n, b in objs.items():
        m = re.search(rb"/ToUnicode (\d+) 0 R", b)
        if m and int(m.group(1)) in objs:
            fontes[n] = _cmap(_stream(objs[int(m.group(1))]))
    raiz = next((v for v in objs.values() if re.search(rb"/Type\s*/Pages", v)), b"")
    kids = re.search(rb"/Kids\s*\[([^\]]*)\]", raiz)
    ordem = [int(x) for x in re.findall(rb"(\d+) 0 R", kids.group(1))] if kids else []
    res = []
    for pg, n in enumerate(ordem, 1):
        b = objs.get(n, b"")
        nomes = {k.decode(): int(v) for k, v in re.findall(rb"/(F\d+) (\d+) 0 R", b)}
        conts = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+ 0 R)", b)
        if not conts:
            continue
        cs = b"".join(_stream(objs[int(x)]) for x in re.findall(rb"(\d+) 0 R", conts.group(1)) if int(x) in objs)
        fonte, x, y, i, pilha = {}, 0.0, 0.0, 0, []
        while i < len(cs):
            ch = cs[i]
            if ch in b" \r\n\t\f":
                i += 1
            elif ch == 0x28:
                lit, i = _literal(cs, i)
                pilha.append(lit)
            elif ch == 0x3C and cs[i:i + 2] != b"<<":
                j = cs.find(b">", i)
                j = len(cs) if j < 0 else j
                try:
                    pilha.append(bytes.fromhex(cs[i + 1:j].decode()))
                except ValueError:
                    pilha.append(b"")
                i = j + 1
            elif ch == 0x5B:  # [ ... ] TJ
                j, partes = i + 1, []
                while j < len(cs) and cs[j] != 0x5D:
                    if cs[j] == 0x28:
                        lit, j = _literal(cs, j)
                        partes.append(lit)
                    else:
                        j += 1
                pilha.append(b"".join(partes))
                i = j + 1
            else:
                m = PALAVRA.match(cs, i)
                if not m:
                    i += 1
                    continue
                tok, i = m.group(0), m.end()
                try:
                    if tok == b"Tf" and len(pilha) >= 2:
                        fonte = fontes.get(nomes.get(pilha[-2].decode("latin-1").lstrip("/"), -1), {})
                    elif tok == b"Tm" and len(pilha) >= 2:
                        x, y = float(pilha[-2]), float(pilha[-1])
                    elif tok == b"Td" and len(pilha) >= 2:
                        x, y = x + float(pilha[-2]), y + float(pilha[-1])
                    elif tok in (b"Tj", b"TJ") and pilha:
                        bs = pilha[-1]
                        txt = "".join(fonte.get(bs[k] << 8 | bs[k + 1], "") for k in range(0, len(bs) - 1, 2))
                        if txt.strip():
                            res.append((pg, x, y, " ".join(txt.split())))
                except (ValueError, TypeError):
                    pass
                if tok[:1] in b"0123456789-./":
                    pilha.append(tok)
                else:
                    pilha = []
    return res


# ------------------------------------------------------------------ o que o PDF diz
class Folha:
    """Textos de uma pagina, com procura por rotulo e pelo valor logo abaixo ou ao lado."""

    def __init__(self, itens):
        self.itens = sorted(itens, key=lambda p: (-p[1], p[0]))  # (x, y, texto), de cima para baixo

    def rotulo(self, texto, n=0):
        achados = [p for p in self.itens if p[2].upper() == texto.upper()]
        return achados[n] if len(achados) > n else None

    def abaixo(self, r, ate=14, largura=20):
        if not r:
            return ""
        return next((p[2] for p in self.itens if r[1] - ate < p[1] < r[1] - 2 and abs(p[0] - r[0]) < largura), "")

    def linha(self, y, folga=1.5):
        return sorted((p for p in self.itens if abs(p[1] - y) < folga), key=lambda p: p[0])

    def entre(self, topo, fundo, x_min=0, x_max=9999):
        """Textos com topo > y > fundo, em ordem de leitura."""
        return [p[2] for p in self.itens if fundo < p[1] < topo and x_min <= p[0] < x_max]


def dinheiro(t):
    t = (t or "").replace("R$", "").replace("%", "").strip()
    try:
        return Decimal(t.replace(".", "").replace(",", ".")) if t else None
    except InvalidOperation:
        return None


def ler_dacte(caminho):
    """O que interessa do DACTE: numero, frete, ICMS, prestacao, destinatario, OBS e chaves das notas."""
    tudo = pedacos(caminho)
    if not tudo:
        raise ValueError("PDF sem texto")
    f = Folha([(x, y, t) for pg, x, y, t in tudo if pg == 1])
    r = {}
    numeros = [t for _, _, _, t in tudo if re.fullmatch(r"\d{6}", t)]
    r["numero"] = str(int(numeros[0])) if numeros else ""
    for chave, rot in (("inicio", "INÍCIO DA PRESTAÇÃO"), ("termino", "TÉRMINO DA PRESTAÇÃO")):
        v = f.abaixo(f.rotulo(rot))
        m = re.search(r"-\s*([A-Z]{2})\s*$", v)
        r[chave], r[chave + "_uf"] = v, (m.group(1) if m else "")
    # destinatario: o segundo bloco (coluna da direita) de CPF/CNPJ e UF
    dest = f.rotulo("DESTINATÁRIO")
    r["dest_cnpj"] = r["dest_uf"] = ""
    if dest:
        for rot, campo in (("CPF/CNPJ", "dest_cnpj"), ("UF", "dest_uf")):
            lab = next((p for p in f.itens if p[2] == rot and abs(p[0] - dest[0]) < 8 and dest[1] - 50 < p[1] < dest[1]), None)
            if lab:
                v = [p[2] for p in f.linha(lab[1], 2) if lab[0] + 10 < p[0] < lab[0] + 150]
                r[campo] = v[0] if v else ""
    r["dest_cnpj"] = re.sub(r"\D", "", r["dest_cnpj"])
    # frete
    fr = f.rotulo("VALOR FRETE")
    r["frete"] = dinheiro(next((p[2] for p in f.linha(fr[1]) if fr[0] < p[0] < fr[0] + 125), "")) if fr else None
    tot = f.rotulo("VALOR TOTAL DO SERVIÇO")
    r["total"] = dinheiro(next((p[2] for p in f.itens if tot[1] - 14 < p[1] < tot[1] - 2 and p[0] > tot[0] + 40), "")) if tot else None
    # ICMS: a linha de valores logo abaixo dos rotulos, cada valor na coluna do seu rotulo
    cl = f.rotulo("CLASSIFICAÇÃO TRIBUTÁRIA DO SERVIÇO")
    r["icms_tipo"], r["icms_base"], r["icms_aliquota"], r["icms_valor"] = "", None, None, None
    if cl:
        r["icms_tipo"] = f.abaixo(cl, 12, 10)
        y = next((p[1] for p in f.itens if p[2] == r["icms_tipo"] and cl[1] - 12 < p[1] < cl[1]), cl[1] - 7)
        colunas = sorted((p for p in f.linha(cl[1]) if p[0] > cl[0] + 50), key=lambda p: p[0])
        valores = [p for p in f.linha(y) if p[0] > cl[0] + 50]
        nomes = {"BASE DE CÁLCULO": "icms_base", "ALIQUOTA DO ICMS": "icms_aliquota", "ALÍQUOTA DO ICMS": "icms_aliquota", "VALOR DO ICMS": "icms_valor"}
        for i, col in enumerate(colunas):
            fim = colunas[i + 1][0] if i + 1 < len(colunas) else 9999
            v = next((p[2] for p in valores if col[0] <= p[0] < fim), "")  # o valor fica alinhado a direita, dentro da coluna
            if col[2].upper() in nomes:
                r[nomes[col[2].upper()]] = dinheiro(v)
    # OBS: o que estiver entre OBSERVACOES GERAIS e o bloco do modal, na coluna da esquerda
    ob, modal = f.rotulo("OBSERVAÇÕES GERAIS"), f.rotulo("INFORMAÇÕES ESPECÍFICAS DO MODAL RODOVIÁRIO")
    r["obs"] = " ".join(f.entre(ob[1] - 1, modal[1] if modal else 0, 0, 300)) if ob else ""
    r["chaves"] = sorted(set(re.findall(r"CHAVE:\s*(\d{44})", " ".join(t for _, _, _, t in tudo))))
    m = re.search(r"\d{4}( \d{4}){10}", " ".join(t for _, _, _, t in tudo))
    r["chave_cte"] = m.group(0).replace(" ", "") if m else ""
    return r


def ler_damdfe(caminho):
    """Placas, motorista, quantidade de notas e OBS do PDF do MDF-e."""
    tudo = pedacos(caminho)
    if not tudo:
        raise ValueError("PDF sem texto")
    f = Folha([(x, y, t) for pg, x, y, t in tudo if pg == 1])
    r = {"placas": [], "motoristas": [], "notas": None, "obs": ""}
    pl, nome = f.rotulo("Placas"), f.rotulo("Nome")
    fim = f.rotulo("Vale Pedágio")
    fundo = fim[1] if fim else 0
    if pl:
        r["placas"] = [t for t in f.entre(pl[1] - 1, fundo, pl[0] - 5, pl[0] + 60) if re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]\d\d", t)]
    if nome:
        r["motoristas"] = f.entre(nome[1] - 1, fundo, nome[0] - 5, 9999)
    q = f.rotulo("Qtd.NF-e")
    if q:
        r["notas"] = int(f.abaixo(q, 25, 20) or 0) or None
    ob = f.rotulo("Observação")
    if ob:
        r["obs"] = " ".join(f.entre(ob[1] - 1, 0, ob[0] - 5, 9999))
    return r


# ------------------------------------------------------------------ o que deveria ter saido
def _json(arq, padrao):
    try:
        return json.loads(Path(arq).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return padrao


def _cargas(base):
    for p in (base / "Programa" / "Cargas", base / "Cargas"):
        if p.exists():
            return p
    return base / "Programa" / "Cargas"


def _cadastro(base, nome):
    p = base / "Programa" / nome
    return p if p.exists() else base / nome


def lojas_cnpj(base):
    try:
        with open(_cadastro(base, "lojas.csv"), encoding="utf-8-sig", newline="") as f:
            return {int(l["loja"]): l["cnpj"].strip() for l in csv.DictReader(f, delimiter=";") if l.get("loja", "").strip().isdigit()}
    except OSError:
        return {}


def motorista_no_gw(base, placa, nome):
    """Nome como esta no GW (motoristas.csv, nome_no_gw), igual ao gw.motorista_no_gw."""
    try:
        with open(_cadastro(base, "motoristas.csv"), encoding="utf-8-sig", newline="") as f:
            for l in csv.DictReader(f, delimiter=";"):
                if l["carreta"].strip() == placa and nome.strip() in (l["motorista"].strip(), (l.get("nome_no_fastdelivery") or "").strip()):
                    return (l.get("nome_no_gw") or "").strip() or l["motorista"].strip()
    except (OSError, KeyError):
        pass
    return nome.strip()


def esperado(base, numero):
    """Tudo o que o CT-e da carga deveria ter. None se faltar o que comparar."""
    numero = str(numero)
    c = next((x for x in _json(base / "Programa" / "resumo.json", []) if str(x.get("Carga")) == numero), None)
    h = _json(base / "Programa" / "historico.json", {}).get(numero) or {}
    if c:
        placa, empresa, motorista, frete = c["Placa"], c["Empresa"], c["Motorista"], c["Frete"]
    elif h:
        placa, empresa, motorista, frete = h["placa"], h["empresa"], h["motorista"], h["frete"]
    else:
        return None
    j = _json(_cargas(base) / f"{numero}.json", None)
    if not j:
        return None
    e = _json(base / "Programa" / "emissao" / f"{numero}.json", {})
    todas = list(j.get("notas", [])) + list(j.get("sem_chave") or [])
    lojas = list(dict.fromkeys(int(n["loja"]) for n in todas))  # o Fast Delivery lista na ordem das entregas
    rota = [int(x) for x in j.get("rota") or []] or lojas
    lojas.sort(key=lambda l: rota.index(l) if l in rota else len(rota))
    qtd, nomes = Counter(int(n["loja"]) for n in todas), {}
    for n in todas:
        nomes.setdefault(int(n["loja"]), " ".join(str(n.get("nome_loja") or "").split()))
    obs = f"PLACA: {placa} ROMANEIO: {numero} " + " ; ".join(f"{qtd[l]} NFS LJ {nomes[l]}" for l in lojas)
    fora = {str(int(x)) for x in e.get("fora") or [] if str(x).strip().isdigit()}
    chaves = sorted(n["chave"] for n in j.get("notas", []) if n.get("chave") and str(int(n["chave"][25:34])) not in fora)
    ultima = lojas[-1] if lojas else None
    return {"numero": numero, "placa": placa, "empresa": empresa, "frete": dinheiro(frete), "obs": obs,
            "chaves": chaves, "todas_chaves": {n["chave"] for n in j.get("notas", []) if n.get("chave")},
            "destino": lojas_cnpj(base).get(ultima) or e.get("destino", ""), "nome_destino": nomes.get(ultima, ""),
            "motoristas": {x for x in (motorista_no_gw(base, placa, motorista), e.get("motorista_gw", "")) if x},
            "cavalo": e.get("cavalo", ""), "cte": str(e.get("cte") or ""), "mdfe": str(e.get("mdfe") or "")}


def pdfs(base, x):
    pasta = base / x["empresa"] / x["placa"]
    return (pasta / f"CTE {x['cte']} {x['placa']}.pdf" if x["cte"] else None,
            pasta / f"MDFE {x['mdfe']} {x['placa']}.pdf" if x["mdfe"] else None)


# ------------------------------------------------------------------ comparacao
def _junto(t):
    return re.sub(r"\s+", "", t or "").upper()


def _br(v):
    return "-" if v is None else f"{v:,.2f}".translate(str.maketrans(",.", ".,"))


def comparar(x, d, m=None):
    """[(campo, texto)] do que nao bate. x = esperado(), d = ler_dacte(), m = ler_damdfe() ou None."""
    erros = []

    def erro(campo, texto):
        erros.append((campo, texto))

    if x["cte"] and d["numero"] and d["numero"] != x["cte"]:
        erro("numero", f"o PDF é do CT-e {d['numero']}, mas a carga tem o CT-e {x['cte']}")
    # frete
    if x["frete"] is None:
        erro("frete", "frete da carga não definido para comparar")
    else:
        if d["frete"] != x["frete"]:
            erro("frete", f"frete no CT-e R$ {_br(d['frete'])}, esperado R$ {_br(x['frete'])}")
        if d["total"] is not None and d["total"] != x["frete"]:
            erro("frete", f"valor total do serviço R$ {_br(d['total'])}, esperado R$ {_br(x['frete'])}")
    # ICMS
    de, para = d["inicio_uf"], d["termino_uf"]
    tipo = d["icms_tipo"].upper()
    if not de or not para:
        erro("icms", "não foi possível ler os estados de início e término no CT-e")
    elif de == para == UF_CASA:
        if "ISEN" not in tipo or (d["icms_valor"] or 0) != 0 or (d["icms_aliquota"] or 0) != 0:
            erro("icms", f"viagem dentro de {UF_CASA}: o ICMS deveria ser isento (40) e zerado, mas saiu {d['icms_tipo'] or 'em branco'}"
                         + (f", {_br(d['icms_aliquota'])}%" if d["icms_aliquota"] else "") + (f", R$ {_br(d['icms_valor'])}" if d["icms_valor"] else ""))
    else:
        base_calc = x["frete"] if x["frete"] is not None else d["frete"]
        certo = (base_calc * ICMS_FORA / 100).quantize(Decimal("0.01")) if base_calc is not None else None
        if "NORMAL" not in tipo or d["icms_aliquota"] != ICMS_FORA or (certo is not None and d["icms_valor"] != certo):
            erro("icms", f"viagem de {de} para {para}: o ICMS deveria ser 00 - Tributada integralmente, 12% (R$ {_br(certo)}), mas saiu "
                         f"{d['icms_tipo'] or 'em branco'}" + (f", {_br(d['icms_aliquota'])}%" if d["icms_aliquota"] else "") + (f", R$ {_br(d['icms_valor'])}" if d["icms_valor"] else ""))
    # destinatario
    if x["destino"] and d["dest_cnpj"] != x["destino"]:
        erro("destino", f"destinatário com CNPJ {d['dest_cnpj'] or 'em branco'}; a última loja da rota ({x['nome_destino']}) é {x['destino']}")
    if d["dest_uf"] and para and d["dest_uf"] != para:
        erro("destino", f"destinatário em {d['dest_uf']}, mas o término da prestação é em {para}")
    # OBS
    if _junto(d["obs"]) != _junto(x["obs"]):
        erro("obs", f"OBS do CT-e: \"{d['obs'] or 'em branco'}\"; esperado: \"{x['obs']}\"")
    # notas
    tem, quer = set(d["chaves"]), set(x["chaves"])
    if tem != quer:
        estranhas = tem - x["todas_chaves"]
        texto = f"{len(tem)} notas no CT-e, esperadas {len(quer)}"
        if estranhas:
            texto += f"; {len(estranhas)} nota(s) que não são desta carga: " + ", ".join(str(int(k[25:34])) for k in sorted(estranhas))
        faltam = quer - tem
        if faltam:
            texto += "; faltam: " + ", ".join(str(int(k[25:34])) for k in sorted(faltam))
        erro("notas", texto)
    # placa (na OBS do CT-e ela ja e conferida acima; aqui a do MDF-e)
    if m is not None:
        if x["placa"] not in m["placas"]:
            erro("placa", f"MDF-e com placas {', '.join(m['placas']) or 'em branco'}, sem a {x['placa']}")
        if x["cavalo"] and m["placas"] and x["cavalo"] not in m["placas"]:
            erro("placa", f"MDF-e sem o cavalo {x['cavalo']} (placas {', '.join(m['placas'])})")
        if x["motoristas"] and not set(m["motoristas"]) & x["motoristas"]:
            erro("motorista", f"MDF-e com motorista {', '.join(m['motoristas']) or 'em branco'}, esperado {' ou '.join(sorted(x['motoristas']))}")
        if m["notas"] is not None and m["notas"] != len(quer):
            erro("notas", f"MDF-e com {m['notas']} notas, esperadas {len(quer)}")
        if _junto(x["obs"]) not in _junto(m["obs"]):
            erro("mdfe", f"OBS do MDF-e diferente da esperada: \"{x['obs']}\"")
    return erros


def conferir(base, numero, cte_pdf=None, mdfe_pdf=None):
    """{"ok": bool, "erros": [[campo, texto]], "mdfe": bool} ou None se ainda nao ha o que conferir (sem PDF do CT-e ou sem dados da carga)."""
    x = esperado(base, numero)
    if not x:
        return None
    p_cte, p_mdfe = pdfs(base, x)
    p_cte, p_mdfe = Path(cte_pdf) if cte_pdf else p_cte, Path(mdfe_pdf) if mdfe_pdf else p_mdfe
    if not p_cte or not p_cte.exists():
        return None
    try:
        d = ler_dacte(p_cte)
    except Exception as e:  # PDF diferente do esperado: avisa, nao derruba a Central
        return {"ok": False, "erros": [["leitura", f"não foi possível ler o DACTE ({type(e).__name__})"]], "mdfe": False}
    m = None
    if p_mdfe and p_mdfe.exists():
        try:
            m = ler_damdfe(p_mdfe)
        except Exception as e:
            return {"ok": False, "erros": [["leitura", f"não foi possível ler o PDF do MDF-e ({type(e).__name__})"]], "mdfe": False}
    erros = comparar(x, d, m)
    return {"ok": not erros, "erros": [list(e) for e in erros], "mdfe": m is not None}


def divergente(r):
    """O PDF foi lido e algo nao bate. Nao conseguir ler o PDF nao e divergencia: fica so no diario, no registro e no cartao."""
    return bool(r) and any(c != "leitura" for c, _ in r.get("erros", []))


def frase_celular(numero, erros):
    """Para o celular: so o numero da carga e os nomes dos campos (o canal do ntfy e publico)."""
    campos = list(dict.fromkeys(CAMPOS.get(c, c) for c, _ in erros))
    return f"Carga {numero}: divergência no CT-e ({', '.join(campos)}). Confira na Central antes de qualquer correção no GW."


def texto_windows(numero, erros):
    """Aviso do Windows (fica so neste computador): o primeiro problema; o resto esta no cartao da carga."""
    t = erros[0][1]
    t = t if len(t) <= 200 else t[:197] + "..."
    return f"Carga {numero}: {t}" + (f" (e mais {len(erros) - 1}; veja o cartão da carga)" if len(erros) > 1 else "")


def main(args):
    if not args:
        print(__doc__.strip().splitlines()[-1])
        return 2
    numero = args[0]
    r = conferir(BASE, numero, *(args[1:3]))
    if r is None:
        print(f"Carga {numero}: sem PDF do CT-e ou sem os dados da carga para comparar.")
        return 1
    if r["ok"]:
        print(f"Carga {numero}: CT-e confere" + (" (MDF-e também)." if r["mdfe"] else " (sem PDF do MDF-e)."))
        return 0
    print(f"Carga {numero}: DIVERGÊNCIA")
    for c, t in r["erros"]:
        print(f"  - {CAMPOS.get(c, c)}: {t}")
    return 3


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main(sys.argv[1:]))
