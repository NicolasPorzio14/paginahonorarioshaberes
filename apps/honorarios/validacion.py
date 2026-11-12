"""Validación del motor contra el historial migrado del Excel.

Para cada honorario migrado del mes M que tiene honorario migrado en M-1, se recalcula
con el motor (misma Q, mismo % del estudio) y se compara con el importe del Excel.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.db import transaction

from apps.clientes.models import MetodoCalculo
from apps.core import periodos
from apps.core.redondeo import SIN_REDONDEO
from apps.parametros import servicios as param

from .models import HonorarioMensual, MetodoAplicado
from .motor.servicio import Previo, calcular_empresa

UMBRAL_MENOR = Decimal("0.001")  # 0,1 %


@dataclass
class Comparacion:
    estudio: str
    empresa: str
    periodo: date
    cantidad_anterior: int
    cantidad: int
    porcentaje: Decimal
    esperado: Decimal
    calculado: Decimal | None
    metodo: str
    formula: str
    hoja_fila: str

    @property
    def diferencia(self) -> Decimal | None:
        return None if self.calculado is None else self.calculado - self.esperado


@dataclass
class ResultadoValidacion:
    desde: date
    hasta: date
    por_estudio: dict = field(default_factory=lambda: defaultdict(
        lambda: {"total": 0, "exacto": 0, "redondeo": 0, "menor": 0, "diferencia": 0, "manual": 0}
    ))
    diferencias: list[Comparacion] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)

    @property
    def total(self):
        return sum(v["total"] for v in self.por_estudio.values())

    @property
    def coinciden(self):
        return sum(v["exacto"] + v["redondeo"] for v in self.por_estudio.values())

    @property
    def menores(self):
        return sum(v["menor"] for v in self.por_estudio.values())


def _importe_excel(h: HonorarioMensual) -> Decimal:
    """El importe original del Excel, aunque después se haya elegido otra opción en el sistema."""
    return Decimal(h.detalle["importe_excel"]) if h.detalle.get("importe_excel") else h.honorario_final


def validar(desde: date, hasta: date) -> ResultadoValidacion:
    resultado = ResultadoValidacion(desde, hasta)
    with transaction.atomic():
        filas = (
            HonorarioMensual.objects.filter(origen="EXCEL", periodo__gte=desde, periodo__lte=hasta)
            .select_related("empresa", "empresa__estudio").order_by("empresa__estudio__nombre", "empresa__razon_social", "periodo")
        )
        previos = {
            (h.empresa_id, h.periodo): h
            for h in HonorarioMensual.objects.filter(origen="EXCEL", periodo__gte=periodos.anterior(desde), periodo__lte=hasta)
        }
        for h in filas:
            previo = previos.get((h.empresa_id, periodos.anterior(h.periodo)))
            if previo is None or previo.cantidad <= 0 or h.cantidad <= 0:
                continue  # alta, reingreso o fila sin Q: no hay contra qué comparar
            empresa = h.empresa
            stats = resultado.por_estudio[empresa.estudio.nombre]
            tipo = h.detalle.get("tipo_formula")
            if tipo == "VALOR":
                stats["manual"] += 1  # importe escrito a mano en la planilla
                continue
            metodo = {"TABLA": MetodoCalculo.TABLA, "ARRASTRE": MetodoCalculo.ARRASTRE}.get(tipo)
            regla = tuple(h.detalle["redondeo"]) if h.detalle.get("redondeo") else None
            if regla and regla[1] == SIN_REDONDEO:
                regla = (2, SIN_REDONDEO)
            try:
                r = calcular_empresa(
                    empresa, h.periodo, h.cantidad, Previo(previo.cantidad, _importe_excel(previo)),
                    metodo=metodo, regla=regla, aplicar_criterio=False,
                )
            except (param.FaltaParametro, ValueError) as exc:
                resultado.errores.append(f"{empresa.estudio} / {empresa} {periodos.corto(h.periodo)}: {exc}")
                continue
            calculado = r.indexado if r.metodo == MetodoAplicado.ARRASTRE else r.tabla
            esperado = _importe_excel(h)
            digitos, _ = regla or empresa.regla_redondeo
            unidad = Decimal(1).scaleb(-digitos) if digitos <= 0 else Decimal("0.01")
            stats["total"] += 1
            dif = (calculado - esperado) if calculado is not None else None
            if dif is not None and abs(dif) < Decimal("0.01"):
                stats["exacto"] += 1
            elif dif is not None and abs(dif) <= unidad:
                stats["redondeo"] += 1
            elif dif is not None and esperado and abs(dif / esperado) < UMBRAL_MENOR:
                stats["menor"] += 1  # otra regla de redondeo en ese mes del Excel
            else:
                stats["diferencia"] += 1
                clave = "indexado" if r.metodo == MetodoAplicado.ARRASTRE else "tabla"
                resultado.diferencias.append(Comparacion(
                    estudio=empresa.estudio.nombre, empresa=empresa.razon_social, periodo=h.periodo,
                    cantidad_anterior=previo.cantidad, cantidad=h.cantidad, porcentaje=r.porcentaje,
                    esperado=esperado, calculado=calculado, metodo=r.metodo,
                    formula=r.detalle.get(clave, {}).get("formula", ""),
                    hoja_fila=f"{h.detalle.get('hoja', '')} fila {h.detalle.get('fila', '')}",
                ))
        transaction.set_rollback(True)  # los módulos que se hayan calculado al vuelo no se guardan
    return resultado


def exportar_csv(resultado: ResultadoValidacion, ruta: Path) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Estudio", "Empresa", "Período", "Q anterior", "Q", "%", "Excel", "Motor", "Diferencia",
                    "Dif %", "Método", "Fórmula motor", "Hoja / fila"])
        for c in resultado.diferencias:
            dif = c.diferencia
            dif_pct = (dif / c.esperado) if (dif is not None and c.esperado) else None
            w.writerow([
                c.estudio, c.empresa, periodos.corto(c.periodo), c.cantidad_anterior, c.cantidad,
                f"{c.porcentaje:.4f}".replace(".", ","), f"{c.esperado:.2f}".replace(".", ","),
                "" if c.calculado is None else f"{c.calculado:.2f}".replace(".", ","),
                "" if dif is None else f"{dif:.2f}".replace(".", ","),
                "" if dif_pct is None else f"{dif_pct:.2%}".replace(".", ","),
                c.metodo, c.formula, c.hoja_fila,
            ])
    return ruta
