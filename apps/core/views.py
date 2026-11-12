from datetime import date

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.shortcuts import render

from apps.clientes.models import Empresa, Estudio
from apps.core import periodos
from apps.honorarios.models import EstadoPeriodo, HonorarioMensual, Periodo
from apps.parametros.models import AumentoPeriodo, IndiceIPC


@login_required
def inicio(request):
    hoy = date.today()
    periodo_actual = periodos.normalizar(hoy)
    abiertos = Periodo.objects.exclude(estado=EstadoPeriodo.CERRADO).order_by("-periodo")
    ultimo_cerrado = Periodo.objects.filter(estado=EstadoPeriodo.CERRADO).order_by("-periodo").first()

    resumen_actual = HonorarioMensual.objects.filter(periodo=periodo_actual).aggregate(
        total=Sum("honorario_final"), empresas=Count("id"), empleados=Sum("cantidad"),
    )
    con_alertas = sum(
        1 for alertas in HonorarioMensual.objects.filter(periodo=periodo_actual).values_list("alertas", flat=True)
        if alertas
    )
    contexto = {
        "periodo_actual": periodo_actual,
        "abiertos": abiertos,
        "ultimo_cerrado": ultimo_cerrado,
        "resumen_actual": resumen_actual,
        "con_alertas": con_alertas,
        "ultimo_ipc": IndiceIPC.objects.order_by("-periodo").first(),
        "aumento_actual": AumentoPeriodo.objects.filter(periodo=periodo_actual).first(),
        "aumento_siguiente": AumentoPeriodo.objects.filter(periodo=periodos.siguiente(periodo_actual)).first(),
        "periodo_siguiente": periodos.siguiente(periodo_actual),
        "estudios": Estudio.objects.filter(activo=True).count(),
        "empresas": Empresa.objects.filter(activo=True).count(),
    }
    return render(request, "core/inicio.html", contexto)
