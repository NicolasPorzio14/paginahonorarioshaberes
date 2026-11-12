from datetime import date
from decimal import Decimal

import pytest

from apps.clientes.models import Categoria, ModoDescuento
from apps.core.redondeo import ARRIBA
from apps.honorarios.models import EstadoHonorario, EstadoPeriodo, HonorarioMensual, OpcionHonorario, Periodo
from apps.honorarios.motor.servicio import (
    ErrorCalculo, calcular_periodo, cambiar_estado, cambiar_estado_honorarios, elegir_opcion, totales_por_estudio,
)

from .conftest import crear_dotacion, crear_empresa, crear_honorario

JUL, AGO, SEP, OCT, NOV = (date(2026, m, 1) for m in (7, 8, 9, 10, 11))


def _calcular_y_obtener(empresa, periodo=OCT):
    calcular_periodo(periodo)
    return HonorarioMensual.objects.get(empresa=empresa, periodo=periodo)


@pytest.mark.django_db
def test_formula_mensual_sin_tabla(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, nomina_inicial=10)
    crear_honorario(empresa, SEP, 10, "220236")
    crear_dotacion(empresa, SEP, 10)  # F931 de septiembre para el honorario de octubre
    h = _calcular_y_obtener(empresa)
    assert h.honorario_indexado == Decimal("224421")  # 220.236 / 10 × 1,019 × 10, hacia arriba
    assert h.honorario_final == h.honorario_indexado
    assert h.honorario_tabla is None  # la tabla ya no se calcula mes a mes
    assert h.valor_unitario_base == Decimal("22442.0484")
    assert h.periodo_dotacion == SEP


@pytest.mark.django_db
def test_sin_f931_queda_pendiente_salvo_que_se_elija_a_mano(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, nomina_inicial=8)
    crear_honorario(empresa, SEP, 8, "100000")
    r = calcular_periodo(OCT)
    assert r.sin_f931 == [str(empresa)]
    assert not HonorarioMensual.objects.filter(empresa=empresa, periodo=OCT).exists()
    # Seleccionada a mano: se calcula con la cantidad del mes anterior y queda el aviso.
    calcular_periodo(OCT, sin_f931_usar_anterior=True)
    h = HonorarioMensual.objects.get(empresa=empresa, periodo=OCT)
    assert h.cantidad == 8
    assert any(a["codigo"] == "SIN_DOTACION" for a in h.alertas)


@pytest.mark.django_db
def test_gutierrez_usa_el_f931_del_mismo_mes(estudio_martinez):
    estudio_martinez.dotacion_mismo_mes = True
    estudio_martinez.save()
    empresa = crear_empresa(estudio_martinez, nomina_inicial=10)
    crear_honorario(empresa, SEP, 10, "100000")
    crear_dotacion(empresa, SEP, 99)   # F931 de septiembre: no corresponde
    crear_dotacion(empresa, OCT, 11)   # F931 de octubre: es el que usa
    h = _calcular_y_obtener(empresa)
    assert h.cantidad == 11 and h.periodo_dotacion == OCT


# --- Criterio de variación de nómina (mail de HABERES, nov-2026) ---------------------

@pytest.fixture
def fermosa(estudio_martinez):
    """FERMOSA (directo de HABERES): alta en jul-2026 con 130 empleados; redondeo a la centena."""
    estudio_martinez.es_directo = True
    estudio_martinez.descuento_pct = 0
    estudio_martinez.descuento_modo = ModoDescuento.NINGUNO
    estudio_martinez.redondeo_digitos = -2
    estudio_martinez.redondeo_modo = ARRIBA
    estudio_martinez.save()
    empresa = crear_empresa(estudio_martinez, "FERMOSA", nomina_inicial=130)
    crear_honorario(empresa, SEP, 140, "3234600")
    return empresa


@pytest.mark.django_db
def test_ejemplo_del_mail_fermosa_octubre(fermosa):
    # Mail: 130 × $23.543,27 + 32 × $20.011,78 = $3.701.002,06 -> redondeo de HABERES a la centena.
    crear_dotacion(fermosa, SEP, 162)
    h = _calcular_y_obtener(fermosa)
    assert h.valor_unitario_base == Decimal("23543.27")
    assert Decimal(h.detalle["criterio_nomina"]["valor_adicional"]) == Decimal("20011.78")
    assert h.honorario_final == Decimal("3701100")
    assert any(a["codigo"] == "CRITERIO_NOMINA" for a in h.alertas)


@pytest.mark.django_db
def test_hasta_el_15_por_ciento_no_aplica(fermosa):
    crear_dotacion(fermosa, SEP, 149)  # 149 / 130 = +14,6 %
    h = _calcular_y_obtener(fermosa)
    assert "criterio_nomina" not in h.detalle
    assert h.honorario_final == Decimal("3508000")  # REDONDEAR.MAS(23.543,267… × 149; -2)


@pytest.mark.django_db
def test_al_cruzar_el_15_por_ciento_hay_escalon_literal(fermosa):
    # 150 / 130 = +15,4 %: 130 × 23.543,27 + 20 × 20.011,78 = 3.460.860,70 -> 3.460.900 (menos que con 149).
    crear_dotacion(fermosa, SEP, 150)
    h = _calcular_y_obtener(fermosa)
    assert h.honorario_final == Decimal("3460900")


@pytest.mark.django_db
def test_mes_siguiente_parte_del_valor_por_empleado_y_no_de_honorario_sobre_q(fermosa):
    crear_dotacion(fermosa, SEP, 162)
    calcular_periodo(OCT)
    crear_dotacion(fermosa, OCT, 162)
    from apps.parametros.models import AumentoPeriodo
    AumentoPeriodo.objects.create(periodo=NOV, porcentaje=Decimal("0.02"))
    h = _calcular_y_obtener(fermosa, NOV)
    # 23.543,27 × 1,02 = 24.014,1354 -> 24.014,14; adicionales 20.412,02
    assert h.valor_unitario_base == Decimal("24014.14")
    assert h.honorario_final == Decimal("3775100")  # 130 × 24.014,14 + 32 × 20.412,02 = 3.775.022,84


@pytest.mark.django_db
def test_criterio_desactivado_en_el_estudio(fermosa):
    fermosa.estudio.aplica_criterio_nomina = False
    fermosa.estudio.save()
    crear_dotacion(fermosa, SEP, 162)
    h = _calcular_y_obtener(fermosa)
    assert "criterio_nomina" not in h.detalle
    assert h.honorario_final == Decimal("3814100")  # 23.543,267… × 162, a la centena


@pytest.mark.django_db
def test_criterio_no_rige_antes_de_octubre_2026(fermosa):
    crear_honorario(fermosa, AGO, 140, "3180500")
    crear_dotacion(fermosa, AGO, 162)
    h = _calcular_y_obtener(fermosa, SEP)
    assert "criterio_nomina" not in h.detalle


# --- Alta y reingreso ----------------------------------------------------------------

@pytest.mark.django_db
def test_alta_por_tabla_y_toma_la_nomina_inicial(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, "NUEVA SA")
    crear_dotacion(empresa, SEP, 4)
    h = _calcular_y_obtener(empresa)
    assert h.honorario_indexado is None and h.opcion_elegida == OpcionHonorario.TABLA
    assert h.honorario_final == h.honorario_tabla
    assert any(a["codigo"] == "ALTA" for a in h.alertas)
    empresa.refresh_from_db()
    assert empresa.nomina_inicial == 4 and empresa.fecha_alta == OCT


@pytest.mark.django_db
def test_alta_de_directores_usa_11_modulos(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, "DIRECTORIO SA", categoria=Categoria.DIRECTORES)
    crear_dotacion(empresa, SEP, 2)
    h = _calcular_y_obtener(empresa)
    # 11 módulos × 2 × 4006,98 × 0,8 (descuento de alta de Martínez) = 70.522,9 -> 70.523
    assert h.honorario_final == Decimal("70523")


@pytest.mark.django_db
def test_reingreso_actualiza_el_ultimo_valor_con_los_porcentajes(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, "VUELVE SA", nomina_inicial=5)
    crear_honorario(empresa, JUL, 5, "100000")   # último mes con empleados: $20.000 por empleado
    crear_honorario(empresa, AGO, 0, "1")
    crear_dotacion(empresa, SEP, 5)
    h = _calcular_y_obtener(empresa)
    # Sin empleados en agosto: 20.000 × 1,021 (ago) × 1,017 (sep) × 1,019 (oct) × 5 = 105.808,58
    assert h.honorario_final == Decimal("105809")
    assert any(a["codigo"] == "REINGRESO" for a in h.alertas)


# --- Elecciones, estados y totales ---------------------------------------------------

@pytest.mark.django_db
def test_eleccion_del_usuario_se_respeta_al_recalcular(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, nomina_inicial=10)
    crear_honorario(empresa, SEP, 10, "220236")
    crear_dotacion(empresa, SEP, 10)
    h = _calcular_y_obtener(empresa)
    with pytest.raises(ErrorCalculo):
        elegir_opcion(h, OpcionHonorario.MANUAL, Decimal("230000"), motivo="")
    with pytest.raises(ErrorCalculo):
        elegir_opcion(h, OpcionHonorario.TABLA)  # la tabla es solo para altas
    elegir_opcion(h, OpcionHonorario.MANUAL, Decimal("230000"), motivo="Acordado con el cliente")
    h = _calcular_y_obtener(empresa)
    assert h.honorario_final == Decimal("230000")
    calcular_periodo(OCT, respetar_elecciones=False)
    h.refresh_from_db()
    assert h.opcion_elegida == OpcionHonorario.INDEXADO


@pytest.mark.django_db
def test_estados_por_cliente(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA")
    b = crear_empresa(estudio_martinez, "B SA")
    for e in (a, b):
        crear_honorario(e, SEP, 10, "220236")
        crear_dotacion(e, SEP, 10)
    calcular_periodo(OCT)
    r = cambiar_estado_honorarios(HonorarioMensual.objects.filter(empresa=a, periodo=OCT), "APROBAR")
    assert r.cambiados == 1
    # Enviar solo se puede desde aprobado.
    r = cambiar_estado_honorarios(HonorarioMensual.objects.filter(periodo=OCT), "ENVIADO")
    assert r.cambiados == 1 and len(r.omitidos) == 1
    h_a = HonorarioMensual.objects.get(empresa=a, periodo=OCT)
    assert h_a.estado == EstadoHonorario.ENVIADO and h_a.fecha_envio is not None
    # Un cliente enviado no se recalcula ni se modifica; el otro sí.
    crear_dotacion(a, OCT, 50)
    r = calcular_periodo(OCT)
    assert any("enviado" in o for o in r.omitidas)
    with pytest.raises(ErrorCalculo):
        elegir_opcion(h_a, OpcionHonorario.MANUAL, Decimal("1"), motivo="x")


@pytest.mark.django_db
def test_periodo_cerrado_no_se_recalcula(estudio_martinez):
    empresa = crear_empresa(estudio_martinez)
    crear_honorario(empresa, SEP, 10, "220236")
    crear_dotacion(empresa, SEP, 10)
    calcular_periodo(OCT)
    periodo = Periodo.objects.get(periodo=OCT)
    cambiar_estado(periodo, EstadoPeriodo.CERRADO)
    with pytest.raises(ErrorCalculo):
        calcular_periodo(OCT)
    cambiar_estado(periodo, EstadoPeriodo.ABIERTO)  # reabrir
    calcular_periodo(OCT)


@pytest.mark.django_db
def test_valor_del_excel_queda_vigente_pero_se_puede_cambiar(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, nomina_inicial=10)
    crear_honorario(empresa, SEP, 10, "220236")
    crear_honorario(empresa, OCT, 10, "999999")
    crear_dotacion(empresa, SEP, 10)
    calcular_periodo(OCT)
    h = HonorarioMensual.objects.get(empresa=empresa, periodo=OCT)
    assert h.honorario_final == Decimal("999999") and h.opcion_elegida == OpcionHonorario.MANUAL
    assert h.honorario_indexado == Decimal("224421")
    assert any(a["codigo"] == "VALOR_EXCEL" for a in h.alertas)
    elegir_opcion(h, OpcionHonorario.INDEXADO)
    calcular_periodo(OCT)
    h.refresh_from_db()
    assert h.honorario_final == Decimal("224421")
    assert Decimal(h.detalle["importe_excel"]) == Decimal("999999")


@pytest.mark.django_db
def test_descuento_sobre_el_total_del_estudio(estudio_martinez):
    estudio_martinez.descuento_modo = ModoDescuento.TOTAL
    estudio_martinez.save()
    a = crear_empresa(estudio_martinez, "A")
    b = crear_empresa(estudio_martinez, "B", excluida_descuento_estudio=True)
    crear_honorario(a, SEP, 1, "100000")
    crear_honorario(b, SEP, 1, "50000")
    [t] = totales_por_estudio(SEP)
    assert t.subtotal == Decimal("150000")
    assert t.descuento == Decimal("20000")  # 20 % solo de A
    assert t.total == Decimal("130000")


@pytest.mark.django_db
def test_trimestral_aplica_suma_en_mes_de_ajuste_y_congela_el_resto(estudio_trimestral):
    estudio_trimestral.dotacion_solo_en_ajuste = True
    estudio_trimestral.save()
    empresa = crear_empresa(estudio_trimestral, "ESTANCIA", nomina_inicial=22)
    crear_honorario(empresa, SEP, 22, "297900")
    crear_dotacion(empresa, SEP, 22)
    h = _calcular_y_obtener(empresa)
    # Octubre: (1,9 + 2,1 + 1,7) % = 5,7 % -> REDONDEAR.MAS(297.900 × 1,057; -2) = 314.900 (igual que PYL!BU9)
    assert h.porcentaje_aplicado == Decimal("0.057")
    assert h.honorario_final == Decimal("314900")
    crear_dotacion(empresa, OCT, 25)
    h_nov = _calcular_y_obtener(empresa, NOV)
    assert h_nov.honorario_final == Decimal("314900")
    assert any(a["codigo"] == "DOTACION_SIN_IMPACTO" for a in h_nov.alertas)
