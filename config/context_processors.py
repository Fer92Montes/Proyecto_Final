"""Variables globales de plantilla compartidas por Social y la tienda."""

from social_abrazapinos.models import Notificacion


def contador_notificaciones(request):
    """Expone el número privado de notificaciones no leídas en la barra superior."""
    if not request.user.is_authenticated:
        return {'notificaciones_no_leidas': 0}
    return {
        'notificaciones_no_leidas': Notificacion.objects.filter(
            destinatario=request.user,
            leida=False,
        ).count(),
    }
