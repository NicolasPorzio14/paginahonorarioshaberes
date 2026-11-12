"""Fórmulas del cálculo de honorarios, sin acceso a base de datos.

Metodología acordada con HABERES (nov-2026):

* Tabla, SOLO para el valor de arranque de un cliente nuevo:
      módulos_por_empleado(Q, complejidad) × Q × valor_módulo
  Directores: Q × módulo × 11; casas particulares: Q × módulo × 8.
* Todos los meses (regla general):
      honorario_anterior / Q_anterior × (1 + %) × Q_actual
* Criterio de variación de nómina: si Q supera la nómina inicial en más del 15 %, los
  empleados que exceden la nómina inicial llevan −15 % sobre el valor por empleado.
* Ajuste trimestral: en los meses de ajuste el % es la SUMA de los % de los tres
  períodos anteriores; el resto de los meses el % es 0.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Iterable

from apps.core import periodos
from apps.core.redondeo import a_decimal

CENTAVO = Decimal("0.01")
CATEGORIA_NORMAL = "NORMAL"
CATEGORIA_DIRECTORES = "DIRECTORES"
CATEGORIA_CASAS = "CASAS_PART"


@dataclass(frozen=True)
class FilaTabla:
    desde: int
    alta: Decimal
    media: Decimal
    baja: Decimal

    def modulos(self, complejidad: str) -> Decimal:
        return {"ALTA": self.alta, "MEDIA": self.media, "BAJA": self.baja}[complejidad]


@dataclass(frozen=True)
class ReglasTabla:
    filas: tuple[FilaTabla, ...]
    factor_directores: Decimal = Decimal("11")
    factor_casas: Decimal = Decimal("8")

    @classmethod
    def desde_lista(cls, filas: Iterable[tuple], factor_directores=11, factor_casas=8) -> "ReglasTabla":
        return cls(
            filas=tuple(sorted(
                (FilaTabla(int(d), a_decimal(a), a_decimal(m), a_decimal(b)) for d, a, m, b in filas),
                key=lambda f: f.desde,
            )),
            factor_directores=a_decimal(factor_directores),
            factor_casas=a_decimal(factor_casas),
        )


def modulos_por_empleado(reglas: ReglasTabla, cantidad: int, complejidad: str) -> Decimal:
    """Como LOOKUP de Excel: el tramo con mayor 'desde' que sea <= cantidad."""
    if cantidad < 1:
        raise ValueError("La cantidad de empleados debe ser al menos 1.")
    elegida = None
    for fila in reglas.filas:
        if fila.desde <= cantidad:
            elegida = fila
        else:
            break
    if elegida is None:
        raise ValueError(f"La tabla no tiene tramo para {cantidad} empleados.")
    return elegida.modulos(complejidad)


@dataclass
class ResultadoTabla:
    importe: Decimal              # sin redondear
    modulos_unitarios: Decimal    # módulos por empleado (o factor de la categoría)
    formula: str


def honorario_por_tabla(
    reglas: ReglasTabla,
    cantidad: int,
    complejidad: str,
    valor_modulo,
    categoria: str = CATEGORIA_NORMAL,
    ajuste_pct=Decimal("0"),
    descuento_pct=Decimal("0"),
) -> ResultadoTabla:
    valor_modulo = a_decimal(valor_modulo)
    ajuste_pct = a_decimal(ajuste_pct)
    descuento_pct = a_decimal(descuento_pct)
    if cantidad <= 0:
        return ResultadoTabla(Decimal("0"), Decimal("0"), "Sin empleados")

    if categoria == CATEGORIA_DIRECTORES:
        unitarios = reglas.factor_directores
        etiqueta = "directores"
    elif categoria == CATEGORIA_CASAS:
        unitarios = reglas.factor_casas
        etiqueta = "casas particulares"
    else:
        unitarios = modulos_por_empleado(reglas, cantidad, complejidad)
        etiqueta = f"complejidad {complejidad.lower()}"

    importe = unitarios * cantidad * valor_modulo
    formula = f"{fmt_num(unitarios)} módulos ({etiqueta}) × {cantidad} empl. × ${fmt_num(valor_modulo, 2)}"
    if ajuste_pct:
        importe *= (1 + ajuste_pct)
        formula += f" × (1 {'+' if ajuste_pct > 0 else '−'} {_pct(abs(ajuste_pct))})"
    if descuento_pct:
        importe *= (1 - descuento_pct)
        formula += f" × (1 − {_pct(descuento_pct)} desc.)"
    return ResultadoTabla(importe, unitarios, formula)


@dataclass
class ResultadoIndexado:
    importe: Decimal  # sin redondear
    formula: str


def honorario_indexado(honorario_anterior, cantidad_anterior: int, cantidad: int, porcentaje) -> ResultadoIndexado:
    honorario_anterior = a_decimal(honorario_anterior)
    porcentaje = a_decimal(porcentaje)
    if cantidad_anterior <= 0:
        raise ValueError("No hay base de arrastre: la cantidad anterior es 0.")
    unitario = honorario_anterior / cantidad_anterior
    importe = unitario * (1 + porcentaje) * cantidad
    formula = (
        f"${fmt_num(honorario_anterior, 2)} / {cantidad_anterior} empl. × {_factor(porcentaje)} × {cantidad} empl."
    )
    return ResultadoIndexado(importe, formula)


@dataclass
class ResultadoNomina:
    importe: Decimal          # sin el redondeo del cliente
    aplica: bool              # True si la dotación supera la nómina inicial en más del umbral
    valor_unitario: Decimal   # valor por empleado actualizado (el de la nómina inicial)
    valor_adicional: Decimal | None
    formula: str


def honorario_por_nomina(
    valor_unitario, cantidad: int, nomina_inicial: int | None, umbral_pct=None, descuento_pct=None,
) -> ResultadoNomina:
    """Criterio de variación de nómina (mail de HABERES de nov-2026).

    - Hasta la nómina inicial × (1 + umbral), inclusive: valor por empleado × cantidad.
    - Si la supera: nómina inicial × valor por empleado + (cantidad − nómina inicial) × valor × (1 − descuento).
      Los valores por empleado se redondean a centavos, como en el ejemplo del mail
      (130 × $23.543,27 + 32 × $20.011,78 = $3.701.002,06).
    """
    valor_unitario = a_decimal(valor_unitario)
    aplica = bool(
        nomina_inicial and umbral_pct is not None and descuento_pct is not None
        and Decimal(cantidad) > Decimal(nomina_inicial) * (1 + a_decimal(umbral_pct))
    )
    if not aplica:
        return ResultadoNomina(
            valor_unitario * cantidad, False, valor_unitario, None,
            f"{cantidad} empl. × ${fmt_num(valor_unitario, 2)}",
        )
    unitario = valor_unitario.quantize(CENTAVO, rounding=ROUND_HALF_UP)
    adicional = (unitario * (1 - a_decimal(descuento_pct))).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    adicionales = cantidad - nomina_inicial
    importe = unitario * nomina_inicial + adicional * adicionales
    formula = (
        f"{nomina_inicial} empl. de la nómina inicial × ${fmt_num(unitario, 2)} + {adicionales} adicionales × "
        f"${fmt_num(adicional, 2)} (−{fmt_num(a_decimal(descuento_pct) * 100, 0)} %)"
    )
    return ResultadoNomina(importe, True, unitario, adicional, formula)


def actualizar_por_porcentajes(valor, porcentajes: Iterable) -> Decimal:
    """Valor × (1 + %₁) × (1 + %₂) × ... (reingreso: el último valor actualizado mes a mes)."""
    resultado = a_decimal(valor)
    for p in porcentajes:
        resultado *= 1 + a_decimal(p)
    return resultado


def porcentaje_aplicable(
    periodo: date,
    porcentaje_de: Callable[[date], Decimal],
    frecuencia: str = "MENSUAL",
    meses_ajuste: Iterable[int] = (1, 4, 7, 10),
) -> tuple[Decimal, list[date]]:
    """% que corresponde aplicar en `periodo` y los períodos cuyo % se usó.

    `porcentaje_de(p)` devuelve el % (base mensual) del período p.
    """
    if frecuencia == "TRIMESTRAL":
        if periodo.month not in set(meses_ajuste):
            return Decimal("0"), []
        usados = [periodos.sumar_meses(periodo, -k) for k in (3, 2, 1)]
        return sum((a_decimal(porcentaje_de(p)) for p in usados), Decimal("0")), usados
    return a_decimal(porcentaje_de(periodo)), [periodo]


def siguiente_modulo_general(anterior, porcentaje) -> Decimal:
    """Hoja DATOS: REDONDEAR.MAS(anterior × (1 + %), 0)."""
    from apps.core.redondeo import ARRIBA, redondear

    return redondear(a_decimal(anterior) * (1 + a_decimal(porcentaje)), 0, ARRIBA)


def siguiente_modulo_estudio(anterior, porcentaje_aplicable_) -> Decimal:
    """Fila 'CLIENTES' de cada estudio: anterior × (1 + %), sin redondeo."""
    return (a_decimal(anterior) * (1 + a_decimal(porcentaje_aplicable_))).quantize(Decimal("0.000001"))


def honorario_blanqueo(cantidad: int, periodos_: int, costo_por_empleado, descuento_pct=Decimal("0")) -> Decimal:
    """Igual que el Excel (hoja CÁLCULO): empleados × períodos × costo por empleado × (1 − descuento)."""
    return Decimal(cantidad) * Decimal(periodos_) * a_decimal(costo_por_empleado) * (1 - a_decimal(descuento_pct))


# --- formato para el detalle legible ------------------------------------------------

def fmt_num(valor: Decimal, decimales: int = 2) -> str:
    valor = a_decimal(valor)
    if valor == valor.to_integral_value():
        texto = f"{int(valor):,}"
    else:
        texto = f"{valor:,.{decimales}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(fraccion: Decimal) -> str:
    return f"{fmt_num(a_decimal(fraccion) * 100, 2)} %"


def _factor(porcentaje: Decimal) -> str:
    return fmt_num(1 + a_decimal(porcentaje), 4)


@dataclass
class Alerta:
    codigo: str
    mensaje: str
    nivel: str = "warning"

    def to_dict(self):
        return {"codigo": self.codigo, "mensaje": self.mensaje, "nivel": self.nivel}


@dataclass
class ResultadoEmpresa:
    """Lo que el servicio guarda en HonorarioMensual."""

    metodo: str
    porcentaje: Decimal
    valor_modulo: Decimal | None
    indexado: Decimal | None
    tabla: Decimal | None
    sugerida: str
    alertas: list[Alerta] = field(default_factory=list)
    detalle: dict = field(default_factory=dict)
    valor_unitario: Decimal | None = None   # valor por empleado actualizado (base del mes siguiente)
    alta: bool = False                      # cliente nuevo: calculado por tabla
