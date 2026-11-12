"""Clientes: quién factura, a quién se le cobra y cómo se calcula cada empresa.

Jerarquía:
    Estudio (cuenta comercial: estudio contable o "HABERES" para clientes directos)
      └── Empresa (cliente que se liquida; acá vive la complejidad y el método de cálculo)
    GrupoEnvio (a quién y cómo se manda el mail/factura; puede agrupar empresas de un estudio
                o ser una sola empresa)
    Emisor (quién factura: HABERES S.A., SOLE, CLARI, ...)
"""
import re
from decimal import Decimal

from django.db import models

from apps.core import redondeo
from apps.core.models import Auditado


class Complejidad(models.TextChoices):
    ALTA = "ALTA", "Alta"
    MEDIA = "MEDIA", "Media"
    BAJA = "BAJA", "Baja"


class Categoria(models.TextChoices):
    NORMAL = "NORMAL", "Empleados"
    DIRECTORES = "DIRECTORES", "Directores"
    CASAS_PARTICULARES = "CASAS_PART", "Casas particulares"


class MetodoCalculo(models.TextChoices):
    ARRASTRE = "ARRASTRE", "Valor unitario indexado (arrastre)"
    TABLA = "TABLA", "Tabla de módulos todos los meses"


class Frecuencia(models.TextChoices):
    MENSUAL = "MENSUAL", "Mensual"
    TRIMESTRAL = "TRIMESTRAL", "Trimestral (suma de los % del trimestre)"


class ModoDescuento(models.TextChoices):
    NINGUNO = "NINGUNO", "Sin descuento"
    ARRANQUE = "ARRANQUE", "Incluido en el valor de arranque de cada empresa"
    TOTAL = "TOTAL", "Sobre el total del estudio"


class CondicionIVA(models.TextChoices):
    RI = "RI", "Responsable inscripto"
    MONOTRIBUTO = "MONO", "Monotributo"
    EXENTO = "EXENTO", "Exento"
    CF = "CF", "Consumidor final"


class TipoComprobante(models.TextChoices):
    A = "A", "Factura A"
    B = "B", "Factura B"
    C = "C", "Factura C"


class Emisor(Auditado):
    """Quien emite la factura. Nunca se guardan claves fiscales: la facturación
    electrónica (fase posterior) usará el certificado del web service de ARCA."""

    nombre = models.CharField(max_length=120, unique=True)
    cuit = models.CharField("CUIT", max_length=11, blank=True)
    condicion_iva = models.CharField("condición de IVA", max_length=10, choices=CondicionIVA.choices, blank=True)
    tipo_comprobante = models.CharField("tipo de comprobante", max_length=1, choices=TipoComprobante.choices, blank=True)
    punto_venta = models.PositiveIntegerField("punto de venta", null=True, blank=True)
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "emisor"
        verbose_name_plural = "emisores"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Estudio(Auditado):
    nombre = models.CharField(max_length=120, unique=True)
    codigo = models.CharField(
        "código", max_length=10, blank=True,
        help_text="Código corto usado en la planilla de facturación (A, P, G, M...).",
    )
    es_directo = models.BooleanField(
        "clientes directos", default=False,
        help_text="Marca la cuenta HABERES: empresas que no vienen por un estudio.",
    )
    cuit = models.CharField("CUIT", max_length=11, blank=True)
    emails = models.TextField("e-mails", blank=True, help_text="Separados por coma.")
    domicilio = models.CharField(max_length=200, blank=True)
    localidad = models.CharField(max_length=100, blank=True)

    frecuencia_ajuste = models.CharField(
        "frecuencia de ajuste", max_length=12, choices=Frecuencia.choices, default=Frecuencia.MENSUAL,
    )
    meses_ajuste = models.CharField(
        "meses de ajuste", max_length=40, default="1,4,7,10", blank=True,
        help_text="Solo para ajuste trimestral: meses en que se aplica el aumento (1=enero).",
    )
    dotacion_mismo_mes = models.BooleanField(
        "usa el F931 del mismo mes", default=False,
        help_text="Si está marcado, el honorario del mes M usa el F931 de M (como el estudio Gutiérrez); "
                  "si no, el de M-1.",
    )
    aplica_criterio_nomina = models.BooleanField(
        "aplica el criterio de variación de nómina", default=True,
        help_text="Si la dotación supera la nómina inicial en más del umbral (15 %), los empleados "
                  "adicionales llevan el descuento del criterio.",
    )
    dotacion_solo_en_ajuste = models.BooleanField(
        "la dotación solo impacta en el mes de ajuste", default=False,
        help_text="Solo para ajuste trimestral: en los meses sin ajuste se repite el importe anterior "
                  "aunque cambie la cantidad de empleados (como hace hoy PYL).",
    )
    descuento_pct = models.DecimalField(
        "descuento", max_digits=6, decimal_places=4, default=Decimal("0"),
        help_text="Fracción: 0.20 = 20 %.",
    )
    descuento_modo = models.CharField(
        "cómo se aplica el descuento", max_length=10, choices=ModoDescuento.choices, default=ModoDescuento.NINGUNO,
    )
    usa_modulo_general = models.BooleanField(
        "usa el módulo general", default=False,
        help_text="Si está marcado, la tabla usa el valor módulo general (hoja DATOS) "
                  "en lugar del módulo propio del estudio.",
    )
    redondeo_digitos = models.SmallIntegerField("redondear a", default=0, choices=redondeo.DIGITOS)
    redondeo_modo = models.CharField("tipo de redondeo", max_length=6, choices=redondeo.MODOS, default=redondeo.ARRIBA)

    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        ordering = ["-es_directo", "nombre"]

    def __str__(self):
        return self.nombre

    def lista_meses_ajuste(self) -> list[int]:
        return [int(m) for m in self.meses_ajuste.replace(" ", "").split(",") if m]


class ModoEnvio(models.TextChoices):
    CONSOLIDADO = "CONSOLIDADO", "Un mail y una factura por todo el grupo"
    SEPARADO = "SEPARADO", "Un mail por empresa"
    SOLO_DETALLE = "SOLO_DETALLE", "Solo detalle de honorarios, sin factura"


class GrupoEnvio(Auditado):
    nombre = models.CharField(max_length=150)
    estudio = models.ForeignKey(Estudio, null=True, blank=True, on_delete=models.SET_NULL, related_name="grupos_envio")
    emisor = models.ForeignKey(Emisor, null=True, blank=True, on_delete=models.SET_NULL, related_name="grupos_envio")
    destinatarios = models.TextField(blank=True, help_text="E-mails separados por coma.")
    modo_envio = models.CharField("modo de envío", max_length=15, choices=ModoEnvio.choices, default=ModoEnvio.CONSOLIDADO)
    facturar = models.BooleanField(default=True)
    adjuntar_detalle = models.BooleanField("adjuntar el detalle", default=True)
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        verbose_name = "grupo de envío"
        verbose_name_plural = "grupos de envío"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Empresa(Auditado):
    estudio = models.ForeignKey(Estudio, on_delete=models.PROTECT, related_name="empresas")
    grupo_envio = models.ForeignKey(
        GrupoEnvio, null=True, blank=True, on_delete=models.SET_NULL, related_name="empresas",
    )
    nro_cliente = models.PositiveIntegerField("N° cliente", null=True, blank=True)
    razon_social = models.CharField("razón social", max_length=200)
    cuit = models.CharField("CUIT", max_length=11, blank=True)
    condicion_iva = models.CharField("condición de IVA", max_length=10, choices=CondicionIVA.choices, blank=True)
    domicilio = models.CharField(max_length=200, blank=True)
    localidad = models.CharField(max_length=100, blank=True)
    email_facturacion = models.TextField("e-mails de facturación", blank=True)

    complejidad = models.CharField(max_length=5, choices=Complejidad.choices, default=Complejidad.BAJA)
    categoria = models.CharField("categoría", max_length=10, choices=Categoria.choices, default=Categoria.NORMAL)
    metodo = models.CharField(
        "método en el Excel", max_length=10, choices=MetodoCalculo.choices, default=MetodoCalculo.ARRASTRE,
        help_text="Solo referencia histórica: el sistema siempre indexa; la tabla se usa únicamente en el alta.",
    )
    nomina_inicial = models.PositiveIntegerField(
        "nómina inicial", null=True, blank=True,
        help_text="Cantidad de empleados del mes de alta: referencia del criterio de variación de nómina.",
    )
    ajuste_pct = models.DecimalField(
        "ajuste particular", max_digits=7, decimal_places=4, default=Decimal("0"),
        help_text="Recargo (+) o descuento (−) sobre el valor de tabla del alta. 0.15 = 15 % más; −0.05 = 5 % menos.",
    )
    excluida_descuento_estudio = models.BooleanField(
        "fuera del descuento del estudio", default=False, help_text="No participa del descuento sobre el total del estudio.",
    )
    redondeo_digitos = models.SmallIntegerField(
        "redondear a", null=True, blank=True, choices=redondeo.DIGITOS, help_text="Vacío = el del estudio.",
    )
    redondeo_modo = models.CharField(
        "tipo de redondeo", max_length=6, null=True, blank=True, choices=redondeo.MODOS, help_text="Vacío = el del estudio.",
    )

    fecha_alta = models.DateField("fecha de alta", null=True, blank=True)
    fecha_baja = models.DateField("fecha de baja", null=True, blank=True)
    activo = models.BooleanField(default=True)
    observaciones = models.TextField(blank=True)

    class Meta:
        ordering = ["estudio__nombre", "razon_social"]
        constraints = [
            models.UniqueConstraint(fields=["estudio", "razon_social"], name="empresa_unica_por_estudio"),
        ]

    def __str__(self):
        return self.razon_social

    def save(self, *args, **kwargs):
        self.cuit = re.sub(r"\D", "", self.cuit or "")  # solo dígitos: así se cruza con el F931
        super().save(*args, **kwargs)

    @property
    def regla_redondeo(self) -> tuple[int, str]:
        digitos = self.redondeo_digitos if self.redondeo_digitos is not None else self.estudio.redondeo_digitos
        modo = self.redondeo_modo or self.estudio.redondeo_modo
        return digitos, modo
