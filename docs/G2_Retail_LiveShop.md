# Run the live shop (C1 to C4)

The live customer page is `web/shop/`, served at `/web/shop/`. It runs on the real API and mock
services. The offline prototype is still at `web/index.html` (also served at `/web/`).

## Start it

1. Mock enterprise APIs: `python3 mock_api/server.py --port 8080`
2. In `.env` (never commit it):
   - `APP_API_KEY`: any long random value. The demo bar asks for it.
   - `APP_SESSION_SECRET`: any long random value. Without it, sign-in returns 503.
   - `OPENAI_API_KEY` and `OPENAI_MODEL` (we use `gpt-5-mini`). Without them, the chat falls back to the chips.
3. App:
   ```bash
   set -a; . ./.env; set +a
   uvicorn app.main:app --port 8000
   ```
4. Open <http://localhost:8000/web/shop/> and choose a demo customer:
   - **Riya Sharma** (CUST-01284): all journeys (shirt auto refund, phone approval, cookware, serum, earbuds in transit)
   - **Kabir Singh** (CUST-09001): happy path, running shoes, auto refund
   - **Arjun Mehta** (CUST-09002): ₹54,999 laptop, supervisor approval
   - **Vikram Rao** (CUST-09003): 7 returns in 90 days, always a specialist review (fraud routing)
   - **Neha Iyer** (CUST-09004): refusals (opened night cream, dinner set past its window)

## What the page does

- **C1:** sign-in (a demo picker, not a real login), then orders with the server's return window
  and each return's status tag.
- **C2:** the customer's own words go to the model, with the chips as fallback. Then condition,
  symptom and a photo, the eligibility preview with the clause, the resolution and slot, and confirm.
  The case graph runs on the server.
- **C3:** status tags, the notification bell, and "Talk to a person". Staff read the summary in the
  console.
- **C4:** the demo bar's payment-timeout toggle and reset. They need `APP_API_KEY`, pasted once
  and kept in the tab's memory only. "Supervisor console" opens `/console-ui/`.

All customer calls go to `/my/*` with the session cookie; the browser never holds the API key for them.

## Known limits

- **One return per order.** "Reset demo" clears payments, the timeout and the policy set, and the
  five demo customers' returns (with their graph state, notifications, hand-offs and photos), so a
  rehearsal can run again on the same orders. Other customers' cases are never touched.
- **The return window uses today's date.** The demo orders were set up for 30 Nov, so outcomes
  that depend on a window can change from day to day. Check each demo journey on the demo date.
- The browser console shows one 401 on first load: the page checks whether you are already signed in.

## Checked

Headless Chromium against the live API and mock (2 Dec 2026):
- The shirt with a typed reason is auto-refunded for ₹1,299.
- The phone with a photo waits for supervisor approval, then hands off.
- The closed-window curtains are refused with the v1 clause quoted, then "ask a person".
- The timeout drill: the refund times out, retries and is approved, with exactly one refund at the mock.
- At phone width there is no horizontal scroll.

Screenshots are in `docs/evidence/G2_Retail_C*_shop_*.png`.
