# Aprobación de horas en Fichas de Cursos

La ficha muestra las horas programadas del curso, las horas completadas de
cada participante y las horas acreditadas. Una matrícula, un registro QR,
el cierre del curso y una importación registran datos de formación sin
acreditar horas.

## Flujo de revisión

1. Abre una ficha de curso y busca **Participantes y aprobación de horas**.
   Busca por nombre o código y filtra por facultad, estado o pendientes.
2. Abre la fila del participante. El formulario **¿Aprobó la formación?**
   reúne el resultado, la nota (0 a 100), las horas completadas y las horas
   acreditadas. Marca una de tres opciones y pulsa **Guardar**:
   - **Aprobó:** acredita las horas acreditadas escritas o, si se dejan
     vacías, todas las completadas. Deben ser más de 0 y no pasar de las
     completadas ni de las programadas.
   - **No aprobó:** pide el motivo y deja 0 horas acreditadas. Conserva
     las horas completadas y la nota.
   - **Pendiente:** para quien todavía no termina las horas. Guarda las
     horas que lleva y la nota, no acredita nada y la fila queda como
     **Pendiente de aprobación**. Si no se escriben horas completadas, se
     conservan las que tenía (o 0).
3. Para acreditar a varias personas pendientes a la vez, marca las filas
   elegibles y revisa el total de horas en la barra de acciones antes de
   confirmar. Cambiar los filtros limpia la selección. Si una fila cambió
   desde que abriste la ficha o ya no está pendiente, la operación completa
   se cancela.
4. Cambiar un resultado ya guardado (Aprobó o No aprobó, o una
   acreditación histórica) pide un motivo, también para volverlo a
   Pendiente. **Más opciones → Historial de cambios** muestra la fecha, el
   administrador, los valores anteriores y nuevos y el motivo de cada
   cambio.

## Dónde se ven las horas

La lista de **Docentes** (`/personas/`) muestra en cada fila las horas
acreditadas («X h acreditadas») y debajo las horas hechas, el número de
capacitaciones y cuántas están finalizadas. Las horas acreditadas solo
cuentan resultados con **Aprobó** (o acreditaciones históricas), así que un
docente con todo pendiente sale con 0 h acreditadas. Las horas hechas son
las completadas aunque no estén aprobadas; una acreditación histórica, que
no tiene horas completadas registradas, cuenta con sus horas acreditadas.
Las inscripciones retiradas no cuentan en horas hechas ni en finalizadas.

El superusuario mantiene el acceso. Para un administrador delegado, el
permiso específico es `capacitaciones.aprobar_horas`. La migración registra
el permiso y deja las asignaciones de usuarios y grupos tal como estaban.

Retirar una inscripción sin revisión conserva la fila y la marca como
retirada. Las inscripciones históricas o con revisión quedan protegidas.
La edición PIF conserva las inscripciones existentes. Usa la ficha para
retirarlas. Si hay horas completadas o acreditadas por encima de una nueva
duración, el cambio de duración queda bloqueado. Un curso con horas
acreditadas conserva su año de atribución.

## Historial y despliegue posterior

La migración `capacitaciones.0004_revision_horas_participacion` agrega datos
de revisión y deja el estado de revisión en blanco para las filas antiguas.
Las horas que ya contaban se muestran como **Acreditación histórica**.
Las fechas y los responsables de aprobación históricos quedan sin registrar.
Los nuevos registros empiezan con cero horas acreditadas. La meta anual
individual sigue usando el año de inicio de la capacitación. El porcentaje
de competencias de la matriz se calcula de forma independiente.

Después de recibir autorización para migrar una instalación existente:

1. Detén SIGECAP y cualquier proceso que pueda escribir en la base.
   Conserva la versión de aplicación anterior, la configuración local,
   los archivos adjuntos y un respaldo de la base de destino. En SQLite,
   usa la API de respaldo de SQLite si hay archivos de diario o WAL.
   Para una copia directa del archivo, verifica que todos los procesos
   hayan cerrado la base y que no queden archivos de diario o WAL.
   Guarda el respaldo fuera de la carpeta de instalación y verifica su
   integridad y su restauración en otra ubicación. Anota el número de
   participaciones históricas, sus horas y las inscripciones de cero horas.
2. Confirma la configuración y la base de destino. En una instalación
   Windows con el perfil local de SQLite, ejecuta desde la raíz:

   ```powershell
   Set-Location .\sigecap
   ..\.venv\Scripts\python.exe -X utf8 manage.py shell --settings=sigecap.local_settings -c "from django.conf import settings; from pathlib import Path; db = settings.DATABASES['default']; assert db['ENGINE'] == 'django.db.backends.sqlite3'; print(Path(db['NAME']).resolve(strict=True))"
   ..\.venv\Scripts\python.exe -X utf8 manage.py migrate --plan --settings=sigecap.local_settings
   ```

   Comprueba que la ruta sea la del archivo respaldado. En la base SQLite
   revisada, la única migración pendiente es
   `0004_revision_horas_participacion`. Si el plan muestra otras
   operaciones, revísalas antes de continuar. Aplica la migración de horas:

   ```powershell
   ..\.venv\Scripts\python.exe -X utf8 manage.py migrate capacitaciones 0004_revision_horas_participacion --settings=sigecap.local_settings
   ..\.venv\Scripts\python.exe -X utf8 manage.py migrate --plan --settings=sigecap.local_settings
   ```

   En un despliegue administrado, usa el intérprete, el módulo de ajustes y
   la base verificados para ese despliegue.
3. Revisa el esquema y la integridad de SQLite. La base revisada debe
   conservar 8 acreditaciones históricas, 240 horas y una inscripción con
   cero horas, junto con las asignaciones de permisos originales. Comprueba
   la ficha y los reportes antes de habilitar el acceso. Inicia Windows con
   `iniciar.bat` desde la raíz de la instalación. Las instalaciones
   nuevas usan `instalar.bat`, que aplica las migraciones tras confirmar la
   creación de la base. Una base existente con migraciones pendientes
   requiere el procedimiento administrado de este documento.
4. Si la verificación falla, mantén SIGECAP detenido. Aparta la base
   migrada y sus posibles archivos de diario para diagnóstico. Restaura
   el respaldo verificado junto con la versión y configuración anteriores.
   Comprueba la integridad, los totales y el acceso antes de reabrir. Si
   ya hubo nuevas decisiones después de la reapertura, conserva la base
   migrada y revisa esas decisiones antes de restaurar, pues el respaldo
   no las contiene.

El despliegue de esta migración se realiza por separado de las cargas de
facultades y áreas formativas. La última vista previa en una copia de la
base de destino devolvió cero registros faltantes en ambos catálogos.
