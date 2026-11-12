"""Formato argentino de números para textos (sin dependencias de Django)."""
from decimal import Decimal


def _miles(valor: Decimal, decimales: int) -> str:
    return f"{valor:,.{decimales}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(valor, decimales: int = 2) -> str:
    """0.019 -> '1,90 %'."""
    if valor is None:
        return "—"
    return f"{_miles(Decimal(valor) * 100, decimales)} %"


def pesos(valor, decimales: int = 0) -> str:
    """3701002.06 -> '$ 3.701.002'."""
    if valor is None:
        return "—"
    return f"$ {_miles(Decimal(valor), decimales)}"
