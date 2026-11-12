"""IPC desde la API de Series de Tiempo (datos.gob.ar, fuente INDEC).

Regla del Excel: el % de aumento del período M es la variación del IPC de M-1,
redondeada a 1 decimal de porcentaje (3,38 % -> 0,034).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import requests
from django.conf import settings
from django.db import transaction

from apps.core import periodos

from .models import AumentoPeriodo, IndiceIPC, Origen

log = logging.getLogger(__name__)


class ErrorIPC(Exception):
    pass


def descargar_serie(desde: date, timeout: int = 30) -> list[tuple[date, Decimal]]:
    """Devuelve [(período, índice)] desde `desde` (incluido)."""
    params = {
        "ids": settings.IPC_SERIE_ID,
        "start_date": desde.isoformat(),
        "limit": 1000,
        "format": "json",
    }
    try:
        respuesta = requests.get(settings.IPC_API_URL, params=params, timeout=timeout)
        respuesta.raise_for_status()
        datos = respuesta.json()["data"]
    except (requests.RequestException, KeyError, ValueError) as exc:
        raise ErrorIPC(f"No se pudo obtener el IPC de la API: {exc}") from exc
    serie = []
    for fecha, valor in datos:
        if valor is None:
            continue
        serie.append((periodos.normalizar(fecha), Decimal(str(valor))))
    return serie


@dataclass
class ResultadoActualizacion:
    indices_nuevos: int = 0
    indices_actualizados: int = 0
    ultimo_periodo_ipc: date | None = None
    aumentos_creados: list[str] = field(default_factory=list)
    aumentos_actualizados: list[str] = field(default_factory=list)
    diferencias: list[str] = field(default_factory=list)


def propuesta_desde_variacion(variacion: Decimal) -> Decimal:
    decimales = settings.IPC_DECIMALES_PROPUESTA
    return variacion.quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)


@transaction.atomic
def actualizar_ipc(desde: date | None = None, serie: list[tuple[date, Decimal]] | None = None) -> ResultadoActualizacion:
    """Guarda los índices y propone el % de cada período.

    - Si el período no tiene %, se crea con origen IPC.
    - Si ya tiene un % de origen IPC y el IPC cambió (revisión), se actualiza.
    - Si el % es manual o vino del Excel, NO se toca: se informa la diferencia.
    """
    resultado = ResultadoActualizacion()
    if serie is None:
        if desde is None:
            ultimo = IndiceIPC.objects.order_by("-periodo").first()
            desde = periodos.sumar_meses(ultimo.periodo, -13) if ultimo else date(2023, 1, 1)
        serie = descargar_serie(desde)
    if not serie:
        return resultado

    for periodo, indice in serie:
        obj, creado = IndiceIPC.objects.update_or_create(
            periodo=periodo, defaults={"indice": indice, "fuente": Origen.IPC},
        )
        resultado.indices_nuevos += int(creado)
        resultado.indices_actualizados += int(not creado)

    # Variaciones a partir de índices consecutivos guardados. La propuesta se redondea desde la
    # variación con precisión completa (redondear dos veces cambia casos como 2,14997 % -> 0,022).
    indices = {i.periodo: i for i in IndiceIPC.objects.order_by("periodo")}
    exactas: dict[date, Decimal] = {}
    for periodo, obj in indices.items():
        previo = indices.get(periodos.anterior(periodo))
        if previo is None:
            continue
        exactas[periodo] = obj.indice / previo.indice - 1
        variacion = exactas[periodo].quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        if obj.variacion != variacion:
            obj.variacion = variacion
            obj.save(update_fields=["variacion", "actualizado"])

    periodos_serie = {p for p, _ in serie}
    for periodo_ipc in sorted(periodos_serie):
        ipc = indices[periodo_ipc]
        if periodo_ipc not in exactas:
            continue
        periodo_aumento = periodos.siguiente(periodo_ipc)
        propuesto = propuesta_desde_variacion(exactas[periodo_ipc])
        actual = AumentoPeriodo.objects.filter(periodo=periodo_aumento).first()
        etiqueta = f"{periodos.corto(periodo_aumento)}: {propuesto:.3f} (IPC {periodos.corto(periodo_ipc)} {ipc.variacion:.4%})"
        if actual is None:
            AumentoPeriodo.objects.create(
                periodo=periodo_aumento, porcentaje=propuesto, origen=Origen.IPC, ipc_referencia=ipc.variacion,
            )
            resultado.aumentos_creados.append(etiqueta)
        elif actual.origen == Origen.IPC:
            if actual.porcentaje != propuesto or actual.ipc_referencia != ipc.variacion:
                actual.porcentaje = propuesto
                actual.ipc_referencia = ipc.variacion
                actual.save()
                resultado.aumentos_actualizados.append(etiqueta)
        else:
            if actual.ipc_referencia != ipc.variacion:
                actual.ipc_referencia = ipc.variacion
                actual.save(update_fields=["ipc_referencia", "modificado"])
            if actual.porcentaje != propuesto:
                resultado.diferencias.append(
                    f"{periodos.corto(periodo_aumento)}: cargado {actual.porcentaje:.3f} "
                    f"({actual.get_origen_display().lower()}) vs IPC {propuesto:.3f}"
                )

    resultado.ultimo_periodo_ipc = max(periodos_serie)
    return resultado
