"""Cálculo de un período completo contra la base de datos.

Metodología acordada con HABERES (nov-2026):
  - Todos los meses: honorario anterior / Q anterior × (1 + %) × Q actual.
  - Criterio de variación de nómina: si Q supera la nómina inicial en más del 15 %, los empleados
    que exceden la nómina inicial llevan −15 % sobre el valor por empleado actualizado.
  - La tabla de módulos solo se usa para el valor de arranque de un cliente nuevo.
  - Reingreso (sin empleados el mes anterior): el último valor por empleado actualizado con los %
    de los meses intermedios.
La persona puede reemplazar cualquier importe por uno manual, con motivo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from apps.clientes.models import Categoria, Descuento, Empresa, Estudio, MetodoCalculo
from apps.core import periodos
from apps.core.redondeo import ARRIBA, redondear
from apps.parametros import servicios as param

from ..models import (
    DotacionMensual, EstadoHonorario, EstadoPeriodo, HonorarioMensual, MetodoAplicado, OpcionHonorario, Periodo,
)
from . import calculo
from .calculo import Alerta, ResultadoEmpresa

UMBRAL_VARIACION_DOTACION = Decimal("0.20")


class ErrorCalculo(Exception):
    pass


@dataclass
class Previo:
    """Último honorario con empleados: base del cálculo del mes."""

    cantidad: int
    honorario: Decimal
    valor_unitario: Decimal | None = None   # guardado en los meses con criterio de nómina
    con_criterio: bool = False
    periodo: date | None = None

    def unitario(self) -> Decimal:
        """Valor por empleado del mes: honorario / Q, salvo que ese mes se haya aplicado el
        criterio de nómina (ahí honorario / Q mezcla dos valores y se usa el guardado)."""
        if self.con_criterio and self.valor_unitario:
            return self.valor_unitario
        return self.honorario / self.cantidad


def _previo_desde(h: HonorarioMensual) -> Previo:
    return Previo(
        cantidad=h.cantidad, honorario=h.honorario_final, valor_unitario=h.valor_unitario_base,
        con_criterio=bool(h.detalle.get("criterio_nomina")), periodo=h.periodo,
    )


def _categoria_motor(empresa: Empresa) -> str:
    return {
        Categoria.DIRECTORES: calculo.CATEGORIA_DIRECTORES,
        Categoria.CASAS_PARTICULARES: calculo.CATEGORIA_CASAS,
    }.get(empresa.categoria, calculo.CATEGORIA_NORMAL)


def _tabla(empresa: Empresa, periodo: date, cantidad: int, digitos: int, modo: str):
    """Valor de arranque por tabla (con el descuento de alta del estudio y el ajuste particular)."""
    estudio = empresa.estudio
    categoria = _categoria_motor(empresa)
    valor_modulo, fuente = param.modulo_estudio(estudio, periodo, categoria)
    descuento = estudio.descuento_en(periodo).de_arranque
    res = calculo.honorario_por_tabla(
        param.reglas_tabla(periodo), cantidad, empresa.complejidad, valor_modulo,
        categoria=categoria, ajuste_pct=empresa.ajuste_pct, descuento_pct=descuento,
    )
    importe = redondear(res.importe, digitos, modo)
    return importe, valor_modulo, {"formula": res.formula, "importe": str(importe), "fuente_modulo": fuente}


def _ultimo_con_empleados(empresa: Empresa, periodo: date) -> Previo | None:
    h = (
        HonorarioMensual.objects.filter(empresa=empresa, periodo__lt=periodo, cantidad__gt=0, honorario_final__gt=0)
        .order_by("-periodo").first()
    )
    return _previo_desde(h) if h else None


def calcular_empresa(
    empresa: Empresa,
    periodo: date,
    cantidad: int,
    previo: Previo | None,
    porcentaje: Decimal | None = None,
    metodo: str | None = None,
    regla: tuple[int, str] | None = None,
    aplicar_criterio: bool = True,
) -> ResultadoEmpresa:
    """Calcula una empresa sin guardar.

    `porcentaje`, `metodo` y `regla` (dígitos, modo de redondeo) reemplazan lo configurado y
    `aplicar_criterio=False` desactiva el criterio de nómina: se usan para validar contra el Excel.
    """
    estudio = empresa.estudio
    digitos, modo = regla or empresa.regla_redondeo
    alertas: list[Alerta] = []

    if porcentaje is None:
        porcentaje, usados = param.porcentaje_aplicable(estudio, periodo)
    else:
        usados = [periodo]
    detalle = {
        "periodo": periodos.corto(periodo),
        "cantidad": cantidad,
        "porcentaje": str(porcentaje),
        "porcentaje_periodos": [periodos.corto(p) for p in usados],
        "frecuencia": estudio.frecuencia_ajuste,
        "redondeo": {"digitos": digitos, "modo": modo},
    }

    if cantidad == 0:
        return ResultadoEmpresa(
            metodo=MetodoAplicado.SIN_EMPLEADOS, porcentaje=porcentaje, valor_modulo=None,
            indexado=Decimal("0"), tabla=None, sugerida=OpcionHonorario.INDEXADO,
            alertas=[Alerta("SIN_EMPLEADOS", "La dotación es 0: el honorario queda en $0.", "info")],
            detalle=detalle,
        )

    # Solo para validar meses que el Excel calculó por tabla.
    if metodo == MetodoCalculo.TABLA:
        tabla, valor_modulo, detalle["tabla"] = _tabla(empresa, periodo, cantidad, digitos, modo)
        return ResultadoEmpresa(
            metodo=MetodoAplicado.TABLA, porcentaje=porcentaje, valor_modulo=valor_modulo,
            indexado=None, tabla=tabla, sugerida=OpcionHonorario.TABLA, alertas=alertas, detalle=detalle,
        )

    # --- Base: el mes anterior, un reingreso o un alta ---
    if previo is not None and previo.cantidad > 0 and previo.honorario > 0:
        detalle["previo"] = {"cantidad": previo.cantidad, "honorario": str(previo.honorario)}
        mes_sin_ajuste = (
            estudio.frecuencia_ajuste == "TRIMESTRAL" and estudio.dotacion_solo_en_ajuste
            and periodo.month not in estudio.lista_meses_ajuste()
        )
        if mes_sin_ajuste:
            detalle["indexado"] = {
                "formula": f"Mes sin ajuste: se mantiene el importe anterior (${calculo.fmt_num(previo.honorario, 2)})",
                "importe": str(previo.honorario),
            }
            if cantidad != previo.cantidad:
                alertas.append(Alerta(
                    "DOTACION_SIN_IMPACTO",
                    f"La dotación cambió de {previo.cantidad} a {cantidad}, pero este estudio solo la actualiza "
                    "en el mes de ajuste.", "info",
                ))
            return ResultadoEmpresa(
                metodo=MetodoAplicado.ARRASTRE, porcentaje=porcentaje, valor_modulo=None,
                indexado=previo.honorario, tabla=None, sugerida=OpcionHonorario.INDEXADO, alertas=alertas,
                detalle=detalle, valor_unitario=previo.unitario(),
            )
        base = previo.unitario()
        valor_unitario = base * (1 + porcentaje)
        formula_base = (
            f"${calculo.fmt_num(previo.honorario, 2)} / {previo.cantidad} empl." if not previo.con_criterio
            else f"valor por empleado anterior ${calculo.fmt_num(base, 2)}"
        ) + f" × {calculo.fmt_num(1 + porcentaje, 4)}"
        variacion = Decimal(cantidad - previo.cantidad) / previo.cantidad
        if abs(variacion) >= UMBRAL_VARIACION_DOTACION and abs(cantidad - previo.cantidad) >= 2:
            signo = "+" if variacion > 0 else "−"
            alertas.append(Alerta(
                "VARIACION_DOTACION",
                f"La dotación pasó de {previo.cantidad} a {cantidad} ({signo}{calculo.fmt_num(abs(variacion) * 100, 0)} %).",
                "info",
            ))
    else:
        ultimo = _ultimo_con_empleados(empresa, periodo)
        if ultimo is None:
            tabla, valor_modulo, detalle["tabla"] = _tabla(empresa, periodo, cantidad, digitos, modo)
            alertas.append(Alerta(
                "ALTA",
                f"Cliente nuevo: valor de arranque por tabla. Su nómina inicial queda en {cantidad} empleados. Revisar.",
            ))
            return ResultadoEmpresa(
                metodo=MetodoAplicado.TABLA, porcentaje=porcentaje, valor_modulo=valor_modulo,
                indexado=None, tabla=tabla, sugerida=OpcionHonorario.TABLA, alertas=alertas, detalle=detalle,
                valor_unitario=(tabla / cantidad).quantize(Decimal("0.0001")), alta=True,
            )
        # Reingreso: el último valor por empleado, actualizado con el % de cada mes intermedio.
        intermedios = list(periodos.rango(periodos.siguiente(ultimo.periodo), periodos.anterior(periodo)))
        pcts = [param.porcentaje_aplicable(estudio, p)[0] for p in intermedios] + [porcentaje]
        base = ultimo.unitario()
        valor_unitario = calculo.actualizar_por_porcentajes(base, pcts)
        acumulado = valor_unitario / base - 1
        formula_base = (
            f"valor por empleado de {periodos.corto(ultimo.periodo)} ${calculo.fmt_num(base, 2)} × "
            f"{calculo.fmt_num(1 + acumulado, 4)} (% acumulados)"
        )
        detalle["previo"] = {"cantidad": ultimo.cantidad, "honorario": str(ultimo.honorario),
                             "periodo": periodos.corto(ultimo.periodo)}
        mensaje = (
            f"Reingreso: se actualizó el valor por empleado de {periodos.corto(ultimo.periodo)} con los % "
            f"acumulados ({calculo.fmt_num(acumulado * 100, 1)} %)."
        )
        if not estudio.es_directo:
            mensaje += " Para clientes de estudios se toma un valor similar: revisar."
        alertas.append(Alerta("REINGRESO", mensaje))

    # --- Criterio de variación de nómina ---
    criterio = param.criterio_nomina(estudio, periodo) if aplicar_criterio else None
    res = calculo.honorario_por_nomina(
        valor_unitario, cantidad, empresa.nomina_inicial,
        criterio.umbral_pct if criterio else None, criterio.descuento_adicionales_pct if criterio else None,
    )
    indexado = redondear(res.importe, digitos, modo)
    if res.aplica:
        exceso = Decimal(cantidad) / empresa.nomina_inicial - 1
        detalle["criterio_nomina"] = {
            "nomina_inicial": empresa.nomina_inicial, "adicionales": cantidad - empresa.nomina_inicial,
            "valor_unitario": str(res.valor_unitario), "valor_adicional": str(res.valor_adicional),
        }
        detalle["indexado"] = {
            "formula": f"valor por empleado = {formula_base} = ${calculo.fmt_num(res.valor_unitario, 2)}; {res.formula}",
            "importe": str(indexado),
        }
        alertas.append(Alerta(
            "CRITERIO_NOMINA",
            f"La dotación supera en {calculo.fmt_num(exceso * 100, 1)} % la nómina inicial ({empresa.nomina_inicial}): "
            f"los {cantidad - empresa.nomina_inicial} empleados adicionales llevan "
            f"−{calculo.fmt_num(criterio.descuento_adicionales_pct * 100, 0)} %.",
            "info",
        ))
        valor_guardado = res.valor_unitario
    else:
        detalle["indexado"] = {"formula": f"{formula_base} × {cantidad} empl.", "importe": str(indexado)}
        valor_guardado = valor_unitario.quantize(Decimal("0.0001"))
        if criterio and not empresa.nomina_inicial:
            alertas.append(Alerta(
                "SIN_NOMINA_INICIAL",
                "La empresa no tiene nómina inicial cargada: no se puede evaluar el criterio de variación de nómina.",
                "info",
            ))

    return ResultadoEmpresa(
        metodo=MetodoAplicado.ARRASTRE, porcentaje=porcentaje, valor_modulo=None,
        indexado=indexado, tabla=None, sugerida=OpcionHonorario.INDEXADO, alertas=alertas, detalle=detalle,
        valor_unitario=valor_guardado,
    )


def importe_final(honorario: HonorarioMensual) -> Decimal:
    if honorario.opcion_elegida == OpcionHonorario.MANUAL and honorario.honorario_manual is not None:
        return honorario.honorario_manual
    if honorario.opcion_elegida == OpcionHonorario.TABLA and honorario.honorario_tabla is not None:
        return honorario.honorario_tabla
    if honorario.honorario_indexado is not None:
        return honorario.honorario_indexado
    return honorario.honorario_tabla or Decimal("0")


@dataclass
class ResumenCalculo:
    periodo: date
    calculadas: int = 0
    omitidas: list[str] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    con_alertas: int = 0
    sin_f931: list[str] = field(default_factory=list)


def _previo(empresa: Empresa, periodo: date) -> Previo | None:
    anterior = HonorarioMensual.objects.filter(empresa=empresa, periodo=periodos.anterior(periodo)).first()
    return _previo_desde(anterior) if anterior else None


def periodo_dotacion(estudio: Estudio, periodo: date) -> date:
    """F931 que usa el honorario del período: el de M-1, o el de M si el estudio usa el del mismo mes."""
    return periodo if estudio.dotacion_mismo_mes else periodos.anterior(periodo)


def obtener_periodo(periodo: date) -> Periodo:
    obj, _ = Periodo.objects.get_or_create(periodo=periodos.normalizar(periodo))
    return obj


@transaction.atomic
def calcular_periodo(
    periodo: date,
    usuario=None,
    empresas=None,
    respetar_elecciones: bool = True,
    sobrescribir_excel: bool = False,
    sin_f931_usar_anterior: bool = False,
) -> ResumenCalculo:
    """Calcula las empresas del período que tienen su F931 cargado.

    - Las que no tienen F931 quedan pendientes; con `sin_f931_usar_anterior` (cuando la persona las
      selecciona a mano) se calculan con la cantidad del mes anterior y un aviso.
    - Las ya aprobadas o enviadas no se tocan.
    """
    periodo = periodos.normalizar(periodo)
    obj_periodo = obtener_periodo(periodo)
    if not obj_periodo.editable:
        raise ErrorCalculo(f"El período {obj_periodo} está cerrado: reabrilo para recalcular.")

    resumen = ResumenCalculo(periodo)
    if empresas is None:
        empresas = Empresa.objects.filter(activo=True, estudio__activo=True)
    empresas = empresas.select_related("estudio")

    dotaciones = {
        (d.empresa_id, d.periodo): d
        for d in DotacionMensual.objects.filter(periodo__in=[periodo, periodos.anterior(periodo)], empresa__in=empresas)
    }
    existentes = {h.empresa_id: h for h in HonorarioMensual.objects.filter(periodo=periodo, empresa__in=empresas)}

    for empresa in empresas:
        existente = existentes.get(empresa.id)
        if existente and not existente.modificable:
            resumen.omitidas.append(f"{empresa}: ya está {existente.get_estado_display().lower()}")
            continue
        # Valor que ya venía calculado en el Excel para este período (p. ej. HABERES de octubre 2026):
        # se calcula igual, pero el importe del Excel queda vigente hasta que alguien elija otra opción.
        mantiene_excel = bool(existente and existente.origen == "EXCEL" and not sobrescribir_excel)

        alertas_previas: list[Alerta] = []
        previo = _previo(empresa, periodo)
        p_dotacion = periodo_dotacion(empresa.estudio, periodo)
        dotacion = dotaciones.get((empresa.id, p_dotacion))
        if dotacion is not None:
            cantidad = dotacion.cantidad
        elif sin_f931_usar_anterior and previo is not None:
            cantidad = previo.cantidad
            alertas_previas.append(Alerta(
                "SIN_DOTACION",
                f"Sin F931 {periodos.corto(p_dotacion)}: se usó la cantidad del mes anterior ({cantidad}).",
            ))
        else:
            resumen.sin_f931.append(str(empresa))
            continue

        try:
            resultado = calcular_empresa(empresa, periodo, cantidad, previo)
        except (param.FaltaParametro, ValueError) as exc:
            resumen.errores.append(f"{empresa}: {exc}")
            continue

        if resultado.alta and empresa.nomina_inicial is None:
            empresa.nomina_inicial = cantidad
            empresa.fecha_alta = empresa.fecha_alta or periodo
            empresa.save(update_fields=["nomina_inicial", "fecha_alta", "modificado"])

        honorario = existente or HonorarioMensual(empresa=empresa, periodo=periodo)
        importe_excel = None
        if mantiene_excel:
            importe_excel = Decimal(existente.detalle.get("importe_excel") or existente.honorario_final)
            sugerido = resultado.indexado if resultado.indexado is not None else resultado.tabla
            if sugerido is not None and sugerido != importe_excel:
                alertas_previas.append(Alerta(
                    "VALOR_EXCEL",
                    f"Se mantiene el importe del Excel (${calculo.fmt_num(importe_excel, 0)}); el sistema calcula "
                    f"${calculo.fmt_num(sugerido, 0)}. Elegí la opción que corresponda.",
                    "info",
                ))
        resultado.alertas = alertas_previas + resultado.alertas

        honorario.cantidad = cantidad
        honorario.periodo_dotacion = p_dotacion
        honorario.metodo_aplicado = resultado.metodo
        honorario.porcentaje_aplicado = resultado.porcentaje
        honorario.valor_modulo = resultado.valor_modulo
        honorario.valor_unitario_base = resultado.valor_unitario
        honorario.honorario_indexado = resultado.indexado
        honorario.honorario_tabla = resultado.tabla
        honorario.alertas = [a.to_dict() for a in resultado.alertas]
        if mantiene_excel:
            # Se conserva la referencia a la celda del Excel (la usa la validación del motor).
            claves_excel = {k: v for k, v in existente.detalle.items() if k in ("hoja", "fila", "tipo_formula", "redondeo")}
            honorario.detalle = {**resultado.detalle, **claves_excel, "importe_excel": str(importe_excel)}
        else:
            honorario.detalle = resultado.detalle
            honorario.origen = "CALCULO"

        if respetar_elecciones and honorario.eleccion_usuario:
            pass  # la opción la eligió una persona: se respeta
        elif mantiene_excel:
            honorario.opcion_elegida = OpcionHonorario.MANUAL
            honorario.honorario_manual = importe_excel
            honorario.motivo_ajuste = "Valor del Excel"
        else:
            honorario.opcion_elegida = resultado.sugerida
            honorario.honorario_manual = None
            honorario.motivo_ajuste = ""
            honorario.eleccion_usuario = False
        honorario.honorario_final = importe_final(honorario)
        honorario.excluida_descuento = empresa.excluida_descuento_estudio
        honorario.modificado_por = usuario
        honorario.save()
        resumen.calculadas += 1
        resumen.con_alertas += int(bool(honorario.alertas))

    obj_periodo.fecha_calculo = timezone.now()
    obj_periodo.modificado_por = usuario
    obj_periodo.save()
    return resumen


def elegir_opcion(honorario: HonorarioMensual, opcion: str, manual=None, motivo: str = "", usuario=None) -> HonorarioMensual:
    periodo = obtener_periodo(honorario.periodo)
    if not periodo.editable:
        raise ErrorCalculo("El período está cerrado.")
    if not honorario.modificable:
        raise ErrorCalculo(f"Está {honorario.get_estado_display().lower()}: volvelo a calculado para modificarlo.")
    if opcion == OpcionHonorario.MANUAL:
        if manual is None:
            raise ErrorCalculo("Para un importe manual hay que indicar el importe.")
        if not motivo.strip():
            raise ErrorCalculo("Para un importe manual hay que indicar el motivo.")
    if opcion == OpcionHonorario.TABLA and honorario.honorario_tabla is None:
        raise ErrorCalculo("La tabla solo se usa para el valor de arranque de un cliente nuevo.")
    if opcion == OpcionHonorario.INDEXADO and honorario.honorario_indexado is None:
        raise ErrorCalculo("No hay valor indexado para esta empresa (es un alta: no tiene mes anterior).")
    honorario.opcion_elegida = opcion
    honorario.honorario_manual = manual if opcion == OpcionHonorario.MANUAL else None
    honorario.motivo_ajuste = motivo.strip()
    honorario.eleccion_usuario = True
    honorario.honorario_final = importe_final(honorario)
    honorario.modificado_por = usuario
    honorario.save()
    return honorario


def cambiar_estado(periodo: Periodo, nuevo: str, usuario=None) -> Periodo:
    """Cierre opcional del período (bloquea cambios) y reapertura."""
    if nuevo not in (EstadoPeriodo.ABIERTO, EstadoPeriodo.CERRADO) or periodo.estado == nuevo:
        raise ErrorCalculo(f"El período ya está {periodo.get_estado_display().lower()}.")
    periodo.estado = nuevo
    if nuevo == EstadoPeriodo.CERRADO:
        periodo.fecha_aprobacion = timezone.now()
        periodo.aprobado_por = usuario
    periodo.modificado_por = usuario
    periodo.save()
    return periodo


# --- Estado de cada cliente -----------------------------------------------------

ACCIONES_ESTADO = {
    # acción: (estados desde los que se puede, estado nuevo, texto)
    "APROBAR": ({EstadoHonorario.CALCULADO}, EstadoHonorario.APROBADO, "aprobados"),
    "DESAPROBAR": ({EstadoHonorario.APROBADO}, EstadoHonorario.CALCULADO, "vueltos a calculado"),
    "ENVIADO": ({EstadoHonorario.APROBADO}, EstadoHonorario.ENVIADO, "marcados como enviados"),
}


@dataclass
class ResultadoEstado:
    cambiados: int = 0
    omitidos: list[str] = field(default_factory=list)
    texto: str = ""


@transaction.atomic
def cambiar_estado_honorarios(honorarios, accion: str, usuario=None) -> ResultadoEstado:
    if accion not in ACCIONES_ESTADO:
        raise ErrorCalculo("Acción desconocida.")
    desde, hacia, texto = ACCIONES_ESTADO[accion]
    resultado = ResultadoEstado(texto=texto)
    ahora = timezone.now()
    for h in honorarios.select_related("empresa"):
        if not obtener_periodo(h.periodo).editable:
            resultado.omitidos.append(f"{h.empresa}: el período está cerrado")
            continue
        if h.estado not in desde:
            resultado.omitidos.append(f"{h.empresa}: está {h.get_estado_display().lower()}")
            continue
        h.estado = hacia
        if hacia == EstadoHonorario.APROBADO:
            h.fecha_aprobacion, h.aprobado_por = ahora, usuario
        elif hacia == EstadoHonorario.ENVIADO:
            h.fecha_envio = ahora
        elif hacia == EstadoHonorario.CALCULADO:
            h.fecha_aprobacion, h.aprobado_por = None, None
        h.modificado_por = usuario
        h.save()
        resultado.cambiados += 1
    return resultado


# --- Totales por estudio --------------------------------------------------------

@dataclass
class TotalEstudio:
    estudio: Estudio
    honorarios: list[HonorarioMensual]
    subtotal: Decimal
    descuento: Decimal
    total: Decimal
    empleados: int
    regla_descuento: Descuento   # el que regía ese mes


def totales_por_estudio(periodo: date, estudio: Estudio | None = None) -> list[TotalEstudio]:
    consulta = HonorarioMensual.objects.filter(periodo=periodo).select_related(
        "empresa", "empresa__estudio").prefetch_related("empresa__estudio__cambios_descuento")
    if estudio is not None:
        consulta = consulta.filter(empresa__estudio=estudio)
    por_estudio: dict[int, list[HonorarioMensual]] = {}
    for h in consulta.order_by("empresa__estudio__nombre", "empresa__razon_social"):
        por_estudio.setdefault(h.empresa.estudio_id, []).append(h)

    totales = []
    for filas in por_estudio.values():
        est = filas[0].empresa.estudio
        subtotal = sum((h.honorario_final for h in filas), Decimal("0"))
        descuento = Decimal("0")
        regla = est.descuento_en(periodo)
        if regla.sobre_total:
            base = sum((h.honorario_final for h in filas if not h.excluida_descuento), Decimal("0"))
            descuento = redondear(base * regla.sobre_total, 0, ARRIBA)
        totales.append(TotalEstudio(
            estudio=est, honorarios=filas, subtotal=subtotal, descuento=descuento,
            total=subtotal - descuento, empleados=sum(h.cantidad for h in filas),
            regla_descuento=regla,
        ))
    totales.sort(key=lambda t: (not t.estudio.es_directo, t.estudio.nombre))
    return totales
