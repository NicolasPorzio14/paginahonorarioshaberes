"""Migración del Excel "HONORARIOS 2026.xlsx" (y opcionalmente "PARA LAUTARO.xlsx").

Qué importa:
  * DATOS: tabla de módulos, valor módulo general y de directores, % de aumento por período.
  * Una hoja por estudio (MARTÍNEZ, AIDENBAUM, ..., HABERES): estudio, empresas, módulo propio,
    % propio (cuando difiere del general) y el historial mensual Q / $.
  * FACTURACIÓN: emisores (nombre, CUIT, tipo de factura), CUIT y e-mails de clientes.
    LA COLUMNA DE CONTRASEÑAS NO SE LEE.
  * PARA LAUTARO: e-mails y forma de envío por estudio/empresa.
  * EXTRAS: servicios extra mensuales.

No importa: PRESUPUESTOS VARIOS, DETALLES, Empleados, SHEILA (formatos ad hoc).

Convención: la Q de la columna del mes M es la dotación del F931 de M-1.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

import openpyxl
from django.db import transaction

from apps.clientes.models import (
    Categoria, Complejidad, CondicionIVA, Emisor, Empresa, Estudio, Frecuencia, GrupoEnvio, MetodoCalculo,
    ModoDescuento, ModoEnvio, TipoComprobante,
)
from apps.core import periodos
from apps.core.redondeo import ABAJO, ARRIBA, NORMAL, SIN_REDONDEO, a_decimal
from apps.honorarios.models import (
    DotacionMensual, EstadoPeriodo, FuenteDotacion, HonorarioMensual, MetodoAplicado, OpcionHonorario, Periodo,
    ServicioExtra,
)
from apps.parametros import servicios as param
from apps.parametros.models import (
    AumentoEstudio, AumentoPeriodo, FilaTablaModulos, Origen, TablaModulos, TipoModulo, ValorModulo,
    ValorModuloEstudio,
)

from .normalizar import clave, mejor_coincidencia, sin_acentos

# Configuración explícita por hoja (revisable). Lo que no está acá se detecta de las fórmulas.
HOJAS_ESTUDIOS = {
    "MARTINEZ": dict(estudio="ESTUDIO MARTÍNEZ", codigo="M", descuento="0.20", modo=ModoDescuento.ARRANQUE),
    # Gutiérrez usa el F931 del mismo mes (respuesta de HABERES, nov-2026).
    "GUTIERREZ": dict(estudio="ESTUDIO GUTIÉRREZ", codigo="G", descuento="0.20", modo=ModoDescuento.TOTAL,
                      dotacion_mismo_mes=True),
    "AIDENBAUM": dict(estudio="ESTUDIO AIDENBAUM", codigo="A"),
    "PYL": dict(estudio="ESTUDIO PYL", codigo="P", frecuencia=Frecuencia.TRIMESTRAL, descuento="0.20",
                modo=ModoDescuento.ARRANQUE, dotacion_solo_en_ajuste=True),
    "CASTANOS": dict(estudio="ESTUDIO CASTAÑOS", descuento="0.20", modo=ModoDescuento.TOTAL),
    "VICENTE": dict(estudio="ESTUDIO AGUSTINA VICENTE", descuento="0.20", modo=ModoDescuento.ARRANQUE),
    "LOMAZZI": dict(estudio="ESTUDIO LOMAZZI", frecuencia=Frecuencia.TRIMESTRAL, descuento="0.20",
                    modo=ModoDescuento.ARRANQUE),
    "BARADI": dict(estudio="ESTUDIO BARADI"),
    "ANA": dict(estudio="ESTUDIO ANA MAUGERI", frecuencia=Frecuencia.TRIMESTRAL, descuento="0.20",
                modo=ModoDescuento.ARRANQUE),
    "HABERES": dict(estudio="HABERES (clientes directos)", directo=True),
    "EMA": dict(estudio="ESTUDIO EMA", descuento="0.20", modo=ModoDescuento.TOTAL, activo=False),
}

# Hoja de PARA LAUTARO -> clave de HOJAS_ESTUDIOS
HOJAS_LAUTARO = {
    "MARTINEZ": "MARTINEZ", "AIDENBAUM": "AIDENBAUM", "CASTANOS": "CASTANOS", "PYL": "PYL", "HABERES": "HABERES",
    "VICENTE": "VICENTE", "ANA MAUGERI": "ANA", "LOMAZZI": "LOMAZZI", "BARADI": "BARADI",
}

PALABRAS_CORTE = {"TOTAL", "SUBTOTAL", "DESCUENTO", "TOTAL CONTROL", "CLIENTES", "DETALLE", "% AUMENTO"}


def clave_hoja(nombre: str) -> str:
    return sin_acentos(nombre).upper().strip()


def _num(valor):
    if isinstance(valor, bool) or valor is None:
        return None
    if isinstance(valor, (int, float)):
        return valor
    return None


def _texto(valor) -> str:
    return "" if valor is None else str(valor).strip()


def regla_desde_formula(formula) -> tuple[int, str] | None:
    """Detecta REDONDEAR.MAS/MENOS/REDONDEAR y sus dígitos en una fórmula del Excel."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return None
    funcion = re.search(r"\b(ROUNDUP|ROUNDDOWN|ROUND)\(", formula)
    if not funcion:
        return (0, SIN_REDONDEO)
    digitos = re.search(r",\s*(-?\d+)\s*\)+\s*$", formula)
    modo = {"ROUNDUP": ARRIBA, "ROUNDDOWN": ABAJO, "ROUND": NORMAL}[funcion.group(1)]
    return (int(digitos.group(1)) if digitos else 0, modo)


def tipo_formula(contenido) -> str:
    """TABLA (busca en la tabla de módulos), ARRASTRE (anterior / Q × ...), OTRA (copia) o VALOR (número a mano)."""
    if not isinstance(contenido, str) or not contenido.startswith("="):
        return "VALOR"
    if "LOOKUP" in contenido:
        return "TABLA"
    if "/" in contenido or re.search(r"\(1\+", contenido):
        return "ARRASTRE"
    return "OTRA"


def ajuste_desde_texto(texto) -> Decimal | None:
    """'15% más' -> 0.15 ; '11,24 % menos' -> -0.1124."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*%\s*(m[aá]s|menos)", _texto(texto), re.IGNORECASE)
    if not m:
        return None
    valor = Decimal(m.group(1).replace(",", ".")) / 100
    return -valor if m.group(2).lower() == "menos" else valor


def complejidad_desde(texto) -> tuple[str, str]:
    t = sin_acentos(_texto(texto)).upper()
    if t.startswith("ALTA"):
        return Complejidad.ALTA, Categoria.NORMAL
    if t.startswith("MEDIA"):
        return Complejidad.MEDIA, Categoria.NORMAL
    if t.startswith("DIRECTOR"):
        return Complejidad.BAJA, Categoria.DIRECTORES
    if t.startswith("CASAS"):
        return Complejidad.BAJA, Categoria.CASAS_PARTICULARES
    return Complejidad.BAJA, Categoria.NORMAL


@dataclass
class FilaEmpresa:
    fila: int
    nombre: str
    nro: int | None
    complejidad_texto: str
    nota: str
    excluida_descuento: bool
    valores: dict[date, tuple[int | None, float | None]]
    formulas: dict[date, object]  # contenido de la celda del importe en los meses con valor (sin el primero)

    def _recientes(self, tipos: set[str]):
        for p in sorted(self.formulas, reverse=True):
            if tipo_formula(self.formulas[p]) in tipos:
                yield self.formulas[p]

    def metodo(self) -> str:
        """Práctica actual: la fórmula más reciente que sea de tabla o de arrastre."""
        f = next(self._recientes({"TABLA", "ARRASTRE"}), None)
        return MetodoCalculo.TABLA if f is not None and tipo_formula(f) == "TABLA" else MetodoCalculo.ARRASTRE

    def regla(self) -> tuple[int, str] | None:
        """Redondeo de la fórmula más reciente que redondee."""
        for f in self._recientes({"TABLA", "ARRASTRE", "OTRA"}):
            r = regla_desde_formula(f)
            if r and r[1] != SIN_REDONDEO:
                return r
        f = next(self._recientes({"TABLA", "ARRASTRE"}), None)
        return regla_desde_formula(f) if f is not None else None

    def ajuste_formula(self) -> Decimal | None:
        """'*(1-0.14)' en la fórmula más reciente de tabla -> −0,14."""
        f = next(self._recientes({"TABLA"}), None)
        m = re.search(r"\*\(1-(0\.\d+)\)", f) if f else None
        return -Decimal(m.group(1)) if m else None


@dataclass
class HojaEstudio:
    titulo: str
    meses: list[tuple[int, date]]                # (columna Q, período)
    porcentajes: dict[date, float]
    modulos: dict[date, float]
    filas: list[FilaEmpresa]


@dataclass
class Reporte:
    lineas: list[str] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)

    def info(self, texto: str):
        self.lineas.append(texto)

    def aviso(self, texto: str):
        self.advertencias.append(texto)

    def texto(self) -> str:
        partes = ["RESUMEN", "=======", *self.lineas]
        if self.advertencias:
            partes += ["", f"ADVERTENCIAS ({len(self.advertencias)})", "============", *self.advertencias]
        return "\n".join(partes)


def leer_hoja_estudio(ws_v, ws_f) -> HojaEstudio:
    max_fila = min(ws_v.max_row, 250)
    max_col = ws_v.max_column

    fila_fechas = None
    for r in range(1, 13):
        fechas = [c for c in range(1, max_col + 1) if isinstance(ws_v.cell(r, c).value, datetime)]
        if len(fechas) > 5:
            fila_fechas = r
            break
    if fila_fechas is None:
        raise ValueError(f"No encontré la fila de fechas en la hoja {ws_v.title}")

    meses = []
    for c in range(1, max_col + 1):
        v = ws_v.cell(fila_fechas, c).value
        if isinstance(v, datetime):
            meses.append((c, periodos.normalizar(v)))

    # Columna de nombres: la de 'DETALLE' (B en estudios, C en HABERES/BARADI).
    col_nombre = 2
    for r in range(1, fila_fechas + 1):
        if _texto(ws_v.cell(r, 3).value).upper() == "DETALLE":
            col_nombre = 3
    col_complejidad = col_nombre + 1
    col_nro = 2 if col_nombre == 3 else None

    fila_pct = fila_modulo = None
    for r in range(1, fila_fechas + 1):
        etiqueta = " ".join(_texto(ws_v.cell(r, c).value) for c in range(1, 4)).upper()
        if "AUMENTO" in etiqueta:
            fila_pct = r
        if "CLIENTES" in etiqueta:
            fila_modulo = r
    if fila_modulo is None and fila_fechas - 1 != fila_pct:
        fila_modulo = fila_fechas - 1  # sin etiqueta (hoja VICENTE): el módulo está arriba de las fechas

    porcentajes, modulos = {}, {}
    for c, p in meses:
        if fila_pct:
            v = _num(ws_v.cell(fila_pct, c).value)
            if v is not None:
                porcentajes[p] = v
        if fila_modulo:
            v = _num(ws_v.cell(fila_modulo, c).value)
            if v is not None and v > 100 and not (isinstance(v, int) and v == p.year):
                modulos[p] = v

    filas = []
    tras_descuento = False
    for r in range(fila_fechas + 1, max_fila + 1):
        nombre = _texto(ws_v.cell(r, col_nombre).value)
        if not nombre:
            continue
        nombre_up = sin_acentos(nombre).upper()
        if nombre_up in PALABRAS_CORTE:
            if nombre_up == "DESCUENTO":
                tras_descuento = True
            continue
        valores = {}
        for c, p in meses:
            q = _num(ws_v.cell(r, c).value)
            m = _num(ws_v.cell(r, c + 1).value)
            if q is not None or m is not None:
                valores[p] = (int(round(q)) if q is not None else None, m)
        if not valores:
            continue
        con_valor = [(c, p) for c, p in meses if (valores.get(p, (None, None))[1] or 0) > 0]
        formulas = {p: ws_f.cell(r, c + 1).value for c, p in con_valor[1:]}
        nro = ws_v.cell(r, col_nro).value if col_nro else None
        filas.append(FilaEmpresa(
            fila=r, nombre=nombre.strip(), nro=nro if isinstance(nro, int) else None,
            complejidad_texto=_texto(ws_v.cell(r, col_complejidad).value),
            nota=_texto(ws_v.cell(r, 1).value),
            excluida_descuento=tras_descuento, valores=valores, formulas=formulas,
        ))
    return HojaEstudio(ws_v.title, meses, porcentajes, modulos, filas)


def detalle_excel(hoja: str, fila: int, contenido) -> dict:
    """Qué hizo el Excel en esa celda: sirve para validar el motor mes a mes."""
    detalle = {"hoja": hoja, "fila": fila}
    if contenido is None:
        return detalle  # primer mes con valor: no hay fórmula de referencia
    detalle["tipo_formula"] = tipo_formula(contenido)
    regla = regla_desde_formula(contenido)
    if regla:
        detalle["redondeo"] = list(regla)
    return detalle


def serie_comun_porcentajes(hojas: list[HojaEstudio]) -> dict[date, float]:
    """% más frecuente por período entre las hojas (ignorando ceros si hay otros valores)."""
    por_periodo: dict[date, Counter] = {}
    for hoja in hojas:
        for p, v in hoja.porcentajes.items():
            por_periodo.setdefault(p, Counter())[round(v, 6)] += 1
    serie = {}
    for p, contador in por_periodo.items():
        no_cero = Counter({v: n for v, n in contador.items() if v != 0})
        serie[p] = (no_cero or contador).most_common(1)[0][0]
    return serie


class ImportadorExcel:
    def __init__(self, ruta_honorarios: str, ruta_lautaro: str | None = None, log=print):
        self.ruta_honorarios = ruta_honorarios
        self.ruta_lautaro = ruta_lautaro
        self.log = log
        self.reporte = Reporte()
        self.estudios: dict[str, Estudio] = {}
        self.ultimo_periodo_datos: date | None = None

    # ------------------------------------------------------------------ API
    @transaction.atomic
    def importar(self) -> Reporte:
        self.log("Leyendo el Excel (valores)…")
        wb_v = openpyxl.load_workbook(self.ruta_honorarios, data_only=True)
        self.log("Leyendo el Excel (fórmulas)…")
        wb_f = openpyxl.load_workbook(self.ruta_honorarios, data_only=False)
        hojas_v = {clave_hoja(n): wb_v[n] for n in wb_v.sheetnames}
        hojas_f = {clave_hoja(n): wb_f[n] for n in wb_f.sheetnames}

        leidas = {}
        for clave_h in HOJAS_ESTUDIOS:
            if clave_h not in hojas_v:
                self.reporte.aviso(f"No existe la hoja {clave_h} en el Excel.")
                continue
            self.log(f"Leyendo hoja {clave_h}…")
            leidas[clave_h] = leer_hoja_estudio(hojas_v[clave_h], hojas_f[clave_h])

        self.importar_datos(hojas_v["DATOS"], serie_comun_porcentajes(
            [h for k, h in leidas.items() if HOJAS_ESTUDIOS[k].get("activo", True)]
        ))
        for clave_h, hoja in leidas.items():
            self.importar_estudio(clave_h, HOJAS_ESTUDIOS[clave_h], hoja)
        self.crear_periodos()
        if "FACTURACION" in hojas_v:
            self.importar_facturacion(hojas_v["FACTURACION"])
        if self.ruta_lautaro:
            self.importar_lautaro()
        self.crear_grupos_faltantes()
        if "EXTRAS" in hojas_v:
            self.importar_extras(hojas_v["EXTRAS"], hojas_f["EXTRAS"])
        for omitida in ("PRESUPUESTOS VARIOS", "DETALLES", "EMPLEADOS", "SHEILA", "CALCULO"):
            if omitida in hojas_v:
                self.reporte.info(f"Hoja {omitida}: no se migra (formato ad hoc / se reemplaza por el sistema).")
        return self.reporte

    # ------------------------------------------------------------------ DATOS
    def importar_datos(self, ws, serie_comun: dict[date, float]):
        """La tabla y los valores módulo salen de DATOS. El % general de cada período sale de la
        serie común de las hojas de clientes (IPC de M-1); DATOS solo se usa si ninguna hoja tiene
        ese mes, y si difiere se deja anotado."""
        tabla = TablaModulos.objects.create(
            nombre="Tabla de módulos (Excel HONORARIOS 2026)", vigente_desde=date(2023, 7, 1),
            factor_directores=Decimal("11"), factor_casas_particulares=Decimal("8"),
            observaciones="Migrada de la hoja DATOS. MEDIA = REDONDEAR.MAS(BAJA × 1,15).",
        )
        filas = 0
        for r in range(12, 40):
            desde = _num(ws.cell(r, 2).value)
            if desde is None or desde >= 10000:
                continue
            alta, media, baja = (_num(ws.cell(r, c).value) for c in (3, 4, 5))
            if None in (alta, media, baja):
                continue
            FilaTablaModulos.objects.create(
                tabla=tabla, desde_cantidad=int(desde),
                alta=a_decimal(alta), media=a_decimal(media), baja=a_decimal(baja),
            )
            filas += 1

        modulos = directores = aumentos = 0
        difieren = []
        for r in range(31, 400):
            fecha = ws.cell(r, 2).value
            if not isinstance(fecha, datetime):
                if r > 40 and fecha is None:
                    break
                continue
            p = periodos.normalizar(fecha)
            pct, mod, dire = ws.cell(r, 3).value, _num(ws.cell(r, 4).value), _num(ws.cell(r, 5).value)
            if mod is not None:
                ValorModulo.objects.create(periodo=p, tipo=TipoModulo.GENERAL, valor=a_decimal(mod), origen=Origen.EXCEL)
                modulos += 1
            if dire is not None:
                ValorModulo.objects.create(periodo=p, tipo=TipoModulo.DIRECTORES, valor=a_decimal(dire), origen=Origen.EXCEL)
                directores += 1
            pct_datos = _num(pct)
            pct_comun = serie_comun.get(p)
            elegido = pct_comun if pct_comun is not None else pct_datos
            if elegido is not None:
                obs = ""
                if pct_comun is not None and pct_datos is not None and abs(pct_comun - pct_datos) > 1e-9:
                    obs = f"En la hoja DATOS figuraba {pct_datos}; se tomó {pct_comun} (serie común de los clientes)."
                    difieren.append(f"{periodos.corto(p)}: DATOS {pct_datos} / clientes {pct_comun}")
                elif pct_comun is None:
                    obs = "Tomado de la hoja DATOS (ninguna hoja de clientes tiene este mes)."
                AumentoPeriodo.objects.create(
                    periodo=p, porcentaje=a_decimal(elegido), origen=Origen.EXCEL, observaciones=obs,
                )
                aumentos += 1
            self.ultimo_periodo_datos = p
        self.reporte.info(
            f"DATOS: tabla con {filas} tramos; {modulos} valores módulo, {directores} de directores, "
            f"{aumentos} % de aumento (hasta {periodos.corto(self.ultimo_periodo_datos)})."
        )
        if difieren:
            self.reporte.aviso(
                "El % de la hoja DATOS no coincide con el que usan las hojas de clientes en "
                f"{len(difieren)} meses (se tomó el de los clientes): " + "; ".join(difieren)
            )

    # ------------------------------------------------------------------ Estudios
    def importar_estudio(self, clave_h: str, cfg: dict, hoja: HojaEstudio):
        self.log(f"Importando {hoja.titulo}…")
        reglas = Counter(f.regla() for f in hoja.filas if f.regla())
        regla_estudio = reglas.most_common(1)[0][0] if reglas else (0, ARRIBA)
        if regla_estudio[1] == SIN_REDONDEO:
            regla_estudio = (0, ARRIBA)

        estudio = Estudio.objects.create(
            nombre=cfg["estudio"], codigo=cfg.get("codigo", ""), es_directo=cfg.get("directo", False),
            frecuencia_ajuste=cfg.get("frecuencia", Frecuencia.MENSUAL),
            dotacion_solo_en_ajuste=cfg.get("dotacion_solo_en_ajuste", False),
            dotacion_mismo_mes=cfg.get("dotacion_mismo_mes", False),
            descuento_pct=Decimal(cfg.get("descuento", "0")), descuento_modo=cfg.get("modo", ModoDescuento.NINGUNO),
            usa_modulo_general=cfg.get("usa_modulo_general", False),
            redondeo_digitos=regla_estudio[0], redondeo_modo=regla_estudio[1],
            activo=cfg.get("activo", True),
            observaciones=f"Migrado de la hoja {hoja.titulo}.",
        )
        self.estudios[clave_h] = estudio

        limite = self.ultimo_periodo_datos
        proyecciones = sorted({p for _, p in hoja.meses if limite and p > limite})

        for p, v in hoja.modulos.items():
            if limite and p > limite:
                continue
            ValorModuloEstudio.objects.create(estudio=estudio, periodo=p, valor=a_decimal(v), origen=Origen.EXCEL)
        generales = {a.periodo: a.porcentaje for a in AumentoPeriodo.objects.all()}
        excepciones = 0
        for p, v in hoja.porcentajes.items():
            if limite and p > limite:
                continue
            if v == 0 and p == limite:
                continue  # columna del mes en curso todavía sin completar
            if p not in generales or abs(a_decimal(v) - generales[p]) > Decimal("0.0000001"):
                AumentoEstudio.objects.create(
                    estudio=estudio, periodo=p, porcentaje=a_decimal(v),
                    observaciones="Migrado: % de la hoja del estudio distinto al general.",
                )
                excepciones += 1

        empresas = registros = 0
        nombres_usados = set()
        for fila in hoja.filas:
            complejidad, categoria = complejidad_desde(fila.complejidad_texto)
            regla = fila.regla()
            metodo = fila.metodo()
            ajuste = ajuste_desde_texto(fila.nota)
            if ajuste is None:
                ajuste = fila.ajuste_formula()
            observaciones = [f"Migrado de {hoja.titulo}, fila {fila.fila}."]
            if fila.nota and ajuste is None:
                observaciones.append(f"Nota en la planilla: {fila.nota}")
            if not fila.complejidad_texto or fila.complejidad_texto.strip() in {"-"}:
                observaciones.append("Sin complejidad en la planilla: se asumió BAJA.")
                self.reporte.aviso(f"{hoja.titulo} / {fila.nombre}: sin complejidad, se asumió BAJA.")

            nombre = fila.nombre
            if clave(nombre) in nombres_usados:
                nombre = f"{nombre} (fila {fila.fila})"
                self.reporte.aviso(f"{hoja.titulo}: '{fila.nombre}' aparece más de una vez; se creó '{nombre}'.")
            nombres_usados.add(clave(fila.nombre))

            periodos_validos = sorted(p for p in fila.valores if not limite or p <= limite)
            ultimo = periodos_validos[-1] if periodos_validos else None
            ultimo_m = fila.valores[ultimo][1] if ultimo else None
            activa = bool(estudio.activo and ultimo == max((p for _, p in hoja.meses if not limite or p <= limite), default=None)
                          and (ultimo_m or 0) > 0)
            primero = next((p for p in periodos_validos if (fila.valores[p][1] or 0) > 0), None)
            # Nómina inicial = empleados del mes de alta (primer mes facturado con empleados).
            nomina_inicial = next(
                (fila.valores[p][0] for p in periodos_validos
                 if (fila.valores[p][1] or 0) > 0 and (fila.valores[p][0] or 0) > 0),
                None,
            )

            empresa = Empresa.objects.create(
                nomina_inicial=nomina_inicial,
                estudio=estudio, razon_social=nombre, nro_cliente=fila.nro,
                complejidad=complejidad, categoria=categoria, metodo=metodo,
                ajuste_pct=ajuste or Decimal("0"),
                excluida_descuento_estudio=fila.excluida_descuento,
                redondeo_digitos=regla[0] if regla and regla != regla_estudio and regla[1] != SIN_REDONDEO else None,
                redondeo_modo=regla[1] if regla and regla != regla_estudio else None,
                fecha_alta=primero, activo=activa, observaciones="\n".join(observaciones),
            )
            empresas += 1

            for p in periodos_validos:
                q, m = fila.valores[p]
                if not m or m <= 0:
                    continue
                q = max(q or 0, 0)
                p_dotacion = p if estudio.dotacion_mismo_mes else periodos.anterior(p)
                HonorarioMensual.objects.create(
                    empresa=empresa, periodo=p, cantidad=q, periodo_dotacion=p_dotacion,
                    metodo_aplicado=MetodoAplicado.EXCEL, porcentaje_aplicado=Decimal("0"),
                    opcion_elegida=OpcionHonorario.MANUAL, honorario_manual=a_decimal(m).quantize(Decimal("0.01")),
                    motivo_ajuste="Migrado del Excel", honorario_final=a_decimal(m).quantize(Decimal("0.01")),
                    origen="EXCEL",
                    detalle={**detalle_excel(hoja.titulo, fila.fila, fila.formulas.get(p)),
                             "importe_excel": str(a_decimal(m).quantize(Decimal("0.01")))},
                )
                if q > 0:
                    DotacionMensual.objects.get_or_create(
                        empresa=empresa, periodo=p_dotacion,
                        defaults={"cantidad": q, "fuente": FuenteDotacion.EXCEL, "archivo": hoja.titulo},
                    )
                registros += 1

        self.deducir_ajustes(estudio)

        # % aplicado de cada registro migrado (según la frecuencia del estudio).
        for h in HonorarioMensual.objects.filter(empresa__estudio=estudio):
            try:
                h.porcentaje_aplicado, _ = param.porcentaje_aplicable(estudio, h.periodo)
            except param.FaltaParametro:
                continue
            h.save(update_fields=["porcentaje_aplicado"])

        texto = (
            f"{hoja.titulo}: estudio '{estudio}', {empresas} empresas "
            f"({estudio.empresas.filter(activo=True).count()} activas), {registros} honorarios mensuales, "
            f"{len(hoja.modulos)} valores módulo propios, {excepciones} % distintos al general, "
            f"redondeo {regla_estudio}."
        )
        if proyecciones:
            texto += f" Se ignoraron columnas posteriores a DATOS: {', '.join(periodos.corto(p) for p in proyecciones)}."
        self.reporte.info(texto)

    def deducir_ajustes(self, estudio: Estudio):
        """Deduce el recargo/descuento particular de cada empresa a partir de los meses que el Excel
        calculó por tabla: importe Excel / tabla sin ajuste. Solo se acepta si es estable."""
        from apps.honorarios.motor import calculo

        descuento = estudio.descuento_pct if estudio.descuento_modo == ModoDescuento.ARRANQUE else Decimal("0")
        for empresa in estudio.empresas.all():
            meses = [
                h for h in empresa.honorarios.order_by("-periodo")
                if h.detalle.get("tipo_formula") == "TABLA" and h.cantidad > 0
            ][:3]
            if not meses:
                continue
            ratios = []
            try:
                for h in meses:
                    reglas = param.reglas_tabla(h.periodo)
                    modulo, _ = param.modulo_estudio(estudio, h.periodo)
                    base = calculo.honorario_por_tabla(
                        reglas, h.cantidad, empresa.complejidad, modulo,
                        categoria={"DIRECTORES": calculo.CATEGORIA_DIRECTORES,
                                   "CASAS_PART": calculo.CATEGORIA_CASAS}.get(empresa.categoria, "NORMAL"),
                        descuento_pct=descuento,
                    ).importe
                    if base:
                        ratios.append(h.honorario_final / base)
            except (param.FaltaParametro, ValueError):
                continue
            if not ratios or max(ratios) - min(ratios) > Decimal("0.01"):
                continue
            ratio = sorted(ratios)[len(ratios) // 2]
            ajuste = (ratio - 1).quantize(Decimal("0.0001"))
            # Tolerancia del redondeo del Excel (centenas sobre importes chicos).
            if abs(ajuste) < Decimal("0.01"):
                ajuste = Decimal("0")
            else:
                ajuste = (ajuste * 200).quantize(Decimal("1")) / 200  # múltiplos de 0,5 %
                for exacto in (Decimal("0.113"), Decimal("0.1124"), Decimal("0.147"), Decimal("0.065")):
                    if abs(abs(ratio - 1) - exacto) < Decimal("0.003"):
                        ajuste = exacto if ratio > 1 else -exacto
            if ajuste != empresa.ajuste_pct:
                previo = empresa.ajuste_pct
                empresa.ajuste_pct = ajuste
                empresa.observaciones += (
                    f"\nAjuste particular deducido de las fórmulas de tabla del Excel: {ajuste:+.2%}"
                    + (f" (la planilla indicaba {previo:+.2%})." if previo else ".")
                )
                empresa.save(update_fields=["ajuste_pct", "observaciones"])
                self.reporte.aviso(
                    f"{estudio} / {empresa}: ajuste particular {ajuste:+.2%} deducido del Excel"
                    + (f" (la nota decía {previo:+.2%})" if previo else "") + "."
                )

    def crear_periodos(self):
        todos = sorted(set(HonorarioMensual.objects.values_list("periodo", flat=True)))
        if not todos:
            return
        ultimo = todos[-1]
        for p in todos:
            Periodo.objects.create(
                periodo=p,
                estado=EstadoPeriodo.CERRADO if p < ultimo else EstadoPeriodo.ABIERTO,
                observaciones="Migrado del Excel.",
            )
        self.reporte.info(
            f"Períodos: {len(todos)} ({periodos.corto(todos[0])} a {periodos.corto(ultimo)}); "
            f"todos cerrados salvo {periodos.corto(ultimo)}, que queda abierto."
        )

    # ------------------------------------------------------------------ Facturación
    def _buscar_estudio(self, nombre: str) -> Estudio | None:
        estudio, _ = mejor_coincidencia(nombre, [e for e in self.estudios.values() if not e.es_directo],
                                        clave_fn=lambda e: e.nombre, minimo=0.9)
        return estudio

    def _buscar_empresa(self, nombre: str, estudio: Estudio | None = None) -> Empresa | None:
        candidatos = Empresa.objects.select_related("estudio")
        if estudio is not None:
            candidatos = candidatos.filter(estudio=estudio)
        empresa, _ = mejor_coincidencia(nombre, list(candidatos), clave_fn=lambda e: e.razon_social, minimo=0.86)
        return empresa

    def _grupo_de_empresa(self, empresa: Empresa) -> GrupoEnvio:
        if empresa.grupo_envio_id:
            return empresa.grupo_envio
        grupo = GrupoEnvio.objects.create(
            nombre=empresa.razon_social, estudio=empresa.estudio, modo_envio=ModoEnvio.SEPARADO,
        )
        empresa.grupo_envio = grupo
        empresa.save(update_fields=["grupo_envio"])
        return grupo

    def _grupo_de_estudio(self, estudio: Estudio) -> GrupoEnvio:
        grupo = GrupoEnvio.objects.filter(estudio=estudio, nombre=estudio.nombre).first()
        if grupo is None:
            grupo = GrupoEnvio.objects.create(nombre=estudio.nombre, estudio=estudio, modo_envio=ModoEnvio.CONSOLIDADO)
            estudio.empresas.filter(grupo_envio__isnull=True).update(grupo_envio=grupo)
        return grupo

    def importar_facturacion(self, ws):
        """Columnas: B facturado por, C CUIT emisor, D CONTRASEÑA (NO SE LEE), E tipo, F CUIT cliente,
        G código, H razón social, J e-mails, K aclaraciones."""
        emisores: dict[str, Emisor] = {}
        vinculadas = 0
        for r in range(5, min(ws.max_row, 300) + 1):
            emisor_nombre = _texto(ws.cell(r, 2).value)
            cuit_emisor = re.sub(r"\D", "", _texto(ws.cell(r, 3).value))
            tipo = _texto(ws.cell(r, 5).value).upper()
            cuit = re.sub(r"\D", "", _texto(ws.cell(r, 6).value))
            codigo = _texto(ws.cell(r, 7).value)
            razon = _texto(ws.cell(r, 8).value)
            emails = _texto(ws.cell(r, 10).value)
            aclaracion = _texto(ws.cell(r, 11).value)
            if not any([emisor_nombre, razon, cuit, emails]):
                continue

            emisor = None
            if emisor_nombre:
                emisor = emisores.get(emisor_nombre.upper())
                if emisor is None:
                    emisor, _ = Emisor.objects.get_or_create(nombre=emisor_nombre)
                    emisores[emisor_nombre.upper()] = emisor
                if len(cuit_emisor) == 11 and not emisor.cuit:
                    emisor.cuit = cuit_emisor
                if tipo in {"A", "B", "C"} and not emisor.tipo_comprobante:
                    emisor.tipo_comprobante = tipo
                    emisor.condicion_iva = CondicionIVA.MONOTRIBUTO if tipo == "C" else CondicionIVA.RI
                emisor.save()

            no_facturar = bool(re.search(r"no\s+(se\s+)?factur|no\s+lo\s+factur", aclaracion, re.IGNORECASE))
            estudio = None
            if codigo and not codigo.isdigit():
                estudio = next((e for e in self.estudios.values() if e.codigo == codigo.upper()), None)
            if estudio is None and razon:
                estudio = self._buscar_estudio(razon)

            if estudio is not None:
                if len(cuit) == 11:
                    estudio.cuit = cuit
                if emails:
                    estudio.emails = emails
                if aclaracion:
                    estudio.observaciones += f"\nFacturación: {aclaracion}"
                estudio.save()
                grupo = self._grupo_de_estudio(estudio)
            else:
                empresa = self._buscar_empresa(razon) if razon else None
                if empresa is None:
                    self.reporte.aviso(
                        f"FACTURACIÓN fila {r}: no encontré '{razon or emails}' entre estudios ni empresas."
                    )
                    continue
                if len(cuit) == 11:
                    empresa.cuit = cuit
                if emails:
                    empresa.email_facturacion = emails
                if aclaracion:
                    empresa.observaciones += f"\nFacturación: {aclaracion}"
                empresa.save()
                grupo = self._grupo_de_empresa(empresa) if empresa.estudio.es_directo else self._grupo_de_estudio(empresa.estudio)

            if emisor is not None and grupo.emisor_id is None:
                grupo.emisor = emisor
            if emails and not grupo.destinatarios:
                grupo.destinatarios = emails
            if no_facturar:
                grupo.facturar = False
            if aclaracion and aclaracion not in grupo.observaciones:
                grupo.observaciones = (grupo.observaciones + "\n" + aclaracion).strip()
            if re.search(r"solo\s+detalle", aclaracion, re.IGNORECASE):
                grupo.modo_envio = ModoEnvio.SOLO_DETALLE
                grupo.facturar = False
            grupo.save()
            vinculadas += 1
        self.reporte.info(
            f"FACTURACIÓN: {len(emisores)} emisores ({', '.join(emisores)}), {vinculadas} filas vinculadas. "
            "La columna de contraseñas no se leyó."
        )

    # ------------------------------------------------------------------ PARA LAUTARO
    def importar_lautaro(self):
        wb = openpyxl.load_workbook(self.ruta_lautaro, data_only=True)
        vinculadas = 0
        for nombre_hoja in wb.sheetnames:
            clave_h = HOJAS_LAUTARO.get(clave_hoja(nombre_hoja))
            estudio = self.estudios.get(clave_h) if clave_h else None
            if estudio is None:
                self.reporte.aviso(f"PARA LAUTARO: la hoja {nombre_hoja} no corresponde a ningún estudio.")
                continue
            ws = wb[nombre_hoja]
            observacion_estudio = ""
            for r in range(4, min(ws.max_row, 200) + 1):
                nombre = _texto(ws.cell(r, 2).value)
                if not nombre:
                    continue
                emails = _texto(ws.cell(r, 10).value).replace(" - ", ", ")
                obs = _texto(ws.cell(r, 11).value)
                empresa = self._buscar_empresa(nombre, estudio)
                if empresa is None:
                    self.reporte.aviso(f"PARA LAUTARO / {nombre_hoja}: no encontré la empresa '{nombre}'.")
                    continue
                vinculadas += 1
                if estudio.es_directo:
                    grupo = self._grupo_de_empresa(empresa)
                    if emails:
                        grupo.destinatarios = emails
                    if obs:
                        grupo.observaciones = (grupo.observaciones + "\n" + obs).strip()
                    grupo.save()
                    continue
                if obs:
                    observacion_estudio = observacion_estudio or obs
                    if re.search(r"por separado", obs, re.IGNORECASE):
                        grupo = self._grupo_de_empresa(empresa)
                        if emails or estudio.emails:
                            grupo.destinatarios = emails or estudio.emails
                        grupo.observaciones = obs
                        grupo.save()
                if emails and not estudio.emails:
                    estudio.emails = emails
                    estudio.save(update_fields=["emails"])
            if not estudio.es_directo:
                grupo = self._grupo_de_estudio(estudio)
                if estudio.emails and not grupo.destinatarios:
                    grupo.destinatarios = estudio.emails
                if observacion_estudio:
                    if re.search(r"no se factura", observacion_estudio, re.IGNORECASE):
                        grupo.facturar = False
                        grupo.modo_envio = ModoEnvio.SOLO_DETALLE
                    if observacion_estudio not in grupo.observaciones:
                        grupo.observaciones = (grupo.observaciones + "\n" + observacion_estudio).strip()
                grupo.save()
        self.reporte.info(f"PARA LAUTARO: {vinculadas} empresas vinculadas con e-mails/observaciones.")

    def crear_grupos_faltantes(self):
        creados = 0
        for empresa in Empresa.objects.filter(grupo_envio__isnull=True).select_related("estudio"):
            if empresa.estudio.es_directo:
                self._grupo_de_empresa(empresa)
            else:
                self._grupo_de_estudio(empresa.estudio)
                empresa.refresh_from_db()
            creados += 1
        self.reporte.info(f"Grupos de envío: {GrupoEnvio.objects.count()} en total.")

    # ------------------------------------------------------------------ EXTRAS
    def importar_extras(self, ws_v, ws_f):
        fechas = {}
        for c in range(5, ws_v.max_column + 1):
            v = ws_v.cell(2, c).value
            if isinstance(v, datetime):
                fechas[c] = periodos.normalizar(v)
        creados = 0
        for r in range(4, min(ws_v.max_row, 200) + 1):
            cliente = _texto(ws_v.cell(r, 3).value)
            concepto = _texto(ws_v.cell(r, 4).value)
            if not cliente:
                continue
            empresa = self._buscar_empresa(cliente)
            meses_con_monto = []
            indexa = False
            for c, p in fechas.items():
                monto = _num(ws_v.cell(r, c).value)
                f = ws_f.cell(r, c).value
                if isinstance(f, str) and "(1+" in f.replace(" ", ""):
                    indexa = True
                if monto and monto > 0 and (not self.ultimo_periodo_datos or p <= self.ultimo_periodo_datos):
                    meses_con_monto.append((p, monto))
            for p, monto in meses_con_monto:
                ServicioExtra.objects.create(
                    empresa=empresa, cliente_nombre=cliente, concepto=concepto or "Servicio extra", periodo=p,
                    monto=a_decimal(monto).quantize(Decimal("0.01")), recurrente=len(meses_con_monto) > 3,
                    se_indexa=indexa, origen="EXCEL",
                )
                creados += 1
            if empresa is None:
                self.reporte.aviso(f"EXTRAS: '{cliente}' no se vinculó con ninguna empresa (queda solo el nombre).")
        self.reporte.info(f"EXTRAS: {creados} registros mensuales.")


def borrar_todo():
    """Borra los datos de negocio (para volver a migrar en desarrollo)."""
    ServicioExtra.objects.all().delete()
    HonorarioMensual.objects.all().delete()
    DotacionMensual.objects.all().delete()
    Periodo.objects.all().delete()
    Empresa.objects.all().delete()
    GrupoEnvio.objects.all().delete()
    AumentoEstudio.objects.all().delete()
    ValorModuloEstudio.objects.all().delete()
    Estudio.objects.all().delete()
    Emisor.objects.all().delete()
    ValorModulo.objects.all().delete()
    AumentoPeriodo.objects.all().delete()
    TablaModulos.objects.all().delete()
