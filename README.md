# Sistema de Honorarios

Aplicación interna para calcular los honorarios mensuales por cliente con la metodología de la empresa
(tabla de módulos + valor unitario indexado por IPC). Reemplaza al Excel `HONORARIOS 2026.xlsx`.

Stack: Python 3.11, Django 5.2. SQLite en desarrollo; PostgreSQL en el servidor vía `DATABASE_URL`.

## Puesta en marcha

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
copy .env.example .env          # completar DJANGO_SECRET_KEY
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py importar_excel --honorarios "HONORARIOS 2026.xlsx" --lautaro "PARA LAUTARO.xlsx"
.\.venv\Scripts\python.exe manage.py actualizar_ipc --desde 2023-06
.\.venv\Scripts\python.exe manage.py runserver
```

> En esta PC el antivirus Avast inspecciona HTTPS y pip falla con `CERTIFICATE_VERIFY_FAILED`.
> Solución: pasarle a pip un PEM con la raíz de Avast (`pip install --cert <pem> ...`). La app usa
> `truststore` (almacén de certificados de Windows), así que la consulta del IPC funciona sin cambios.

## Despliegue en Render (entorno de prueba)

El repositorio no incluye datos: los Excel, Word, PDF y la base local están en `.gitignore`.
Los datos se cargan una sola vez desde la PC, apuntando a la base del servidor.

**Base de datos.** En el plan gratis de Render el disco se borra en cada deploy y cada vez que el servicio
se reinicia (se duerme tras unos minutos sin uso), así que una base SQLite perdería lo que carguen los
clientes. Para el entorno de prueba se usa PostgreSQL gratis (por ejemplo, Neon) vía `DATABASE_URL`;
el código no cambia.

1. Crear la base PostgreSQL y copiar su URL de conexión (`postgresql://...`).
2. En Render: **New + → Blueprint**, elegir este repositorio (usa `render.yaml`) y completar
   `DATABASE_URL`, `DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_PASSWORD` y `DJANGO_SUPERUSER_EMAIL`.
   El build (`build.sh`) instala, junta los estáticos, migra y crea el administrador.
3. Cargar los datos desde la PC, con el Excel local y la URL de la base del servidor:
   ```powershell
   $env:DATABASE_URL = "postgresql://..."   # la misma URL que en Render
   .\.venv\Scripts\python.exe manage.py migrate
   .\.venv\Scripts\python.exe manage.py importar_excel --honorarios "HONORARIOS 2026.xlsx" --lautaro "PARA LAUTARO.xlsx"
   .\.venv\Scripts\python.exe manage.py actualizar_ipc --desde 2023-06
   Remove-Item Env:DATABASE_URL            # volver a la base local
   ```
4. Crear un usuario para cada persona desde el Panel de administración → Usuarios.

Variables de entorno: `DJANGO_SECRET_KEY` (Render la genera), `DJANGO_DEBUG=0`, `DATABASE_URL`,
`DJANGO_SUPERUSER_*`. Con `DJANGO_DEBUG=0` la app no arranca si falta la clave secreta.

## Comandos

| Comando | Qué hace |
|---|---|
| `importar_excel [--reemplazar]` | Migra el Excel (DATOS, hojas de estudios, FACTURACIÓN sin contraseñas, PARA LAUTARO, EXTRAS). Deja el reporte en `reportes/importacion_excel.txt`. |
| `validar_contra_excel [--desde YYYY-MM]` | Recalcula con el motor cada mes migrado y lo compara con el Excel. Detalle en `reportes/validacion_motor.csv`. |
| `actualizar_ipc [--desde YYYY-MM]` | Trae el IPC de la API de datos.gob.ar y propone el % de cada período. |
| `calcular_periodo YYYY-MM` | Calcula un período (lo mismo que el botón *Calcular*). |

## Reglas de cálculo

Metodología confirmada por HABERES (noviembre 2026):

- **% del período M** = variación del IPC (INDEC) de **M-1**, redondeada a 1 decimal. Editable; se pueden
  cargar excepciones por estudio.
- **Dotación**: el honorario de M usa la cantidad de empleados del **F931 de M-1**, salvo los estudios
  marcados con "usa el F931 del mismo mes" (Gutiérrez), que usan el de M.
- **Todos los meses**: `honorario anterior / Q anterior × (1 + %) × Q actual`. La tabla ya no se usa mes a mes.
- **Criterio de variación de nómina** (vigente desde octubre 2026, activable por estudio): si Q supera la
  **nómina inicial** (empleados del mes de alta) en **más de 15 %**, los empleados de la nómina inicial
  mantienen el valor por empleado actualizado y **todos** los adicionales llevan −15 %. Los valores por
  empleado se redondean a centavos y el total con la regla del cliente. Umbral y descuento en Parámetros.
- **Alta de un cliente nuevo**: valor de arranque por tabla,
  `módulos por empleado (Q, complejidad) × Q × valor módulo del estudio × (1 + ajuste) × (1 − descuento de arranque)`;
  directores 11 módulos por persona, casas particulares 8. La cantidad de ese mes queda como nómina inicial.
- **Reingreso** (sin empleados el mes anterior): el último valor por empleado, actualizado con los % de cada
  mes intermedio. En clientes de estudios se marca para revisar (se toma un valor similar).
- La persona puede reemplazar cualquier importe por uno **manual** (con motivo).
- **Trimestral** (Lomazzi, Ana Maugeri, PYL): en enero, abril, julio y octubre se aplica la **suma** de los
  % de los tres meses anteriores. PYL además mantiene el importe en los meses sin ajuste aunque cambie la dotación.
- **Descuento de estudio**: incluido en el valor de arranque (Martínez, Vicente, PYL, Lomazzi, Ana) o sobre
  el total del estudio (Castaños, Gutiérrez). Para modificarlo o quitarlo se agrega en el estudio un **cambio de
  descuento** con el mes desde el que rige: los meses anteriores conservan el que tenían y no se admite un cambio
  que alcance meses cerrados o enviados. No se da de baja solo.
- **Redondeo**: por estudio y, si hace falta, por empresa (hacia arriba al peso, a la centena, etc.).
- Todos los parámetros tienen vigencia: una tabla de módulos nueva no altera los períodos anteriores.

## F931 y liquidación por cliente

- **Carga masiva** (menú F931): uno o varios PDF de "Declaración en línea" o un `.zip`. Se lee CUIT, mes,
  empleados en nómina y rectificativa, y se asocia a la empresa por CUIT. Cada carga suma: no borra ni pisa lo
  anterior. Si ya había otra cantidad para ese CUIT y mes, queda pendiente para confirmar (usar la nueva o
  mantener la anterior). Un CUIT desconocido queda pendiente para asignarlo a una empresa (se sugiere por nombre)
  y el CUIT queda guardado.
- **Carga individual**: en la fila del período ("Cargar F931 y calcular": controla CUIT y mes y calcula ese
  cliente) o en la ficha de la empresa.
- **Estado por cliente**: Sin F931 → Con F931 → Calculado → Aprobado → Enviado. En el período se seleccionan
  clientes (uno, un estudio o todos) y se calculan, aprueban, vuelven a calculado o se marcan como enviados.
  Los aprobados y enviados no se recalculan. Los clientes sin F931 no se calculan salvo que se los seleccione
  (se usa la cantidad del mes anterior, con aviso). El cierre del período es opcional.

## Panel de administración

Botón **Panel de administración** arriba a la derecha (solo usuarios staff). Es el admin de Django con la
estética de la app (`templates/admin/`, `static/admin-tema.css`) y organizado por tarea en
`apps/core/admin_site.py` (Clientes · Parámetros del cálculo · Mes a mes · Usuarios y permisos).
Los porcentajes se cargan en % (`20` = 20 %) y se guardan como fracción. Los honorarios y los índices IPC
son de solo consulta: los importes se revisan y corrigen en la pantalla del período.

## Estructura

```
apps/
  core/         períodos, redondeo estilo Excel, filtros de formato, inicio
  clientes/     Emisor, Estudio, GrupoEnvio, Empresa
  parametros/   tabla de módulos, IPC, % por período, valores módulo; ipc.py (API)
  honorarios/   Periodo, DotacionMensual, HonorarioMensual, extras, presupuestos
    motor/      calculo.py (fórmulas puras) y servicio.py (cálculo de un período)
  migracion/    importador del Excel
templates/, static/   pantallas (Django templates + CSS propio)
tests/        pytest (RUN_EXCEL_TESTS=1 para la migración completa)
```

## Seguridad

- Los `.xlsx`, `.docx`, `.zip` y `.pdf` están en `.gitignore`: tienen datos de clientes.
- La hoja FACTURACIÓN del Excel tiene claves fiscales en texto plano: **no se migran**. Conviene
  cambiarlas y borrarlas del Excel. La facturación electrónica (fase posterior) usará el certificado
  del web service de ARCA.
