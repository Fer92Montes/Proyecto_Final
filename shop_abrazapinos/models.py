"""Modelos de la aplicación de tienda."""

from django.conf import settings
from django.db import models, transaction
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver


class Producto(models.Model):
    """Producto del catálogo, con imagen opcional y selección opcional de talla.

    El inventario se mantiene como una cantidad global por producto, compartida
    por las tallas disponibles; `requires_size` controla si la tienda debe pedir
    una talla antes de añadirlo al carrito.
    """

    # La lista única alimenta el formulario de compra y la talla persistida en pedidos.
    TALLAS = [
        ('S', 'S'),
        ('M', 'M'),
        ('L', 'L'),
        ('XL', 'XL'),
        ('XXL', 'XXL'),
    ]

    name = models.CharField(max_length=200)
    description = models.TextField()
    price = models.DecimalField(max_digits=8, decimal_places=2)
    stock = models.PositiveIntegerField(default=0)
    # Imagen que aparece en catálogo/ficha y se gestiona desde el formulario de producto.
    image = models.ImageField(upload_to='productos/', blank=True)
    # Activa el selector obligatorio de talla durante la compra, no un stock por talla.
    requires_size = models.BooleanField(default=False, verbose_name='Requiere seleccionar talla')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Configuración de ordenación del modelo."""

        ordering = ['-created_at']

    def __str__(self):
        """Devuelve el nombre del producto como representación textual."""
        return self.name


# El pedido agrupa datos del cliente, entrega, estado y total calculado al confirmar.
class Pedido(models.Model):
    """Guarda los datos de entrega y pago preferido de un pedido confirmado."""

    # El cobro se realiza en Stripe Checkout; no se guardan datos de tarjeta localmente.
    # Las claves se almacenan en la base; las etiquetas son las que ve el usuario.
    METODOS_PAGO = [
        ('stripe', 'Stripe'),
    ]
    # El estado permite gestionar la preparación desde el panel de administración.
    ESTADOS = [
        ('pendiente_pago', 'Pendiente de pago'),
        ('pagado', 'Pagado'),
        ('pendiente', 'Pendiente'),
        ('preparando', 'En preparación'),
        ('enviado', 'Enviado'),
        ('completado', 'Completado'),
        ('cancelado', 'Cancelado'),
    ]

    # PROTECT conserva la trazabilidad del pedido aunque se intente borrar su cuenta.
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='pedidos_tienda',
    )
    destinatario = models.CharField(max_length=120)
    direccion = models.CharField(max_length=255)
    ciudad = models.CharField(max_length=120)
    # El valor vacío solo facilita migrar pedidos históricos; el formulario lo exige.
    provincia = models.CharField(max_length=120, default='')
    codigo_postal = models.CharField(max_length=20)
    pais = models.CharField(max_length=80, default='España')
    telefono = models.CharField(max_length=30, blank=True)
    metodo_pago = models.CharField(max_length=24, choices=METODOS_PAGO)
    total = models.DecimalField(max_digits=10, decimal_places=2)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='pendiente')
    # Permite relacionar webhook y regreso del navegador con una sesión de Stripe concreta.
    stripe_session_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Presenta primero los pedidos creados más recientemente."""

        ordering = ['-creado_en']

    def __str__(self):
        """Identifica el pedido por su clave y el nombre de quien lo recibe."""
        return f'Pedido #{self.pk} de {self.destinatario}'

    def marcar_como_pagado(self, session_id):
        """Confirma el pago si corresponde a la sesión Stripe asociada al pedido."""
        # El bloqueo y la comprobación dentro de la transacción hacen idempotentes
        # tanto el retorno del navegador como los webhooks concurrentes de Stripe.
        with transaction.atomic():
            pedido = type(self).objects.select_for_update().get(pk=self.pk)
            if pedido.stripe_session_id != session_id:
                return False
            if pedido.estado == 'pendiente_pago':
                pedido.estado = 'pagado'
                pedido.save(update_fields=['estado'])
            return pedido.estado == 'pagado'

    def cancelar_y_devolver_stock(self):
        """Cancela un pago pendiente y devuelve sus unidades reservadas al inventario."""
        # Solo la primera transición desde pendiente_pago devuelve stock; las llamadas
        # repetidas de una cancelación o webhook no duplican las unidades.
        with transaction.atomic():
            pedido = type(self).objects.select_for_update().get(pk=self.pk)
            if pedido.estado != 'pendiente_pago':
                return False
            for linea in pedido.lineas.select_related('producto'):
                producto = Producto.objects.select_for_update().get(pk=linea.producto_id)
                producto.stock += linea.cantidad
                producto.save(update_fields=['stock'])
            pedido.estado = 'cancelado'
            pedido.save(update_fields=['estado'])
            return True


# Cada línea congela el nombre y precio aplicados para que cambios futuros del catálogo
# no modifiquen el importe de un pedido ya registrado.
class LineaPedido(models.Model):
    """Copia los datos comerciales elegidos para preservar el historial del pedido.

    El nombre, precio y talla quedan congelados al confirmar el checkout, aunque
    el administrador edite después el producto del catálogo.
    """

    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='lineas')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT)
    nombre_producto = models.CharField(max_length=200)
    precio_unitario = models.DecimalField(max_digits=8, decimal_places=2)
    cantidad = models.PositiveIntegerField()
    # Variante elegida al comprar; vacío conserva los pedidos de productos sin talla.
    talla = models.CharField(max_length=3, choices=Producto.TALLAS, blank=True, default='')

    @property
    def subtotal(self):
        """Calcula el importe de la línea usando su precio histórico."""
        return self.precio_unitario * self.cantidad

    def __str__(self):
        """Resume la línea con la cantidad y el nombre histórico del producto."""
        return f'{self.cantidad} × {self.nombre_producto}'


@receiver(pre_save, sender=Pedido)
def recordar_estado_anterior_pedido(sender, instance, **kwargs):
    """Captura el estado persistido para detectar actualizaciones posteriores."""
    if instance.pk:
        instance._estado_anterior = (
            Pedido.objects.filter(pk=instance.pk).values_list('estado', flat=True).first()
        )
    else:
        instance._estado_anterior = None


@receiver(post_save, sender=Pedido)
def notificar_cambio_estado_pedido(sender, instance, created, **kwargs):
    """Crea un aviso privado cada vez que cambia el estado de un pedido existente."""
    estado_anterior = getattr(instance, '_estado_anterior', None)
    if created or not estado_anterior or estado_anterior == instance.estado:
        return

    from django.urls import reverse
    from social_abrazapinos.models import Notificacion

    Notificacion.objects.create(
        destinatario=instance.usuario,
        tipo='pedido',
        mensaje=(
            f'El pedido #{instance.pk} se ha actualizado: '
            f'{instance.get_estado_display()}.'
        ),
        url=reverse('detalle_pedido', args=[instance.pk]),
    )


Product = Producto
