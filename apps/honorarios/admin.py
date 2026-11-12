from django.contrib import admin
from django.urls import reverse

from apps.clientes.admin import AuditadoAdmin
from apps.core.admin_utils import PorcentajeAdminMixin, SoloConsultaAdmin, enlace, mes, pct, pesos

from .models import DotacionMensual, HonorarioMensual, LoteF931, Periodo, Presupuesto, ServicioExtra


@admin.register(LoteF931)
class LoteF931Admin(SoloConsultaAdmin):
    list_display = ("creado", "nombre", "archivos", "cargados", "pendientes", "errores", "modificado_por")

    @admin.display(description="Cargados")
    def cargados(self, obj):
        return obj.resumen.get("CARGADO", 0)

    @admin.display(description="Pendientes")
    def pendientes(self, obj):
        return obj.resumen.get("PENDIENTE", 0)

    @admin.display(description="Errores")
    def errores(self, obj):
        return obj.resumen.get("ERROR", 0)


def _url_periodo(periodo, estudio_id=None) -> str:
    url = reverse("honorarios:periodo", args=[f"{periodo:%Y-%m}"])
    return f"{url}?estudio={estudio_id}" if estudio_id else url


@admin.register(Periodo)
class PeriodoAdmin(AuditadoAdmin):
    list_display = ("mes", "estado", "fecha_calculo", "fecha_aprobacion", "aprobado_por", "abrir")
    list_filter = ("estado",)
    readonly_fields = AuditadoAdmin.readonly_fields + ("estado", "fecha_calculo", "fecha_aprobacion", "aprobado_por")
    fieldsets = (
        (None, {
            "fields": ("periodo", "estado", "observaciones"),
            "description": "El cálculo, la aprobación y el cierre se hacen desde la pantalla del período.",
        }),
        ("Seguimiento", {"fields": ("fecha_calculo", "fecha_aprobacion", "aprobado_por", "creado", "modificado", "modificado_por")}),
    )

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="")
    def abrir(self, obj):
        return enlace(_url_periodo(obj.periodo), "Abrir el período")


@admin.register(DotacionMensual)
class DotacionMensualAdmin(AuditadoAdmin):
    list_display = ("empresa", "estudio", "mes", "cantidad", "fuente", "archivo")
    list_display_links = ("empresa",)
    list_editable = ("cantidad",)
    list_filter = ("fuente", "empresa__estudio")
    search_fields = ("empresa__razon_social",)
    date_hierarchy = "periodo"
    autocomplete_fields = ("empresa",)
    list_select_related = ("empresa", "empresa__estudio")

    @admin.display(description="F931 de", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Estudio", ordering="empresa__estudio__nombre")
    def estudio(self, obj):
        return obj.empresa.estudio


@admin.register(HonorarioMensual)
class HonorarioMensualAdmin(SoloConsultaAdmin):
    """Solo consulta: los importes se calculan, eligen y corrigen en la pantalla del período."""

    list_display = ("empresa", "estudio", "mes", "cantidad", "porcentaje", "valor_por_empleado", "honorario",
                    "opcion_elegida", "origen", "revisar")
    list_filter = ("origen", "opcion_elegida", "empresa__estudio")
    search_fields = ("empresa__razon_social",)
    date_hierarchy = "periodo"
    list_select_related = ("empresa", "empresa__estudio")

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Estudio", ordering="empresa__estudio__nombre")
    def estudio(self, obj):
        return obj.empresa.estudio

    @admin.display(description="%")
    def porcentaje(self, obj):
        return pct(obj.porcentaje_aplicado, 1)

    @admin.display(description="Valor x empleado")
    def valor_por_empleado(self, obj):
        return pesos(obj.valor_unitario_base, 2)

    @admin.display(description="Honorario", ordering="honorario_final")
    def honorario(self, obj):
        return pesos(obj.honorario_final)

    @admin.display(description="")
    def revisar(self, obj):
        return enlace(_url_periodo(obj.periodo, obj.empresa.estudio_id), "Ver en el período")


@admin.register(ServicioExtra)
class ServicioExtraAdmin(AuditadoAdmin):
    list_display = ("cliente_nombre", "concepto", "mes", "monto_", "recurrente", "se_indexa", "empresa")
    list_filter = ("recurrente", "se_indexa", "origen")
    search_fields = ("cliente_nombre", "concepto")
    autocomplete_fields = ("empresa",)

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Monto", ordering="monto")
    def monto_(self, obj):
        return pesos(obj.monto)


@admin.register(Presupuesto)
class PresupuestoAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {
        "descuento_pct": "Ejemplo: 20 = 20 %.", "ajuste_pct": "Ejemplo: 15 = 15 % más; −5 = 5 % menos.",
        "descuento_blanqueo_pct": "Ejemplo: 20 = 20 %.",
    }
    list_display = ("prospecto", "fecha", "tipo", "cantidad", "complejidad", "honorario_", "blanqueo_")
    list_filter = ("tipo",)
    search_fields = ("prospecto",)

    @admin.display(description="Honorario mensual", ordering="honorario")
    def honorario_(self, obj):
        return pesos(obj.honorario)

    @admin.display(description="Blanqueo")
    def blanqueo_(self, obj):
        return pesos(obj.honorario_blanqueo)
