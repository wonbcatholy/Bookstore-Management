"""Nghiệp vụ giỏ hàng tại quầy (CN15) và chuyển đổi giỏ sang hóa đơn (CN14).

Mọi thao tác ghi trên giỏ hàng và lập hóa đơn từ giỏ đều lấy khóa ghi SQLite
ngay đầu transaction bằng ``giao_dich_ghi`` (``apps.common.db``) để nhiều thu
ngân làm việc đồng thời không gặp lỗi ``database is locked``.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import re
import time

from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.books.models import Sach, TrangThaiKinhDoanh
from apps.books.search import format_vnd, get_book_stock_quantity
from apps.common.db import giao_dich_ghi
from apps.common.search import khoa_khop_tu_khoa
from apps.customers.models import KhachHang, TrangThaiKhachHang
from apps.inventory.services import kiem_tra_du_ton
from apps.store_config.models import StoreConfig

from . import services
from .forms import MAX_CART_QUANTITY, QuantityForm, ThanhToanForm
from .models import POS_CART_SOURCE_PREFIX, Cart, HoaDon

SELLING = TrangThaiKinhDoanh.DANG_KINH_DOANH
MAX_SQLITE_INT = (1 << 63) - 1
#: Giới hạn tổng tiền đồng bộ với BigIntegerField và trường số tiền thanh toán (CN16).
_MAX_PAYMENT_DIGITS = ThanhToanForm.base_fields["so_tien_khach_tra"].max_length or 15
MAX_CART_TOTAL = min(10**_MAX_PAYMENT_DIGITS - 1, MAX_SQLITE_INT)

_SO_LAN_THU_KHOA = services.SO_LAN_THU_LAP_HOA_DON
_THOI_GIAN_CHO = services.THOI_GIAN_CHO_THU_LAI


class PosCartError(Exception):
    """Lỗi nghiệp vụ của luồng giỏ hàng / xem trước hóa đơn."""

    def __init__(self, messages: str | list[str]):
        if isinstance(messages, str):
            self.messages = [messages]
            self.message = messages
        else:
            self.messages = list(messages)
            self.message = " ".join(self.messages)
        super().__init__(self.message)


class CartNotFoundError(PosCartError):
    """Giỏ hàng không tồn tại, đã hết phiên hoặc ngoài phạm vi người dùng."""


class StaleCartTabError(PosCartError):
    """Biểu mẫu được gửi từ tab hiển thị giỏ hàng cũ không còn là giỏ đang mở."""


class CartProblemsError(PosCartError):
    """Giỏ hàng có vấn đề cần sửa ở màn hình POS trước khi lập hóa đơn."""


class PreviewStaleError(PosCartError):
    """Dữ liệu giỏ hàng, tên sách hoặc giá bán đã thay đổi kể từ lúc hiển thị xem trước."""


class PreviewPriceConfirmationError(PosCartError):
    """Thu ngân vừa đổi đơn giá trên màn hình xem trước nên cần xác nhận lại tổng tiền mới."""


class CartInvoiceConflictError(PosCartError):
    """Mã nguồn giao dịch trùng với một hóa đơn không thuộc giỏ này; giữ nguyên giỏ."""


class CartTotalExceededError(PosCartError):
    """Tổng tiền vượt giới hạn có thể lập hóa đơn hoặc thanh toán."""


@dataclass(frozen=True)
class KetQuaLapHoaDonTuGio:
    hoa_don: HoaDon
    created: bool


def cart_invoice_source_id(cart_id: int) -> str:
    """Sinh mã giao dịch nguồn cho hóa đơn lập từ giỏ hàng, không trùng mã số thuần."""
    return f"{POS_CART_SOURCE_PREFIX}{cart_id}"


def is_valid_db_int_id(value: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_SQLITE_INT


def active_carts():
    return Cart.objects.filter(
        converted_at__isnull=True,
        session__expire_date__gt=timezone.now(),
    )


def cart_lines(cart: Cart | None) -> list:
    if not cart:
        return []
    return list(cart.lines.select_related("book", "book__ton_kho").order_by("pk"))


def book_stock(book: Sach) -> int:
    return get_book_stock_quantity(book)


def clean_code_param(raw_value, *, max_length: int = 64) -> str:
    if not isinstance(raw_value, str) or "\x00" in raw_value:
        return ""
    cleaned = raw_value.strip()
    if not cleaned or len(cleaned) > max_length:
        return ""
    return cleaned


def clean_pos_search_query(raw_value, *, max_length: int = 100) -> str:
    if not isinstance(raw_value, str):
        return ""
    cleaned = " ".join(raw_value.replace("\x00", "").split())
    return cleaned[:max_length]


def search_selling_books(book_query: str):
    """Tìm sách đang kinh doanh (không phân biệt dấu tiếng Việt) theo tên, ISBN, mã sách."""
    books = Sach.objects.filter(trang_thai_kinh_doanh=SELLING).select_related("ton_kho")
    if book_query:
        matched_ids = khoa_khop_tu_khoa(books, book_query, "ten_sach", "isbn", "ma_sach")
        books = books.filter(pk__in=matched_ids)
    return books.order_by("ten_sach", "pk")


def search_active_customers(customer_query: str):
    """Tìm khách hàng đang hoạt động (không phân biệt dấu tiếng Việt) theo tên, SĐT, mã."""
    customers = KhachHang.objects.filter(trang_thai=TrangThaiKhachHang.DANG_HOAT_DONG)
    if not customer_query:
        return customers.none()
    phone_query = re.sub(r"[\s.\-]", "", customer_query)
    matched_ids = khoa_khop_tu_khoa(
        customers, customer_query, "ho_ten", "ma_khach_hang", "so_dien_thoai"
    )
    query = Q(pk__in=matched_ids)
    if phone_query:
        query |= Q(so_dien_thoai__icontains=phone_query)
    return customers.filter(query).order_by("ho_ten", "pk")


def cart_problems(cart: Cart | None, lines: list) -> list[str]:
    problems: list[str] = []
    if not lines:
        problems.append("Cần thêm ít nhất một sách trước khi lập hóa đơn.")
    if cart and cart.customer and not cart.customer.dang_hoat_dong:
        problems.append(
            "Khách hàng đã ngừng hoạt động. Vui lòng chọn khách hàng khác hoặc chuyển sang khách lẻ."
        )
    total = 0
    for line in lines:
        total += line.subtotal
        if line.book.trang_thai_kinh_doanh != SELLING:
            problems.append(f"{line.book_title} đã ngừng kinh doanh. Hãy xóa sách khỏi giỏ.")
        elif line.quantity > book_stock(line.book):
            problems.append(
                f"{line.book_title} chỉ còn {book_stock(line.book)} cuốn. Hãy điều chỉnh số lượng."
            )
    if total > MAX_CART_TOTAL:
        problems.append(
            f"Tổng tiền giỏ hàng vượt mức tối đa có thể thanh toán ({format_vnd(MAX_CART_TOTAL)}). "
            "Vui lòng giảm số lượng."
        )
    return problems


def _cart_preview_signature(cart: Cart, lines: list) -> str:
    """Chữ ký dữ liệu giỏ và sách hiện hành (khách, dòng, tên sách hiện hành, SL, giá giỏ, giá hiện hành)."""
    payload = {
        "cart_id": cart.pk,
        "customer_id": cart.customer_id or "",
        "lines": [
            [
                line.pk,
                line.book_id,
                line.book.ten_sach,
                line.quantity,
                line.unit_price,
                line.book.gia_ban_hien_hanh,
            ]
            for line in lines
        ],
    }
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _preview_selection_signature(lines: list, displayed_prices: Mapping[int, int]) -> str:
    """Chữ ký cho đơn giá đã hiển thị theo từng dòng và tổng tiền tương ứng trên màn hình."""
    items = []
    total = 0
    for line in lines:
        price = displayed_prices[line.pk]
        total += price * line.quantity
        items.append([line.pk, price])
    payload = {"prices": items, "total": total}
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_cart_state_token(
    cart: Cart,
    lines: list,
    displayed_prices: Mapping[int, int] | None = None,
) -> str:
    """Băm trạng thái xem trước đã hiển thị (giỏ + tên/giá sách hiện hành + lựa chọn giá + tổng tiền)."""
    prices = (
        {line.pk: displayed_prices[line.pk] for line in lines}
        if displayed_prices is not None
        else {line.pk: line.unit_price for line in lines}
    )
    return f"{_cart_preview_signature(cart, lines)}:{_preview_selection_signature(lines, prices)}"


def format_invoice_print_info(config_snapshot) -> str:
    """Chuyển snapshot thông tin cửa hàng của giỏ thành nhiều dòng cho ``invoice_print.html``."""
    if not isinstance(config_snapshot, dict):
        return ""
    print_info = config_snapshot.get("invoice_print")
    if not isinstance(print_info, dict):
        return ""
    parts = []
    for key in ("name", "address", "phone", "note"):
        value = str(print_info.get(key) or "").strip()
        if value:
            parts.append(value)
    return "\n".join(parts)


def _validate_submitted_cart_target(cart: Cart | None, data: Mapping) -> None:
    """Đảm bảo thao tác POS chỉ tác động lên đúng giỏ hàng đang hiển thị khi render."""
    raw_cart_id = data.get("cart_id")
    if raw_cart_id is None or not isinstance(raw_cart_id, str):
        raise StaleCartTabError(
            "Thiếu thông tin giỏ hàng trên biểu mẫu. Đã tải lại trạng thái giỏ hàng hiện tại."
        )
    raw_cart_id = raw_cart_id.strip()
    if raw_cart_id == "":
        if cart is not None:
            raise StaleCartTabError(
                "Một giỏ hàng khác đã được mở trong phiên này. "
                "Đã tải lại giỏ hàng hiện tại; không có thay đổi nào được áp dụng."
            )
        return
    if not raw_cart_id.isascii() or not raw_cart_id.isdigit() or len(raw_cart_id) > 18:
        raise StaleCartTabError(
            "Thông tin giỏ hàng trên biểu mẫu không hợp lệ. Đã tải lại giỏ hàng hiện tại."
        )
    expected_pk = int(raw_cart_id)
    if expected_pk < 1 or cart is None or cart.pk != expected_pk:
        raise StaleCartTabError(
            "Giỏ hàng trên tab này không còn là giỏ đang mở. "
            "Đã tải lại giỏ hàng hiện tại; không có thay đổi nào được áp dụng."
        )


def _check_book(book: Sach, quantity: int) -> None:
    if book.trang_thai_kinh_doanh != SELLING:
        raise ValidationError(f"{book.ten_sach} đã ngừng kinh doanh.")
    if quantity > MAX_CART_QUANTITY:
        raise ValidationError(
            f"Số lượng tối đa cho mỗi dòng là {MAX_CART_QUANTITY:,}.".replace(",", ".")
        )
    kiem_tra_du_ton({book.pk: quantity})


def _get_line(cart: Cart, data: Mapping):
    line_id = data.get("line", "")
    if not isinstance(line_id, str) or not line_id.isascii() or not line_id.isdigit() or len(line_id) > 18:
        raise ValidationError("Dòng sách không hợp lệ.")
    pk = int(line_id)
    if pk < 1:
        raise ValidationError("Dòng sách không hợp lệ.")
    line = cart.lines.select_related("book").filter(pk=pk).first()
    if line is None:
        raise ValidationError("Không tìm thấy dòng sách trong giỏ hàng.")
    return line


def _check_projected_total(cart: Cart, *, exclude_line_pk: int | None, line_subtotal: int) -> None:
    existing_lines = cart.lines.all()
    if exclude_line_pk is not None:
        existing_lines = existing_lines.exclude(pk=exclude_line_pk)
    other_total = sum(item.unit_price * item.quantity for item in existing_lines)
    if line_subtotal > MAX_CART_TOTAL or other_total + line_subtotal > MAX_CART_TOTAL:
        raise ValidationError(
            f"Tổng tiền giỏ hàng vượt mức tối đa có thể lập hóa đơn và thanh toán "
            f"({format_vnd(MAX_CART_TOTAL)}). Vui lòng giảm số lượng."
        )


def _change_line(cart: Cart, data: Mapping, action: str) -> None:
    form = QuantityForm(data)
    if not form.is_valid():
        raise ValidationError(form.errors["quantity"])
    quantity = form.cleaned_data["quantity"]
    if action == "add":
        book_id = clean_code_param(data.get("book"))
        book = Sach.objects.filter(pk=book_id).first() if book_id else None
        if book is None:
            raise ValidationError("Không tìm thấy sách.")
        line = cart.lines.filter(book=book).first()
        quantity += line.quantity if line else 0
    else:
        line = _get_line(cart, data)
        book = line.book

    _check_book(book, quantity)
    unit_price = line.unit_price if line else book.gia_ban_hien_hanh
    _check_projected_total(
        cart,
        exclude_line_pk=line.pk if line else None,
        line_subtotal=quantity * unit_price,
    )
    if line:
        line.quantity = quantity
        line.save(update_fields=["quantity"])
    else:
        cart.lines.create(
            book=book,
            book_title=book.ten_sach,
            quantity=quantity,
            unit_price=unit_price,
        )


def _save_new_customer(customer_form) -> KhachHang | None:
    if not customer_form.is_valid():
        return None
    try:
        with transaction.atomic():
            return customer_form.save()
    except IntegrityError:
        phone = customer_form.cleaned_data.get("so_dien_thoai")
        if phone and KhachHang.objects.filter(so_dien_thoai=phone).exists():
            customer_form.add_error(
                "so_dien_thoai",
                "Số điện thoại đã thuộc về một hồ sơ khách hàng khác.",
            )
            return None
        raise


def _apply_cart_action(cart: Cart, data: Mapping, action: str, customer_form) -> bool:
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
        customer_id = clean_code_param(data.get("customer"))
        customer = KhachHang.objects.filter(pk=customer_id).first() if customer_id else None
        if customer is None:
            raise ValidationError("Không tìm thấy khách hàng.")
        if not customer.dang_hoat_dong:
            raise ValidationError("Hồ sơ khách hàng đã ngừng hoạt động.")
        cart.customer = customer
        cart.save(update_fields=["customer"])
    elif action == "create_customer":
        customer = _save_new_customer(customer_form)
        if customer is None:
            return False
        cart.customer = customer
        cart.save(update_fields=["customer"])
    else:
        raise ValidationError("Thao tác giỏ hàng không hợp lệ.")
    return True


def _run_with_sqlite_retry(func):
    """Chạy hàm giao dịch ghi với thử lại có giới hạn khi SQLite tạm bận."""
    so_lan = 1 if connection.in_atomic_block else _SO_LAN_THU_KHOA
    loi_cuoi = None
    for lan in range(so_lan):
        if lan:
            time.sleep(_THOI_GIAN_CHO * (lan + 1))
        try:
            return func()
        except OperationalError as error:
            if not services._la_loi_khoa_tam_thoi(error):
                raise
            loi_cuoi = error
    raise services.HeThongDangBanError(
        "Hệ thống đang bận nên chưa lưu được thao tác. Vui lòng thử lại."
    ) from loi_cuoi


def thuc_hien_thao_tac_gio(
    *,
    user,
    session_key: str | None,
    action: str | None,
    data: Mapping,
    customer_form=None,
    managing_cart_id: int | None = None,
) -> tuple[str, Cart | None, list[str]]:
    """Thực hiện một thao tác POST trên giỏ hàng với khóa ghi SQLite.

    Trả về ``(status, cart, errors)`` với ``status`` ∈ ``{"redirect", "checkout", "form_invalid"}``.
    """
    from apps.accounts.roles import SALES, get_user_roles
    from django.core.exceptions import PermissionDenied
    if SALES not in get_user_roles(user):
        raise PermissionDenied("Admin thuần không được thao tác giỏ hàng.")
    managing = managing_cart_id is not None

    def _op():
        with giao_dich_ghi(Cart):
            carts = active_carts().select_for_update(of=("self",)).select_related("customer", "owner")
            if managing:
                cart = carts.filter(pk=managing_cart_id).first()
                if cart is None:
                    raise CartNotFoundError("Không tìm thấy giỏ hàng đang mở.")
            else:
                cart = (
                    carts.filter(owner=user, session_id=session_key).first()
                    if session_key
                    else None
                )
                _validate_submitted_cart_target(cart, data)

            created_cart = False
            if cart is None:
                config = StoreConfig.objects.filter(pk=1, revision__gt=0).first()
                if config is None:
                    raise ValidationError(
                        "Cửa hàng chưa được cấu hình. Vui lòng liên hệ Quản trị viên "
                        "thiết lập cấu hình cửa hàng trước khi bán hàng."
                    )
                if action not in {"add", "choose_customer", "create_customer"}:
                    raise ValidationError(
                        "Cần thêm ít nhất một sách trước khi lập hóa đơn."
                        if action == "checkout"
                        else "Chưa có giỏ hàng."
                    )
                if action == "create_customer" and (customer_form is None or not customer_form.is_valid()):
                    return ("form_invalid", None, [])
                session = (
                    Session.objects.select_for_update()
                    .filter(pk=session_key, expire_date__gt=timezone.now())
                    .first()
                    if session_key
                    else None
                )
                if session is None:
                    raise ValidationError("Phiên làm việc không hợp lệ hoặc đã hết hạn. Vui lòng đăng nhập lại.")
                cart, created_cart = Cart.objects.get_or_create(
                    owner=user,
                    session=session,
                    converted_at=None,
                    defaults={"config_snapshot": config.sales_snapshot()},
                )

            if action == "checkout":
                problems = cart_problems(cart, cart_lines(cart))
                if problems:
                    return ("form_invalid", cart, problems)
                return ("checkout", cart, [])

            if _apply_cart_action(cart, data, action or "", customer_form):
                return ("redirect", cart, [])
            if created_cart:
                transaction.set_rollback(True)
                return ("form_invalid", None, [])
            return ("form_invalid", cart, [])

    return _run_with_sqlite_retry(_op)


def chuyen_gio_hang_thanh_hoa_don(
    *,
    cart_id: int,
    user,
    session_key: str | None,
    expected_cart_state: str,
    submitted_prices: Mapping[int, str],
    seen_current_prices: Mapping[int, str],
) -> KetQuaLapHoaDonTuGio:
    """Lập hóa đơn từ giỏ hàng và đánh dấu ``converted_at`` trong cùng một giao dịch ghi.

    - Nếu giỏ đã chuyển đổi trước đó (double click / gửi lại): trả về hóa đơn của chính
      giỏ hàng đó, không tạo hóa đơn thứ hai.
    - Nếu trạng thái giỏ, tên sách hiện hành hoặc giá bán thay đổi so với lúc hiển thị
      xem trước: raise ``PreviewStaleError`` để cảnh báo và tải lại xem trước.
    - Nếu thu ngân vừa đổi lựa chọn giá trên form mà tổng tiền hiển thị chưa cập nhật:
      raise ``PreviewPriceConfirmationError`` để hiển thị tổng mới và yêu cầu xác nhận lại.
    - Nếu ``ma_gio_hang`` va chạm với một hóa đơn không liên quan khi giỏ chưa chuyển đổi:
      raise ``CartInvoiceConflictError``, giữ nguyên giỏ chưa chuyển đổi.
    """
    if not is_valid_db_int_id(cart_id):
        raise CartNotFoundError("Không tìm thấy giỏ hàng.")

    def _op():
        with giao_dich_ghi(HoaDon):
            cart = (
                Cart.objects.select_for_update(of=("self",))
                .select_related("customer", "session")
                .filter(pk=cart_id, owner=user)
                .first()
            )
            if cart is None:
                raise CartNotFoundError("Không tìm thấy giỏ hàng.")

            source_id = cart_invoice_source_id(cart.pk)

            if cart.converted_at is not None:
                existing = HoaDon.objects.filter(
                    ma_gio_hang=source_id,
                    nguoi_lap=user,
                ).first()
                if existing is not None:
                    return KetQuaLapHoaDonTuGio(hoa_don=existing, created=False)
                raise CartNotFoundError("Không tìm thấy giỏ hàng.")

            if (
                not session_key
                or cart.session_id != session_key
                or cart.session is None
                or cart.session.expire_date <= timezone.now()
            ):
                raise CartNotFoundError("Không tìm thấy giỏ hàng.")

            lines = cart_lines(cart)
            if not lines:
                raise CartProblemsError("Cần thêm ít nhất một sách trước khi lập hóa đơn.")

            if ":" not in expected_cart_state:
                raise PreviewStaleError(
                    "Giỏ hàng đã thay đổi kể từ khi mở xem trước. "
                    "Vui lòng kiểm tra lại thông tin trước khi lập hóa đơn."
                )
            expected_cart_sig, expected_selection_sig = expected_cart_state.split(":", 1)

            # Kiểm tra giá hiện hành có thay đổi so với lúc hiển thị xem trước không.
            price_changed_warnings: list[str] = []
            for line in lines:
                current = line.book.gia_ban_hien_hanh
                seen = seen_current_prices.get(line.pk)
                if seen is not None and seen != str(current):
                    price_changed_warnings.append(
                        f"Giá của {line.book.ten_sach} vừa thay đổi. Vui lòng kiểm tra và chọn lại."
                    )
            if price_changed_warnings:
                raise PreviewStaleError(price_changed_warnings)

            # Kiểm tra giỏ hàng, khách hàng, số lượng, tên sách hiện hành hoặc giá hiện hành.
            actual_cart_sig = _cart_preview_signature(cart, lines)
            if expected_cart_sig != actual_cart_sig:
                raise PreviewStaleError(
                    "Giỏ hàng hoặc thông tin sách đã thay đổi kể từ khi mở xem trước. "
                    "Vui lòng kiểm tra lại thông tin trước khi lập hóa đơn."
                )

            dong_hang: list[services.DongHoaDon] = []
            chosen_prices: dict[int, int] = {}
            invalid_price_warnings: list[str] = []
            for line in lines:
                current = line.book.gia_ban_hien_hanh
                seen = seen_current_prices.get(line.pk)
                submitted = submitted_prices.get(line.pk)
                if seen != str(current):
                    invalid_price_warnings.append(
                        f"Giá của {line.book.ten_sach} vừa thay đổi. Vui lòng kiểm tra và chọn lại."
                    )
                    continue
                if submitted == "old":
                    chosen_price = line.unit_price
                elif submitted == str(current):
                    chosen_price = current
                elif submitted == str(line.unit_price):
                    chosen_price = line.unit_price
                else:
                    invalid_price_warnings.append(
                        f"Giá đã chọn cho {line.book.ten_sach} không còn hợp lệ. Vui lòng chọn lại."
                    )
                    continue
                chosen_prices[line.pk] = chosen_price
                dong_hang.append(services.DongHoaDon(line.book_id, line.quantity, chosen_price))

            if invalid_price_warnings:
                raise PreviewStaleError(invalid_price_warnings)

            total = sum(d.so_luong * d.don_gia for d in dong_hang)
            if total > MAX_CART_TOTAL:
                raise CartTotalExceededError(
                    f"Tổng tiền hóa đơn ({format_vnd(total)}) vượt mức tối đa có thể thanh toán "
                    f"({format_vnd(MAX_CART_TOTAL)}). Vui lòng giảm số lượng hoặc giữ giá thấp hơn."
                )

            # Chỉ lập hóa đơn khi đơn giá và tổng tiền khớp đúng những gì vừa hiển thị.
            actual_selection_sig = _preview_selection_signature(lines, chosen_prices)
            if expected_selection_sig != actual_selection_sig:
                raise PreviewPriceConfirmationError(
                    "Tổng tiền đã được cập nhật theo đơn giá bạn vừa chọn. "
                    "Vui lòng kiểm tra lại tổng tiền mới rồi bấm Lập hóa đơn để xác nhận."
                )

            snapshot = cart.config_snapshot if isinstance(cart.config_snapshot, dict) else {}
            tham_so_diem = snapshot.get("amount_per_point")
            thong_tin_mau_in = format_invoice_print_info(snapshot)

            try:
                hoa_don = services.lap_hoa_don(
                    nguoi_lap=user,
                    ma_gio_hang=source_id,
                    dong_hang=dong_hang,
                    ma_khach_hang=cart.customer_id,
                    tham_so_diem=tham_so_diem,
                    thong_tin_mau_in=thong_tin_mau_in,
                )
            except services.HoaDonDaTonTaiError as exc:
                raise CartInvoiceConflictError(
                    "Không thể lập hóa đơn do mã giao dịch nguồn đã tồn tại ở một hóa đơn khác. "
                    "Giỏ hàng vẫn được giữ nguyên; vui lòng liên hệ Quản trị viên."
                ) from exc

            cart.converted_at = timezone.now()
            cart.save(update_fields=["converted_at"])
            return KetQuaLapHoaDonTuGio(hoa_don=hoa_don, created=True)

    return _run_with_sqlite_retry(_op)
