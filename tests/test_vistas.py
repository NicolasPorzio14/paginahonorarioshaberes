from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from apps.honorarios.models import HonorarioMensual
from apps.honorarios.motor.servicio import calcular_periodo

from .conftest import crear_dotacion, crear_empresa, crear_honorario


@pytest.fixture
def cliente(client, db):
    usuario = get_user_model().objects.create_superuser("admin", "a@a.com", "clave-de-prueba-123")
    client.force_login(usuario)
    return client


@pytest.fixture
def datos(estudio_martinez):
    empresa = crear_empresa(estudio_martinez)
    crear_honorario(empresa, date(2026, 9, 1), 10, "220236")
    crear_dotacion(empresa, date(2026, 9, 1), 10)
    calcular_periodo(date(2026, 10, 1))
    return empresa


def test_login_requerido(client, db):
    respuesta = client.get(reverse("inicio"))
    assert respuesta.status_code == 302 and "/login/" in respuesta["Location"]


@pytest.mark.django_db
def test_pantallas_cargan(cliente, datos):
    urls = [
        reverse("inicio"),
        reverse("honorarios:periodos"),
        reverse("honorarios:periodo", args=["2026-10"]),
        reverse("honorarios:periodo", args=["2026-10"]) + "?alertas=1",
        reverse("honorarios:dotacion", args=["2026-10"]),
        reverse("honorarios:presupuesto"),
        reverse("clientes:estudios"),
        reverse("clientes:estudio", args=[datos.estudio_id]),
        reverse("clientes:empresas") + "?q=GEMED",
        reverse("clientes:empresa", args=[datos.pk]),
        reverse("parametros:panel"),
        reverse("admin:index"),
    ]
    for url in urls:
        assert cliente.get(url).status_code == 200, url


@pytest.mark.django_db
def test_exportar_excel(cliente, datos):
    r = cliente.get(reverse("honorarios:exportar", args=["2026-10"]))
    assert r.status_code == 200
    assert r["Content-Type"].startswith("application/vnd.openxmlformats")


@pytest.mark.django_db
def test_importe_manual_desde_la_pantalla(cliente, datos):
    h = HonorarioMensual.objects.get(empresa=datos, periodo=date(2026, 10, 1))
    volver = reverse("honorarios:periodo", args=["2026-10"])
    r = cliente.post(reverse("honorarios:elegir", args=[h.pk]),
                     {"opcion": "MANUAL", "manual": "230.000", "motivo": "Acordado", "volver": volver})
    assert r.status_code == 302 and r["Location"] == volver
    h.refresh_from_db()
    assert h.honorario_final == 230000 and h.eleccion_usuario


@pytest.mark.django_db
def test_volver_no_redirige_afuera(cliente, datos):
    h = HonorarioMensual.objects.get(empresa=datos, periodo=date(2026, 10, 1))
    r = cliente.post(reverse("honorarios:elegir", args=[h.pk]), {"opcion": "INDEXADO", "volver": "https://malicioso.example"})
    assert r["Location"] == reverse("honorarios:periodos")


@pytest.mark.django_db
def test_presupuesto_abono_y_blanqueo(cliente, estudio_martinez):
    r = cliente.post(reverse("honorarios:presupuesto"), {
        "prospecto": "Nuevo SA", "periodo": "2026-09", "tipo": "BLANQUEO", "cantidad": 100,
        "complejidad": "MEDIA", "categoria": "NORMAL", "descuento": "0", "ajuste": "0",
        "cantidad_blanqueo": 10, "periodos_blanqueo": 12, "descuento_blanqueo": "20", "guardar": "on",
    })
    assert r.status_code == 200
    resultado = r.context["resultado"]
    # Cliente directo con módulo general 4343: 5 × 100 × 4343 = 2.171.500
    assert resultado["honorario"] == 2171500
    assert resultado["blanqueo"] == 10 * 12 * 21715 * 0.8


@pytest.mark.django_db
def test_carga_de_dotacion(cliente, datos):
    url = reverse("honorarios:dotacion", args=["2026-11"])
    r = cliente.post(url, {f"q_{datos.pk}": "12"})
    assert r.status_code == 302
    assert datos.dotaciones.get(periodo=date(2026, 10, 1)).cantidad == 12


@pytest.mark.django_db
def test_acciones_con_id_mayor_a_mil(cliente, estudio_martinez):
    """Los id de empresa van sin separador de miles ("1.210" no se reconoce como empresa)."""
    empresa = crear_empresa(estudio_martinez, pk=1210)
    crear_honorario(empresa, date(2026, 9, 1), 10, "220236")
    crear_dotacion(empresa, date(2026, 9, 1), 10)
    calcular_periodo(date(2026, 10, 1))

    html = cliente.get(reverse("honorarios:periodo", args=["2026-10"])).content.decode()
    assert 'name="empresas" value="1210"' in html and "1.210" not in html
    html = cliente.get(reverse("honorarios:dotacion", args=["2026-10"])).content.decode()
    assert 'name="q_1210"' in html
