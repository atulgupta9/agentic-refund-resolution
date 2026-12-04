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
   - **Arjun Mehta** (CUST-09002): ₹54,999 laptop, supervisor approval; earbuds ordered 1 Dec for the live sale
   - **Vikram Rao** (CUST-09003): 11 returns in 90 days, high fraud band, always a specialist review
   - **Neha Iyer** (CUST-09004): refusals (opened night cream, dinner set past its window)

## What the page does

- **C1:** sign-in (a demo picker, not a real login), then orders with the server's return window
  and each return's status tag.
- **C2:** the customer's own words go to the model, with the chips as fallback. Then condition,
  symptom and a photo, the eligibility preview with the clause, the resolution and slot, and confirm.
  The case graph runs on the server.
- **C3:** status tags, the notification bell, and "Talk to a person". Staff read the summary in the
  console.
- **C4:** the demo bar's payment-timeout toggle (always visible), **Policy** menu and reset. They need
  `APP_API_KEY`, pasted once and kept in the tab's memory only. "Supervisor console" opens
  `/console-ui/`; "Side by side" opens `/web/demo/`, the shop and the console in one tab.
- **Curveball, live (C5-02, C5-04):** Policy → "Start electronics sale" loads ELEC-30D (30-day returns
  on Electronics ordered 1–7 Dec, example dates) without a restart; "Upload a bad policy file" shows the
  rejection reasons while the last good set keeps serving; "End the sale" rolls back. Sign in as
  **Arjun Mehta**: his earbuds (ordered 1 Dec) go from a 7-day to a 30-day window with a "Sale" badge.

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

Second run (same day, after the demo customers, evidence upload, refresh, reset and follow-up answers):
- The picker lists 5 customers. Vikram (11 returns in 90 days) goes to a specialist. When the supervisor
  requested evidence, the open chat updated by itself and took the photo.
- Kabir's shoes were auto-refunded. "When will I get the refund?" got the facts plus a grounded answer:
  the policy states no timing, quoted with its citation, and a person is suggested.
- A refund-pending reply shows the pending message with no "failed" wording (D2-04 on the page).
- "Reset demo" cleared the demo returns, and the shoes could be returned again.

Screenshots are in `docs/evidence/G2_Retail_C*_shop_*.png`.

## Follow-up questions

Text typed after a return is finished goes to `POST /my/returns/{id}/ask`. The facts (status, amount,
pickup) come from the case. The policy part comes from the model (`prompts/case_question/v1.yaml`) and is
shown only if its quote is verbatim from a clause in force, it cites that clause, and every number in it
is in the clause or the facts. Otherwise the customer gets the facts and an offer of a person.
