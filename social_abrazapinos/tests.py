"""Pruebas del comportamiento social principal de la aplicación."""

from datetime import timedelta
from io import BytesIO
import tempfile
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from shop_abrazapinos.models import LineaPedido, Pedido, Producto

from .models import Friendship, MeGustaPublicacion, Notificacion, Post, Profile


class PruebasAppSocial(TestCase):
    """Comprueba la seguridad del perfil y la visibilidad de contenido entre usuarios."""

    def setUp(self):
        """Prepara usuarios y perfiles usados en las pruebas del feed social."""
        self.user = User.objects.create_user(username='ana', password='Test1234')
        self.friend = User.objects.create_user(username='luis', password='Test1234')
        self.other = User.objects.create_user(username='marta', password='Test1234')
        Profile.objects.get_or_create(user=self.user)
        Profile.objects.get_or_create(user=self.friend)
        Profile.objects.get_or_create(user=self.other)

    def test_profile_requires_login(self):
        """Verifica que un usuario no autenticado no pueda entrar al perfil privado."""
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/social/login/', response.headers.get('Location', ''))

    def test_feed_incluye_salto_accesible_al_contenido(self):
        """Comprueba que teclado y lector de pantalla alcanzan el contenido principal."""
        response = self.client.get(reverse('social_home'))
        self.assertContains(response, 'Saltar al contenido')
        self.assertContains(response, 'id="main-content" tabindex="-1"')

    def test_home_social_enlaza_mis_publicaciones_solo_con_sesion(self):
        """El inicio social da acceso al historial propio sin exponer el enlace."""
        response_anonima = self.client.get(reverse('social_home'))
        self.assertNotContains(response_anonima, reverse('mis_publicaciones'))

        self.client.force_login(self.user)
        response_autenticada = self.client.get(reverse('social_home'))
        self.assertContains(response_autenticada, reverse('mis_publicaciones'))
        self.assertContains(response_autenticada, 'Mis publicaciones')

    def test_busqueda_feed_filtra_solo_publicaciones_visibles(self):
        """Busca texto del feed sin saltarse las reglas de visibilidad del servicio."""
        Post.objects.create(
            author=self.user,
            title='Palabra pública',
            content='Descripción indexable',
            visibility='public',
        )
        Post.objects.create(
            author=self.other,
            title='Palabra confidencial',
            content='No debe aparecer a visitantes',
            visibility='private',
        )

        response = self.client.get(reverse('social_home'), {'q': 'Palabra'})

        self.assertContains(response, 'Palabra pública')
        self.assertNotContains(response, 'Palabra confidencial')
        self.assertEqual(response.context['result_count'], 1)
        self.assertEqual(response.context['search_query'], 'Palabra')

    def test_publicacion_oculta_no_es_visible_ni_para_su_autor(self):
        """La moderación oculta publicaciones del feed, perfil y detalle."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Publicación bloqueada',
            content='Contenido moderado',
            visibility='public',
            is_hidden=True,
        )

        self.client.force_login(self.user)
        response_feed = self.client.get(reverse('social_home'))
        response_detalle = self.client.get(reverse('detalle_publicacion', args=[publicacion.pk]))

        self.assertNotContains(response_feed, publicacion.title)
        self.assertEqual(response_feed.context['result_count'], 0)
        self.assertEqual(response_detalle.status_code, 404)

    def test_me_gusta_notifica_al_autor_y_bandeja_marca_como_leido(self):
        """Una reacción nueva avisa al autor, puede retirarse y la bandeja limpia el contador."""
        publicacion = Post.objects.create(
            author=self.friend,
            title='Ruta con reacciones',
            content='Una ruta pública.',
            visibility='public',
        )
        self.client.force_login(self.user)
        url_reaccion = reverse('alternar_me_gusta_publicacion', args=[publicacion.pk])

        respuesta = self.client.post(url_reaccion, {'next': reverse('social_home')})

        self.assertRedirects(respuesta, reverse('social_home'))
        self.assertTrue(
            MeGustaPublicacion.objects.filter(publicacion=publicacion, usuario=self.user).exists()
        )
        aviso = Notificacion.objects.get(destinatario=self.friend, tipo='like')
        self.assertEqual(aviso.actor, self.user)
        self.assertIn(publicacion.title, aviso.mensaje)

        self.client.force_login(self.friend)
        respuesta_feed = self.client.get(reverse('social_home'))
        self.assertEqual(respuesta_feed.context['notificaciones_no_leidas'], 1)
        self.assertContains(respuesta_feed, '1 sin leer')
        respuesta_bandeja = self.client.get(reverse('notificaciones'))
        self.assertContains(respuesta_bandeja, aviso.mensaje)
        self.assertEqual(respuesta_bandeja.context['notificaciones_no_leidas'], 0)
        aviso.refresh_from_db()
        self.assertTrue(aviso.leida)

        self.client.force_login(self.user)
        self.client.post(url_reaccion, {'next': reverse('social_home')})
        self.assertFalse(
            MeGustaPublicacion.objects.filter(publicacion=publicacion, usuario=self.user).exists()
        )
        self.assertEqual(Notificacion.objects.filter(destinatario=self.friend).count(), 1)

    def test_no_se_puede_reaccionar_a_publicaciones_que_no_son_visibles(self):
        """El endpoint aplica privacidad y moderación también a peticiones POST directas."""
        publicacion = Post.objects.create(
            author=self.friend,
            title='Publicación privada',
            content='Solo amigos.',
            visibility='private',
        )
        self.client.force_login(self.user)

        respuesta = self.client.post(
            reverse('alternar_me_gusta_publicacion', args=[publicacion.pk]),
        )

        self.assertEqual(respuesta.status_code, 404)
        self.assertFalse(MeGustaPublicacion.objects.filter(publicacion=publicacion).exists())
        self.assertFalse(Notificacion.objects.exists())

    def test_borrado_por_moderacion_notifica_al_autor(self):
        """La moderación informa al autor y no depende de que el post aún exista."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Publicación retirada',
            content='La publicación será moderada.',
        )
        administrador = User.objects.create_superuser(
            username='admin_borrado',
            email='admin-borrado@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        respuesta = self.client.post(
            reverse('eliminar_publicacion_admin', args=[publicacion.pk]),
        )

        self.assertRedirects(respuesta, reverse('gestion_publicaciones'))
        self.assertFalse(Post.objects.filter(pk=publicacion.pk).exists())
        aviso = Notificacion.objects.get(destinatario=self.user, tipo='publicacion_borrada')
        self.assertIn(publicacion.title, aviso.mensaje)

    def test_acciones_instagram_solo_se_muestran_a_moderadores_y_con_imagen(self):
        """Las acciones de Instagram requieren imagen y el permiso administrativo."""
        publicacion_con_imagen = Post.objects.create(
            author=self.user,
            title='Publicación con foto',
            content='Texto de la publicación.',
            image='publicaciones/ruta.jpg',
        )
        Post.objects.create(
            author=self.user,
            title='Publicación sin foto',
            content='Solo texto.',
        )
        self.client.force_login(self.user)
        respuesta_sin_permiso = self.client.get(reverse('gestion_publicaciones'))
        self.assertEqual(respuesta_sin_permiso.status_code, 403)

        administrador = User.objects.create_user(username='moderador_instagram', password='Clave123!')
        permiso = Permission.objects.get(
            content_type__app_label='social_abrazapinos',
            codename='change_post',
        )
        administrador.user_permissions.add(permiso)
        self.client.force_login(administrador)

        respuesta = self.client.get(reverse('gestion_publicaciones'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Preparar para Instagram')
        self.assertContains(respuesta, 'Compartir con Instagram')
        self.assertContains(
            respuesta,
            reverse('descargar_imagen_instagram', args=[publicacion_con_imagen.pk]),
        )
        post_sin_imagen = Post.objects.get(title='Publicación sin foto')
        self.assertNotContains(
            respuesta,
            reverse('compartir_publicacion_instagram', args=[post_sin_imagen.pk]),
        )
        self.assertContains(respuesta, 'Pasos manuales')
        self.assertContains(respuesta, 'Publicación directa')

    def test_descarga_preparada_para_instagram_exige_permiso_de_moderacion(self):
        """La descarga protegida solo se sirve a usuarios con permiso change_post."""
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            publicacion = Post.objects.create(
                author=self.user,
                title='Foto protegida',
                content='Contenido',
                image=SimpleUploadedFile(
                    'protegida.jpg',
                    b'contenido-de-imagen-de-prueba',
                    content_type='image/jpeg',
                ),
            )
            self.client.force_login(self.friend)

            respuesta_sin_permiso = self.client.get(
                reverse('descargar_imagen_instagram', args=[publicacion.pk]),
            )
            self.assertEqual(respuesta_sin_permiso.status_code, 403)

            administrador = User.objects.create_superuser(
                username='admin_descarga',
                email='descarga@example.com',
                password='ClaveSegura123!',
            )
            self.client.force_login(administrador)
            respuesta_autorizada = self.client.get(
                reverse('descargar_imagen_instagram', args=[publicacion.pk]),
            )
            self.assertEqual(respuesta_autorizada.status_code, 200)
            self.assertEqual(
                respuesta_autorizada['Content-Disposition'],
                'attachment; filename="protegida.jpg"',
            )
            respuesta_autorizada.close()

    @override_settings(
        INSTAGRAM_VERSION_API_GRAPH='vXX.0',
        INSTAGRAM_URL_BASE_PUBLICA='https://abrazapinos.example',
    )
    @patch('social_abrazapinos.views.urlopen')
    def test_compartir_instagram_publica_imagen_y_descripcion_con_meta(self, urlopen):
        """La acción administrativa crea el contenedor y luego lo publica en Meta."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Ruta en Instagram',
            content='Texto para compartir.',
            image='publicaciones/ruta.jpg',
        )
        urlopen.side_effect = [
            BytesIO(b'{"id":"contenedor-prueba"}'),
            BytesIO(b'{"id":"publicacion-prueba"}'),
        ]
        administrador = User.objects.create_superuser(
            username='admin_compartir',
            email='compartir@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        respuesta = self.client.post(
            reverse('compartir_publicacion_instagram', args=[publicacion.pk]),
            {
                'id_cuenta': '123456789',
                'token_acceso': 'token-prueba-no-real',
            },
            secure=True,
            follow=True,
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertRedirects(
            respuesta,
            reverse('gestion_publicaciones'),
            fetch_redirect_response=False,
        )
        self.assertEqual(urlopen.call_count, 2)
        solicitud_contenedor = urlopen.call_args_list[0].args[0]
        solicitud_publicacion = urlopen.call_args_list[1].args[0]
        self.assertNotIn('token-prueba-no-real', solicitud_contenedor.full_url)
        self.assertIn(b'access_token=token-prueba-no-real', solicitud_contenedor.data)
        self.assertIn(b'access_token=token-prueba-no-real', solicitud_publicacion.data)
        self.assertIn(b'image_url=https%3A%2F%2Fabrazapinos.example%2Fmedia%2Fpublicaciones%2Fruta.jpg', solicitud_contenedor.data)
        self.assertIn(b'Ruta+en+Instagram', solicitud_contenedor.data)
        self.assertIn(b'creation_id=contenedor-prueba', solicitud_publicacion.data)
        self.assertContains(respuesta, 'se ha compartido en Instagram')

    @patch('social_abrazapinos.views.urlopen')
    def test_compartir_instagram_rechaza_credenciales_ausentes_sin_llamar_a_meta(self, urlopen):
        """Sin ID o token el endpoint informa al administrador y no llama a Meta."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Foto sin credenciales',
            content='Texto.',
            image='publicaciones/foto.jpg',
        )
        administrador = User.objects.create_superuser(
            username='admin_sin_instagram',
            email='sin-instagram@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        with override_settings(
            INSTAGRAM_VERSION_API_GRAPH='vXX.0',
            INSTAGRAM_URL_BASE_PUBLICA='https://abrazapinos.example',
        ):
            respuesta = self.client.post(
                reverse('compartir_publicacion_instagram', args=[publicacion.pk]),
                secure=True,
                follow=True,
            )

        self.assertContains(respuesta, 'Introduce un ID de cuenta numérico y un token de acceso')
        self.assertNotContains(respuesta, 'token-prueba-no-real')
        urlopen.assert_not_called()

    @patch('social_abrazapinos.views.urlopen')
    def test_compartir_instagram_informa_si_falta_version_configurada(self, urlopen):
        """La versión de Graph API se mantiene en servidor y se valida antes de llamar a Meta."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Foto sin versión',
            content='Texto.',
            image='publicaciones/foto.jpg',
        )
        administrador = User.objects.create_superuser(
            username='admin_sin_version',
            email='sin-version@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        with override_settings(
            INSTAGRAM_VERSION_API_GRAPH='',
            INSTAGRAM_URL_BASE_PUBLICA='https://abrazapinos.example',
        ):
            respuesta = self.client.post(
                reverse('compartir_publicacion_instagram', args=[publicacion.pk]),
                {
                    'id_cuenta': '123456789',
                    'token_acceso': 'token-prueba-no-real',
                },
                secure=True,
                follow=True,
            )

        self.assertContains(respuesta, 'INSTAGRAM_VERSION_API_GRAPH')
        urlopen.assert_not_called()

    @override_settings(DEBUG=False)
    @patch('social_abrazapinos.views.urlopen')
    def test_compartir_instagram_exige_https_en_produccion(self, urlopen):
        """En producción no se procesan credenciales enviadas por una conexión HTTP."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Foto sin conexión segura',
            content='Texto.',
            image='publicaciones/foto.jpg',
        )
        administrador = User.objects.create_superuser(
            username='admin_http_instagram',
            email='http-instagram@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        respuesta = self.client.post(
            reverse('compartir_publicacion_instagram', args=[publicacion.pk]),
            {
                'id_cuenta': '123456789',
                'token_acceso': 'token-prueba-no-real',
            },
            follow=True,
        )

        self.assertContains(respuesta, 'La conexión debe usar HTTPS')
        self.assertNotContains(respuesta, 'token-prueba-no-real')
        urlopen.assert_not_called()

    def test_administrador_puede_ocultar_y_restaurar_publicaciones(self):
        """Las acciones del panel bloquean y vuelven a mostrar publicaciones."""
        administrador = User.objects.create_superuser(
            username='admin_social',
            email='admin@example.com',
            password='ClaveSegura123!',
        )
        publicacion = Post.objects.create(
            author=self.user,
            title='Publicación moderable',
            content='Contenido público',
            visibility='public',
        )
        self.client.force_login(administrador)
        url_admin = reverse('admin:social_abrazapinos_post_changelist')

        respuesta_ocultar = self.client.post(url_admin, {
            'action': 'ocultar_publicaciones',
            '_selected_action': [publicacion.pk],
            'index': 0,
        })
        publicacion.refresh_from_db()
        self.assertEqual(respuesta_ocultar.status_code, 302)
        self.assertTrue(publicacion.is_hidden)
        self.assertFalse(Notificacion.objects.filter(destinatario=self.user).exists())

        respuesta_mostrar = self.client.post(url_admin, {
            'action': 'mostrar_publicaciones',
            '_selected_action': [publicacion.pk],
            'index': 0,
        })
        publicacion.refresh_from_db()
        self.assertEqual(respuesta_mostrar.status_code, 302)
        self.assertFalse(publicacion.is_hidden)
        self.assertFalse(Notificacion.objects.filter(destinatario=self.user).exists())

    def test_pantalla_de_moderacion_solo_aparece_y_abre_con_permiso(self):
        """La moderación se centraliza en Administración y exige permisos."""
        respuesta_anonima = self.client.get(reverse('gestion_publicaciones'))
        self.assertEqual(respuesta_anonima.status_code, 302)

        self.client.force_login(self.user)
        respuesta_sin_permiso = self.client.get(reverse('gestion_publicaciones'))
        self.assertEqual(respuesta_sin_permiso.status_code, 403)
        self.assertNotContains(self.client.get(reverse('social_home')), 'Administración')

        administrador = User.objects.create_superuser(
            username='admin_moderacion',
            email='admin@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)
        respuesta_autorizada = self.client.get(reverse('gestion_publicaciones'))
        self.assertEqual(respuesta_autorizada.status_code, 200)
        respuesta_inicio = self.client.get(reverse('social_home'))
        self.assertContains(respuesta_inicio, 'Administración')
        self.assertContains(respuesta_inicio, reverse('administracion'))
        respuesta_panel = self.client.get(reverse('administracion'))
        self.assertContains(respuesta_panel, 'Gestionar publicaciones')

    def test_dialogo_instagram_solicita_credenciales_solo_a_moderadores(self):
        """El panel muestra el formulario temporal de credenciales solo a moderadores."""
        Post.objects.create(
            author=self.user,
            title='Publicación con imagen',
            content='Contenido para Instagram',
            image='publicaciones/imagen.jpg',
        )
        self.client.force_login(self.user)
        respuesta_sin_permiso = self.client.get(reverse('gestion_publicaciones'))
        self.assertEqual(respuesta_sin_permiso.status_code, 403)

        administrador = User.objects.create_superuser(
            username='admin_dialogo_instagram',
            email='dialogo-instagram@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)
        respuesta = self.client.get(reverse('gestion_publicaciones'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'name="id_cuenta"')
        self.assertContains(respuesta, 'name="token_acceso"')
        self.assertContains(respuesta, 'type="password"')
        self.assertContains(respuesta, 'no se guardarán')

    def test_gestion_publicaciones_filtra_por_titulo_usuario_imagen_y_fechas(self):
        """Combina filtros del panel, aplica rango de fechas y conserva la URL al moderar."""
        coincidencia = Post.objects.create(
            author=self.user,
            title='Ruta nocturna',
            content='Publicación con imagen.',
            image='publicaciones/ruta.jpg',
        )
        Post.objects.create(
            author=self.user,
            title='Ruta sin imagen',
            content='No debe coincidir con el filtro de imagen.',
        )
        Post.objects.create(
            author=self.friend,
            title='Ruta nocturna de Luis',
            content='No debe coincidir con el filtro de usuario.',
            image='publicaciones/luis.jpg',
        )
        publicacion_antigua = Post.objects.create(
            author=self.user,
            title='Ruta antigua',
            content='No debe coincidir con el rango de fechas.',
            image='publicaciones/antigua.jpg',
        )
        Post.objects.filter(pk=publicacion_antigua.pk).update(
            created_at=timezone.now() - timedelta(days=2),
        )
        administrador = User.objects.create_superuser(
            username='admin_filtros',
            email='filtros@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)
        fecha_hoy = timezone.localdate().isoformat()
        parametros = {
            'titulo': 'Ruta',
            'usuario': self.user.username,
            'con_imagen': 'si',
            'fecha_desde': fecha_hoy,
            'fecha_hasta': fecha_hoy,
        }

        respuesta = self.client.get(reverse('gestion_publicaciones'), parametros)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, coincidencia.title)
        self.assertNotContains(respuesta, 'Ruta sin imagen')
        self.assertNotContains(respuesta, 'Ruta nocturna de Luis')
        self.assertNotContains(respuesta, 'Ruta antigua')
        self.assertEqual(respuesta.context['cantidad_publicaciones'], 1)
        self.assertTrue(respuesta.context['solo_con_imagen'])

        url_filtrada = respuesta.wsgi_request.get_full_path()
        respuesta_moderar = self.client.post(
            reverse('moderar_publicacion', args=[coincidencia.pk]),
            {'action': 'hide', 'next': url_filtrada},
        )

        self.assertRedirects(respuesta_moderar, url_filtrada)
        coincidencia.refresh_from_db()
        self.assertTrue(coincidencia.is_hidden)

    def test_gestion_publicaciones_informa_de_fechas_invalidas_sin_error_500(self):
        """Una fecha manipulada en la URL produce un aviso y no rompe el panel."""
        administrador = User.objects.create_superuser(
            username='admin_fecha_invalida',
            email='fecha@example.com',
            password='ClaveSegura123!',
        )
        self.client.force_login(administrador)

        respuesta = self.client.get(
            reverse('gestion_publicaciones'),
            {'fecha_desde': 'fecha-invalida'},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'La fecha inicial no tiene un formato válido.')

    def test_feed_social_pagina_seis_publicaciones_y_conserva_busqueda(self):
        """Comprueba seis publicaciones por página y retención de q entre páginas."""
        for numero in range(8):
            Post.objects.create(
                author=self.user,
                title=f'Ruta comunitaria {numero}',
                content='Publicación de senderismo para comprobar el paginador.',
                visibility='public',
            )

        response = self.client.get(reverse('social_home'), {'q': 'senderismo', 'page': '2'})

        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertEqual(len(response.context['posts']), 2)
        self.assertEqual(response.context['result_count'], 8)
        self.assertEqual(response.context['search_query'], 'senderismo')
        self.assertContains(response, 'aria-label="Paginación de publicaciones"')
        self.assertContains(response, '?q=senderismo&amp;page=1')

    def test_authenticated_user_can_access_profile(self):
        """Comprueba que un usuario autenticado puede ver su perfil privado."""
        self.client.login(username='ana', password='Test1234')
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)

    def test_perfil_muestra_historial_completo_solo_del_usuario(self):
        """El perfil enlaza pedidos de todos los estados, pero no pedidos ajenos."""
        producto = Producto.objects.create(
            name='Camiseta del club',
            description='Camiseta técnica.',
            price='25.00',
            stock=4,
            requires_size=True,
        )
        pedido_pagado = Pedido.objects.create(
            usuario=self.user,
            destinatario='Ana',
            direccion='Calle 1',
            ciudad='Baza',
            provincia='Granada',
            codigo_postal='18800',
            pais='España',
            metodo_pago='stripe',
            total='50.00',
            estado='pagado',
        )
        LineaPedido.objects.create(
            pedido=pedido_pagado,
            producto=producto,
            nombre_producto='Camiseta del club',
            precio_unitario='25.00',
            cantidad=2,
            talla='M',
        )
        pedido_pendiente = Pedido.objects.create(
            usuario=self.user,
            destinatario='Ana',
            direccion='Calle 1',
            ciudad='Baza',
            provincia='Granada',
            codigo_postal='18800',
            pais='España',
            metodo_pago='stripe',
            total='25.00',
            estado='pendiente_pago',
        )
        LineaPedido.objects.create(
            pedido=pedido_pendiente,
            producto=producto,
            nombre_producto='Pedido sin pagar',
            precio_unitario='25.00',
            cantidad=1,
        )
        pedido_ajeno = Pedido.objects.create(
            usuario=self.friend,
            destinatario='Luis',
            direccion='Calle 2',
            ciudad='Baza',
            provincia='Granada',
            codigo_postal='18800',
            pais='España',
            metodo_pago='stripe',
            total='25.00',
            estado='pagado',
        )
        LineaPedido.objects.create(
            pedido=pedido_ajeno,
            producto=producto,
            nombre_producto='Compra de otra persona',
            precio_unitario='25.00',
            cantidad=1,
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse('profile'))

        self.assertContains(response, 'Historial de compras')
        self.assertContains(response, reverse('historial_compras'))
        self.assertNotContains(response, 'Pedido #{}'.format(pedido_pagado.pk))

    def test_detalle_pedido_completo_es_privado_para_el_propietario(self):
        """El detalle muestra líneas y entrega, y bloquea a usuarios ajenos."""
        producto = Producto.objects.create(
            name='Maillot',
            description='Maillot del club.',
            price='30.00',
            stock=0,
            requires_size=True,
        )
        pedido = Pedido.objects.create(
            usuario=self.user,
            destinatario='Ana Ejemplo',
            direccion='Calle de la Sierra 12',
            ciudad='Baza',
            provincia='Granada',
            codigo_postal='18800',
            pais='España',
            telefono='600123123',
            metodo_pago='stripe',
            total='60.00',
            estado='cancelado',
        )
        LineaPedido.objects.create(
            pedido=pedido,
            producto=producto,
            nombre_producto='Maillot',
            precio_unitario='30.00',
            cantidad=2,
            talla='XL',
        )

        self.client.force_login(self.user)
        respuesta = self.client.get(reverse('detalle_pedido', args=[pedido.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Pedido #{}'.format(pedido.pk))
        self.assertContains(respuesta, 'Talla: XL')
        self.assertContains(respuesta, 'Calle de la Sierra 12')
        self.assertContains(respuesta, '60.00')

        self.client.force_login(self.friend)
        self.assertEqual(
            self.client.get(reverse('detalle_pedido', args=[pedido.pk])).status_code,
            404,
        )

    def test_mis_publicaciones_muestra_historial_propio_incluidas_ocultas(self):
        """La página privada lista publicaciones propias, incluso las ocultas, y nada ajeno."""
        Post.objects.create(
            author=self.user,
            title='Mi publicación visible',
            content='Contenido propio',
            visibility='public',
        )
        Post.objects.create(
            author=self.user,
            title='Mi publicación oculta',
            content='Contenido propio moderado',
            visibility='public',
            is_hidden=True,
        )
        Post.objects.create(
            author=self.friend,
            title='Publicación de otra persona',
            content='No debe aparecer',
            visibility='public',
        )
        self.client.force_login(self.user)

        respuesta = self.client.get(reverse('mis_publicaciones'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Mi publicación visible')
        self.assertContains(respuesta, 'Mi publicación oculta')
        self.assertContains(respuesta, 'Oculta por moderación')
        self.assertNotContains(respuesta, 'Publicación de otra persona')
        self.assertContains(self.client.get(reverse('profile')), 'Ver mis publicaciones')

    def test_publicacion_admite_subir_y_reemplazar_imagen(self):
        """Crear y editar aceptan imagen y eliminan el archivo reemplazado."""
        def imagen_png(nombre, color):
            """Crea una carga PNG pequeña para probar el almacenamiento de imágenes."""
            buffer = BytesIO()
            Image.new('RGB', (2, 2), color=color).save(buffer, format='PNG')
            return SimpleUploadedFile(nombre, buffer.getvalue(), content_type='image/png')

        self.client.force_login(self.user)
        with tempfile.TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root):
            respuesta_crear = self.client.post(
                reverse('create_post'),
                {
                    'title': 'Ruta con fotografía',
                    'content': 'Una imagen de la ruta.',
                    'visibility': 'public',
                    'image': imagen_png('ruta.png', 'red'),
                },
            )
            self.assertEqual(respuesta_crear.status_code, 302)
            publicacion = Post.objects.get(title='Ruta con fotografía')
            imagen_anterior = publicacion.image.name
            self.assertTrue(publicacion.image.storage.exists(imagen_anterior))

            respuesta_formulario = self.client.get(
                reverse('editar_publicacion', args=[publicacion.pk]),
            )
            self.assertContains(respuesta_formulario, publicacion.image.url)
            respuesta_editar = self.client.post(
                reverse('editar_publicacion', args=[publicacion.pk]),
                {
                    'title': publicacion.title,
                    'content': 'Descripción actualizada.',
                    'visibility': 'friends',
                    'image': imagen_png('ruta-nueva.png', 'blue'),
                },
            )
            self.assertEqual(respuesta_editar.status_code, 302)
            publicacion.refresh_from_db()
            self.assertNotEqual(publicacion.image.name, imagen_anterior)
            self.assertFalse(publicacion.image.storage.exists(imagen_anterior))
            self.assertTrue(publicacion.image.storage.exists(publicacion.image.name))

            self.client.force_login(self.friend)
            self.assertEqual(
                self.client.get(reverse('detalle_publicacion', args=[publicacion.pk])).status_code,
                404,
            )
            self.client.force_login(self.user)
            self.assertContains(
                self.client.get(reverse('detalle_publicacion', args=[publicacion.pk])),
                publicacion.image.url,
            )
            nombre_imagen_final = publicacion.image.name
            publicacion.delete()
            self.assertFalse(publicacion.image.storage.exists(nombre_imagen_final))

    def test_login_y_registro_sin_destino_vuelven_al_feed_social(self):
        """Comprueba que el feed es el destino predeterminado tras autenticarse."""
        respuesta_login = self.client.post(
            reverse('login'),
            {'username': 'ana', 'password': 'Test1234'},
        )
        self.assertRedirects(respuesta_login, reverse('social_home'), fetch_redirect_response=False)

        self.client.logout()
        respuesta_registro = self.client.post(
            reverse('register'),
            {
                'username': 'nueva_usuaria',
                'password1': 'ClaveSegura123!Otra',
                'password2': 'ClaveSegura123!Otra',
            },
        )
        self.assertRedirects(respuesta_registro, reverse('social_home'), fetch_redirect_response=False)

    def test_friend_relationship_and_friend_visibility(self):
        """Valida que la relación de amistad y la visibilidad de publicaciones funcionan."""
        self.client.login(username='ana', password='Test1234')
        response = self.client.get(reverse('add_friend', args=['luis']))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Friendship.objects.filter(from_user=self.user, to_user=self.friend).exists())

        Post.objects.create(
            author=self.friend,
            title='Post de amigo',
            content='Contenido visible para amigos',
            visibility='friends',
        )

        response = self.client.get(reverse('social_home'))
        self.assertContains(response, 'Post de amigo')

    def test_post_detail_is_accessible(self):
        """Comprueba que una publicación pública tiene una vista detallada accesible."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Detalle de prueba',
            content='Contenido completo de la publicación',
            visibility='public',
        )

        response = self.client.get(reverse('detalle_publicacion', args=[publicacion.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Detalle de prueba')
        self.assertContains(response, 'Contenido completo de la publicación')

    def test_product_detail_is_accessible(self):
        """Comprueba que un producto tiene una vista detallada correcta."""
        producto = Producto.objects.create(
            name='Bicicleta de prueba',
            description='Una bicicleta para ver su detalle',
            price='499.99',
            stock=5,
        )

        response = self.client.get(reverse('detalle_producto', args=[producto.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Bicicleta de prueba')
        self.assertContains(response, '499.99')

    def test_mis_publicaciones_include_detail_link(self):
        """El perfil enlaza al historial de publicaciones y este a cada detalle."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Publicación del perfil',
            content='Contenido con detalle disponible',
            visibility='public',
        )

        self.client.login(username='ana', password='Test1234')
        response = self.client.get(reverse('profile'))
        self.assertContains(response, reverse('mis_publicaciones'))
        respuesta_publicaciones = self.client.get(reverse('mis_publicaciones'))
        self.assertContains(
            respuesta_publicaciones,
            reverse('detalle_publicacion', args=[publicacion.pk]),
        )

    def test_author_can_edit_post_from_detail_view(self):
        """Comprueba que el autor puede editar su publicación desde la vista detallada."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Título original',
            content='Contenido original',
            visibility='public',
        )

        self.client.login(username='ana', password='Test1234')
        response = self.client.get(reverse('editar_publicacion', args=[publicacion.pk]))
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse('editar_publicacion', args=[publicacion.pk]),
            {'title': 'Título actualizado', 'content': 'Contenido actualizado', 'visibility': 'friends'},
        )
        self.assertEqual(response.status_code, 302)
        publicacion.refresh_from_db()
        self.assertEqual(publicacion.title, 'Título actualizado')
        self.assertEqual(publicacion.content, 'Contenido actualizado')

    def test_author_can_delete_post_from_detail_view(self):
        """Comprueba que el autor puede borrar su publicación desde la vista detallada."""
        publicacion = Post.objects.create(
            author=self.user,
            title='Publicación para borrar',
            content='Contenido que se eliminará',
            visibility='public',
        )

        self.client.login(username='ana', password='Test1234')
        response = self.client.post(reverse('eliminar_publicacion', args=[publicacion.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Post.objects.filter(pk=publicacion.pk).exists())

    def test_other_user_profile_has_top_return_link(self):
        """Comprueba que el perfil ajeno muestra el acceso rápido a la social en la cabecera."""
        self.client.login(username='ana', password='Test1234')
        response = self.client.get(reverse('user_profile', args=['luis']))
        self.assertContains(response, 'Volver a la social')
        self.assertContains(response, reverse('social_home'))
