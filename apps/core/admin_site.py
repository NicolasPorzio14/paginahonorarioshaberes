"""Panel de administración: el admin de Django organizado por tarea y con el estilo de la app."""
from django.contrib import admin
from django.contrib.admin.apps import AdminConfig
from django.urls import reverse

# (app, modelo, nombre en el panel, para qué sirve). El orden es el de pantalla.
SECCIONES = [
    {
        "clave": "clientes",
        "nombre": "Clientes",
        "descripcion": "Quiénes son, cómo se les calcula y a quién se les factura.",
        "modelos": [
            ("clientes", "Empresa", "Empresas",
             "Clientes que se liquidan: CUIT, complejidad, nómina inicial y ajuste del alta."),
            ("clientes", "Estudio", "Estudios y cuentas",
             "Estudios contables y la cuenta de directos: descuento, redondeo, F931 y criterio del 15 %."),
            ("clientes", "GrupoEnvio", "Grupos de envío",
             "A quién y cómo se mandan los honorarios, y si se factura."),
            ("clientes", "Emisor", "Emisores", "Quién factura: HABERES S.A., SOLE, CLARI."),
        ],
    },
    {
        "clave": "calculo",
        "nombre": "Parámetros del cálculo",
        "descripcion": "Los valores con los que el sistema calcula cada mes. Todos tienen fecha de vigencia.",
        "modelos": [
            ("parametros", "AumentoPeriodo", "% de aumento por período",
             "IPC del mes anterior propuesto por el sistema, o cargado a mano."),
            ("parametros", "CriterioNomina", "Criterio del 15 %",
             "Umbral sobre la nómina inicial y descuento a los empleados adicionales."),
            ("parametros", "AumentoEstudio", "Excepciones de % por estudio",
             "Cuando un estudio usa un % distinto al general en un mes."),
            ("parametros", "TablaModulos", "Tabla de módulos",
             "Módulos por empleado según cantidad y complejidad. Solo para el alta de un cliente nuevo."),
            ("parametros", "ValorModuloEstudio", "Valor módulo por estudio",
             "Se actualiza solo cada mes; se usa en el alta de clientes de ese estudio."),
            ("parametros", "ValorModulo", "Valor módulo general",
             "El de la hoja DATOS: presupuestos de clientes directos."),
            ("parametros", "IndiceIPC", "Índices IPC", "Lo que trae la API del INDEC. Solo consulta."),
        ],
    },
    {
        "clave": "mensual",
        "nombre": "Mes a mes",
        "descripcion": "Lo que se carga y se calcula en cada período. Los importes se revisan en la pantalla del período.",
        "modelos": [
            ("honorarios", "Periodo", "Períodos", "Estado de cada mes: abierto, calculado, aprobado o cerrado."),
            ("honorarios", "DotacionMensual", "Dotación (F931)", "Cantidad de empleados por empresa y período."),
            ("honorarios", "LoteF931", "Cargas de F931", "Historial de cada subida de F931. Solo consulta: se carga en la pantalla F931."),
            ("honorarios", "HonorarioMensual", "Honorarios", "Importe de cada empresa por mes, con su cálculo. Solo consulta."),
            ("honorarios", "ServicioExtra", "Servicios extra", "Asesoramiento, auditorías, anuales y otros fuera del abono."),
            ("honorarios", "Presupuesto", "Presupuestos", "Presupuestos de abono y blanqueo guardados."),
        ],
    },
    {
        "clave": "usuarios",
        "nombre": "Usuarios y permisos",
        "descripcion": "Quién entra al sistema y qué puede hacer.",
        "modelos": [
            ("auth", "User", "Usuarios", "Altas, bajas, contraseñas y permisos de cada persona."),
            ("auth", "Group", "Perfiles de permisos", "Permisos comunes a varias personas (por ejemplo, carga o aprobación)."),
        ],
    },
]


class HonorariosAdminSite(admin.AdminSite):
    site_header = "Panel de administración"
    site_title = "Honorarios"
    index_title = "Panel de administración"
    enable_nav_sidebar = False  # se navega desde la portada y las migas de pan: más ancho para las tablas

    def get_app_list(self, request, app_label=None):
        """Inicio y menú lateral agrupados por tarea; las páginas de cada app quedan como en Django."""
        if app_label:
            return super().get_app_list(request, app_label)
        disponibles = {
            (etiqueta, m["object_name"]): m
            for etiqueta, app in self._build_app_dict(request).items()
            for m in app["models"]
        }
        resultado, usados = [], set()
        for seccion in SECCIONES:
            modelos = []
            for etiqueta, objeto, nombre, descripcion in seccion["modelos"]:
                modelo = disponibles.get((etiqueta, objeto))
                if modelo:
                    modelos.append({**modelo, "name": nombre, "descripcion": descripcion})
                    usados.add((etiqueta, objeto))
            if modelos:
                resultado.append(self._seccion(seccion["clave"], seccion["nombre"], seccion["descripcion"], modelos))
        resto = [m for clave, m in disponibles.items() if clave not in usados]
        if resto:
            resultado.append(self._seccion("otros", "Otros", "", resto))
        return resultado

    @staticmethod
    def _seccion(clave, nombre, descripcion, modelos):
        return {
            "name": nombre, "app_label": clave, "app_url": f"{reverse('admin:index')}#{clave}",
            "has_module_perms": True, "models": modelos, "descripcion": descripcion,
        }


class HonorariosAdminConfig(AdminConfig):
    default_site = "apps.core.admin_site.HonorariosAdminSite"
