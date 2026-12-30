# Creator Brahma — API Keys & Platform Setup Guide

This guide explains **every API key and platform connection** supported by Creator Brahma, which ones are **required vs. optional**, which sources work **out of the box with zero keys**, and step-by-step instructions to obtain each key and paste it into **Settings → API Keys & Platforms** inside the app.

> **Security Note:** Every key you enter in **Settings → API Keys & Platforms** is encrypted at rest using envelope encryption (`MASTER_ENCRYPTION_KEY`) in PostgreSQL. Keys are never returned to the browser after saving (only a masked suffix like `••••4a9f` and a live connection status are shown).

---

## Quick Summary: What You Need to Start

| Service | Required? | Purpose in Creator Brahma | Free Tier / Cost |
|---|---|---|---|
| **Jev (TypeSafe API)** | **Required for live scoring** | Narrow typed rubric judgments (0–4 Score / Choice / Noul) for candidate shortlisting | TypeSafe account / metered |
| **Google Gemini API** | **Required for live briefs & validation** | Independent claim validation, topic extraction, Telugu/Tinglish brief writing & embeddings | Free tier + Pay-as-you-go |
| **RSS / Hacker News / arXiv / GitHub Public** | **Zero keys needed (Active immediately)** | Fresh 144-hour tech/AI news, releases, papers, and developer discussions | Free |
| **Instagram Manual Export (CSV/JSON)** | **Zero keys needed (Active immediately)** | Upload your own Instagram post/insights export for persona analysis, baselines & forecasting | Free |
| **YouTube Data API v3** | Optional (Recommended) | Fresh 144-hour YouTube references & raw public stats (reference-only mode by policy) | Free (10,000 units/day) |
| **GitHub Personal Access Token** | Optional | Raises GitHub Releases API rate limit from 60/hr to 5,000/hr | Free |
| **Meta / Instagram Graph API** | Optional (Later) | Automated 90-day owned-account sync + Business Discovery (requires Meta Business app) | Free (Meta review needed) |
| **X (Twitter) API** | Optional (Paid) | 6-day recent search for fast-breaking narratives | Paid metered tier |
| **Reddit Data API** | Optional (Commercial) | Community questions & objections (disabled until commercial agreement approved) | Commercial agreement |
| **TikTok Display / Licensed API** | Optional (Commercial) | Creator-connected media or licensed commercial short-form data | Commercial approval |
| **Transactional Email (Resend / Postmark / SES)** | Optional (For auto-reminders) | Sending approved external brand payment reminders (drafts work without it) | Resend free tier (3,000/mo) |
| **S3-Compatible Storage (Cloudflare R2 / AWS S3)** | Optional (For files & backups) | Private contracts, invoices, attachments & off-host encrypted DB backups | R2 free tier (10 GB/mo) |

---

## Step-by-Step: How to Get Each Key

### 1. Jev API Key (TypeSafe API) — *Required for Live Shortlisting*
1. Go to [TypeSafe AI](https://docs.typesafe.ai/introduction) and sign in to your TypeSafe account.
2. Open **API Keys** in your TypeSafe dashboard and create a new server-side API key (`TYPESAFE_API_KEY`).
3. Verify the endpoint (`https://api.typesafe.ai/v1/systemone`) and note your enabled model ID (the app will also auto-verify it when you click **Test Connection**).
4. In Creator Brahma: go to **Settings → API Keys & Platforms → Jev (TypeSafe)**, paste the key, and click **Save & Test**.

### 2. Google Gemini API Key — *Required for Brief Writing, Validation & Embeddings*
1. Go to [Google AI Studio](https://aistudio.google.com/apikey) and sign in with your Google account.
2. Click **Create API key** (choose or create a Google Cloud project).
3. Copy the generated key (`AIza...`).
4. In Creator Brahma: go to **Settings → API Keys & Platforms → Generative & Validator LLM**, choose **Google Gemini**, paste your key, pick your models (e.g., `gemini-2.5-flash` for extraction/briefs, `gemini-2.5-pro` for independent validation, `gemini-embedding-001` for semantic clustering), and click **Save & Test**.
   - *Tip:* You can also configure a separate OpenAI/Anthropic key for the independent Validator if you want cross-vendor validation.

### 3. Instagram Data (Manual Export — *Zero Keys Required, Ready Immediately*)
You do **not** need Meta App Review to analyze your own Instagram performance and get forecasts:
1. Export your posts/insights from **Instagram Professional Dashboard / Meta Business Suite** (CSV or JSON) — or download the ready-made **Creator Brahma Instagram CSV Template** inside **Onboarding → Step 1** or **Settings → Imports**.
2. Go to **Onboarding (Step 1)** or **Settings → Import/Export Jobs**.
3. Upload your CSV/JSON file → review the auto-mapped columns → click **Commit Import**.
4. Creator Brahma immediately calculates your observed pillars, formats, age-matched baselines, and revenue/growth forecasts.

*(Optional later: if you want automatic 90-day Meta OAuth sync, create a Meta Developer App at [developers.facebook.com](https://developers.facebook.com), add **Instagram API with Facebook Login**, request `instagram_basic` and `instagram_manage_insights`, and paste your `META_APP_ID` and `META_APP_SECRET` in Settings.)*

### 4. YouTube Data API v3 Key — *Optional, Free*
1. Open [Google Cloud Console](https://console.cloud.google.com/).
2. Create/select a project → go to **APIs & Services → Library**.
3. Search for **YouTube Data API v3** and click **Enable**.
4. Go to **APIs & Services → Credentials → Create Credentials → API Key**.
5. Restrict the key to **YouTube Data API v3** for safety.
6. Paste into **Settings → API Keys & Platforms → YouTube Data API**.
   - *Policy note:* Creator Brahma enforces YouTube's developer policy by default (raw display/reference mode only; no derived metrics fed into scoring unless you explicitly document an approved allowance).

### 5. GitHub Token — *Optional, Free (Higher Rate Limits)*
1. Go to [GitHub → Settings → Developer Settings → Personal Access Tokens → Fine-grained tokens](https://github.com/settings/tokens).
2. Create a read-only public token (no private repo permissions needed).
3. Paste into **Settings → API Keys & Platforms → GitHub Releases**.

### 6. Transactional Email (Resend Recommended) — *Optional (For Automated Brand Reminders)*
> Note: Internal reminders and **draft** brand emails work without any email API key. Only add this when you want Creator Brahma to send approved emails directly to brands/agencies.
1. Create a free account at [resend.com](https://resend.com).
2. Add and verify your sending domain (SPF, DKIM, DMARC DNS records).
3. Go to **API Keys → Create API Key** (`re_...`).
4. Paste into **Settings → Email & Notifications**, set your verified sender address (e.g., `billing@yourdomain.com`), and keep **Sandbox/Draft Mode** on until you test.

### 7. S3-Compatible Object Storage (Cloudflare R2 Recommended) — *Optional*
> Note: Local private Docker volume storage works out of the box for initial testing. Connect R2/S3 before storing production contracts, invoices, and off-host DB backups.
1. Open [Cloudflare Dashboard → R2 Object Storage](https://dash.cloudflare.com) and create a private bucket (e.g., `creator-brahma-private`).
2. Under **Manage R2 API Tokens**, create an Object Read & Write token for that bucket.
3. Paste `S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, and `S3_SECRET_ACCESS_KEY` into **Settings → Storage & Backups**.

### 8. Commercial / Paid Discovery Platforms (X, Reddit, TikTok) — *Optional, Capability-Gated*
- **X (Twitter):** Sign up at [developer.x.com](https://developer.x.com), enable a paid recent-search plan, and paste your Bearer Token in Settings (set a strict monthly call budget).
- **Reddit:** Requires a commercial Data API agreement ([redditinc.com/policies/data-api-terms](https://redditinc.com/policies/data-api-terms)). Keep disabled until approved.
- **TikTok:** Requires commercial data provider or Display API approval ([developers.tiktok.com](https://developers.tiktok.com)). Keep disabled until approved.

---

## Zero-Key Live Sources (Working Out of the Box)
Even before you paste any paid API key, Creator Brahma can immediately fetch live, verified 144-hour evidence from:
- **Official Tech & AI RSS / Atom Feeds** (e.g., OpenAI, Anthropic, Google DeepMind, Hugging Face, NVIDIA, TechCrunch, The Verge, Ars Technica — plus any custom RSS feeds you add in Settings)
- **Hacker News Official API** (`hacker-news.firebaseio.com`)
- **arXiv Official API** (`export.arxiv.org`)
- **GitHub Releases API** (public rate limit 60 req/hr without token)
- **Manual URL / CSV Imports** (Instagram exports, brand deals, invoices)
