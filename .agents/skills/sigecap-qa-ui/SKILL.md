---
name: sigecap-qa-ui
description: QA funcional y visual de una rama de SIGECAP en el navegador (rol de verificador, normalmente Antigravity). Úsala cuando te pidan probar una rama, validar la interfaz, revisar el diseño responsive o comprobar los permisos por rol antes de un merge. No modifica código.
---

# QA funcional y visual de SIGECAP

**Eres QA: no modificas código ni haces commits.** Si encuentras un fallo, lo reportas al constructor.

## 1. Preparar el entorno

Fija el hash entregado y abre un worktree limpio para ese commit. Crea un entorno virtual para
las dependencias. Desde `sigecap/`, en una terminal de QA dedicada, fija las variables de SQLite
antes de migrar. En Bash usa `export DB_ENGINE=django.db.backends.sqlite3 DB_NAME=qa.sqlite3 USE_POSTGRES=False`.
En PowerShell usa `$env:DB_ENGINE = 'django.db.backends.sqlite3'`, `$env:DB_NAME = 'qa.sqlite3'`
y `$env:USE_POSTGRES = 'False'`. Usa un archivo nuevo que contenga exclusivamente datos sintéticos.

```bash
python -m pip install -r requirements.txt
python manage.py migrate --settings=sigecap.local_settings --noinput
python manage.py runserver 127.0.0.1:8080 --settings=sigecap.local_settings
```

En otra terminal con el mismo perfil y la misma base, crea las cuentas desde
`python manage.py shell --settings=sigecap.local_settings`. Sustituye `<clave-local>` por una clave de QA.

```python
from django.contrib.auth.models import Group, User

roles_qa = {
    "qa_admin": ["Administrador"],
    "qa_coord": ["Coordinador de capacitación"],
    "qa_asist": ["Registro de asistencia"],
    "qa_consulta": ["Consulta"],
    "qa_finanzas": ["Consulta", "Consulta financiera"],
}
for nombre, grupos in roles_qa.items():
    usuario = User.objects.create_user(username=nombre, password="<clave-local>")
    usuario.groups.set(Group.objects.filter(name__in=grupos))
```

Carga una capacitación y un gasto de prueba con un importe identificable usando una cuenta
administradora. Registra el año y el importe esperado.

## 2. Lee el handoff
Ejecuta primero los «Pasos para QA» del PR. Después, la lista común de abajo para lo que afecte a la rama.

## 3. Lista común
**Por rol** (abre una ventana privada para cada usuario):
- [ ] El menú lateral solo muestra los enlaces permitidos para ese rol.
- [ ] Si escribe a mano la URL de una acción prohibida (por ejemplo `/capacitaciones/nueva/`), recibe 403, no un error 500.
- [ ] `qa_coord` y `qa_consulta` no ven ninguna cifra de dinero en el dashboard, la consola PIF, el detalle ni el Excel exportado.
- [ ] `qa_admin` ve los montos.
- [ ] `qa_finanzas` abre `/costos/`, ve el importe de prueba en la consola PIF y lo recibe
      en la exportación del año correspondiente. El perfil PIF indica `can_view_costos: true`
      y `can_edit_costos: false`. Comprueba que la interfaz carece de acciones de edición de montos.
- [ ] Para `qa_finanzas`, el acceso a `/capacitaciones/nueva/` devuelve 403. Una solicitud
      de guardado PIF autenticada con CSRF válido también devuelve 403. Si el alcance incluye
      autorización financiera de escritura, repite el guardado en QA con una cuenta que combine
      **Coordinador de capacitación**, **Consulta financiera** y el permiso directo
      `capacitaciones.change_capacitacion` (el Coordinador solo ya no edita). Envía el ID de la capacitación
      sintética y un campo de monto según el contrato PIF. Espera 403 y verifica que el gasto
      persiste sin cambios. Así se comprueba el permiso financiero con permiso de edición general.

**Funcional**
- [ ] Inicia sesión con un rol de QA y cierra sesión desde la interfaz. Confirma que una vista protegida vuelve a pedir autenticación.
- [ ] Crear, editar y duplicar una capacitación: los errores aparecen junto a cada campo y se conservan los valores escritos.
- [ ] Los listados (capacitaciones, padrón): la paginación conserva los filtros, y `?page=abc` y `?area=abc` no rompen la página.
- [ ] La consola PIF cambia de año y la exportación descarga solo el año elegido.
- [ ] Login: con 5 intentos fallidos para la misma combinación usuario e IP se bloquea (429). Desbloquéalo con
      `python manage.py axes_reset_username <usuario> --settings=sigecap.local_settings`.

**Visual** (guías `docs/06_GUIA_DISENO_VISUAL_STITCH.md` y `docs/responsive-fichas.md`)
- [ ] Colores, tipografía, botones y badges de estado según la guía Stitch.
- [ ] Anchos de 1440, 1024, 768 y 390 px: sin desbordamiento horizontal, tablas desplazables y fichas apiladas.
- [ ] La consola del navegador sin errores (JS, 404 de estáticos, CSP).
- [ ] Comprueba navegación por teclado, foco visible y etiquetas de los campos en el flujo cambiado.
- [ ] Los estilos cargan desde `/static/` sin un 404 en la pestaña Red.

## 4. Formato del reporte (comentario del PR)
```markdown
## QA — <rama> (QA: <agente>)
Entorno: <commit> · navegador · anchos probados
| # | Severidad | Rol / URL | Pasos | Esperado | Obtenido | Captura |
|---|---|---|---|---|---|---|
Veredicto: QA OK | QA CON OBSERVACIONES | QA FALLA (vuelve al constructor)
```
Adjunta capturas de cada fallo, con la consola del navegador abierta si hay errores de JS.
