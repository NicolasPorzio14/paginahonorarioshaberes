from django.contrib import admin

from apps.clientes.admin import AuditadoAdmin
from apps.core.admin_utils import PorcentajeAdminMixin, SoloConsultaAdmin, mes, pct, pesos

from .models import (
    AumentoEstudio, AumentoPeriodo, CriterioNomina, FilaTablaModulos, IndiceIPC, Origen, TablaModulos, ValorModulo,
    ValorModuloEstudio,
)


@admin.register(AumentoPeriodo)
class AumentoPeriodoAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {"porcentaje": "Ejemplo: 1,9 = 1,9 %. Al guardarlo a mano queda como carga manual."}
    list_display = ("mes", "porcentaje_", "origen", "ipc_mes_anterior", "observaciones")
    list_filter = ("origen",)
    date_hierarchy = "periodo"
    readonly_fields = AuditadoAdmin.readonly_fields + ("ipc_mes_anterior",)
    fields = ("periodo", "porcentaje", "observaciones", "ipc_mes_anterior", "origen", "creado", "modificado", "modificado_por")

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + ("origen",)

    def save_model(self, request, obj, form, change):
        if "porcentaje" in form.changed_data or not change:
            obj.origen = Origen.MANUAL
        super().save_model(request, obj, form, change)

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="% de aumento", ordering="porcentaje")
    def porcentaje_(self, obj):
        return pct(obj.porcentaje, 1)

    @admin.display(description="IPC del mes anterior")
    def ipc_mes_anterior(self, obj):
        return pct(obj.ipc_referencia)


@admin.register(AumentoEstudio)
class AumentoEstudioAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {"porcentaje": "% que usa este estudio en ese mes, en lugar del general. Ejemplo: 2,5."}
    list_display = ("estudio", "mes", "porcentaje_", "observaciones")
    list_filter = ("estudio",)

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="% de aumento")
    def porcentaje_(self, obj):
        return pct(obj.porcentaje, 1)


@admin.register(CriterioNomina)
class CriterioNominaAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {
        "umbral_pct": "Se aplica cuando la dotación supera la nómina inicial en MÁS de este %. Ejemplo: 15.",
        "descuento_adicionales_pct": "Descuento sobre el valor por empleado para los empleados que exceden la nómina inicial. Ejemplo: 15.",
    }
    list_display = ("desde", "umbral", "descuento", "observaciones")
    fields = ("vigente_desde", "umbral_pct", "descuento_adicionales_pct", "observaciones",
              "creado", "modificado", "modificado_por")

    @admin.display(description="Vigente desde", ordering="vigente_desde")
    def desde(self, obj):
        return mes(obj.vigente_desde)

    @admin.display(description="Umbral")
    def umbral(self, obj):
        return f"más de {pct(obj.umbral_pct, 0)}"

    @admin.display(description="Descuento a adicionales")
    def descuento(self, obj):
        return pct(obj.descuento_adicionales_pct, 0)


class FilaInline(admin.TabularInline):
    model = FilaTablaModulos
    extra = 0
    verbose_name = "tramo"
    verbose_name_plural = "Módulos por empleado según cantidad de empleados"


@admin.register(TablaModulos)
class TablaModulosAdmin(AuditadoAdmin):
    list_display = ("nombre", "desde", "factor_directores", "factor_casas_particulares")
    inlines = [FilaInline]
    fieldsets = (
        (None, {
            "fields": ("nombre", "vigente_desde", "factor_directores", "factor_casas_particulares", "observaciones"),
            "description": "Solo se usa para el valor de arranque de un cliente nuevo. Para un cambio de tabla, "
                           "cargá una versión nueva con su fecha: los meses anteriores no se modifican.",
        }),
        ("Auditoría", {"fields": ("creado", "modificado", "modificado_por"), "classes": ("collapse",)}),
    )

    @admin.display(description="Vigente desde", ordering="vigente_desde")
    def desde(self, obj):
        return mes(obj.vigente_desde)


@admin.register(IndiceIPC)
class IndiceIPCAdmin(SoloConsultaAdmin):
    list_display = ("mes", "indice", "variacion_", "actualizado")
    date_hierarchy = "periodo"

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Variación mensual")
    def variacion_(self, obj):
        return pct(obj.variacion)


@admin.register(ValorModulo)
class ValorModuloAdmin(AuditadoAdmin):
    list_display = ("mes", "tipo", "valor_", "origen")
    list_filter = ("tipo", "origen")
    date_hierarchy = "periodo"

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Valor", ordering="valor")
    def valor_(self, obj):
        return pesos(obj.valor, 2)


@admin.register(ValorModuloEstudio)
class ValorModuloEstudioAdmin(AuditadoAdmin):
    list_display = ("estudio", "mes", "valor_", "origen")
    list_filter = ("estudio", "origen")

    @admin.display(description="Período", ordering="periodo")
    def mes(self, obj):
        return mes(obj.periodo)

    @admin.display(description="Valor", ordering="valor")
    def valor_(self, obj):
        return pesos(obj.valor, 2)
