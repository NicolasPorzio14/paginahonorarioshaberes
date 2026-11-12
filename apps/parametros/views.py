from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.core import periodos

from .ipc import ErrorIPC, actualizar_ipc
from .models import AumentoPeriodo, CriterioNomina, IndiceIPC, Origen, TablaModulos, TipoModulo, ValorModulo


@login_required
def panel(request):
    hoy = periodos.normalizar(date.today())
    hasta = periodos.siguiente(hoy)
    desde = periodos.sumar_meses(hasta, -int(request.GET.get("meses", 18)) + 1)
    aumentos = {a.periodo: a for a in AumentoPeriodo.objects.filter(periodo__gte=desde, periodo__lte=hasta)}
    ipcs = {i.periodo: i for i in IndiceIPC.objects.filter(periodo__gte=periodos.anterior(desde), periodo__lte=hasta)}
    modulos = {(m.periodo, m.tipo): m for m in ValorModulo.objects.filter(periodo__gte=desde, periodo__lte=hasta)}
    filas = []
    for p in reversed(list(periodos.rango(desde, hasta))):
        ipc_ref = ipcs.get(periodos.anterior(p))
        aumento = aumentos.get(p)
        filas.append({
            "periodo": p,
            "ipc_periodo": periodos.anterior(p),
            "ipc": ipc_ref,
            "aumento": aumento,
            "difiere": bool(aumento and ipc_ref and ipc_ref.variacion is not None
                            and abs(aumento.porcentaje - ipc_ref.variacion) >= Decimal("0.0006")),
            "modulo": modulos.get((p, TipoModulo.GENERAL)),
            "directores": modulos.get((p, TipoModulo.DIRECTORES)),
        })
    return render(request, "parametros/panel.html", {
        "filas": filas, "tabla": TablaModulos.vigente(hoy), "ultimo_ipc": IndiceIPC.objects.order_by("-periodo").first(),
        "criterio": CriterioNomina.vigente(hasta),
    })


@login_required
@require_POST
def actualizar(request):
    try:
        r = actualizar_ipc()
    except ErrorIPC as exc:
        messages.error(request, str(exc))
        return redirect("parametros:panel")
    texto = f"IPC actualizado (último publicado: {periodos.corto(r.ultimo_periodo_ipc)})." if r.ultimo_periodo_ipc else "La API no devolvió datos."
    if r.aumentos_creados:
        texto += " Nuevos % propuestos: " + "; ".join(r.aumentos_creados) + "."
    messages.success(request, texto)
    for d in r.diferencias:
        messages.warning(request, f"Difiere del IPC (no se modificó): {d}")
    return redirect("parametros:panel")


@login_required
@require_POST
def guardar_aumento(request):
    try:
        periodo = periodos.normalizar(request.POST["periodo"])
        porcentaje = Decimal(request.POST["porcentaje"].replace(",", ".")) / 100
    except (KeyError, ValueError, InvalidOperation):
        messages.error(request, "Período o porcentaje inválido.")
        return redirect("parametros:panel")
    aumento, creado = AumentoPeriodo.objects.get_or_create(
        periodo=periodo, defaults={"porcentaje": porcentaje, "origen": Origen.MANUAL},
    )
    if not creado:
        aumento.porcentaje = porcentaje
        aumento.origen = Origen.MANUAL
    aumento.observaciones = request.POST.get("observaciones", aumento.observaciones)
    aumento.modificado_por = request.user
    aumento.save()
    messages.success(request, f"% de {periodos.etiqueta(periodo)} guardado: {porcentaje:.2%}.")
    return redirect("parametros:panel")
