# Meta App Review — Paste-Ready Submission Text (#1 Publishing)

**Status:** fill-in templates. Written 2026-12-10.
**How to use:** replace every `[PLACEHOLDER]` with your real values before pasting. Keep it truthful to what AMCOS actually does (posts approved content to the business's own Facebook Page via a System User token; no end-user data collection). Do **not** add capabilities you don't use — reviewers reject overreach.

Placeholders you must fill:
- `[BUSINESS_LEGAL_NAME]` — your legal entity.
- `[APP_NAME]` — the app name as created in Meta (e.g., "AMCOS Publisher").
- `[DOMAIN]` — your deployed site, e.g. `app.example.com`.
- `[PRIVACY_URL]` — `https://[DOMAIN]/privacy`.
- `[CONTACT_EMAIL]` — a monitored support/privacy inbox (not a personal address).
- `[EFFECTIVE_DATE]` — the privacy policy effective date.

---

## 1. App details (Basic Settings)

**App name:** `[APP_NAME]`

**Short description (≤ 1 sentence):**
```
[APP_NAME] lets [BUSINESS_LEGAL_NAME] publish its own marketing content to its own Facebook Page after an explicit human approval inside our internal agency operating system.
```

**Category:** Business

**Privacy Policy URL:** `[PRIVACY_URL]`

---

## 2. App use-case summary (App Review "Tell us how you'll use…")

```
[APP_NAME] is the internal operating system of [BUSINESS_LEGAL_NAME], a marketing/branding
agency. Our team produces marketing content (text and, later, images) for our own Facebook
Page. A human reviewer approves each item inside [APP_NAME] before anything is published.

On approval, [APP_NAME] uses a System User access token to publish the approved content to
our own Facebook Page via the Graph API. We publish only to Pages our own Business Portfolio
owns and controls. We do not publish on behalf of other businesses, we do not collect or
store personal data about any end user, and we do not read private messages or user content.
Publishing is server-to-server, gated behind in-product human approval, and can be disabled
instantly by an operator.
```

---

## 3. Per-permission justifications (one submission each)

**`pages_manage_posts`**
```
We use pages_manage_posts to publish a single approved post (text, optional link, and later
an image) to our own Facebook Page via the Graph API /{page-id}/feed endpoint. The post is
created only after a human reviewer approves it inside [APP_NAME]. We do not edit or delete
other parties' content and we publish only to Pages our Business Portfolio owns.
```

**`pages_show_list`**
```
We use pages_show_list to confirm that the System User has access to the specific Page our
operator selected as the publishing target, so we publish to the correct, authorized Page and
nothing else.
```

**`pages_read_engagement`**
```
We use pages_read_engagement to read back the post we just created (to confirm it published
successfully) and to display basic post-level confirmation to our internal operator. We do not
collect or profile the personal data of people who engage with the Page.
```

**(Later, with capability #6 — Instagram)**
`instagram_basic`, `instagram_content_publish`, `business_management`:
```
We use these to publish an approved image post to our own Instagram professional account,
linked to the same Page, via the two-step /{ig-user-id}/media then /{ig-user-id}/media_publish
flow. Same model as above: our own account, human-approved content, no end-user data.
```

---

## 4. Screencast narration (record once Phase B is wired)

```
1. Operator logs into [APP_NAME] and opens an approved content item.
2. Operator clicks Approve at the human-approval gate (show the approval decision).
3. [APP_NAME] publishes the item to our test Facebook Page via the Graph API.
4. Switch to the Facebook Page and show the new post live.
5. Show that setting publication mode to "disabled" stops any further posting.
```

---

## 5. Data handling answers (Data Use / Deletion)

- **What data do you access?** Our own Page's id and, on publish, the post id / permalink returned by the Graph API. No end-user personal data.
- **Do you store Platform Data?** We store only the returned post id and permalink as a delivery receipt, linked to the internal content item. The access token is stored as an encrypted server secret and is never exposed to browsers or logs.
- **Data Deletion:** provide the URL `https://[DOMAIN]/data-deletion` (or the instructions below) describing how to request deletion of stored post references.
- **Who can access it?** Only authenticated operators of [BUSINESS_LEGAL_NAME].

---

## 6. Privacy Policy — paste-ready section

> Publish this at `[PRIVACY_URL]`. If you already have a privacy policy, add the "Facebook/Instagram publishing" subsection into it rather than replacing the whole document. This is a template, not legal advice — have counsel review before publishing.

```markdown
## Facebook and Instagram Publishing

_Effective date: [EFFECTIVE_DATE]_

[BUSINESS_LEGAL_NAME] ("we", "us") operates [APP_NAME], an internal tool we use to publish
our own marketing content to social media accounts we own and control.

### What this feature does
When our team approves a piece of content inside [APP_NAME], the system publishes that
content to our own Facebook Page (and, where enabled, our own Instagram professional account)
using Meta's Graph API. Publishing only ever happens after a person on our team explicitly
approves the content.

### Information we access and store
- We access the identifier of our own Page/account and the identifiers (post id, permalink)
  of content we publish.
- We store those published-content identifiers as delivery records.
- We use a Meta "System User" access token to publish. This token is stored encrypted as a
  server-side secret. It is never shared, never sent to a web browser, and never written to
  logs.
- We do **not** collect, store, profile, or sell the personal data of people who view or
  engage with our posts. We do not access private messages.

### How we use it
Solely to publish our own approved marketing content to our own accounts and to confirm that
a post succeeded. We do not use Meta data for advertising profiling or for any purpose other
than operating our own channels.

### Data retention and deletion
We retain published-content identifiers for as long as the related content record exists in
[APP_NAME]. To request deletion of these records, or revocation of our app's access, contact
us at [CONTACT_EMAIL]. You (or Meta) may also revoke the app's access at any time from the
business account's settings, which immediately stops all publishing.

### Contact
Questions about this feature or your data: [CONTACT_EMAIL].
```

---

## 7. Data-deletion instructions (if you use a URL instead of a callback)

```markdown
## Data Deletion Request

To request deletion of data stored by [APP_NAME] in connection with Facebook/Instagram
publishing, email [CONTACT_EMAIL] with the subject "Data Deletion Request". We will remove the
stored published-content identifiers associated with your request within 30 days and confirm
by reply. You can also revoke the app's access at any time from your Meta business account
settings.
```

---

## Reminder
Submitting these grants nothing inside AMCOS. Even with permissions approved and a token in
hand, publishing stays off until (a) the token is installed as a server secret and (b) an
operator flips `AMC_PUBLICATION_MODE` — two deliberate, separately-approved steps, each still
behind the in-product human approval gate.
