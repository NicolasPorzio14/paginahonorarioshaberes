"""Utilidades de períodos mensuales.

Un período se representa siempre como un `date` con día 1 (2026-10-01 = octubre 2026).
"""
from datetime import date, datetime

MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]


def normalizar(valor) -> date:
    """Convierte date/datetime/'YYYY-MM'/'YYYY-MM-DD'/'MM/YYYY' al primer día del mes."""
    if isinstance(valor, datetime):
        return date(valor.year, valor.month, 1)
    if isinstance(valor, date):
        return date(valor.year, valor.month, 1)
    if isinstance(valor, str):
        texto = valor.strip()
        if "/" in texto:
            mes, anio = texto.split("/")[-2:]
            return date(int(anio), int(mes), 1)
        partes = texto.split("-")
        return date(int(partes[0]), int(partes[1]), 1)
    raise ValueError(f"Período inválido: {valor!r}")


def sumar_meses(periodo: date, meses: int) -> date:
    indice = periodo.year * 12 + (periodo.month - 1) + meses
    return date(indice // 12, indice % 12 + 1, 1)


def anterior(periodo: date) -> date:
    return sumar_meses(periodo, -1)


def siguiente(periodo: date) -> date:
    return sumar_meses(periodo, 1)


def rango(desde: date, hasta: date):
    actual = normalizar(desde)
    fin = normalizar(hasta)
    while actual <= fin:
        yield actual
        actual = siguiente(actual)


def etiqueta(periodo: date) -> str:
    """'Octubre 2026'."""
    return f"{MESES[periodo.month - 1].capitalize()} {periodo.year}"


def corto(periodo: date) -> str:
    """'10/2026'."""
    return f"{periodo.month:02d}/{periodo.year}"
