"""Lectura y carga de F931. Se usa texto sintético con CUITs inventados (válidos), no datos de clientes."""
import io
import os
import zipfile
from datetime import date
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.honorarios import f931
from apps.honorarios.models import DotacionMensual, F931Pendiente, HonorarioMensual, MotivoPendiente

from .conftest import crear_empresa, crear_honorario

CUIT_A = "20123456786"
CUIT_B = "30000000007"


def texto_f931(cuit=CUIT_A, mes="10/2026", empleados=4, rect=0, razon="EMPRESA DE PRUEBA SA"):
    """Imita el texto que sale del PDF de 'Declaración en línea'."""
    c = f"{cuit[:2]}-{cuit[2:10]}-{cuit[10:]}"
    return (
        f"Inicio\n Usuario: ALGUIEN\n CUIT: {c}\n Contribuyente: {razon}\n"
        "Declaro que los datos consignados...\n931\nDeclaración Jurada en\nPesos con centavos\nS.U.S.S.\n"
        f"C.U.I.T. {c}\nMes - Año Orig. (0) - Rect. (1/9): {rect}\n{mes} Servicios Eventuales: No\n"
        f"Empleados en nómina: {empleados}\nSuma de Rem. 1: 4.238.941,45\n"
    )


@pytest.fixture(autouse=True)
def pdf_como_texto(monkeypatch):
    """En los tests, el 'PDF' es el texto en bytes (evita generar PDFs reales)."""
    monkeypatch.setattr(f931, "texto_de_pdf", lambda contenido: contenido.decode("utf-8"))


def pdf(**kwargs) -> bytes:
    return texto_f931(**kwargs).encode("utf-8")


def zip_de(**archivos) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for nombre, contenido in archivos.items():
            z.writestr(nombre.replace("__", "/"), contenido)
    return buffer.getvalue()


# --- Lectura --------------------------------------------------------------------------

def test_cuit_valido():
    assert f931.cuit_valido(CUIT_A) and f931.cuit_valido(CUIT_B)
    assert not f931.cuit_valido("20123456780")


def test_lee_cuit_mes_empleados_y_rectificativa():
    d = f931.interpretar_texto(texto_f931(mes="10/2026", empleados=162, rect=1))
    assert (d.cuit, d.periodo, d.empleados, d.rectificativa) == (CUIT_A, date(2026, 10, 1), 162, 1)
    assert d.razon_social == "EMPRESA DE PRUEBA SA"


def test_rechaza_lo_que_no_es_un_f931():
    with pytest.raises(f931.ErrorF931):
        f931.interpretar_texto("Factura B 0001-00001234 Total $ 1.000")


def test_rechaza_cuit_invalido():
    with pytest.raises(f931.ErrorF931, match="no es válido"):
        f931.interpretar_texto(texto_f931(cuit="20123456780"))


def test_zip_toma_solo_los_pdf():
    contenido = zip_de(**{"a.pdf": pdf(), "carpeta__b.pdf": pdf(cuit=CUIT_B), "notas.txt": b"x", "__MACOSX__._a.pdf": b"x"})
    nombres = [n for n, _ in f931.archivos_de_subida("lote.zip", contenido)]
    assert nombres == ["a.pdf", "carpeta/b.pdf"]


MUESTRA = os.environ.get("F931_MUESTRA")


@pytest.mark.skipif(not MUESTRA or not Path(MUESTRA).exists(), reason="Definí F931_MUESTRA con la ruta de un PDF real.")
def test_pdf_real(monkeypatch):
    monkeypatch.undo()
    datos = f931.leer_pdf(Path(MUESTRA).read_bytes())
    assert f931.cuit_valido(datos.cuit) and datos.empleados >= 0


# --- Carga ------------------------------------------------------------------------------

@pytest.mark.django_db
def test_carga_masiva_asocia_por_cuit_y_suma_lotes(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A)
    b = crear_empresa(estudio_martinez, "B SA", cuit=CUIT_B)
    r1 = f931.procesar_subidas([("lote1.zip", zip_de(**{"a.pdf": pdf(cuit=CUIT_A, empleados=4)}))])
    assert r1.contar("CARGADO") == 1
    # Un segundo lote con otro cliente no toca lo del primero.
    r2 = f931.procesar_subidas([("b.pdf", pdf(cuit=CUIT_B, empleados=7))])
    assert r2.contar("CARGADO") == 1
    assert DotacionMensual.objects.get(empresa=a, periodo=date(2026, 10, 1)).cantidad == 4
    assert DotacionMensual.objects.get(empresa=b, periodo=date(2026, 10, 1)).cantidad == 7
    # El mismo F931 otra vez: sin cambios.
    r3 = f931.procesar_subidas([("a-otra-vez.pdf", pdf(cuit=CUIT_A, empleados=4))])
    assert r3.contar("SIN_CAMBIOS") == 1


@pytest.mark.django_db
def test_cantidad_distinta_queda_para_confirmar(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A)
    f931.procesar_subidas([("orig.pdf", pdf(empleados=4))])
    r = f931.procesar_subidas([("rect.pdf", pdf(empleados=6, rect=1))])
    assert r.contar("PENDIENTE") == 1
    dotacion = DotacionMensual.objects.get(empresa=a, periodo=date(2026, 10, 1))
    assert dotacion.cantidad == 4  # no se pisa sola
    pendiente = F931Pendiente.objects.get(motivo=MotivoPendiente.CONFLICTO)
    f931.resolver_pendiente(pendiente, "REEMPLAZAR")
    dotacion.refresh_from_db()
    assert dotacion.cantidad == 6 and dotacion.rectificativa == 1


@pytest.mark.django_db
def test_mantener_la_cantidad_anterior(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A)
    f931.procesar_subidas([("orig.pdf", pdf(empleados=4))])
    f931.procesar_subidas([("otro.pdf", pdf(empleados=9))])
    f931.resolver_pendiente(F931Pendiente.objects.get(), "MANTENER")
    assert DotacionMensual.objects.get(empresa=a).cantidad == 4


@pytest.mark.django_db
def test_cuit_desconocido_se_asigna_y_queda_guardado(estudio_martinez):
    sin_cuit = crear_empresa(estudio_martinez, "EMPRESA DE PRUEBA SA")
    r = f931.procesar_subidas([("x.pdf", pdf(cuit=CUIT_A, empleados=3))])
    assert r.contar("PENDIENTE") == 1
    pendiente = F931Pendiente.objects.get(motivo=MotivoPendiente.CUIT_DESCONOCIDO)
    f931.resolver_pendiente(pendiente, "ASIGNAR", empresa=sin_cuit)
    sin_cuit.refresh_from_db()
    assert sin_cuit.cuit == CUIT_A
    assert DotacionMensual.objects.get(empresa=sin_cuit).cantidad == 3
    # El próximo F931 de ese CUIT se asocia solo.
    assert f931.procesar_subidas([("nov.pdf", pdf(cuit=CUIT_A, mes="11/2026"))]).contar("CARGADO") == 1


@pytest.mark.django_db
def test_carga_individual_controla_cuit_y_mes(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A)
    r = f931.procesar_subidas([("b.pdf", pdf(cuit=CUIT_B))], empresa=a)
    assert r.contar("ERROR") == 1 and "CUIT" in r.archivos[0].mensaje
    r = f931.procesar_subidas([("a-sep.pdf", pdf(mes="09/2026"))], empresa=a, periodo_esperado=date(2026, 10, 1))
    assert r.contar("ERROR") == 1 and "corresponde" in r.archivos[0].mensaje


@pytest.mark.django_db
def test_cuit_con_guiones_en_la_empresa_se_normaliza(estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit="20-12345678-6")
    assert a.cuit == CUIT_A
    assert f931.procesar_subidas([("a.pdf", pdf())]).contar("CARGADO") == 1


# --- Pantallas ------------------------------------------------------------------------

@pytest.fixture
def cliente(client, db):
    usuario = get_user_model().objects.create_superuser("admin", "a@a.com", "clave-de-prueba-123")
    client.force_login(usuario)
    return client


@pytest.mark.django_db
def test_cargar_f931_desde_la_fila_calcula_ese_cliente(cliente, estudio_martinez):
    a = crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A, nomina_inicial=4)
    crear_honorario(a, date(2026, 10, 1), 4, "100000")
    archivo = SimpleUploadedFile("a.pdf", pdf(empleados=4), content_type="application/pdf")
    r = cliente.post(reverse("honorarios:f931_fila", args=["2026-11", a.pk]), {"archivo": archivo})
    assert r.status_code == 302
    # Noviembre usa el F931 de octubre; falta el % de noviembre, así que el cálculo informa el error
    # pero la dotación quedó cargada.
    assert DotacionMensual.objects.get(empresa=a, periodo=date(2026, 10, 1)).cantidad == 4


@pytest.mark.django_db
def test_carga_masiva_desde_la_pantalla(cliente, estudio_martinez):
    crear_empresa(estudio_martinez, "A SA", cuit=CUIT_A)
    archivo = SimpleUploadedFile("lote.zip", zip_de(**{"a.pdf": pdf(), "b.pdf": pdf(cuit=CUIT_B)}))
    r = cliente.post(reverse("honorarios:f931"), {"archivos": [archivo]})
    assert r.status_code == 200
    html = r.content.decode()
    assert "Cargado" in html and "Pendiente" in html


@pytest.mark.django_db
def test_seleccionar_y_aprobar_desde_el_periodo(cliente, estudio_martinez):
    from .conftest import crear_dotacion

    a = crear_empresa(estudio_martinez, "A SA")
    b = crear_empresa(estudio_martinez, "B SA")
    for e in (a, b):
        crear_honorario(e, date(2026, 9, 1), 10, "220236")
        crear_dotacion(e, date(2026, 9, 1), 10)
    url = reverse("honorarios:acciones", args=["2026-10"])
    cliente.post(url, {"empresas": [a.pk, b.pk], "accion": "CALCULAR"})
    assert HonorarioMensual.objects.filter(periodo=date(2026, 10, 1)).count() == 2
    cliente.post(url, {"empresas": [a.pk], "accion": "APROBAR"})
    estados = dict(HonorarioMensual.objects.filter(periodo=date(2026, 10, 1)).values_list("empresa__razon_social", "estado"))
    assert estados == {"A SA": "APROBADO", "B SA": "CALCULADO"}
    html = cliente.get(reverse("honorarios:periodo", args=["2026-10"])).content.decode()
    assert "Seleccionar todos" in html and "Aprobado" in html
