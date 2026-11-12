from datetime import date
from decimal import Decimal
from unittest import mock

import pytest
import requests

from apps.parametros import ipc
from apps.parametros.models import AumentoPeriodo, IndiceIPC, Origen

# Índices reales (API datos.gob.ar, serie 148.3_INIVELNAL_DICI_M_26).
SERIE = [
    (date(2026, 4, 1), Decimal("11363.0938")),
    (date(2026, 5, 1), Decimal("11607.3937")),   # +2,149972 %
    (date(2026, 6, 1), Decimal("11826.4103")),   # +1,886871 %
    (date(2026, 7, 1), Decimal("12076.3937")),
    (date(2026, 8, 1), Decimal("12276.766")),    # +1,659206 %
]


@pytest.mark.django_db
def test_propone_el_porcentaje_del_mes_siguiente():
    r = ipc.actualizar_ipc(serie=SERIE)
    assert IndiceIPC.objects.count() == 5
    sep = AumentoPeriodo.objects.get(periodo=date(2026, 9, 1))
    assert sep.porcentaje == Decimal("0.017") and sep.origen == Origen.IPC
    assert sep.ipc_referencia == Decimal("0.016592")
    assert r.ultimo_periodo_ipc == date(2026, 8, 1)


@pytest.mark.django_db
def test_no_redondea_dos_veces():
    # 2,1499723 % debe proponer 0,021 (redondear antes a 6 decimales daría 0,0215 -> 0,022).
    ipc.actualizar_ipc(serie=SERIE)
    assert AumentoPeriodo.objects.get(periodo=date(2026, 6, 1)).porcentaje == Decimal("0.021")


@pytest.mark.django_db
def test_no_pisa_porcentajes_manuales_y_avisa():
    AumentoPeriodo.objects.create(periodo=date(2026, 9, 1), porcentaje=Decimal("0.02"), origen=Origen.MANUAL)
    r = ipc.actualizar_ipc(serie=SERIE)
    assert AumentoPeriodo.objects.get(periodo=date(2026, 9, 1)).porcentaje == Decimal("0.02")
    assert any("09/2026" in d for d in r.diferencias)


def test_error_de_red_se_informa():
    with mock.patch("apps.parametros.ipc.requests.get", side_effect=requests.ConnectionError("sin red")):
        with pytest.raises(ipc.ErrorIPC):
            ipc.descargar_serie(date(2026, 1, 1))


def test_parsea_respuesta_de_la_api():
    respuesta = mock.Mock()
    respuesta.json.return_value = {"data": [["2026-07-01", 12076.3937], ["2026-08-01", None]]}
    respuesta.raise_for_status.return_value = None
    with mock.patch("apps.parametros.ipc.requests.get", return_value=respuesta):
        assert ipc.descargar_serie(date(2026, 7, 1)) == [(date(2026, 7, 1), Decimal("12076.3937"))]
