"""Lectura de parámetros por período, con cálculo y guardado de lo que falte."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from apps.clientes.models import Estudio
from apps.core import periodos
from apps.honorarios.motor import calculo

from .models import (
    AumentoEstudio, AumentoPeriodo, CriterioNomina, Origen, TablaModulos, TipoModulo, ValorModulo,
    ValorModuloEstudio,
)


class FaltaParametro(Exception):
    """Falta un dato necesario para calcular (se muestra tal cual al usuario)."""


# --- Tabla de módulos ------------------------------------------------------------

def reglas_tabla(periodo: date) -> calculo.ReglasTabla:
    tabla = TablaModulos.vigente(periodo)
    if tabla is None:
        raise FaltaParametro(f"No hay tabla de módulos vigente para {periodos.corto(periodo)}.")
    return calculo.ReglasTabla.desde_lista(
        [(f.desde_cantidad, f.alta, f.media, f.baja) for f in tabla.filas.all()],
        factor_directores=tabla.factor_directores,
        factor_casas=tabla.factor_casas_particulares,
    )


def criterio_nomina(estudio: Estudio, periodo: date) -> CriterioNomina | None:
    """Criterio de variación de nómina vigente, o None si no rige o el estudio no lo aplica."""
    if not estudio.aplica_criterio_nomina:
        return None
    return CriterioNomina.vigente(periodo)


# --- % de aumento ----------------------------------------------------------------

def porcentaje_general(periodo: date) -> Decimal:
    aumento = AumentoPeriodo.objects.filter(periodo=periodo).first()
    if aumento is None:
        raise FaltaParametro(
            f"Falta el % de aumento de {periodos.corto(periodo)} "
            f"(actualizá el IPC o cargalo a mano en Parámetros)."
        )
    return aumento.porcentaje


def porcentaje_estudio(estudio: Estudio, periodo: date) -> Decimal:
    """% base mensual del estudio: su excepción si existe, si no el general."""
    excepcion = AumentoEstudio.objects.filter(estudio=estudio, periodo=periodo).first()
    if excepcion is not None:
        return excepcion.porcentaje
    return porcentaje_general(periodo)


def porcentaje_aplicable(estudio: Estudio, periodo: date) -> tuple[Decimal, list[date]]:
    return calculo.porcentaje_aplicable(
        periodo,
        lambda p: porcentaje_estudio(estudio, p),
        frecuencia=estudio.frecuencia_ajuste,
        meses_ajuste=estudio.lista_meses_ajuste(),
    )


# --- Valores módulo --------------------------------------------------------------

def modulo_general(periodo: date, tipo: str = TipoModulo.GENERAL) -> Decimal:
    """Valor módulo general del período; si falta, lo calcula desde el último guardado."""
    existente = ValorModulo.objects.filter(periodo=periodo, tipo=tipo).first()
    if existente:
        return existente.valor
    base = ValorModulo.objects.filter(periodo__lt=periodo, tipo=tipo).order_by("-periodo").first()
    if base is None:
        raise FaltaParametro(f"No hay ningún valor módulo ({tipo.lower()}) anterior a {periodos.corto(periodo)}.")
    valor = base.valor
    for p in periodos.rango(periodos.siguiente(base.periodo), periodo):
        valor = calculo.siguiente_modulo_general(valor, porcentaje_general(p))
        ValorModulo.objects.create(periodo=p, tipo=tipo, valor=valor, origen=Origen.CALCULADO)
    return valor


def modulo_estudio(estudio: Estudio, periodo: date, categoria: str = calculo.CATEGORIA_NORMAL) -> tuple[Decimal, str]:
    """Valor módulo para la tabla de una empresa del estudio y de dónde salió."""
    if estudio.usa_modulo_general:
        tipo = TipoModulo.DIRECTORES if categoria == calculo.CATEGORIA_DIRECTORES else TipoModulo.GENERAL
        return modulo_general(periodo, tipo), f"módulo general ({tipo.lower()})"

    existente = ValorModuloEstudio.objects.filter(estudio=estudio, periodo=periodo).first()
    if existente:
        return existente.valor, "módulo del estudio"
    base = ValorModuloEstudio.objects.filter(estudio=estudio, periodo__lt=periodo).order_by("-periodo").first()
    if base is None:
        # El estudio no tiene serie propia (p. ej. Vicente): se usa el general.
        return modulo_general(periodo), "módulo general (el estudio no tiene módulo propio)"
    valor = base.valor
    for p in periodos.rango(periodos.siguiente(base.periodo), periodo):
        pct, _ = porcentaje_aplicable(estudio, p)
        valor = calculo.siguiente_modulo_estudio(valor, pct)
        ValorModuloEstudio.objects.create(estudio=estudio, periodo=p, valor=valor, origen=Origen.CALCULADO)
    return valor, "módulo del estudio"
