---
name: sigecap-excel-pif
description: Reglas de la importación y exportación del Excel PIF de SIGECAP (services/excel_pif.py, importar_excel_pif_api, exportar_excel_pif, comando import_matriz_excel). Úsala antes de tocar cualquier lectura o escritura de .xlsx.
---

# Excel PIF en SIGECAP

El servicio `sigecap/apps/capacitaciones/services/excel_pif.py` concentra la lectura y escritura de
Excel. Las vistas del módulo gestionan HTTP y comparten la consulta y el serializador PIF con la
exportación. Mantén el procesamiento del libro en el servicio.

## Importación (entrada no confiable)
Siempre en este orden, **antes de escribir nada en la base de datos**:
1. `validar_archivo_excel`: extensión `.xlsx` y tamaño máximo de 15 MB (`MAX_TAMANO_ARCHIVO`).
2. La validación anterior llama a `validar_contenedor_ooxml` para comprobar firma `PK\x03\x04`, `[Content_Types].xml` y `xl/workbook.xml`;
   límite contra zip bomb de 50 MB descomprimidos y 1000 partes. Solo lee el índice del ZIP.
3. `abrir_libro_seguro`: openpyxl con `read_only=True, data_only=True`, y siempre cierra el libro.
4. `validar_dimensiones_hoja`: 5000 filas con datos, 50 000 filas recorridas y 200 columnas.
- Recorre las filas con `iter_rows`, nunca por coordenadas: en `read_only` es muy lento.
- Todo o nada: dentro de `transaction.atomic()`.
- La API responde 400 ante archivos o datos inválidos, 403 ante permisos insuficientes y 500 con
  un mensaje genérico ante errores inesperados. Registra el detalle técnico en el log.
- La vista exige `capacitaciones.add_capacitacion`. Una fila con importes positivos exige también
  `costos.add_gastocapacitacion`. Si falta ese permiso, se revierte toda la importación.
- Las facultades se reconocen con `obtener_facultad()` (`apps/catalogos/facultades.py`), por el nombre
  completo. No busques por las primeras letras: todas empiezan por «Facultad de».
- Aplica `desanitizar_celda()` al leer texto: quita solo el `'` de protección.

## Exportación
- Pasa cada celda de texto por `sanitizar_celda()`, que antepone `'` si el texto empieza por
  `=`, `+`, `-`, `@`, tabulador o retorno de carro (inyección de fórmulas). Números y fechas no cambian.
- Las columnas de montos son de la **16 a la 22** (1-based: `PRIMERA_COLUMNA_MONTOS` y
  `ULTIMA_COLUMNA_MONTOS`). Sin `puede_ver_montos`, quedan vacías pero **en su posición**. No cambies
  el orden ni el número de columnas: la importación depende de ellos.
- `?anio=` limita la exportación a un año. Sin `anio`, con `anio=todos` o con un valor inválido, exporta todo.

El comando `import_matriz_excel` de `sigecap/apps/personas/management/commands/` comparte
validaciones del servicio. Al cambiar esos límites, comprueba ambas entradas.

## Dependencias
- `defusedxml` es obligatorio aunque no se importe: openpyxl lo usa para bloquear XXE y «billion laughs».
  Lo vigila `test_defusedxml_esta_activo_en_openpyxl`; no lo quites.
- No se usa pandas: no lo reintroduzcas.

## Pruebas (en `apps/capacitaciones/tests_excel_pif.py`)
Cuando cambies algo, mantén o añade estos casos:
- Un `.pdf` renombrado a `.xlsx`, un ZIP sin OOXML, demasiadas filas → 400.
- `=HYPERLINK(...)` se exporta como texto (`data_type != 'f'`).
- Ida y vuelta exportar → importar sin pérdida; `'Taller'` no cambia.
- Sin permiso de montos: las columnas 16 a 22 vacías y en su posición.
- La plantilla `docs/plantillas/plantilla_formaciones_sintetica.xlsx` se importa.
