"""Parámetros versionados por período o por fecha de vigencia.

Nada se pisa: si cambia la tabla de módulos se carga una versión nueva con su
`vigente_desde`, y los períodos anteriores se siguen calculando con la versión vieja.
"""
from decimal import Decimal

from django.db import models

from apps.clientes.models import Complejidad, Estudio
from apps.core.formato import pct, pesos
from apps.core.models import Auditado


class TablaModulos(Auditado):
    nombre = models.CharField(max_length=100)
    vigente_desde = models.DateField("vigente desde", unique=True, help_text="Primer período en que rige (día 1).")
    factor_directores = models.DecimalField(
        "módulos por director", max_digits=6, decimal_places=2, default=Decimal("11"),
        help_text="Módulos por director.",
    )
    factor_casas_particulares = models.DecimalField(
        "módulos por empleada de casas particulares", max_digits=6, decimal_places=2, default=Decimal("8"),
        help_text="Módulos por empleada de casas particulares.",
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "tabla de módulos"
        verbose_name_plural = "tablas de módulos"
        ordering = ["-vigente_desde"]

    def __str__(self):
        return f"{self.nombre} (desde {self.vigente_desde:%m/%Y})"

    @classmethod
    def vigente(cls, periodo):
        return cls.objects.filter(vigente_desde__lte=periodo).order_by("-vigente_desde").first()


class CriterioNomina(Auditado):
    """Criterio de actualización por variación de nómina (mail de HABERES, nov-2026).

    Si la dotación supera la nómina inicial en MÁS del umbral, los empleados de la nómina inicial
    mantienen el valor por empleado actualizado y TODOS los que exceden la nómina inicial llevan el
    descuento sobre ese valor.
    """

    vigente_desde = models.DateField("vigente desde", unique=True, help_text="Primer período en que rige (día 1).")
    umbral_pct = models.DecimalField(
        "umbral", max_digits=6, decimal_places=4, default=Decimal("0.15"),
        help_text="Aumento sobre la nómina inicial a partir del cual se aplica (0.15 = más de 15 %).",
    )
    descuento_adicionales_pct = models.DecimalField(
        "descuento a empleados adicionales", max_digits=6, decimal_places=4, default=Decimal("0.15"),
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "criterio de variación de nómina"
        verbose_name_plural = "criterios de variación de nómina"
        ordering = ["-vigente_desde"]

    def __str__(self):
        return f"Desde {self.vigente_desde:%m/%Y}: más de {pct(self.umbral_pct, 0)} → −{pct(self.descuento_adicionales_pct, 0)}"

    @classmethod
    def vigente(cls, periodo):
        return cls.objects.filter(vigente_desde__lte=periodo).order_by("-vigente_desde").first()


class FilaTablaModulos(models.Model):
    """Módulos por empleado a partir de `desde_cantidad` empleados (busca el tramo mayor <= Q)."""

    tabla = models.ForeignKey(TablaModulos, on_delete=models.CASCADE, related_name="filas")
    desde_cantidad = models.PositiveIntegerField("desde (empleados)")
    alta = models.DecimalField(max_digits=6, decimal_places=2)
    media = models.DecimalField(max_digits=6, decimal_places=2)
    baja = models.DecimalField(max_digits=6, decimal_places=2)

    class Meta:
        ordering = ["tabla", "desde_cantidad"]
        constraints = [
            models.UniqueConstraint(fields=["tabla", "desde_cantidad"], name="fila_unica_por_tramo"),
        ]

    def __str__(self):
        return f"desde {self.desde_cantidad}"

    def modulos(self, complejidad: str) -> Decimal:
        return {
            Complejidad.ALTA: self.alta,
            Complejidad.MEDIA: self.media,
            Complejidad.BAJA: self.baja,
        }[complejidad]


class Origen(models.TextChoices):
    IPC = "IPC", "IPC (API INDEC)"
    MANUAL = "MANUAL", "Carga manual"
    EXCEL = "EXCEL", "Migrado del Excel"
    CALCULADO = "CALCULADO", "Calculado por el sistema"


class IndiceIPC(models.Model):
    """IPC Nivel General Nacional (INDEC), tal como lo publica la API."""

    periodo = models.DateField("período", unique=True)
    indice = models.DecimalField("índice", max_digits=16, decimal_places=4)
    variacion = models.DecimalField(
        "variación mensual", max_digits=10, decimal_places=6, null=True, blank=True,
        help_text="Fracción: 0.0338 = 3,38 %.",
    )
    fuente = models.CharField(max_length=20, choices=Origen.choices, default=Origen.IPC)
    actualizado = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "índice IPC"
        verbose_name_plural = "índices IPC"
        ordering = ["-periodo"]

    def __str__(self):
        return f"IPC {self.periodo:%m/%Y}"


class AumentoPeriodo(Auditado):
    """% de actualización general del período M (por regla: IPC de M-1, editable)."""

    periodo = models.DateField("período", unique=True)
    porcentaje = models.DecimalField(max_digits=9, decimal_places=6, help_text="Fracción: 0.019 = 1,9 %.")
    origen = models.CharField(max_length=10, choices=Origen.choices, default=Origen.MANUAL)
    ipc_referencia = models.DecimalField(
        "IPC de referencia", max_digits=10, decimal_places=6, null=True, blank=True,
        help_text="Variación del IPC de M-1 que se usó como referencia.",
    )
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "% de aumento del período"
        verbose_name_plural = "% de aumento por período"
        ordering = ["-periodo"]

    def __str__(self):
        return f"{self.periodo:%m/%Y}: {pct(self.porcentaje, 1)}"


class AumentoEstudio(Auditado):
    """Excepción: % distinto al general para un estudio en un período."""

    estudio = models.ForeignKey(Estudio, on_delete=models.CASCADE, related_name="aumentos")
    periodo = models.DateField("período")
    porcentaje = models.DecimalField(max_digits=9, decimal_places=6)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "% de aumento particular del estudio"
        verbose_name_plural = "% de aumento particulares de estudios"
        ordering = ["estudio", "-periodo"]
        constraints = [
            models.UniqueConstraint(fields=["estudio", "periodo"], name="aumento_estudio_unico"),
        ]

    def __str__(self):
        return f"{self.estudio} {self.periodo:%m/%Y}: {pct(self.porcentaje, 1)}"


class TipoModulo(models.TextChoices):
    GENERAL = "GENERAL", "Valor módulo haberes"
    DIRECTORES = "DIRECTORES", "Valor módulo directores"


class ValorModulo(Auditado):
    """Valor módulo general (hoja DATOS): REDONDEAR.MAS(anterior × (1 + %), 0)."""

    periodo = models.DateField("período")
    tipo = models.CharField(max_length=10, choices=TipoModulo.choices, default=TipoModulo.GENERAL)
    valor = models.DecimalField(max_digits=16, decimal_places=6)
    origen = models.CharField(max_length=10, choices=Origen.choices, default=Origen.CALCULADO)

    class Meta:
        verbose_name = "valor módulo"
        verbose_name_plural = "valores módulo"
        ordering = ["-periodo", "tipo"]
        constraints = [
            models.UniqueConstraint(fields=["periodo", "tipo"], name="valor_modulo_unico"),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.periodo:%m/%Y}: {pesos(self.valor, 2)}"


class ValorModuloEstudio(Auditado):
    """Módulo propio de cada estudio (fila 'CLIENTES' de cada hoja): anterior × (1 + % aplicable)."""

    estudio = models.ForeignKey(Estudio, on_delete=models.CASCADE, related_name="modulos")
    periodo = models.DateField("período")
    valor = models.DecimalField(max_digits=16, decimal_places=6)
    origen = models.CharField(max_length=10, choices=Origen.choices, default=Origen.CALCULADO)

    class Meta:
        verbose_name = "valor módulo del estudio"
        verbose_name_plural = "valores módulo de estudios"
        ordering = ["estudio", "-periodo"]
        constraints = [
            models.UniqueConstraint(fields=["estudio", "periodo"], name="modulo_estudio_unico"),
        ]

    def __str__(self):
        return f"{self.estudio} {self.periodo:%m/%Y}: {pesos(self.valor, 2)}"
