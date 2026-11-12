from datetime import date
from decimal import Decimal

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.core.admin_utils import CampoPorcentaje
from apps.honorarios.motor.servicio import calcular_periodo
from apps.parametros.models import AumentoPeriodo, Origen

from .conftest import crear_dotacion, crear_empresa, crear_honorario


@pytest.fixture
def cliente(client, db):
    usuario = get_user_model().objects.create_superuser("admin", "a@a.com", "clave-de-prueba-123")
    client.force_login(usuario)
    return client


@pytest.fixture
def datos(estudio_martinez):
    empresa = crear_empresa(estudio_martinez, nomina_inicial=10)
    crear_honorario(empresa, date(2026, 9, 1), 10, "220236")
    crear_dotacion(empresa, date(2026, 9, 1), 10)
    calcular_periodo(date(2026, 10, 1))
    return empresa


def test_campo_porcentaje_se_carga_en_porcentaje():
    campo = CampoPorcentaje(max_digits=6, decimal_places=4)
    assert campo.prepare_value(Decimal("0.2000")) == "20"
    assert campo.prepare_value(Decimal("0.019")) == "1,9"
    assert campo.clean("1,9") == Decimal("0.019")
    assert campo.clean("1.9") == Decimal("0.019")
    assert campo.clean("-14,7 %") == Decimal("-0.147")
    assert campo.prepare_value("abc") == "abc"  # lo escrito se devuelve tal cual


@pytest.mark.django_db
def test_inicio_del_panel_agrupado_por_tarea(cliente):
    html = cliente.get(reverse("admin:index")).content.decode()
    for texto in ("Clientes", "Parámetros del cálculo", "Mes a mes", "Usuarios y permisos",
                  "Criterio del 15 %", "Volver a la app"):
        assert texto in html


@pytest.mark.django_db
def test_todas_las_pantallas_del_panel_cargan(cliente, datos):
    for modelo in admin.site._registry:
        info = (modelo._meta.app_label, modelo._meta.model_name)
        assert cliente.get(reverse("admin:%s_%s_changelist" % info)).status_code == 200, info
        # Las tablas de solo consulta responden 403 al alta.
        assert cliente.get(reverse("admin:%s_%s_add" % info)).status_code in (200, 403), info
        objeto = modelo.objects.first()
        if objeto is not None:
            assert cliente.get(reverse("admin:%s_%s_change" % info, args=[objeto.pk])).status_code == 200, info


@pytest.mark.django_db
def test_honorarios_son_solo_consulta(cliente, datos):
    assert cliente.get(reverse("admin:honorarios_honorariomensual_add")).status_code == 403


@pytest.mark.django_db
def test_porcentaje_cargado_a_mano_queda_como_manual(cliente, datos):
    aumento = AumentoPeriodo.objects.get(periodo=date(2026, 10, 1))
    url = reverse("admin:parametros_aumentoperiodo_change", args=[aumento.pk])
    r = cliente.post(url, {"periodo": "2026-10-01", "porcentaje": "2,1", "observaciones": "corregido"})
    assert r.status_code == 302, r.content.decode()[:2000]
    aumento.refresh_from_db()
    assert aumento.porcentaje == Decimal("0.021") and aumento.origen == Origen.MANUAL


@pytest.mark.django_db
def test_boton_panel_en_la_app(cliente, datos):
    assert "Panel de administración" in cliente.get(reverse("inicio")).content.decode()
