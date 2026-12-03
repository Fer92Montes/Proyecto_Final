"""Vistas compartidas para la navegación y administración general del proyecto."""

from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.views.generic import TemplateView


class VistaAdministracion(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Agrupa los paneles de gestión habilitados para el usuario autenticado."""

    template_name = 'administration.html'
    login_url = 'login'

    def test_func(self):
        """Permite acceder a quien tenga al menos un permiso de gestión."""
        permisos = (
            'shop_abrazapinos.add_producto',
            'shop_abrazapinos.change_producto',
            'shop_abrazapinos.delete_producto',
            'shop_abrazapinos.view_pedido',
            'social_abrazapinos.change_post',
            'social_abrazapinos.delete_post',
        )
        return any(self.request.user.has_perm(permiso) for permiso in permisos)
