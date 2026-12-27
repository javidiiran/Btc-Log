# Alarm Coin — Selected SMC Breakout Monitor

این پروژه موتور تشخیص شکست SMC را از javidiiran/Scanner-1 منتقل می‌کند و آن را فقط روی **یک ارز و یک تایم‌فریم انتخاب‌شده** اجرا می‌کند.

## رفتار تلگرام
1. ربات فقط دکمه اصلی «انتخاب ارز» را نمایش می‌دهد.
2. نمادهای قابل معامله Kraken Futures از API دریافت می‌شوند.
3. پس از انتخاب ارز، یکی از تایم‌فریم‌های 15m، 30m یا 1h انتخاب می‌شود.
4. انتخاب تازه، انتخاب قبلی را جایگزین می‌کند؛ در هر چرخه فقط همان نماد و تایم‌فریم اسکن می‌شوند.
5. گزارش فقط برای شکست معتبر روی کندل بسته‌شده ارسال می‌شود.
6. گزارش شامل جهت شکست، قیمت بسته‌شدن، محدوده Order Block، Technical Rating و MACD در شش تایم‌فریم 5m/15m/30m/1h/4h/1d است.

## منبع موتور
فایل services/smc_breakout.py و وابستگی‌های داده/اندیکاتور/تلگرام از Scanner-1 کپی شده‌اند. منطق ساخت Order Block، محاسبه ATR و تشخیص اولین بسته‌شدن پس از ایجاد باکس در هسته SMC تغییر نکرده است. فقط تایم‌فریم انتخابی به ورودی همان توابع تزریق می‌شود و orchestration جدید تک‌نمادی است.

## راه‌اندازی GitHub Actions
در Settings → Secrets and variables → Actions این دو secret را تعریف کنید:
- TELEGRAM_BOT_TOKEN
- TELEGRAM_CHAT_ID

سپس از Actions، workflow با نام Alarm Coin - Selected SMC Monitor را اجرا کنید.

اجرای workflow پنج ساعت فعال می‌ماند، state انتخاب و جلوگیری از گزارش تکراری را در state.json نگه می‌دارد و اجرای بعدی را صف می‌کند. هیچ سفارش یا معامله‌ای اجرا نمی‌شود.

## تست
```bash
pip install -r requirements.txt
python -m compileall -q main.py selected_smc.py services indicators tests
pytest -q
```
