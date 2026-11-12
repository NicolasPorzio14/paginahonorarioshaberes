"""Ayudas para que el panel de administración muestre los datos como los lee la gente."""
from decimal import Decimal

from django import forms
from django.contrib import admin
from django.db import models
from django.utils.html import format_html
from django.utils.text import capfirst

from apps.core import periodos
from apps.core.formato import pct, pesos  # noqa: F401  (se reexportan para los admin)


class CampoPorcentaje(forms.DecimalField):
    """Se carga y se muestra en % (20 = 20 %; 1,9 = 1,9 %); en la base se guarda la fracción (0.20).

    Acepta coma o punto decimal ("1,9" y "1.9"); con coma, el punto se toma como separador de miles.
    """

    widget = forms.TextInput

    def widget_attrs(self, widget):
        return {"inputmode": "decimal", "size": 8}

    def prepare_value(self, value):
        if isinstance(value, (Decimal, int, float)) and not isinstance(value, bool):
            porcentaje = (Decimal(str(value)) * 100).normalize()
            return f"{porcentaje:f}".replace(".", ",")
        return value  # lo que escribió la persona (formulario con errores)

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(" ", "").replace("%", "")
            if "," in value:
                value = value.replace(".", "").replace(",", ".")
        valor = super().to_python(value)
        return None if valor is None else valor / 100


class PorcentajeAdminMixin:
    """`campos_porcentaje` = {campo: ayuda}: esos campos se editan en %."""

    campos_porcentaje: dict[str, str] = {}

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        campo = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in self.campos_porcentaje and campo is not None:
            return CampoPorcentaje(
                label=f"{campo.label} (%)", required=campo.required, initial=campo.initial,
                help_text=self.campos_porcentaje[db_field.name],
                max_digits=db_field.max_digits, decimal_places=db_field.decimal_places,
            )
        return campo


def mes(valor) -> str:
    return periodos.etiqueta(valor) if valor else "—"


def enlace(url: str, texto: str):
    return format_html('<a href="{}">{}</a>', url, texto)


class PanelAdmin(admin.ModelAdmin):
    """Base de todas las pantallas del panel: títulos simples y cajas de texto de tamaño razonable."""

    list_per_page = 50
    formfield_overrides = {models.TextField: {"widget": forms.Textarea(attrs={"rows": 3, "cols": 80})}}

    def changelist_view(self, request, extra_context=None):
        titulo = {"title": capfirst(self.model._meta.verbose_name_plural)}
        return super().changelist_view(request, {**titulo, **(extra_context or {})})


class SoloConsultaAdmin(PanelAdmin):
    """Tablas que se ven pero no se tocan desde el panel (las escribe el sistema)."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
