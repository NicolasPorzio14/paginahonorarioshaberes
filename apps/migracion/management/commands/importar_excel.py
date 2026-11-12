from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.clientes.models import Estudio
from apps.migracion.importador import ImportadorExcel, borrar_todo


class Command(BaseCommand):
    help = "Migra el Excel HONORARIOS 2026 (y opcionalmente PARA LAUTARO) a la base de datos."

    def add_arguments(self, parser):
        parser.add_argument("--honorarios", default="HONORARIOS 2026.xlsx", help="Ruta al Excel de honorarios.")
        parser.add_argument("--lautaro", default="PARA LAUTARO.xlsx", help="Ruta al Excel PARA LAUTARO (opcional).")
        parser.add_argument(
            "--reemplazar", action="store_true",
            help="Borra TODOS los datos de negocio antes de importar (solo para desarrollo).",
        )

    def handle(self, *args, **opts):
        ruta = Path(opts["honorarios"])
        if not ruta.exists():
            raise CommandError(f"No existe {ruta}")
        lautaro = Path(opts["lautaro"]) if opts["lautaro"] else None
        if lautaro and not lautaro.exists():
            self.stdout.write(self.style.WARNING(f"No existe {lautaro}: se omite."))
            lautaro = None

        if Estudio.objects.exists():
            if not opts["reemplazar"]:
                raise CommandError("La base ya tiene datos. Usá --reemplazar para borrarlos y volver a importar.")
            borrar_todo()
            self.stdout.write("Datos anteriores borrados.")

        importador = ImportadorExcel(str(ruta), str(lautaro) if lautaro else None, log=self.stdout.write)
        reporte = importador.importar()
        texto = reporte.texto()
        destino = Path(settings.BASE_DIR) / "reportes"
        destino.mkdir(exist_ok=True)
        archivo = destino / "importacion_excel.txt"
        archivo.write_text(texto, encoding="utf-8")
        self.stdout.write(texto)
        self.stdout.write(self.style.SUCCESS(f"\nImportación terminada. Reporte: {archivo}"))
