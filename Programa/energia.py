"""Tomada e bateria do notebook (pedido do usuario em 18/12/2026).

Entre 13/12 e 18/12/2026 o notebook entrou em suspensao por bateria fraca 4 vezes, quase sempre de madrugada e fora da tomada:
a Central parou junto (ate 5 horas). Aqui so se le o estado do Windows; quem avisa e a Central (central.precisa)."""
import ctypes

POUCA = 10  # porcentagem da bateria, fora da tomada, que vira aviso (18/12/2026: o usuario nao quer aviso so por estar fora da tomada)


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
    """Diz o que avisar: {chave: frase}. So a bateria em POUCA% ou menos, fora da tomada."""

    def __init__(self, ler=estado):
        self.ler = ler

    def avisos(self, agora=None):
        na_tomada, pct = self.ler()
        if na_tomada is not False or pct is None or pct > POUCA:
            return {}
        return {"bateria": f"Bateria do notebook em {pct}%. Ligue o carregador: a Central vai parar."}
