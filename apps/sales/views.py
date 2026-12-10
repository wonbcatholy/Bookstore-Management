import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import ADMIN, SALES
from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.common.context_processors import get_request_user_roles
from apps.customers.forms import KhachHangForm
from apps.customers.models import KhachHang, TrangThaiKhachHang
from apps.inventory.services import TonKhoError, kiem_tra_du_ton
from apps.store_config.models import StoreConfig

from .forms import QuantityForm
from .models import Cart, CartLine

logger = logging.getLogger(__name__)
EDIT_ACTIONS = {"quantity", "remove", "clear"}
SELLING = TrangThaiKinhDoanh.DANG_KINH_DOANH


def _active_carts():
    return Cart.objects.filter(converted_at__isnull=True, session__expire_date__gt=timezone.now())


def _check_book(book, quantity):
    if book.trang_thai_kinh_doanh != SELLING:
        raise ValidationError(f"{book.ten_sach} đã ngừng kinh doanh.")
    kiem_tra_du_ton({book.pk: quantity})


def _get_line(cart, data):
    line_id = data.get("line", "")
    if not line_id.isascii() or not line_id.isdigit() or len(line_id) > 18:
        raise ValidationError("Dòng sách không hợp lệ.")
    return get_object_or_404(cart.lines.select_related("book"), pk=line_id)


def _change_line(cart, data, action):
    form = QuantityForm(data)
    if not form.is_valid():
        raise ValidationError(form.errors["quantity"])
    quantity = form.cleaned_data["quantity"]
    if action == "add":
        book = Sach.objects.filter(pk=data.get("book")).first()
        if book is None:
            raise ValidationError("Không tìm thấy sách.")
        line = cart.lines.filter(book=book).first()
        quantity += line.quantity if line else 0
    else:
        line = _get_line(cart, data)
        book = line.book

    _check_book(book, quantity)
    if line:
        line.quantity = quantity
        line.save(update_fields=["quantity"])
    else:
        cart.lines.create(
            book=book, book_title=book.ten_sach,
            quantity=quantity, unit_price=book.gia_ban_hien_hanh,
        )


def _apply_action(cart, data, action, customer_form):
    if action in {"add", "quantity"}:
        _change_line(cart, data, action)
    elif action in {"remove", "clear"}:
        if data.get("confirmed") != "1":
            raise ValidationError("Vui lòng xác nhận trước khi xóa sách.")
        if action == "remove":
            _get_line(cart, data).delete()
        else:
            cart.lines.all().delete()
    elif action == "retail":
        cart.customer = None
        cart.save(update_fields=["customer"])
    elif action == "choose_customer":
        customer = KhachHang.objects.filter(pk=data.get("customer")).first()
        if customer is None:
            raise ValidationError("Không tìm thấy khách hàng.")
        if not customer.dang_hoat_dong:
            raise ValidationError("Hồ sơ khách hàng đã ngừng hoạt động.")
        cart.customer = customer
        cart.save(update_fields=["customer"])
    elif action == "create_customer":
        if not customer_form.is_valid():
            return False
        cart.customer = customer_form.save()
        cart.save(update_fields=["customer"])
    else:
        raise ValidationError("Thao tác giỏ hàng không hợp lệ.")
    return True


def _cart_lines(cart):
    return list(cart.lines.select_related("book", "book__ton_kho")) if cart else []


def _problems(cart, lines):
    problems = []
    if not lines:
        problems.append("Cần thêm ít nhất một sách trước khi lập hóa đơn.")
    if cart and cart.customer and not cart.customer.dang_hoat_dong:
        problems.append("Khách hàng đã ngừng hoạt động. Vui lòng chọn lại khách hàng.")
    for line in lines:
        if line.book.trang_thai_kinh_doanh != SELLING:
            problems.append(f"{line.book_title} đã ngừng kinh doanh. Hãy xóa sách khỏi giỏ.")
        elif line.quantity > _stock(line.book):
            problems.append(f"{line.book_title} chỉ còn {_stock(line.book)} cuốn. Hãy điều chỉnh số lượng.")
    return problems


def _stock(book):
    return book.ton_kho.so_luong_ton if hasattr(book, "ton_kho") else 0


@login_required
@require_http_methods(["GET", "POST"])
def pos(request, cart_id=None):
    roles = get_request_user_roles(request)
    if not request.user.is_active or not roles.intersection({ADMIN, SALES}):
        raise PermissionDenied

    managing = cart_id is not None
    if managing and ADMIN not in roles:
        raise PermissionDenied
    if not managing and SALES not in roles:
        if request.method != "GET":
            raise PermissionDenied
        return redirect("sales:cart_list")

    carts = _active_carts()
    if managing:
        carts = carts.filter(pk=cart_id)
    else:
        carts = carts.filter(owner=request.user, session_id=request.session.session_key)
    cart = get_object_or_404(carts) if managing else carts.first()
    route = "sales:manage_cart" if managing else "sales:pos"
    args = [cart_id] if managing else []
    action = request.POST.get("action")
    customer_form = KhachHangForm(request.POST if action == "create_customer" else None)
    errors = []

    if request.method == "POST":
        if managing and action not in EDIT_ACTIONS:
            raise PermissionDenied
        try:
            with transaction.atomic():
                if cart:
                    cart = get_object_or_404(carts.select_for_update(of=("self",)))
                elif action not in {"add", "choose_customer", "create_customer"}:
                    raise ValidationError("Cần thêm ít nhất một sách trước khi lập hóa đơn." if action == "checkout" else "Chưa có giỏ hàng.")
                else:
                    session = get_object_or_404(
                        Session.objects.select_for_update(),
                        pk=request.session.session_key, expire_date__gt=timezone.now(),
                    )
                    config = StoreConfig.objects.filter(pk=1, revision__gt=0).first()
                    if config is None:
                        raise ValidationError("Cửa hàng chưa được cấu hình. Vui lòng liên hệ Admin.")
                    if action == "create_customer" and not customer_form.is_valid():
                        raise ValidationError("Hãy kiểm tra lại thông tin khách hàng.")
                    cart, _ = Cart.objects.get_or_create(
                        owner=request.user, session=session, converted_at=None,
                        defaults={"config_snapshot": config.sales_snapshot()},
                    )

                if action == "checkout":
                    errors = _problems(cart, _cart_lines(cart))
                    if not errors:
                        return redirect("sales:invoice_preview", cart_id=cart.pk)
                elif _apply_action(cart, request.POST, action, customer_form):
                    return redirect(route, *args)
        except (ValidationError, TonKhoError) as error:
            errors = error.messages if isinstance(error, ValidationError) else [str(error)]
        except DatabaseError:
            logger.exception("Could not update cart")
            errors = ["Chưa lưu được thay đổi. Vui lòng thử lại."]

        cart = carts.first()

    lines = _cart_lines(cart)
    book_query = request.GET.get("book_q", "").strip()[:100]
    customer_query = request.GET.get("customer_q", "").strip()[:100]
    books = Sach.objects.filter(trang_thai_kinh_doanh=SELLING).select_related("ton_kho")
    if book_query:
        books = books.filter(Q(ten_sach__icontains=book_query) | Q(isbn__icontains=book_query) | Q(pk__icontains=book_query))
    customers = KhachHang.objects.filter(trang_thai=TrangThaiKhachHang.DANG_HOAT_DONG)
    if customer_query:
        customers = customers.filter(
            Q(ho_ten__icontains=customer_query) | Q(so_dien_thoai__icontains=customer_query) | Q(pk__icontains=customer_query)
        )

    book_page = Paginator(books.order_by("ten_sach", "pk"), 10).get_page(request.GET.get("page")) if not managing else None
    if book_page:
        book_page.object_list = [{"item": book, "stock": _stock(book)} for book in book_page]
    query_params = request.GET.copy()
    query_params.pop("page", None)

    return render(request, "sales/pos.html", {
        "cart": cart, "lines": lines, "managing": managing, "errors": errors,
        "problems": _problems(cart, lines) if lines else [],
        "total": sum(line.subtotal for line in lines),
        "books": book_page, "query_string": query_params.urlencode(), "can_manage": ADMIN in roles,
        "book_q": book_query, "customers": customers[:20] if customer_query and not managing else [],
        "customer_q": customer_query, "customer_form": customer_form,
        "show_customer_form": action == "create_customer",
    })


@login_required
@require_http_methods(["GET"])
def cart_list(request):
    if not request.user.is_active or ADMIN not in get_request_user_roles(request):
        raise PermissionDenied
    carts = _active_carts().select_related("owner").order_by("-created_at", "-pk")
    return render(request, "sales/cart_list.html", {
        "carts": Paginator(carts, 20).get_page(request.GET.get("page")),
    })


@login_required
@require_http_methods(["GET", "POST"])
def invoice_preview(request, cart_id):
    if not request.user.is_active or SALES not in get_request_user_roles(request):
        raise PermissionDenied
    cart = get_object_or_404(
        _active_carts(), pk=cart_id, owner=request.user, session_id=request.session.session_key,
    )
    lines = _cart_lines(cart)
    problems = _problems(cart, lines)
    if problems:
        for problem in problems:
            messages.error(request, problem)
        return redirect("sales:pos")

    rows = []
    for line in lines:
        current = line.book.gia_ban_hien_hanh
        submitted = request.POST.get(f"price_{line.pk}")
        if submitted not in (None, "old", str(current)):
            messages.warning(request, f"Giá của {line.book_title} vừa thay đổi. Vui lòng chọn lại.")
        price = current if submitted == str(current) else line.unit_price
        rows.append({
            "line": line, "current": current, "price": price, "subtotal": price * line.quantity,
        })
    return render(request, "sales/invoice_preview.html", {
        "cart": cart, "rows": rows, "total": sum(row["subtotal"] for row in rows),
        "has_price_changes": any(row["current"] != row["line"].unit_price for row in rows),
    })
