"""El descuento de un estudio solo cambia hacia adelante: lo cerrado o enviado no se altera."""
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.clientes.models import DescuentoEstudio, Estudio, ModoDescuento
from apps.honorarios.models import EstadoHonorario, EstadoPeriodo, HonorarioMensual, Periodo
from apps.honorarios.motor.servicio import calcular_periodo, totales_por_estudio

from .conftest import crear_dotacion, crear_empresa, crear_honorario

AGO, SEP, OCT, NOV = (date(2026, m, 1) for m in (8, 9, 10, 11))


@pytest.fixture
def estudio(estudio_martinez):
    """20 % sobre el total; septiembre cerrado, octubre abierto."""
    estudio_martinez.descuento_modo = ModoDescuento.TOTAL
    estudio_martinez.save()
    empresa = crear_empresa(estudio_martinez, "A", nomina_inicial=1)
    for p in (AGO, SEP, OCT):
        crear_honorario(empresa, p, 1, "100000")
    Periodo.objects.create(periodo=SEP, estado=EstadoPeriodo.CERRADO)
    return estudio_martinez


@pytest.fixture
def cliente(client, db):
    client.force_login(get_user_model().objects.create_superuser("admin", "a@a.com", "clave-de-prueba-123"))
    return client


def cambio(estudio, desde, pct="0", modo=ModoDescuento.TOTAL):
    c = DescuentoEstudio(estudio=estudio, vigente_desde=desde, descuento_pct=Decimal(pct), descuento_modo=modo)
    c.full_clean()
    c.save()
    return c


def descuentos(estudio):
    return [totales_por_estudio(p, estudio)[0].descuento for p in (AGO, SEP, OCT)]


@pytest.mark.django_db
def test_quitar_el_descuento_no_altera_los_meses_anteriores(estudio):
    assert descuentos(estudio) == [20000, 20000, 20000]
    c = cambio(estudio, date(2026, 10, 15))  # cualquier día del mes
    assert c.vigente_desde == OCT and c.descuento_modo == ModoDescuento.NINGUNO
    assert descuentos(estudio) == [20000, 20000, 0]


@pytest.mark.django_db
def test_cambios_sucesivos(estudio):
    cambio(estudio, NOV, "0")
    cambio(estudio, OCT, "0.10")
    assert descuentos(estudio) == [20000, 20000, 10000]
    assert estudio.descuento_en(NOV).texto == ""


@pytest.mark.django_db
@pytest.mark.parametrize("mes", [AGO, SEP])
def test_no_se_acepta_un_cambio_en_un_mes_cerrado(estudio, mes):
    with pytest.raises(ValidationError, match="desde Octubre 2026"):
        cambio(estudio, mes)


@pytest.mark.django_db
def test_no_se_acepta_un_cambio_en_un_mes_enviado(estudio):
    HonorarioMensual.objects.filter(periodo=OCT).update(estado=EstadoHonorario.ENVIADO)
    with pytest.raises(ValidationError, match="desde Noviembre 2026"):
        cambio(estudio, OCT)
    cambio(estudio, NOV)


@pytest.mark.django_db
def test_un_cambio_que_ya_rigio_en_un_mes_cerrado_queda_fijo(estudio):
    c = cambio(estudio, OCT, "0.10")
    Periodo.objects.create(periodo=OCT, estado=EstadoPeriodo.CERRADO)
    c.observaciones = "Acordado por mail"
    c.full_clean()  # el motivo se puede completar
    c.descuento_pct = Decimal("0.05")
    with pytest.raises(ValidationError):
        c.full_clean()
    c.refresh_from_db()
    c.vigente_desde = NOV  # tampoco se puede correr hacia adelante
    with pytest.raises(ValidationError):
        c.full_clean()


@pytest.mark.django_db
def test_porcentaje_sin_modo_o_fuera_de_rango(estudio):
    for pct, modo in (("0.10", ModoDescuento.NINGUNO), ("1.5", ModoDescuento.TOTAL), ("-0.1", ModoDescuento.TOTAL)):
        with pytest.raises(ValidationError):
            cambio(estudio, OCT, pct, modo)


@pytest.mark.django_db
def test_excluir_una_empresa_del_descuento_no_altera_lo_calculado(estudio):
    empresa = estudio.empresas.get()
    empresa.excluida_descuento_estudio = True
    empresa.save()
    assert descuentos(estudio) == [20000, 20000, 20000]
    crear_dotacion(empresa, SEP, 1)
    calcular_periodo(OCT)  # el mes abierto sí lo toma al recalcular
    assert descuentos(estudio) == [20000, 20000, 0]


@pytest.mark.django_db
def test_descuento_de_arranque_segun_el_mes(estudio_martinez):
    cambio(estudio_martinez, NOV)
    a, b = crear_empresa(estudio_martinez, "ALTA OCT"), crear_empresa(estudio_martinez, "ALTA SEP")
    crear_dotacion(a, SEP, 10)
    calcular_periodo(OCT)
    con_descuento = HonorarioMensual.objects.get(empresa=a, periodo=OCT).honorario_final
    cambio(estudio_martinez, OCT)
    crear_dotacion(b, SEP, 10)
    calcular_periodo(OCT, empresas=type(b).objects.filter(pk=b.pk))
    sin_descuento = HonorarioMensual.objects.get(empresa=b, periodo=OCT).honorario_final
    assert abs(con_descuento - sin_descuento * Decimal("0.8")) <= 1


def _post_estudio(cliente, estudio, filas, iniciales=0):
    url = reverse("admin:clientes_estudio_change", args=[estudio.pk])
    datos = {
        "nombre": estudio.nombre, "activo": "on", "frecuencia_ajuste": "MENSUAL", "meses_ajuste": "1,4,7,10",
        "redondeo_digitos": "0", "redondeo_modo": estudio.redondeo_modo,
        "descuento_pct": "5", "descuento_modo": "TOTAL",  # se ignora: con meses cerrados no se edita
        "cambios_descuento-TOTAL_FORMS": len(filas), "cambios_descuento-INITIAL_FORMS": iniciales,
        "empresas-TOTAL_FORMS": 0, "empresas-INITIAL_FORMS": 0,
    }
    for i, fila in enumerate(filas):
        datos |= {f"cambios_descuento-{i}-{k}": v for k, v in {"estudio": estudio.pk, **fila}.items()}
    return cliente.post(url, datos)


@pytest.mark.django_db
def test_panel_carga_edita_y_bloquea(cliente, estudio):
    html = cliente.get(reverse("admin:clientes_estudio_change", args=[estudio.pk])).content.decode()
    assert "Descuento inicial" in html and 'name="descuento_pct"' not in html

    r = _post_estudio(cliente, estudio, [{"vigente_desde": "01/09/2026", "descuento_pct": "0", "descuento_modo": "NINGUNO"}])
    assert r.status_code == 200 and "ya está cerrado o enviado" in r.content.decode()

    repetido = {"descuento_pct": "10", "descuento_modo": "TOTAL"}
    r = _post_estudio(cliente, estudio, [{"vigente_desde": "01/10/2026", **repetido}, {"vigente_desde": "20/10/2026", **repetido}])
    assert r.status_code == 200 and not DescuentoEstudio.objects.exists()

    r = _post_estudio(cliente, estudio, [{"vigente_desde": "10/10/2026", **repetido}])
    assert r.status_code == 302, r.context["errors"]
    c = DescuentoEstudio.objects.get()
    assert (c.vigente_desde, c.descuento_pct, c.modificado_por.username) == (OCT, Decimal("0.10"), "admin")
    assert Estudio.objects.get(pk=estudio.pk).descuento_pct == Decimal("0.20")

    borrar = [{"id": c.pk, "vigente_desde": "01/10/2026", **repetido, "DELETE": "on"}]
    octubre = Periodo.objects.create(periodo=OCT, estado=EstadoPeriodo.CERRADO)
    r = _post_estudio(cliente, estudio, borrar, 1)
    assert r.status_code == 200 and "No se puede borrar" in r.content.decode()
    octubre.delete()
    assert _post_estudio(cliente, estudio, borrar, 1).status_code == 302
    assert not DescuentoEstudio.objects.exists()


@pytest.mark.django_db
def test_estudio_nuevo_edita_el_descuento_inicial(cliente, estudio_martinez):
    for url in (reverse("admin:clientes_estudio_add"), reverse("admin:clientes_estudio_change", args=[estudio_martinez.pk])):
        assert 'name="descuento_pct"' in cliente.get(url).content.decode()


@pytest.mark.django_db
def test_paginas_muestran_el_descuento_de_cada_mes(cliente, estudio):
    cambio(estudio, OCT, "0.125")
    for mes, texto in (("2026-09", "20 % sobre el total"), ("2026-10", "12,50 % sobre el total")):
        assert texto in cliente.get(reverse("honorarios:periodo", args=[mes])).content.decode()
    html = cliente.get(reverse("clientes:estudio", args=[estudio.pk])).content.decode()
    assert "Desde 10/2026" in html and "−$ 20.000" in html.replace("\xa0", " ")
    assert cliente.get(reverse("clientes:estudios")).status_code == 200
