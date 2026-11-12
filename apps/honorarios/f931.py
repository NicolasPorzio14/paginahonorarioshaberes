"""Lectura de F931 (PDF de "Declaración en línea" de ARCA) y carga de la dotación.

De cada F931 se toman solo CUIT, período, empleados en nómina y número de rectificativa.
El resto del formulario (remuneraciones, aportes) no se lee ni se guarda.

Reglas de carga (acordadas con HABERES):
  - Cada carga suma: nunca borra ni pone en cero lo cargado en lotes anteriores.
  - CUIT + mes sin cantidad previa -> se carga.
  - Misma cantidad que la ya cargada -> se registra el F931 como fuente, sin cambios.
  - Cantidad distinta a la ya cargada -> queda pendiente para que una persona confirme.
  - CUIT que no está en ninguna empresa, o en más de una -> queda pendiente para asignar.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date

from django.db import transaction

from apps.clientes.models import Empresa
from apps.core import periodos

from .models import DotacionMensual, F931Pendiente, FuenteDotacion, LoteF931, MotivoPendiente

MAX_ARCHIVOS_ZIP = 500
MAX_BYTES_PDF = 15 * 1024 * 1024
MAX_BYTES_ZIP_DESCOMPRIMIDO = 300 * 1024 * 1024


class ErrorF931(Exception):
    pass


@dataclass
class DatosF931:
    cuit: str
    periodo: date
    empleados: int
    rectificativa: int | None
    razon_social: str = ""


def solo_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto or "")


def cuit_valido(cuit: str) -> bool:
    """Dígito verificador de CUIT (módulo 11)."""
    if len(cuit) != 11 or not cuit.isdigit():
        return False
    pesos = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)
    resto = 11 - sum(int(d) * p for d, p in zip(cuit[:10], pesos)) % 11
    verificador = {11: 0, 10: 9}.get(resto, resto)
    return verificador == int(cuit[10])


def formato_cuit(cuit: str) -> str:
    return f"{cuit[:2]}-{cuit[2:10]}-{cuit[10:]}" if len(cuit) == 11 else cuit


def texto_de_pdf(contenido: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        lector = PdfReader(io.BytesIO(contenido))
        return "\n".join(pagina.extract_text() or "" for pagina in lector.pages[:5])
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise ErrorF931(f"No se pudo leer el PDF ({exc}).") from exc


def interpretar_texto(texto: str) -> DatosF931:
    """Busca los datos por las etiquetas del formulario 931."""
    m_cuit = re.search(r"C\.U\.I\.T\.\s*(\d{2}-?\d{8}-?\d)", texto) or re.search(r"CUIT:?\s*(\d{2}-\d{8}-\d)", texto)
    m_empleados = re.search(r"Empleados en n.mina:\s*(\d+)", texto)
    m_periodo = (
        re.search(r"Mes\s*-\s*A.o[^\n]*\n\s*(0[1-9]|1[0-2])/(20\d{2})", texto)
        or re.search(r"\b(0[1-9]|1[0-2])/(20\d{2})\b", texto)
    )
    m_rect = re.search(r"Rect\.\s*\(1/9\):\s*(\d)", texto)
    m_razon = re.search(r"Contribuyente:\s*([^\n]+)", texto)
    if not ("931" in texto and m_cuit and m_empleados and m_periodo):
        faltan = [n for n, m in (("CUIT", m_cuit), ("empleados en nómina", m_empleados), ("período", m_periodo)) if not m]
        raise ErrorF931("No parece un F931 o no se encontró: " + ", ".join(faltan or ["el formulario 931"]) + ".")
    cuit = solo_digitos(m_cuit.group(1))
    if not cuit_valido(cuit):
        raise ErrorF931(f"El CUIT leído ({formato_cuit(cuit)}) no es válido.")
    return DatosF931(
        cuit=cuit,
        periodo=date(int(m_periodo.group(2)), int(m_periodo.group(1)), 1),
        empleados=int(m_empleados.group(1)),
        rectificativa=int(m_rect.group(1)) if m_rect else None,
        razon_social=m_razon.group(1).strip()[:200] if m_razon else "",
    )


def leer_pdf(contenido: bytes) -> DatosF931:
    if len(contenido) > MAX_BYTES_PDF:
        raise ErrorF931("El PDF es demasiado grande para ser un F931.")
    return interpretar_texto(texto_de_pdf(contenido))


def archivos_de_subida(nombre: str, contenido: bytes) -> list[tuple[str, bytes]]:
    """Un PDF -> [(nombre, bytes)]; un .zip -> los PDF que contiene (se lee en memoria, sin extraer al disco)."""
    if nombre.lower().endswith(".pdf"):
        return [(nombre, contenido)]
    if not nombre.lower().endswith(".zip"):
        raise ErrorF931(f"{nombre}: solo se aceptan archivos .pdf o .zip.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile as exc:
        raise ErrorF931(f"{nombre}: el .zip está dañado.") from exc
    pdfs = [i for i in zf.infolist() if not i.is_dir() and i.filename.lower().endswith(".pdf")
            and not i.filename.split("/")[-1].startswith(("._", "~"))]
    if len(pdfs) > MAX_ARCHIVOS_ZIP:
        raise ErrorF931(f"{nombre}: tiene más de {MAX_ARCHIVOS_ZIP} PDF.")
    if sum(i.file_size for i in pdfs) > MAX_BYTES_ZIP_DESCOMPRIMIDO:
        raise ErrorF931(f"{nombre}: el contenido descomprimido es demasiado grande.")
    resultado = []
    for info in pdfs:
        if info.file_size > MAX_BYTES_PDF:
            resultado.append((info.filename, b""))  # se informa como error al leerlo
            continue
        resultado.append((info.filename, zf.read(info)))
    if not resultado:
        raise ErrorF931(f"{nombre}: el .zip no tiene archivos PDF.")
    return resultado


# --- Carga en la base ----------------------------------------------------------------

@dataclass
class ResultadoArchivo:
    archivo: str
    estado: str  # CARGADO | SIN_CAMBIOS | PENDIENTE | ERROR
    mensaje: str
    datos: DatosF931 | None = None
    empresa: Empresa | None = None


@dataclass
class ResultadoCarga:
    lote: LoteF931 | None = None
    archivos: list[ResultadoArchivo] = field(default_factory=list)

    def contar(self, estado: str) -> int:
        return sum(1 for a in self.archivos if a.estado == estado)

    @property
    def periodos(self) -> list[date]:
        return sorted({a.datos.periodo for a in self.archivos if a.datos})


def _guardar_dotacion(empresa: Empresa, datos: DatosF931, archivo: str, lote: LoteF931, usuario) -> DotacionMensual:
    dotacion, _ = DotacionMensual.objects.update_or_create(
        empresa=empresa, periodo=datos.periodo,
        defaults={
            "cantidad": datos.empleados, "fuente": FuenteDotacion.F931, "archivo": archivo[:255],
            "rectificativa": datos.rectificativa, "lote": lote, "modificado_por": usuario,
        },
    )
    if not empresa.cuit:
        empresa.cuit = datos.cuit
        empresa.save(update_fields=["cuit", "modificado"])
    return dotacion


def _pendiente(lote, archivo, datos, motivo, usuario, empresa=None, cantidad_actual=None) -> F931Pendiente:
    return F931Pendiente.objects.create(
        lote=lote, archivo=archivo[:255], cuit=datos.cuit, razon_social=datos.razon_social, periodo=datos.periodo,
        cantidad=datos.empleados, rectificativa=datos.rectificativa, motivo=motivo, empresa=empresa,
        cantidad_actual=cantidad_actual, modificado_por=usuario,
    )


def cargar_en_empresa(empresa: Empresa, datos: DatosF931, archivo: str, lote: LoteF931, usuario) -> ResultadoArchivo:
    """Aplica las reglas de carga para un F931 ya asociado a una empresa."""
    etiqueta = f"{empresa} · F931 {periodos.corto(datos.periodo)}"
    existente = DotacionMensual.objects.filter(empresa=empresa, periodo=datos.periodo).first()
    if existente is not None and existente.cantidad != datos.empleados:
        _pendiente(lote, archivo, datos, MotivoPendiente.CONFLICTO, usuario, empresa=empresa,
                   cantidad_actual=existente.cantidad)
        return ResultadoArchivo(
            archivo, "PENDIENTE",
            f"{etiqueta}: ya tenía {existente.cantidad} empleados y este F931 dice {datos.empleados}. Confirmá cuál vale.",
            datos, empresa,
        )
    _guardar_dotacion(empresa, datos, archivo, lote, usuario)
    if existente is not None:
        return ResultadoArchivo(archivo, "SIN_CAMBIOS", f"{etiqueta}: {datos.empleados} empleados (ya estaba cargado).",
                                datos, empresa)
    return ResultadoArchivo(archivo, "CARGADO", f"{etiqueta}: {datos.empleados} empleados.", datos, empresa)


@transaction.atomic
def procesar_subidas(subidas: list[tuple[str, bytes]], usuario=None, empresa: Empresa | None = None,
                     periodo_esperado: date | None = None) -> ResultadoCarga:
    """Carga una o varias subidas (PDF o .zip).

    Con `empresa`, es la carga individual: el CUIT del F931 tiene que coincidir con el de la empresa
    (si la empresa no tenía CUIT, se le guarda). Con `periodo_esperado`, se rechaza un F931 de otro mes.
    """
    resultado = ResultadoCarga()
    archivos: list[tuple[str, bytes]] = []
    for nombre, contenido in subidas:
        try:
            archivos.extend(archivos_de_subida(nombre, contenido))
        except ErrorF931 as exc:
            resultado.archivos.append(ResultadoArchivo(nombre, "ERROR", str(exc)))
    nombre_lote = ", ".join(n for n, _ in subidas)[:255] or "Carga de F931"
    resultado.lote = LoteF931.objects.create(nombre=nombre_lote, archivos=len(archivos), modificado_por=usuario)

    for archivo, contenido in archivos:
        try:
            datos = leer_pdf(contenido) if contenido else None
            if datos is None:
                raise ErrorF931("Archivo vacío o demasiado grande.")
        except ErrorF931 as exc:
            resultado.archivos.append(ResultadoArchivo(archivo, "ERROR", str(exc)))
            continue
        if periodo_esperado and datos.periodo != periodo_esperado:
            resultado.archivos.append(ResultadoArchivo(
                archivo, "ERROR",
                f"Es el F931 de {periodos.corto(datos.periodo)}; para este honorario corresponde el de "
                f"{periodos.corto(periodo_esperado)}.", datos,
            ))
            continue

        if empresa is not None:
            if empresa.cuit and solo_digitos(empresa.cuit) != datos.cuit:
                resultado.archivos.append(ResultadoArchivo(
                    archivo, "ERROR",
                    f"El F931 es del CUIT {formato_cuit(datos.cuit)} ({datos.razon_social}) y {empresa} tiene "
                    f"{formato_cuit(solo_digitos(empresa.cuit))}.", datos, empresa,
                ))
                continue
            resultado.archivos.append(cargar_en_empresa(empresa, datos, archivo, resultado.lote, usuario))
            continue

        candidatas = list(Empresa.objects.filter(cuit=datos.cuit).select_related("estudio"))
        if len(candidatas) == 1:
            resultado.archivos.append(cargar_en_empresa(candidatas[0], datos, archivo, resultado.lote, usuario))
        elif not candidatas:
            _pendiente(resultado.lote, archivo, datos, MotivoPendiente.CUIT_DESCONOCIDO, usuario)
            resultado.archivos.append(ResultadoArchivo(
                archivo, "PENDIENTE",
                f"CUIT {formato_cuit(datos.cuit)} ({datos.razon_social or 'sin razón social'}) no está cargado en "
                f"ninguna empresa: asignalo a mano.", datos,
            ))
        else:
            _pendiente(resultado.lote, archivo, datos, MotivoPendiente.VARIAS_EMPRESAS, usuario)
            resultado.archivos.append(ResultadoArchivo(
                archivo, "PENDIENTE",
                f"CUIT {formato_cuit(datos.cuit)} está en {len(candidatas)} empresas "
                f"({', '.join(f'{e} ({e.estudio})' for e in candidatas)}): elegí cuál.", datos,
            ))

    resultado.lote.resumen = {
        estado: resultado.contar(estado) for estado in ("CARGADO", "SIN_CAMBIOS", "PENDIENTE", "ERROR")
    }
    resultado.lote.save(update_fields=["resumen"])
    return resultado


@transaction.atomic
def resolver_pendiente(pendiente: F931Pendiente, accion: str, usuario=None, empresa: Empresa | None = None) -> str:
    """accion: ASIGNAR (con empresa), REEMPLAZAR, MANTENER o DESCARTAR. Devuelve un mensaje para la persona."""
    if pendiente.resuelto:
        return "Ese F931 ya estaba resuelto."
    datos = DatosF931(pendiente.cuit, pendiente.periodo, pendiente.cantidad, pendiente.rectificativa,
                      pendiente.razon_social)
    if accion == "ASIGNAR":
        if empresa is None:
            raise ErrorF931("Elegí la empresa.")
        if empresa.cuit and solo_digitos(empresa.cuit) != pendiente.cuit:
            raise ErrorF931(f"{empresa} tiene otro CUIT ({formato_cuit(solo_digitos(empresa.cuit))}).")
        pendiente.resuelto, pendiente.resolucion = True, f"Asignado a {empresa}"
        pendiente.empresa = empresa
        pendiente.save()
        r = cargar_en_empresa(empresa, datos, pendiente.archivo, pendiente.lote, usuario)
        return r.mensaje
    if accion == "REEMPLAZAR":
        _guardar_dotacion(pendiente.empresa, datos, pendiente.archivo, pendiente.lote, usuario)
        pendiente.resuelto, pendiente.resolucion = True, f"Reemplazado: {pendiente.cantidad_actual} → {pendiente.cantidad}"
        pendiente.save()
        return f"{pendiente.empresa}: dotación {periodos.corto(pendiente.periodo)} = {pendiente.cantidad} empleados."
    if accion in ("MANTENER", "DESCARTAR"):
        pendiente.resuelto = True
        pendiente.resolucion = "Se mantuvo la cantidad anterior" if accion == "MANTENER" else "Descartado"
        pendiente.save()
        return f"{pendiente.archivo}: {pendiente.resolucion.lower()}."
    raise ErrorF931("Acción desconocida.")
