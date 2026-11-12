from django.core.management.base import BaseCommand, CommandError

from apps.core import periodos
from apps.parametros.ipc import ErrorIPC, actualizar_ipc


class Command(BaseCommand):
    help = "Trae el IPC de la API de datos.gob.ar y propone el % de aumento de cada período (IPC de M-1)."

    def add_arguments(self, parser):
        parser.add_argument("--desde", help="Período inicial YYYY-MM (por defecto, 13 meses antes del último guardado).")

    def handle(self, *args, **opts):
        desde = periodos.normalizar(opts["desde"]) if opts["desde"] else None
        try:
            r = actualizar_ipc(desde)
        except ErrorIPC as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"Índices: {r.indices_nuevos} nuevos, {r.indices_actualizados} actualizados. "
            f"Último IPC publicado: {periodos.corto(r.ultimo_periodo_ipc) if r.ultimo_periodo_ipc else '-'}"
        )
        for t in r.aumentos_creados:
            self.stdout.write(self.style.SUCCESS(f"  % propuesto {t}"))
        for t in r.aumentos_actualizados:
            self.stdout.write(f"  % actualizado {t}")
        for t in r.diferencias:
            self.stdout.write(self.style.WARNING(f"  Diferencia (no se tocó): {t}"))
