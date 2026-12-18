"""Tomada e bateria do notebook (pedido do usuario em 18/12/2026).

Entre 13/12 e 18/12/2026 o notebook entrou em suspensao por bateria fraca 4 vezes, quase sempre de madrugada e fora da tomada:
a Central parou junto (ate 5 horas). Aqui so se le o estado do Windows; quem avisa e a Central (central.precisa)."""
import ctypes

FORA, POUCA = 10 * 60, 20  # segundos fora da tomada antes de avisar; porcentagem da bateria que e aviso a parte


class _Status(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]


def estado():
    """(na_tomada, porcentagem). na_tomada None = nao se sabe (sem bateria, erro); porcentagem None = nao se sabe."""
    s = _Status()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None, None
    except Exception:
        return None, None
    if s.BatteryFlag == 128 or s.ACLineStatus == 255:  # computador sem bateria ou estado desconhecido
        return None, None
    return s.ACLineStatus == 1, None if s.BatteryLifePercent == 255 else int(s.BatteryLifePercent)


class Vigia:
    """Guarda desde quando o notebook esta fora da tomada e diz o que avisar: {chave: frase}."""

    def __init__(self, ler=estado):
        self.ler, self.desde = ler, None

    def avisos(self, agora):
        na_tomada, pct = self.ler()
        if na_tomada is not False:
            self.desde = None
            return {}
        self.desde = self.desde or agora
        bateria = f" (bateria em {pct}%)" if pct is not None else ""
        r = {}
        if agora - self.desde >= FORA:
            r["tomada"] = f"Notebook fora da tomada{bateria}. A Central para quando a bateria acabar."
        if pct is not None and pct <= POUCA:
            r["bateria"] = f"Bateria do notebook em {pct}%. Ligue o carregador: a Central vai parar."
        return r
