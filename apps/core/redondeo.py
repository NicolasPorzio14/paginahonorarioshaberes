"""Redondeos con la misma semántica que Excel, sobre Decimal.

- REDONDEAR.MAS (ROUNDUP): se aleja de cero.
- REDONDEAR.MENOS (ROUNDDOWN): se acerca a cero.
- REDONDEAR (ROUND): mitad hacia afuera de cero.

`digitos` funciona igual que en Excel: 0 = entero, -1 = decena, -2 = centena, 2 = centavos.
"""
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal

ARRIBA = "ARRIBA"
ABAJO = "ABAJO"
NORMAL = "NORMAL"
SIN_REDONDEO = "SIN"

MODOS = [
    (ARRIBA, "Hacia arriba (REDONDEAR.MAS)"),
    (ABAJO, "Hacia abajo (REDONDEAR.MENOS)"),
    (NORMAL, "Normal (REDONDEAR)"),
    (SIN_REDONDEO, "Sin redondeo"),
]

DIGITOS = [
    (2, "Centavos"),
    (0, "Pesos"),
    (-1, "Decenas"),
    (-2, "Centenas"),
    (-3, "Miles"),
]

_DECIMAL_ROUNDING = {ARRIBA: ROUND_UP, ABAJO: ROUND_DOWN, NORMAL: ROUND_HALF_UP}
CENTAVOS = Decimal("0.01")


def a_decimal(valor) -> Decimal:
    if isinstance(valor, Decimal):
        return valor
    if valor is None:
        return Decimal(0)
    if isinstance(valor, float):
        # repr evita arrastrar la representación binaria completa del float.
        return Decimal(repr(valor))
    return Decimal(valor)


def redondear(valor, digitos: int = 0, modo: str = ARRIBA) -> Decimal:
    """Redondea como Excel y devuelve siempre un Decimal con 2 decimales."""
    valor = a_decimal(valor)
    if modo == SIN_REDONDEO:
        return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)
    exponente = Decimal(1).scaleb(-digitos)  # 0 -> 1, -2 -> 1E+2, 2 -> 0.01
    redondeado = valor.quantize(exponente, rounding=_DECIMAL_ROUNDING[modo])
    return redondeado.quantize(CENTAVOS)
