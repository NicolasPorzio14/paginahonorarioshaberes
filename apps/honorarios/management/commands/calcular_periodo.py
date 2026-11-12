from django.core.management.base import BaseCommand, CommandError

from apps.core import periodos
from apps.honorarios.motor.servicio import ErrorCalculo, calcular_periodo


class Command(BaseCommand):
    help = "Calcula los honorarios de un período (YYYY-MM)."

    def add_arguments(self, parser):
        parser.add_argument("periodo")
        parser.add_argument("--sobrescribir-excel", action="store_true",
                            help="Recalcula también las empresas que tienen el valor migrado del Excel.")
        parser.add_argument("--resetear-elecciones", action="store_true",
                            help="Descarta las opciones elegidas a mano y vuelve a la sugerida.")

    def handle(self, *args, **opts):
        periodo = periodos.normalizar(opts["periodo"])
        try:
            r = calcular_periodo(
                periodo, sobrescribir_excel=opts["sobrescribir_excel"],
                respetar_elecciones=not opts["resetear_elecciones"],
            )
        except ErrorCalculo as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(
            f"{periodos.etiqueta(periodo)}: {r.calculadas} empresas calculadas, {r.con_alertas} con alertas."
        ))
        for t in r.omitidas:
            self.stdout.write(f"  omitida: {t}")
        for t in r.errores:
            self.stdout.write(self.style.ERROR(f"  error: {t}"))
