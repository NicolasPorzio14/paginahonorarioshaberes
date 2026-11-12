"""Formatos argentinos para plantillas: {{ importe|pesos }}, {{ fraccion|pct }}, {{ periodo|mes }}."""
from decimal import Decimal, InvalidOperation

from django import template

from apps.core import periodos

register = template.Library()


def _miles(valor: Decimal, decimales: int) -> str:
    texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


@register.filter
def pesos(valor, decimales=0):
    if valor is None or valor == "":
        return "—"
    try:
        valor = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError):
        return valor
    return f"$ {_miles(valor, int(decimales))}"


@register.filter
def numero(valor, decimales=0):
    if valor is None or valor == "":
        return "—"
    try:
        return _miles(Decimal(valor), int(decimales))
    except (InvalidOperation, TypeError, ValueError):
        return valor


@register.filter
def pct(valor, decimales=2):
    if valor is None or valor == "":
        return "—"
    try:
        return f"{_miles(Decimal(valor) * 100, int(decimales))} %"
    except (InvalidOperation, TypeError, ValueError):
        return valor


@register.filter
def mes(valor):
    if not valor:
        return "—"
    return periodos.etiqueta(valor)


@register.filter
def mes_corto(valor):
    if not valor:
        return "—"
    return periodos.corto(valor)


@register.filter
def iso_mes(valor):
    """Para URLs: 2026-10."""
    return f"{valor.year}-{valor.month:02d}" if valor else ""


@register.filter
def get(diccionario, clave):
    try:
        return diccionario.get(clave)
    except AttributeError:
        return None
