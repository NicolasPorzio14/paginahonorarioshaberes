from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Max, Q
from django.shortcuts import get_object_or_404, render

from apps.core import periodos
from apps.honorarios.models import HonorarioMensual
from apps.honorarios.motor.servicio import totales_por_estudio

from .models import Empresa, Estudio


def _ultimo_periodo():
    return HonorarioMensual.objects.aggregate(m=Max("periodo"))["m"]


@login_required
def estudios(request):
    """Estudios con el total del último período y el anterior."""
    periodo = periodos.normalizar(request.GET["periodo"]) if request.GET.get("periodo") else _ultimo_periodo()
    mostrar_inactivos = request.GET.get("inactivos") == "1"
    filas = []
    if periodo:
        actuales = {t.estudio.id: t for t in totales_por_estudio(periodo)}
        anteriores = {t.estudio.id: t for t in totales_por_estudio(periodos.anterior(periodo))}
    else:
        actuales = anteriores = {}
    consulta = Estudio.objects.all() if mostrar_inactivos else Estudio.objects.filter(activo=True)
    for estudio in consulta:
        actual, anterior = actuales.get(estudio.id), anteriores.get(estudio.id)
        filas.append({
            "estudio": estudio, "descuento": estudio.descuento_en(periodo or date.today()), "actual": actual, "anterior": anterior,
            "variacion": (actual.total / anterior.total - 1) if actual and anterior and anterior.total else None,
            "activas": estudio.empresas.filter(activo=True).count(),
        })
    total = sum((f["actual"].total for f in filas if f["actual"]), Decimal("0"))
    return render(request, "clientes/estudios.html", {
        "filas": filas, "periodo": periodo, "total": total, "mostrar_inactivos": mostrar_inactivos,
    })


@login_required
def estudio(request, pk):
    estudio = get_object_or_404(Estudio, pk=pk)
    meses = int(request.GET.get("meses", 12))
    hasta = _ultimo_periodo() or periodos.normalizar(date.today())
    desde = periodos.sumar_meses(hasta, -(meses - 1))
    columnas = list(periodos.rango(desde, hasta))

    historial = []
    for p in columnas:
        t = totales_por_estudio(p, estudio)
        historial.append(t[0] if t else None)

    # Matriz empresa x mes (importe y Q).
    matriz = defaultdict(dict)
    for h in HonorarioMensual.objects.filter(empresa__estudio=estudio, periodo__gte=desde, periodo__lte=hasta):
        matriz[h.empresa_id][h.periodo] = h
    mostrar_inactivas = request.GET.get("inactivas") == "1"
    empresas = estudio.empresas.all() if mostrar_inactivas else estudio.empresas.filter(Q(activo=True) | Q(id__in=matriz.keys()))
    filas = [{"empresa": e, "celdas": [matriz[e.id].get(p) for p in columnas]} for e in empresas]
    return render(request, "clientes/estudio.html", {
        "descuento": estudio.descuento_en(hasta),
        "cambios_descuento": sorted(estudio.cambios_descuento.all(), key=lambda c: c.vigente_desde),
        "hay_descuento": any(t and t.descuento for t in historial),
        "estudio": estudio, "columnas": columnas, "historial": historial, "filas": filas,
        "meses": meses, "grupos": estudio.grupos_envio.select_related("emisor"),
        "mostrar_inactivas": mostrar_inactivas,
    })


@login_required
def empresas(request):
    q = request.GET.get("q", "").strip()
    estudio_id = request.GET.get("estudio")
    consulta = Empresa.objects.select_related("estudio")
    if request.GET.get("inactivas") != "1":
        consulta = consulta.filter(activo=True)
    if q:
        consulta = consulta.filter(Q(razon_social__icontains=q) | Q(cuit__icontains=q))
    if estudio_id:
        consulta = consulta.filter(estudio_id=estudio_id)
    ultimos = {}
    periodo = _ultimo_periodo()
    if periodo:
        ultimos = {h.empresa_id: h for h in HonorarioMensual.objects.filter(periodo=periodo)}
    return render(request, "clientes/empresas.html", {
        "empresas": consulta[:500], "q": q, "estudio_id": estudio_id, "ultimos": ultimos, "periodo": periodo,
        "estudios": Estudio.objects.all(), "inactivas": request.GET.get("inactivas") == "1",
    })


@login_required
def empresa(request, pk):
    empresa = get_object_or_404(Empresa.objects.select_related("estudio", "grupo_envio", "grupo_envio__emisor"), pk=pk)
    historial = empresa.honorarios.order_by("-periodo")
    dotaciones = {d.periodo: d for d in empresa.dotaciones.all()}
    return render(request, "clientes/empresa.html", {
        "empresa": empresa, "historial": historial, "dotaciones": dotaciones,
        "extras": empresa.extras.order_by("-periodo")[:24],
    })
