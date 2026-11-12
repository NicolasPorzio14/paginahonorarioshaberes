"""Paso a estados por cliente: los períodos solo quedan abiertos o cerrados, y lo de períodos cerrados
(el historial del Excel) queda como enviado."""
from django.db import migrations


def adelante(apps, schema_editor):
    Periodo = apps.get_model("honorarios", "Periodo")
    HonorarioMensual = apps.get_model("honorarios", "HonorarioMensual")
    Periodo.objects.exclude(estado="CERRADO").update(estado="ABIERTO")
    cerrados = Periodo.objects.filter(estado="CERRADO").values_list("periodo", flat=True)
    HonorarioMensual.objects.filter(periodo__in=list(cerrados)).update(estado="ENVIADO")


class Migration(migrations.Migration):
    dependencies = [("honorarios", "0004_estados_por_cliente_y_f931")]
    operations = [migrations.RunPython(adelante, migrations.RunPython.noop)]
