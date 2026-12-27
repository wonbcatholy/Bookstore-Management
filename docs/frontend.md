# Hướng dẫn giao diện nền tảng (Frontend)

Giao diện nền tảng được xây dựng bằng **Django Templates** kết hợp **HTML/CSS/JS thuần** (không dùng framework hay CDN bên ngoài). Toàn bộ văn bản hiển thị cho người dùng bằng tiếng Việt có dấu.

## Bố cục và các block của `templates/base.html`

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

## Tạo trang mới kế thừa `base.html`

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

## Sử dụng các component dùng chung (`templates/components/`)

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

## Mẫu trang danh sách mới (bộ lọc + bảng thẻ di động)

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

## Thêm/sửa mục menu và phân quyền vai trò

- Hằng số vai trò (tên Django Group) được khai báo tại `apps/accounts/roles.py`: `ADMIN` (`"Admin"` – Quản trị viên), `SALES` (`"Sales Staff"` – Nhân viên bán hàng), `INVENTORY` (`"Inventory Staff"` – Nhân viên kho).
- Cấu hình menu duy nhất nằm tại `MENU_SECTIONS` trong `apps/common/navigation.py` (được cung cấp cho template qua context processor `apps.common.context_processors.navigation`).
- Để thay một mục giữ chỗ (`/modules/<slug>/`) bằng màn hình thật, chỉ cần gán thuộc tính `url_name` trên `MenuItem` tương ứng (ví dụ `url_name="books:list"`).
- Để thêm/sửa quyền hiển thị, chỉnh tập `roles=frozenset({...})` trên `MenuItem` (`roles=None` cho phép mọi người dùng đã đăng nhập). Người dùng thuộc nhiều group sẽ thấy **hợp (union)** các mục của những vai trò đó.

## Trang xem mẫu UI Kit

Sau khi đăng nhập, truy cập **`/ui-kit/`** để xem trực quan tất cả biến thể nút bấm, 4 mức thông báo, biểu mẫu có lỗi / hợp lệ, bảng dữ liệu, 4 biến thể nhãn trạng thái (bao gồm nhãn cảnh báo màu vàng) và mẫu trang danh sách kèm thẻ di động.
