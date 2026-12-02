# Revisión de la primera beta de SIGECAP

## Diagnóstico de Playwright

El informe anterior registró 22 tiempos agotados, repartidos en 11 casos
repetidos en Chrome y Edge. Nueve casos se agotaban al entrar a la consola
PIF desde su preparación. Los otros dos, navegación y descarga Excel,
también pasaban por esa pantalla. La sesión iniciaba con éxito. Dentro del
límite de 12 segundos, navegar desde el login y cargar los recursos
externos de las pantallas consumía el tiempo de las comprobaciones.
Playwright conserva los 30 segundos ya configurados por caso.

| Casos por navegador | Hallazgo y corrección |
| --- | --- |
| Navegación a la consola | La navegación esperaba la carga de recursos externos. La suite funcional usa únicamente el origen local y mantiene la comprobación del encabezado. |
| Cabecera y métricas PIF | El encabezado mostraba PostgreSQL también en SQLite. Ahora indica el motor conectado y el caso verifica SQLite. |
| Pestañas PIF | La visibilidad dependía de Tailwind y la prueba de directorio carecía de un participante de referencia. La clase `hidden` funciona localmente y hay una inscripción sintética. |
| Búsqueda y filtros PIF | Se buscaba Blockchain en una base que contenía otros registros. Ahora se buscan dos cursos sintéticos y se comprueba qué registros distingue el filtro por tipo. |
| Formulario de costos y edición con retiro protegido | Se conserva la comprobación de validaciones, formato USD, guardado y protección de inscripciones. El catálogo y los proyectos de prueba se crean en SQLite en memoria. |
| Privacidad de credenciales y tres roles | Los cuatro casos conservan la comprobación de cambio de sesión y de controles de edición. La solicitud prohibida usa CSRF válido y un encabezado de rol falso para probar autorización del servidor. Se verificó también el rechazo de aprobación para un lector. |
| Exportación Excel | Se llama al endpoint desde una sesión autenticada. La descarga se verifica sin pasar primero por la pantalla PIF. |

El aislamiento de recursos CDN mantiene las pruebas de comportamiento
independientes de la conectividad. La apariencia dependiente de Tailwind en
la consola PIF y la descarga PDF del navegador con jsPDF externo quedan
fuera de esa verificación. El PDF de constancia generado por Django sí
está cubierto en sus pruebas aisladas.

## Resultados y alcance

- **Django:** 108 aprobadas. Cobertura de acreditaciones históricas,
  permisos, USD, Windows y catálogos, entre otras regresiones.
- **Playwright:** 40 aprobadas, 20 en Chrome y 20 en Edge. Sin omitir ni
  deshabilitar casos. La ficha se usó a 1440, 1366, 1024, 768, 390 y 360 px
  en ambos navegadores. Se verificaron inscripción, horas completadas,
  aprobación parcial, corrección, rechazo, aprobación total por lote,
  historial y restricciones de lectura.
- **Windows:** la prueba por lotes detectó el entorno faltante, preparó
  una instalación nueva, aplicó su esquema y bloqueó la creación del
  administrador cuando la entrada estaba redirigida.
- **Base existente:** en copias aisladas se ensayaron la migración y
  la restauración del respaldo. Se conservaron las 240 horas en ocho
  acreditaciones históricas, la inscripción de cero horas y las
  asignaciones de permisos. SQLite pasó la comprobación de integridad
  y de claves foráneas. El SHA-256 de la base real quedó igual.
- **Catálogos:** las dos vistas previas informaron cero faltantes. Se
  verificaron las siete facultades, incluido `FACU`, y las seis áreas
  propuestas, además de `PIF-VIR` activo.

La beta local en Windows con SQLite queda lista para una puesta en marcha
controlada tras la autorización de la migración. La concurrencia en
PostgreSQL requiere una verificación propia si ese motor se usa para la
beta. Sigue el procedimiento de [respaldo y despliegue](aprobacion-horas.md#historial-y-despliegue-posterior).
