# Incorporar áreas de formación del PIF

El comando `cargar_areas_pif` incorpora las seis áreas propuestas. Conserva
`PIF-VIR` y las capacitaciones asociadas. Usa la base configurada para la
instalación donde se ejecuta.

| Código | Área |
| --- | --- |
| PIF-PED | Pedagogía y Didáctica Universitaria |
| PIF-EVA | Evaluación de los Aprendizajes |
| PIF-INV | Investigación e Innovación Educativa |
| PIF-CUR | Diseño y Actualización Curricular |
| PIF-INC | Educación Inclusiva y Atención a la Diversidad |
| PIF-LID | Liderazgo y Gestión Académica |

## Vista previa

Desde la raíz de la instalación Windows, ejecuta:

```powershell
.\.venv\Scripts\python.exe -X utf8 sigecap\manage.py cargar_areas_pif --settings=sigecap.local_settings
```

La vista previa consulta el catálogo y muestra qué áreas faltan, cuáles
ya existen y qué nombres o códigos están en conflicto. Si hay un conflicto,
revisa el registro existente con el responsable del catálogo. Por ejemplo,
las instalaciones que ejecutaron la semilla UGB pueden tener `PIF-PED` o
`PIF-INV` con nombres anteriores. La carga se detiene ante esas diferencias.

## Aplicación con autorización

Con autorización para modificar la base de destino y tras revisar la vista
previa, ejecuta:

```powershell
.\.venv\Scripts\python.exe -X utf8 sigecap\manage.py cargar_areas_pif --settings=sigecap.local_settings --aplicar
```

En una instalación administrada, usa el Python y los ajustes habituales de
esa instalación. La carga comprueba códigos y nombres dentro de una
transacción, ignorando diferencias de mayúsculas y espacios. Crea las áreas
faltantes como activas y deja las existentes en su estado previo.

Repite la vista previa para confirmar que quedan cero faltantes. Comprueba
que las opciones aparecen en el formulario de capacitaciones, la consola
PIF y los filtros del listado clásico y del calendario. Las áreas se
administran con los permisos actuales del catálogo. Este cambio no requiere
migraciones.
