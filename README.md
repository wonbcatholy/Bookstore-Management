# Bookstore Management System

Hệ thống quản lý nhà sách — Đồ án môn SE104 (Nhập môn Công nghệ phần mềm).

Ứng dụng web hỗ trợ quản lý hoạt động nội bộ nhà sách, từ danh mục sách, nhập hàng và tồn kho đến bán hàng, thanh toán, khách hàng và nhân sự. Frontend và backend nằm trong cùng một Django project, sử dụng Django Templates để render giao diện.

## 1. Công nghệ

| Thành phần | Công nghệ |
|---|---|
| Ngôn ngữ | Python 3.10+ |
| Backend | Django 5.2.x |
| Frontend | Django Templates, HTML, CSS, JavaScript thuần |
| Cơ sở dữ liệu | SQLite 3, Django ORM |
| Cấu hình | python-dotenv |
| Quản lý mã nguồn | Git, GitHub |

## 2. Phạm vi và cấu trúc mã nguồn

Tài liệu này hướng dẫn sử dụng nhánh `dev` — nhánh tích hợp của nhóm.

| Thư mục | Trách nhiệm |
|---|---|
| `apps/accounts/` | Tài khoản, vai trò và phân quyền |
| `apps/staff/` | Nhân viên, chấm công |
| `apps/books/` | Sách, tác giả, thể loại, nhà xuất bản |
| `apps/inventory/` | Nhà cung cấp, phiếu nhập, tồn kho |
| `apps/customers/` | Khách hàng, điểm tích lũy |
| `apps/sales/` | Giỏ hàng tại quầy, hóa đơn, thanh toán |
| `apps/store_config/` | Cấu hình cửa hàng |
| `apps/reports/` | Phân hệ báo cáo (không khẳng định đã hoàn thiện) |
| `apps/common/` | Thành phần dùng chung, điều hướng |
| `config/` | Cấu hình Django và URL gốc |
| `templates/` | Giao diện HTML và component dùng chung |
| `static/` | CSS, JavaScript và tài nguyên tĩnh |
| `manage.py` | Lệnh quản trị Django |
| `requirements.txt` | Danh sách thư viện |
| `.env.example` | Mẫu cấu hình môi trường |

## 3. Cài đặt và chạy ứng dụng

### 3.1. Clone đúng nhánh

```bash
git clone --branch dev https://github.com/wonbcatholy/Bookstore-Management.git
cd Bookstore-Management
```

### 3.2. Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Nếu PowerShell chặn kích hoạt môi trường ảo, dùng Command Prompt với `.venv\Scripts\activate.bat`.

### 3.3. macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

### 3.4. Cấu hình môi trường

Chỉnh `.env` nếu cần:

```dotenv
DJANGO_SECRET_KEY=replace-with-your-own-random-secret
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DB_ENGINE=django.db.backends.sqlite3
DB_NAME=db.sqlite3
```

Không sử dụng secret mẫu hoặc bật DEBUG trên môi trường production.

### 3.5. Khởi tạo cơ sở dữ liệu

```bash
python manage.py migrate
```

Migration tạo schema phù hợp với mã nguồn đang checkout. Không cần tạo project Django mới hoặc chạy `makemigrations` khi chỉ cài đặt để demo.

### 3.6. Tạo dữ liệu demo

Chạy theo thứ tự trong báo cáo thiết kế CSDL:

```bash
python manage.py seed_data
python manage.py seed_demo_users
python manage.py seed_suppliers
python manage.py seed_imports
python manage.py seed_customers
python manage.py seed_invoices
python manage.py seed_staff
```

Chỉ sử dụng dữ liệu demo trên môi trường phát triển. Lệnh `seed_demo_users` yêu cầu DEBUG=True.

### 3.7. Khởi động server

```bash
python manage.py check
python manage.py runserver
```

- Ứng dụng: http://127.0.0.1:8000/
- Django Admin: http://127.0.0.1:8000/admin/
- Health check: http://127.0.0.1:8000/health/
- UI Kit (sau đăng nhập): http://127.0.0.1:8000/ui-kit/

Dừng server bằng Ctrl+C. Có thể đổi cổng bằng `python manage.py runserver 8001`.

## 4. Tài khoản và phân quyền

| Username demo | Django Group | Vai trò |
|---|---|---|
| `admin_demo` | Admin | Quản trị viên |
| `sales_demo` | Sales Staff | Nhân viên bán hàng |
| `inventory_demo` | Inventory Staff | Nhân viên kho |

Mật khẩu mặc định của các tài khoản demo mới tạo: `Demo@12345`. Không dùng các tài khoản này trên production. Tài khoản demo không phải Django superuser.

Để tạo tài khoản quản trị Django riêng:

```bash
python manage.py createsuperuser
```

Menu được cấu hình tại `apps/common/navigation.py`; hằng số vai trò tại `apps/accounts/roles.py`. Việc ẩn menu không thay thế kiểm tra quyền ở backend.

## 5. Cơ sở dữ liệu và nghiệp vụ

Django models và migrations là nguồn chuẩn của schema. Các nhóm bảng chính gồm tài khoản, nhân sự, sách, kho, khách hàng, bán hàng, cấu hình và nhật ký.

Theo tài liệu thiết kế CSDL đi kèm báo cáo SE104:

- Tiền lưu dưới dạng số nguyên VNĐ; thời điểm lưu UTC và hiển thị theo Asia/Ho_Chi_Minh.
- PK, FK, UNIQUE và CHECK bảo vệ tính toàn vẹn dữ liệu.
- Snapshot lưu thông tin sách, đơn giá và cấu hình tại thời điểm lập chứng từ.
- Phiếu nhập chỉ cộng tồn một lần khi xác nhận; tồn kho không âm.
- Mỗi giao dịch giỏ hàng chỉ tạo một hóa đơn; mỗi hóa đơn tối đa một thanh toán.
- Lịch sử điểm có khóa chống ghi trùng và kiểm tra số dư.

Báo cáo cung cấp thêm script `schema.sql` để khởi tạo SQLite từ file rỗng. Script này chưa nằm trong cây thư mục `dev` đã kiểm tra. Không chạy script sau khi đã migrate cùng database. Script báo cáo có thêm hai bảng CN17, vì vậy không mặc định tương đương schema của nhánh `dev`.

## 6. Kiến trúc và quy ước phát triển

- Model: định nghĩa dữ liệu và ràng buộc.
- Form: tiếp nhận và kiểm tra dữ liệu đầu vào.
- Service: xử lý nghiệp vụ, phối hợp cập nhật dữ liệu.
- View: tiếp nhận request, kiểm tra quyền, gọi nghiệp vụ và trả response.
- Template: hiển thị giao diện, kế thừa `templates/base.html`.

Sử dụng component chung trong `templates/components/` như button, form, form_field, table, pagination, messages, status_badge và error_summary. Các block của base template gồm `title`, `page_title`, `page_subtitle`, `page_actions`, `content`, `extra_css`, `extra_js`.

Giữ tên bảng và thuộc tính hiện có để tránh thay đổi schema ngoài phạm vi. Khi sửa model, tạo và review migration rồi commit cùng mã nguồn. Dùng CSRF cho POST; kiểm tra quyền phía server; sử dụng transaction khi cập nhật nhiều bảng liên quan. Không commit `.env`, `.venv/`, `db.sqlite3` hoặc secret thật.

## 7. Kiểm thử

```bash
python manage.py check
python manage.py test
python manage.py makemigrations --check --dry-run
python manage.py showmigrations
```

Có thể chạy riêng một phân hệ, ví dụ `python manage.py test apps.books`.

Các kịch bản demo đề xuất: đăng nhập theo vai trò, tìm sách, lập và xác nhận phiếu nhập, kiểm tra tồn, tạo khách hàng, lập giỏ hàng, thanh toán và kiểm tra lịch sử điểm. Đây là checklist kiểm tra, không phải kết quả kiểm thử đã chạy.

## 8. Quy trình Git

- `main`: nhánh ổn định.
- `dev`: nhánh tích hợp.
- `feature/*`: phát triển chức năng.
- `fix/*`: sửa lỗi.
- `docs/*`: cập nhật tài liệu.

```bash
git switch dev
git pull --ff-only origin dev
git switch -c feature/ten-chuc-nang
# Thực hiện thay đổi và kiểm thử
git add <cac-file-da-sua>
git commit -m "feat: describe the change"
git push -u origin feature/ten-chuc-nang
```

Tạo Pull Request vào `dev` để nhóm review. Commit sử dụng các tiền tố `feat`, `fix`, `docs`, `style`, `refactor`, `test`, `chore`.

## 9. Trạng thái và giới hạn

- `dev` có các module nghiệp vụ nhiều hơn `main` tại thời điểm rà soát.
- CN17 (hủy và hoàn trả) có nhánh `feature/cancellation-and-returns` riêng; không coi là đã tích hợp vào `dev`.
- Theo báo cáo, migration của `dev` tạo 34 bảng; script SQL báo cáo tạo 36 bảng bao gồm CN17. Cần kiểm tra lại khi merge hoặc thay đổi migration.
- Một số tên bảng và thuộc tính khác ERD v0.2; chi tiết xem báo cáo thiết kế CSDL.
- SQLite `lower()` có giới hạn đối với chữ có dấu; ứng dụng cần kiểm tra bổ sung.
- Sách mẫu chưa có dòng tồn kho được ứng dụng xem là tồn 0.

## 10. Xử lý lỗi thường gặp

| Lỗi | Cách xử lý |
|---|---|
| No module named django | Kích hoạt venv và cài requirements |
| No such table | Chạy migrate trên đúng nhánh và database |
| Port is already in use | Chạy server trên cổng khác |
| Không thấy chức năng | Kiểm tra nhánh dev, vai trò và trạng thái tích hợp |
| Không có dữ liệu demo | Chạy các lệnh seed theo đúng thứ tự |

