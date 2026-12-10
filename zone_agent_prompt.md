# Nhiệm vụ: dựng RANH QUY HOẠCH (phân khu/hạng mục) cho MỘT dự án trên web snowwhitetrading.github.io/infra

Thư mục làm việc là repo infra (dùng `python3` hoặc `python`, PYTHONIOENCODING=utf-8). KHÔNG git commit/push, KHÔNG sửa file nào ngoài thư mục plan_data/<slug>/ của dự án được giao.

## Đầu ra (đúng khuôn các dự án đã làm)
plan_data/<slug>/src/  (bản vẽ gốc tải về: PDF/ảnh), plan_data/<slug>/work/build.py (script sinh zones.json, giữ lại để sửa sau), plan_data/<slug>/zones.json.
MẪU CHUẨN phải đọc kỹ trước: plan_data/phu_quoc_airport/work/build.py + zones.json (sân bay) và plan_data/bai_dat_do/ (khu đô thị). step5_build_site.py hàm fetch_plan_zones() là chỗ đọc: cần các khoá tid, plan, fit{plan_px, sat_px, scale, rot_deg, sat_size}, zones[{id,name,lots,area_m2,max_floors,poly(px bản vẽ),stage,obs}], assess_asof, assess_note. Xem fetch_plan_zones để biết stage hợp lệ / cách dùng.

## Quy trình
1. Tìm BẢN VẼ QUY HOẠCH CHÍNH THỨC (1/500, 1/2000, tổng mặt bằng, mặt bằng sử dụng đất) trên nguồn công khai: cổng sở QH-KT/Bộ XD, quyết định phê duyệt, báo cáo ĐTM, báo chí đăng sơ đồ. Tải về src/. Ghi rõ nguồn + số quyết định trong "plan".
2. KHÔNG CÓ bản vẽ đáng tin → KHÔNG vẽ theo cảm tính: viết zones.draft.json (khoá _note giải thích đã tìm ở đâu, thiếu gì, + "known" các dữ kiện tìm được) rồi dừng. (Đây là quy tắc cứng.)
3. Ảnh vệ tinh của dự án: satellite_export/manifest.csv (cột site_key, month, file, status) — site_key cho trước. Ảnh JPG đã có sẵn trong satellite_export/<dir>/. Đọc ảnh bằng Read để nhìn.
4. Khớp bản vẽ lên ảnh (fit: điểm neo, tỉ lệ từ kích thước công trình biết trước, góc xoay) và KIỂM TRA ĐỘC LẬP bằng 2-3 điểm khác; ghi lý giải vào fit["_"]. Vẽ thử overlay (PIL) ra work/ để tự soi sai lệch; sai lệch lớn thì sửa.
5. Mỗi phân khu/hạng mục: nhìn chuỗi ảnh các tháng (đặc biệt các tháng gần nhất, chỉ THÁNG TRỌN ≤ 2026-11) → stage + obs (mốc thời gian thay đổi cụ thể, như mẫu). assess_note: phạm vi khung, phần ngoài khung, sai lệch ước tính, mốc đã công bố.
6. Chạy build.py để sinh zones.json; chạy `python -c "import step5_build_site as s; print(len(s.fetch_plan_zones()))"`-kiểu kiểm tra rằng fetch_plan_zones đọc được tệp của bạn không lỗi.

## Báo cáo cuối (ngắn): slug, có zones.json hay chỉ draft, nguồn bản vẽ, số phân khu, sai lệch khớp ước tính, các tệp đã tạo.

## CẬP NHẬT (user 10/12): KHÔNG có bản vẽ quy hoạch → VẼ THEO ẢNH VỆ TINH
Thay cho việc dừng ở zones.draft.json: dựng zones.json theo HIỆN TRẠNG nhìn thấy trên ảnh vệ tinh (ranh công trường, mặt bằng san lấp, đường băng, khối nhà, lô đất đã phân chia...), chia hạng mục/phân khu theo chức năng nhận ra được, kết hợp dữ kiện trong tin (diện tích, hạng mục công bố) để đặt tên.
- fit đồng nhất: plan_px=[0,0], sat_px=[0,0], scale=1, rot_deg=0, sat_size=[w,h] của ảnh; poly là px của ẢNH VỆ TINH (ảnh tháng mới nhất rõ nhất). plan_image="".
- "plan": ghi rõ "Ranh vẽ theo hiện trạng ảnh vệ tinh <tháng> — chưa có bản vẽ quy hoạch công khai (<tóm tắt đã tìm>)".
- assess_note: nói rõ ranh là ước định theo ảnh 10 m, sai số ~1-2 px (10-20 m) ở mép rõ, lớn hơn ở mép mờ; phần chưa động thổ thì vẽ theo ranh khu đất nếu thấy được (hàng rào, đường bao), không bịa.
- Giữ zones.draft.json (đổi _note thành "đã thay bằng zones.json vẽ theo ảnh").
- Overlay thử ra work/ và tự soi trước khi kết thúc.
