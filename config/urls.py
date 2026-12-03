"""Rutas principales del proyecto Django."""

from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.shortcuts import render
from django.urls import include, path

from .views import VistaAdministracion


def landing_page(request):
    """Renderiza la portada principal del club con acceso directo a social y tienda."""
    return render(request, 'landing.html')


urlpatterns = [
    # Portada principal del club con enlaces directos a social y compraventa.
    path('', landing_page, name='home'),
    # Panel central cuyos módulos se muestran según los permisos de cada usuario.
    path('administracion/', VistaAdministracion.as_view(), name='administracion'),
    # Ruta del panel de administración de Django.
    path('admin/', admin.site.urls),
    # Incluye todas las rutas de la parte social de la web.
    path('social/', include('social_abrazapinos.urls')),
    # Incluye todas las rutas de la sección de compraventa.
    path('shop/', include('shop_abrazapinos.urls')),
]

if settings.DEBUG:
    # En desarrollo, Django sirve las imágenes subidas; producción debe usar un storage/servidor de medios.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
