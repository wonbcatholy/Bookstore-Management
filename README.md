# Bookstore Management System – Django Starter

Project Django dùng chung cho nhóm. Frontend được render bằng Django Templates và backend xử lý trong cùng một Django project; **không tách thành hai project FE/BE**.

## 1. Công nghệ

- Python 3.10 trở lên
- Django 5.2.x (dải phiên bản trong `requirements.txt`)
- SQLite cho môi trường phát triển ban đầu
- Django Templates, CSS
- Git

## 2. Cấu trúc thư mục

```text
bookstore_django_starter/
├── apps/
│   └── common/          # App dùng chung: trang chủ, health check
├── config/              # Cấu hình project Django
│   ├── settings.py
│   ├── urls.py
│   ├── asgi.py
│   └── wsgi.py
├── static/
│   └── css/style.css    # CSS, ảnh, JavaScript tĩnh
├── templates/           # HTML templates dùng chung
├── .env.example         # Mẫu biến môi trường, không chứa secret thật
├── .gitignore
├── manage.py
├── requirements.txt
└── README.md
```

## 3. Cài đặt lần đầu trên máy Windows

Mở Terminal/PowerShell tại thư mục project.

### Bước 1 – Kiểm tra Python và Git

```powershell
python --version
git --version
```

Khuyến nghị Python 3.10 trở lên. Nếu lệnh `python` không hoạt động, cài Python và bật tùy chọn Add Python to PATH.

### Bước 2 – Tạo môi trường ảo

```powershell
python -m venv .venv
```

Kích hoạt:

```powershell
.\.venv\Scripts\Activate.ps1
```

Nếu PowerShell chặn script, có thể dùng Command Prompt:

```cmd
.venv\Scripts\activate.bat
```

Khi thành công, đầu dòng terminal thường có tiền tố `(.venv)`.

### Bước 3 – Cài thư viện

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Bước 4 – Tạo file môi trường `.env`

PowerShell:

```powershell
Copy-Item .env.example .env
```

Command Prompt:

```cmd
copy .env.example .env
```

`.env` chứa cấu hình riêng của máy và secret; không commit file này lên Git.

### Bước 5 – Tạo bảng dữ liệu ban đầu

```powershell
python manage.py migrate
```

Lệnh này tạo các bảng mặc định mà Django cần (người dùng, phiên đăng nhập, quyền, admin...).

### Bước 6 – Chạy server

```powershell
python manage.py runserver
```

Mở trình duyệt tại:

- Trang chủ: http://127.0.0.1:8000/
- Kiểm tra server: http://127.0.0.1:8000/health/
- Trang quản trị: http://127.0.0.1:8000/admin/

Dừng server bằng `Ctrl + C`.

### Bước 7 – (Tùy chọn) Tạo tài khoản quản trị

```powershell
python manage.py createsuperuser
```

Làm theo hướng dẫn trong terminal để tạo username, email và password.

## 4. Cài đặt trên macOS / Linux

Tại thư mục project:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

Mở http://127.0.0.1:8000/.

## 5. Quy trình khi thành viên mới nhận project từ Git

Thành viên chỉ cần làm các bước sau, không cần tạo project Django mới:

```bash
git clone <URL_REPOSITORY>
cd <TEN_THU_MUC_REPOSITORY>
python -m venv .venv
```

Kích hoạt venv theo hệ điều hành, sau đó:

```bash
pip install -r requirements.txt
```

Tạo `.env` từ `.env.example` (Windows dùng `Copy-Item .env.example .env`; macOS/Linux dùng `cp .env.example .env`), rồi chạy:

```bash
python manage.py migrate
python manage.py seed_data        # dữ liệu mẫu: 202 sách, tác giả, thể loại, NXB
python manage.py seed_demo_users  # tài khoản demo (admin_demo, sales_demo, inventory_demo), xem mục 12
python manage.py seed_staff       # dữ liệu mẫu: 6 nhân viên và chấm công 14 ngày gần nhất (yêu cầu seed_demo_users)
python manage.py seed_suppliers   # dữ liệu mẫu: 5 nhà cung cấp
python manage.py seed_imports     # dữ liệu mẫu: 20 phiếu nhập (cộng tồn kho cho các phiếu đã xác nhận; yêu cầu seed_data, seed_demo_users, seed_suppliers)
python manage.py seed_customers   # dữ liệu mẫu: 5 khách hàng
python manage.py seed_invoices    # dữ liệu mẫu: 5 hóa đơn của sales_demo (3 đã thanh toán)
python manage.py runserver
```

**Lưu ý:** `venv` và `.env` không được đẩy lên Git. Mỗi thành viên tự tạo chúng trên máy của mình. `requirements.txt` là danh sách thư viện để mọi người cài cùng bộ dependency.

### Sau mỗi lần pull code mới

```bash
python manage.py migrate          # nếu có migration mới
python manage.py seed_data        # bổ sung dữ liệu sách và danh mục mẫu mới
python manage.py seed_demo_users  # đảm bảo tài khoản demo đã tồn tại
python manage.py seed_staff       # bổ sung nhân viên và chấm công mẫu còn thiếu (yêu cầu seed_demo_users)
python manage.py seed_suppliers   # bổ sung nhà cung cấp mẫu còn thiếu
python manage.py seed_imports     # tạo 20 phiếu nhập mẫu nếu chưa có (yêu cầu seed_data, seed_demo_users, seed_suppliers)
python manage.py seed_customers   # bổ sung khách hàng mẫu còn thiếu
python manage.py seed_invoices    # tạo hóa đơn mẫu nếu chưa có (yêu cầu các lệnh seed trên)
```

`db.sqlite3` không được commit nên dữ liệu không tự đồng bộ qua Git. Các lệnh seed đều chạy lại nhiều lần an toàn: `seed_data` chỉ thêm bản ghi còn thiếu và không sửa/xóa dữ liệu đã nhập; `seed_staff` yêu cầu đã chạy `seed_demo_users` trước để liên kết tài khoản demo và tạo dữ liệu nhân sự/chấm công mẫu một lần; `seed_imports` yêu cầu đã có sách, tài khoản demo và nhà cung cấp đang hợp tác, cộng tồn kho đúng một lần cho các phiếu đã xác nhận, và sẽ bỏ qua nếu dữ liệu phiếu nhập mẫu đã tồn tại.

### Cấu hình cửa hàng (CN-19) và Bán hàng tại quầy (CN-15 → CN-14 → CN-16)

1. **Thiết lập cấu hình cửa hàng lần đầu (bắt buộc trước khi bán hàng):**
   - Đăng nhập bằng tài khoản có vai trò `Admin` (ví dụ `admin_demo` hoặc superuser).
   - Truy cập mục **Cấu hình cửa hàng** (`/modules/store-settings/`), nhập tên cửa hàng, số điện thoại, địa chỉ, số tiền để tích 1 điểm, giờ bắt đầu/kết thúc chấm công và nội dung bổ sung trên mẫu in hóa đơn (tùy chọn), sau đó bấm **Lưu thay đổi**.
   - Nếu cửa hàng chưa được lưu cấu hình lần đầu (`revision == 0`), màn hình bán hàng tại quầy sẽ hiển thị cảnh báo và từ chối tạo giỏ hàng mới. Mỗi thay đổi cấu hình đều được ghi vào lịch sử; các giỏ hàng đã tạo trước đó vẫn giữ nguyên bản chụp cấu hình tại thời điểm khởi tạo.
2. **Bán hàng tại quầy (nhân viên bán hàng):**
   - Đăng nhập bằng tài khoản có vai trò `Sales Staff` (ví dụ `sales_demo`) và mở mục **Bán hàng tại quầy** (`/sales/pos/`).
   - Tìm sách (hỗ trợ không dấu tiếng Việt theo tên sách, ISBN hoặc mã sách), thêm vào giỏ, điều chỉnh số lượng, xóa dòng hoặc làm rỗng giỏ (có bước xác nhận).
   - Giữ **Khách lẻ**, tìm và chọn khách hàng đang hoạt động (hỗ trợ không dấu), hoặc tạo nhanh hồ sơ khách hàng mới ngay tại quầy.
   - Bấm **Chuyển lập hóa đơn** để mở màn hình **Xem trước hóa đơn** (`/sales/pos/<id>/invoice-preview/`). Nếu giá sách đã thay đổi từ lúc thêm vào giỏ, chọn giữ giá cũ hoặc dùng giá mới cho từng dòng.
   - Bấm **Lập hóa đơn** để chốt hóa đơn qua `lap_hoa_don` và chuyển thẳng sang màn hình **Ghi nhận thanh toán** (`/sales/invoices/<mã>/payment/`). Tồn kho và điểm tích lũy chỉ cập nhật khi hoàn tất thanh toán.
3. **Hỗ trợ giỏ hàng đang mở (Admin):**
   - Tài khoản chỉ có vai trò `Admin` (không có `Sales Staff`) khi vào `/sales/pos/` sẽ được chuyển tới danh sách **Giỏ hàng đang mở** (`/sales/pos/manage/`) và chỉ được hỗ trợ điều chỉnh số lượng, xóa dòng hoặc làm rỗng giỏ (không lập hóa đơn thay thu ngân). Giỏ đã lập hóa đơn không thể chỉnh sửa nữa.

## 6. Quy tắc Git đề xuất cho nhóm

### Nhánh

- `main`: phiên bản ổn định, đủ điều kiện demo/nộp.
- `develop`: nhánh tích hợp công việc đang phát triển.
- `feature/<ten-chuc-nang>`: phát triển chức năng, ví dụ `feature/book-management`.
- `fix/<ten-loi>`: sửa lỗi, ví dụ `fix/login-validation`.
- `docs/<noi-dung>`: cập nhật tài liệu, ví dụ `docs/update-readme`.

Không commit trực tiếp lên `main`. Thành viên tạo nhánh từ `develop`, làm việc và push lên remote, sau đó tạo Pull Request/Merge Request vào `develop`. Chỉ merge `develop` vào `main` khi nhóm kiểm tra và thống nhất.

### Lệnh Git khởi tạo (người quản lý repository thực hiện)

```bash
git init
git add .
git commit -m "chore: initialize Django project structure"
git branch -M main
git switch -c develop
```

Tạo repository trống trên GitHub, sau đó liên kết và push:

```bash
git remote add origin <URL_REPOSITORY>
git push -u origin main
git push -u origin develop
```

### Quy trình làm một chức năng

```bash
git switch develop
git pull origin develop
git switch -c feature/book-management

# chỉnh sửa code
git status
git add .
git commit -m "feat: add book management scaffold"
git push -u origin feature/book-management
```

Sau đó mở Pull Request từ `feature/book-management` vào `develop`.

### Quy tắc đặt commit

Dùng dạng:

```text
<type>: <mô tả ngắn bằng tiếng Anh>
```

Các type nên dùng:

- `feat`: thêm chức năng
- `fix`: sửa lỗi
- `docs`: tài liệu
- `style`: định dạng code, không đổi logic
- `refactor`: tái cấu trúc code
- `test`: thêm/sửa kiểm thử
- `chore`: công việc cấu hình, công cụ, dependency

Ví dụ:

```text
feat: add book search page
fix: prevent negative stock quantity
docs: update installation guide
chore: add Django environment configuration
```

Một commit nên tập trung vào một mục đích nhỏ, dễ đọc và dễ xem lại.

## 7. Quy ước phát triển Django trong nhóm

- Tất cả thành viên làm trên **một repository và một Django project**.
- Mỗi phân hệ nghiệp vụ được tạo thành một Django app riêng bên trong `apps/`, ví dụ `apps/accounts`, `apps/books`, `apps/inventory`, `apps/sales`.
- Tạo app bằng lệnh từ thư mục gốc, ví dụ:

```bash
python manage.py startapp books apps/books
```

Sau đó chỉnh `apps/books/apps.py` để `name = "apps.books"` và thêm `"apps.books.apps.BooksConfig"` vào `INSTALLED_APPS` trong `config/settings.py`.

- URL từng app có thể được khai báo trong `apps/<app_name>/urls.py`, sau đó include từ `config/urls.py`.
- Khi thay đổi model: chạy `python manage.py makemigrations`, xem lại migration, commit migration cùng code; thành viên khác chạy `python manage.py migrate`.
- Không commit `.env`, `.venv/`, `db.sqlite3`, mật khẩu hoặc secret.
- Trước khi tạo Pull Request: chạy `python manage.py check` và `python manage.py test`.

## 8. Các lệnh kiểm tra quan trọng

```bash
python manage.py check
python manage.py test
python manage.py showmigrations
python manage.py makemigrations
python manage.py migrate
```

## 9. Sự cố thường gặp

- `No module named django`: chưa kích hoạt `.venv` hoặc chưa chạy `pip install -r requirements.txt`.
- `python is not recognized`: Python chưa được cài hoặc chưa thêm vào PATH.
- `TemplateDoesNotExist`: kiểm tra tên file trong `templates/` và `DIRS` trong `config/settings.py`.
- `Port is already in use`: chạy `python manage.py runserver 8001`.
- Máy mới không có dữ liệu SQLite cũ: đây là bình thường vì database local không được commit; chạy `migrate` để tạo database mới, rồi chạy `python manage.py seed_data` để có dữ liệu mẫu chung.

## 10. Phạm vi của bộ khung này

Bộ khung cung cấp project Django chạy được, cấu hình cơ bản, trang chủ mẫu, health-check, static CSS, SQLite và quy trình làm việc nhóm. Nó **chưa triển khai** các nghiệp vụ quản lý tài khoản, sách, kho, khách hàng, bán hàng, hóa đơn hoặc phân quyền theo yêu cầu nghiệp vụ. Những phần đó sẽ được phát triển trong các Django app tiếp theo.

## 11. Backend and Database Initialization (S5-T05)

### Django Apps

| App          | Responsibility                                         |
| ------------ | ------------------------------------------------------ |
| common       | Shared functionality, layout, navigation, audit log    |
| accounts     | Account and role/permission management (CN01–CN03)     |
| staff        | Employee and attendance management (CN04–CN05)         |
| books        | Book and catalog management (CN06–CN08)                |
| inventory    | Suppliers, import receipts, and stock (CN09–CN11)      |
| customers    | Customer and loyalty point management (CN12–CN13)      |
| sales        | Invoices, POS cart, and payment (CN14–CN16)            |
| store_config | Store configuration and change history (CN19)          |
| reports      | Reports (planned, CN18)                                |

### Database Configuration

The project uses SQLite for local development.

Database settings are configured through environment variables in `.env`:

```env
DB_ENGINE=django.db.backends.sqlite3
DB_NAME=db.sqlite3
```

### Database Models

The books application contains six database tables:

- `sach`
- `tac_gia`
- `the_loai`
- `nha_xuat_ban`
- `sach_tac_gia`
- `sach_the_loai`

### Initialize Database

```bash
python manage.py migrate
```

### Generate Sample Data

```bash
python manage.py seed_data
```

Creates the 2 original sample books (`S01`, `S02`) plus 200 realistic books (`S000001`–`S000200`) with authors, categories, and publishers, including 20 discontinued books and a few inactive catalog items (2 authors, 1 category, 1 publisher) for AF-04 demos. Re-running the command is safe: it only adds missing records, does not modify existing entries, and skips books whose code or ISBN already exists.

### Create Administrator

```bash
python manage.py createsuperuser
```

### Run Development Server

```bash
python manage.py runserver
```

Django Admin: http://127.0.0.1:8000/admin/

### Run Automated Tests

```bash
python manage.py test apps.books
```

Run all project tests:

```bash
python manage.py test
```

### Verify Database Migrations

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py showmigrations
```

### Current Scope

- Django application initialization.
- Environment-based SQLite configuration.
- Book and catalog database models.
- Database migrations.
- Django Admin registration.
- Sample data initialization.
- Automated database and ORM tests.

Other

## 12. Giao diện nền tảng (Frontend)

Giao diện nền tảng được xây dựng bằng **Django Templates** kết hợp **HTML/CSS/JS thuần** (không dùng framework hay CDN bên ngoài). Toàn bộ văn bản hiển thị cho người dùng bằng tiếng Việt có dấu.

### Bố cục và các block của `templates/base.html`

`templates/base.html` cung cấp khung giao diện chung gồm:

- **Header** (`templates/partials/header.html`): tên ứng dụng, tên người dùng, nhãn vai trò, nút **Đăng xuất** (POST form có CSRF) và nút hamburger bật/tắt sidebar trên màn hình nhỏ (`< 992px`).
- **Sidebar** (`templates/partials/sidebar.html`): menu điều hướng phân nhóm theo vai trò (Django Groups), tự động ẩn nhóm không có mục khả dụng và đánh dấu mục đang mở (`aria-current="page"`).
- **Vùng nội dung chính (`<main>`)**: tiêu đề trang, vùng hiển thị Django `messages` (`components/messages.html`) và nội dung trang.
- **Footer**: thông tin chân trang.
- **Tài nguyên tĩnh**: `static/css/style.css` (dùng CSS custom properties tại `:root`) và `static/js/app.js` (`defer`, điều khiển sidebar off-canvas và nút đóng thông báo; trang vẫn hoạt động bình thường trên desktop khi tắt JS).

Các block có sẵn trong `base.html`:

| Block | Mục đích |
| --- | --- |
| `title` | Tiêu đề thẻ `<title>` của trình duyệt |
| `page_title` | Tiêu đề chính (`<h1>`) của trang |
| `page_subtitle` | Mô tả ngắn ngay dưới tiêu đề chính (tùy chọn) |
| `page_actions` | Khu vực nút thao tác bên phải tiêu đề trang (tùy chọn) |
| `content` | Nội dung chính của trang |
| `extra_css` | CSS bổ sung đặt trong `<head>` |
| `extra_js` | JavaScript bổ sung đặt cuối `<body>` |

### Tạo trang mới kế thừa `base.html`

```django
{% extends "base.html" %}

{% block title %}Quản lý sách | Quản lý Nhà sách{% endblock %}
{% block page_title %}Quản lý sách{% endblock %}

{% block page_actions %}
    {% include "components/button.html" with label="Thêm sách" href="/books/new/" variant="primary" only %}
{% endblock %}

{% block content %}
    <section class="card">
        <p>Nội dung trang quản lý sách.</p>
    </section>
{% endblock %}
```

### Sử dụng các component dùng chung (`templates/components/`)

Mỗi file component có phần `{% comment %}` ở đầu mô tả đầy đủ tham số.

- **Nút bấm (`button.html`)** — biến thể `primary`, `secondary`, `danger-outline` (viền đỏ cho nút mở bước xóa), `danger` (nền đỏ chỉ dùng ở bước xác nhận cuối của thao tác không hoàn tác), `link`; kích thước `sm`, `md`, `lg`; truyền `href` để render thẻ `<a>`:

```django
{% include "components/button.html" with label="Lưu" type="submit" variant="primary" size="md" only %}
```

- **Biểu mẫu đầy đủ (`form.html`)** — tự động render CSRF token (với `POST`), khung tóm tắt lỗi đầu biểu mẫu (`components/error_summary.html`, tự chuyển focus khi tải lại sau lỗi và liên kết tới từng trường cần sửa; bỏ qua trên form `GET` và form có `show_error_summary = False` như đăng nhập), lỗi chung (`non_field_errors`), từng trường qua `form_field.html` và nút gửi/hủy qua `button.html` (*không thêm `only` với form `POST` để giữ `csrf_token`*):

```django
{% include "components/form.html" with form=form submit_label="Lưu thay đổi" cancel_href="/dashboard/" %}
```

- **Tóm tắt lỗi độc lập (`error_summary.html`)** — dùng cho các biểu mẫu tùy chỉnh có formset (ví dụ phiếu nhập sách):

```django
{% include "components/error_summary.html" with form=form formset=line_formset extra_errors=lines_error_messages only %}
```

- **Một trường biểu mẫu (`form_field.html`)** — dùng khi cần tự bố trí layout form:

```django
{% include "components/form_field.html" with field=form.title only %}
```

- **Bảng dữ liệu (`table.html`)** — hỗ trợ cuộn ngang trên màn hình nhỏ và trạng thái rỗng (`empty_text`):

```django
{% include "components/table.html" with headers=headers rows=rows empty_text="Chưa có dữ liệu." striped=True only %}
```

- **Phân trang (`pagination.html`)** — dùng chung cho mọi màn hình danh sách; hiển thị `Trước` / đánh số trang kèm dấu `…` / `Sau`, đánh dấu trang hiện tại bằng `aria-current="page"` (không dùng `<button>`), tự động ẩn khi chỉ có một trang và giữ nguyên bộ lọc:

```django
{% include "components/pagination.html" with page_obj=page_obj query_string=query_string label="Phân trang danh sách" only %}
```

- **Thông báo (`messages.html`)** — hỗ trợ 4 mức `success`, `info`, `warning`, `error`, có nút đóng (truyền `dismissible=False` để ẩn nút đóng):

```django
{% include "components/messages.html" with messages=messages only %}
```

- **Nhãn trạng thái (`status_badge.html`)** — luôn hiển thị chấm đầu dòng (`.badge--dot`) với 4 biến thể ngữ nghĩa:
  - `success` (xanh lá): đang hoạt động / đang hợp tác / đang sử dụng / đang kinh doanh / đang làm việc / đã xác nhận / đã thanh toán / đủ ca / đang trong ca / đã hoàn thành ca.
  - `warning` (vàng, tương phản >= 4,5:1): `Nháp`, `Chưa thanh toán`, `Chưa ra ca`, `Chưa đủ dữ liệu`.
  - `neutral` (xám trung tính): ngừng hoạt động / ngừng hợp tác / ngừng sử dụng / ngừng kinh doanh / đã hủy / đã khóa / chưa vào ca.
  - `danger` (đỏ): chỉ dùng cho `Hết hàng` (tồn bằng 0 hoặc chưa có bản ghi tồn kho).
  - Các nhãn không phải trạng thái (`Chỉ xem`, tên vai trò, `n dòng`, mã SRS) dùng `.badge--muted` / `.badge--role` / `.badge--srs` không có chấm.

```django
{% include "components/status_badge.html" with label="Đang hợp tác" variant="success" only %}
{% include "components/status_badge.html" with label="Nháp" variant="warning" only %}
{% include "components/status_badge.html" with label=row.status_label is_inactive=row.is_discontinued only %}
```

### Mẫu trang danh sách mới (bộ lọc + bảng thẻ di động)

Một trang danh sách mới sử dụng cùng bộ lớp CSS dùng chung trong `static/css/style.css` (không sao chép CSS thẻ cho từng màn hình):

1. **Thanh bộ lọc (`.card.list-filter-card` + `.list-filter-bar`)**: các ô nhập và nút bấm thẳng hàng trên một dòng ở 1366px (dùng `align-items: flex-start` để ô lỗi không đẩy lệch các ô khác) và giãn đủ chiều rộng trên điện thoại (`<= 639.98px`). Nút **Xóa bộ lọc** chỉ hiển thị khi có bộ lọc đang áp dụng hoặc bộ lọc gửi lên bị lỗi.
2. **Thẻ kết quả (`.card.list-results-card`)**: dòng tóm tắt `.list-results-card__summary` theo mẫu `"Hiển thị a–b trong tổng số n ..."` (mặc định) hoặc `"Tìm thấy n ... phù hợp (hiển thị a–b)."` (khi đang lọc), bảng đặt trong `.table-responsive.list-table-wrap` và phân trang qua `components/pagination.html`.
3. **Bảng chuyển thẻ trên điện thoại (`.list-table.list-table--cards`)**:
   - Giữ thuộc tính ARIA (`role="table"`, `role="rowgroup"`, `role="row"`, `role="columnheader"`, `role="cell"`) để trình đọc màn hình đọc đúng cấu trúc bảng khi chuyển sang thẻ ở `<= 639.98px`.
   - Gộp tên và mã vào ô chính `.list-table__primary` (`.list-table__title` ở trên, `.list-table__meta` + `.list-table__code` màu chữ phụ bên dưới).
   - Giữ số điện thoại, ngày, mã, tiền không xuống dòng bằng `.list-table__nowrap` / `.list-table__num`; cho phép tên dài, email, địa chỉ, lý do xuống dòng bằng `.list-table__wrap`. Trên điện thoại, mọi ô có `data-label` hiển thị nhãn sát lề trái và giá trị ngắn sát lề phải trên cùng một dòng (gói giá trị nhiều phần tử trong `.list-table__value`), chỉ văn bản dài (địa chỉ, email, mô tả, lý do, sách khớp) dùng thêm `.list-table__stack` để xuống dưới nhãn căn trái; nhãn trạng thái không có `data-label` nằm sát lề trái.
   - Với ô chứa mô tả kèm mã giao dịch nguồn (như `HD-2026-000123`), dùng `.list-table__source` trên `<td>` và `.list-table__code.list-table__code--source` quanh mã để chỉ phần mô tả xuống dòng mà mã dài không làm tràn ngang ở `375px`.
   - Gắn `data-label="..."` cho các ô có giá trị cần nhãn giải thích trên điện thoại (ngày, giờ, SĐT, điểm, tổng tiền, tồn kho...).
   - Trong bảng và trang chi tiết, nút mở thao tác xóa/hủy/khóa dùng `variant="danger-outline"` hoặc `secondary`; chỉ dùng `variant="danger"` (nền đỏ đặc) ở bước xác nhận cuối.

```django
<section class="card list-filter-card" aria-label="Bộ lọc mẫu">
    <form method="get" class="ui-form" role="search" novalidate>
        <div class="list-filter-bar">
            {% include "components/form_field.html" with field=form.q extra_class="list-filter-bar__keyword" only %}
            {% include "components/form_field.html" with field=form.trang_thai extra_class="list-filter-bar__status" only %}
            <div class="list-filter-bar__actions">
                {% include "components/button.html" with label="Tìm kiếm" type="submit" variant="primary" only %}
                {% if has_active_filters %}
                    {% include "components/button.html" with label="Xóa bộ lọc" href=base_list_url variant="secondary" only %}
                {% endif %}
            </div>
        </div>
    </form>
</section>

<section class="card list-results-card" aria-label="Danh sách mẫu">
    <p class="list-results-card__summary">
        Hiển thị <strong>{{ page_obj.start_index }}–{{ page_obj.end_index }}</strong> trong tổng số <strong>{{ result_count }}</strong> bản ghi.
    </p>
    <div class="table-responsive list-table-wrap" tabindex="0">
        <table class="data-table data-table--striped list-table list-table--cards" role="table">
            <thead role="rowgroup">
                <tr role="row">
                    <th scope="col" role="columnheader">Tên</th>
                    <th scope="col" role="columnheader" class="list-table__num">Tổng tiền</th>
                    <th scope="col" role="columnheader">Trạng thái</th>
                </tr>
            </thead>
            <tbody role="rowgroup">
                <tr role="row">
                    <td role="cell" class="list-table__primary">
                        <a href="{{ row.detail_url }}" class="list-table__link list-table__title">{{ row.name }}</a>
                        <span class="list-table__meta"><span class="list-table__code">{{ row.code }}</span></span>
                    </td>
                    <td role="cell" class="list-table__num" data-label="Tổng tiền">{{ row.total_display }}</td>
                    <td role="cell" class="list-table__status">
                        {% include "components/status_badge.html" with label=row.status_label variant=row.status_variant only %}
                    </td>
                </tr>
            </tbody>
        </table>
    </div>
    {% include "components/pagination.html" with page_obj=page_obj query_string=query_string label="Phân trang danh sách" only %}
</section>
```

### Thêm/sửa mục menu và phân quyền vai trò

- Hằng số vai trò (tên Django Group) được khai báo tại `apps/accounts/roles.py`: `ADMIN` (`"Admin"` – Quản trị viên), `SALES` (`"Sales Staff"` – Nhân viên bán hàng), `INVENTORY` (`"Inventory Staff"` – Nhân viên kho).
- Cấu hình menu duy nhất nằm tại `MENU_SECTIONS` trong `apps/common/navigation.py` (được cung cấp cho template qua context processor `apps.common.context_processors.navigation`).
- Để thay một mục giữ chỗ (`/modules/<slug>/`) bằng màn hình thật, chỉ cần gán thuộc tính `url_name` trên `MenuItem` tương ứng (ví dụ `url_name="books:list"`).
- Để thêm/sửa quyền hiển thị, chỉnh tập `roles=frozenset({...})` trên `MenuItem` (`roles=None` cho phép mọi người dùng đã đăng nhập). Người dùng thuộc nhiều group sẽ thấy **hợp (union)** các mục của những vai trò đó.

### Trang xem mẫu UI Kit

Sau khi đăng nhập, truy cập **`/ui-kit/`** để xem trực quan tất cả biến thể nút bấm, 4 mức thông báo, biểu mẫu có lỗi / hợp lệ, bảng dữ liệu, 4 biến thể nhãn trạng thái (bao gồm nhãn cảnh báo màu vàng) và mẫu trang danh sách kèm thẻ di động.

### Tài khoản demo (chỉ dùng cho môi trường dev)

Chạy migration (tự động tạo 3 Django Group) rồi chạy lệnh `seed_demo_users`:

```bash
python manage.py migrate
python manage.py seed_demo_users
```

Danh sách tài khoản được tạo (đều **không phải** `staff` hay `superuser`):

| Username | Vai trò (Group) | Nhãn tiếng Việt | Mật khẩu mặc định |
| --- | --- | --- | --- |
| `admin_demo` | `Admin` | Quản trị viên | `Demo@12345` |
| `sales_demo` | `Sales Staff` | Nhân viên bán hàng | `Demo@12345` |
| `inventory_demo` | `Inventory Staff` | Nhân viên kho | `Demo@12345` |

- Tùy chọn: `--password <mat-khau>` để đặt mật khẩu khác; `--reset-password` để đặt lại mật khẩu cho các tài khoản demo đã tồn tại (mặc định lệnh chạy idempotent và **không** đổi mật khẩu user đã có, cũng **không** đụng tới tài khoản `admin` hay user khác).
- Lệnh **từ chối chạy khi `DEBUG=False`** (chỉ dành cho phát triển cục bộ).
- Các tài khoản **superuser có sẵn** (ví dụ tạo qua `createsuperuser`) **tự động có menu của vai trò `Admin`** mà không cần gán vào group `Admin`.

