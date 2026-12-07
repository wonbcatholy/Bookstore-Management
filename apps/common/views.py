"""Views for shared frontend routes (home, dashboard, placeholders, UI kit, health)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render

from apps.accounts.roles import get_role_labels, get_user_roles
from apps.common.forms import UiKitDemoForm
from apps.common.navigation import build_navigation_menu, get_placeholder_item

NO_ROLE_WARNING = "Tài khoản chưa được gán vai trò. Vui lòng liên hệ quản trị viên."


def home(request):
    return redirect("dashboard")


def health_check(request):
    return JsonResponse({"status": "ok", "message": "Django project is running"})


@login_required
def dashboard(request):
    user_roles = get_user_roles(request.user)
    visible_sections = build_navigation_menu(user_roles, request.path)
    module_sections = [
        section for section in visible_sections if section["title"] != "Tổng quan"
    ]
    context = {
        "display_name": request.user.get_full_name().strip() or request.user.get_username(),
        "role_labels": get_role_labels(user_roles),
        "has_roles": bool(user_roles),
        "no_role_warning": NO_ROLE_WARNING,
        "module_sections": module_sections,
    }
    return render(request, "dashboard.html", context)


@login_required
def module_placeholder(request, slug):
    entry = get_placeholder_item(slug)
    if entry is None:
        raise Http404("Không tìm thấy phân hệ yêu cầu.")

    section, item = entry
    user_roles = get_user_roles(request.user)
    if not item.is_allowed(user_roles):
        raise PermissionDenied("Bạn không có quyền truy cập chức năng này.")

    context = {
        "section_title": section.title,
        "item": item,
    }
    return render(request, "module_placeholder.html", context)


@login_required
def ui_kit(request):
    error_form = UiKitDemoForm(
        data={
            "err-book_title": "",
            "err-isbn": "978-604",
            "err-category": "",
            "err-price": "500",
            "err-note": "Dữ liệu mẫu để minh họa trạng thái lỗi.",
        },
        prefix="err",
    )
    error_form.is_valid()
    error_form.add_error(
        None,
        "Không thể lưu dữ liệu mẫu do có thông tin chưa hợp lệ. Vui lòng kiểm tra lại bên dưới.",
    )

    if request.method == "POST":
        sample_form = UiKitDemoForm(request.POST, prefix="demo")
        if sample_form.is_valid():
            messages.success(request, "Biểu mẫu mẫu hợp lệ (không lưu vào cơ sở dữ liệu).")
            return redirect("ui_kit")
    else:
        sample_form = UiKitDemoForm(initial={"is_active": True}, prefix="demo")

    demo_messages = [
        {
            "level_tag": "success",
            "message": "Thành công: Dữ liệu mẫu đã được cập nhật.",
        },
        {
            "level_tag": "info",
            "message": "Thông tin: Đây là trang minh họa các thành phần giao diện dùng chung.",
        },
        {
            "level_tag": "warning",
            "message": "Cảnh báo: Một số đầu sách sắp chạm ngưỡng tồn kho tối thiểu.",
        },
        {
            "level_tag": "error",
            "message": "Lỗi: Không thể thực hiện thao tác. Vui lòng thử lại.",
        },
    ]

    demo_table_headers = ["Mã sách", "Tên sách", "Thể loại", "Đơn giá", "Trạng thái"]
    demo_table_rows = [
        ["BK-001", "Dế Mèn phiêu lưu ký", "Thiếu nhi", "68.000 ₫", "Đang bán"],
        ["BK-002", "Tuổi trẻ đáng giá bao nhiêu", "Kỹ năng", "90.000 ₫", "Đang bán"],
        ["BK-003", "Nhập môn Công nghệ phần mềm", "Công nghệ thông tin", "145.000 ₫", "Sắp hết hàng"],
        ["BK-004", "Số đỏ", "Văn học", "75.000 ₫", "Ngừng kinh doanh"],
    ]

    context = {
        "error_form": error_form,
        "sample_form": sample_form,
        "demo_messages": demo_messages,
        "demo_table_headers": demo_table_headers,
        "demo_table_rows": demo_table_rows,
        "empty_table_headers": ["Mã phiếu", "Nhà cung cấp", "Ngày nhập", "Tổng tiền"],
        "empty_table_rows": [],
    }
    return render(request, "ui_kit.html", context)
