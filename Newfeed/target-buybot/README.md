# target-buybot

**Hien tai chay nhu: Target restock notifier (Telegram).** Khong mua hang tu dong.
Phien ban buy-bot cu (Discord + Patchright checkout) van con trong repo nhung
khong dung — chi giu de tham chieu.

## Stock monitor (chinh)

`stock_monitor.py` poll API redsky cua Target moi 30 giay cho danh sach URL trong
config, va ping Telegram (1 hoac nhieu chat_id) ngay khi 1 san pham chuyen
`out_of_stock -> in_stock`.

### Setup

1. `setup.bat` — tao venv, cai deps.
2. Mo `.env`:
   - `TELEGRAM_BOT_TOKEN` — token bot (BotFather)
   - `TELEGRAM_CHAT_IDS` — chat_id cua nhung nguoi can nhan thong bao,
     ngan cach bang dau phay. Vd: `1038058460,987654321`
   - Cac bien `STOCK_*`, `TARGET_*` co default OK, doi sau neu can.
3. Mo `config.yaml`, dien URL san pham can canh vao `watch_urls:` (xem vi du
   trong file).
4. `start_stock_monitor.bat` de chay.

### Them nguoi thu 2 nhan thong bao

Telegram khong cho bot chu dong nhan dien user. Nguoi thu 2 phai nhan bot truoc:

1. Nguoi do mo Telegram, search bot cua ban (username bot), bam **Start** hoac go `/start`.
2. Chay `python get_chat_ids.py` — script in ra tat ca chat_id da nhan tin nhan voi bot.
3. Copy chat_id moi, them vao `TELEGRAM_CHAT_IDS` trong `.env`, restart bot.

### Cach phat hien restock

Bot goi Target redsky public web API:
- `pdp_fulfillment_v1` — tra availability_status cho shipping
- `pdp_client_v1` — tra title + price de format Telegram alert dep hon

Trigger alert khi:
- `out_of_stock | unknown | error -> in_stock`
- `out_of_stock | unknown -> preorder`
- Lap lai "still in stock" moi `STOCK_REPEAT_NOTIFY_MINUTES` neu van con hang
  (tranh spam nhung van remind neu ban miss lan dau)

### Log + state

- `stock_monitor.log` — log file
- `state/stock_snapshot.json` — luu state moi TCIN (de detect transition)

### Loi pho bien

- **`Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_IDS`** → chua dien `.env`
- **`No products to watch`** → `config.yaml` `watch_urls:` van rong
- **`Cannot extract TCIN from URL`** → URL khong dung dang Target `.../A-12345678`
- **`HTTP 403 / 429`** → bi rate-limit; bot tu backoff. Neu lien tuc, can residential proxy.

---

## (Legacy) Buy-bot — KHONG dung nua

Cac file duoi day la cua phien ban cu, KHONG chay tu `stock_monitor.py`:

- `main.py`, `browser.py`, `discord_listener.py`, `target_checkout.py`,
  `target_selectors.py`, `humanize.py`, `signal_queue.py`, `login_helper.py`,
  `debug_*.py`

Pipeline cu: Discord selfbot -> SignalQueue -> Patchright checkout -> STOP @
payment page -> Telegram ping. Vi pham Target ToS va Discord ToS. Giu lai trong
repo phong khi can roll back.

Neu muon kich hoat lai phien ban cu: `python main.py` (sau khi dien lai
`DISCORD_USER_TOKEN`, `DISCORD_CHANNEL_IDS` trong `.env`).
