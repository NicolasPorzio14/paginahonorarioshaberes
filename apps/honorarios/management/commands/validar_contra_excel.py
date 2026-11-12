from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.core import periodos
from apps.honorarios.models import HonorarioMensual
from apps.honorarios.validacion import exportar_csv, validar


class Command(BaseCommand):
    help = "Recalcula con el motor los meses migrados del Excel y compara contra los importes del Excel."

    def add_arguments(self, parser):
        parser.add_argument("--desde", help="YYYY-MM (por defecto, 12 meses antes del último migrado).")
        parser.add_argument("--hasta", help="YYYY-MM (por defecto, el último migrado).")

    def handle(self, *args, **opts):
        ultimo = HonorarioMensual.objects.filter(origen="EXCEL").order_by("-periodo").values_list("periodo", flat=True).first()
        if ultimo is None:
            self.stdout.write("No hay datos migrados del Excel.")
            return
        hasta = periodos.normalizar(opts["hasta"]) if opts["hasta"] else ultimo
        desde = periodos.normalizar(opts["desde"]) if opts["desde"] else periodos.sumar_meses(hasta, -11)

        r = validar(desde, hasta)
        self.stdout.write(f"Validación {periodos.corto(desde)} a {periodos.corto(hasta)}\n")
        self.stdout.write(
            f"{'Estudio':34} {'Casos':>6} {'Exactos':>8} {'±redondeo':>10} {'<0,1%':>6} {'Difieren':>9} {'A mano*':>8}"
        )
        for estudio, s in sorted(r.por_estudio.items()):
            self.stdout.write(
                f"{estudio[:34]:34} {s['total']:>6} {s['exacto']:>8} {s['redondeo']:>10} {s['menor']:>6} "
                f"{s['diferencia']:>9} {s['manual']:>8}"
            )
        self.stdout.write("* importes escritos a mano en la planilla (sin fórmula): no se comparan.")
        pct = (r.coinciden / r.total) if r.total else 0
        pct_menor = ((r.coinciden + r.menores) / r.total) if r.total else 0
        self.stdout.write(
            f"\nTotal: {r.total} casos. Coinciden {r.coinciden} ({pct:.1%}); con diferencias menores al 0,1 %: "
            f"{r.menores} (acumulado {pct_menor:.1%}); difieren {len(r.diferencias)}."
        )
        for e in r.errores:
            self.stdout.write(self.style.ERROR(e))
        ruta = exportar_csv(r, Path(settings.BASE_DIR) / "reportes" / "validacion_motor.csv")
        self.stdout.write(f"Detalle de diferencias: {ruta}")
