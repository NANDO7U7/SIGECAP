---
name: sigecap-migraciones-y-codigos
description: Reglas para modelos, migraciones y códigos institucionales (CAP-AAAA-NNN, DOC-NNNN) en SIGECAP. Úsala al cambiar un modelo, crear una migración de esquema o de datos, o generar códigos secuenciales.
---

# Migraciones y códigos en SIGECAP

## Códigos institucionales
- **Nunca** uses `Modelo.objects.count() + 1` ni «máximo + 1» en una vista: se repite al borrar
  registros y bajo concurrencia.
- Usa `apps/core/codigos.py`:
  - `siguiente_codigo_capacitacion(anio)`: consume el contador. Llámalo dentro de `transaction.atomic()`.
  - `previsualizar_codigo_capacitacion(anio)`: solo para mostrar el código en un formulario; **no consume**.
  - `siguiente_codigo_persona()` y `anio_desde_fecha(fecha)`.
- El contador (`ContadorCodigo`) usa `select_for_update`. Su prueba real de concurrencia está en
  `apps/core/tests_codigos_postgres.py` y solo corre en el CI con PostgreSQL.
- `CapacitacionForm` excluye `codigo`: el código lo asigna el servicio al guardar. Nunca lo leas del POST.

## Crear una migración

Ejecuta los comandos Django desde `sigecap/`, en un worktree con una base local desechable.
Verifica la base antes de aplicar o revertir migraciones. Las rutas `apps/` en esta skill son
relativas a `sigecap/`.

```bash
python manage.py makemigrations <app> --settings=sigecap.local_settings
python manage.py sqlmigrate <app> <numero> --settings=sigecap.local_settings   # revisa el SQL
python manage.py migrate --settings=sigecap.local_settings
python manage.py migrate <app> <anterior> --settings=sigecap.local_settings    # prueba la vuelta atrás
python manage.py migrate --settings=sigecap.local_settings
```
- **Antes de crearla**, haz `git fetch origin` y luego `git log origin/nando -- sigecap/apps/<app>/migrations/` desde la raíz
  para ver la última migración publicada. Si otra rama abierta también crea una migración en la misma
  app, coordinad la numeración: la segunda debe depender de la primera. Si no se coordina, hará falta
  una migración de merge.
- Nunca edites ni borres una migración que ya esté en `nando` o en `main`.
- Las migraciones de `core` tienen un dueño por tarea. No crees una en `core` si no te la asignaron.

## Migraciones de datos (`RunPython`)
- Siempre con una función inversa (`reverse_code`) e idempotentes: ejecutarlas dos veces deja el mismo resultado.
- Usa `apps.get_model(...)`, nunca importes modelos de la aplicación: pueden cambiar en el futuro.
- Calcula a partir de los datos existentes. Por ejemplo, `core/0004` parte del código máximo existente, no de `count()`.
- Las listas fijas (como los permisos de los roles) quedan **congeladas** en la migración.

## PostgreSQL en producción
- `AddIndex` toma un bloqueo `SHARE` y bloquea escrituras mientras indexa. En tablas grandes, valora
  `AddIndexConcurrently` con `atomic = False` en la migración, o documenta en el handoff que se debe
  ejecutar con el servicio detenido.
- `AddField` con un valor por defecto en tablas grandes: documenta el impacto en el handoff.
- Indica siempre en el handoff, por cada migración: tipo (esquema o datos), si es reversible, qué
  bloqueos toma y si depende de los datos existentes.

## Transacciones
- Cualquier operación que escriba en varias tablas va dentro de `transaction.atomic()`.
- Ante `IntegrityError`, registra con `logger.warning(..., exc_info=True)` y muestra un mensaje genérico.
