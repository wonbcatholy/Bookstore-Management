from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from apps.staff.models import Employee
from .roles import ADMIN, ALL_ROLES, ROLE_LABELS

User = get_user_model()
ROLE_CHOICES = [(r, ROLE_LABELS[r]) for r in ALL_ROLES]
SUPERUSER_ADMIN_REQUIRED_ERROR = (
    'Tài khoản quản trị hệ thống (superuser) luôn có vai trò Quản trị viên, không thể gỡ tại đây.'
)

class AccountCreateForm(forms.Form):
    username = forms.CharField(
        label='Tên đăng nhập',
        max_length=150,
        widget=forms.TextInput(attrs={'autocomplete': 'username', 'placeholder': 'Nhập tên đăng nhập'}),
    )
    email = forms.EmailField(
        label='Email',
        widget=forms.EmailInput(attrs={'autocomplete': 'email', 'placeholder': 'example@nhasach.vn'}),
    )
    password = forms.CharField(
        label='Mật khẩu',
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password', 'placeholder': 'Nhập mật khẩu'}),
    )
    employee = forms.ModelChoiceField(
        label='Hồ sơ nhân viên',
        queryset=Employee.objects.filter(status=Employee.WORKING),
        empty_label='— Chọn nhân viên —',
    )
    role = forms.ChoiceField(label='Vai trò', choices=[('', '— Chọn vai trò —'), *ROLE_CHOICES])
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
        value = self.cleaned_data['password']
        username = (self.cleaned_data.get('username') or '').strip()
        email = (self.cleaned_data.get('email') or '').strip()
        candidate = User(username=username, email=email) if (username or email) else None
        validate_password(value, user=candidate)
        return value

class AccountEditForm(forms.Form):
    email = forms.EmailField(
        label='Email',
        widget=forms.EmailInput(attrs={'autocomplete': 'email'}),
    )
    roles = forms.MultipleChoiceField(
        label='Vai trò',
        choices=ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        error_messages={'required': 'Tài khoản phải có ít nhất một vai trò.'},
    )
    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if self.user and self.user.is_superuser:
            self.fields['roles'].error_messages = {
                **self.fields['roles'].error_messages,
                'required': SUPERUSER_ADMIN_REQUIRED_ERROR,
            }

    def clean_email(self):
        value = self.cleaned_data['email'].strip()
        qs = User.objects.filter(email__iexact=value)
        if self.user:
            qs = qs.exclude(pk=self.user.pk)
        if qs.exists():
            raise ValidationError('Email đã được sử dụng.')
        return value

    def clean_roles(self):
        roles = self.cleaned_data['roles']
        if self.user and self.user.is_superuser and ADMIN not in roles:
            raise ValidationError(SUPERUSER_ADMIN_REQUIRED_ERROR)
        return roles

class ReasonForm(forms.Form):
    reason = forms.CharField(
        label='Lý do khóa',
        max_length=255,
        widget=forms.TextInput(attrs={'placeholder': 'Nhập lý do khóa'}),
        error_messages={
            'required': 'Vui lòng nhập lý do khóa tài khoản.',
            'max_length': 'Lý do khóa không được vượt quá 255 ký tự.',
        },
    )
