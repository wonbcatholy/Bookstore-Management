from datetime import date, time
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone
from apps.accounts.roles import ADMIN, SALES
from apps.common.exceptions import BusinessError
from . import services
from .models import Attendance, AttendanceHistory, Employee

User = get_user_model()
PW = 'Str0ng-Passw0rd!'

def emp(n, **kw):
    data = {'full_name': f'NV {n}', 'phone': f'09000000{n:02d}', 'hire_date': date(2025, 1, 1)}
    data.update(kw)
    return services.create_employee(None, data)

def account(employee, username, role):
    user = User.objects.create_user(username=username, email=f'{username}@example.test', password=PW)
    user.groups.add(Group.objects.get(name=role))
    employee.user = user
    employee.save(update_fields=['user'])
    return user

class EmployeeTests(TestCase):
    def test_auto_code_and_defaults(self):
        employee = emp(1)
        self.assertEqual(employee.code, f'NV{employee.pk:04d}')
        self.assertEqual(employee.status, Employee.WORKING)
        self.assertIsNone(employee.user)

    def test_validation_and_uniqueness(self):
        emp(1, citizen_id='012345678901')
        with self.assertRaises(BusinessError): emp(2, phone='0900000001')
        with self.assertRaises(BusinessError): emp(3, citizen_id='012345678901')
        with self.assertRaises(BusinessError): emp(4, phone='12345')
        emp(5); emp(6)

    def test_stop_locks_account_in_one_transaction(self):
        admin = account(emp(1), 'adm', ADMIN)
        employee = emp(2); user = account(employee, 'sale', SALES)
        services.stop_employee(admin, employee, 'nghỉ việc', date(2025, 6, 1))
        employee.refresh_from_db(); user.refresh_from_db()
        self.assertEqual(employee.status, Employee.STOPPED)
        self.assertFalse(user.is_active)

    def test_stop_last_admin_rolls_back(self):
        employee = emp(1); user = account(employee, 'adm', ADMIN)
        with self.assertRaises(BusinessError):
            services.stop_employee(None, employee, 'nghỉ', date(2025, 6, 1))
        employee.refresh_from_db(); user.refresh_from_db()
        self.assertEqual(employee.status, Employee.WORKING)
        self.assertTrue(user.is_active)

    def test_stop_validation(self):
        employee = emp(1)
        with self.assertRaises(BusinessError): services.stop_employee(None, employee, '', date(2025, 6, 1))
        with self.assertRaises(BusinessError): services.stop_employee(None, employee, 'x', date(2024, 1, 1))

class AttendanceTests(TestCase):
    def setUp(self):
        self.employee = emp(1)
        self.user = account(self.employee, 'sale', SALES)
        self.admin = account(emp(2), 'adm', ADMIN)

    def test_check_in_out_flow(self):
        with self.assertRaises(BusinessError): services.check_out(self.user)
        services.check_in(self.user)
        with self.assertRaises(BusinessError): services.check_in(self.user)
        services.check_out(self.user)
        with self.assertRaises(BusinessError): services.check_out(self.user)
        self.assertEqual(Attendance.objects.filter(employee=self.employee).count(), 1)

    def test_user_without_employee_profile_rejected(self):
        loner = User.objects.create_user('loner', 'l@example.test', PW)
        with self.assertRaises(BusinessError): services.check_in(loner)

    def test_adjust_rules_and_history(self):
        day = date(2025, 3, 3)
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, day, time(17), time(8), 'sai')
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, day, time(8), time(17), '')
        with self.assertRaises(BusinessError): services.adjust_attendance(self.admin, self.employee, timezone.localdate().replace(year=2999), time(8), time(17), 'x')
        attendance = services.adjust_attendance(self.admin, self.employee, day, time(8), time(17), 'bổ sung')
        services.adjust_attendance(self.admin, self.employee, day, time(8, 30), time(17), 'sửa giờ vào')
        attendance.refresh_from_db()
        self.assertEqual(attendance.check_in, time(8, 30))
        history = AttendanceHistory.objects.filter(attendance=attendance).first()
        self.assertEqual((history.old_check_in, history.new_check_in), (time(8), time(8, 30)))
        self.assertEqual(AttendanceHistory.objects.filter(attendance=attendance).count(), 2)
