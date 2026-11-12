"""Fórmulas puras, con casos sacados del Excel HONORARIOS 2026."""
from datetime import date
from decimal import Decimal

import pytest

from apps.core.redondeo import ABAJO, ARRIBA, redondear
from apps.honorarios.motor import calculo

from .conftest import TABLA_DATOS

REGLAS = calculo.ReglasTabla.desde_lista(TABLA_DATOS)


@pytest.mark.parametrize("cantidad,complejidad,esperado", [
    (1, "BAJA", 15), (2, "BAJA", 10), (9, "BAJA", 6), (10, "BAJA", 5.5), (19, "BAJA", 5.5), (20, "BAJA", 5),
    (100, "MEDIA", 5), (122, "ALTA", 6), (10000, "ALTA", 5),
])
def test_modulos_por_empleado_como_lookup(cantidad, complejidad, esperado):
    assert calculo.modulos_por_empleado(REGLAS, cantidad, complejidad) == Decimal(str(esperado))


def test_arranque_hoja_calculo_100_empleados_media():
    # CÁLCULO!D7: REDONDEAR.MENOS(5 × 100 × 4430; -1) = 2.215.000 ; costo por empleado 22.150
    r = calculo.honorario_por_tabla(REGLAS, 100, "MEDIA", Decimal("4430"))
    assert redondear(r.importe, -1, ABAJO) == Decimal("2215000")


def test_tabla_con_descuento_y_ajuste():
    r = calculo.honorario_por_tabla(REGLAS, 1, "BAJA", Decimal("1000"), ajuste_pct=Decimal("-0.14"), descuento_pct=Decimal("0.2"))
    assert r.importe == Decimal("15") * 1000 * Decimal("0.86") * Decimal("0.8")


def test_directores_y_casas_particulares_usan_factor_fijo():
    assert calculo.honorario_por_tabla(REGLAS, 3, "BAJA", 100, categoria=calculo.CATEGORIA_DIRECTORES).importe == 3300
    assert calculo.honorario_por_tabla(REGLAS, 1, "BAJA", 100, categoria=calculo.CATEGORIA_CASAS).importe == 800


def test_indexado_gemed_martinez_dic_2025():
    # 155.008 con 9 empleados, +2,5 %, 9 empleados -> 158.883,2 -> REDONDEAR.MAS = 158.884
    r = calculo.honorario_indexado(Decimal("155008"), 9, 9, Decimal("0.025"))
    assert redondear(r.importe, 0, ARRIBA) == Decimal("158884")


def test_indexado_7_y_511_haberes():
    # REDONDEAR.MAS(219.900 / 13 × 1,025 × 13; -2) = 225.400
    r = calculo.honorario_indexado(Decimal("219900"), 13, 13, Decimal("0.025"))
    assert redondear(r.importe, -2, ARRIBA) == Decimal("225400")


def test_indexado_con_cambio_de_dotacion_mantiene_valor_unitario():
    r = calculo.honorario_indexado(Decimal("1000"), 10, 12, Decimal("0"))
    assert r.importe == Decimal("1200")


def test_indexado_sin_base_falla():
    with pytest.raises(ValueError):
        calculo.honorario_indexado(Decimal("1000"), 0, 5, Decimal("0.01"))


def test_porcentaje_trimestral_suma_los_tres_meses_anteriores():
    pcts = {date(2026, 7, 1): Decimal("0.019"), date(2026, 8, 1): Decimal("0.021"), date(2026, 9, 1): Decimal("0.017")}
    total, usados = calculo.porcentaje_aplicable(date(2026, 10, 1), pcts.__getitem__, "TRIMESTRAL", (1, 4, 7, 10))
    assert total == Decimal("0.057")
    assert usados == [date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1)]
    cero, _ = calculo.porcentaje_aplicable(date(2026, 11, 1), pcts.__getitem__, "TRIMESTRAL", (1, 4, 7, 10))
    assert cero == 0


def test_modulo_general_redondea_hacia_arriba():
    # DATOS: REDONDEAR.MAS(4343 × 1,02; 0) = 4430
    assert calculo.siguiente_modulo_general(Decimal("4343"), Decimal("0.02")) == Decimal("4430")


def test_criterio_de_nomina_ejemplo_del_mail():
    r = calculo.honorario_por_nomina(Decimal("23543.267142857"), 162, 130, Decimal("0.15"), Decimal("0.15"))
    assert r.aplica and r.valor_unitario == Decimal("23543.27") and r.valor_adicional == Decimal("20011.78")
    assert r.importe == Decimal("3701002.06")


@pytest.mark.parametrize("cantidad,aplica", [(149, False), (150, True)])  # 130 × 1,15 = 149,5
def test_criterio_de_nomina_umbral_estricto(cantidad, aplica):
    assert calculo.honorario_por_nomina(100, cantidad, 130, Decimal("0.15"), Decimal("0.15")).aplica is aplica


def test_criterio_sin_nomina_inicial_no_aplica():
    r = calculo.honorario_por_nomina(Decimal("100"), 500, None, Decimal("0.15"), Decimal("0.15"))
    assert not r.aplica and r.importe == Decimal("50000")


def test_blanqueo_igual_que_el_excel():
    # CÁLCULO!H17: 10 empleados × 12 períodos × 22.150 × (1 − 20 %) = 2.126.400
    assert calculo.honorario_blanqueo(10, 12, Decimal("22150"), Decimal("0.2")) == Decimal("2126400")
