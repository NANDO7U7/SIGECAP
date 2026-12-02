# Incorporar las facultades UGB en una instalación existente

El comando `cargar_facultades_ugb` revisa el catálogo de facultades de la
instalación. Usa la base configurada para ese entorno. La cuenta con acceso
al servidor o a la computadora de SIGECAP debe ejecutar la carga.

1. Desde la raíz de la instalación local de Windows, previsualiza la carga.
   Este comando consulta el catálogo sin registrar facultades.

   ```powershell
   .\.venv\Scripts\python.exe sigecap\manage.py cargar_facultades_ugb --settings=sigecap.local_settings
   ```

   En una instalación administrada, usa el Python y el módulo de configuración
   habituales de esa instalación.
2. Revisa qué nombres faltan, los estados de los registros equivalentes y
   cualquier aviso de nombres similares o duplicados históricos. Confirma con
   el responsable del catálogo los códigos institucionales de las faltantes
   y realiza un respaldo antes de aplicar.
3. Ejecuta el mismo comando con `--aplicar` y un argumento
   `--codigo "Nombre completo de la facultad" "CÓDIGO CONFIRMADO"` por cada
   facultad faltante. Por ejemplo, si la única faltante fuera Postgrado,
   sustituye `CÓDIGO CONFIRMADO` por su valor oficial antes de ejecutar:

   ```powershell
   .\.venv\Scripts\python.exe sigecap\manage.py cargar_facultades_ugb --settings=sigecap.local_settings --aplicar --codigo "Facultad de Postgrado" "CÓDIGO CONFIRMADO"
   ```

4. Vuelve a ejecutar la vista previa y revisa el catálogo. Si una facultad
   equivalente ya existía inactiva, un administrador con permiso de edición
   puede activarla desde el catálogo tras revisar su estado.

La carga ignora diferencias de mayúsculas y espacios al comparar nombres.
Cada facultad faltante se registra con el nombre exacto de la lista y queda
activa. La carga completa se cancela si falta un código o si alguno de los
códigos que se van a usar entra en conflicto. SQLite y PostgreSQL serializan
las ejecuciones de la carga antes de comprobar qué nombres existen.

Los avisos por similitud sirven para una revisión administrativa. Los nombres
parecidos se conservan como registros distintos y los duplicados existentes
se reportan sin fusionarlos. Los permisos de la aplicación siguen aplicándose
al catálogo. El comando no requiere migraciones.

Los formularios de registro y edición de docentes y los filtros del padrón,
la matriz y el catálogo clásico de capacitaciones usan las facultades
activas. Los reportes como el Excel PIF incluyen la facultad cuando está
asociada a la capacitación. Cargar el catálogo deja disponibles las opciones
y conserva las asociaciones existentes. Para presentar disponibilidad por
sede se necesitarían datos institucionales confirmados y una relación
específica entre facultad y sede.

## Propuesta de códigos internos para las seis facultades pendientes

Los códigos de este bloque son provisionales y están pendientes de
autorización. Desde la raíz de la instalación Windows, prepara los argumentos
y ejecuta solo la vista previa.

```powershell
$argumentosFacultades = @(
    'sigecap\manage.py', 'cargar_facultades_ugb', '--settings=sigecap.local_settings',
    '--codigo', 'Facultad de Ciencias Empresariales', 'UGB-EMP',
    '--codigo', 'Facultad de Ciencias y Humanidades', 'UGB-HUM',
    '--codigo', 'Facultad de Ciencias de la Salud', 'UGB-SAL',
    '--codigo', 'Facultad de Derecho y Relaciones Internacionales', 'UGB-DER',
    '--codigo', 'Facultad de Ingeniería y Arquitectura', 'UGB-ING',
    '--codigo', 'Facultad de Postgrado', 'UGB-POS'
)
& .\.venv\Scripts\python.exe -X utf8 @argumentosFacultades
```

Verifica que la vista previa indique seis faltantes y que Facultad de Ciencia
y Tecnología aparezca activa con código `FACU`. La lista de argumentos
omite esa facultad y la carga conserva su registro y sus relaciones.

Tras la autorización expresa de los seis códigos y con el respaldo de la
instalación de destino preparado, aplica y vuelve a consultar en la misma
sesión de PowerShell.

```powershell
& .\.venv\Scripts\python.exe -X utf8 @argumentosFacultades --aplicar
if ($LASTEXITCODE -ne 0) { throw 'La carga de facultades falló.' }
& .\.venv\Scripts\python.exe -X utf8 @argumentosFacultades
```

La revisión posterior debe indicar cero faltantes. El comando comprueba
los conflictos de código en la base de destino dentro de la transacción de
carga. Los importadores heredados de Excel PIF y de matriz docente buscan o
crean facultades mediante códigos derivados de sus nombres. Antes de usar
esos importadores con las nuevas facultades, revisa esa lógica para evitar
asociaciones incorrectas o registros duplicados.
