from datetime import date

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.permissions import perm_required
from apps.common.exceptions import BusinessError
from apps.common.forms import normalize_dmy_filter_display
from apps.common.models import AuditLog
from apps.common.query import (
    append_query,
    clean_choice,
    clean_date,
    clean_positive_int,
    clean_positive_page,
    clean_search_text,
)

from . import services
from .forms import AdjustForm, AttendanceFilterForm, DateRangeForm, EmployeeForm, StopForm
from .models import Attendance, AttendanceHistory, Employee

PAGE_SIZE = 20
_EMPLOYEE_FROM_DETAIL = "detail"


def _attendance_record_status(rec) -> tuple[str, str]:
    if rec.check_in and rec.check_out:
        return "Đủ ca", "success"
    if rec.check_in:
        return "Chưa ra ca", "warning"
    return "Chưa đủ dữ liệu", "warning"


def _attach_attendance_status(records) -> list:
    items = list(records)
    for rec in items:
        rec.status_label, rec.status_variant = _attendance_record_status(rec)
    return items


def _today_attendance_status(emp, today) -> tuple[str, str]:
    if emp is None:
        return "", "neutral"
    if emp.status == Employee.STOPPED:
        return emp.get_status_display(), "neutral"
    if not today or not today.check_in:
        return "Chưa vào ca", "neutral"
    if not today.check_out:
        return "Đang trong ca", "success"
    return "Đã hoàn thành ca", "success"


# ---------------------------------------------------------------------------
# Whitelisted query helpers for employee & attendance navigation
# ---------------------------------------------------------------------------


def _extract_employee_context(params) -> dict[str, str]:
    return {
        "q": clean_search_text(params.get("q"), max_length=255),
        "status": clean_choice(params.get("status"), (Employee.WORKING, Employee.STOPPED)),
        "page": clean_positive_page(params.get("page")),
        "from": clean_choice(params.get("from"), (_EMPLOYEE_FROM_DETAIL,)),
    }


def _encode_employee_query(
    *,
    keyword: str = "",
    status: str = "",
    page: str = "",
    from_source: str = "",
) -> str:
    preserved = QueryDict(mutable=True)
    if keyword:
        preserved["q"] = keyword
    if status:
        preserved["status"] = status
    if page:
        preserved["page"] = page
    if from_source:
        preserved["from"] = from_source
    return preserved.urlencode()


def _employee_list_url(ctx: dict[str, str]) -> str:
    query = _encode_employee_query(
        keyword=ctx["q"],
        status=ctx["status"],
        page=ctx["page"],
    )
    return append_query(reverse("staff:employee_list"), query)


def _employee_detail_url(pk: int, ctx: dict[str, str]) -> str:
    query = _encode_employee_query(
        keyword=ctx["q"],
        status=ctx["status"],
        page=ctx["page"],
    )
    return append_query(reverse("staff:employee_detail", kwargs={"pk": pk}), query)


def _employee_edit_url(pk: int, ctx: dict[str, str], *, from_detail: bool = False) -> str:
    query = _encode_employee_query(
        keyword=ctx["q"],
        status=ctx["status"],
        page=ctx["page"],
        from_source=_EMPLOYEE_FROM_DETAIL if from_detail else "",
    )
    return append_query(reverse("staff:employee_edit", kwargs={"pk": pk}), query)


def _employee_stop_url(pk: int, ctx: dict[str, str]) -> str:
    query = _encode_employee_query(
        keyword=ctx["q"],
        status=ctx["status"],
        page=ctx["page"],
    )
    return append_query(reverse("staff:employee_stop", kwargs={"pk": pk}), query)


def _encode_attendance_me_query(
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> str:
    preserved = QueryDict(mutable=True)
    if date_from:
        preserved["date_from"] = date_from.isoformat()
    if date_to:
        preserved["date_to"] = date_to.isoformat()
    return preserved.urlencode()


def _encode_attendance_manage_query(
    *,
    employee_id: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    page: str = "",
) -> str:
    preserved = QueryDict(mutable=True)
    if employee_id:
        preserved["employee"] = employee_id
    if date_from:
        preserved["date_from"] = date_from.isoformat()
    if date_to:
        preserved["date_to"] = date_to.isoformat()
    if page:
        preserved["page"] = page
    return preserved.urlencode()


def _encode_attendance_adjust_return_query(
    *,
    employee_id: str = "",
    date_from: date | None = None,
    date_to: date | None = None,
    page: str = "",
) -> str:
    preserved = QueryDict(mutable=True)
    if employee_id:
        preserved["list_employee"] = employee_id
    if date_from:
        preserved["list_date_from"] = date_from.isoformat()
    if date_to:
        preserved["list_date_to"] = date_to.isoformat()
    if page:
        preserved["list_page"] = page
    return preserved.urlencode()


def _extract_attendance_return_context(
    params,
    *,
    default_from: date,
    default_to: date,
) -> dict:
    employee_id = clean_positive_int(params.get("list_employee"))
    date_from = clean_date(params.get("list_date_from"))
    date_to = clean_date(params.get("list_date_to"))
    if date_from or date_to:
        effective_from = date_from or default_from
        effective_to = date_to or default_to
        if effective_from > effective_to:
            date_from = None
            date_to = None
    page = clean_positive_page(params.get("list_page"))
    return {
        "employee_id": employee_id,
        "date_from": date_from,
        "date_to": date_to,
        "page": page,
    }


def _attendance_manage_url(ctx: dict) -> str:
    return append_query(
        reverse("staff:attendance_manage"),
        _encode_attendance_manage_query(**ctx),
    )


def _attendance_adjust_url(
    return_query: str = "",
    *,
    employee_id: int | None = None,
    work_date: date | None = None,
) -> str:
    params = QueryDict(mutable=True)
    if employee_id is not None:
        params["employee"] = str(employee_id)
    if work_date is not None:
        params["work_date"] = work_date.isoformat()
    if return_query:
        for key, value in QueryDict(return_query).items():
            params[key] = value
    return append_query(reverse("staff:attendance_adjust"), params.urlencode())


# ============================================================ CN04: HỒ SƠ NHÂN VIÊN
@perm_required("CN04")
def employee_list(request):
    q = clean_search_text(request.GET.get("q"), max_length=255)
    status = clean_choice(request.GET.get("status"), (Employee.WORKING, Employee.STOPPED))
    emps = Employee.objects.select_related("user").order_by("code", "pk")
    if q:
        emps = emps.filter(Q(full_name__icontains=q) | Q(code__icontains=q) | Q(phone__icontains=q))
    if status:
        emps = emps.filter(status=status)

    page_obj = Paginator(emps, PAGE_SIZE).get_page(request.GET.get("page"))
    emp_list = list(page_obj.object_list)
    filter_query = _encode_employee_query(keyword=q, status=status)
    page_str = str(page_obj.number) if page_obj.number > 1 else ""
    row_ctx = {"q": q, "status": status, "page": page_str, "from": ""}
    for e in emp_list:
        e.status_variant = "success" if e.status == Employee.WORKING else "neutral"
        e.detail_url = _employee_detail_url(e.pk, row_ctx)
        e.edit_url = _employee_edit_url(e.pk, row_ctx, from_detail=False)

    return render(request, "staff/employee_list.html", {
        "emps": emp_list,
        "page_obj": page_obj,
        "q": q,
        "status": status,
        "status_choices": Employee.STATUS_CHOICES,
        "is_filtered": bool(q or status),
        "query_string": filter_query,
    })


@perm_required("CN04")
def employee_create(request):
    form = EmployeeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            emp = services.create_employee(request.user, form.cleaned_data)
        except BusinessError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, f"Đã thêm nhân viên {emp.code}.")
            return redirect("staff:employee_detail", pk=emp.pk)
    return render(
        request,
        "hr_form.html",
        {
            "form": form,
            "title": "Thêm nhân viên",
            "back": "staff:employee_list",
            "back_url": reverse("staff:employee_list"),
        },
    )


def _render_employee_detail(request, emp, nav_ctx: dict[str, str], *, stop_form=None):
    logs = AuditLog.objects.filter(target=f"employee:{emp.pk}").select_related("actor")[:20]
    user_is_active = bool(emp.user and emp.user.is_active)
    return render(request, "staff/employee_detail.html", {
        "e": emp,
        "employee_status_variant": "success" if emp.status == Employee.WORKING else "neutral",
        "user_status_label": "Đang hoạt động" if user_is_active else "Đã khóa",
        "user_status_variant": "success" if user_is_active else "neutral",
        "stop_form": stop_form if stop_form is not None else StopForm(),
        "logs": logs,
        "list_url": _employee_list_url(nav_ctx),
        "edit_url": _employee_edit_url(emp.pk, nav_ctx, from_detail=True),
        "stop_url": _employee_stop_url(emp.pk, nav_ctx),
    })


@perm_required("CN04")
def employee_detail(request, pk):
    emp = get_object_or_404(Employee.objects.select_related("user"), pk=pk)
    nav_ctx = _extract_employee_context(request.GET)
    return _render_employee_detail(request, emp, nav_ctx)


@perm_required("CN04")
def employee_edit(request, pk):
    emp = get_object_or_404(Employee, pk=pk)
    nav_ctx = _extract_employee_context(request.GET)
    detail_url = _employee_detail_url(emp.pk, nav_ctx)
    back_url = (
        detail_url
        if nav_ctx["from"] == _EMPLOYEE_FROM_DETAIL
        else _employee_list_url(nav_ctx)
    )
    initial = {f: getattr(emp, f) for f in EmployeeForm.base_fields}
    form = EmployeeForm(request.POST or None, initial=initial, instance=emp)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_employee(request.user, emp, form.cleaned_data)
        except BusinessError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, f"Đã cập nhật hồ sơ nhân viên {emp.code}.")
            return redirect(detail_url)
    return render(
        request,
        "hr_form.html",
        {
            "form": form,
            "title": f"Sửa hồ sơ {emp.code}",
            "back": "staff:employee_list",
            "back_url": back_url,
        },
    )


@perm_required("CN04")
@require_POST
def employee_stop(request, pk):
    emp = get_object_or_404(Employee.objects.select_related("user"), pk=pk)
    nav_ctx = _extract_employee_context(request.GET)
    detail_url = _employee_detail_url(emp.pk, nav_ctx)
    if emp.status != Employee.WORKING:
        messages.error(request, "Nhân viên này đã ngừng hoạt động.")
        return redirect(detail_url)

    form = StopForm(request.POST)
    if form.is_valid():
        try:
            stopped_emp = services.stop_employee(
                request.user,
                emp,
                form.cleaned_data["reason"],
                form.cleaned_data["stop_date"],
            )
        except BusinessError as e:
            emp.refresh_from_db()
            if emp.status != Employee.WORKING:
                messages.error(request, str(e))
                return redirect(detail_url)
            form.add_error(None, str(e))
        else:
            locked_user = getattr(stopped_emp, "_locked_user", None)
            if locked_user:
                messages.success(
                    request,
                    f"Đã ngừng hoạt động nhân viên {stopped_emp.code} và khóa tài khoản liên kết {locked_user.username}.",
                )
            else:
                messages.success(
                    request,
                    f"Đã ngừng hoạt động nhân viên {stopped_emp.code}.",
                )
            return redirect(detail_url)

    return _render_employee_detail(request, emp, nav_ctx, stop_form=form)


# ============================================================ CN05: CHẤM CÔNG
@perm_required("CN05_SELF")
def attendance_me(request):
    """NV xem chấm công của chính mình (chỉ đọc) + nút Vào ca / Ra ca."""
    default_df, default_dt = services.default_range()
    form = DateRangeForm(
        request.GET or None,
        default_from=default_df,
        default_to=default_dt,
    )
    filter_invalid = form.is_bound and not form.is_valid()
    emp = Employee.objects.filter(user=request.user).first()

    if filter_invalid:
        df, dt = None, None
        qs = Attendance.objects.none()
        filter_query = ""
        is_filtered = True
    elif form.is_bound:
        normalize_dmy_filter_display(form, ("date_from", "date_to"))
        cleaned_from = form.cleaned_data["date_from"]
        cleaned_to = form.cleaned_data["date_to"]
        df = cleaned_from or default_df
        dt = cleaned_to or default_dt
        qs = (
            services.attendance_queryset(employee=emp, date_from=df, date_to=dt)
            if emp
            else Attendance.objects.none()
        )
        filter_query = _encode_attendance_me_query(date_from=cleaned_from, date_to=cleaned_to)
        is_filtered = bool(cleaned_from or cleaned_to)
    else:
        df, dt = default_df, default_dt
        qs = (
            services.attendance_queryset(employee=emp, date_from=df, date_to=dt)
            if emp
            else Attendance.objects.none()
        )
        filter_query = ""
        is_filtered = False

    page_obj = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    records = _attach_attendance_status(page_obj.object_list)

    today = None
    if emp:
        today = services.attendance_queryset(employee=emp).filter(work_date=timezone.localdate()).first()
    today_status_label, today_status_variant = _today_attendance_status(emp, today)

    return render(request, "staff/attendance_me.html", {
        "emp": emp,
        "records": records,
        "page_obj": page_obj,
        "today": today,
        "today_status_label": today_status_label,
        "today_status_variant": today_status_variant,
        "form": form,
        "df": df,
        "dt": dt,
        "is_filtered": is_filtered,
        "filter_invalid": filter_invalid,
        "query_string": filter_query,
    })


@perm_required("CN05_SELF")
@require_POST
def check_in(request):
    try:
        t = services.check_in(request.user)
        messages.success(request, f"Đã vào ca lúc {t:%H:%M:%S}.")
    except BusinessError as e:
        messages.error(request, str(e))
    return redirect("staff:attendance_me")


@perm_required("CN05_SELF")
@require_POST
def check_out(request):
    try:
        t = services.check_out(request.user)
        messages.success(request, f"Đã ra ca lúc {t:%H:%M:%S}.")
    except BusinessError as e:
        messages.error(request, str(e))
    return redirect("staff:attendance_me")


@perm_required("CN05_MANAGE")
def attendance_manage(request):
    default_df, default_dt = services.default_range()
    form = AttendanceFilterForm(
        request.GET or None,
        default_from=default_df,
        default_to=default_dt,
    )
    filter_invalid = form.is_bound and not form.is_valid()
    cleaned_emp_id = ""
    cleaned_from = None
    cleaned_to = None

    if filter_invalid:
        df, dt = None, None
        qs = Attendance.objects.none()
        filter_query = ""
        is_filtered = True
    elif form.is_bound:
        normalize_dmy_filter_display(form, ("date_from", "date_to"))
        cleaned_emp = form.cleaned_data["employee"]
        cleaned_from = form.cleaned_data["date_from"]
        cleaned_to = form.cleaned_data["date_to"]
        cleaned_emp_id = str(cleaned_emp.pk) if cleaned_emp else ""
        df = cleaned_from or default_df
        dt = cleaned_to or default_dt
        qs = services.attendance_queryset(employee=cleaned_emp, date_from=df, date_to=dt)
        filter_query = _encode_attendance_manage_query(
            employee_id=cleaned_emp_id,
            date_from=cleaned_from,
            date_to=cleaned_to,
        )
        is_filtered = bool(cleaned_emp or cleaned_from or cleaned_to)
    else:
        df, dt = default_df, default_dt
        qs = services.attendance_queryset(date_from=df, date_to=dt)
        filter_query = ""
        is_filtered = False

    page_obj = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    records = _attach_attendance_status(page_obj.object_list)
    page_str = str(page_obj.number) if page_obj.number > 1 else ""
    adjust_return_query = (
        ""
        if filter_invalid
        else _encode_attendance_adjust_return_query(
            employee_id=cleaned_emp_id,
            date_from=cleaned_from,
            date_to=cleaned_to,
            page=page_str,
        )
    )
    adjust_url = _attendance_adjust_url(adjust_return_query)
    for rec in records:
        rec.adjust_url = _attendance_adjust_url(
            adjust_return_query,
            employee_id=rec.employee_id,
            work_date=rec.work_date,
        )

    return render(request, "staff/attendance_manage.html", {
        "records": records,
        "page_obj": page_obj,
        "form": form,
        "df": df,
        "dt": dt,
        "is_filtered": is_filtered,
        "filter_invalid": filter_invalid,
        "query_string": filter_query,
        "adjust_url": adjust_url,
    })


@perm_required("CN05_MANAGE")
def attendance_adjust(request):
    default_df, default_dt = services.default_range()
    return_ctx = _extract_attendance_return_context(
        request.GET,
        default_from=default_df,
        default_to=default_dt,
    )
    back_url = _attendance_manage_url(return_ctx)

    initial = {}
    emp_id_str = clean_positive_int(request.GET.get("employee"))
    emp_id = int(emp_id_str) if emp_id_str else None
    work_date = clean_date(request.GET.get("work_date"))
    if emp_id is not None:
        initial["employee"] = emp_id
    if work_date is not None:
        initial["work_date"] = work_date
    if request.method == "GET" and emp_id is not None and work_date is not None:
        existing = Attendance.objects.filter(employee_id=emp_id, work_date=work_date).first()
        if existing:
            if existing.check_in is not None:
                initial["check_in"] = existing.check_in
            if existing.check_out is not None:
                initial["check_out"] = existing.check_out

    form = AdjustForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.adjust_attendance(
                request.user,
                d["employee"],
                d["work_date"],
                d["check_in"],
                d["check_out"],
                d["reason"],
            )
        except BusinessError as e:
            form.add_error(None, str(e))
        else:
            messages.success(
                request,
                f"Đã lưu chấm công cho nhân viên {d['employee'].code} ngày {d['work_date']:%d/%m/%Y} và ghi lịch sử điều chỉnh.",
            )
            return redirect(back_url)
    history = AttendanceHistory.objects.select_related("attendance__employee", "edited_by")[:15]
    return render(
        request,
        "hr_form.html",
        {
            "form": form,
            "title": "Bổ sung / điều chỉnh chấm công",
            "back": "staff:attendance_manage",
            "back_url": back_url,
            "history": history,
            "show_history": True,
        },
    )
