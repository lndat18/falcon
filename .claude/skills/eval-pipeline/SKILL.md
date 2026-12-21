---
name: eval-pipeline
description: Đo chất lượng module xác suất/LLM trên gold set so với một mốc (baseline) cố định, bắt regression theo từng mẫu; dùng khi đổi prompt, rubric, rule hoặc model của module không có test-first.
---
# Eval pipeline

Dùng khi spec ghi module là loại **xác suất/LLM** (bảng "Loại module" trong `.claude/project.md`). Mục tiêu: biết một thay đổi có thật sự tốt hơn không, thay vì tin cảm giác.

## Điều kiện

- `project.md` có đường dẫn gold set. Chưa có gold set: dừng, hỏi user tạo.
  - **Không bao giờ tự bịa đáp án mong đợi.** Nhãn mẫu có thể do model mạnh đề xuất, nhưng user duyệt mới thành gold.
- Spec nêu thước đo (accuracy, precision/recall theo lớp, tỉ lệ cần hỏi lại...). Chưa nêu: đề xuất thước đo và hỏi user trước khi chạy.
- Tuân giới hạn dữ liệu và quyền riêng tư trong skill nghiệp vụ của project (dịch vụ nhận dữ liệu, không in nội dung nhạy cảm ra log).
- Ngưỡng chấp nhận (ví dụ mức giảm tối đa cho phép của thước đo tổng) đặt TRƯỚC khi chạy, ghi trong spec; không hạ ngưỡng sau khi thấy kết quả để cho qua.

## Quy trình

1. **Baseline**: chạy trên toàn bộ gold set với phiên bản hiện tại; lưu `baseline.json` cạnh gold set (ngoài git nếu chứa dữ liệu thật) gồm kết quả TỪNG mẫu (id, nhãn đúng, nhãn dự đoán, đúng/sai), cùng SHA, ngày, cấu hình model.
2. **Thay đổi**: chỉ đổi một yếu tố mỗi lần (prompt, rubric, rule hoặc model) để biết yếu tố nào tạo ra khác biệt.
3. **Chạy lại** với cùng gold set và thước đo. Kết quả có độ ngẫu nhiên (model, LLM giám khảo): chạy nhiều lần (tối thiểu 3) và báo khoảng dao động, không báo một lần chạy may mắn.
4. **So sánh theo từng mẫu** với `baseline.json`, không chỉ tổng:
   - sai → đúng (cải thiện);
   - **đúng → sai (regression)**: tính là lùi dù thước đo trung bình giữ nguyên hoặc tăng;
   - vẫn sai (liệt kê, nhóm theo nguyên nhân gần nhau).
5. **Kiểm tra bằng code trước**: thứ có thể kiểm bằng quy tắc xác định (khớp nhãn, đúng định dạng, trong tập nhóm hợp lệ) thì kiểm bằng code. Chỉ dùng LLM giám khảo cho tiêu chí chủ quan, và nói rõ khi báo cáo rằng giám khảo chưa được đối chiếu với nhãn người.
6. **Quyết định**:
   - Có regression: quay lại bước 2, hoặc nêu rõ vì sao chấp nhận (spec cho phép) để user quyết; không tự chấp nhận.
   - Không regression và thước đo không giảm quá ngưỡng đã đặt: trình user bảng so sánh và các mẫu còn sai; user quyết nhận hoặc đưa mẫu mới vào gold.
   - **Chỉ ghi đè `baseline.json` khi user chấp nhận hành vi mới.**
7. Ghi kết quả vào "Nhật ký thiết kế" của spec: thay đổi, số liệu trước/sau, kết luận.

## Báo cáo gửi user

```
Thay đổi:    <một dòng>
Gold set:    <N mẫu>, SHA <...>, chạy <k> lần
Thước đo:    <trước> → <sau> (dao động <±>)
Cải thiện:   <n>   Regression: <n>   Vẫn sai: <n>
Mẫu regression / vẫn sai: <id mẫu, nhãn đúng, nhãn model; KHÔNG dán nội dung nhạy cảm>
Giám khảo:   code | LLM (chưa đối chiếu nhãn người)
Đề xuất:     nhận | thử tiếp <hướng> | mở lại spec (Revisit)
```

## Lưu ý

- Gold set nhỏ (vài chục mẫu): chênh lệch vài điểm phần trăm không đáng tin; nói rõ khi báo cáo.
- Dùng model mạnh để tạo nhãn mẫu và đúc rubric, model rẻ để chạy hàng loạt; kiểm lại model rẻ trên gold trước khi đổi.
- Không sửa gold set để chạy qua eval. Nhãn sai thì user sửa, có ghi lý do.
- Chỉ số liệu tổng hợp được dán vào PR hoặc spec; dữ liệu thật ở lại ngoài git.
