from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from apps.staff.models import Employee
from .roles import ALL_ROLES

User = get_user_model()

class AccountCreateForm(forms.Form):
    username = forms.CharField(label='Tên đăng nhập', max_length=150)
    email = forms.EmailField(label='Email')
    password = forms.CharField(label='Mật khẩu', widget=forms.PasswordInput)
    employee = forms.ModelChoiceField(label='Hồ sơ nhân viên', queryset=Employee.objects.filter(status=Employee.WORKING))
    role = forms.ChoiceField(label='Vai trò', choices=[(r, r) for r in ALL_ROLES])
    def clean_username(self):
        value=self.cleaned_data['username'].strip()
        if User.objects.filter(username__iexact=value).exists(): raise ValidationError('Tên đăng nhập đã tồn tại.')
        return value
    def clean_email(self):
        value=self.cleaned_data['email'].strip()
        if User.objects.filter(email__iexact=value).exists(): raise ValidationError('Email đã được sử dụng.')
        return value
    def clean_employee(self):
        emp=self.cleaned_data['employee']
        if emp.user_id: raise ValidationError('Nhân viên này đã có tài khoản.')
        return emp
    def clean_password(self):
        value=self.cleaned_data['password']
        validate_password(value)
        return value

class AccountEditForm(forms.Form):
    email=forms.EmailField(label='Email')
    roles=forms.MultipleChoiceField(label='Vai trò', choices=[(r,r) for r in ALL_ROLES], widget=forms.CheckboxSelectMultiple)
    def __init__(self,*args,user=None,**kwargs):
        self.user=user
        super().__init__(*args,**kwargs)
    def clean_email(self):
        value=self.cleaned_data['email'].strip()
        qs=User.objects.filter(email__iexact=value)
        if self.user: qs=qs.exclude(pk=self.user.pk)
        if qs.exists(): raise ValidationError('Email đã được sử dụng.')
        return value

class ReasonForm(forms.Form):
    reason=forms.CharField(label='Lý do', max_length=255)
