# Deploy lên PythonAnywhere

Ứng dụng dùng SQLite nên cần nơi giữ được file trên đĩa. Gói miễn phí của PythonAnywhere đáp ứng; Render free thì không (file SQLite mất mỗi lần khởi động lại).

Trong các lệnh dưới đây, thay `USERNAME` bằng tên tài khoản PythonAnywhere và `3.13` bằng phiên bản Python bạn chọn (từ 3.10 trở lên; bản tạo virtualenv và bản của web app phải giống nhau).

## 1. Tải code và cài thư viện

Mở **Consoles → Bash**:

```bash
git clone --branch dev https://github.com/wonbcatholy/Bookstore-Management.git
cd Bookstore-Management
mkvirtualenv --python=/usr/bin/python3.13 homebook
pip install -r requirements.txt
```

## 2. Tạo `.env`

Chạy tại thư mục chứa `manage.py`. Lệnh tự sinh secret key; `$USER` là tên tài khoản của bạn.

```bash
cat > .env <<EOF
DJANGO_SECRET_KEY='$(python -c "import secrets; print(secrets.token_urlsafe(64))")'
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=$USER.pythonanywhere.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://$USER.pythonanywhere.com
DB_NAME=db.sqlite3
EOF
chmod 600 .env
```

## 3. Khởi tạo dữ liệu

```bash
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser
```

Superuser có sẵn vai trò Quản trị viên; dùng tài khoản này để tạo tài khoản cho nhân viên bán hàng và kho.

Nếu muốn có sẵn sách, nhà cung cấp và khách hàng mẫu:

```bash
python manage.py seed_data
python manage.py seed_suppliers
python manage.py seed_customers
```

Không chạy `seed_demo_users` trên server: mật khẩu demo được công khai trong README, và lệnh tự từ chối khi `DJANGO_DEBUG=False`. `seed_imports`, `seed_invoices` và `seed_staff` dựa vào các tài khoản demo đó nên cũng bỏ qua.

## 4. Cấu hình web app

Vào **Web → Add a new web app → Manual configuration** (không chọn "Django"), chọn cùng phiên bản Python, rồi điền:

| Mục | Giá trị |
|---|---|
| Source code | `/home/USERNAME/Bookstore-Management` |
| Working directory | `/home/USERNAME/Bookstore-Management` |
| Virtualenv | `homebook` |
| Static files: URL | `/static/` |
| Static files: Directory | `/home/USERNAME/Bookstore-Management/staticfiles` |
| Force HTTPS | Bật |

Mở **WSGI configuration file** trong tab Web, xóa hết nội dung và thay bằng:

```python
import os
import sys

path = "/home/USERNAME/Bookstore-Management"
if path not in sys.path:
    sys.path.insert(0, path)

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
```

Lưu lại và bấm **Reload**.

## 5. Kiểm tra

- `https://USERNAME.pythonanywhere.com/health/` trả về `"status": "ok"`.
- Trang đăng nhập có đủ màu sắc và logo; đăng nhập bằng superuser được.

| Hiện tượng | Cách xử lý |
|---|---|
| Lỗi 500 hoặc "Something went wrong" | Xem **Error log** trong tab Web |
| `DisallowedHost` hoặc lỗi 400 | Sửa `DJANGO_ALLOWED_HOSTS` trong `.env` |
| Lỗi 403 CSRF khi đăng nhập | `DJANGO_CSRF_TRUSTED_ORIGINS` phải có `https://` và đúng tên miền |
| Trang không có CSS | Chạy `collectstatic`, kiểm tra mục Static files |

Sau khi sửa `.env` phải bấm **Reload**.

## Cập nhật phiên bản mới

```bash
cd ~/Bookstore-Management
workon homebook
cp db.sqlite3 ~/homebook-$(date +%F-%H%M).sqlite3
git pull
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
```

Sau đó bấm **Reload**. Nên sao lưu lúc không có ai đang thao tác.
