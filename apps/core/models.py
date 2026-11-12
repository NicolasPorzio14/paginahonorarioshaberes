from django.conf import settings
from django.db import models


class Auditado(models.Model):
    """Campos de auditoría comunes."""

    creado = models.DateTimeField(auto_now_add=True)
    modificado = models.DateTimeField(auto_now=True)
    modificado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+", editable=False, verbose_name="modificado por",
    )

    class Meta:
        abstract = True
