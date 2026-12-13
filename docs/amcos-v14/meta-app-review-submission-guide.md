# Meta Business Verification + App Review — Submission Guide (#1 Publishing)

**Status:** operator runbook (your actions). Written 2026-12-10.
**Goal:** get the credentials AMCOS needs to publish to a **Facebook Page** (first) and later **Instagram Business** (after capability #6, storage). This is the long pole — start it now, in parallel with the local engineering, because business verification + app review can take days to weeks.

> You do these steps (they need your identity, your business, your accounts, and acceptance of Meta's terms — I can't do them for you). Nothing here turns anything on in AMCOS; the app stays `AMC_PUBLICATION_MODE=disabled` until you explicitly authorize the Phase B flip.

---

## Order of operations (do top to bottom)

### 1. Meta Business Portfolio (Business Manager)
- Go to **business.facebook.com** → create or select your **Business Portfolio**.
- Note the **Business ID**.

### 2. Business Verification
- In Business Settings → **Security Center** → start **Business Verification**.
- You'll need: legal business name, address, phone, and a verifiable public presence (website/domain) + a document (e.g., business registration or utility bill).
- This can take anywhere from a day to a couple of weeks and **can be rejected** — budget for a second attempt. Everything else can proceed while this is pending, but **Advanced Access to publishing permissions requires it approved**.

### 3. Create the App
- **developers.facebook.com** → My Apps → **Create App** → type **Business** → link it to the Business Portfolio from step 1.
- Note the **App ID** and **App Secret** (the secret is a credential — keep it out of chat and out of the repo).

### 4. Assets: the Facebook Page (canary target)
- Create or choose a **Facebook Page** you own for the first live post (use a low-stakes/test Page for Phase B).
- In Business Settings → **Accounts → Pages**, make sure the Page is owned by the Business Portfolio.

### 5. (Instagram — defer to after #6) 
- For later IG publishing: an **Instagram professional (Business/Creator) account** linked to that Page. Skip for now; IG also needs the image hosted at a public URL (capability #6).

### 6. System User + long-lived token (server-to-server)
- Business Settings → **Users → System Users** → **Add** → create a System User (type: Admin or Employee).
- **Assign assets**: give the System User access to the Page (and later the IG account) with the **Manage/Create content** task.
- **Generate token** for the System User, scoped to the app, selecting the permissions below. Choose a **long-lived / non-expiring** System User token (this is the robust path vs. a user token that expires).
- This token is the single secret AMCOS will use. It goes into the backend as a **network/env secret** (see "Handing the token to AMCOS" below) — never `NEXT_PUBLIC_*`, never chat, never the repo.

### 7. Permissions to request (App Review → Advanced Access)
Request these for the app (each publishing permission is a **separate submission** with a screencast + use-case description):

**Facebook Page posting (do first):**
- `pages_show_list`
- `pages_read_engagement`
- `pages_manage_posts`

**Instagram (later, with #6):**
- `instagram_basic`
- `instagram_content_publish`
- `business_management` (for managing assets via the System User)

> Permission names and the exact review flow shift over time — confirm against **developers.facebook.com/docs/permissions** and the Content Publishing docs at submission time. For App Review you'll typically provide: an app use-case summary, a screencast showing the end-to-end flow, a privacy-policy URL, and (for publishing) justification that content is posted on behalf of the Page owner with their consent.

### 8. App Review submission contents (prepare these)
- **Use case text:** "AMCOS is an internal agency operating system that, after an explicit human approval inside the product, publishes approved marketing content to the business's own Facebook Page via a System User token. No third-party user data is collected; publishing is gated behind in-product human approval."
- **Screencast:** approval in AMCOS → the post appearing on the test Page (you'll be able to record this once Phase B is wired).
- **Privacy policy URL** (your deployed site).
- **Data handling answers:** no end-user PII; token stored as a server secret.

---

## Network + config AMCOS needs (so the two sides meet)

| Item | Where | Value |
|---|---|---|
| Egress host | environment network policy | allow `graph.facebook.com` |
| Publication mode | backend env | stays `disabled` now; `dry_run` for Phase A; `live` only at Phase B (separate approval) |
| System User token | backend **secret** | provided via the session's credential/secret mechanism, not committed; config holds only a presence boolean |
| Page id | run/campaign payload | the target Page's numeric id |

### Handing the token to AMCOS (when the time comes)
- The token is injected as a backend **network/env secret** (e.g., through the environment's secret mechanism), and the code reads it via a token-provider callable — it is **never** placed in `NEXT_PUBLIC_*`, printed, or stored in the repo. The adapter already redacts `access_token` from anything it persists/logs.

---

## What "done" looks like for this guide
1. Business Portfolio created; **Business Verification approved**.
2. Business-type App created (App ID + secret held securely).
3. Test Facebook Page owned by the Portfolio.
4. System User created, assigned to the Page, long-lived token generated.
5. `pages_manage_posts` (+ `pages_show_list`, `pages_read_engagement`) granted **Advanced Access** via App Review.

When 1–5 are done, the local adapter can be wired to a real transport + token and we run the staged canary (Phase A dry-run → Phase B private Page → Phase C real Page) from the build plan. Instagram follows once capability #6 (public image hosting) lands.

## Honest caveats
- **Timeline is Meta's, not ours.** Verification + per-permission review is the main unknown; start early.
- **Rejection is normal** on first pass (common reasons: unclear use case, screencast doesn't show the full flow, privacy policy missing). Keep the use-case text and screencast tight.
- Nothing above grants AMCOS any ability to post until you both install the token and flip `AMC_PUBLICATION_MODE` — two deliberate, separately-approved steps.
