"""Views bán hàng tại quầy (CN15): giỏ hàng, quản lý giỏ mở, xem trước & lập hóa đơn."""

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db.models import BigIntegerField, Count, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404, QueryDict
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.roles import ADMIN, SALES
from apps.books.search import format_stock, format_vnd
from apps.customers.forms import KhachHangForm
from apps.inventory.services import TonKhoError
from apps.store_config.models import StoreConfig

from . import pos_services, services
from .helpers import get_active_invoice_roles
from .models import Cart, HoaDon

logger = logging.getLogger(__name__)
EDIT_ACTIONS = frozenset({"quantity", "remove", "clear"})
BOOKS_PAGE_SIZE = 10
CARTS_PAGE_SIZE = 20


def _display_name(user) -> str:
    return (user.get_full_name() or "").strip() or user.get_username()


def _parse_line_price_map(post_data, prefix: str) -> dict[int, str]:
    parsed: dict[int, str] = {}
    prefix_len = len(prefix)
    for key, value in post_data.items():
        if not key.startswith(prefix):
            continue
        suffix = key[prefix_len:]
        if not suffix.isascii() or not suffix.isdigit() or len(suffix) > 18:
            continue
        line_pk = int(suffix)
        if line_pk >= 1 and isinstance(value, str):
            parsed[line_pk] = value.strip()
    return parsed


def _build_pos_query_string(*, book_q: str, customer_q: str) -> str:
    params = QueryDict(mutable=True)
    if book_q:
        params["book_q"] = book_q
    if customer_q:
        params["customer_q"] = customer_q
    return params.urlencode()


def _redirect_existing_invoice(request, hoa_don: HoaDon):
    messages.info(request, f"Giỏ hàng này đã được lập hóa đơn {hoa_don.ma_hoa_don}.")
    if hoa_don.cho_thanh_toan:
        return redirect("sales:invoice_payment", ma_hoa_don=hoa_don.pk)
    return redirect("sales:invoice_detail", ma_hoa_don=hoa_don.pk)


@login_required
@require_http_methods(["GET", "POST"])
def pos(request, cart_id=None):
    roles = get_active_invoice_roles(request)
    if not roles & {ADMIN, SALES}:
        raise PermissionDenied("Bạn không có quyền truy cập chức năng bán hàng tại quầy.")

    managing = cart_id is not None
    if managing:
        if ADMIN not in roles:
            raise PermissionDenied("Chỉ Quản trị viên được quản lý giỏ hàng của nhân viên khác.")
        if not pos_services.is_valid_db_int_id(cart_id):
            raise Http404("Không tìm thấy giỏ hàng.")
    elif SALES not in roles:
        if request.method != "GET":
            raise PermissionDenied("Tài khoản không có vai trò nhân viên bán hàng.")
        return redirect("sales:cart_list")

    route = "sales:manage_cart" if managing else "sales:pos"
    route_args = [cart_id] if managing else []
    action = request.POST.get("action") if request.method == "POST" else None
    customer_form = KhachHangForm(request.POST if action == "create_customer" else None)
    errors: list[str] = []
    submitted_book_id = ""
    submitted_add_qty = ""
    submitted_line_id = ""
    submitted_line_qty = ""
    show_customer_form = False

    if request.method == "POST":
        if SALES not in roles:
            raise PermissionDenied("Admin thuần không được thao tác giỏ hàng.")
        if managing and action not in EDIT_ACTIONS:
            raise PermissionDenied("Quản trị viên chỉ được cập nhật số lượng, xóa sách hoặc làm rỗng giỏ.")
        if action == "add":
            submitted_book_id = pos_services.clean_code_param(request.POST.get("book"))
            submitted_add_qty = str(request.POST.get("quantity", ""))[:20]
        elif action == "quantity":
            submitted_line_id = str(request.POST.get("line", ""))[:20]
            submitted_line_qty = str(request.POST.get("quantity", ""))[:20]

        try:
            status, updated_cart, action_errors = pos_services.thuc_hien_thao_tac_gio(
                user=request.user,
                session_key=request.session.session_key,
                action=action,
                data=request.POST,
                customer_form=customer_form,
                managing_cart_id=cart_id if managing else None,
            )
            if status == "checkout" and updated_cart is not None:
                return redirect("sales:invoice_preview", cart_id=updated_cart.pk)
            if status == "redirect":
                return redirect(route, *route_args)
            errors = action_errors
            if action == "create_customer" and customer_form.errors:
                show_customer_form = True
        except pos_services.CartNotFoundError as error:
            raise Http404(error.message) from error
        except pos_services.StaleCartTabError as error:
            errors = error.messages
            submitted_book_id = ""
            submitted_add_qty = ""
            submitted_line_id = ""
            submitted_line_qty = ""
            customer_form = KhachHangForm()
            show_customer_form = False
        except ValidationError as error:
            errors = error.messages
        except (TonKhoError, services.HoaDonError) as error:
            errors = [getattr(error, "message", str(error))]
        except DatabaseError:
            logger.exception("Could not update POS cart")
            errors = ["Chưa lưu được thay đổi. Vui lòng thử lại."]

    carts = pos_services.active_carts().select_related("customer", "owner")
    if managing:
        cart = carts.filter(pk=cart_id).first()
        if cart is None:
            raise Http404("Không tìm thấy giỏ hàng đang mở.")
    else:
        cart = (
            carts.filter(owner=request.user, session_id=request.session.session_key).first()
            if request.session.session_key
            else None
        )

    lines = pos_services.cart_lines(cart)
    store_configured = True if managing else StoreConfig.objects.filter(pk=1, revision__gt=0).exists()

    book_query = pos_services.clean_pos_search_query(request.GET.get("book_q")) if not managing else ""
    customer_query = pos_services.clean_pos_search_query(request.GET.get("customer_q")) if not managing else ""

    book_page = None
    customers = []
    if not managing:
        books_qs = pos_services.search_selling_books(book_query)
        book_page = Paginator(books_qs, BOOKS_PAGE_SIZE).get_page(request.GET.get("page"))
        book_page.object_list = [
            {
                "item": book,
                "stock": (stock := pos_services.book_stock(book)),
                "is_out_of_stock": stock <= 0,
                "stock_label": f"Còn {format_stock(stock)} cuốn" if stock > 0 else "Hết hàng",
                "stock_variant": "success" if stock > 0 else "danger",
                "quantity_value": (
                    submitted_add_qty if submitted_book_id == book.pk and submitted_add_qty else "1"
                ),
            }
            for book in book_page.object_list
        ]
        if customer_query:
            customers = list(pos_services.search_active_customers(customer_query)[:20])

    line_rows = [
        {
            "line": line,
            "stock": pos_services.book_stock(line.book),
            "is_discontinued": line.book.trang_thai_kinh_doanh != pos_services.SELLING,
            "quantity_value": (
                submitted_line_qty
                if submitted_line_id == str(line.pk) and submitted_line_qty
                else str(line.quantity)
            ),
        }
        for line in lines
    ]

    problems = pos_services.cart_problems(cart, lines) if lines else []
    query_string = _build_pos_query_string(book_q=book_query, customer_q=customer_query)

    return render(
        request,
        "sales/pos.html",
        {
            "cart": cart,
            "cart_owner_name": _display_name(cart.owner) if cart else "",
            "lines": lines,
            "line_rows": line_rows,
            "managing": managing,
            "read_only": SALES not in roles,
            "store_configured": store_configured,
            "errors": errors,
            "problems": problems,
            "total": sum(line.subtotal for line in lines),
            "books": book_page,
            "query_string": query_string,
            "clear_book_url": (
                f"{reverse('sales:pos')}?{_build_pos_query_string(book_q='', customer_q=customer_query)}"
                if customer_query
                else reverse("sales:pos")
            ),
            "clear_customer_url": (
                f"{reverse('sales:pos')}?{_build_pos_query_string(book_q=book_query, customer_q='')}"
                if book_query
                else reverse("sales:pos")
            ),
            "can_manage": ADMIN in roles,
            "book_q": book_query,
            "customers": customers,
            "customer_q": customer_query,
            "customer_form": customer_form,
            "show_customer_form": show_customer_form,
        },
    )


@login_required
@require_GET
def cart_list(request):
    roles = get_active_invoice_roles(request)
    if ADMIN not in roles:
        raise PermissionDenied("Chỉ Quản trị viên được xem danh sách giỏ hàng đang mở.")

    carts_qs = (
        pos_services.active_carts()
        .select_related("owner", "customer")
        .annotate(
            line_count=Count("lines"),
            item_count=Coalesce(Sum("lines__quantity"), Value(0)),
            total_amount=Coalesce(
                Sum(
                    ExpressionWrapper(
                        F("lines__quantity") * F("lines__unit_price"),
                        output_field=BigIntegerField(),
                    )
                ),
                Value(0),
                output_field=BigIntegerField(),
            ),
        )
        .order_by("-created_at", "-pk")
    )
    page_obj = Paginator(carts_qs, CARTS_PAGE_SIZE).get_page(request.GET.get("page"))
    for cart in page_obj.object_list:
        cart.owner_display = _display_name(cart.owner)
    return render(
        request,
        "sales/cart_list.html",
        {
            "carts": page_obj,
            "can_sell": SALES in roles,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def invoice_preview(request, cart_id):
    roles = get_active_invoice_roles(request)
    if SALES not in roles:
        raise PermissionDenied("Chỉ nhân viên bán hàng mới được xem trước và lập hóa đơn.")
    if not pos_services.is_valid_db_int_id(cart_id):
        raise Http404("Không tìm thấy giỏ hàng.")

    preview_action = request.POST.get("action") if request.method == "POST" else None
    is_create_invoice = request.method == "POST" and preview_action == "create_invoice"

    if is_create_invoice:
        submitted_prices = _parse_line_price_map(request.POST, "price_")
        seen_prices = _parse_line_price_map(request.POST, "seen_price_")
        try:
            result = pos_services.chuyen_gio_hang_thanh_hoa_don(
                cart_id=cart_id,
                user=request.user,
                session_key=request.session.session_key,
                expected_cart_state=str(request.POST.get("cart_state", "")).strip(),
                submitted_prices=submitted_prices,
                seen_current_prices=seen_prices,
            )
        except pos_services.CartNotFoundError as error:
            raise Http404(error.message) from error
        except pos_services.CartProblemsError as error:
            for msg in error.messages:
                messages.error(request, msg)
            return redirect("sales:pos")
        except (pos_services.PreviewStaleError, pos_services.PreviewPriceConfirmationError) as error:
            for msg in error.messages:
                messages.warning(request, msg)
        except (pos_services.CartTotalExceededError, pos_services.CartInvoiceConflictError) as error:
            messages.error(request, error.message)
        except services.GiaoDichKhongHopLeError as error:
            for loi in error.loi:
                messages.error(request, loi)
            return redirect("sales:pos")
        except services.HeThongDangBanError as error:
            messages.error(request, error.message)
        except DatabaseError:
            logger.exception("Could not create invoice from cart %s", cart_id)
            messages.error(request, "Chưa lập được hóa đơn do lỗi hệ thống. Vui lòng thử lại.")
        else:
            if result.created:
                messages.success(
                    request,
                    f"Đã lập hóa đơn {result.hoa_don.ma_hoa_don}. Vui lòng ghi nhận thanh toán.",
                )
                return redirect("sales:invoice_payment", ma_hoa_don=result.hoa_don.pk)
            return _redirect_existing_invoice(request, result.hoa_don)

    cart = (
        Cart.objects.select_related("customer", "owner", "session")
        .filter(pk=cart_id, owner=request.user)
        .first()
    )
    if cart is None:
        raise Http404("Không tìm thấy giỏ hàng.")

    if cart.converted_at is not None:
        existing = HoaDon.objects.filter(
            ma_gio_hang=pos_services.cart_invoice_source_id(cart.pk),
            nguoi_lap=request.user,
        ).first()
        if existing is not None:
            return _redirect_existing_invoice(request, existing)
        raise Http404("Không tìm thấy giỏ hàng.")

    if (
        not request.session.session_key
        or cart.session_id != request.session.session_key
        or cart.session is None
        or cart.session.expire_date <= timezone.now()
    ):
        raise Http404("Không tìm thấy giỏ hàng.")

    lines = pos_services.cart_lines(cart)
    problems = pos_services.cart_problems(cart, lines)
    if problems:
        for problem in problems:
            messages.error(request, problem)
        return redirect("sales:pos")

    rows = []
    displayed_prices: dict[int, int] = {}
    for line in lines:
        current = line.book.gia_ban_hien_hanh
        current_title = line.book.ten_sach
        price = line.unit_price
        selected_choice = "old"
        if request.method == "POST":
            submitted = request.POST.get(f"price_{line.pk}")
            seen = request.POST.get(f"seen_price_{line.pk}")
            if not is_create_invoice:
                if (seen is not None and seen != str(current)) or submitted not in (
                    None,
                    "old",
                    str(line.unit_price),
                    str(current),
                ):
                    messages.warning(
                        request,
                        f"Giá của {current_title} vừa thay đổi. Vui lòng chọn lại.",
                    )
                elif submitted == str(current) and current != line.unit_price:
                    price = current
                    selected_choice = "new"
            elif seen == str(current) and submitted == str(current) and current != line.unit_price:
                price = current
                selected_choice = "new"
        displayed_prices[line.pk] = price
        rows.append(
            {
                "line": line,
                "book_title": current_title,
                "current": current,
                "price": price,
                "subtotal": price * line.quantity,
                "selected_choice": selected_choice,
            }
        )

    total = sum(row["subtotal"] for row in rows)
    total_exceeded = total > pos_services.MAX_CART_TOTAL
    if total_exceeded and not is_create_invoice:
        messages.error(
            request,
            f"Tổng tiền dự kiến ({format_vnd(total)}) vượt mức tối đa có thể thanh toán "
            f"({format_vnd(pos_services.MAX_CART_TOTAL)}).",
        )

    snapshot = cart.config_snapshot if isinstance(cart.config_snapshot, dict) else {}
    return render(
        request,
        "sales/invoice_preview.html",
        {
            "cart": cart,
            "rows": rows,
            "total": total,
            "total_exceeded": total_exceeded,
            "has_price_changes": any(row["current"] != row["line"].unit_price for row in rows),
            "cart_state": pos_services.compute_cart_state_token(cart, lines, displayed_prices),
            "store_print_info": pos_services.format_invoice_print_info(snapshot),
            "amount_per_point": snapshot.get("amount_per_point"),
        },
    )
