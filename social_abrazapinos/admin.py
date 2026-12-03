"""Configuración del panel de administración de la parte social."""

from django.contrib import admin

from .models import Post, Profile, notificar_publicacion_eliminada


@admin.action(description='Bloquear/ocultar publicaciones seleccionadas')
def ocultar_publicaciones(modeladmin, request, queryset):
    """Oculta temporalmente publicaciones seleccionadas sin borrar contenido ni imagen."""
    queryset.update(is_hidden=True)


@admin.action(description='Volver a mostrar publicaciones seleccionadas')
def mostrar_publicaciones(modeladmin, request, queryset):
    """Restaura la visibilidad normal de las publicaciones moderadas seleccionadas."""
    queryset.update(is_hidden=False)


@admin.register(Post)
class PostAdmin(admin.ModelAdmin):
    """Expone moderación, búsqueda y filtros de estado en Django Admin."""

    list_display = ('title', 'author', 'visibility', 'is_hidden', 'created_at')
    list_filter = ('is_hidden', 'visibility', 'created_at')
    search_fields = ('title', 'content', 'author__username')
    actions = (ocultar_publicaciones, mostrar_publicaciones)

    def delete_model(self, request, obj):
        """Avisa al autor al borrar una publicación desde su ficha administrativa."""
        notificar_publicacion_eliminada(obj, request.user)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        """Avisa a cada autor antes de borrar publicaciones seleccionadas en lote."""
        publicaciones = list(queryset.select_related('author'))
        for publicacion in publicaciones:
            notificar_publicacion_eliminada(publicacion, request.user)
        super().delete_queryset(request, queryset)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    """Configura la gestión de perfiles de usuarios en el panel administrativo."""

    list_display = ('user', 'city', 'created_at')
    search_fields = ('user__username', 'city', 'bio')
