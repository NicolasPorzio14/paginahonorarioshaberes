from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.clientes.models import Empresa, Estudio, ModoDescuento
from apps.core import periodos
from apps.core.redondeo import ABAJO, redondear
from apps.parametros import servicios as param

from . import f931
from .forms import PresupuestoForm
from .models import (
    DotacionMensual, EstadoHonorario, FuenteDotacion, HonorarioMensual, OpcionHonorario, Periodo, Presupuesto,
    TipoPresupuesto,
)
from .motor import calculo
from .motor.servicio import (
    ErrorCalculo, calcular_periodo, cambiar_estado, cambiar_estado_honorarios, elegir_opcion, obtener_periodo,
    totales_por_estudio,
)
from .motor.servicio import periodo_dotacion as periodo_dotacion_de


def _periodo_de_url(texto: str) -> date:
    return periodos.normalizar(texto)


def _volver(request, defecto: str):
    destino = request.POST.get("volver", "")
    if destino and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()}):
        return redirect(destino)
    return redirect(defecto)


@login_required
def lista_periodos(request):
    resumen = {
        r["periodo"]: r
        for r in HonorarioMensual.objects.values("periodo").annotate(
            total=Sum("honorario_final"), empresas=Count("id"), empleados=Sum("cantidad"),
        )
    }
    filas = [{"p": p, "r": resumen.get(p.periodo, {})} for p in Periodo.objects.order_by("-periodo")]
    sugerido = periodos.normalizar(date.today())
    return render(request, "honorarios/periodos.html", {"filas": filas, "sugerido": sugerido})


@login_required
def abrir_periodo(request):
    """Desde el formulario 'Ir a período' (?periodo=YYYY-MM)."""
    try:
        periodo = _periodo_de_url(request.GET["periodo"])
    except (KeyError, ValueError):
        messages.error(request, "Período inválido.")
        return redirect("honorarios:periodos")
    return redirect("honorarios:periodo", periodo=f"{periodo:%Y-%m}")


ESTADOS_FILA = [
    ("SIN_F931", "Sin F931"),
    ("LISTO", "Con F931, sin calcular"),
    (EstadoHonorario.CALCULADO, "Calculado"),
    (EstadoHonorario.APROBADO, "Aprobado"),
    (EstadoHonorario.ENVIADO, "Enviado"),
]


def _filas_periodo(periodo: date, estudio: Estudio | None = None):
    """Todas las empresas activas del período (con o sin honorario), agrupadas por estudio."""
    honorarios = {
        h.empresa_id: h for h in HonorarioMensual.objects.filter(periodo=periodo).select_related("empresa__estudio")
    }
    empresas = (
        Empresa.objects.filter(estudio__activo=True)
        .filter(Q(activo=True) | Q(id__in=honorarios.keys()))
        .select_related("estudio").order_by("-estudio__es_directo", "estudio__nombre", "razon_social")
    )
    if estudio is not None:
        empresas = empresas.filter(estudio=estudio)
    p_anterior = periodos.anterior(periodo)
    dotaciones = {
        (d.empresa_id, d.periodo): d for d in DotacionMensual.objects.filter(periodo__in=[periodo, p_anterior])
    }
    anteriores = {h.empresa_id: h for h in HonorarioMensual.objects.filter(periodo=p_anterior)}
    grupos: dict[int, dict] = {}
    for e in empresas:
        h = honorarios.get(e.id)
        p_dot = periodo_dotacion_de(e.estudio, periodo)
        dotacion = dotaciones.get((e.id, p_dot))
        estado = h.estado if h else ("LISTO" if dotacion else "SIN_F931")
        grupo = grupos.setdefault(e.estudio_id, {"estudio": e.estudio, "filas": []})
        grupo["filas"].append({
            "empresa": e, "h": h, "anterior": anteriores.get(e.id), "dotacion": dotacion,
            "periodo_f931": p_dot, "estado": estado,
        })
    return list(grupos.values())


@login_required
def detalle_periodo(request, periodo):
    periodo = _periodo_de_url(periodo)
    obj = Periodo.objects.filter(periodo=periodo).first()
    estudio_id = request.GET.get("estudio")
    filtro_estado = request.GET.get("estado", "")
    solo_alertas = request.GET.get("alertas") == "1"
    estudio = Estudio.objects.filter(pk=estudio_id).first() if estudio_id else None

    grupos = _filas_periodo(periodo, estudio)
    conteo = {clave: 0 for clave, _ in ESTADOS_FILA}
    for g in grupos:
        for f in g["filas"]:
            conteo[f["estado"]] += 1
    if filtro_estado or solo_alertas:
        for g in grupos:
            g["filas"] = [
                f for f in g["filas"]
                if (not filtro_estado or f["estado"] == filtro_estado) and (not solo_alertas or (f["h"] and f["h"].alertas))
            ]
        grupos = [g for g in grupos if g["filas"]]
    totales = {t.estudio.id: t for t in totales_por_estudio(periodo, estudio)}
    for g in grupos:
        g["total"] = totales.get(g["estudio"].id)

    return render(request, "honorarios/periodo.html", {
        "periodo": periodo, "obj": obj, "grupos": grupos, "estados": ESTADOS_FILA, "conteo": conteo,
        "filtro_estado": filtro_estado, "estudios": Estudio.objects.filter(activo=True), "estudio": estudio,
        "solo_alertas": solo_alertas, "editable": obj is None or obj.editable,
        "total_general": sum((t.total for t in totales_por_estudio(periodo)), Decimal("0")),
        "periodo_dotacion": periodos.anterior(periodo),
        "estudios_mismo_mes": [e.nombre for e in Estudio.objects.filter(activo=True, dotacion_mismo_mes=True)],
    })


def _mensajes_calculo(request, r):
    messages.success(request, f"{r.calculadas} empresas calculadas ({r.con_alertas} con alertas).")
    if r.sin_f931:
        messages.info(request, f"{len(r.sin_f931)} sin F931 quedaron pendientes: " + ", ".join(r.sin_f931[:8])
                      + ("…" if len(r.sin_f931) > 8 else ""))
    if r.omitidas:
        messages.info(request, f"{len(r.omitidas)} no se tocaron: " + "; ".join(r.omitidas[:8])
                      + ("…" if len(r.omitidas) > 8 else ""))
    for e in r.errores[:10]:
        messages.error(request, e)


@login_required
@require_POST
def calcular(request, periodo):
    """Calcula todas las empresas que tienen su F931 cargado (las demás quedan pendientes)."""
    periodo = _periodo_de_url(periodo)
    try:
        r = calcular_periodo(
            periodo, usuario=request.user,
            respetar_elecciones=request.POST.get("resetear") != "1",
            sobrescribir_excel=request.POST.get("sobrescribir_excel") == "1",
        )
    except ErrorCalculo as exc:
        messages.error(request, str(exc))
    else:
        _mensajes_calculo(request, r)
    return redirect("honorarios:periodo", periodo=f"{periodo:%Y-%m}")


@login_required
@require_POST
def acciones(request, periodo):
    """Acción sobre los clientes seleccionados (uno o varios)."""
    periodo = _periodo_de_url(periodo)
    destino = _volver(request, reverse("honorarios:periodo", args=[f"{periodo:%Y-%m}"]))
    ids = [int(i) for i in request.POST.getlist("empresas") if i.isdigit()]
    accion = request.POST.get("accion", "")
    if not ids:
        messages.warning(request, "No seleccionaste ningún cliente.")
        return destino
    empresas = Empresa.objects.filter(pk__in=ids)
    try:
        if accion == "CALCULAR":
            # Elegidos a mano: si alguno no tiene F931 se calcula con la cantidad anterior y queda el aviso.
            r = calcular_periodo(periodo, usuario=request.user, empresas=empresas, sin_f931_usar_anterior=True)
            _mensajes_calculo(request, r)
        else:
            r = cambiar_estado_honorarios(
                HonorarioMensual.objects.filter(periodo=periodo, empresa__in=empresas), accion, request.user,
            )
            messages.success(request, f"{r.cambiados} {r.texto}.")
            if r.omitidos:
                messages.info(request, f"{len(r.omitidos)} sin cambios: " + "; ".join(r.omitidos[:8])
                              + ("…" if len(r.omitidos) > 8 else ""))
    except ErrorCalculo as exc:
        messages.error(request, str(exc))
    return destino


@login_required
@require_POST
def subir_f931_empresa(request, periodo, empresa_id):
    """Carga individual desde la fila del período: lee el F931, lo carga y calcula ese cliente."""
    periodo = _periodo_de_url(periodo)
    empresa = get_object_or_404(Empresa.objects.select_related("estudio"), pk=empresa_id)
    archivo = request.FILES.get("archivo")
    if archivo is None:
        messages.warning(request, "Elegí el PDF del F931.")
        return _volver(request, "honorarios:periodos")
    r = f931.procesar_subidas(
        [(archivo.name, archivo.read())], usuario=request.user, empresa=empresa,
        periodo_esperado=periodo_dotacion_de(empresa.estudio, periodo),
    )
    for a in r.archivos:
        nivel = {"ERROR": messages.error, "PENDIENTE": messages.warning}.get(a.estado, messages.success)
        nivel(request, a.mensaje)
    if any(a.estado in ("CARGADO", "SIN_CAMBIOS") for a in r.archivos):
        try:
            _mensajes_calculo(request, calcular_periodo(periodo, usuario=request.user,
                                                        empresas=Empresa.objects.filter(pk=empresa.pk)))
        except ErrorCalculo as exc:
            messages.error(request, str(exc))
    return _volver(request, "honorarios:periodos")


@login_required
@require_POST
def estado(request, periodo, nuevo):
    obj = obtener_periodo(_periodo_de_url(periodo))
    try:
        cambiar_estado(obj, nuevo, request.user)
        messages.success(request, f"{obj}: {obj.get_estado_display().lower()}.")
        if nuevo == "CERRADO":
            sin_enviar = HonorarioMensual.objects.filter(periodo=obj.periodo).exclude(estado=EstadoHonorario.ENVIADO).count()
            if sin_enviar:
                messages.warning(request, f"Quedaron {sin_enviar} honorarios sin marcar como enviados.")
    except ErrorCalculo as exc:
        messages.error(request, str(exc))
    return redirect("honorarios:periodo", periodo=periodo)


@login_required
@require_POST
def elegir(request, pk):
    honorario = get_object_or_404(HonorarioMensual, pk=pk)
    opcion = request.POST.get("opcion")
    manual = None
    if opcion == OpcionHonorario.MANUAL:
        try:
            manual = Decimal(request.POST.get("manual", "").replace(".", "").replace(",", "."))
        except InvalidOperation:
            messages.error(request, "Importe manual inválido (usá el formato 123456 o 123.456,50).")
            return _volver(request, "honorarios:periodos")
    try:
        elegir_opcion(honorario, opcion, manual, request.POST.get("motivo", ""), request.user)
        messages.success(request, f"{honorario.empresa}: {honorario.get_opcion_elegida_display().lower()} "
                                  f"(${honorario.honorario_final:,.0f}).".replace(",", "."))
    except ErrorCalculo as exc:
        messages.error(request, f"{honorario.empresa}: {exc}")
    return _volver(request, "honorarios:periodos")


@login_required
def dotacion(request, periodo):
    """Carga manual de la dotación (hasta tener el lector de F931): el F931 de M-1, o el de M en los
    estudios que usan el del mismo mes."""
    periodo = _periodo_de_url(periodo)
    periodo_dotacion = periodos.anterior(periodo)
    estudio_id = request.GET.get("estudio") or request.POST.get("estudio")
    empresas = Empresa.objects.filter(activo=True, estudio__activo=True).select_related("estudio")
    if estudio_id:
        empresas = empresas.filter(estudio_id=estudio_id)
    rango = [periodos.anterior(periodo_dotacion), periodo_dotacion, periodo]
    cargadas = {(d.empresa_id, d.periodo): d for d in DotacionMensual.objects.filter(periodo__in=rango)}

    if request.method == "POST":
        guardadas = 0
        with transaction.atomic():
            for empresa in empresas:
                valor = request.POST.get(f"q_{empresa.pk}", "").strip()
                if valor == "":
                    continue
                try:
                    cantidad = int(valor)
                except ValueError:
                    messages.error(request, f"{empresa}: cantidad inválida ({valor}).")
                    continue
                p_dot = periodo_dotacion_de(empresa.estudio, periodo)
                existente = cargadas.get((empresa.pk, p_dot))
                if existente and existente.cantidad == cantidad:
                    continue
                DotacionMensual.objects.update_or_create(
                    empresa=empresa, periodo=p_dot,
                    defaults={"cantidad": cantidad, "fuente": FuenteDotacion.MANUAL, "modificado_por": request.user},
                )
                guardadas += 1
        messages.success(request, f"Dotación para {periodos.etiqueta(periodo)}: {guardadas} empresas actualizadas. "
                                  "Recalculá el período para aplicarla.")
        url = f"?estudio={estudio_id}" if estudio_id else ""
        return redirect(f"{request.path}{url}")

    filas = []
    for e in empresas:
        p_dot = periodo_dotacion_de(e.estudio, periodo)
        actual, anterior = cargadas.get((e.pk, p_dot)), cargadas.get((e.pk, periodos.anterior(p_dot)))
        sugerido = actual.cantidad if actual else (anterior.cantidad if anterior else "")
        filas.append({"empresa": e, "periodo_f931": p_dot, "actual": actual, "anterior": anterior, "sugerido": sugerido})
    return render(request, "honorarios/dotacion.html", {
        "periodo": periodo, "periodo_dotacion": periodo_dotacion, "filas": filas,
        "estudios": Estudio.objects.filter(activo=True), "estudio_id": estudio_id,
    })


@login_required
def presupuesto(request):
    resultado = None
    form = PresupuestoForm(request.POST or None, initial={"periodo": f"{date.today():%Y-%m}"})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            periodo = periodos.normalizar(d["periodo"])
            estudio = d["estudio"]
            categoria_motor = {"DIRECTORES": calculo.CATEGORIA_DIRECTORES, "CASAS_PART": calculo.CATEGORIA_CASAS}.get(d["categoria"], "NORMAL")
            if estudio:
                valor_modulo, fuente = param.modulo_estudio(estudio, periodo, categoria_motor)
                descuento = form.fraccion(d["descuento"]) if d["descuento"] not in (None, "") else (
                    estudio.descuento_pct if estudio.descuento_modo == ModoDescuento.ARRANQUE else Decimal("0"))
            else:
                tipo = "DIRECTORES" if categoria_motor == calculo.CATEGORIA_DIRECTORES else "GENERAL"
                valor_modulo, fuente = param.modulo_general(periodo, tipo), "módulo general (hoja DATOS)"
                descuento = form.fraccion(d["descuento"])
            reglas = param.reglas_tabla(periodo)
            res = calculo.honorario_por_tabla(
                reglas, d["cantidad"], d["complejidad"], valor_modulo, categoria=categoria_motor,
                ajuste_pct=form.fraccion(d["ajuste"]), descuento_pct=descuento,
            )
            # Igual que la hoja CÁLCULO: REDONDEAR.MENOS a la decena.
            honorario = redondear(res.importe, -1, ABAJO)
            costo = (honorario / d["cantidad"]).quantize(Decimal("0.01"))
            blanqueo = None
            if d["tipo"] == TipoPresupuesto.BLANQUEO:
                blanqueo = calculo.honorario_blanqueo(
                    d["cantidad_blanqueo"] or d["cantidad"], d["periodos_blanqueo"], costo,
                    form.fraccion(d["descuento_blanqueo"]),
                ).quantize(Decimal("0.01"))
            resultado = {
                "valor_modulo": valor_modulo, "fuente": fuente, "formula": res.formula, "honorario": honorario,
                "costo": costo, "blanqueo": blanqueo, "modulos": res.modulos_unitarios, "descuento": descuento,
            }
            if d["guardar"]:
                Presupuesto.objects.create(
                    prospecto=d["prospecto"], estudio=estudio, tipo=d["tipo"], periodo=periodo,
                    cantidad=d["cantidad"], complejidad=d["complejidad"], categoria=d["categoria"],
                    descuento_pct=descuento, ajuste_pct=form.fraccion(d["ajuste"]),
                    cantidad_blanqueo=d["cantidad_blanqueo"], periodos_blanqueo=d["periodos_blanqueo"],
                    descuento_blanqueo_pct=form.fraccion(d["descuento_blanqueo"]),
                    valor_modulo=valor_modulo, honorario=honorario, costo_por_empleado=costo,
                    honorario_blanqueo=blanqueo, detalle={"formula": res.formula, "fuente_modulo": fuente},
                    modificado_por=request.user,
                )
                messages.success(request, "Presupuesto guardado.")
        except (param.FaltaParametro, ValueError) as exc:
            messages.error(request, str(exc))
    return render(request, "honorarios/presupuesto.html", {
        "form": form, "resultado": resultado, "ultimos": Presupuesto.objects.select_related("estudio")[:15],
    })


@login_required
def exportar(request, periodo):
    """Planilla del período: una hoja de resumen por estudio y una con el detalle por empresa."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    periodo = _periodo_de_url(periodo)
    totales = totales_por_estudio(periodo)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Resumen"
    negrita = Font(bold=True)
    ws.append([f"Honorarios {periodos.etiqueta(periodo)}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append(["Estudio", "Empresas", "Empleados", "Subtotal", "Descuento", "Total"])
    for c in ws[3]:
        c.font = negrita
    for t in totales:
        ws.append([t.estudio.nombre, len(t.honorarios), t.empleados, float(t.subtotal), float(t.descuento), float(t.total)])
    ws.append(["TOTAL", None, sum(t.empleados for t in totales), None, None, float(sum((t.total for t in totales), Decimal(0)))])
    for c in ws[ws.max_row]:
        c.font = negrita

    det = wb.create_sheet("Detalle")
    det.append(["Estudio", "Empresa", "CUIT", "Complejidad", "Nómina inicial", "Empleados", "% aplicado", "Método",
                "Valor por empleado", "Calculado", "Opción", "Honorario", "Motivo ajuste", "Alertas", "Cálculo"])
    for c in det[1]:
        c.font = negrita
        c.fill = PatternFill("solid", fgColor="DDE3EA")
    for t in totales:
        for h in t.honorarios:
            calculado = h.honorario_indexado if h.honorario_indexado is not None else h.honorario_tabla
            det.append([
                t.estudio.nombre, h.empresa.razon_social, h.empresa.cuit, h.empresa.get_complejidad_display(),
                h.empresa.nomina_inicial, h.cantidad, float(h.porcentaje_aplicado), h.get_metodo_aplicado_display(),
                float(h.valor_unitario_base) if h.valor_unitario_base is not None else None,
                float(calculado) if calculado is not None else None,
                h.get_opcion_elegida_display(), float(h.honorario_final),
                h.motivo_ajuste, " | ".join(a["mensaje"] for a in h.alertas),
                (h.detalle.get("indexado") or h.detalle.get("tabla") or {}).get("formula", ""),
            ])
    for hoja, anchos in ((ws, [38, 10, 10, 14, 14, 14]), (det, [30, 40, 13, 11, 10, 10, 10, 22, 13, 13, 10, 13, 25, 60, 60])):
        for i, ancho in enumerate(anchos):
            hoja.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = ancho
    for fila in det.iter_rows(min_row=2):
        fila[6].number_format = "0.0%"
        fila[8].number_format = "#,##0.00"
        for i in (9, 11):
            fila[i].number_format = "#,##0"
    for fila in ws.iter_rows(min_row=4):
        for i in (3, 4, 5):
            fila[i].number_format = "#,##0"

    salida = BytesIO()
    wb.save(salida)
    respuesta = HttpResponse(
        salida.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    respuesta["Content-Disposition"] = f'attachment; filename="honorarios_{periodo:%Y_%m}.xlsx"'
    return respuesta
