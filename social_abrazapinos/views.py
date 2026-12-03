"""Vistas de la aplicación social."""

import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import Request, urlopen

from django.contrib import messages
from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db.models import BooleanField, Count, Exists, OuterRef, Q, Value
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.dateparse import parse_date
from django.views import View
from django.views.decorators.cache import never_cache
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
    MeGustaPublicacion,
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
        # La agregación permite mostrar el total sin consultar cada reacción por separado.
        publicaciones = publicaciones.annotate(
            cantidad_me_gusta=Count('me_gusta', distinct=True)
        )
        if self.request.user.is_authenticated:
            publicaciones = publicaciones.annotate(
                usuario_ha_indicado_me_gusta=Exists(
                    MeGustaPublicacion.objects.filter(
                        publicacion_id=OuterRef('pk'),
                        usuario=self.request.user,
                    )
                )
            )
        else:
            publicaciones = publicaciones.annotate(
                usuario_ha_indicado_me_gusta=Value(False, output_field=BooleanField())
            )
        if consulta:
            # La búsqueda se aplica después de permisos, limitando resultados a publicaciones visibles.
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
        """Autoriza acceso si el usuario puede ocultar, restaurar o eliminar publicaciones."""
        return (
            self.request.user.has_perm('social_abrazapinos.change_post')
            or self.request.user.has_perm('social_abrazapinos.delete_post')
        )

    def get_context_data(self, **kwargs):
        """Filtra publicaciones y entrega valores y permisos para el panel.

        El indicador de publicación en Instagram solo controla la interfaz; la vista
        que ejecuta la acción vuelve a exigir el permiso en el servidor.
        """
        contexto = super().get_context_data(**kwargs)
        parametros = self.request.GET
        titulo = parametros.get('titulo', '').strip()
        usuario = parametros.get('usuario', '').strip()
        solo_con_imagen = parametros.get('con_imagen') == 'si'
        fecha_desde_texto = parametros.get('fecha_desde', '').strip()
        fecha_hasta_texto = parametros.get('fecha_hasta', '').strip()

        # Los filtros se aplican al QuerySet antes de enviarlo a la plantilla para
        # que título, autor, imagen y fechas se resuelvan directamente en la base de datos.
        publicaciones = Post.objects.select_related('author').all()
        if titulo:
            publicaciones = publicaciones.filter(title__icontains=titulo)
        if usuario:
            publicaciones = publicaciones.filter(author__username__icontains=usuario)
        if solo_con_imagen:
            publicaciones = publicaciones.exclude(image='')

        # parse_date impide que una fecha manipulada provoque errores del ORM;
        # los límites __date__gte y __date__lte incluyen ambos días indicados.
        fecha_desde = parse_date(fecha_desde_texto) if fecha_desde_texto else None
        fecha_hasta = parse_date(fecha_hasta_texto) if fecha_hasta_texto else None
        errores_filtro = []
        if fecha_desde_texto and fecha_desde is None:
            errores_filtro.append('La fecha inicial no tiene un formato válido.')
        if fecha_hasta_texto and fecha_hasta is None:
            errores_filtro.append('La fecha final no tiene un formato válido.')
        if fecha_desde and fecha_hasta and fecha_desde > fecha_hasta:
            errores_filtro.append('La fecha inicial no puede ser posterior a la fecha final.')
        elif not errores_filtro:
            if fecha_desde:
                publicaciones = publicaciones.filter(created_at__date__gte=fecha_desde)
            if fecha_hasta:
                publicaciones = publicaciones.filter(created_at__date__lte=fecha_hasta)

        contexto.update({
            'publicaciones': publicaciones,
            'cantidad_publicaciones': publicaciones.count(),
            'titulo_filtro': titulo,
            'usuario_filtro': usuario,
            'solo_con_imagen': solo_con_imagen,
            'fecha_desde_filtro': fecha_desde_texto,
            'fecha_hasta_filtro': fecha_hasta_texto,
            'errores_filtro': errores_filtro,
            'url_actual': self.request.get_full_path(),
            'puede_moderar_publicaciones': self.request.user.has_perm(
                'social_abrazapinos.change_post'
            ),
            'puede_compartir_instagram': self.request.user.has_perm(
                'social_abrazapinos.change_post'
            ),
            'puede_eliminar_publicaciones': self.request.user.has_perm(
                'social_abrazapinos.delete_post'
            ),
        })
        return contexto


def _redirigir_a_gestion_publicaciones(request):
    """Vuelve a la lista filtrada solo si el destino es la ruta de gestión local."""
    destino = request.POST.get('next', '')
    if (
        url_has_allowed_host_and_scheme(
            destino,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
        and urlparse(destino).path == reverse('gestion_publicaciones')
    ):
        return redirect(destino)
    return redirect('gestion_publicaciones')


class ErrorPublicacionInstagram(Exception):
    """Error esperado al validar o publicar contenido en Instagram."""


def _url_imagen_publica_instagram(request, publicacion):
    """Construye y valida la URL HTTPS que Meta necesita para descargar la imagen.

    Se prefiere la dirección pública configurada para el despliegue; si el
    almacenamiento ya entrega una URL absoluta, se conserva. Meta no puede
    descargar medios desde localhost ni desde una dirección sin HTTPS.
    """
    url_imagen = publicacion.image.url
    base_publica = getattr(settings, 'INSTAGRAM_URL_BASE_PUBLICA', '').strip()
    if base_publica and not urlparse(url_imagen).scheme:
        url_imagen = urljoin(f'{base_publica.rstrip("/")}/', url_imagen.lstrip('/'))
    elif not urlparse(url_imagen).scheme:
        url_imagen = request.build_absolute_uri(url_imagen)

    url_analizada = urlparse(url_imagen)
    if (
        url_analizada.scheme != 'https'
        or not url_analizada.hostname
        or url_analizada.hostname.lower() in {'localhost', '127.0.0.1', '::1'}
    ):
        raise ErrorPublicacionInstagram(
            'La imagen debe estar disponible en una URL HTTPS pública para que Meta pueda descargarla.'
        )
    return url_imagen


def _enviar_solicitud_graph_instagram(recurso, datos, id_cuenta, token_acceso):
    """Envía un POST autenticado a Graph API sin exponer el token en la URL.

    Los nombres de los recursos, parámetros y campos de respuesta siguen el
    contrato oficial en inglés de Meta; los datos funcionales y errores se
    gestionan en español dentro de la aplicación. Las credenciales se reciben
    para esta llamada y no se guardan en la configuración ni en la base de datos.
    """
    version_api = settings.INSTAGRAM_VERSION_API_GRAPH.strip()
    if not version_api:
        raise ErrorPublicacionInstagram(
            'Falta configurar INSTAGRAM_VERSION_API_GRAPH en el entorno del servidor.'
        )

    url = f'https://graph.facebook.com/{version_api}/{id_cuenta}/{recurso}'
    # Meta exige access_token como parámetro; se envía en el cuerpo HTTPS y no en la URL.
    cuerpo_solicitud = urlencode({**datos, 'access_token': token_acceso}).encode('utf-8')
    solicitud = Request(
        url,
        data=cuerpo_solicitud,
        headers={'Content-Type': 'application/x-www-form-urlencoded'},
        method='POST',
    )
    try:
        # El límite evita mantener ocupada la petición web si Meta no responde.
        with urlopen(solicitud, timeout=20) as respuesta:
            contenido = respuesta.read()
    except HTTPError as error:
        # Meta devuelve detalles JSON para errores HTTP; no se incluye aquí el token.
        contenido = error.read()
        try:
            detalle = json.loads(contenido).get('error', {}).get('message', '')
        except (json.JSONDecodeError, AttributeError):
            detalle = ''
        if not isinstance(detalle, str):
            detalle = ''
        else:
            # Una respuesta externa no debe poder devolver el token en el aviso al administrador.
            detalle = detalle.replace(token_acceso, '[oculto]')
        raise ErrorPublicacionInstagram(
            detalle or f'Meta rechazó la solicitud (HTTP {error.code}).'
        ) from error
    except (URLError, TimeoutError) as error:
        raise ErrorPublicacionInstagram(
            'No se pudo conectar con Meta. Comprueba la conexión e inténtalo de nuevo.'
        ) from error

    try:
        resultado = json.loads(contenido)
    except json.JSONDecodeError as error:
        raise ErrorPublicacionInstagram('Meta devolvió una respuesta no válida.') from error
    if not isinstance(resultado, dict):
        raise ErrorPublicacionInstagram('Meta devolvió una respuesta no válida.')
    return resultado


@login_required(login_url='login')
@permission_required('social_abrazapinos.change_post', raise_exception=True)
@require_GET
def descargar_imagen_para_instagram(request, pk):
    """Entrega la imagen como descarga solo a moderadores autenticados.

    La lectura pasa por el almacenamiento configurado en Django y la respuesta
    fuerza descarga para que el navegador la guarde en el equipo del administrador.
    """
    publicacion = get_object_or_404(Post, pk=pk)
    if not publicacion.image:
        raise Http404('La publicación no tiene imagen.')
    archivo = default_storage.open(publicacion.image.name, 'rb')
    nombre = os.path.basename(publicacion.image.name) or 'publicacion'
    return FileResponse(archivo, as_attachment=True, filename=nombre)


@never_cache
@login_required(login_url='login')
@permission_required('social_abrazapinos.change_post', raise_exception=True)
@require_POST
def compartir_publicacion_instagram(request, pk):
    """Publica una imagen usando credenciales facilitadas solo para esta petición.

    La operación sigue el flujo requerido por Meta: crear primero un contenedor
    de medios con image_url y caption, y publicarlo después con su creation_id.
    Esos nombres ingleses son campos obligatorios del servicio externo. El ID de
    cuenta y token no se guardan en la base de datos ni en la sesión.
    """
    publicacion = get_object_or_404(Post, pk=pk)
    if not publicacion.image:
        messages.error(request, 'No se puede compartir: la publicación no tiene imagen.')
        return _redirigir_a_gestion_publicaciones(request)

    # En producción solo se acepta el token por HTTPS; DEBUG mantiene el flujo
    # disponible para pruebas locales, donde el servidor se ejecuta en localhost.
    if not settings.DEBUG and not request.is_secure():
        messages.error(
            request,
            'La conexión debe usar HTTPS para enviar de forma segura las credenciales de Meta.',
        )
        return _redirigir_a_gestion_publicaciones(request)

    # El identificador de cuenta de Meta es numérico; ambos valores viven solo
    # durante esta petición y se pasan directamente al cliente HTTP de Graph API.
    id_cuenta = request.POST.get('id_cuenta', '').strip()
    token_acceso = request.POST.get('token_acceso', '').strip()
    if not id_cuenta.isascii() or not id_cuenta.isdigit() or not token_acceso:
        messages.error(
            request,
            'Introduce un ID de cuenta numérico y un token de acceso válido de Meta.',
        )
        return _redirigir_a_gestion_publicaciones(request)

    try:
        # La imagen debe ser públicamente accesible para que Meta pueda descargarla.
        url_imagen = _url_imagen_publica_instagram(request, publicacion)
        contenedor = _enviar_solicitud_graph_instagram('media', {
            # image_url y caption son los nombres definidos por la API oficial.
            'image_url': url_imagen,
            'caption': f'{publicacion.title}\n\n{publicacion.content}',
        }, id_cuenta, token_acceso)
        id_contenedor = contenedor.get('id')
        if not id_contenedor:
            raise ErrorPublicacionInstagram(
                'Meta no devolvió el identificador de la publicación preparada.'
            )
        # media_publish confirma la publicación del contenedor creado en el paso anterior.
        resultado = _enviar_solicitud_graph_instagram('media_publish', {
            'creation_id': id_contenedor,
        }, id_cuenta, token_acceso)
        if not resultado.get('id'):
            raise ErrorPublicacionInstagram(
                'Meta no confirmó que la publicación se haya compartido.'
            )
    except ErrorPublicacionInstagram as error:
        # Se comunica el fallo al administrador sin simular una publicación correcta.
        messages.error(request, f'No se pudo compartir en Instagram: {error}')
        return _redirigir_a_gestion_publicaciones(request)

    messages.success(request, 'La publicación con imagen se ha compartido en Instagram.')
    return _redirigir_a_gestion_publicaciones(request)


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
        return _redirigir_a_gestion_publicaciones(request)
    publicacion.save(update_fields=['is_hidden'])
    messages.success(request, mensaje)
    return _redirigir_a_gestion_publicaciones(request)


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
    return _redirigir_a_gestion_publicaciones(request)


class VistaPerfilUsuario(MixinRequiereAutenticacion, MixinContextoPerfil, TemplateView):
    """Vista privada del perfil del usuario autenticado."""

    template_name = 'social_abrazapinos/profile.html'

    def get_context_data(self, **kwargs):
        """Crea el contexto del perfil personal con amigos y publicaciones."""
        contexto = super().get_context_data(**kwargs)
        contexto.update(self.obtener_contexto_perfil(self.request.user, self.request.user))
        return contexto


class VistaMisPublicaciones(MixinRequiereAutenticacion, TemplateView):
    """Muestra al autor su historial completo, también publicaciones privadas u ocultas.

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
            Post.objects.annotate(
                cantidad_me_gusta=Count('me_gusta', distinct=True)
            ),
            pk=pk,
        )

        if not publicacion.is_visible_to(request.user if request.user.is_authenticated else None):
            raise Http404('La publicación no está disponible para ti.')

        publicacion.usuario_ha_indicado_me_gusta = (
            request.user.is_authenticated
            and MeGustaPublicacion.objects.filter(
                publicacion=publicacion,
                usuario=request.user,
            ).exists()
        )
        return render(request, self.template_name, {'post': publicacion})


@login_required(login_url='login')
@require_POST
def alternar_me_gusta_publicacion(request, pk):
    """Añade o retira la reacción «me gusta» y avisa al autor de una reacción nueva.

    Se comprueba primero la visibilidad para impedir que una petición POST directa
    revele o permita reaccionar a publicaciones privadas o moderadas.
    """
    publicacion = get_object_or_404(Post, pk=pk)
    if not publicacion.is_visible_to(request.user):
        raise Http404('La publicación no está disponible para ti.')

    reaccion, creado = MeGustaPublicacion.objects.get_or_create(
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
        reaccion.delete()
        messages.info(request, 'Has retirado tu indicación de que te gusta esta publicación.')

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
        """Guarda los campos o la imagen sin permitir editar publicaciones ajenas."""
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
    """Mantiene la creación de publicaciones para compatibilidad con llamadas directas."""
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
