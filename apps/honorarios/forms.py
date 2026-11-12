from decimal import Decimal

from django import forms

from apps.clientes.models import Categoria, Complejidad, Estudio

from .models import TipoPresupuesto


class PresupuestoForm(forms.Form):
    prospecto = forms.CharField(label="Prospecto / empresa", max_length=200)
    estudio = forms.ModelChoiceField(
        Estudio.objects.filter(activo=True), required=False, empty_label="Cliente directo (módulo general)",
        help_text="Si viene por un estudio se usa el módulo de ese estudio y su descuento de arranque.",
    )
    periodo = forms.CharField(label="Período", widget=forms.DateInput(attrs={"type": "month"}))
    tipo = forms.ChoiceField(choices=TipoPresupuesto.choices, initial=TipoPresupuesto.ABONO)
    cantidad = forms.IntegerField(label="Empleados", min_value=1)
    complejidad = forms.ChoiceField(choices=Complejidad.choices, initial=Complejidad.BAJA)
    categoria = forms.ChoiceField(choices=Categoria.choices, initial=Categoria.NORMAL)
    descuento = forms.DecimalField(label="Descuento %", min_value=0, max_value=100, initial=0, required=False,
                                   help_text="Vacío = el descuento de arranque del estudio.")
    ajuste = forms.DecimalField(label="Ajuste particular %", initial=0, required=False,
                                help_text="Recargo (+) o descuento (−) sobre la tabla.")
    cantidad_blanqueo = forms.IntegerField(label="Empleados a blanquear", min_value=1, required=False)
    periodos_blanqueo = forms.IntegerField(label="Cantidad de períodos", min_value=1, required=False)
    descuento_blanqueo = forms.DecimalField(label="Descuento blanqueo %", min_value=0, max_value=100, initial=0, required=False)
    guardar = forms.BooleanField(label="Guardar el presupuesto", required=False)

    def clean(self):
        datos = super().clean()
        if datos.get("tipo") == TipoPresupuesto.BLANQUEO and not datos.get("periodos_blanqueo"):
            self.add_error("periodos_blanqueo", "Indicá la cantidad de períodos a blanquear.")
        return datos

    @staticmethod
    def fraccion(valor) -> Decimal:
        return (Decimal(valor) / 100) if valor not in (None, "") else Decimal("0")
