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
python manage.py seed_suppliers   # dữ liệu mẫu: 5 nhà cung cấp
python manage.py seed_imports     # dữ liệu mẫu: 20 phiếu nhập (cộng tồn kho cho các phiếu đã xác nhận)
python manage.py seed_customers   # dữ liệu mẫu: 5 khách hàng
python manage.py runserver
```

**Lưu ý:** `venv` và `.env` không được đẩy lên Git. Mỗi thành viên tự tạo chúng trên máy của mình. `requirements.txt` là danh sách thư viện để mọi người cài cùng bộ dependency.

### Sau mỗi lần pull code mới

```bash
python manage.py migrate          # nếu có migration mới
python manage.py seed_data        # bổ sung dữ liệu sách và danh mục mẫu mới
python manage.py seed_demo_users  # đảm bảo tài khoản demo đã tồn tại
python manage.py seed_suppliers   # bổ sung nhà cung cấp mẫu còn thiếu
python manage.py seed_imports     # tạo 20 phiếu nhập mẫu nếu chưa có (yêu cầu 3 lệnh seed trên)
python manage.py seed_customers   # bổ sung khách hàng mẫu còn thiếu
```

`db.sqlite3` không được commit nên dữ liệu không tự đồng bộ qua Git. Các lệnh seed đều chạy lại nhiều lần an toàn: `seed_data` chỉ thêm bản ghi còn thiếu và không sửa/xóa dữ liệu đã nhập; `seed_imports` yêu cầu đã có sách, tài khoản demo và nhà cung cấp đang hợp tác, cộng tồn kho đúng một lần cho các phiếu đã xác nhận, và sẽ bỏ qua nếu dữ liệu phiếu nhập mẫu đã tồn tại.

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

| App       | Responsibility                              |
| --------- | ------------------------------------------- |
| common    | Shared functionality                        |
| accounts  | Account, employee and permission management |
| books     | Book and catalog management                 |
| inventory | Inventory and import management             |
| customers | Customer and loyalty management             |
| sales     | Sales and return management                 |
| reports   | Reports and system configuration            |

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

### Thêm/sửa mục menu và phân quyền vai trò

- Hằng số vai trò (tên Django Group) được khai báo tại `apps/accounts/roles.py`: `ADMIN` (`"Admin"` – Quản trị viên), `SALES` (`"Sales Staff"` – Nhân viên bán hàng), `INVENTORY` (`"Inventory Staff"` – Nhân viên kho).
- Cấu hình menu duy nhất nằm tại `MENU_SECTIONS` trong `apps/common/navigation.py` (được cung cấp cho template qua context processor `apps.common.context_processors.navigation`).
- Để thay một mục giữ chỗ (`/modules/<slug>/`) bằng màn hình thật, chỉ cần gán thuộc tính `url_name` trên `MenuItem` tương ứng (ví dụ `url_name="books:list"`).
- Để thêm/sửa quyền hiển thị, chỉnh tập `roles=frozenset({...})` trên `MenuItem` (`roles=None` cho phép mọi người dùng đã đăng nhập). Người dùng thuộc nhiều group sẽ thấy **hợp (union)** các mục của những vai trò đó.

### Trang xem mẫu UI Kit

Sau khi đăng nhập, truy cập **`/ui-kit/`** để xem trực quan tất cả biến thể nút bấm, 4 mức thông báo, biểu mẫu có lỗi / hợp lệ, bảng có dữ liệu và bảng trống.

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

