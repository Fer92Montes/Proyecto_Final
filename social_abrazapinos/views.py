"""Vistas de la aplicación social."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.paginator import Paginator
from django.db.models import BooleanField, Count, Exists, OuterRef, Q, Value
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import TemplateView
from django.views.decorators.http import require_GET, require_POST

from .forms import (
    FormularioCambioContrasena,
    FormularioPerfil,
    FormularioPublicacion,
)
from .mixins import MixinContextoPerfil, MixinRequiereAutenticacion
from .models import (
    Friendship,
    LikePublicacion,
    Notificacion,
    Post,
    notificar_publicacion_eliminada,
)
from .services import ServicioSocial


def _destino_autenticacion(request):
    """Recupera únicamente destinos de retorno pertenecientes al mismo sitio."""
    # Se acepta el destino tanto en el formulario POST como al entrar por enlace GET,
    # pero solo si Django confirma que apunta a un host local permitido.
    destino = request.POST.get('next') or request.GET.get('next', '')
    if destino and url_has_allowed_host_and_scheme(
        destino,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return destino
    return ''


class VistaInicioSocial(TemplateView):
    """Muestra el feed principal de la red social."""

    template_name = 'social_abrazapinos/home.html'

    def get_context_data(self, **kwargs):
        """Añade las publicaciones visibles a la plantilla del inicio."""
        # El feed principal usa el servicio compartido para centralizar la lógica de
        # visibilidad y evitar duplicar reglas en cada vista del proyecto.
        contexto = super().get_context_data(**kwargs)
        consulta = self.request.GET.get('q', '').strip()
        publicaciones = ServicioSocial.obtener_publicaciones_visibles(self.request.user)
        publicaciones = publicaciones.annotate(likes_count=Count('likes', distinct=True))
        if self.request.user.is_authenticated:
            publicaciones = publicaciones.annotate(
                user_has_liked=Exists(
                    LikePublicacion.objects.filter(
                        publicacion_id=OuterRef('pk'),
                        usuario=self.request.user,
                    )
                )
            )
        else:
            publicaciones = publicaciones.annotate(
                user_has_liked=Value(False, output_field=BooleanField())
            )
        if consulta:
            # La búsqueda se aplica después de permisos, limitando resultados a posts visibles.
            publicaciones = publicaciones.filter(
                Q(title__icontains=consulta)
                | Q(content__icontains=consulta)
                | Q(author__username__icontains=consulta)
            )
        # Se pagina después de visibilidad y búsqueda para no mezclar resultados no autorizados.
        pagina = Paginator(publicaciones, 6).get_page(self.request.GET.get('page'))
        contexto['posts'] = pagina
        contexto['page_obj'] = pagina
        contexto['search_query'] = consulta
        contexto['result_count'] = pagina.paginator.count
        return contexto


class VistaGestionPublicaciones(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Muestra la cola completa de moderación solo a personal autorizado.

    `test_func` permite entrar a quien tenga permiso de cambio o borrado y el
    contexto oculta cada acción si la cuenta no posee el permiso específico.
    """

    template_name = 'social_abrazapinos/post_management.html'
    login_url = 'login'

    def test_func(self):
        """Autoriza acceso si el usuario puede ocultar/restaurar o eliminar posts."""
        return (
            self.request.user.has_perm('social_abrazapinos.change_post')
            or self.request.user.has_perm('social_abrazapinos.delete_post')
        )

    def get_context_data(self, **kwargs):
        """Entrega autores y permisos individuales para pintar solo acciones permitidas."""
        contexto = super().get_context_data(**kwargs)
        contexto.update({
            'posts': Post.objects.select_related('author').all(),
            'can_moderate_posts': self.request.user.has_perm(
                'social_abrazapinos.change_post'
            ),
            'can_delete_posts': self.request.user.has_perm(
                'social_abrazapinos.delete_post'
            ),
        })
        return contexto


@login_required(login_url='login')
@permission_required('social_abrazapinos.change_post', raise_exception=True)
@require_POST
def moderar_publicacion(request, pk):
    """Oculta o restaura un post con una petición POST protegida por permiso.

    La bandera reversible se guarda directamente y la lógica de visibilidad
    impide que el post suspendido aparezca en feeds, perfiles o detalles públicos.
    """
    publicacion = get_object_or_404(Post, pk=pk)
    accion = request.POST.get('action')
    if accion == 'hide':
        publicacion.is_hidden = True
        mensaje = 'La publicación se ha ocultado.'
    elif accion == 'show':
        publicacion.is_hidden = False
        mensaje = 'La publicación vuelve a estar visible.'
    else:
        messages.error(request, 'La acción de moderación no es válida.')
        return redirect('gestion_publicaciones')
    publicacion.save(update_fields=['is_hidden'])
    messages.success(request, mensaje)
    return redirect('gestion_publicaciones')


@login_required(login_url='login')
@permission_required('social_abrazapinos.delete_post', raise_exception=True)
@require_POST
def eliminar_publicacion_admin(request, pk):
    """Elimina permanentemente un post desde la pantalla de moderación.

    El acceso exige el permiso de borrado, y el signal del modelo limpia su
    imagen asociada para no dejar archivos huérfanos.
    """
    publicacion = get_object_or_404(Post, pk=pk)
    notificar_publicacion_eliminada(publicacion, request.user)
    publicacion.delete()
    messages.success(request, 'La publicación se ha eliminado.')
    return redirect('gestion_publicaciones')


class VistaPerfilUsuario(MixinRequiereAutenticacion, MixinContextoPerfil, TemplateView):
    """Vista privada del perfil del usuario autenticado."""

    template_name = 'social_abrazapinos/profile.html'

    def get_context_data(self, **kwargs):
        """Crea el contexto del perfil personal con amigos y publicaciones."""
        contexto = super().get_context_data(**kwargs)
        contexto.update(self.obtener_contexto_perfil(self.request.user, self.request.user))
        return contexto


class VistaMisPublicaciones(MixinRequiereAutenticacion, TemplateView):
    """Muestra al autor su historial completo, también posts privados u ocultos.

    El queryset siempre se filtra por el usuario de sesión; no acepta un autor
    recibido por URL y así nunca expone publicaciones ajenas.
    """

    template_name = 'social_abrazapinos/my_posts.html'

    def get_context_data(self, **kwargs):
        """Carga las publicaciones propias en orden cronológico descendente."""
        contexto = super().get_context_data(**kwargs)
        contexto['posts'] = Post.objects.filter(author=self.request.user).order_by('-created_at')
        return contexto


class VistaEditarPerfil(MixinRequiereAutenticacion, View):
    """Permite editar los datos del perfil y cambiar la contraseña."""

    template_name = 'social_abrazapinos/edit_profile.html'

    def get(self, request, *args, **kwargs):
        """Renderiza el formulario de edición con los datos actuales del usuario."""
        perfil = ServicioSocial.obtener_perfil_usuario(request.user)
        formulario_perfil = FormularioPerfil(instance=perfil)
        formulario_contraseña = FormularioCambioContrasena(request.user)
        return render(request, self.template_name, {
            'profile_form': formulario_perfil,
            'password_form': formulario_contraseña,
            'profile': perfil,
        })

    def post(self, request, *args, **kwargs):
        """Procesa la actualización del perfil o del cambio de contraseña."""
        # La vista acepta dos formularios en el mismo template: uno para datos del
        # perfil y otro para cambio de contraseña. La clave del submit determina qué
        # bloque se ejecuta.
        perfil = ServicioSocial.obtener_perfil_usuario(request.user)
        formulario_perfil = FormularioPerfil(request.POST or None, instance=perfil)
        formulario_contraseña = FormularioCambioContrasena(request.user, request.POST or None)

        if 'profile_submit' in request.POST and formulario_perfil.is_valid():
            formulario_perfil.save()
            messages.success(request, 'Perfil actualizado correctamente.')
            return redirect('profile')

        if 'password_submit' in request.POST and formulario_contraseña.is_valid():
            formulario_contraseña.save()
            messages.success(request, 'Contraseña cambiada correctamente.')
            return redirect('profile')

        return render(request, self.template_name, {
            'profile_form': formulario_perfil,
            'password_form': formulario_contraseña,
            'profile': perfil,
        })


class VistaCrearPublicacion(MixinRequiereAutenticacion, View):
    """Permite publicar texto y una imagen opcional con visibilidad configurable."""

    template_name = 'social_abrazapinos/post_form.html'

    def get(self, request, *args, **kwargs):
        """Muestra el formulario del post en blanco."""
        return render(request, self.template_name, {'form': FormularioPublicacion()})

    def post(self, request, *args, **kwargs):
        """Valida campos y archivo multipart y asigna el autor desde la sesión."""
        formulario = FormularioPublicacion(request.POST, request.FILES)
        if formulario.is_valid():
            publicacion = formulario.save(commit=False)
            publicacion.author = request.user
            publicacion.save()
            messages.success(request, 'Publicación creada correctamente.')
            return redirect('social_home')
        return render(request, self.template_name, {'form': formulario})


class VistaDetallePublicacion(View):
    """Muestra texto e imagen solo si la política de visibilidad lo permite."""

    template_name = 'social_abrazapinos/post_detail.html'

    def get(self, request, pk, *args, **kwargs):
        """Carga la publicación y valida si el usuario actual puede verla."""
        # Antes de renderizar la vista de detalle, se comprueba la visibilidad de la
        # publicación para evitar que un usuario vea contenido que no debería.
        publicacion = get_object_or_404(
            Post.objects.annotate(likes_count=Count('likes', distinct=True)),
            pk=pk,
        )

        if not publicacion.is_visible_to(request.user if request.user.is_authenticated else None):
            raise Http404('La publicación no está disponible para ti.')

        publicacion.user_has_liked = (
            request.user.is_authenticated
            and LikePublicacion.objects.filter(
                publicacion=publicacion,
                usuario=request.user,
            ).exists()
        )
        return render(request, self.template_name, {'post': publicacion})


@login_required(login_url='login')
@require_POST
def alternar_like_publicacion(request, pk):
    """Añade o retira un like y avisa al autor solo al recibir un like nuevo."""
    publicacion = get_object_or_404(Post, pk=pk)
    if not publicacion.is_visible_to(request.user):
        raise Http404('La publicación no está disponible para ti.')

    like, creado = LikePublicacion.objects.get_or_create(
        publicacion=publicacion,
        usuario=request.user,
    )
    if creado:
        if publicacion.author_id != request.user.pk:
            Notificacion.objects.create(
                destinatario=publicacion.author,
                actor=request.user,
                tipo='like',
                mensaje=f'{request.user.username} indicó que le gusta «{publicacion.title}».',
                url=reverse('detalle_publicacion', args=[publicacion.pk]),
            )
        messages.success(request, 'Has indicado que te gusta esta publicación.')
    else:
        like.delete()
        messages.info(request, 'Has retirado tu like de esta publicación.')

    destino = request.POST.get('next', '')
    if not url_has_allowed_host_and_scheme(
        destino,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        destino = reverse('detalle_publicacion', args=[publicacion.pk])
    return redirect(destino)


@login_required(login_url='login')
@require_GET
def bandeja_notificaciones(request):
    """Muestra el historial privado y marca como leídos los avisos al abrirlo."""
    notificaciones = Notificacion.objects.filter(destinatario=request.user).select_related('actor')
    notificaciones.filter(leida=False).update(leida=True)
    return render(
        request,
        'social_abrazapinos/notifications.html',
        {'notificaciones': notificaciones},
    )


class VistaEditarPublicacion(MixinRequiereAutenticacion, View):
    """Permite al autor actualizar texto, imagen y visibilidad de su publicación."""

    template_name = 'social_abrazapinos/post_form.html'

    def get(self, request, pk, *args, **kwargs):
        """Muestra el formulario rellenado con la publicación actual."""
        publicacion = get_object_or_404(Post, pk=pk)
        if publicacion.author != request.user:
            raise Http404('No tienes permisos para editar esta publicación.')
        return render(request, self.template_name, {'form': FormularioPublicacion(instance=publicacion)})

    def post(self, request, pk, *args, **kwargs):
        """Guarda los campos y/o imagen nuevos sin permitir editar posts ajenos."""
        publicacion = get_object_or_404(Post, pk=pk)
        if publicacion.author != request.user:
            raise Http404('No tienes permisos para editar esta publicación.')

        formulario = FormularioPublicacion(request.POST, request.FILES, instance=publicacion)
        if formulario.is_valid():
            formulario.save()
            messages.success(request, 'Publicación actualizada correctamente.')
            return redirect('detalle_publicacion', pk=publicacion.pk)
        return render(request, self.template_name, {'form': formulario})


class VistaEliminarPublicacion(MixinRequiereAutenticacion, View):
    """Elimina una publicación únicamente si el usuario autenticado es su autor."""

    def post(self, request, pk, *args, **kwargs):
        """Borra la publicación y devuelve al feed principal."""
        publicacion = get_object_or_404(Post, pk=pk)
        if publicacion.author != request.user:
            raise Http404('No tienes permisos para eliminar esta publicación.')

        publicacion.delete()
        messages.success(request, 'Publicación eliminada correctamente.')
        return redirect('social_home')


class VistaPerfilAjeno(View):
    """Muestra el perfil público de un usuario con sus publicaciones visibles."""

    template_name = 'social_abrazapinos/user_profile.html'

    def get(self, request, username, *args, **kwargs):
        """Obtiene el usuario visitado y prepara el contexto de la vista."""
        # La vista del perfil ajeno combina información del usuario, perfil ampliado,
        # amistades y publicaciones visibles para ese visitante concreto.
        usuario_visitado = get_object_or_404(User, username=username)
        perfil = ServicioSocial.obtener_perfil_usuario(usuario_visitado)
        visitante = request.user if request.user.is_authenticated else None
        publicaciones = ServicioSocial.obtener_publicaciones_usuario(usuario_visitado, visitante)
        es_amigo = False

        if request.user.is_authenticated and request.user != usuario_visitado:
            es_amigo = Friendship.are_friends(request.user, usuario_visitado)

        contexto = {
            'profile_user': usuario_visitado,
            'profile': perfil,
            'friends': perfil.friends(),
            'posts': publicaciones,
            'is_friend': es_amigo,
        }
        return render(request, self.template_name, contexto)


class VistaAgregarAmigo(MixinRequiereAutenticacion, View):
    """Añade a un usuario a la lista de amigos del perfil actual."""

    def get(self, request, username, *args, **kwargs):
        """Mantiene la compatibilidad con la antigua navegación por GET."""
        return self._agregar_amigo(request, username)

    def post(self, request, username, *args, **kwargs):
        """Crea la relación de amistad de forma idempotente."""
        return self._agregar_amigo(request, username)

    def _agregar_amigo(self, request, username):
        """Lógica compartida para añadir un amigo y redirigir al perfil visitado."""
        # get_or_create evita duplicados si la misma acción se llama varias veces,
        # mientras que la validación evita relaciones inválidas consigo mismo.
        usuario_objetivo = get_object_or_404(User, username=username)

        if request.user == usuario_objetivo:
            messages.info(request, 'No puedes agregarte a ti mismo como amigo.')
            return redirect('user_profile', username=username)

        Friendship.objects.get_or_create(from_user=request.user, to_user=usuario_objetivo)
        messages.success(request, f'Has añadido a {usuario_objetivo.username} a tu lista de amigos.')
        return redirect('user_profile', username=username)


class VistaIniciarSesion(View):
    """Inicia la sesión del usuario con Django auth."""

    template_name = 'social_abrazapinos/login.html'

    def get(self, request, *args, **kwargs):
        """Muestra el formulario de login si el usuario no está autenticado."""
        # Si ya existe una sesión, se conserva el destino solicitado o se usa el feed.
        if request.user.is_authenticated:
            return redirect(_destino_autenticacion(request) or 'social_home')
        return render(request, self.template_name, {
            'form': AuthenticationForm(),
            'next': _destino_autenticacion(request),
        })

    def post(self, request, *args, **kwargs):
        """Valida credenciales y vuelve al destino solicitado o al feed social."""
        if request.user.is_authenticated:
            return redirect(_destino_autenticacion(request) or 'social_home')

        formulario = AuthenticationForm(request, data=request.POST)
        if formulario.is_valid():
            login(request, formulario.get_user())
            # Se continúa la acción original cuando existe `next`; por defecto, se abre el feed.
            return redirect(_destino_autenticacion(request) or 'social_home')
        return render(request, self.template_name, {
            'form': formulario,
            'next': _destino_autenticacion(request),
        })


class VistaCerrarSesion(View):
    """Cierra la sesión del usuario y devuelve al feed principal."""

    def get(self, request, *args, **kwargs):
        """Cierra la sesión y avisa al usuario del resultado."""
        logout(request)
        messages.info(request, 'Has cerrado sesión correctamente.')
        return redirect('social_home')


class VistaRegistro(View):
    """Registra nuevos usuarios y genera automáticamente su perfil."""

    template_name = 'social_abrazapinos/register.html'

    def get(self, request, *args, **kwargs):
        """Muestra el formulario de alta de usuario."""
        if request.user.is_authenticated:
            return redirect(_destino_autenticacion(request) or 'social_home')
        return render(request, self.template_name, {
            'form': UserCreationForm(),
            'next': _destino_autenticacion(request),
        })

    def post(self, request, *args, **kwargs):
        """Crea la cuenta y redirige al destino solicitado o al feed social."""
        if request.user.is_authenticated:
            return redirect(_destino_autenticacion(request) or 'social_home')

        formulario = UserCreationForm(request.POST)
        if formulario.is_valid():
            usuario = formulario.save()
            ServicioSocial.obtener_perfil_usuario(usuario)
            login(request, usuario)
            messages.success(request, 'Usuario registrado con éxito.')
            # Registro y login automático comparten el mismo destino predeterminado.
            return redirect(_destino_autenticacion(request) or 'social_home')
        return render(request, self.template_name, {
            'form': formulario,
            'next': _destino_autenticacion(request),
        })


# Alias funcional para mantener compatibilidad con el resto del proyecto.
SocialHomeView = VistaInicioSocial
ProfileView = VistaPerfilUsuario
EditProfileView = VistaEditarPerfil
CreatePostView = VistaCrearPublicacion
UserProfileView = VistaPerfilAjeno
AddFriendView = VistaAgregarAmigo
LoginView = VistaIniciarSesion
LogoutView = VistaCerrarSesion
RegisterView = VistaRegistro
PostDetailView = VistaDetallePublicacion
EditPostView = VistaEditarPublicacion
DeletePostView = VistaEliminarPublicacion


def inicio(request):
    """Mantiene la vista principal con nombre en español para uso interno."""
    return VistaInicioSocial.as_view()(request)


def vista_perfil(request):
    """Mantiene la vista de perfil para compatibilidad con llamadas directas."""
    return VistaPerfilUsuario.as_view()(request)


def vista_editar_perfil(request):
    """Mantiene la edición de perfil para compatibilidad con llamadas directas."""
    return VistaEditarPerfil.as_view()(request)


def vista_crear_publicacion(request):
    """Mantiene la creación de posts para compatibilidad con llamadas directas."""
    return VistaCrearPublicacion.as_view()(request)


def vista_perfil_ajeno(request, username):
    """Mantiene la vista de perfil ajeno para compatibilidad con llamadas directas."""
    return VistaPerfilAjeno.as_view()(request, username=username)


def vista_agregar_amigo(request, username):
    """Mantiene la lógica de añadir amigos para compatibilidad con llamadas directas."""
    return VistaAgregarAmigo.as_view()(request, username=username)


def vista_iniciar_sesion(request):
    """Mantiene el login para compatibilidad con llamadas directas."""
    return VistaIniciarSesion.as_view()(request)


def vista_cerrar_sesion(request):
    """Mantiene cierre de sesión para compatibilidad con llamadas directas."""
    return VistaCerrarSesion.as_view()(request)


def vista_registro(request):
    """Mantiene el registro para compatibilidad con llamadas directas."""
    return VistaRegistro.as_view()(request)


# Alias históricos para no romper llamadas antiguas en el proyecto.
home = inicio
profile_view = vista_perfil
edit_profile_view = vista_editar_perfil
create_post_view = vista_crear_publicacion
user_profile_view = vista_perfil_ajeno
add_friend_view = vista_agregar_amigo
login_view = vista_iniciar_sesion
logout_view = vista_cerrar_sesion
register_view = vista_registro
