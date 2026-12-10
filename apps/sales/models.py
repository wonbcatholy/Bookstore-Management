from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import models
from django.db.models.signals import pre_delete
from django.dispatch import receiver


class Cart(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    session = models.ForeignKey(Session, on_delete=models.SET_NULL, null=True)
    customer = models.ForeignKey("customers.KhachHang", on_delete=models.PROTECT, null=True, blank=True)
    config_snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    converted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gio_hang"
        constraints = [
            models.UniqueConstraint(
                fields=("owner", "session"),
                condition=models.Q(converted_at__isnull=True),
                name="one_open_cart_per_owner_session",
            ),
        ]


class CartLine(models.Model):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="lines")
    book = models.ForeignKey("books.Sach", on_delete=models.PROTECT)
    book_title = models.CharField(max_length=255)
    quantity = models.PositiveIntegerField()
    unit_price = models.PositiveBigIntegerField()

    class Meta:
        db_table = "chi_tiet_gio_hang"
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(fields=("cart", "book"), name="unique_book_per_cart"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="cart_line_positive_quantity"),
            models.CheckConstraint(condition=models.Q(unit_price__gt=0), name="cart_line_positive_price"),
        ]

    @property
    def subtotal(self):
        return self.unit_price * self.quantity


@receiver(pre_delete, sender=Session)
def remove_open_carts(sender, instance, using, **kwargs):
    # Django clears expired sessions via clearsessions and deletes the session at logout.
    Cart.objects.using(using).filter(session_id=instance.pk, converted_at__isnull=True).delete()
