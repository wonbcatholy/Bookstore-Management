import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from apps.accounts.roles import ADMIN
from apps.common.context_processors import get_request_user_roles
from apps.common.db import giao_dich_ghi

from .forms import StoreConfigForm
from .models import StoreConfig, StoreConfigChange

logger = logging.getLogger(__name__)


@login_required
@require_http_methods(["GET", "POST"])
def store_settings(request):
    if not request.user.is_active or ADMIN not in get_request_user_roles(request):
        raise PermissionDenied("Bạn không có quyền cấu hình cửa hàng.")

    try:
        config = StoreConfig.objects.get(pk=1)
    except StoreConfig.DoesNotExist as error:
        raise Http404("Không tìm thấy cấu hình cửa hàng.") from error

    editable_fields = StoreConfigForm.Meta.fields
    previous = {name: getattr(config, name) for name in editable_fields}
    configured = bool(config.revision)
    form = StoreConfigForm(request.POST if request.method == "POST" else None, instance=config)
    if request.method == "POST":
        unsupported = request.POST.keys() - form.fields.keys() - {"csrfmiddlewaretoken"}
        valid = form.is_valid()
        if unsupported:
            form.add_error(None, "Yêu cầu chứa mục cấu hình không được hỗ trợ.")
        elif valid:
            revision = form.cleaned_data["revision"]
            if revision != config.revision:
                form.add_error(None, "Cấu hình đã thay đổi. Hãy tải lại trang trước khi lưu.")
            else:
                values = {name: form.cleaned_data[name] for name in editable_fields}
                changes = {
                    form.fields[name].label: {
                        "before": str(previous[name]) if previous[name] not in (None, "") else "—",
                        "after": str(value) if value != "" else "—",
                    }
                    for name, value in values.items()
                    if previous[name] != value
                }
                try:
                    if changes:
                        with giao_dich_ghi(StoreConfig):
                            updated = StoreConfig.objects.filter(pk=1, revision=revision).update(
                                **values, revision=revision + 1,
                            )
                            if updated:
                                StoreConfigChange.objects.create(actor=request.user, changes=changes)
                            else:
                                form.add_error(None, "Cấu hình đã thay đổi. Hãy tải lại trang trước khi lưu.")
                except DatabaseError:
                    logger.exception("Could not save store configuration")
                    form.add_error(None, "Chưa lưu được cấu hình. Vui lòng thử lại.")
                if not form.errors:
                    if changes:
                        messages.success(
                            request,
                            "Đã lưu cấu hình. Cấu hình mới có hiệu lực ngay. "
                            "Giao dịch đang xử lý giữ cấu hình lúc khởi tạo.",
                        )
                    else:
                        messages.info(request, "Cấu hình đang áp dụng đã có các giá trị này.")
                    return redirect("store_settings")

    history = Paginator(StoreConfigChange.objects.select_related("actor"), 20)
    return render(request, "store_config/settings.html", {
        "form": form,
        "configured": configured,
        "history": history.get_page(request.GET.get("page")),
    })
