# Kiểm thử giao diện và khả năng sử dụng

Phạm vi: kiểm tra dữ liệu nhập và thông báo lỗi (NFR-USA-02), tính nhất quán (NFR-USA-01), trình duyệt (NFR-COM-01), độ phân giải (NFR-COM-02) theo SRS v1.4 mục 3.2.5–3.2.6.

Ngày kiểm thử: 27/12/2026. Phiên bản: nhánh `dev`, commit `82377fb`.

## 1. Kết quả chung

| Yêu cầu | Kết quả | Ghi chú |
| --- | --- | --- |
| NFR-USA-01 – Nhất quán giao diện | Đạt một phần | Còn lệch định dạng ngày và cách đặt tên (GD-02, GD-04, GD-05) |
| NFR-USA-02 – Thông báo lỗi nhập liệu | Đạt một phần | Một thông báo còn tiếng Anh (GD-01); biểu mẫu nhân viên báo từng lỗi một (GD-03) |
| NFR-USA-03 – Khả năng học và thao tác | Chưa thực hiện | Cần ít nhất 5 người tham gia, xem mục 6 |
| NFR-COM-01 – Chrome/Edge | Đạt trong phạm vi đã thử | Kết quả giống nhau trên cả 4 phiên bản |
| NFR-COM-02 – 1366 × 768 và 1920 × 1080 | Đạt | Không có nút bị che, chồng lấn ngoài ý muốn hay cuộn ngang với dữ liệu mẫu |

## 2. Môi trường

| Thông số | Giá trị |
| --- | --- |
| Chrome (Chrome for Testing) | 159.0.8154.112 và 158.0.8127.107 |
| Microsoft Edge | 159.0.4402.72 và 158.0.4370.61 |
| Hệ điều hành | Linux (WSL2), chế độ không cửa sổ, điều khiển bằng Playwright |
| Vùng hiển thị | 1366 × 641 và 1920 × 953 (đã trừ phần ước lượng cho thanh công cụ trình duyệt) |
| Dữ liệu | CSDL mới, nạp bằng các lệnh `seed_*`; mỗi trình duyệt một CSDL riêng |
| Vai trò | `admin_demo`, `sales_demo`, `inventory_demo` |

## 3. Kiểm tra dữ liệu nhập và chức năng

62 kịch bản chạy trên mỗi trình duyệt (248 lượt): 61 đạt, 1 không đạt (GD-01), như nhau trên cả 4 trình duyệt.

Tiêu chí đạt của ca nhập sai: không lưu, thông báo tiếng Việt chỉ ra trường hoặc điều kiện cần sửa, giữ lại dữ liệu đã nhập, xóa mật khẩu.

| Nhóm | Dữ liệu thử | Kết quả |
| --- | --- | --- |
| Đăng nhập | Bỏ trống; sai mật khẩu | Đạt |
| Cấu hình cửa hàng | Bỏ trống; SĐT chữ; tham số điểm 0; giờ kết thúc trước giờ bắt đầu | Đạt |
| Sách | Bỏ trống; trùng và sai ISBN; năm tương lai, năm lẻ; giá âm, giá có chữ; ngừng kinh doanh thiếu lý do | Đạt |
| Danh mục | Bỏ trống; trùng tên thể loại, nhà xuất bản | Đạt |
| Nhà cung cấp | Bỏ trống; sai SĐT, email; trùng mã số thuế; ngừng hợp tác thiếu lý do | Đạt |
| Phiếu nhập | Dòng thiếu sách, đơn giá; số lượng 0; đơn giá có chữ; hủy thiếu lý do | Đạt |
| Khách hàng | Bỏ trống; sai SĐT, email; trùng SĐT; ngừng hoạt động thiếu lý do | Đạt |
| Bán hàng tại quầy | Số lượng 0, rỗng, vượt tồn; thêm khách thiếu dữ liệu | Đạt |
| Hóa đơn, thanh toán | Bỏ trống; có dấu phân cách; thiếu tiền; lọc ngày ngược, ngày không tồn tại | Đạt |
| Nhân viên | Bỏ trống; sai SĐT, CCCD, email; trùng SĐT; ngừng thiếu lý do | Đạt, có góp ý GD-03 |
| Tài khoản | Bỏ trống; trùng tên; sai email; mật khẩu yếu | **Không đạt** (GD-01) |
| Chấm công | Lọc ngày ngược, ngày sai định dạng | Đạt |

Luồng chức năng đạt trên cả 4 trình duyệt: lưu cấu hình; thêm sách, danh mục, nhà cung cấp, khách hàng, nhân viên, tài khoản; tìm sách; tạo và xác nhận phiếu nhập, tồn kho tăng; bán hàng → lập hóa đơn → thanh toán → trang in → xuất CSV; vào ca, ra ca; chặn truy cập sai quyền (403); đăng xuất.

## 4. Độ phân giải

60 trang/vai trò × 2 độ phân giải × 4 trình duyệt = 480 lượt hiển thị (gồm một trang 403 và một trang 404). Tự động kiểm tra cuộn ngang, phần tử ngoài màn hình, nút bị che, nút chồng nhau và chữ bị cắt. Bộ kiểm tra đã được đối chứng bằng cách cố ý tạo lỗi cuộn ngang, lớp che và đè nút. Ảnh chụp trên Chrome 159 được xem lại bằng mắt: toàn bộ ở 1366, các trang tiêu biểu ở 1920.

Kết quả: không có lỗi. Nút “×” nằm trong ô chọn tác giả/thể loại là chủ ý thiết kế.

## 5. Vấn đề phát hiện

| Mã | Mức độ | Vấn đề | Cách tái hiện | Yêu cầu |
| --- | --- | --- | --- | --- |
| GD-01 | Trung bình | Báo mật khẩu ngắn bằng tiếng Anh: “This password is too short. It must contain at least 8 characters.” Bản dịch tiếng Việt của Django 5.2.20 dùng câu gốc khác (`%(min_length)d`) với mã nguồn (`%d`) nên không khớp | Tạo tài khoản với mật khẩu `123` | USA-01, USA-02 |
| GD-02 | Trung bình | Ô ngày ở Hóa đơn, Chấm công, Nhân viên theo ngôn ngữ trình duyệt (`mm/dd/yyyy`, giờ AM/PM khi trình duyệt tiếng Anh), trong khi bảng dữ liệu và bộ lọc Phiếu nhập luôn là `dd/mm/yyyy` | Mở `/attendance/manage/` bằng trình duyệt tiếng Anh | USA-01 |
| GD-03 | Thấp | Biểu mẫu nhân viên sai nhiều trường chỉ báo lỗi đầu tiên và không đánh dấu tại trường; các biểu mẫu khác báo đủ và đánh dấu | Thêm nhân viên với SĐT `12`, CCCD `12`, email `abc` | USA-01, USA-02 |
| GD-04 | Thấp | Cùng thao tác nhưng khác tên: “Xem”/“Chi tiết”, “Sửa”/“Cập nhật”, “Quay lại”/“Danh sách” | So sánh trang Khách hàng, Nhân viên, Nhà cung cấp | USA-01 |
| GD-05 | Thấp | Nút xác nhận ngừng hoạt động màu đỏ ở Sách, Nhân viên nhưng xanh đậm ở Khách hàng, Nhà cung cấp | Mở các trang ngừng hoạt động | USA-01 |
| GD-06 | Thấp | Đăng nhập bỏ trống dùng thông báo có sẵn của trình duyệt, nên theo ngôn ngữ trình duyệt (“Please fill out this field.”) | Bấm Đăng nhập khi để trống | USA-02 |
| GD-07 | Thấp | Tên khách 255 ký tự liền không khoảng trắng làm trang chi tiết cuộn ngang | Tạo khách với tên 255 chữ N | COM-02 |

Các mục 1–5 ghi kết quả của lần kiểm thử đầu, trước khi sửa lỗi.

### Kiểm tra lại sau khi sửa

GD-01, GD-02 và GD-03 đã được sửa ở nhánh `fix/ui-validation` (commit `5d77e4a`). GD-04 đến GD-07 chưa sửa.

| Mã | Kết quả sau khi sửa |
| --- | --- |
| GD-01 | Thông báo: “Mật khẩu quá ngắn. Mật khẩu phải chứa ít nhất 8 ký tự.” Mật khẩu giống tên đăng nhập hoặc email cũng bị từ chối |
| GD-02 | Ô ngày luôn hiện `dd/mm/yyyy`, ô giờ luôn hiện 24 giờ; link cũ dạng `yyyy-mm-dd` vẫn dùng được |
| GD-03 | Mọi lỗi hiện cùng lúc, ngay tại từng trường |

Chạy lại trên cả 4 trình duyệt: 62/62 kịch bản đạt trên mỗi trình duyệt, bố cục ở hai độ phân giải không có lỗi mới. Bộ test Django của nhánh sửa lỗi: 608/608 đạt. Nút Xóa của lịch chọn ngày mới được kiểm tra bằng sự kiện giả lập, cần bấm thử trên trình duyệt có cửa sổ.

## 6. Giới hạn và phần chưa thực hiện

- NFR-USA-03 cần người thật: tối thiểu 5 người, giới thiệu không quá 10 phút, mỗi người làm một kịch bản (tra cứu sách, lập hóa đơn mẫu hoặc lập phiếu nhập mẫu) trong 7 phút không trợ giúp; đạt khi ít nhất 80% hoàn thành.

| Người tham gia | Vai trò | Kịch bản | Thời gian | Hoàn thành | Ghi chú |
| --- | --- | --- | --- | --- | --- |
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |

- Chưa thử trên Chrome/Edge có cửa sổ ở Windows. Phông chữ, tỷ lệ hiển thị 125% và hộp thoại in cần kiểm tra tay.
- CN17 (hủy, hoàn trả) và CN18 (báo cáo) chưa có trên `dev` nên chưa kiểm thử.
- Trang 404 chỉ thấy bản gỡ lỗi của Django vì môi trường chạy với `DEBUG=True`.
