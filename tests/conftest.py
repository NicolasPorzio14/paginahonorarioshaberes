from datetime import date
from decimal import Decimal

import pytest

from apps.clientes.models import Complejidad, Empresa, Estudio, Frecuencia, ModoDescuento
from apps.core.redondeo import ARRIBA
from apps.honorarios.models import DotacionMensual, FuenteDotacion, HonorarioMensual, MetodoAplicado, OpcionHonorario
from apps.parametros.models import (
    AumentoPeriodo, FilaTablaModulos, Origen, TablaModulos, TipoModulo, ValorModulo, ValorModuloEstudio,
)

# Tabla de la hoja DATOS (MEDIA = REDONDEAR.MAS(BAJA × 1,15)).
TABLA_DATOS = [
    (1, 22, 18, 15), (2, 20, 12, 10), (3, 18, 11, 9), (4, 16, 10, 8), (5, 14, 9, 7), (6, 12, 7, 6),
    (10, 10, 7, 5.5), (20, 9, 6, 5), (30, 8, 6, 4.5), (40, 7, 6, 4.5), (50, 6.5, 5, 4), (100, 6, 5, 3.5),
    (150, 5.5, 4, 3), (200, 5, 4, 3),
]


@pytest.fixture
def tabla(db):
    t = TablaModulos.objects.create(nombre="Tabla test", vigente_desde=date(2023, 7, 1))
    for desde, alta, media, baja in TABLA_DATOS:
        FilaTablaModulos.objects.create(
            tabla=t, desde_cantidad=desde, alta=Decimal(str(alta)), media=Decimal(str(media)), baja=Decimal(str(baja)),
        )
    return t


@pytest.fixture
def aumentos(db):
    """% de jul a oct 2026 (serie real de los clientes)."""
    valores = {date(2026, 7, 1): "0.019", date(2026, 8, 1): "0.021", date(2026, 9, 1): "0.017", date(2026, 10, 1): "0.019"}
    for p, v in valores.items():
        AumentoPeriodo.objects.create(periodo=p, porcentaje=Decimal(v), origen=Origen.EXCEL)
    ValorModulo.objects.create(periodo=date(2026, 9, 1), tipo=TipoModulo.GENERAL, valor=Decimal("4343"))
    return valores


@pytest.fixture
def estudio_martinez(db, tabla, aumentos):
    e = Estudio.objects.create(
        nombre="ESTUDIO MARTÍNEZ", descuento_pct=Decimal("0.20"), descuento_modo=ModoDescuento.ARRANQUE,
        redondeo_digitos=0, redondeo_modo=ARRIBA,
    )
    ValorModuloEstudio.objects.create(estudio=e, periodo=date(2026, 9, 1), valor=Decimal("3932.2712575820156"))
    return e


def crear_empresa(estudio, nombre="GEMED S.R.L.", complejidad=Complejidad.MEDIA, **extra) -> Empresa:
    return Empresa.objects.create(estudio=estudio, razon_social=nombre, complejidad=complejidad, **extra)


def crear_honorario(empresa, periodo, cantidad, importe) -> HonorarioMensual:
    importe = Decimal(str(importe))
    return HonorarioMensual.objects.create(
        empresa=empresa, periodo=periodo, cantidad=cantidad, metodo_aplicado=MetodoAplicado.EXCEL,
        opcion_elegida=OpcionHonorario.MANUAL, honorario_manual=importe, honorario_final=importe, origen="EXCEL",
    )


def crear_dotacion(empresa, periodo, cantidad):
    return DotacionMensual.objects.create(empresa=empresa, periodo=periodo, cantidad=cantidad, fuente=FuenteDotacion.MANUAL)


@pytest.fixture
def estudio_trimestral(db, tabla, aumentos):
    e = Estudio.objects.create(
        nombre="ESTUDIO PYL", frecuencia_ajuste=Frecuencia.TRIMESTRAL, meses_ajuste="1,4,7,10",
        redondeo_digitos=-2, redondeo_modo=ARRIBA,
    )
    ValorModuloEstudio.objects.create(estudio=e, periodo=date(2026, 9, 1), valor=Decimal("3384.56"))
    return e
