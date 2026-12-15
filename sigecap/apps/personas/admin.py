from django import forms
from django.contrib import admin

from .formacion import comprobar_avance
from .models import Persona, CompetenciaMatriz, MatriculaMatrizDocente


class MatriculaMatrizForm(forms.ModelForm):
    """Como la Matriz web: el avance de quien terminó la formación no se cambia hasta reactivarlo.

    Solo se comprueba si la matrícula cambia, para que una fila sin tocar del inline no impida
    editar otros datos de la persona.
    """

    class Meta:
        model = MatriculaMatrizDocente
        fields = '__all__'

    def clean(self):
        cleaned_data = super().clean()
        if not self.has_changed():
            return cleaned_data
        if not self.instance._state.adding:  # también la persona a la que pertenecía
            comprobar_avance(Persona.objects.filter(pk=self.instance.persona_id).first())
        comprobar_avance(cleaned_data.get('persona'))
        return cleaned_data


class MatriculaMatrizInline(admin.TabularInline):
    model = MatriculaMatrizDocente
    form = MatriculaMatrizForm
    extra = 1
    autocomplete_fields = ['competencia']

@admin.register(Persona)
class PersonaAdmin(admin.ModelAdmin):
    list_display = ('codigo_empleado', 'nombre_completo', 'tipo_personal', 'tipo_contrato', 'grado_academico', 'facultad', 'activo')
    list_filter = ('tipo_personal', 'tipo_contrato', 'grado_academico', 'facultad', 'activo')
    search_fields = ('codigo_empleado', 'documento_identidad', 'nombres', 'apellidos', 'email_institucional')
    ordering = ('apellidos', 'nombres')
    readonly_fields = ('activo',)  # se cambia en la ficha, que guarda el historial
    inlines = [MatriculaMatrizInline]

@admin.register(CompetenciaMatriz)
class CompetenciaMatrizAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'nombre', 'categoria', 'orden', 'activo')
    list_filter = ('categoria', 'activo')
    search_fields = ('codigo', 'nombre', 'descripcion')
    ordering = ('categoria', 'orden')

@admin.register(MatriculaMatrizDocente)
class MatriculaMatrizDocenteAdmin(admin.ModelAdmin):
    form = MatriculaMatrizForm
    list_display = ('persona', 'competencia', 'estado', 'fecha_completado', 'updated_at')
    list_filter = ('estado', 'competencia__categoria')
    search_fields = ('persona__nombres', 'persona__apellidos', 'persona__codigo_empleado', 'competencia__nombre')
    autocomplete_fields = ['persona', 'competencia']
