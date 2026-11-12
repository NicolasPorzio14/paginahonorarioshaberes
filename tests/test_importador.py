import os
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from apps.core.redondeo import ABAJO, ARRIBA, SIN_REDONDEO
from apps.migracion.importador import (
    HojaEstudio, ajuste_desde_texto, regla_desde_formula, serie_comun_porcentajes, tipo_formula,
)
from apps.migracion.normalizar import clave, similitud


@pytest.mark.parametrize("formula,esperado", [
    ("=ROUNDUP((BT8/BS8*(1+$BU$4)*BU8),-2)", (-2, ARRIBA)),
    ('=IF($AB9=0,0,ROUNDDOWN(IF($C9="DIRECTORES",BR9*BR$5*11,1),-1))', (-1, ABAJO)),
    ("=ROUNDUP(IF($C8=\"X\",1,G8/F$5*H$5/F8*H8),0)", (0, ARRIBA)),
    ("=+BQ13/BP13*BR13*(1+BR4)", (0, SIN_REDONDEO)),
    (12345, None),
])
def test_regla_de_redondeo(formula, esperado):
    assert regla_desde_formula(formula) == esperado


@pytest.mark.parametrize("contenido,tipo", [
    ("=ROUNDUP(IF($D8=\"BAJA\",LOOKUP(G8,DATOS!$B$12:$B$26,DATOS!$E$12:$E$26)*G8*G$5),-2)", "TABLA"),
    ("=ROUNDUP((BT8/BS8*(1+$BU$4)*BU8),-2)", "ARRASTRE"),
    ("=+BQ9", "OTRA"),
    (101000, "VALOR"),
])
def test_tipo_formula(contenido, tipo):
    assert tipo_formula(contenido) == tipo


@pytest.mark.parametrize("texto,esperado", [
    ("15% más", Decimal("0.15")), ("5 % menos", Decimal("-0.05")), ("11,24 % menos", Decimal("-0.1124")),
    ("11,3 % más", Decimal("0.113")), ("VICKY", None), ("", None),
])
def test_ajuste_desde_texto(texto, esperado):
    assert ajuste_desde_texto(texto) == esperado


def test_serie_comun_toma_el_valor_mas_frecuente_e_ignora_ceros():
    def hoja(pcts):
        return HojaEstudio("x", [], pcts, {}, [])
    p = date(2026, 10, 1)
    serie = serie_comun_porcentajes([hoja({p: 0.019}), hoja({p: 0.019}), hoja({p: 0.0}), hoja({p: 0.02})])
    assert serie[p] == 0.019


def test_normalizacion_de_nombres():
    assert clave("SHISAT S.R.L.") == "SHISAT"
    assert similitud("MAVER ALEJANDRO", "ALEJANDRO DANIEL MAVER (HMS)") >= 0.86
    assert similitud("ESTUDIO PYL", "PYL") >= 0.9
    assert similitud("GEMED S.R.L.", "TOMICH") < 0.5


EXCEL = Path(__file__).resolve().parent.parent / "HONORARIOS 2026.xlsx"


@pytest.mark.skipif(
    os.environ.get("RUN_EXCEL_TESTS") != "1" or not EXCEL.exists(),
    reason="Migración completa: tarda ~40 s. Correr con RUN_EXCEL_TESTS=1 y el Excel en la raíz.",
)
@pytest.mark.django_db
def test_migracion_completa_y_validacion():
    from apps.honorarios.validacion import validar
    from apps.migracion.importador import ImportadorExcel

    ImportadorExcel(str(EXCEL), log=lambda *_: None).importar()
    r = validar(date(2024, 2, 1), date(2026, 10, 1))
    assert r.total > 3000
    assert r.coinciden / r.total > 0.95
