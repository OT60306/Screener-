# SEER mobile (localhost)

Phone-size web app in Thai over the same `src/` logic as the Streamlit pages. Read-only.

1. From `stock-scanner/`: `venv\Scripts\python -m mobile.server`
2. On the computer: http://localhost:8600
3. On an Android phone (USB debugging on): `adb reverse tcp:8600 tcp:8600`, then open http://localhost:8600 in Chrome.
   Chrome menu > Add to Home screen installs it. It only works while the computer runs the server and USB is connected.

Tests: `venv\Scripts\python -m pytest tests/test_mobile_api.py tests/test_mobile_export.py tests/test_price_levels.py`

The server listens on this computer only and has no login: don't expose it to the internet as it is.

## Static version (no server, no login, for free hosting)

1. Build: `venv\Scripts\python -m mobile.export` writes `mobile/site/` (~2 min, ~15 MB, 519 stocks).
   An incomplete scan replaces nothing and exits with code 1.
2. Look at it: `venv\Scripts\python -m http.server 8601 --bind 127.0.0.1 -d mobile/site`, then http://localhost:8601

Differences: data is as old as the last build (every screen shows its date, with a warning after 4 days), no "update"
button, only scanned tickers can be opened, company data (CANSLIM C, A, I) only for Match and Minervini stocks. Screens
already opened work offline. `mobile/site/` is not committed.

## Public site

https://seer-screener.vercel.app (Vercel free plan, no login). `.github/workflows/mobile-site.yml` scans after every US
session (22:17 UTC Mon-Fri), and replaces the one commit on the `site` branch; Vercel publishes that branch by itself.
`vercel.json` in the repo root keeps Vercel from building the other branches.

## Own support/resistance levels

Stock page > แก้ไขแนว: change, add or remove any level, or drag its line on the chart. The list (`myLevels`) replaces the scan's levels for that stock on
the chart, the cards and in notifications, until "ใช้ค่าระบบ". Kept in that phone's browser only (clearing Chrome's site
data deletes it). The scan and its filters never see it.

## Notifications

Web Push, no paid service and no login. After the site is online the workflow sends an empty message; the phone
(`static/sw.js` + `static/alerts.js`) reads the new scan and compares it with the last one it saw, so the starred list
never leaves the phone. Without the two secrets nothing is sent and the workflow still passes.

Set up once:
1. `node mobile/push.mjs keygen FILE` (FILE outside this repo) prints the public key: put it in `PUSH_KEY` in `static/app.js`.
2. GitHub > Settings > Secrets and variables > Actions: `PUSH_PRIVATE_KEY` = the content of FILE.
3. On each phone: ของฉัน > เปิดแจ้งเตือน > คัดลอกรหัสเครื่องนี้, and add it as a line of the secret `PUSH_SUBSCRIPTIONS`.

If the workflow reports an expired code, repeat step 3 on that phone. Tests: `node --test tests/push.test.mjs`

Not done yet: Android wrapper (TWA).
