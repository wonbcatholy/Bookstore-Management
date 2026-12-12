from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from apps.accounts.permissions import perm_required
from apps.common.exceptions import BusinessError
from apps.common.models import AuditLog

from . import services
from .forms import AdjustForm, AttendanceFilterForm, DateRangeForm, EmployeeForm, StopForm
from .models import Attendance, AttendanceHistory, Employee


# ============================================================ CN04: HỒ SƠ NHÂN VIÊN
@perm_required("CN04")
def employee_list(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    emps = Employee.objects.select_related("user")
    if q:
        emps = emps.filter(Q(full_name__icontains=q) | Q(code__icontains=q) | Q(phone__icontains=q))
    if status in (Employee.WORKING, Employee.STOPPED):
        emps = emps.filter(status=status)
    return render(request, "staff/employee_list.html", {
        "emps": emps,
        "q": q,
        "status": status,
        "status_choices": Employee.STATUS_CHOICES,
        "is_filtered": bool(q or status),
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
    return render(request, "hr_form.html", {"form": form, "title": "Thêm nhân viên", "back": "staff:employee_list"})


@perm_required("CN04")
def employee_detail(request, pk):
    emp = get_object_or_404(Employee.objects.select_related("user"), pk=pk)
    logs = AuditLog.objects.filter(target=f"employee:{pk}").select_related("actor")[:20]
    return render(request, "staff/employee_detail.html", {"e": emp, "stop_form": StopForm(), "logs": logs})


@perm_required("CN04")
def employee_edit(request, pk):
    emp = get_object_or_404(Employee, pk=pk)
    initial = {f: getattr(emp, f) for f in EmployeeForm.base_fields}
    form = EmployeeForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_employee(request.user, emp, form.cleaned_data)
        except BusinessError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, "Đã cập nhật hồ sơ.")
            return redirect("staff:employee_detail", pk=pk)
    return render(request, "hr_form.html", {"form": form, "title": f"Sửa hồ sơ {emp.code}", "back": "staff:employee_list"})


@perm_required("CN04")
@require_POST
def employee_stop(request, pk):
    emp = get_object_or_404(Employee, pk=pk)
    form = StopForm(request.POST)
    try:
        if not form.is_valid():
            raise BusinessError("Vui lòng nhập lý do và ngày nghỉ hợp lệ.")
        services.stop_employee(request.user, emp, form.cleaned_data["reason"], form.cleaned_data["stop_date"])
        messages.success(request, "Đã ngừng hoạt động nhân viên và khóa tài khoản liên kết (nếu có).")
    except BusinessError as e:
        messages.error(request, str(e))
    return redirect("staff:employee_detail", pk=pk)


# ============================================================ CN05: CHẤM CÔNG
@perm_required("CN05_SELF")
def attendance_me(request):
    """NV xem chấm công của chính mình (chỉ đọc) + nút Vào ca / Ra ca."""
    df, dt = services.default_range()
    form = DateRangeForm(request.GET or None)
    if form.is_valid():
        df, dt = form.cleaned_data["date_from"] or df, form.cleaned_data["date_to"] or dt
    emp = Employee.objects.filter(user=request.user).first()
    records = services.attendance_queryset(employee=emp, date_from=df, date_to=dt) if emp else []
    today = None
    if emp:
        from django.utils import timezone
        today = services.attendance_queryset(employee=emp).filter(work_date=timezone.localdate()).first()
    return render(request, "staff/attendance_me.html", {
        "emp": emp, "records": records, "today": today, "form": form, "df": df, "dt": dt})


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
    df, dt = services.default_range()
    form = AttendanceFilterForm(request.GET or None)
    emp = None
    if form.is_valid():
        df, dt = form.cleaned_data["date_from"] or df, form.cleaned_data["date_to"] or dt
        emp = form.cleaned_data["employee"]
    records = services.attendance_queryset(employee=emp, date_from=df, date_to=dt)
    return render(request, "staff/attendance_manage.html", {
        "records": records,
        "form": form,
        "df": df,
        "dt": dt,
        "is_filtered": bool(request.GET.get("employee") or request.GET.get("date_from") or request.GET.get("date_to")),
    })


@perm_required("CN05_MANAGE")
def attendance_adjust(request):
    initial = {}
    raw_emp = request.GET.get("employee")
    raw_date = request.GET.get("work_date")
    emp_id = None
    work_date = None
    if raw_emp:
        try:
            emp_id = int(raw_emp)
        except (TypeError, ValueError):
            emp_id = None
        else:
            initial["employee"] = emp_id
    if raw_date:
        try:
            work_date = parse_date(raw_date)
        except (TypeError, ValueError):
            work_date = None
        if work_date is not None:
            initial["work_date"] = work_date
    if request.method == "GET" and emp_id is not None and work_date is not None:
        try:
            existing = Attendance.objects.filter(employee_id=emp_id, work_date=work_date).first()
        except OverflowError:
            existing = None
        if existing:
            if existing.check_in is not None:
                initial["check_in"] = existing.check_in
            if existing.check_out is not None:
                initial["check_out"] = existing.check_out
    form = AdjustForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.adjust_attendance(request.user, d["employee"], d["work_date"],
                                       d["check_in"], d["check_out"], d["reason"])
        except BusinessError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, "Đã lưu chấm công và ghi lịch sử điều chỉnh.")
            return redirect("staff:attendance_manage")
    history = AttendanceHistory.objects.select_related("attendance__employee", "edited_by")[:15]
    return render(request, "hr_form.html", {"form": form, "title": "Bổ sung / điều chỉnh chấm công",
                                            "back": "staff:attendance_manage", "history": history,
                                            "show_history": True})
