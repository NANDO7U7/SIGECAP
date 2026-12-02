from pathlib import Path
from django import forms

from .models import Evidencia

MAX_EVIDENCIA_BYTES = 10 * 1024 * 1024  # 10 MB

# Mapeo de extensión permitida -> (prefijo binario esperado, MIME verificado en servidor)
FIRMAS_EVIDENCIA = {
    '.pdf': (b'%PDF-', 'application/pdf'),
    '.png': (b'\x89PNG\r\n\x1a\n', 'image/png'),
    '.jpg': (b'\xff\xd8\xff', 'image/jpeg'),
    '.jpeg': (b'\xff\xd8\xff', 'image/jpeg'),
}


class EvidenciaForm(forms.ModelForm):
    """Valida tipo, extensión, tamaño máximo y firma binaria real de evidencias."""

    class Meta:
        model = Evidencia
        fields = ('tipo_evidencia', 'archivo', 'descripcion')
        error_messages = {
            'archivo': {
                'required': 'Debes adjuntar un archivo válido (.pdf, .png, .jpg o .jpeg).',
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mime_verificado = None

    def clean_archivo(self):
        archivo = self.cleaned_data.get('archivo')
        if not archivo:
            raise forms.ValidationError('Debes adjuntar un archivo válido (.pdf, .png, .jpg o .jpeg).')
        if archivo.size <= 0:
            raise forms.ValidationError('El archivo adjunto está vacío.')
        if archivo.size > MAX_EVIDENCIA_BYTES:
            raise forms.ValidationError('El archivo supera el tamaño máximo permitido (10 MB).')

        ext = Path(archivo.name).suffix.lower()
        if ext not in FIRMAS_EVIDENCIA:
            raise forms.ValidationError(
                'Extensión no permitida. Solo se aceptan archivos .pdf, .png, .jpg o .jpeg.'
            )

        firma_esperada, mime_real = FIRMAS_EVIDENCIA[ext]
        archivo.seek(0)
        cabecera = archivo.read(len(firma_esperada))
        archivo.seek(0)
        if not cabecera.startswith(firma_esperada):
            raise forms.ValidationError(
                'El contenido del archivo no corresponde a una firma válida para su extensión.'
            )

        self.mime_verificado = mime_real
        return archivo
