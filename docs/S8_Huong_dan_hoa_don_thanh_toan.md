# Hướng dẫn tích hợp hóa đơn (CN14) và thanh toán (CN16)

Người viết: Lê Anh Xuân – S8-T02 (hóa đơn), S8-T04 (tích hợp thanh toán với tồn kho và điểm). Dành cho: Kha Bùi (CN15 giỏ hàng, CN16 thanh toán, CN17 hủy/hoàn trả), Trung Hiếu (CN18 báo cáo).

**Nguyên tắc:** không tạo `HoaDon`, `ThanhToan` bằng ORM trực tiếp và không tự đổi `trang_thai_thanh_toan`. Chỉ gọi các hàm trong `apps/sales/services.py`. Mọi lỗi nghiệp vụ kế thừa `HoaDonError` và có `.message` tiếng Việt.

## 1. Bảng mới (`apps/sales`, migration `0001_hoa_don_thanh_toan`)

| Bảng | Ghi chú |
| --- | --- |
| `hoa_don` | Mã `HD<yyyymmdd><4 số>`. `trang_thai_chung_tu`: `NHAP` / `DA_XAC_NHAN` / `DA_HUY`. `trang_thai_thanh_toan`: `CHUA_THANH_TOAN` / `PAID`. CHECK `tong_thanh_toan = tong_tien_hang − tong_giam_gia`. `ma_gio_hang` UNIQUE (chống lập trùng). `tham_so_diem_da_chot`: số tiền cho 1 điểm, NULL = không tích điểm. |
| `chi_tiet_hoa_don` | Snapshot `ten_sach_da_ghi_nhan`, `don_gia_da_ghi_nhan`. UNIQUE (hóa đơn, sách). CHECK `thanh_tien = so_luong × don_gia`. |
| `thanh_toan` | OneToOne với hóa đơn → tối đa 1 thanh toán/hóa đơn ở mức DB. Mã `TT<phần số của mã HĐ>`. CHECK `so_tien_khach_tra = so_tien_thuc_thu + tien_tra_lai`; chuyển khoản không có tiền trả lại. |

`lich_su_diem` có thêm FK `ma_hoa_don` (NULL, PROTECT, migration `customers/0003`), được gán khi thanh toán cộng điểm.

**Tích hợp giỏ hàng (CN15) và cấu hình cửa hàng (CN19):** `apps/sales` đã có migration `0002_cart_models` tạo hai bảng `gio_hang` (`Cart`) và `chi_tiet_gio_hang` (`CartLine`); `apps/store_config` quản lý cấu hình cửa hàng (`cau_hinh_cua_hang`, `lich_su_cau_hinh_cua_hang`). `HoaDon.ma_gio_hang` giữ kiểu `CharField(unique=True)` để tương thích với dữ liệu hóa đơn/seed hiện có và lưu `POS-CART-<cart.pk>` (`cart.invoice_source_id`) cho hóa đơn lập từ quầy, tránh va chạm với các mã nguồn dạng số thuần.

## 2. Lập hóa đơn từ giỏ hàng – `lap_hoa_don` (CN14 BF-01 & CN15)

Luồng bán tại quầy (`apps/sales/pos_services.py` → `chuyen_gio_hang_thanh_hoa_don`) bọc `lap_hoa_don` và đánh dấu `cart.converted_at` trong cùng một `giao_dich_ghi(HoaDon)` (khóa ghi SQLite trước mọi câu đọc, chống double-click và phát hiện thay đổi giỏ/tên sách/giá hoặc tổng tiền chưa xác nhận lại sau khi mở xem trước):

```python
from apps.sales import pos_services, services as hoa_don_services

# Ở bước "Lập hóa đơn" (sau invoice_preview của CN15), POST:
dong = [
    hoa_don_services.DongHoaDon(line.book_id, line.quantity, gia_da_chon)  # gia_da_chon: giá cũ hoặc giá mới (AF-04)
    for line in cart.lines.all()
]
try:
    hoa_don = hoa_don_services.lap_hoa_don(
        nguoi_lap=request.user,
        ma_gio_hang=cart.invoice_source_id,                                 # "POS-CART-<id>", mỗi giỏ tối đa 1 hóa đơn (AF-06)
        dong_hang=dong,
        ma_khach_hang=cart.customer_id,                                     # None = khách lẻ
        tham_so_diem=cart.config_snapshot.get("amount_per_point"),          # số tiền / 1 điểm chốt lúc tạo giỏ (CN19)
        thong_tin_mau_in=pos_services.format_invoice_print_info(cart.config_snapshot),
    )
    cart.converted_at = timezone.now()
    cart.save(update_fields=["converted_at"])
    return redirect("sales:invoice_payment", ma_hoa_don=hoa_don.pk)  # "Chuyển thanh toán"
except hoa_don_services.HoaDonDaTonTaiError as e:        # trùng mã nguồn không thuộc giỏ chưa đóng -> báo lỗi, giữ nguyên giỏ
    messages.error(request, e.message)
    return redirect("sales:invoice_preview", cart_id=cart.pk)
except hoa_don_services.GiaoDichKhongHopLeError as e:    # giỏ rỗng, SL ≤ 0, sách ngừng KD, vượt tồn, khách không hợp lệ
    for loi in e.loi:
        messages.error(request, loi)
    return redirect("sales:pos")                         # giỏ giữ nguyên
```

- Hàm tự kiểm tra lại: sách tồn tại và đang kinh doanh, số lượng nguyên > 0, đủ tồn, khách tồn tại và đang hoạt động. Hệ thống không tự chuyển sang khách lẻ.
- `kiem_tra_thay_doi_gia(dong)` trả về danh sách `ThayDoiGia(ma_sach, ten_sach, gia_cu, gia_moi)` để màn hình cảnh báo “giá đã thay đổi” (AF-04). Giá được chọn lưu cố định trên dòng hóa đơn.
- Lập hóa đơn **không** giảm tồn. Hóa đơn ở trạng thái Đã xác nhận / Chưa thanh toán.

## 3. Thanh toán – `ghi_nhan_thanh_toan` (CN16 + S8-T04)

Trang `sales:invoice_payment` (`/sales/invoices/<mã>/payment/`) đã dùng hàm này; nếu CN16 có giao diện riêng thì gọi đúng hàm này.

```python
ket_qua = hoa_don_services.ghi_nhan_thanh_toan(
    ma_hoa_don=hoa_don.pk,
    nguoi_thuc_hien=request.user,
    phuong_thuc="TIEN_MAT",          # hoặc "CHUYEN_KHOAN"
    so_tien_khach_tra=300000,        # int > 0, VNĐ
    da_xac_nhan_nhan_tien=False,     # bắt buộc True với chuyển khoản
)
ket_qua.tien_tra_lai, ket_qua.thanh_toan, ket_qua.ket_qua_diem, ket_qua.ghi_chu_diem
```

Trong **một** `transaction.atomic`: khóa hóa đơn → kiểm tra trạng thái, số tiền → `tru_ton_kho` (khóa dòng tồn, kiểm tra lại đủ tồn) → tạo `ThanhToan` → `PAID` → `cong_diem_ban_hang` → nhật ký `GHI_NHAN_THANH_TOAN`. Bước nào lỗi thì không giữ thay đổi nào.

| Lỗi | Khi nào |
| --- | --- |
| `HoaDonKhongTonTaiError` | Không có hóa đơn (AF-02) |
| `HoaDonDaThanhToanError` | Hóa đơn đã PAID; không thu thêm, không trừ tồn lần 2 (AF-03) |
| `TrangThaiHoaDonKhongHopLeError` | Hóa đơn không ở Đã xác nhận (vd. `DA_HUY`) |
| `SoTienKhongHopLeError` (`.field`, `.con_thieu`) | Thiếu phương thức/số tiền, số tiền ≤ 0, trả thiếu, chuyển khoản lệch số tiền hoặc chưa xác nhận nhận tiền (AF-04/05/06) |
| `inventory.services.KhongDuTonError` | Tồn không đủ lúc thanh toán (AF-07) |

- Tiền mặt: khách đưa ≥ phải trả; lưu số tiền khách đưa, thực thu = phải trả, tiền trả lại = chênh lệch.
- Điểm: chỉ khi hóa đơn có khách và `tham_so_diem_da_chot`. Khóa chống trùng `CONG:HD:<mã>`. Khách đã ngừng hoạt động sau khi lập hóa đơn: vẫn thanh toán, không cộng điểm (`ghi_chu_diem` nêu lý do).
- Kiểm tra quyền do view làm: chỉ nhân viên bán hàng đã lập hóa đơn được ghi nhận thanh toán.

## 4. Gợi ý cho CN17 (hủy/hoàn trả – Kha Bùi)

- Hủy hóa đơn chưa thanh toán: đổi `trang_thai_chung_tu` sang `DA_HUY` trong transaction; hóa đơn `DA_HUY` không thanh toán được.
- Hoàn trả hóa đơn PAID: `inventory.services.cong_ton_kho(...)` cho dòng đủ điều kiện nhập kho, `customers.services.tru_diem_huy_hoan_tra(...)`. Số điểm đã cộng của hóa đơn: `hoa_don.lich_su_diem.filter(loai_phat_sinh="CONG")`.

## 5. Phạm vi xem (CN14 BF-02)

- Admin: xem, in, xuất CSV mọi hóa đơn; xuất danh sách CSV (`?export=csv`).
- Nhân viên bán hàng: chỉ hóa đơn do mình lập, kể cả khi mở thẳng URL (ngoài phạm vi → 403).
- In (`/print/`) và xuất (`/export/`) lấy từ dữ liệu đã lưu, không đổi hóa đơn hay tồn kho.

## 6. Dữ liệu mẫu

`python manage.py seed_invoices` tạo 5 hóa đơn mẫu của `sales_demo` (3 đã thanh toán) qua đúng service. Cần chạy trước `seed_data`, `seed_demo_users`, `seed_imports`, `seed_customers`. Chạy lại an toàn.
