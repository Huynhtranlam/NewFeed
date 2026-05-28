# bestbuy-buybot

Best Buy restock notifier via **official Best Buy Developer API**. Telegram
alerts when a watched product flips from out-of-stock to in-stock. No purchase
flow, no scraping, no anti-bot games — just legit API calls.

Sibling project to `target-buybot/` which monitors Target (different protocol).

## Why this is simple

Best Buy publishes an official public API:
- Sign up: https://developer.bestbuy.com (1 min, no approval)
- Quota: **50,000 calls/day** free
- Batched: up to ~100 SKU / call via `sku in(A,B,C,...)`
- Returns: price, availability, name, URL
- Authenticated by `apiKey` query param — no TLS spoofing needed

Compared to Target's `redsky` (which we reverse-engineered), Best Buy is
order-of-magnitude easier to monitor.

## Setup

1. **Get API key**: https://developer.bestbuy.com → sign up → copy your key.
2. **Run setup**: `setup.bat` (creates venv, installs deps).
3. **Configure**:
   - Mở `.env`, dán `BESTBUY_API_KEY=...` và `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_IDS`.
   - Mở `config.yaml`, thêm URL hoặc SKU vô `watch_urls:` / `watch_skus:`.
4. **Chạy**: `start_stock_monitor.bat`

## Cách bot phát hiện restock

Mỗi `STOCK_POLL_INTERVAL_SECONDS` (mặc định 45s):

1. ONE HTTP GET tới `api.bestbuy.com/v1/products(sku in(A,B,C,...))?show=...`
2. Parse từng product:
   - `onlineAvailability: true`  → `in_stock`
   - `onlineAvailability: false` → `out_of_stock` (hoặc `preorder` nếu text nói thế)
   - `active: false`             → `inactive`
3. So sánh với snapshot trước (`state/stock_snapshot.json`).
4. Nếu transition (out_of_stock → in_stock) → ping Telegram (mọi chat_id).

## Quota math

- 1 call/cycle × 60 cycle/giờ (poll 60s) = 60/giờ = 1,440/ngày
- Với batched 100 SKU/cycle: vẫn 1,440/ngày → 3% quota
- Watch 500 SKU: 5 chunks/cycle = 7,200/ngày = 15% quota
- → Có thể watch **HÀNG NGÀN SKU** cùng lúc dưới quota free.

## Tier 4 fallback

Nếu BB API trả lỗi liên tục:
- `401`: API key invalid → Telegram alert + pause + retry mỗi giờ
- `403`: key revoked hoặc quota exhausted → tương tự
- `429`: rate limit (>5/sec) → backoff
- Sau 5 cycle lỗi liên tiếp → Tier 4 alert đỏ Telegram.

## Add chat_id thứ 2

Người đó `/start` bot. Sau đó:
```
.venv\Scripts\python.exe get_chat_ids.py
```
Copy chat_id vào `TELEGRAM_CHAT_IDS=A,B` trong `.env`, restart bot.

## Files

| File | Role |
|---|---|
| `stock_monitor.py` | Entrypoint, main loop, BB API client |
| `notifier.py` | Telegram broadcast (multi chat_id) |
| `config.yaml` | Watch list (URLs hoặc SKUs) |
| `.env` | Secrets (BB API key + Telegram) |
| `get_chat_ids.py` | Helper liệt kê chat_id đã /start bot |
| `state/stock_snapshot.json` | Tracks last seen state cho từng SKU |
| `stock_monitor.log` | Log file |

## Troubleshooting

| Triệu chứng | Nguyên nhân | Fix |
|---|---|---|
| `BESTBUY_API_KEY missing` | Chưa dán key | Lấy key từ developer.bestbuy.com |
| `HTTP 401` | Key sai | Verify key trên developer dashboard |
| `HTTP 403` | Quota exhausted | Đợi reset (midnight Central US) |
| `Cannot extract SKU from URL` | URL không đúng dạng BB | Phải có `/<SKU>.p?skuId=<SKU>` |
| `not_found` cho SKU | BB không tìm thấy SKU | Sản phẩm bị remove khỏi catalog |
