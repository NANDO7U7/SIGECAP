---
name: sigecap-verificacion
description: Verifica un cambio de SIGECAP con Django, migraciones, pruebas y Git. Úsala para comprobar la base de una tarea y el commit que se va a entregar o auditar.
---

# Verificación de SIGECAP

Desde la raíz, identifica el commit y el estado inicial.

```bash
git rev-parse HEAD
git status --short
cd sigecap
python manage.py check --settings=sigecap.local_settings
python manage.py makemigrations --check --dry-run --settings=sigecap.local_settings
python manage.py test --settings=sigecap.test_settings --noinput
git diff --check
git diff --cached --check
git status --short
```

Usa las dependencias de `sigecap/requirements.txt` y una configuración local con SQLite o una
base de prueba aislada. Ejecuta cada comando hasta obtener su resultado y registra cualquier
falla. Para comprobar un commit ya creado, añade `git diff --check <base>...HEAD`. El conteo
local de pruebas omitidas puede variar. Las pruebas de concurrencia del contador que requieren
PostgreSQL se ejecutan con ese motor en [CI](../../../.github/workflows/ci.yml). Explica cualquier
reducción de cobertura respecto de la base.

## Perfil de despliegue simulado

Si cambian configuración, entorno, seguridad o el propio procedimiento de verificación,
ejecuta lo siguiente desde la raíz.

```bash
python .agents/verificar-despliegue.py
```

El script ejecuta las comprobaciones de Django con `include_deployment_checks=True`, con
SQLite en memoria, una clave efímera y logs temporales. Imprime los códigos reales. Un error
o un aviso fuera de `security.W005` y `security.W021` devuelve estado 1. Se permiten estos
dos avisos HSTS en la simulación; documenta cuáles aparecieron. Para un reporte de
comprobación final, vuelve a ejecutar el comando sobre el hash entregado.

## Pruebas e higiene

- Añade o ajusta una prueba de regresión por comportamiento nuevo o bug corregido y verifica que falle sin el cambio.
- Para vistas, cubre el resultado para usuario anónimo, usuario sin permiso y usuario autorizado. Para listados, compara el número de consultas con pocos y muchos registros. Reutiliza `sigecap/apps/core/fabricas_pruebas.py`.
- Revisa `git diff --cached --name-only` antes del commit y el diff de la rama antes de publicar. Excluye secretos, bases locales, medios, logs, estáticos generados, cachés y reportes de pruebas.
- Registra el hash probado, los resultados por comando, los avisos y los conteos de pruebas aprobadas, fallidas y omitidas en el handoff. Indica qué comprobaciones quedaron pendientes.
