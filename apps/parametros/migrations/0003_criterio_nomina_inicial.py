"""Criterio de variación de nómina comunicado por HABERES (mail del 02/11/2026, aplicado desde octubre 2026)."""
from datetime import date
from decimal import Decimal

from django.db import migrations


def crear(apps, schema_editor):
    CriterioNomina = apps.get_model("parametros", "CriterioNomina")
    CriterioNomina.objects.get_or_create(
        vigente_desde=date(2026, 10, 1),
        defaults={
            "umbral_pct": Decimal("0.15"),
            "descuento_adicionales_pct": Decimal("0.15"),
            "observaciones": "Mail de HABERES del 02/11/2026: si la nómina supera en más de un 15 % la inicial, "
                             "los empleados adicionales llevan −15 % sobre el valor por empleado actualizado.",
        },
    )


def borrar(apps, schema_editor):
    apps.get_model("parametros", "CriterioNomina").objects.filter(vigente_desde=date(2026, 10, 1)).delete()


class Migration(migrations.Migration):
    dependencies = [("parametros", "0002_criterio_nomina")]
    operations = [migrations.RunPython(crear, borrar)]
