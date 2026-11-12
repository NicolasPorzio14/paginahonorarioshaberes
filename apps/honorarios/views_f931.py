"""Carga de F931: individual (desde la empresa o la fila del período) y masiva (.zip o varios PDF)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.clientes.models import Empresa
from apps.migracion.normalizar import mejor_coincidencia

from . import f931
from .models import F931Pendiente, LoteF931, MotivoPendiente


def _sugerencia(pendiente: F931Pendiente, empresas: list[Empresa]) -> Empresa | None:
    """Empresa sugerida para un CUIT desconocido: la de nombre más parecido entre las que no tienen CUIT."""
    if pendiente.motivo == MotivoPendiente.VARIAS_EMPRESAS:
        return None
    sin_cuit = [e for e in empresas if not e.cuit]
    empresa, _ = mejor_coincidencia(pendiente.razon_social, sin_cuit, clave_fn=lambda e: e.razon_social, minimo=0.8)
    return empresa


@login_required
def cargar(request):
    resultado = None
    if request.method == "POST":
        subidas = [(a.name, a.read()) for a in request.FILES.getlist("archivos")]
        if not subidas:
            messages.warning(request, "Elegí uno o más archivos (.pdf o .zip).")
        else:
            resultado = f931.procesar_subidas(subidas, usuario=request.user)
            messages.success(
                request,
                f"{len(resultado.archivos)} archivos leídos: {resultado.contar('CARGADO')} cargados, "
                f"{resultado.contar('SIN_CAMBIOS')} sin cambios, {resultado.contar('PENDIENTE')} pendientes, "
                f"{resultado.contar('ERROR')} con error.",
            )

    empresas = list(Empresa.objects.filter(activo=True).select_related("estudio").order_by("estudio__nombre", "razon_social"))
    pendientes = list(F931Pendiente.objects.filter(resuelto=False).select_related("empresa", "lote"))
    for p in pendientes:
        p.sugerida = _sugerencia(p, empresas)
        if p.motivo == MotivoPendiente.VARIAS_EMPRESAS:
            p.opciones = [e for e in empresas if e.cuit == p.cuit]
    return render(request, "honorarios/f931.html", {
        "resultado": resultado, "pendientes": pendientes, "empresas": empresas,
        "lotes": LoteF931.objects.all()[:10],
    })


@login_required
@require_POST
def resolver(request, pk):
    pendiente = get_object_or_404(F931Pendiente, pk=pk)
    accion = request.POST.get("accion", "")
    empresa = None
    if request.POST.get("empresa", "").isdigit():
        empresa = Empresa.objects.filter(pk=int(request.POST["empresa"])).first()
    try:
        messages.success(request, f931.resolver_pendiente(pendiente, accion, request.user, empresa))
    except f931.ErrorF931 as exc:
        messages.error(request, str(exc))
    return redirect("honorarios:f931")


@login_required
@require_POST
def cargar_en_empresa(request, empresa_id):
    """Carga individual desde la ficha de la empresa (el período sale del propio F931)."""
    empresa = get_object_or_404(Empresa, pk=empresa_id)
    archivo = request.FILES.get("archivo")
    if archivo is None:
        messages.warning(request, "Elegí el PDF del F931.")
    else:
        r = f931.procesar_subidas([(archivo.name, archivo.read())], usuario=request.user, empresa=empresa)
        for a in r.archivos:
            nivel = {"ERROR": messages.error, "PENDIENTE": messages.warning}.get(a.estado, messages.success)
            nivel(request, a.mensaje)
    return redirect("clientes:empresa", pk=empresa.pk)
