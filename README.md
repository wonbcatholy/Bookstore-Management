<div align="center">
  <img src="static/brand/favicon.svg" width="88" alt="HOMEBOOK logo" />
  <h1>HOMEBOOK</h1>
  <p>Quản lý nhà sách · Đơn giản hơn mỗi ngày</p>
  <p>🐍 Python 3.10+ &nbsp; | &nbsp; Django 5.2 &nbsp; | &nbsp; SQLite</p>
</div>

HOMEBOOK là ứng dụng web quản lý hoạt động nội bộ nhà sách, từ nhập sách, theo dõi tồn kho đến bán hàng, khách hàng và nhân sự. Đây là đồ án môn SE104 – Nhập môn Công nghệ phần mềm.

[Chức năng](#chức-năng) · [Cài đặt](#cài-đặt) · [Sử dụng](#sử-dụng) · [Kiểm thử](#kiểm-thử)

## 🖼️ Giao diện

![Màn hình đăng nhập HOMEBOOK](docs/images/login.webp)

*Ảnh chụp bản V4: bố cục đăng nhập toàn màn hình. V5/V6 đã giảm kích thước chữ và khôi phục màu minh họa bên trái.*

<details>
<summary>Xem ảnh các phân hệ và thanh toán</summary>

![Các phân hệ](docs/images/modules.webp)

*Ảnh bản V2: V3 trở đi đã chuyển sang nút ngang có icon và bỏ mã CN trên dashboard.*

![Thanh toán](docs/images/payment.webp)

*Ảnh trước khi chỉnh thông báo ở V6; dùng để minh họa luồng thanh toán, không phải giao diện V6 đã xác minh.*
</details>

## Chức năng

| Phân hệ | Tác vụ |
|---|---|
| 🛒 Bán hàng | Bán tại quầy, giỏ hàng, hóa đơn, thanh toán tiền mặt/chuyển khoản, hủy và hoàn trả |
| 👥 Khách hàng | Quản lý thông tin khách hàng, xem điểm tích lũy và lịch sử |
| 📚 Sách | Tra cứu, quản lý sách, tác giả, thể loại, nhà xuất bản |
| 📦 Kho | Nhà cung cấp, phiếu nhập sách, theo dõi tồn kho |
| 🗓️ Nhân sự | Quản lý nhân viên, chấm công cá nhân và quản lý chấm công |
| 🔐 Quản trị | Tài khoản, ba vai trò cố định, phân quyền, cấu hình cửa hàng |
| 📊 Báo cáo | Thống kê bán hàng và báo cáo theo khoảng thời gian |

Các chức năng hiển thị và thao tác phụ thuộc quyền của tài khoản. Admin thuần chỉ xem giỏ hàng, không thực hiện bán hàng tại quầy.

## Cài đặt

### 1. Chuẩn bị

- Cài [Python](https://www.python.org/downloads/) (khuyến nghị 3.12) và trình soạn thảo như VS Code.
- Giải nén ZIP HOMEBOOK, mở thư mục `Bookstore-Management` chứa `manage.py` và `requirements.txt`.
- Mở Terminal tại thư mục này. Không cần cài Node.js hoặc máy chủ cơ sở dữ liệu riêng cho bản SQLite.

Nếu làm việc với repository nhóm, có thể clone nhánh `dev` (không bảo đảm nhánh này đã chứa bản ZIP V6):

```bash
git clone --branch dev https://github.com/wonbcatholy/Bookstore-Management.git
cd Bookstore-Management
```

### 2. Tạo môi trường và cài thư viện

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows (PowerShell)**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Nếu PowerShell chặn kích hoạt, mở Command Prompt và chạy `.venv\Scripts\activate.bat`, sau đó cài requirements.

### 3. Khởi tạo dữ liệu

```bash
python manage.py migrate
```

Lệnh này tạo hoặc cập nhật các bảng trong `db.sqlite3`. Bản ZIP không có sẵn database demo. Không cần chạy `makemigrations` để cài đặt.

Chỉ chạy nhóm lệnh dưới đây khi chuẩn bị dữ liệu demo trên database phát triển:

```bash
python manage.py seed_data
python manage.py seed_demo_users
python manage.py seed_suppliers
python manage.py seed_imports
python manage.py seed_customers
python manage.py seed_invoices
python manage.py seed_staff
```

### 4. Chạy website

```bash
python manage.py check
python manage.py collectstatic --noinput
python manage.py runserver
```

Mở **[http://127.0.0.1:8000/](http://127.0.0.1:8000/)**. Dừng server bằng `Ctrl+C`.

### 5. Tài khoản demo

| Vai trò | Tên đăng nhập | Mật khẩu mặc định khi tạo mới |
|---|---|---|
| 🔐 Quản trị viên | `admin_demo` | `Demo@12345` |
| 🛒 Nhân viên bán hàng | `sales_demo` | `Demo@12345` |
| 📦 Nhân viên kho | `inventory_demo` | `Demo@12345` |

Tài khoản demo chỉ dùng local, yêu cầu DEBUG=True. Tài khoản đã tồn tại có thể có mật khẩu khác.

## Sử dụng

| Vai trò | Luồng thao tác gợi ý |
|---|---|
| 🛒 Bán hàng | Đăng nhập → tra cứu sách → bán hàng tại quầy → chọn khách nếu có → thanh toán → xem hóa đơn |
| 📦 Kho | Đăng nhập → quản lý sách → phiếu nhập → xác nhận nhập → kiểm tra tồn kho |
| 🔐 Admin | Đăng nhập → quản lý tài khoản, nhân viên, cấu hình → xem hóa đơn, xử lý hoàn trả và báo cáo |

Thanh toán cần đủ số tiền; hệ thống không hỗ trợ ghi nợ. Tồn kho được cập nhật theo giao dịch hợp lệ. Hoàn trả và điểm tích lũy tuân theo quy tắc nghiệp vụ hiện có.

### Chạy lại những lần sau

Kích hoạt `.venv` theo hệ điều hành ở bước 2, rồi chạy:

```bash
python manage.py runserver
```

Nếu cập nhật source, sao lưu database trước, chạy `python manage.py migrate` và `python manage.py collectstatic --noinput` nếu cần. Không tạo lại dữ liệu demo trên database đang sử dụng. Tải lại trình duyệt bằng Ctrl+Shift+R (Windows) hoặc Command+Shift+R (Mac).

## Cấu trúc dự án

```text
Bookstore-Management/
├── apps/          # Các phân hệ nghiệp vụ
├── config/        # Cấu hình Django
├── templates/     # Giao diện HTML
├── static/        # CSS, JavaScript, logo
├── staticfiles/   # Tài nguyên sau collectstatic
├── docs/images/   # Ảnh minh họa README
├── manage.py
└── requirements.txt
```

Frontend dùng Django Templates, HTML, CSS và JavaScript; backend dùng Django ORM, forms, views và services. SQLite là cấu hình mặc định của bản chạy local.

## Kiểm thử

```bash
python manage.py check
python manage.py test
python manage.py makemigrations --check --dry-run
```

Chạy riêng phân hệ: `python manage.py test apps.books`. Các lệnh trên là hướng dẫn, không phải kết quả kiểm thử mới. Bản V6 chưa được nghiệm thu hồi quy toàn bộ hoặc xác minh trực quan tất cả màn hình. Xem `FIX_SCOPE.md` để biết giới hạn nghiệp vụ còn lại, gồm luồng tạo/sửa hóa đơn nháp và kiểm thử PostgreSQL.

## 🛠️ Xử lý lỗi

| Hiện tượng | Cách xử lý |
|---|---|
| No module named django | Kích hoạt `.venv` và cài requirements |
| No such table | Chạy migrate tại đúng thư mục dự án |
| Port already in use | Dừng server cũ hoặc chạy `python manage.py runserver 8001` |
| Không thấy chức năng | Kiểm tra vai trò tài khoản |
| Giao diện vẫn cũ | Collectstatic rồi tải lại trình duyệt |
| Không đăng nhập được demo | Kiểm tra đã chạy seed_demo_users và mật khẩu hiện tại |

## 🔧 Cấu hình nâng cao

Bản ZIP có cấu hình mặc định để chạy local, không bắt buộc tạo `.env`. Nếu cần, tạo `.env` tại thư mục chứa `manage.py` với các biến sau:

```dotenv
DJANGO_SECRET_KEY=replace-with-your-own-random-secret
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DB_ENGINE=django.db.backends.sqlite3
DB_NAME=db.sqlite3
```

Để đưa website lên Internet, xem [hướng dẫn deploy](docs/deploy.md).

Không đưa `.env`, database thật hoặc `.venv` lên Git. Không dùng DEBUG, tài khoản demo hay runserver cho production. Tham khảo [tài liệu Django 5.2](https://docs.djangoproject.com/en/5.2/topics/install/).
