# S6-T02 – Báo cáo đối chiếu mô hình cơ sở dữ liệu

| Thông tin | Giá trị |
| --- | --- |
| Task | S6-T02 – Hoàn thiện mô hình cơ sở dữ liệu (Sprint 6, 27/11–03/12/2026) |
| Người thực hiện | Lê Anh Xuân |
| Nhánh | `feature/customers` (tạo từ `origin/dev` @ `e75d498`) |
| Tài liệu đối chiếu | ERD v0.2 (`BOOKSTORE-DB-01`, 26/11/2026), Class Diagram v1.1, SRS `DTYC_QLNS[V2]` |
| Mã nguồn đối chiếu | `apps/*/models.py`, `apps/*/migrations/`, `config/settings.py` |
| Phạm vi đã chốt | Rà soát và ghi lại kết quả; chỉ bổ sung bảng `khach_hang` (phục vụ S6-T06). Không sửa model sách của thành viên khác. |

## 1. Tổng quan 31 bảng logic trong ERD

Ký hiệu trạng thái: **Có** – đã có model + migration; **Chưa** – chưa có trong code; **Django** – dự kiến ánh xạ vào cơ chế sẵn có của Django (ERD mục 3: “Các bảng xác thực, vai trò và phiên là biểu diễn logic; có thể ánh xạ vào Django auth/session”).

| # | Bảng | Phân hệ / CN | App Django | Trạng thái | Task dự kiến |
| --- | --- | --- | --- | --- | --- |
| 1 | `nhan_vien` | Người dùng & nhân sự (CN04) | `accounts` | Chưa | S7-T02 (Trung Hiếu) |
| 2 | `tai_khoan` | CN01–CN02 | `accounts` | Django (`auth_user`) | S6-T04 / S7-T01 (Trung Hiếu) |
| 3 | `vai_tro` | CN03 | `accounts` | Django (`auth_group`; 3 nhóm tạo ở `accounts/0001_create_role_groups`) | S7-T01 |
| 4 | `quyen` | CN03 | `accounts` | Django (`auth_permission`) | S7-T01 |
| 5 | `tai_khoan_vai_tro` | CN03 | `accounts` | Django (`auth_user_groups`) | S7-T01 |
| 6 | `vai_tro_quyen` | CN03 | `accounts` | Django (`auth_group_permissions`) | S7-T01 |
| 7 | `phien_dang_nhap` | CN01 | – | Django (`django_session`) | S6-T04 |
| 8 | `nhat_ky_thao_tac` | NFR-SEC-05 | `common` | Chưa | S8-T08 (Trung Hiếu) |
| 9 | `cham_cong` | CN05 | `accounts` | Chưa | S7-T02 |
| 10 | `lich_su_dieu_chinh_cham_cong` | CN05 | `accounts` | Chưa | S7-T02 |
| 11 | `nha_xuat_ban` | Sách (CN08) | `books` | Có | – |
| 12 | `tac_gia` | CN08 | `books` | Có | – |
| 13 | `the_loai` | CN08 | `books` | Có | – |
| 14 | `sach` | CN07 | `books` | Có (có sai lệch, xem mục 2) | S6-T05 / S7-T03 (Hoàng Phúc) |
| 15 | `sach_tac_gia` | CN07 | `books` | Có | – |
| 16 | `sach_the_loai` | CN07 | `books` | Có | – |
| 17 | `nha_cung_cap` | Nhập hàng (CN09) | `inventory` | Chưa | S7-T04 (Hoàng Phúc) |
| 18 | `phieu_nhap` | CN10 | `inventory` | Chưa | S7-T04 |
| 19 | `chi_tiet_phieu_nhap` | CN10 | `inventory` | Chưa | S7-T04 |
| 20 | `ton_kho` | CN11 | `inventory` | **Chưa** (ERD 5.1 xếp vào phạm vi backend ban đầu) | S7-T05 (Anh Xuân) |
| 21 | `khach_hang` | Khách hàng (CN12) | `customers` | **Có – bổ sung ở task này** | S6-T06 |
| 22 | `lich_su_diem` | CN13 | `customers` | Chưa | S7-T06 (Anh Xuân) |
| 23 | `gio_hang` | Bán hàng (CN15) | `sales` | Chưa | S7-T07 / S8-T01 (Kha Bùi) |
| 24 | `chi_tiet_gio_hang` | CN15 | `sales` | Chưa | S7-T07 / S8-T01 |
| 25 | `hoa_don` | CN14 | `sales` | Chưa | S8-T02 (Anh Xuân) |
| 26 | `chi_tiet_hoa_don` | CN14 | `sales` | Chưa | S8-T02 |
| 27 | `thanh_toan` | CN16 | `sales` | Chưa | S8-T03 (Kha Bùi) |
| 28 | `yeu_cau_huy_hoan_tra` | CN17 | `sales` | Chưa | S8-T05 (Kha Bùi) |
| 29 | `chi_tiet_hoan_tra` | CN17 | `sales` | Chưa | S8-T05 |
| 30 | `cau_hinh_cua_hang` | Cấu hình (CN19) | `common` hoặc app riêng | Chưa | S6-T07 / S7-T08 (Kha Bùi) |
| 31 | `lich_su_thay_doi_cau_hinh` | CN19 | như trên | Chưa | S6-T07 / S7-T08 |

**Tổng hợp:** 7/31 bảng đã có model (6 bảng sách + `khach_hang`); 6 bảng xác thực/phân quyền/phiên dự kiến dùng Django auth/session; 18 bảng còn lại thuộc các task S7–S8.

> **Cần nhóm chốt sớm (ERD mục 9):** dùng `auth.User` mặc định hay custom `AUTH_USER_MODEL`. Các bảng `hoa_don`, `phieu_nhap`, `lich_su_diem`… đều có FK tới `nhan_vien`/`tai_khoan`; nếu đổi `AUTH_USER_MODEL` sau khi đã có migration thì rất tốn công. Hiện code dùng `auth.User` mặc định.

## 2. Đối chiếu chi tiết phân hệ Sách (`apps/books`)

### 2.1 Đối chiếu từng cột

| Bảng.cột | ERD v0.2 | Code (`models.py` / `0001_initial.py`) | Kết quả |
| --- | --- | --- | --- |
| `nha_xuat_ban.ma_nha_xuat_ban` | varchar(64) PK | `CharField(64, primary_key)` | Khớp |
| `nha_xuat_ban.ten_nha_xuat_ban` | varchar(255) NOT NULL, UNIQUE tên chuẩn hóa | `CharField(255)` + `UniqueConstraint(Lower(Trim(...)))` | Khớp về thiết kế; **rủi ro SQLite** (mục 2.2-3) |
| `nha_xuat_ban.trang_thai_su_dung` | varchar(32) NOT NULL default `DANG_SU_DUNG` | `CharField(32, choices, default)` | Khớp |
| `nha_xuat_ban.mo_ta` | text NULL | `TextField(null, blank)` | Khớp |
| `tac_gia.*` | như trên, **cho phép trùng tên** | không có UNIQUE tên | Khớp |
| `the_loai.*` | như NXB, UNIQUE tên chuẩn hóa | `UniqueConstraint(Lower(Trim(...)))` | Khớp; rủi ro SQLite như NXB |
| `sach.ma_sach` | varchar(64) PK | `CharField(64, primary_key)` | Khớp |
| `sach.isbn` | varchar(13) NOT NULL UNIQUE, ISBN-10/13 hợp lệ | `CharField(13, unique)` | **Thiếu kiểm tra ISBN hợp lệ** |
| `sach.ten_sach` | varchar(255) NOT NULL | `CharField(255)` | Khớp |
| `sach.nam_xuat_ban` | integer NOT NULL, năm hợp lệ | `IntegerField()` | **Thiếu kiểm tra năm** |
| `sach.gia_ban_hien_hanh` | bigint NOT NULL, > 0 | `BigIntegerField(MinValueValidator(1))` + `CheckConstraint(gia>0)` | Khớp |
| `sach.trang_thai_kinh_doanh` | varchar(32) default `DANG_KINH_DOANH` | `CharField(32, choices, default)` | Khớp |
| `sach.mo_ta` | text NULL | `TextField(null, blank)` | Khớp |
| `sach.ma_nha_xuat_ban` | FK → nha_xuat_ban NOT NULL | `ForeignKey(PROTECT, db_column="ma_nha_xuat_ban")` | Khớp (PROTECT đúng quy ước giữ lịch sử) |
| `sach_tac_gia` | PK (ma_sach, ma_tac_gia) | `CompositePrimaryKey("sach_id","tac_gia_id")`, FK sach CASCADE, tac_gia PROTECT | Khớp |
| `sach_the_loai` | PK (ma_sach, ma_the_loai) | tương tự | Khớp |

### 2.2 Sai lệch và đề xuất (chuyển Hoàng Phúc – S6-T05 / S7-T03)

1. **ISBN chưa được kiểm tra hợp lệ.** SRS CN07 (ràng buộc dữ liệu): “chấp nhận ISBN-10 hoặc ISBN-13 hợp lệ về cấu trúc và chữ số kiểm tra”. Model chỉ giới hạn độ dài 13.
   *Đề xuất:* thêm validator ISBN-10/13 (tính chữ số kiểm tra) vào `Sach.isbn`, chuẩn hóa bỏ dấu `-`/khoảng trắng trước khi lưu.
2. **Năm xuất bản chưa có ràng buộc.** SRS: “số nguyên dương có tối đa 4 chữ số và không vượt quá năm hiện tại”.
   *Đề xuất:* `MinValueValidator(1)` + validator “≤ năm hiện tại” (không dùng CheckConstraint vì năm hiện tại thay đổi), có thể thêm `CheckConstraint(nam_xuat_ban__gt=0)`.
3. **UNIQUE tên chuẩn hóa không đúng với tiếng Việt trên SQLite.** Hàm `LOWER()` của SQLite chỉ đổi chữ ASCII; đã kiểm tra: `lower('NXB ĐÀ NẴNG')` → `'nxb ĐÀ nẴng'`. Vì vậy “NXB Đà Nẵng” và “NXB ĐÀ NẴNG” **không** bị chặn trùng như ERD yêu cầu (“không trùng tên sau trim và chuẩn hóa hoa/thường, phân biệt dấu”). Trên PostgreSQL thì `LOWER` xử lý đúng Unicode.
   *Đề xuất:* kiểm tra trùng ở tầng ứng dụng (`clean()`/form dùng `str.casefold()` của Python), hoặc thêm cột tên chuẩn hóa được ghi trong `save()` và đặt UNIQUE trên cột đó; giữ constraint hiện tại làm lớp bảo vệ thứ hai.
4. **“Ít nhất 1 tác giả và 1 thể loại” chưa có chỗ kiểm tra.** Ràng buộc liên bảng không đặt được bằng constraint; cần kiểm tra trong form/service khi thêm/sửa sách, trong `transaction.atomic`.
5. **Thiếu `ton_kho`.** ERD mục 5.1 (“Sách, danh mục và tồn kho: 7 bảng phục vụ demo”) và quy ước “mỗi sách có đúng một tồn kho, ban đầu 0; không âm; không cập nhật trực tiếp”. Chuyển sang **S7-T05 (Anh Xuân)**: tạo `TonKho` (PK = FK `ma_sach`, `so_luong_ton` ≥ 0), tạo tự động khi thêm sách.
6. **Ghi chú kỹ thuật – `CompositePrimaryKey` (Django 5.2):** khớp ERD nhưng Django Admin chưa hỗ trợ đầy đủ model có khóa chính kết hợp; không đăng ký trực tiếp 2 bảng phụ này vào admin, quản lý qua `Sach` (ManyToMany through). Nếu gặp hạn chế, phương án thay thế mà ERD cho phép: id kỹ thuật + `UniqueConstraint(ma_sach, ma_tac_gia)`.

## 3. Đối chiếu `khach_hang` (bổ sung trong S6-T06)

| Cột | ERD v0.2 (mục 7.4) | Code (`apps/customers/models.py`) | Ghi chú |
| --- | --- | --- | --- |
| `ma_khach_hang` | varchar(64) PK, mã do ứng dụng sinh | `CharField(64, primary_key, editable=False)`, sinh `KH0001`, `KH0002`… | Theo quy ước mục 3 ERD (mã String do ứng dụng sinh) |
| `ho_ten` | varchar(255) NOT NULL | `CharField(255)` | Form chuẩn hóa khoảng trắng |
| `so_dien_thoai` | varchar(11) NOT NULL UNIQUE | `CharField(11, unique)` + `RegexValidator ^0\d{9,10}$` | SRS CN12 BF-02/AF-04: định danh theo SĐT, trùng thì chặn lưu |
| `trang_thai` | varchar(32) NOT NULL, `DANG_HOAT_DONG`/`NGUNG_HOAT_DONG` | `CharField(32, choices, default=DANG_HOAT_DONG)` + `CheckConstraint` giá trị hợp lệ | SRS BF-02: mặc định Đang hoạt động |
| `diem_hien_tai` | integer NOT NULL default 0 | `PositiveIntegerField(default=0, editable=False)` + `CheckConstraint(≥0)` | Không có trong form; chỉ CN13 thay đổi |
| `email` | varchar(255) NULL | `EmailField(255, null, blank)` | |
| `ly_do_ngung_hoat_dong` | varchar(255) NULL | `CharField(255, null, blank)` | Dùng khi làm BF-05 (S7-T06) |

Không thêm cột nào ngoài ERD (đúng yêu cầu S5-T05/ERD mục 3: “Không tự thêm created_at/updated_at”).

**`lich_su_diem` (để S7-T06):** cần `UNIQUE(ma_khoa_chong_trung)` chống ghi điểm lặp; `diem_sau = diem_truoc + so_diem_thay_doi`; cập nhật `khach_hang.diem_hien_tai` và ghi lịch sử trong cùng `transaction.atomic` với `select_for_update()`. FK tới `hoa_don`/`yeu_cau_huy_hoan_tra` là NULL được, nên có thể tạo trước rồi bổ sung FK khi S8 tạo các bảng đó.

## 4. Kết luận và việc tồn đọng

- Migrations hiện tại (`accounts/0001`, `books/0001`, `customers/0001`) chạy được trên DB mới; `makemigrations --check` không phát hiện thay đổi còn thiếu.
- Phân hệ sách khớp ERD về cấu trúc bảng, khóa và FK; còn thiếu các ràng buộc dữ liệu của SRS (ISBN, năm xuất bản, ≥1 tác giả/thể loại) và rủi ro chuẩn hóa tên tiếng Việt trên SQLite.

| Việc | Người phụ trách | Task |
| --- | --- | --- |
| Validator ISBN-10/13, năm xuất bản; kiểm tra ≥1 tác giả/thể loại; xử lý trùng tên tiếng Việt | Hoàng Phúc | S6-T05 / S7-T03 |
| Bảng `ton_kho` | Anh Xuân | S7-T05 |
| Bảng `lich_su_diem`; ngừng hoạt động/xóa khách hàng | Anh Xuân | S7-T06 |
| Chốt `auth.User` hay custom `AUTH_USER_MODEL`; bảng `nhan_vien` | Trung Hiếu | S6-T01 / S7-T02 |
| Bảng `cau_hinh_cua_hang`, `lich_su_thay_doi_cau_hinh` | Kha Bùi | S6-T07 |
| Bảng phiếu nhập, nhà cung cấp | Hoàng Phúc | S7-T04 |
| Bảng giỏ hàng, hóa đơn, thanh toán, hoàn trả | Kha Bùi, Anh Xuân | S7–S8 |
