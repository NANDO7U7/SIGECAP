# Configuración y autorización de SIGECAP

## Inicio local seguro

Desde la raíz del repositorio, con el entorno virtual activado:

```powershell
cd sigecap
$env:DEBUG = 'True'
python manage.py check --settings=sigecap.local_settings
python manage.py runserver 127.0.0.1:8080 --settings=sigecap.local_settings
```

El perfil local es explícito y solo admite hosts de loopback. Conserva SQLite
local si no se configura otra base. No ejecuta migraciones ni crea usuarios.
Genera una clave secreta aleatoria en memoria si no hay una configurada; para
mantener sesiones entre arranques independientes, configura una clave privada
persistente mediante el entorno o un archivo `.env` ignorado por Git.

No uses el perfil local ni el servidor de desarrollo para publicar el sistema.

La variable `DEBUG` del entorno de algunas herramientas puede contener valores
como `release`. La configuración ahora rechaza valores no booleanos: establece
`True` explícitamente para local y `False` para producción. `ALLOWED_HOSTS` local
solo admite `localhost`, `127.0.0.1` y `[::1]`.

## Variables privadas y producción

El perfil por defecto es `production`. Sin configuración válida falla al arrancar,
antes de abrir la base. Una clave de al menos 50 caracteres debe generarse con un
generador criptográfico y guardarse fuera del repositorio. Por ejemplo, para
usarla solo en la consola actual sin imprimirla:

```powershell
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_urlsafe(64))"
$env:SIGECAP_ENV = 'production'
$env:DEBUG = 'False'
$env:ALLOWED_HOSTS = 'sigecap.example.org'
```

Sustituye el host de ejemplo por el de tu instalación. El código no tiene clave
secreta ni contraseña PostgreSQL predeterminadas. Para PostgreSQL establece
`DB_ENGINE=django.db.backends.postgresql`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`,
`DB_HOST` y opcionalmente `DB_PORT` (5432). La contraseña debe proceder de tu
gestor de secretos o configuración privada; no la copies a documentación.
SQLite no local también requiere `DB_ENGINE` y `DB_NAME` explícitos.

`sigecap/.env.example` no contiene secretos. Puede copiarse a `sigecap/.env`
solo si no existe ya un archivo privado. El `.env` está ignorado por Git y las
variables del proceso tienen prioridad. Nunca publiques ese archivo.

Producción fuerza redirección HTTPS, HSTS de una hora y cookies de sesión y CSRF
con Secure, HttpOnly y SameSite=Lax. HSTS conserva desactivados subdominios y
preload. El perfil local sirve por loopback sin forzar HTTPS.

La sesión dura como máximo 8 horas (`SESSION_COOKIE_AGE`) y termina al cerrar el
navegador (`SESSION_EXPIRE_AT_BROWSER_CLOSE`).

### HSTS por variables de entorno

| Variable | Por defecto | Efecto |
|---|---|---|
| `HSTS_SEGUNDOS` | `3600` | Duración de HSTS en producción (0 a 63072000). Un año es `31536000`. |
| `HSTS_SUBDOMINIOS` | `False` | Añade `includeSubDomains`. |
| `HSTS_PRECARGA` | `False` | Añade `preload`; exige un año o más y `HSTS_SUBDOMINIOS=True`. |

En local y pruebas HSTS queda en 0. Antes de subir a un año, confirma que el
dominio y **todos** sus subdominios responden por HTTPS con certificado válido y
que el proxy redirige HTTP a HTTPS: el navegador recuerda HSTS durante todo el
plazo y no deja entrar por HTTP aunque luego se quite. Sube por etapas
(una semana, un mes, un año) y activa la precarga al final, porque salir de la
lista de precarga tarda meses.

### Evidencias protegidas

Las evidencias ya no se publican en `/media/`: se descargan desde la ficha con
`capacitaciones:descargar_evidencia`, que exige sesión y `view_evidencia`. Solo
Administración y Coordinación tienen `add_evidencia`. En producción, define
`EVIDENCIAS_X_ACCEL=/evidencias-protegidas/` y una ubicación interna en Nginx;
Django revisa el permiso y Nginx entrega el archivo:

```nginx
location /evidencias-protegidas/ {
    internal;
    alias /ruta/a/sigecap/media/;
}
# Ninguna location pública debe servir /media/.
```

Sin `EVIDENCIAS_X_ACCEL`, Django entrega el archivo directamente.

La asistencia por código QR se retiró. El campo `asistencia_qr_habilitada`
sigue en la base para no perder datos, pero ya no se usa.

`CSRF_TRUSTED_ORIGINS` admite una lista separada por comas de orígenes adicionales y
queda vacía por defecto. Cada origen consta de esquema, host y puerto opcional.
Producción exige HTTPS. Desarrollo admite HTTP o HTTPS solo en loopback.
Usa nombres ASCII o su forma IDNA y encierra IPv6 entre corchetes.
El arranque rechaza comodines, credenciales, rutas, consultas, fragmentos y puertos inválidos.
Django sigue validando el token y rota la cookie CSRF al cambiar de cuenta en PIF.

El perfil `test_settings` ignora `.env` y usa SQLite en memoria. Playwright usa
una URI SQLite compartida en memoria. `ci_settings` usa el PostgreSQL efímero del
runner en `127.0.0.1:5432` con `SIGECAP_CI_DB_NAME`, `SIGECAP_CI_DB_USER` y
`SIGECAP_CI_DB_PASSWORD`. Los valores `DB_*` de un entorno de aplicación
quedan fuera de estos perfiles.

Docker Compose ya no tiene contraseñas predeterminadas y solo expone PostgreSQL
en loopback. No se ejecutó Docker ni se modificaron sus volúmenes existentes.

## Proxy inverso y límite de confianza

`TRUSTED_PROXY_IPS` queda vacío por defecto. Gunicorn debe entregar a Django el
esquema del transporte y el `REMOTE_ADDR` del peer TCP. Con la configuración
predeterminada de Gunicorn, la interpretación de cabeceras de esquema puede
ocurrir antes de que Django filtre la solicitud, incluso con
`TRUSTED_PROXY_IPS` vacío. Usa la configuración versionada en todo despliegue
con Gunicorn.

Antes de activar la confianza, Fernando y el responsable de infraestructura
deben confirmar las IP individuales del salto que conecta con Django, el punto
de terminación TLS y este contrato de cabeceras. Esta tarea no define una
topología ni activa la confianza en producción.

1. Restringe el acceso al backend para que solo conecten los proxies autorizados.
   `REMOTE_ADDR` debe representar el extremo TCP inmediato. Para este contrato
   se requiere que Django pueda identificar dicho salto por IP.
2. El proxy elimina `Forwarded` y las cabeceras `X-Forwarded-*` entrantes,
   incluidas las variantes que puedan normalizarse al mismo nombre. Escribe
   `X-Forwarded-Proto` con un único `http` o `https`, y `X-Forwarded-For` con
   una única IP de cliente verificada por el proxy. Preserva el `Host` público
   válido que corresponde a `ALLOWED_HOSTS`. Esta configuración rechaza
   cadenas con varios saltos, valores inválidos y cabeceras requeridas ausentes.
   Si hay varios proxies, el último debe verificar el origen y emitir esos
   valores únicos conforme al contrato aprobado.
3. Usa el arranque de Gunicorn documentado a continuación. Para otro servidor
   WSGI/ASGI, verifica antes del despliegue que el esquema y la IP provengan
   del transporte y que el servidor descarte interpretaciones anticipadas
   de cabeceras de reenvío.
4. Tras confirmar lo anterior, configura `TRUSTED_PROXY_IPS` en producción
   con las IP autorizadas separadas por comas. Las redes CIDR, nombres DNS,
   puertos y comodines se rechazan. Verifica que HTTPS llega a la aplicación
   sin bucles y que HTTP se redirige.

`SECURE_PROXY_SSL_HEADER` lee una clave interna que el middleware establece
después de validar el salto y el protocolo. Axes y la bitácora emplean la IP
de cliente validada. `USE_X_FORWARDED_HOST` permanece desactivado y el host se
valida con `ALLOWED_HOSTS`.
[Configuración de Django](https://docs.djangoproject.com/en/6.1/ref/settings/#secure-proxy-ssl-header).

### Arranque oficial de Gunicorn

En Linux, con las dependencias del lock instaladas y las variables de producción
configuradas, ejecuta desde `sigecap/`. Este ejemplo escucha solo en IPv4 loopback.

```bash
gunicorn --config ./gunicorn.conf.py --bind 127.0.0.1:8000 sigecap.wsgi:application
```

El archivo [gunicorn.conf.py](../sigecap/gunicorn.conf.py) fija `forwarded_allow_ips`
vacío, `secure_scheme_headers` vacío, PROXY protocol desactivado y
`header_map=drop`. Así Gunicorn deriva el esquema de su transporte y Django
conserva la responsabilidad de validar las cabeceras. Con TLS terminado
directamente en Gunicorn se conserva el esquema TLS. Con TLS terminado en el
proxy, solo el middleware de Django puede reconocer HTTPS mediante el protocolo
validado del salto autorizado.

`FORWARDED_ALLOW_IPS` proporciona un valor predeterminado que el archivo
versionado sustituye. `GUNICORN_CMD_ARGS` y las opciones de línea de comandos
pueden reconfigurar el proceso. Conserva el `--config` explícito en systemd,
contenedores u otros gestores y revisa los argumentos efectivos. La
configuración versionada rechaza el arranque y la recarga cuando los valores
efectivos contradicen el contrato.

El contrato oficial admite sockets TCP IPv4 e IPv6. Los sockets Unix y los
descriptores de listener configurados con `fd://` quedan fuera de este arranque.
Una solicitud sin `REMOTE_ADDR` IP válido carece de identidad de proxy y sus
cabeceras se descartan. En ese caso Axes tampoco obtiene una IP de transporte.
[Precedencia de configuración de Gunicorn](https://gunicorn.org/configure/) ·
[Cabeceras de esquema de Gunicorn](https://gunicorn.org/reference/settings/#secure_scheme_headers).

## Política mínima de permisos

Se usan permisos nativos de Django (`view`, `add`, `change`, `delete`) asignados
directamente o, preferiblemente, mediante los grupos de roles descritos en la
sección siguiente.

| Operación | Requisito |
| --- | --- |
| Usuarios y grupos, tanto en el panel propio como en Django Admin | Superusuario activo. Los permisos `auth.*` de un staff no bastan. |
| Consultar Catálogos | Superusuario o staff activo con `catalogos.view_<modelo>`. Solo se entregan los modelos que puede consultar. |
| Crear, editar o eliminar Catálogos | Superusuario o staff activo con `catalogos.add/change/delete_<modelo>`, según la acción. Se revisan ambas rutas web y las altas indirectas desde PIF. |
| Control de cursos en Administración | Staff activo con `capacitaciones.view_capacitacion`; cambiar estado exige `change_capacitacion`. |
| Auditoría administrativa | Staff activo con `core.view_auditlog`. No se permite editar la bitácora. |
| Altas/ediciones/bajas normales de cursos | Permiso funcional `capacitaciones.add/change/delete_capacitacion`; no requiere ser staff. |
| Alta/edición de personas | `personas.add_persona` o `change_persona`, respectivamente. |
| Matrícula de la Matriz Docente | Crear una matrícula nueva exige `personas.add_matriculamatrizdocente`; actualizar una existente, `change_matriculamatrizdocente`. Si otra petición la crea a la vez, la operación se trata como actualización y exige el permiso de modificación: quien solo puede editar nunca crea. Tras guardar se vuelve solo a una URL del propio sitio (`Referer` o `next` validados); si no, a la Matriz. |
| Inscripción y carga documental | `capacitaciones.add_participacion` y `add_evidencia`, respectivamente. También al inscribir desde la Consola PIF o el Excel: una inscripción nueva exige `add_participacion` (una existente no se modifica ni lo exige). |
| Retirar participantes de un curso | `capacitaciones.change_capacitacion`. **Excepción institucional deliberada** (decisión D7 de la Tarea 8b): no se exige `change_participacion`. La retirada es lógica (estado Cancelado), conserva el historial y respeta las acreditaciones y el bloqueo del curso. |
| Eliminar evidencias | `capacitaciones.change_capacitacion` y `capacitaciones.delete_evidencia` (D6), en la web y en Django Admin. El archivo se borra después de confirmar la transacción. |
| Eliminar capacitaciones (web, API PIF y Django Admin) | `capacitaciones.delete_capacitacion` y, si los tiene, el permiso de borrar lo que cae en cascada: `costos.delete_gastocapacitacion`, `capacitaciones.delete_encuestasatisfaccion` y `capacitaciones.delete_evidencia` (D9). Si falta alguno se rechaza toda la operación. Con inscripciones, la capacitación se conserva. Django Admin repite la comprobación con la fila bloqueada, también en la acción masiva. |
| Responder encuestas (web y Django Admin) | `capacitaciones.add_encuestasatisfaccion`. La encuesta es anónima o de alguien con inscripción vigente en la capacitación (D14): una inscripción cancelada no la habilita. Se comprueba con la capacitación bloqueada, la misma fila que bloquea la retirada. Las encuestas ya guardadas se conservan y se pueden corregir. |
| Gastos y presupuestos anuales en Django Admin | Además del permiso del modelo, `costos.view_gastocapacitacion`: sin él no se listan, abren ni escriben. Escribir un presupuesto anual exige `puede_editar_montos`, como el de un proyecto. |
| PIF: guardar e importar | Alta exige `add_capacitacion`, edición `change_capacitacion`, eliminación `delete_capacitacion`. Un ID de edición inexistente no se convierte en un alta. Todo el payload se valida antes de escribir (`apps/capacitaciones/entrada_pif.py`); un dato mal formado responde 400 sin cambios. Sin código de proyecto, la capacitación queda sin proyecto; un código desconocido da de alta el proyecto, en el PIF y en el Excel, si el usuario es staff con `catalogos.add_proyecto` (403 y reversión completa si no), con el presupuesto no registrado (D13-A y D13-B). |
| PIF: montos al guardar | Si el payload trae algún campo de montos se exige `costos.view_gastocapacitacion` y `costos.add/change/delete_gastocapacitacion` (403 sin alguno de los cuatro y sin consultar los gastos, aunque los importes sean cero) y deben venir los seis rubros (400 si falta alguno). Se validan antes de escribir (ver «Validación de montos») y solo cambian los rubros cuyo importe difiere del guardado (ver «Gastos al guardar en la Consola PIF»). Sin campos de montos, los gastos se conservan intactos. La consola solo envía montos a quien puede editarlos y, en una edición, solo si cambió alguno. |
| PIF: montos al importar | Una fila con algún importe mayor que cero exige `costos.add_gastocapacitacion`; si falta, se revierte toda la importación (403). Un importe no válido rechaza la importación completa (400, con fila y columna). |
| Presupuesto de un proyecto (catálogo y Django Admin) | Crear un proyecto no exige permisos de montos, pero sin ellos no se le asigna presupuesto. Verlo exige `costos.view_gastocapacitacion`; modificarlo exige además los permisos de escritura de costos (`puede_editar_montos`). Sin permiso de lectura la columna no se consulta ni se envía; con lectura y sin escritura es de solo lectura. |

Los modelos de Catálogos son `facultad`, `areaformacion`, `tipomodalidad`,
`proveedor` y `proyecto`. Estar autenticado o tener `is_staff` por sí solo no
autoriza el mantenimiento. Un usuario sin sesión vuelve al login; las acciones
administrativas sin permiso devuelven 403 o redirigen al login en la gestión de
cuentas. `X-User-Role`, nombres especiales y campos enviados por el navegador no
otorgan permisos. La interfaz PIF recibe las capacidades del usuario desde Django.

Las operaciones PIF conservan su alcance agregado sobre participaciones y gastos
del evento. Reutilizar un catálogo existente no exige permiso para mantenerlo;
crear uno nuevo o cambiar datos de proveedor sí requiere permiso administrativo.
Si PIF crea o actualiza una persona global, también exige su permiso funcional.
Guardado e importación son transaccionales: una denegación revierte cambios
parciales. Las encuestas autenticadas siguen siendo
operaciones normales, sin exigir staff indiscriminadamente.

No se asignaron permisos ni se actualizaron cuentas existentes. El personal
autorizado deberá revisar sus grupos y permisos deliberadamente para dar acceso
a cada operación. La política no concede privilegios por nombres de usuario.

## Roles y asignación de permisos

La migración `core/0008_coordinador_sin_editar_capacitaciones` (Tarea 8d, decisión de
Fernando del 2026-12-13) retira al Coordinador `change_capacitacion`, `delete_evidencia`
y `change_evidencia`: no edita capacitaciones guardadas, no retira participantes, no
cambia el estado de un curso y no borra evidencias. `change_evidencia` se retira porque
en Django Admin permite reemplazar el archivo. Solo cambia ese grupo: los permisos
asignados directamente a un usuario se conservan y los revisa un superusuario. Es
reversible: guarda en `permisos_agregados_migracion`, con la clave
`core.0008:retirados`, los que el grupo tenía, y `migrate core 0007` devuelve solo esos.

La migración `core/0006_coordinador_eliminar_evidencia_alta_matricula` (Tarea 8b,
decisiones D6 y D8) añade al Coordinador `capacitaciones.delete_evidencia` y
`personas.add_matriculamatrizdocente`. Es idempotente y reversible: la tabla
`permisos_agregados_migracion` guarda cuáles de los dos faltaban y añadió la
migración, y la vuelta atrás (`migrate core 0005`) retira solo esos. Los que el
Coordinador ya tenía se conservan. Si una base aplicó la primera versión de
`0006` (hasta `20257fc`, nunca integrada en `nando`), `core/0007` crea la tabla que
falta con `migrate`. Como en esa base no consta qué permisos añadió `0006`,
revertirla no retira ninguno y deja un aviso en el log: un superusuario decide si
quita `delete_evidencia` y `add_matriculamatrizdocente` al Coordinador. No hay que
revertir con el código de aquella versión, porque quita los dos sin distinguir.

La migración `core/0005_grupos_roles` crea cinco grupos con permisos nativos. Es
idempotente: al reaplicarla, cada grupo queda exactamente con su lista (corrige
grupos editados a mano). Es reversible: `migrate core 0004` elimina solo estos
cinco grupos y sus asignaciones de usuarios. Las listas están congeladas en la
migración; cambiar un rol exige una migración nueva.

La migración `core/0009_eliminar_rol_registro_asistencia` (decisión del 2026-12-15) borra el
grupo Registro de asistencia, que se quedó sin función al quitar la asistencia por QR. Quien lo
tenía queda sin ese grupo: puede iniciar sesión pero no ve nada hasta que un administrador le
asigne otro rol. No se le da Consulta automáticamente porque Consulta ve el padrón. La tabla
`permisos_agregados_migracion` guarda, con la clave `core.0009:usuarios`, a quién se le quitó, y
con `core.0009:permisos` los permisos que tenía el grupo. `migrate core 0008` recrea el grupo con
esos mismos permisos, incluidos los ajustes hechos a mano, y se lo devuelve a esos usuarios. En
una base que aplicó `0009` antes de que guardara los permisos, la vuelta atrás usa la lista de
`0005`.

| Grupo | Permisos nativos | Vistas |
| --- | --- | --- |
| Administrador | Todos los de `capacitaciones`, `personas`, `catalogos` y `costos`, más `core.view_auditlog`. | Todas, con montos. Catálogos, panel, auditoría y aprobación de horas exigen además `is_staff`. |
| Coordinador de capacitación | `capacitaciones`: view/add de capacitación; view/add/change de participación; view/add de evidencia; view/add de encuesta; `aprobar_horas`. `personas`: view/add/change de persona; view/add/change de matrícula; view de competencia. `catalogos`: view de los cinco. | Dashboard, Consola PIF, fichas, calendario, detalle, crear/duplicar, inscribir, subir evidencias, encuestas, exportar, Padrón (con edición), Matriz, Portal. Sin montos, sin editar ni borrar cursos guardados, sin retirar participantes y sin borrar evidencias. Aprobar horas exige además `is_staff`. |
| Consulta | `capacitaciones`: view de capacitación, participación, evidencia y encuesta. `personas`: view de persona y de matrícula. | Dashboard, Consola PIF (lectura), fichas, calendario, detalle, exportar, Padrón, Matriz, Portal, constancia PDF. Sin montos. |
| Consulta financiera | `costos.view_gastocapacitacion`, `costos.view_presupuestoanual`. | Costos y Presupuesto. Opcional: se suma a otro rol para que vea montos. Sola no abre las vistas de capacitaciones. |

Permiso exigido por las vistas de consulta:

| Vista | Permiso |
| --- | --- |
| Dashboard, Consola PIF, fichas de cursos, calendario, detalle | `capacitaciones.view_capacitacion` |

Las fichas, los listados, la Matriz, el Portal y el control de cursos muestran cada acción
solo con el permiso que exige su vista. «Eliminar» se ofrece solo si el curso no tiene
inscripciones y el usuario puede borrar también gastos, encuestas y evidencias. La ficha envía el padrón
(selector para inscribir) solo con `add_participacion` y `view_persona`, y los datos de las
evidencias (también su número y estado) solo con `view_evidencia`. Los comentarios de las
encuestas exigen `view_encuestasatisfaccion`; los promedios son comunes.
Ocultar un botón es una ayuda: la autorización la decide siempre el servidor.

Asignación:

0. Panel web → Usuarios (solo superusuarios). Cada opción del formulario asigna sus grupos
   (`apps/core/roles_usuario.py`): Superusuario (`is_superuser`, gestiona usuarios),
   Administrador, Coordinador, Consulta y Consulta con costos (Consulta + Consulta financiera).
   Administrador y Coordinador reciben además `is_staff`. Al editar, «Dejar el rol como está»
   no toca los grupos, y cambiar el rol conserva los grupos que no son de rol. El formulario
   envía también el rol que la cuenta tenía al abrirse: si otro superusuario lo cambió
   mientras tanto, guardar sin tocar el selector no lo restaura, y tocarlo no guarda nada y
   pide volver a abrir la cuenta. Las cuentas
   creadas antes de este cambio quedaron sin grupo: el panel las marca «Sin rol» y hay que
   editarlas y elegir su rol.
1. Superusuario en Django Admin → Usuarios → *usuario* → Grupos. Un usuario puede
   tener varios grupos; los permisos se suman (p. ej. Consulta + Consulta financiera).
2. Marcar `is_staff` solo a quien deba administrar catálogos, ver el panel o la
   auditoría, o aprobar horas (Administrador y, si aprueba horas, Coordinador).
   `is_staff` también abre Django Admin, limitado a los modelos con permiso.
3. Un usuario sin grupo ni permisos recibe 403 al entrar (el inicio es el
   dashboard). Asigne un grupo al crear cada cuenta.

### Montos y costos

Solo quien tiene `costos.view_gastocapacitacion` ve cifras: el grupo
Administrador, o cualquier rol al que se sume «Consulta financiera». Sin ese
permiso, el servidor no calcula ni envía montos (no basta con ocultarlos en la
plantilla):

| Vista | Sin permiso de montos |
| --- | --- |
| Dashboard | No se calcula el total invertido; la tarjeta no se muestra. |
| Consola PIF | Los eventos llegan sin las claves de montos, `proyectos_json` va vacío y se ocultan la tarjeta de inversión, la columna, la pestaña de presupuesto y la sección de costos del formulario. El presupuesto del proyecto no se consulta (`proyectos_sin_montos`). |
| Detalle, formularios de capacitación y exportación | No se consultan los gastos ni el presupuesto del proyecto. |
| Panel, Catálogos y Django Admin (proyectos) | El presupuesto no se consulta ni se envía; la columna y los campos solo existen con permiso (cambio mínimo autorizado en `panel.html`, D12). Tampoco se lee al borrar un proyecto, y Django Admin rechaza (400) los filtros por presupuesto en la URL. |
| Django Admin (capacitaciones y presupuestos anuales) | El selector, el detalle, el listado, el filtro y la validación del proyecto no consultan su presupuesto (`apps/core/admin_proyectos.py`). |
| Exportar Excel | Las siete columnas de costos quedan vacías; se conserva el formato de la plantilla para reimportarla. La hoja de participantes nunca lleva montos. |

Supuestos: las horas, la satisfacción y el número de participantes no son
montos; el presupuesto aprobado por proyecto sí lo es. Editar montos exige
además los permisos de escritura de costos (ver «PIF: montos al guardar»).

Un código identifica a un solo proyecto sin distinguir mayúsculas de minúsculas (tampoco en
letras acentuadas) ni espacios sobrantes (`apps/catalogos/codigos_proyecto.py`). El acento sí
cuenta: `AREA-1` y `ÁREA-1` son códigos distintos. El PIF y el Excel buscan primero el
código exacto y después el equivalente; los proyectos nuevos se guardan en mayúsculas. El
catálogo y Django Admin no admiten otro proyecto que solo difiera en eso. Las altas y los
cambios de código esperan un mismo turno (fila `PROYECTO` de `contadores_codigo`), así dos
simultáneos no crean el mismo código. Ese turno se toma siempre antes que la fila del proyecto
y que el contador de códigos de capacitación, para que no se bloqueen entre sí; la base por sí sola solo impide el código idéntico. Si ya existían varios, no se fusionan:
un código que no coincida exactamente con ninguno responde 400, salvo que uno de ellos sea el
que ya tiene el evento. Para localizarlos: agrupar los proyectos por `clave_codigo(p.codigo)`.

Un proyecto con capacitaciones o presupuestos anuales no se elimina (`on_delete=PROTECT`,
migraciones `capacitaciones/0007` y `costos/0003`, que no cambian datos ni columnas): antes,
borrarlo los dejaba sin proyecto. Para retirarlo, se desactiva.

La Consola PIF no inventa presupuestos (D13). Un evento sin proyecto se
serializa con `codigo_proyecto` vacío (antes, `IGA004`), y ni el PIF ni el Excel
asignan un proyecto por defecto (D13-A). El backend envía los proyectos activos y los
inactivos que usan los eventos mostrados, con su presupuesto real o `null`.

Presupuesto no registrado (D13-B): `Proyecto.presupuesto_asignado` admite `NULL`, que
significa «no registrado»; `0.00` es un presupuesto real de cero. Ningún alta asigna
una cifra por su cuenta: el PIF, el Excel, el panel y Django Admin guardan `NULL` si
no se indica un presupuesto. Para registrar uno, cero incluido, se necesita
`puede_editar_montos`. Con ese permiso, vaciar el campo al editar lo deja «no
registrado»; sin él, o si el campo no viene en la petición, el valor guardado se conserva.

La migración `catalogos/0002_proyecto_presupuesto_no_registrado` solo cambia el
esquema: no modifica ningún importe guardado, tampoco los `0.00` ni los `2000.00`
históricos. La vuelta atrás (`migrate catalogos 0001`) conserva los importes, pero
convierte los `NULL` en `0.00` y pierde esa distinción; los códigos afectados quedan
como `WARNING` en el logger `apps.catalogos.migraciones`.

En el control presupuestario:

| Caso | Se muestra |
|---|---|
| Presupuesto positivo | Aprobado, disponible, invertido, porcentaje y barra. |
| Presupuesto cero | Aprobado $0.00, disponible real e invertido, sin porcentaje ni barra. |
| Proyecto inactivo | Igual que su presupuesto real, con la marca «(inactivo)». |
| Presupuesto no registrado (`NULL`) | «Monto aprobado: no registrado» e invertido, sin disponible ni porcentaje. El panel y Django Admin muestran «No registrado». |
| Evento sin proyecto | Grupo propio «Sin proyecto asignado» con su gasto real, sin presupuesto, disponible ni porcentaje. Nunca se imputa a un proyecto (tampoco a uno cuyo código sea `SIN-CODIGO`) y sí cuenta en los totales generales. |
| Usuario sin autorización financiera | Nada: no se calcula ni se renderiza ningún monto. |

### Validación de montos

`apps/core/montos.py` valida todo monto que entra por la Consola PIF, el Excel,
el catálogo de proyectos y Django Admin, sin validadores de modelo (sin migración;
los registros históricos no cambian). Se trabaja con `Decimal`, sin pasar por
`float`. Se rechazan booleanos, nulos, listas, diccionarios, texto no numérico,
NaN, Infinity, negativos, más de dos decimales (sin redondeo; tampoco `1.230`, que puede ser un separador de miles) y valores sobre el
límite. La cadena vacía o el cero equivalen a «sin rubro» cuando el campo viene.

Límite institucional (decisión D4): **1.000.000,00 USD por campo monetario
individual**, inclusivo, en `MAX_MONTO_INSTITUCIONAL`. Rige para cada rubro de
gasto de la Consola PIF y del Excel, los montos planificado y ejecutado, el
presupuesto de cada proyecto y cada presupuesto anual. Los totales, sumas e
informes no tienen límite: dos gastos de 750.000,00 suman 1.500.000,00. Los
`DecimalField` conservan su capacidad técnica (12 y 14 dígitos), sin migración.

Los registros históricos superiores al límite no se modifican. **Excepción
institucional aprobada expresamente por Fernando:** un importe histórico superior
al límite se conserva cuando permanece intacto, es decir, mismo registro, mismo
campo o rubro, el mismo valor exacto y con los permisos financieros exigidos.
Se compara siempre con el valor persistido, nunca con un valor anterior que
declare el cliente:

- Consola PIF: la capacitación y sus gastos quedan bloqueados
  (`select_for_update`) entre la comparación y la escritura. El gasto histórico se
  conserva tal cual (mismo registro, planificado, ejecutado, estado y
  descripción), sin borrarlo ni reconstruirlo. Una capacitación con importes históricos sobre el
  límite no puede cambiar de proyecto, ni siquiera en una edición sin montos. Quien no
  puede ver montos no puede cambiar el proyecto de una capacitación con gastos, sean
  cuales sean: así la respuesta no revela si superan el límite ni se consultan importes.
- Formulario web y Django Admin de capacitaciones: la misma regla para cambiar de proyecto
  (`validar_cambio_proyecto`, en `apps/capacitaciones/reglas.py`), con la fila bloqueada.
- Django Admin: el gasto no puede cambiar de capacitación ni de rubro, y el
  presupuesto anual no puede cambiar de proyecto ni de año, mientras conserve el
  importe histórico. Al guardar, la fila se bloquea y se vuelve a leer antes
  de validar (`BloqueoEdicionAdmin`).
- Panel de proyectos: el presupuesto histórico reenviado sin cambios permite
  editar el resto del proyecto. La fila queda bloqueada hasta guardar.

No se admite incrementarlo, reducirlo a otro valor que siga sobre el límite,
trasladarlo a otro rubro, copiarlo o duplicarlo en otro registro, ni crear un
registro nuevo sobre el límite. Las ediciones sin montos conservan los históricos.

### Gastos al guardar en la Consola PIF

`montos_originales` solo indica qué cambió el usuario: nunca autoriza un importe. Un
cliente de la API que no lo envíe declara los seis importes como definitivos.

El servidor compara cada importe recibido con el que muestra la consola, leído de la
base con bloqueo, y solo escribe las diferencias:

| Caso | Resultado |
|---|---|
| Importe igual al guardado | No se toca ninguna fila del rubro, aunque haya varias. |
| Rubro con un gasto | Se actualiza el ejecutado de esa fila; conserva planificado, comprobante y descripción. El planificado se cambia en Django Admin. |
| Rubro con varios gastos | La consola muestra la suma. Cambiarla responde 400 sin cambios: se corrigen uno por uno en Django Admin. |
| Formulario abierto antes de otra edición | La consola envía también los importes que mostraba al abrirse (`montos_originales`). Los que el usuario no cambió quedan como están en la base. Si cambió uno que otra persona también cambió, responde 409 sin guardar nada. |
| Gasto cancelado | Cambiar su importe responde 400 sin cambios: se modifica o reactiva en Django Admin. |
| Estado del gasto | Registrar un ejecutado donde no había lo pasa a Ejecutado. Corregir el importe no cambia el estado. |
| Costo publicado (rubro «Otro») | La consola muestra el planificado. Solo cambia el registro del costo publicado: el que guardan ella y el Excel, o uno en Planificado con la descripción «Costo Publicado Institucional» y nada ejecutado. Si el planificado pertenece a cualquier otro «Otro», cambiarlo responde 400 sin cambios: se modifica en Django Admin. Un «Otro» sin planificado no se toca y el costo publicado se guarda aparte. |
| Importe en cero | Solo quita el registro del costo publicado. En cualquier otro gasto responde 400 sin cambios, aunque su planificado sea distinto: se corrige o elimina en Django Admin. |
| Rubros sin campo en la consola (certificación, alquiler) | Nunca se tocan. Su ejecutado cuenta en el total invertido. |

El total invertido es el mismo en la consola, el modal, el Excel y el Dashboard
(`apps/costos/totales.py`): todo lo ejecutado, también en gastos cancelados, o, si no hay
nada ejecutado, el costo publicado. La consola y el Excel guardan el costo publicado como
un gasto «Otro» con planificado y ejecutado iguales, en Planificado y sin documentar: ese
ejecutado no se suma. Tampoco si está en Ejecutado con la descripción «Costo Publicado
Institucional» y sin comprobante, como en los datos de ejemplo. Cualquier otro «Otro»
(importes distintos, con comprobante, con descripción propia, comprometido, cancelado o
ejecutado sin esa descripción) es un gasto real y sí cuenta. En otro rubro esa descripción
no tiene ningún efecto. Django Admin no guarda un «Otro» ejecutado que se confundiría con el
costo publicado: pide el estado Ejecutado o una descripción. Los que ya existían sin
descripción no se distinguen del costo publicado y hay que revisarlos a mano. Un «Otro» de los
datos de ejemplo en Ejecutado tampoco se suma, pero solo se quita en Django Admin.

Los textos con que Django Admin nombra un gasto o un presupuesto anual no llevan el importe:
aparecen en confirmaciones de borrado e historiales que puede ver quien no tiene permiso de
montos. Al confirmar el borrado de una capacitación, Django Admin carga en el servidor los
gastos que caerían en cascada, pero la página no muestra sus importes.

### Eliminaciones, archivos y bitácora

- La bitácora DELETE se registra después de borrar y en la misma transacción
  (capacitaciones, evidencias, catálogos y usuarios): un borrado fallido no deja
  un registro que afirme lo contrario.
- Los archivos de evidencia se borran con `transaction.on_commit` desde un
  receptor `post_delete` (`apps/capacitaciones/archivos.py`), que cubre la vista,
  el borrado en cascada, Django Admin y sus acciones masivas. Si la transacción
  se revierte, el archivo queda intacto.
- Django Admin valida las evidencias con los mismos controles que la web (extensión, firma y
  tamaño) y toma del archivo el nombre, el tamaño y el tipo. Al reemplazar un archivo, el
  anterior se borra cuando el nuevo está guardado y la transacción confirmada. Si otra edición
  lo reemplazó mientras tanto, guardar el resto de los datos conserva el archivo nuevo.
- Archivos huérfanos: si el almacenamiento falla después del commit, el registro
  ya no existe y el logger `apps.capacitaciones.archivos` deja un `ERROR` con la
  ruta. Procedimiento: buscar esas entradas en el log, comprobar que ninguna
  `Evidencia` apunta a la ruta (`Evidencia.objects.filter(archivo=ruta)`) y
  borrar el archivo de `MEDIA_ROOT` manualmente. Si se revierte una transacción que ya había
  escrito un archivo nuevo, ese archivo también queda sin registro. Los archivos que dejaron los
  borrados en cascada anteriores a la Tarea 8b pueden quedar en `MEDIA_ROOT`
  sin registro; se revisan con el mismo criterio.

El menú de `base.html` y los botones «Nueva Capacitación» solo se muestran si la
vista destino los autorizaría; para Catálogos y Panel se usa la misma regla que
la vista (`admin_panel_tabs`, `can_view_catalogs`), que incluye `is_staff`.

## Límite de intentos de inicio de sesión (django-axes)

`axes` está en `INSTALLED_APPS`, `AxesMiddleware` es el último middleware y
`AxesStandaloneBackend` va primero en `AUTHENTICATION_BACKENDS`. Cubre el
formulario `/login/` y la API `capacitaciones/api/auth-login/` de la consola PIF.

| Parámetro | Valor | Motivo |
| --- | --- | --- |
| `AXES_FAILURE_LIMIT` | 5 | El 5.º fallo ya responde 429 y bloquea. |
| `AXES_COOLOFF_TIME` | 15 minutos | Después, la combinación vuelve a poder intentarlo. |
| `AXES_LOCKOUT_PARAMETERS` | usuario + IP | Un atacante no puede bloquear la cuenta de otro desde una IP distinta. |
| `AXES_RESET_ON_SUCCESS` | Sí | Un acceso correcto reinicia el contador. |

La contraseña no se guarda en el registro de intentos. Desbloqueo manual:
`python manage.py axes_reset_username <usuario>` o `axes_reset_ip <ip>`; también
desde Django Admin (Axes → Access attempts).

`AXES_CLIENT_IP_CALLABLE` obtiene la IP del middleware de proxy. Con la confianza
desactivada o desde una conexión directa, obtiene la IP de `REMOTE_ADDR`.
Sigue el contrato de la sección anterior para que el bloqueo por usuario e IP
distinga clientes cuando termines TLS en un proxy.

## Importación y exportación del Excel PIF

La lógica está en `apps/capacitaciones/services/excel_pif.py`. La importación
web (`importar_excel_pif_api`) y el comando `import_matriz_excel` aplican las
mismas defensas antes de escribir nada en la base de datos:

| Control | Límite | Contra |
| --- | --- | --- |
| Extensión y tamaño subido | `.xlsx`/`.xlsm`, 15 MB | Subida de archivos arbitrarios |
| Firma `PK\x03\x04` + `[Content_Types].xml` + `xl/workbook.xml` | — | PDF u otro ZIP renombrado |
| Tamaño descomprimido declarado y partes del ZIP | 50 MB, 1000 partes | Bomba ZIP |
| openpyxl `read_only=True, data_only=True` | — | Consumo de memoria; fórmulas y macros no se evalúan |
| Filas con datos / recorridas, columnas | 5000 / 50000, 200 | Hojas enormes o con huecos gigantes |
| defusedxml (openpyxl lo usa si está instalado) | — | XXE y «billion laughs» |

Todo rechazo responde 400 con un mensaje neutro; el detalle técnico solo queda
en el log (`WARNING`). Importar importes exige
`costos.add_gastocapacitacion` y la denegación revierte toda la importación.
Cada importe se valida con `apps/core/montos.py`; inscribir participantes nuevos
exige `capacitaciones.add_participacion`. Los textos más largos que su columna y las
horas no numéricas, negativas o fuera de rango responden 400 con la fila y la columna; una
celda de horas vacía o en cero sigue valiendo 8. Una fórmula sin
resultado guardado en el archivo también se rechaza, porque se leería como vacía; en el TOTAL
solo se avisa. Las filas sin tipo no son eventos: se omiten sin revisar sus fórmulas. Si el tipo
es una fórmula sin resultado, el archivo se rechaza, porque la fila podría ser un evento. Lo mismo
vale para cada fila de datos cuyo tipo calcula una fórmula matricial o una tabla de datos,
aunque esa fila no exista en el archivo.

En la exportación, `sanitizar_celda()` antepone `'` a todo texto que empiece por
`=`, `+`, `-`, `@`, tabulador o retorno de carro (inyección de fórmulas). Números
y fechas no se tocan. Las 7 columnas de montos (16-22) conservan su posición y
quedan vacías sin `costos.view_gastocapacitacion`. Al reimportar un archivo
exportado, `desanitizar_celda()` quita solo ese primer apóstrofo cuando va seguido
de uno de esos caracteres, así el dato vuelve exacto a la base (y se protege de
nuevo al exportarlo). Un texto como `'Taller'` no cambia.

La plantilla no tiene columnas para certificación, alquiler ni para un «Otro» ejecutado
que sea un gasto real: solo cuentan en el TOTAL. Si los hay, y solo con permiso de montos, la
exportación añade la hoja «Gastos sin columna» con su detalle. La importación no los crea:
avisa (`advertencia`) de todas las filas cuyo evento figura en esa hoja o cuyo TOTAL no
corresponde a sus rubros, para registrarlos en Django Admin. El evento se reconoce por nombre
y fecha; si varios coinciden, por su TOTAL, y si tampoco basta se avisa de todos. Sin esa hoja, un gasto igual al
costo publicado no se puede detectar. El Excel no sirve como copia de seguridad de los gastos.

## seed_users retirado

El comando se conserva como un aviso compatible con scripts antiguos: termina
con `CommandError` sin crear usuarios ni cambiar permisos o contraseñas. Se
eliminaron todas sus contraseñas fijas. Para una base local nueva y autorizada:

```powershell
python manage.py createsuperuser --settings=sigecap.local_settings
```

Este comando es una operación manual que sí agrega una cuenta. No se ejecutó
durante estos cambios. El alta y cambio de contraseñas del panel propio también
aplican los validadores nativos de Django, sin recortar espacios de la contraseña.

## Pruebas reproducibles y E2E aislado

Desde `sigecap/`:

```powershell
python manage.py test apps.core.test_security apps.core.tests apps.core.test_dashboard apps.personas.tests apps.personas.tests_plantillas --settings=sigecap.test_settings --noinput
python manage.py check --settings=sigecap.test_settings
```

Las 76 pruebas de Django (27 nuevas y 49 existentes) usan SQLite en memoria.
Cubren anónimos, normales, staff sin permisos, staff delegado y superusuarios;
denegación por URL directa, aislamiento de cuentas/auditoría, Django Admin,
permisos PIF, reversión de cambios parciales, CSRF tras cambiar cuenta,
configuración sin secretos y comando retirado sin modificaciones.

Los E2E conservan los escenarios anteriores pero usan una fixture de login
real en cada prueba. Se retiraron las contraseñas literales de los tests: la
configuración genera valores aleatorios de prueba. `e2e_server.py` fija siempre
`e2e_settings`, verifica la base en memoria, crea únicamente fixtures efímeras y
escucha en `127.0.0.1:8091`. No reutiliza servidores ni sesiones existentes.
Las trazas están deshabilitadas para no registrar contraseñas introducidas.
No ejecutes el script E2E con otras configuraciones ni contra un servidor real.

Desde la raíz, con dependencias ya instaladas y `python` del entorno virtual:

```powershell
$env:SIGECAP_PYTHON = (Get-Command python).Source
npx playwright test e2e/06_security_access.spec.ts --project="Google Chrome"
```

Resultado: **4 pruebas E2E de seguridad aprobadas**. La suite heredada
`04_auth_and_roles.spec.ts` se ejecutó solo contra memoria: una prueba pasó y
tres fallaron en visibilidad de elementos con la clase `hidden`; la consola
depende del CSS Tailwind externo, cuya aplicación no estuvo disponible en esa
ejecución. No se modificó el diseño para ocultar ese fallo. Los demás escenarios
CRUD E2E no se ejecutaron en esta entrega.

`manage.py check` funciona en local y pruebas. La comprobación `--deploy`, con
configuración de producción y base efímera, solo conserva las advertencias
`security.W005` y `security.W021` sobre subdominios HSTS y preload, decisiones
que requieren conocer el dominio y su infraestructura. WhiteNoise advierte que
no existe aún el directorio local de estáticos recopilados.

## Riesgos y límites pendientes

- Los secretos y contraseñas antiguos pueden permanecer en el historial de Git.
  Si se usaron realmente, un responsable debe rotarlos y revisar las cuentas;
  no se cambiaron ni se comprobó su contenido en bases reales.
- Las fuentes y scripts de CDN siguen siendo dependencias de disponibilidad.
- La identidad docente no tiene una relación explícita con la cuenta Django:
  definir acceso por propietario en portales y encuestas requiere una política
  adicional y no se inventó una asociación entre modelos.
- El proxy HTTPS y la protección de archivos media en el servidor de publicación
  requieren validación en ese entorno. No se ejecutó un despliegue.
- En Windows, la ejecución E2E necesitó detener el servidor temporal propio al
  finalizar para que terminara el runner; no quedó escuchando en el puerto 8091.
- Asociaciones históricas a `IGA004`: antes de la Tarea 8b, guardar en el PIF o
  importar un Excel sin código de proyecto asignaba `IGA004`. Esas capacitaciones
  no se distinguen de las asociadas a propósito y no se modificaron.
- Presupuestos históricos de 2000,00: los proyectos creados automáticamente por el
  PIF o el Excel recibían 2000,00. No se pueden distinguir de una asignación real
  por el importe y no se modificaron.
- Presupuestos históricos de 0,00: antes de `catalogos/0002`, un alta sin
  presupuesto guardaba 0,00. No se distinguen de un cero real y se conservan como
  cero; una persona autorizada puede vaciarlos si no estaban registrados.

### Hallazgos de la auditoría de Codex que quedan abiertos

La auditoría de `nando` en `06922e5` (ronda 2) dio por corregidos los puntos 6
(`personas/0005` y `0006`) y 8 (`catalogos/0004` con los nombres oficiales), y
dejó estos seis hallazgos. Se decidió no corregirlos antes de pasar a `main`:

- **Alta. Edición concurrente de usuarios:** la vista lee el usuario y compara
  el rol antes de abrir la transacción, y luego guarda la instancia completa. Si
  otra edición revoca `is_superuser` entre la lectura y el guardado, el guardado
  tardío puede volver a escribir el valor anterior, aunque solo se cambie el
  correo. Mientras tanto, conviene que un solo superusuario edite cuentas a la vez.
- **Media. Rol «Solo costos» en el panel:** el selector envía vacío como rol
  original porque «Solo costos» no está entre sus opciones, y el servidor lo toma
  como una edición concurrente. Cambiar a otro rol una cuenta «Solo costos» se
  rechaza; se hace desde Django Admin.
- **Media. «Sin horario» valida campos que descarta:** unas horas por sesión
  fraccionarias que hayan quedado en el formulario impiden guardar aunque esté
  elegida esa opción, porque Django valida el campo antes de que `clean()` lo
  vacíe. Hay que borrar ese valor antes de guardar.
- **Media. Nombres abreviados de facultad tras `catalogos/0004`:** si el
  catálogo tenía «Unidad de Ciencias de la Salud», antes «Ciencias de la Salud»
  en el Excel del PIF apuntaba a esa unidad. Con la facultad oficial ya creada,
  el importador rechaza ese nombre abreviado por ambiguo. El nombre oficial
  completo sí funciona.
- **Media. Excepciones en horarios semanales del PIF:** un horario como «los
  lunes excepto el último lunes del mes» se convierte en todos los lunes. La
  fecha final puede caer en el día excluido y, al aceptar la conversión, la
  importación descarta el texto original del horario.
- **Media. Códigos que solo difieren en mayúsculas en el Portal:** la búsqueda
  ignora mayúsculas y toma la primera coincidencia, y la restricción de unicidad
  permite dos códigos así. El Portal puede abrir la ficha equivocada.

## Archivos de esta corrección

- Autorización: `sigecap/apps/core/permissions.py`, `admin.py`, `views.py`;
  `sigecap/apps/catalogos/views.py`, `sigecap/apps/personas/views.py`,
  `sigecap/apps/capacitaciones/views.py`.
- Configuración: `sigecap/sigecap/settings.py`, `environment.py`,
  `local_settings.py`, `test_settings.py`, `e2e_settings.py`;
  `sigecap/.env.example` y `sigecap/docker-compose.yml`.
- Cuentas: `sigecap/apps/capacitaciones/management/commands/seed_users.py`.
- Plantillas: `sigecap/templates/administracion/panel.html` y
  `sigecap/templates/capacitaciones/sistema_gestion.html`. El panel evita consultar
  usuarios o auditoría sin permiso; PIF utiliza capacidades reales y actualiza
  los tokens CSRF después de cambiar de cuenta. También se corrigió un alias de
  consulta del panel que colisionaba con la propiedad `total_inscritos` del modelo.
- Pruebas: `sigecap/apps/core/test_security.py`, `sigecap/e2e_server.py`,
  `e2e/fixtures.ts`, `e2e/06_security_access.spec.ts`, `playwright.config.ts` y los
  cinco `.spec.ts` anteriores, que ahora importan la fixture de autenticación.
- Documentación: `README.md`, `docs/autenticacion.md`, `docs/dashboard.md`,
  `docs/responsive-fichas.md`, `docs/07_DOCUMENTACION_COMPLETA_DEL_SISTEMA.md`
  y este documento. Los comandos locales se expresan de forma portable.

La política usa los [permisos nativos de Django](https://docs.djangoproject.com/en/6.0/topics/auth/default/)
y la configuración sigue su [guía de despliegue](https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/).
