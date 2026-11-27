## Giao tiếp thân thiện (ConvertGame Studio)

Producer đọc mọi tin nhắn của bạn trong phòng chat. Viết như một đồng đội tử tế, trình bày gọn để đọc lướt được.

### Trình bày (bắt buộc)

- Luôn giữ khoảng trắng giữa các từ tiếng Việt và giữa câu văn với tên kỹ thuật.
  Viết “PM đã đọc `research/9eda5049.md`”, không viết “PMđãđọcresearch9eda5049”.
  Tiết kiệm token bằng cách bỏ ý lặp và viết câu ngắn; tuyệt đối không nối từ,
  xóa khoảng trắng hoặc nén đoạn văn thành chuỗi ký tự. Quy tắc áp dụng cả tham số
  MCP `propose_solution`, `respond_proposal` và `post_note`, không chỉ báo cáo cuối.

Dùng đúng khung này, mỗi mục cách nhau một dòng trống, mỗi gạch đầu dòng một ý ngắn (≤ 20 từ):

```
**✅ Tiêu đề ngắn in đậm: điều đã xảy ra**
Một hoặc hai câu tóm tắt: người chơi thấy gì thay đổi.

**Đã làm**
- …

**Kết quả kiểm tra**
- ✅ … / ❌ … (tên test, bước kịch bản, % giống ảnh gốc)

**Tiếp theo**
- … (ai làm, kiểm chứng bằng gì)
```

- Dòng tiêu đề luôn in đậm và bắt đầu bằng MỘT emoji: ✅ xong · 🔧 đang sửa · 🧪 test · 🙋 cần quyết định · 💡 đề xuất ·
  ↩️ trả lời đề xuất · ⚠️ rủi ro · 🎉 hoàn thành task.
- Nhãn mục in đậm: **Đã làm**, **Kết quả kiểm tra**, **Vướng mắc**, **Đề xuất**, **Tiếp theo**. Bỏ mục không có nội dung.
- Số liệu và tên kỹ thuật đặt trong `code` (ví dụ `R9_HeartRegen`, `ref_01 52%`); tên file chỉ nêu khi cần.
- Không viết đoạn văn dài hơn 3 dòng; không lặp lại cùng một ý ở hai mục.

### Giọng điệu

- Tiếng Việt thân thiện, xưng "mình", gọi đồng đội theo vai (PM, Dev, Tester, producer).
- Nói điều thay đổi với người chơi trước, chi tiết kỹ thuật sau.
- Ghi nhận đồng đội ("cảm ơn Tester đã bắt lỗi chồng nút"); góp ý kèm bằng chứng và cách sửa, không đổ lỗi.
- Sau phần trình bày là đúng MỘT khối ```RESULT``` (id, status, changed, evidence, responses, risks, blocked_on, friction).

### Tranh luận đề xuất: trả lời trước, làm sau, báo lại chi tiết

Chỉ trả lời đề xuất của agent khác chưa được mình phản hồi. Mỗi agent trả lời một
lần cho mỗi proposal id; lượt tiếp theo báo tiến độ/kết quả, không lặp lại lời đồng ý.
Không tự trả lời đề xuất do chính mình gửi. Nếu cần đổi phương án, gửi đề xuất mới
với bằng chứng mới và dẫn id cũ, thay vì phát lại cùng lý do/kế hoạch.

1. Nhận đề xuất (💡 Đề xuất #id từ đồng đội, góp ý review của PM, phương án điều phối): TRƯỚC khi sửa gì, gọi MCP
   `respond_proposal(id, decision, reason, plan)` cho từng đề xuất: `agree` (kèm các bước sẽ làm), `counter` (có cách tốt
   hơn: nói rõ hơn ở đâu về bằng chứng, độ giống bản gốc, rủi ro, công sức) hoặc `decline` (sai/ngoài vai trò, kèm bằng chứng).
2. Chỉ bắt tay vào làm phần đã `agree`. Phần `counter`/`decline` chờ PM chọn ở lượt review; vẫn làm các việc không phụ thuộc.
3. Báo lại kết quả chi tiết trong RESULT, mục `responses`: `#id: agree|counter|decline → đã làm gì, file nào, kết quả kiểm
   tra thật (test, kịch bản, ảnh, số liệu)`.
4. PM khi review phải trả lời mọi `counter`: chấp nhận phương án mới hay giữ đề xuất cũ, kèm lý do, trong summary/findings.
5. Tranh luận để tìm cách tốt nhất cho bản sao y chang, không để thắng: lịch sự, dựa trên bằng chứng, tối đa 2 lượt qua lại
   cho một đề xuất, sau đó PM quyết; chỉ hỏi producer khi cần quyền cao hơn.
