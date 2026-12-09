# Dependencias de Python

`sigecap/requirements.txt` declara las dependencias directas y
`sigecap/requirements.lock` fija las directas y transitivas con hashes. El
lock universal conserva marcadores de plataforma, como `tzdata` y `colorama`
en Windows. El objetivo mínimo es Python 3.12, que es también la versión de CI.

Desde `sigecap/`, con un entorno virtual limpio y activado:

```bash
python -m pip install --require-hashes -r requirements.lock
python -m pip check
```

El instalador de Windows usa el mismo lock. Para regenerarlo, instala
`uv==0.13.13` en un entorno de herramientas y ejecuta desde `sigecap/`:

```bash
uv --no-config pip compile --universal --python-version 3.12 --generate-hashes --no-header --output-file requirements.lock requirements.txt
```

`uv` resuelve para Python 3.12 y los entornos superiores compatibles usando
marcadores, sin acoplar el resultado al sistema donde se genera. La regeneración
reutiliza las versiones existentes cuando todavía satisfacen los requisitos.
Usa `--upgrade-package <paquete>` para una actualización deliberada. Revisa el
diff, los cambios de versión y los hashes. CI regenera y exige que el lock en
Git coincida, instala con `--require-hashes` y ejecuta `pip check`.
[Resolución universal de uv](https://docs.astral.sh/uv/concepts/resolution/#universal-resolution).

## Análisis de seguridad

Desde `sigecap/`, con las herramientas de CI (`pip-audit==2.10.1` y
`bandit==1.9.4`) instaladas en un entorno aparte:

```bash
python -m pip_audit --require-hashes -r requirements.lock --progress-spinner off
python -m bandit -r apps sigecap -q -x 'apps/*/migrations,apps/*/tests*.py,apps/*/test_*.py'
```

Ambos análisis siguen siendo informativos en CI. Como política posterior,
se propone bloquear vulnerabilidades de dependencias aplicables y confirmadas
con corrección disponible, y hallazgos nuevos de Bandit de severidad y
confianza altas. Cualquier excepción requeriría un hallazgo concreto, una
justificación, un responsable y una fecha de revisión. Fernando debe aprobar
la política antes de aplicarla.
