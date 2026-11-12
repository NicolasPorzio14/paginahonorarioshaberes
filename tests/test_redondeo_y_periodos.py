from datetime import date, datetime
from decimal import Decimal

import pytest

from apps.core import periodos
from apps.core.redondeo import ABAJO, ARRIBA, NORMAL, SIN_REDONDEO, redondear


@pytest.mark.parametrize("valor,digitos,modo,esperado", [
    ("158883.2", 0, ARRIBA, "158884"),      # REDONDEAR.MAS(x;0)
    ("225397.5", -2, ARRIBA, "225400"),     # REDONDEAR.MAS(x;-2)
    ("225300", -2, ARRIBA, "225300"),       # ya es múltiplo: no sube
    ("2215009", -1, ABAJO, "2215000"),      # REDONDEAR.MENOS(x;-1)
    ("45304", -1, NORMAL, "45300"),
    ("45305", -1, NORMAL, "45310"),         # mitad hacia afuera, como Excel
    ("-10.5", 0, ARRIBA, "-11"),            # ROUNDUP se aleja de cero
    ("-10.5", 0, ABAJO, "-10"),
    ("1234.567", 0, SIN_REDONDEO, "1234.57"),
])
def test_redondeo_como_excel(valor, digitos, modo, esperado):
    assert redondear(Decimal(valor), digitos, modo) == Decimal(esperado)


def test_redondear_float_no_arrastra_error_binario():
    # 0.1 + 0.2 = 0.30000000000000004 en float; REDONDEAR.MAS a 1 decimal debe dar 0,3... con repr da 0.4
    assert redondear(1.15 * 100, 0, ARRIBA) == Decimal("115")


def test_periodos():
    assert periodos.normalizar("2026-10") == date(2026, 10, 1)
    assert periodos.normalizar("10/2026") == date(2026, 10, 1)
    assert periodos.normalizar(datetime(2026, 9, 30)) == date(2026, 9, 1)
    assert periodos.anterior(date(2026, 1, 1)) == date(2025, 12, 1)
    assert periodos.sumar_meses(date(2026, 10, 1), -3) == date(2026, 7, 1)
    assert list(periodos.rango(date(2025, 11, 1), date(2026, 2, 1)))[-1] == date(2026, 2, 1)
    assert periodos.etiqueta(date(2026, 10, 1)) == "Octubre 2026"
