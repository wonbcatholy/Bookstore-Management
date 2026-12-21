# S9-T03 – Kiểm thử dữ liệu và giao dịch

Phạm vi: nhập kho (CN10), tồn kho (CN11), điểm (CN13), hóa đơn (CN14), thanh toán (CN16); đồng thời, thanh toán lặp và rollback (NFR-REL-01, 02, 03, 05).

## 1. Cách chạy

```powershell
.\.venv\Scripts\python.exe manage.py test apps.sales apps.inventory apps.customers
```

Kiểm thử đồng thời dùng luồng thật trên SQLite dạng file (`apps/common/sqlite_threads.py`), mỗi luồng một kết nối riêng.

## 2. Test case

### Nhập kho – `apps/inventory/test_transactions.py`

| Mã | Kịch bản | Kết quả mong đợi | Test tự động |
| --- | --- | --- | --- |
| NK-01 | Lỗi khi lưu phiếu, cộng tồn hoặc ghi nhật ký lúc xác nhận | Phiếu vẫn là Nháp, tồn và nhật ký không đổi | `test_failure_at_each_write_step_keeps_nothing` |
| NK-02 | 6 yêu cầu cùng xác nhận một phiếu | Cộng tồn đúng 1 lần; 5 yêu cầu nhận “đã xác nhận” | `test_same_receipt_adds_stock_exactly_once` |
| NK-03 | 6 phiếu có chung sách được xác nhận cùng lúc | Tất cả thành công, tồn bằng tổng số lượng nhập | `test_receipts_sharing_books_all_add_their_quantity` |
| NK-04 | 6 người cùng tạo phiếu nháp | Đủ 6 phiếu, mã không trùng | `test_concurrent_draft_creation_gets_distinct_codes` |
| NK-05 | Xác nhận và hủy cùng một phiếu cùng lúc | Chỉ một thao tác thành công, tồn khớp trạng thái phiếu | `test_confirm_and_cancel_race_has_one_winner` |
| NK-06 | 6 người cùng sửa một phiếu nháp | 1 người lưu được; 5 người được báo dữ liệu đã cũ | `test_concurrent_edits_of_one_draft_keep_exactly_one` |

### Thanh toán – `apps/sales/test_transactions.py`

| Mã | Kịch bản | Kết quả mong đợi | Test tự động |
| --- | --- | --- | --- |
| TT-01 | Lỗi ở bước trừ tồn, tạo thanh toán, đổi trạng thái, cộng điểm hoặc ghi nhật ký | Không giữ thay đổi nào | `test_failure_at_each_write_step_keeps_nothing` |
| TT-02 | Lỗi CSDL khi thanh toán trên giao diện | Báo “chưa hoàn tất”, không lộ chi tiết kỹ thuật | `test_view_reports_database_failure_without_claiming_success` |
| TT-03 | Gửi lại biểu mẫu thanh toán đã thành công | Báo đã thanh toán, dữ liệu không đổi | `test_resubmitted_payment_form_changes_nothing` |
| TT-04 | 6 yêu cầu cùng thanh toán một hóa đơn | Đúng 1 thanh toán, trừ tồn và cộng điểm 1 lần | `test_same_invoice_is_paid_exactly_once` |
| TT-05 | 6 hóa đơn × 3 cuốn, tồn 10 | Đúng 3 thành công, 3 báo thiếu tồn, tồn còn 1 | `test_competing_invoices_never_oversell` |
| TT-06 | 6 hóa đơn cùng khách, đủ tồn | Tất cả thành công, điểm cộng đủ | `test_all_payments_succeed_when_stock_is_enough` |
| TT-07 | Nhập và bán cùng một đầu sách cùng lúc | Tồn cuối = tồn đầu + nhập − bán | `test_import_confirmation_and_payments_at_the_same_time` |

### Hồ sơ khách hàng – `apps/customers/test_transactions.py`

| Mã | Kịch bản | Kết quả mong đợi | Test tự động |
| --- | --- | --- | --- |
| KH-01 | 8 người cùng thêm khách hàng (3 đợt) | Tất cả thành công, mã liên tiếp không trùng | `test_concurrent_creation_gets_distinct_codes` |
| KH-02 | Số điện thoại bị người khác lưu trước khi thêm mới | Báo trùng ở trường số điện thoại, không tạo hồ sơ thứ hai | `test_create_reports_duplicate_phone` |
| KH-03 | Số điện thoại bị người khác lưu trước khi cập nhật | Báo trùng, hồ sơ cũ giữ nguyên | `test_update_reports_duplicate_phone` |

Các luồng thất bại đơn lẻ (thiếu tiền, sai số tiền, thiếu tồn, hóa đơn đã hủy) đã có trong `apps/sales/tests.py` và `apps/inventory/tests.py`.

## 3. Lỗi phát hiện và đã sửa

**Giao dịch đồng thời bị từ chối với `database is locked`.** Khi 6 yêu cầu chạy cùng lúc, 5 yêu cầu thất bại ở thanh toán, xác nhận phiếu nhập và tạo phiếu nháp. Dữ liệu không bị sai (không trừ hay cộng tồn hai lần) nhưng giao dịch hợp lệ không thực hiện được.

Nguyên nhân: transaction đọc trước rồi mới ghi, SQLite không cho hai kết nối cùng nâng khóa đọc lên khóa ghi.

Cách sửa: lấy khóa ghi ngay đầu transaction bằng `apps.common.db.giao_dich_ghi` (cùng cơ chế đã dùng khi lập hóa đơn).

**Thêm khách hàng đồng thời cũng bị `database is locked`** (7/8 yêu cầu), cùng nguyên nhân và cùng cách sửa trong `KhachHang.save`. Ngoài ra, hai yêu cầu lưu cùng số điện thoại có thể cùng qua bước kiểm tra của biểu mẫu, khiến yêu cầu sau gặp `IntegrityError`; nay báo lỗi ở trường số điện thoại.

## 4. Giới hạn và phần chưa xác minh

- Thêm khách hàng qua Django Admin vẫn có thể gặp `database is locked` khi trùng thời điểm, vì Admin đọc CSDL trong transaction trước khi lưu.

- Chỉ kiểm thử trên SQLite. Nếu triển khai bằng PostgreSQL/MySQL thì cần chạy lại TT-04 đến TT-07 trên CSDL đó.
- Yêu cầu chờ quá 5 giây (busy timeout mặc định) vẫn được báo “chưa hoàn tất” và người dùng thử lại; chưa đo tải theo NFR-PER-02.
- CN15 (giỏ hàng tại quầy) và CN19 (cấu hình cửa hàng) chưa được merge vào `dev`; CN17 (hủy, hoàn trả) và CN18 (báo cáo) chưa có trên `dev`. Các luồng này chưa kiểm thử được.
