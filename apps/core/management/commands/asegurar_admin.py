"""Crea el usuario administrador a partir de variables de entorno, si todavía no existe.

Variables: DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_PASSWORD y (opcional) DJANGO_SUPERUSER_EMAIL.
Se corre en cada deploy: si el usuario ya existe no lo toca (no pisa una contraseña cambiada después).
"""
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Crea el superusuario definido por variables de entorno si no existe."

    def handle(self, *args, **opts):
        usuario = os.environ.get("DJANGO_SUPERUSER_USERNAME")
        clave = os.environ.get("DJANGO_SUPERUSER_PASSWORD")
        if not usuario or not clave:
            self.stdout.write("DJANGO_SUPERUSER_USERNAME/PASSWORD sin definir: no se crea el administrador.")
            return
        User = get_user_model()
        if User.objects.filter(username=usuario).exists():
            self.stdout.write(f"El usuario {usuario} ya existe.")
            return
        User.objects.create_superuser(usuario, os.environ.get("DJANGO_SUPERUSER_EMAIL", ""), clave)
        self.stdout.write(self.style.SUCCESS(f"Administrador {usuario} creado."))
