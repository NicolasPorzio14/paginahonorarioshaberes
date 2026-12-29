from datetime import date

from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.urls import reverse

from apps.core import periodos
from apps.core.admin_utils import PanelAdmin, PorcentajeAdminMixin, enlace, pct

from .models import Descuento, DescuentoEstudio, Emisor, Empresa, Estudio, GrupoEnvio


class AuditadoAdmin(PanelAdmin):
    readonly_fields = ("creado", "modificado", "modificado_por")

    def save_model(self, request, obj, form, change):
        obj.modificado_por = request.user
        super().save_model(request, obj, form, change)


@admin.register(Emisor)
class EmisorAdmin(AuditadoAdmin):
    list_display = ("nombre", "cuit", "condicion_iva", "tipo_comprobante", "punto_venta", "activo")
    list_filter = ("activo", "tipo_comprobante")
    search_fields = ("nombre", "cuit")
    fieldsets = (
        (None, {
            "fields": ("nombre", "cuit", "condicion_iva", "tipo_comprobante", "punto_venta", "activo"),
            "description": "Las claves fiscales no se guardan acá: la factura electrónica usará el certificado de ARCA.",
        }),
        ("Otros", {"fields": ("observaciones", "creado", "modificado", "modificado_por"), "classes": ("collapse",)}),
    )


class EmpresaInline(admin.TabularInline):
    model = Empresa
    fields = ("razon_social", "cuit", "complejidad", "categoria", "nomina_inicial", "activo")
    extra = 0
    show_change_link = True


class CambioDescuentoForm(forms.ModelForm):
    def clean_vigente_desde(self):
        return periodos.normalizar(self.cleaned_data["vigente_desde"])


class CambioDescuentoFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        for form in self.deleted_forms:
            if form.instance.pk:
                vigente = DescuentoEstudio.objects.get(pk=form.instance.pk).vigente_desde
                if error := form.instance.error_por_mes_fijo(vigente):
                    raise ValidationError(f"No se puede borrar el cambio de {periodos.corto(vigente)}. {error}")


class CambioDescuentoInline(PorcentajeAdminMixin, admin.TabularInline):
    model = DescuentoEstudio
    form = CambioDescuentoForm
    formset = CambioDescuentoFormSet
    campos_porcentaje = {"descuento_pct": "Ejemplo: 20 = 20 %. Para quitarlo, 0."}
    fields = ("vigente_desde", "descuento_pct", "descuento_modo", "observaciones")
    extra = 0
    verbose_name_plural = "Cambios de descuento (rigen desde el mes indicado; los anteriores no se modifican)"


@admin.register(Estudio)
class EstudioAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {"descuento_pct": "Ejemplo: 20 = 20 %."}
    list_display = ("nombre", "es_directo", "frecuencia_ajuste", "descuento", "dotacion_mismo_mes",
                    "aplica_criterio_nomina", "empresas_activas", "activo")
    list_editable = ("dotacion_mismo_mes", "aplica_criterio_nomina", "activo")
    list_filter = ("activo", "es_directo", "frecuencia_ajuste", "aplica_criterio_nomina")
    search_fields = ("nombre", "cuit", "emails")
    inlines = [CambioDescuentoInline, EmpresaInline]
    fieldsets = (
        (None, {"fields": ("nombre", "codigo", "es_directo", "activo")}),
        ("Contacto y facturación", {"fields": ("cuit", "emails", "domicilio", "localidad")}),
        ("Dotación y criterio de nómina", {
            "fields": ("dotacion_mismo_mes", "aplica_criterio_nomina"),
            "description": "Qué F931 se usa para el honorario de cada mes y si se aplica el criterio del 15 %.",
        }),
        ("Actualización", {
            "fields": ("frecuencia_ajuste", "meses_ajuste", "dotacion_solo_en_ajuste"),
            "description": "Mensual: el % de cada mes. Trimestral: en los meses de ajuste, la suma de los % de los tres meses anteriores.",
        }),
        ("Descuento, redondeo y módulo", {
            "fields": ("descuento_pct", "descuento_modo", "redondeo_digitos", "redondeo_modo", "usa_modulo_general"),
            "description": "El módulo y el descuento \"en el alta\" se usan solo para el valor de arranque de un cliente nuevo.",
        }),
        ("Otros", {"fields": ("observaciones", "creado", "modificado", "modificado_por"), "classes": ("collapse",)}),
    )

    def get_fieldsets(self, request, obj=None):
        """Con meses cerrados o enviados, el descuento inicial se ve pero no se edita: se carga un cambio."""
        fieldsets = super().get_fieldsets(request, obj)
        if not self._descuento_fijo(obj):
            return fieldsets
        return [
            (titulo, {**opciones, "fields": ("descuento_inicial",) + tuple(
                c for c in opciones["fields"] if c not in ("descuento_pct", "descuento_modo"))}
             if "descuento_pct" in opciones["fields"] else opciones)
            for titulo, opciones in fieldsets
        ]

    def get_readonly_fields(self, request, obj=None):
        campos = tuple(super().get_readonly_fields(request, obj))
        return campos + ("descuento_inicial",) if self._descuento_fijo(obj) else campos

    @staticmethod
    def _descuento_fijo(obj):
        return obj is not None and obj.pk is not None and obj.ultimo_mes_fijo() is not None

    def save_formset(self, request, form, formset, change):
        if formset.model is DescuentoEstudio:
            for f in formset.forms:
                f.instance.modificado_por = request.user
        super().save_formset(request, form, formset, change)

    @admin.display(description="Descuento inicial")
    def descuento_inicial(self, obj):
        texto = Descuento(obj.descuento_pct, obj.descuento_modo).texto or "Sin descuento"
        return f"{texto}. Para modificarlo o quitarlo, agregá un cambio de descuento más abajo."

    @admin.display(description="Descuento")
    def descuento(self, obj):
        return obj.descuento_en(date.today()).texto or "—"

    @admin.display(description="Empresas activas")
    def empresas_activas(self, obj):
        return obj.empresas.filter(activo=True).count()


@admin.register(GrupoEnvio)
class GrupoEnvioAdmin(AuditadoAdmin):
    list_display = ("nombre", "estudio", "emisor", "modo_envio", "facturar", "destinatarios", "activo")
    list_editable = ("facturar", "activo")
    list_filter = ("modo_envio", "facturar", "emisor", "estudio", "activo")
    search_fields = ("nombre", "destinatarios")
    fieldsets = (
        (None, {"fields": ("nombre", "estudio", "activo")}),
        ("Envío", {"fields": ("destinatarios", "modo_envio", "adjuntar_detalle")}),
        ("Facturación", {"fields": ("facturar", "emisor")}),
        ("Otros", {"fields": ("observaciones", "creado", "modificado", "modificado_por"), "classes": ("collapse",)}),
    )


@admin.register(Empresa)
class EmpresaAdmin(PorcentajeAdminMixin, AuditadoAdmin):
    campos_porcentaje = {
        "ajuste_pct": "Recargo (+) o descuento (−) sobre la tabla, solo en el alta. Ejemplo: 15 = 15 % más; −5 = 5 % menos.",
    }
    list_display = ("razon_social", "estudio", "cuit", "complejidad", "categoria", "nomina_inicial", "ajuste",
                    "ver_historial", "activo")
    list_editable = ("complejidad", "nomina_inicial", "activo")
    list_filter = ("estudio", "activo", "complejidad", "categoria")
    search_fields = ("razon_social", "cuit", "email_facturacion")
    list_select_related = ("estudio",)
    autocomplete_fields = ("grupo_envio",)
    readonly_fields = AuditadoAdmin.readonly_fields + ("metodo",)
    fieldsets = (
        (None, {"fields": ("razon_social", "estudio", "nro_cliente", "activo", "fecha_alta", "fecha_baja")}),
        ("Facturación", {"fields": ("cuit", "condicion_iva", "domicilio", "localidad", "email_facturacion", "grupo_envio")}),
        ("Cálculo", {
            "fields": ("nomina_inicial", "complejidad", "categoria", "ajuste_pct", "excluida_descuento_estudio"),
            "description": "Cada mes se aplica la fórmula: honorario anterior / empleados anteriores × (1 + %) × empleados. "
                           "La complejidad y el ajuste se usan solo en el alta.",
        }),
        ("Redondeo particular", {
            "fields": ("redondeo_digitos", "redondeo_modo"),
            "description": "Vacío = el del estudio.",
            "classes": ("collapse",),
        }),
        ("Otros", {"fields": ("observaciones", "metodo", "creado", "modificado", "modificado_por"), "classes": ("collapse",)}),
    )

    @admin.display(description="Ajuste del alta")
    def ajuste(self, obj):
        return pct(obj.ajuste_pct) if obj.ajuste_pct else "—"

    @admin.display(description="Historial")
    def ver_historial(self, obj):
        return enlace(reverse("clientes:empresa", args=[obj.pk]), "ver")
