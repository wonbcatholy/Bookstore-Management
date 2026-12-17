# Hướng dẫn tích hợp tồn kho (CN11) và điểm thân thiết (CN13)

Người viết: Lê Anh Xuân – S7-T05, S7-T06. Dành cho: Hoàng Phúc (CN10 – phiếu nhập), Kha Bùi (CN15–CN17 – bán hàng, thanh toán, hoàn trả), Anh Xuân (CN14 – hóa đơn, S8).

**Nguyên tắc:** không ghi trực tiếp vào `TonKho.so_luong_ton` hoặc `KhachHang.diem_hien_tai`. Chỉ gọi các hàm dưới đây. Các hàm đều chạy trong `transaction.atomic` và khóa dòng, nên **hãy gọi chúng bên trong transaction của nghiệp vụ nguồn**: nếu nghiệp vụ nguồn lỗi và raise exception, thay đổi tồn/điểm cũng được hoàn tác (SRS CN11 AF-07, CN13 AF-08).

## 1. Tồn kho – `apps/inventory/services.py`

| Hàm | Dùng khi | Lỗi có thể raise |
| --- | --- | --- |
| `ap_dung_phieu_nhap(phieu, dong_nhap)` | Xác nhận phiếu nhập (CN10 → CN11 BF-02) | `PhieuChuaXacNhanError`, `DaApDungTonKhoError`, `SoLuongKhongHopLeError`, `SachKhongHopLeError` |
| `kiem_tra_du_ton(dong_hang)` | Thêm vào giỏ / trước khi lập hóa đơn (BF-03), không đổi dữ liệu | `KhongDuTonError` (có `.thieu`), `SachKhongHopLeError` |
| `tru_ton_kho(dong_hang)` | Thanh toán thành công (BF-04) | `KhongDuTonError`, `SoLuongKhongHopLeError`, `SachKhongHopLeError` |
| `cong_ton_kho(dong_hang)` | Nhận lại hàng hoàn trả đủ điều kiện (CN17) | `SoLuongKhongHopLeError`, `SachKhongHopLeError` |
| `lay_so_luong_ton(ma_sach)` | Hiển thị tồn 1 sách | `SachKhongHopLeError` |

`dong_hang` / `dong_nhap`: `{ma_sach: so_luong}` hoặc list `(ma_sach, so_luong)`; các dòng trùng sách được cộng gộp. Mọi lỗi đều kế thừa `TonKhoError` và có `.message` tiếng Việt để đưa vào `messages.error`.

### Ví dụ CN10 – xác nhận phiếu nhập (Hoàng Phúc)

`PhieuNhap` cần có các cột theo ERD: `trang_thai` (`NHAP` / `DA_XAC_NHAN` / …) và `da_ap_dung_ton_kho` (boolean, mặc định `False`).

```python
from django.db import transaction
from apps.inventory import services as ton_kho

@transaction.atomic
def xac_nhan_phieu_nhap(ma_phieu_nhap):
    phieu = PhieuNhap.objects.select_for_update().get(pk=ma_phieu_nhap)
    # ... kiểm tra NCC đang hợp tác, có ≥ 1 dòng ...
    phieu.trang_thai = "DA_XAC_NHAN"
    phieu.ngay_xac_nhan = timezone.now()
    phieu.save(update_fields=["trang_thai", "ngay_xac_nhan"])
    dong = phieu.chi_tiet.values_list("sach_id", "so_luong")
    return ton_kho.ap_dung_phieu_nhap(phieu, dong)   # cộng tồn + đặt da_ap_dung_ton_kho = True
```

Ở view: `except ton_kho.TonKhoError as e: messages.error(request, e.message)`. Xác nhận lại phiếu đã cộng tồn → `DaApDungTonKhoError` (“Phiếu nhập đã được cập nhật vào kho…”), tồn không đổi (AF-06).

### Ví dụ CN16 – thanh toán (Kha Bùi)

`tru_ton_kho` **không tự chống trừ lặp**; chống lặp dựa vào trạng thái hóa đơn (`trang_thai_thanh_toan` = `PAID`, ERD: tối đa 1 thanh toán thành công/hóa đơn):

```python
@transaction.atomic
def ghi_nhan_thanh_toan(ma_hoa_don, ...):
    hoa_don = HoaDon.objects.select_for_update().get(pk=ma_hoa_don)
    if hoa_don.trang_thai_thanh_toan == "PAID":
        raise ...  # đã thanh toán, không trừ tồn lần hai
    ton_kho.tru_ton_kho(hoa_don.chi_tiet.values_list("sach_id", "so_luong"))
    # ... tạo ThanhToan, đặt PAID, cộng điểm (mục 2) ...
```

## 2. Điểm thân thiết – `apps/customers/services.py`

| Hàm | Dùng khi | Chống lặp theo |
| --- | --- | --- |
| `tinh_diem(gia_tri_thanh_toan, so_tien_moi_diem, toi_da_moi_don=None)` | Tính điểm, làm tròn xuống | – |
| `cong_diem_ban_hang(ma_khach_hang=, ma_hoa_don=, gia_tri_thanh_toan=, so_tien_moi_diem=, toi_da_moi_don=None, nguoi_thuc_hien=None)` | Hóa đơn hoàn tất có khách hàng (CN13 BF-02) | khóa `CONG:HD:<ma_hoa_don>` |
| `tru_diem_huy_hoan_tra(ma_khach_hang=, ma_yeu_cau=, so_diem_tru=, tham_so_diem_ap_dung=, nguoi_thuc_hien=None, ly_do=None)` | Yêu cầu hủy/hoàn trả có hiệu lực (BF-03) | khóa `TRU:YC:<ma_yeu_cau>` |
| `ghi_nhan_diem(...)` | Hàm gốc cho trường hợp khác (vd. điều chỉnh của Admin nếu BF-04 được duyệt) | tham số `ma_khoa_chong_trung` |

- Gọi lại với cùng hóa đơn/yêu cầu → không cộng/trừ lần hai, trả về `KetQuaGhiDiem(lich_su=<bản ghi cũ>, da_ghi_moi=False)` (AF-05: “xử lý lặp thì bỏ qua”).
- Khách lẻ (không có `ma_khach_hang`): **không gọi** hàm cộng điểm.
- Khách ngừng hoạt động: cộng điểm → `KhachHangKhongHopLeError`; trừ điểm vẫn được phép.
- Số điểm sau xử lý âm → `DiemKhongHopLeError`, không ghi gì.
- `gia_tri_thanh_toan`: giá trị thanh toán thực tế sau chiết khấu, chưa gồm phí vận chuyển.
- `so_tien_moi_diem`, `toi_da_moi_don`: lấy từ cấu hình cửa hàng CN19 (Kha Bùi, S7-T08). Nên chụp lại tại thời điểm tạo giỏ (`gio_hang.tham_so_diem_da_chot` theo ERD) và truyền vào đây.

## 3. Việc còn lại khi có bảng mới (S8)

- `LichSuDiem`: ~~FK `ma_hoa_don`~~ đã thêm ở S8-T04; còn FK `ma_yeu_cau` → `yeu_cau_huy_hoan_tra` (NULL, PROTECT) khi có bảng CN17.
- ~~Trang chi tiết khách hàng: mục “Lịch sử mua hàng”~~ đã nối với hóa đơn CN14 ở S8-T02.
- Hóa đơn và thanh toán: xem `docs/S8_Huong_dan_hoa_don_thanh_toan.md`.
- `HoaDon.ma_khach_hang`, `GioHang.ma_khach_hang` dùng `on_delete=PROTECT` để chặn xóa khách đã có giao dịch (CN12 BF-06 đã dựa vào `ProtectedError`).
