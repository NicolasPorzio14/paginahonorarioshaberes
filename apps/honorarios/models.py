"""Proceso mensual de honorarios.

Convención de períodos: el honorario del período M se calcula con la dotación
del F931 del período M-1 (es el que está presentado cuando se avisan los honorarios).
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.clientes.models import Categoria, Complejidad, Empresa, Estudio
from apps.core import periodos
from apps.core.models import Auditado


class EstadoPeriodo(models.TextChoices):
    """El período solo se cierra al final (opcional). Cada cliente avanza por su cuenta (EstadoHonorario)."""

    ABIERTO = "ABIERTO", "Abierto"
    CERRADO = "CERRADO", "Cerrado"


class Periodo(Auditado):
    periodo = models.DateField("período", unique=True)
    estado = models.CharField(max_length=10, choices=EstadoPeriodo.choices, default=EstadoPeriodo.ABIERTO)
    fecha_calculo = models.DateTimeField("fecha de cálculo", null=True, blank=True)
    fecha_aprobacion = models.DateTimeField("fecha de aprobación", null=True, blank=True)
    aprobado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="aprobado por",
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "período"
        ordering = ["-periodo"]

    def __str__(self):
        return periodos.etiqueta(self.periodo)

    @property
    def editable(self) -> bool:
        return self.estado != EstadoPeriodo.CERRADO

    @property
    def periodo_dotacion(self):
        return periodos.anterior(self.periodo)


class FuenteDotacion(models.TextChoices):
    F931 = "F931", "F931"
    MANUAL = "MANUAL", "Carga manual"
    EXCEL = "EXCEL", "Migrado del Excel"


class DotacionMensual(Auditado):
    """Cantidad de empleados de una empresa según el F931 del período."""

    empresa = models.ForeignKey(Empresa, on_delete=models.CASCADE, related_name="dotaciones")
    periodo = models.DateField("período", help_text="Período del F931.")
    cantidad = models.PositiveIntegerField()
    fuente = models.CharField(max_length=10, choices=FuenteDotacion.choices, default=FuenteDotacion.MANUAL)
    archivo = models.CharField(max_length=255, blank=True)
    rectificativa = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="0 = original; 1 a 9 = número de rectificativa del F931.",
    )
    lote = models.ForeignKey("LoteF931", null=True, blank=True, on_delete=models.SET_NULL, related_name="dotaciones")

    class Meta:
        verbose_name = "dotación mensual"
        verbose_name_plural = "dotaciones mensuales"
        ordering = ["empresa", "-periodo"]
        constraints = [
            models.UniqueConstraint(fields=["empresa", "periodo"], name="dotacion_unica"),
        ]

    def __str__(self):
        return f"{self.empresa} {self.periodo:%m/%Y}: {self.cantidad}"


class MetodoAplicado(models.TextChoices):
    ARRASTRE = "ARRASTRE", "Indexado (arrastre)"
    TABLA = "TABLA", "Tabla de módulos"
    FIJO_CATEGORIA = "CATEGORIA", "Directores / casas particulares"
    SIN_EMPLEADOS = "SIN_EMPL", "Sin empleados"
    EXCEL = "EXCEL", "Migrado del Excel"


class OpcionHonorario(models.TextChoices):
    INDEXADO = "INDEXADO", "Indexado"
    TABLA = "TABLA", "Tabla"
    MANUAL = "MANUAL", "Manual"


class EstadoHonorario(models.TextChoices):
    """Cada cliente avanza por su cuenta: se liquida y se envía cuando está listo."""

    CALCULADO = "CALCULADO", "Calculado"
    APROBADO = "APROBADO", "Aprobado"
    ENVIADO = "ENVIADO", "Enviado"


class HonorarioMensual(Auditado):
    empresa = models.ForeignKey(Empresa, on_delete=models.PROTECT, related_name="honorarios")
    periodo = models.DateField("período")
    cantidad = models.PositiveIntegerField("empleados (Q)")
    periodo_dotacion = models.DateField("F931 usado", null=True, blank=True)

    metodo_aplicado = models.CharField("método aplicado", max_length=10, choices=MetodoAplicado.choices)
    porcentaje_aplicado = models.DecimalField("% aplicado", max_digits=9, decimal_places=6, default=Decimal("0"))
    valor_modulo = models.DecimalField("valor módulo", max_digits=16, decimal_places=6, null=True, blank=True)

    valor_unitario_base = models.DecimalField(
        "valor por empleado", max_digits=16, decimal_places=4, null=True, blank=True,
        help_text="Valor por empleado actualizado por IPC (antes del descuento a empleados adicionales).",
    )
    honorario_indexado = models.DecimalField("honorario calculado", max_digits=14, decimal_places=2, null=True, blank=True)
    honorario_tabla = models.DecimalField("honorario por tabla (alta)", max_digits=14, decimal_places=2, null=True, blank=True)
    opcion_elegida = models.CharField("opción elegida", max_length=10, choices=OpcionHonorario.choices, default=OpcionHonorario.INDEXADO)
    honorario_manual = models.DecimalField("importe manual", max_digits=14, decimal_places=2, null=True, blank=True)
    motivo_ajuste = models.CharField("motivo del ajuste", max_length=255, blank=True)
    eleccion_usuario = models.BooleanField(
        default=False, help_text="La opción la eligió una persona; un recálculo la respeta.",
    )

    honorario_final = models.DecimalField("honorario", max_digits=14, decimal_places=2)
    excluida_descuento = models.BooleanField(
        "fuera del descuento del estudio", default=False, editable=False,
        help_text="Copia del dato de la empresa al calcular: si después cambia, este mes no se altera.",
    )
    origen = models.CharField(max_length=10, choices=[("CALCULO", "Cálculo"), ("EXCEL", "Excel")], default="CALCULO")
    alertas = models.JSONField(default=list, blank=True)
    detalle = models.JSONField(default=dict, blank=True)

    estado = models.CharField(max_length=10, choices=EstadoHonorario.choices, default=EstadoHonorario.CALCULADO)
    fecha_aprobacion = models.DateTimeField("fecha de aprobación", null=True, blank=True)
    aprobado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        verbose_name="aprobado por",
    )
    fecha_envio = models.DateTimeField("fecha de envío", null=True, blank=True)

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.excluida_descuento = self.empresa.excluida_descuento_estudio
        super().save(*args, **kwargs)

    @property
    def modificable(self) -> bool:
        """Solo un honorario calculado se recalcula o se cambia; aprobado o enviado queda fijo."""
        return self.estado == EstadoHonorario.CALCULADO

    class Meta:
        verbose_name = "honorario mensual"
        verbose_name_plural = "honorarios mensuales"
        ordering = ["empresa__estudio__nombre", "empresa__razon_social", "-periodo"]
        constraints = [
            models.UniqueConstraint(fields=["empresa", "periodo"], name="honorario_unico"),
        ]
        indexes = [models.Index(fields=["periodo"])]

    def __str__(self):
        return f"{self.empresa} {self.periodo:%m/%Y}: {self.honorario_final}"

    @property
    def valor_unitario(self):
        if not self.cantidad:
            return None
        return self.honorario_final / self.cantidad


class LoteF931(Auditado):
    """Una subida de F931 (un PDF suelto o un .zip). Cada lote suma: nunca borra lo de lotes anteriores."""

    nombre = models.CharField(max_length=255)
    archivos = models.PositiveIntegerField(default=0)
    resumen = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "carga de F931"
        verbose_name_plural = "cargas de F931"
        ordering = ["-creado"]

    def __str__(self):
        return f"{self.nombre} ({self.creado:%d/%m/%Y %H:%M})"


class MotivoPendiente(models.TextChoices):
    CUIT_DESCONOCIDO = "CUIT_DESC", "El CUIT no corresponde a ninguna empresa"
    VARIAS_EMPRESAS = "VARIAS", "El CUIT está en más de una empresa"
    CONFLICTO = "CONFLICTO", "Ya hay otra cantidad cargada para ese mes"


class F931Pendiente(Auditado):
    """F931 leído que necesita una decisión de una persona antes de cargarse."""

    lote = models.ForeignKey(LoteF931, on_delete=models.CASCADE, related_name="pendientes")
    archivo = models.CharField(max_length=255)
    cuit = models.CharField("CUIT", max_length=11)
    razon_social = models.CharField("razón social", max_length=200, blank=True)
    periodo = models.DateField("período del F931")
    cantidad = models.PositiveIntegerField("empleados")
    rectificativa = models.PositiveSmallIntegerField(null=True, blank=True)
    motivo = models.CharField(max_length=10, choices=MotivoPendiente.choices)
    empresa = models.ForeignKey(Empresa, null=True, blank=True, on_delete=models.CASCADE, related_name="f931_pendientes")
    cantidad_actual = models.PositiveIntegerField("cantidad ya cargada", null=True, blank=True)
    resuelto = models.BooleanField(default=False)
    resolucion = models.CharField("resolución", max_length=255, blank=True)

    class Meta:
        verbose_name = "F931 pendiente"
        verbose_name_plural = "F931 pendientes"
        ordering = ["resuelto", "-creado"]

    def __str__(self):
        return f"{self.archivo}: {self.get_motivo_display()}"


class ServicioExtra(Auditado):
    """Servicios fuera del abono (asesoramiento, auditoría, blanqueo, anuales...)."""

    empresa = models.ForeignKey(Empresa, null=True, blank=True, on_delete=models.SET_NULL, related_name="extras")
    cliente_nombre = models.CharField(max_length=200, help_text="Como figura en la planilla, si no hay empresa vinculada.")
    concepto = models.CharField(max_length=200)
    periodo = models.DateField("período")
    monto = models.DecimalField(max_digits=14, decimal_places=2)
    recurrente = models.BooleanField(default=False)
    se_indexa = models.BooleanField("se actualiza por IPC", default=False)
    origen = models.CharField(max_length=10, choices=[("MANUAL", "Manual"), ("EXCEL", "Excel")], default="MANUAL")
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "servicio extra"
        verbose_name_plural = "servicios extra"
        ordering = ["-periodo", "cliente_nombre"]

    def __str__(self):
        return f"{self.cliente_nombre} - {self.concepto} {self.periodo:%m/%Y}"


class TipoPresupuesto(models.TextChoices):
    ABONO = "ABONO", "Abono mensual"
    BLANQUEO = "BLANQUEO", "Blanqueo laboral"


class Presupuesto(Auditado):
    fecha = models.DateField(auto_now_add=True)
    prospecto = models.CharField(max_length=200)
    estudio = models.ForeignKey(Estudio, null=True, blank=True, on_delete=models.SET_NULL, related_name="presupuestos")
    tipo = models.CharField(max_length=10, choices=TipoPresupuesto.choices, default=TipoPresupuesto.ABONO)
    periodo = models.DateField("período", help_text="Período cuyo valor módulo se usa.")
    cantidad = models.PositiveIntegerField("empleados")
    complejidad = models.CharField(max_length=5, choices=Complejidad.choices, default=Complejidad.BAJA)
    categoria = models.CharField("categoría", max_length=10, choices=Categoria.choices, default=Categoria.NORMAL)
    descuento_pct = models.DecimalField("descuento", max_digits=6, decimal_places=4, default=Decimal("0"))
    ajuste_pct = models.DecimalField("ajuste particular", max_digits=7, decimal_places=4, default=Decimal("0"))
    # Blanqueo
    cantidad_blanqueo = models.PositiveIntegerField("empleados a blanquear", null=True, blank=True)
    periodos_blanqueo = models.PositiveIntegerField("cantidad de períodos", null=True, blank=True)
    descuento_blanqueo_pct = models.DecimalField("descuento del blanqueo", max_digits=6, decimal_places=4, default=Decimal("0"))
    # Resultado
    valor_modulo = models.DecimalField("valor módulo", max_digits=16, decimal_places=6)
    honorario = models.DecimalField(max_digits=14, decimal_places=2)
    costo_por_empleado = models.DecimalField("costo por empleado", max_digits=14, decimal_places=2)
    honorario_blanqueo = models.DecimalField("honorario del blanqueo", max_digits=14, decimal_places=2, null=True, blank=True)
    detalle = models.JSONField(default=dict, blank=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        ordering = ["-fecha", "-id"]

    def __str__(self):
        return f"{self.prospecto} ({self.fecha:%d/%m/%Y})"
