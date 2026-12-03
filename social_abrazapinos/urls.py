"""Rutas de la aplicación social."""

from django.urls import path

from . import views

# Cada entrada define una URL pública de la red social y la vista que debe
# procesarla. Los nombres de ruta se usan luego en templates y redirecciones.
urlpatterns = [
    path('', views.VistaInicioSocial.as_view(), name='social_home'),
    # Panel web privado de moderación; endpoints POST verifican permisos de cambio/borrado.
    path('gestion/publicaciones/', views.VistaGestionPublicaciones.as_view(), name='gestion_publicaciones'),
    path('gestion/publicaciones/<int:pk>/moderar/', views.moderar_publicacion, name='moderar_publicacion'),
    path('gestion/publicaciones/<int:pk>/eliminar/', views.eliminar_publicacion_admin, name='eliminar_publicacion_admin'),
    path('profile/', views.VistaPerfilUsuario.as_view(), name='profile'),
    path('profile/edit/', views.VistaEditarPerfil.as_view(), name='edit_profile'),
    # Historial privado de posts propios, incluidas publicaciones ocultas por moderación.
    path('profile/posts/', views.VistaMisPublicaciones.as_view(), name='mis_publicaciones'),
    # Bandeja privada de notificaciones y endpoint POST para alternar likes.
    path('notificaciones/', views.bandeja_notificaciones, name='notificaciones'),
    path('posts/<int:pk>/like/', views.alternar_like_publicacion, name='alternar_like_publicacion'),
    path('profile/<str:username>/add_friend/', views.VistaAgregarAmigo.as_view(), name='add_friend'),
    path('profile/<str:username>/', views.VistaPerfilAjeno.as_view(), name='user_profile'),
    path('posts/new/', views.VistaCrearPublicacion.as_view(), name='create_post'),
    path('posts/<int:pk>/', views.VistaDetallePublicacion.as_view(), name='detalle_publicacion'),
    path('posts/<int:pk>/edit/', views.VistaEditarPublicacion.as_view(), name='editar_publicacion'),
    path('posts/<int:pk>/delete/', views.VistaEliminarPublicacion.as_view(), name='eliminar_publicacion'),
    path('login/', views.VistaIniciarSesion.as_view(), name='login'),
    path('logout/', views.VistaCerrarSesion.as_view(), name='logout'),
    path('register/', views.VistaRegistro.as_view(), name='register'),
]
