# Theo dõi chi phí và thời gian gọi LLM (Langfuse)

## Mục tiêu

Xem được token, chi phí và thời gian chạy của từng bước gọi LLM, theo ngày và theo shipment.

## Quyết định

- Langfuse **self-host** trên máy chạy falcon (`docker-compose.langfuse.yml`), bật bằng
  `COMPOSE_PROFILES=langfuse` trong `.env`. Không bật thì falcon chạy như cũ.
- **Chỉ gửi số liệu**: tên bước, model, token, chi phí, thời gian, mã shipment, số lượt, loại lỗi.
  Không gửi prompt, email, chữ ký, PDF, câu trả lời hay thông điệp lỗi.
- Chưa đủ `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` thì không gửi gì.
  Không có host mặc định, để không bao giờ gửi nhầm lên Langfuse Cloud.
- Langfuse tắt hoặc lỗi không làm hỏng việc gọi LLM.

## Interface

`falcon.agent.tracing`:

- `traced(step: str, model: str | None, messages: AsyncIterator[T]) -> AsyncIterator[T]`: bọc
  luồng của `query(...)`.
- `for_shipment(code: str | None)`: context manager gắn mã shipment (Langfuse `session`).

## Tên bước

| Bước | Nơi gọi |
| --- | --- |
| `classify.email` | `classification/email_classifier.py` |
| `classify.thread` | `classification/classifier.py` |
| `rubric.distill` | `classification/distill.py` |
| `clean.signature` | `cleaning/signature_llm.py` |
| `digest.email` | `extraction/digest.py` |
| `pickup.email`, `pickup.documents`, `pickup.signatures` | `extraction/pickup.py` |
| `quote.agent` | `quoting/fallback.py` |

## Đọc số liệu

Chi phí là số Claude Agent SDK ước tính theo giá API. Falcon chạy bằng
`CLAUDE_CODE_OAUTH_TOKEN` (gói thuê bao) nên đây không phải tiền bị trừ thật.
