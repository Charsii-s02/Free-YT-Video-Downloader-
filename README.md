# LinkGrab — Video & MP3 Downloader

A small full-stack example project:

- **Frontend** (`frontend/index.html`) — one HTML page where you paste links, choose MP4 or MP3, and watch progress.
- **Backend** (`backend/main.py`) — a FastAPI server that downloads the links with **yt-dlp** and converts audio with **ffmpeg**.

No paid or third-party API is used. Everything runs on your own machine (or your own server).

> Only download content you own or have permission to download.

---

## 1. Run it on your PC

Requirements: **Python 3.10+** and **ffmpeg** on your PATH.

```powershell
cd C:\Users\Talha\linkgrab
pip install -r backend\requirements.txt   # already done during setup
python backend\main.py
```

Or simply double-click **`run.bat`**.

Then open: **http://127.0.0.1:8000**

Paste links (one per line) → pick **MP4** or **MP3** → **Start download**.
When the job finishes you can download each file or **Download all as ZIP**.

### Changing the port

```powershell
$env:PORT = "9000"; python backend\main.py
```

---

## 2. How the frontend talks to the backend

This is the whole connection:

```js
// inside frontend/index.html
const res = await fetch(`${API_BASE}/api/jobs`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ urls: [...], format: "mp3", quality: "192" }),
});
```

- When the backend serves the page, `API_BASE` is `""` (same address, no CORS needed).
- When the frontend is hosted **separately** (e.g. Netlify), change `API_BASE` at the top of the `<script>` in `frontend/index.html`:

```js
const API_BASE = "https://your-backend-url.onrender.com";
```

The backend already allows cross-origin requests. In production, lock it to your frontend:

```powershell
$env:ALLOWED_ORIGINS = "https://your-site.netlify.app"; python backend\main.py
```

### Backend endpoints

| Method | Path | What it does |
| --- | --- | --- |
| `GET` | `/` | Serves the frontend page |
| `GET` | `/api/health` | Checks the server, ffmpeg, yt-dlp version |
| `POST` | `/api/jobs` | Start a job: `{ "urls": [...], "format": "mp4"\|"mp3", "quality": "best"\|"1080"\|"720"\|"480"\|"360"\|"320"\|"192"\|"128" }` → `{ "job_id": "..." }` |
| `GET` | `/api/jobs/{job_id}` | Job status, per-item progress / errors |
| `GET` | `/api/jobs/{job_id}/files/{index}` | Download one finished file |
| `GET` | `/api/jobs/{job_id}/zip` | Download all finished files as a ZIP |

Jobs run in a background thread; the frontend polls `/api/jobs/{job_id}` every 0.8 seconds.

---

## 3. Publishing

### A. Frontend on Vercel (or Netlify / Cloudflare Pages / GitHub Pages)

> **Vercel hosts the frontend only.** The backend cannot run on Vercel serverless functions:
> yt-dlp + ffmpeg downloads take too long, background jobs don't survive between requests, and
> function responses are too small for video files. Deploy the backend on Render/Railway/VPS first
> (section B below), then connect the frontend to it.

1. Push the repo to GitHub.
2. In **Vercel**: **Add New → Project → Import** your repository.
3. Set **Root Directory** to `frontend` (Framework Preset: Other, no build command; `frontend/vercel.json` is already included and adds security headers, long caching for `/assets` and the `/favicon.ico` rewrite).
4. Deploy → you get a URL like `https://your-project.vercel.app`.
5. On the backend, set `ALLOWED_ORIGINS=https://your-project.vercel.app`.
6. Set `API_BASE` in `frontend/index.html` to your deployed backend URL.
7. Replace `https://linkgrab.example` with your Vercel URL in `frontend/index.html`, `frontend/robots.txt` and `frontend/sitemap.xml`, then run `python tools\make_og.py`.
8. Commit and push — Vercel redeploys automatically.

**Vercel CLI alternative** (no GitHub needed):

```powershell
npm install -g vercel
cd C:\Users\Talha\linkgrab\frontend
vercel        # first deploy (preview)
vercel --prod # production deploy
```

For **Netlify / Cloudflare Pages** you can also drag the `frontend` folder in manually after doing steps 5–7.

### B. Backend (needs a server that can run Python + ffmpeg)

Good options: **Render**, **Railway**, **Fly.io**, or any VPS. The included `Dockerfile` installs ffmpeg and yt-dlp for you.

**Render Blueprint (fastest):** the repo contains `render.yaml`. In Render choose **New → Blueprint**, pick the repository, and enter your Vercel URL when it asks for `ALLOWED_ORIGINS`. Render builds the `Dockerfile` and gives you `https://linkgrab-api.onrender.com`.

**Manual Render/Railway setup:**

1. Push this `linkgrab` folder to a GitHub repository.
2. On Render/Railway: **New → Web Service / Deploy from repo**.
3. Choose **Docker** as the environment (it finds the `Dockerfile`).
4. Add environment variables `ALLOWED_ORIGINS` = your Vercel URL (e.g. `https://linkgrab.vercel.app`) and `TRUST_PROXY=1` (so rate limiting sees real client IPs). The Blueprint in `render.yaml` already sets `TRUST_PROXY` and sensible limits.
5. Deploy. The backend URL will look like `https://linkgrab-api.onrender.com` (health check: `/api/health`).
6. Put that URL into `API_BASE` in `frontend/index.html` and redeploy the frontend.

On a VPS with Docker:

```bash
docker build -t linkgrab .
docker run -d -p 8000:8000 -e ALLOWED_ORIGINS="https://your-site.netlify.app" linkgrab
```

> Free hosting tiers often sleep, time out, or have small disks — fine for trying it out,
> but bulk MP3 conversion is more reliable locally or on a small VPS.

---

## 4. Good to know

- **Themes:** use the sun/moon button in the header to switch between the dark and light glass themes. Your choice is saved in the browser (`localStorage`).
- **Playlists:** a playlist link downloads only the first video. Paste individual video links for bulk jobs (up to 25 links per job).
- **Temporary files:** downloads are kept in the system temp folder (`linkgrab_jobs`) and cleaned up after 2 hours; a server restart clears them.
- **ffmpeg is required** for MP3 conversion and for merging high-quality video + audio. Without it the UI shows a warning and MP4 falls back to a single pre-merged stream.
- **No login/private videos:** only public links work.
- **Platforms change:** run `pip install -U yt-dlp` if a site stops working — yt-dlp updates frequently.
- **Basic safety:** only public `http(s)` URLs are accepted (localhost/private network addresses are blocked), filenames are sanitized, and job creation is rate-limited (see section 7).
- **Legal:** respect copyright and each site's terms of service.

---

## 5. SEO setup (YouTube-focused)

The page is optimised to rank for searches like *"YouTube video downloader"*, *"YouTube to MP3"* and *"bulk video downloader"*:

- **Title & meta description** with the main keywords, plus `robots` (`index, follow, max-image-preview:large`)
- **Semantic HTML:** one `H1` ("YouTube Video & MP3 Downloader"), logical `H2`/`H3`/`H4` outline, `<header>`, `<main>`, `<article>`, `<nav>`, `<details>` FAQ
- **Real on-page content** below the tool: keyword-rich intro, 4-step how-to, feature cards and a 6-question FAQ (Google rewards content that matches the queries — not just meta tags)
- **Structured data (JSON-LD):** `WebSite`, `WebApplication`, `HowTo` and `FAQPage` (eligible for rich results)
- **Social previews:** Open Graph + Twitter/X `summary_large_image` cards, with a generated 1200×630 image at `frontend/assets/og-image.png`
- **Favicons:** SVG, ICO and Apple touch icon
- **`/robots.txt`** (API is disallowed) and **`/sitemap.xml`** — served by the backend along with `/assets/*`
- **Disclaimer:** clearly states the site is not affiliated with YouTube/Google and tells users to download only content they have permission to save
- **Verified with Lighthouse:** SEO 100, Best Practices 100, Accessibility 100 in both dark and light themes

### Before you publish — replace the placeholder domain

The placeholder `https://linkgrab.example` is used in three places. Replace it with your real domain (e.g. `https://linkgrab.com`) before going live:

1. `frontend/index.html` — canonical, `og:url`, `og:image`, `twitter:image` and the JSON-LD URLs
2. `frontend/robots.txt` — the `Sitemap:` line
3. `frontend/sitemap.xml` — the `<loc>` value (and update `<lastmod>`)

Then refresh the social image so it shows your real domain:

```powershell
pip install pillow
python tools\make_og.py
```

### After deploying

1. Verify the site in **Google Search Console** (and **Bing Webmaster Tools**), then submit `https://your-domain.com/sitemap.xml`.
2. Test the rich results with Google's **Rich Results Test** and the share preview with the **Facebook Sharing Debugger** / X card validator.
3. SEO is a long game: a real custom domain, HTTPS, fast loading, a few genuine backlinks and useful content updates matter far more than repeating keywords.
4. Don't stuff keywords, buy links or use YouTube's logo as your own branding. Keeping "YouTube" in descriptive text with a clear "not affiliated" disclaimer is the safe approach.
5. Localhost is not indexed — rankings only start once the site is live on a public domain.

---

## 6. Save your work (backup + GitHub)

Your whole project is the `linkgrab` folder — everything lives there (no database, no external state).

### Local backup

A ZIP snapshot is saved next to the project (e.g. `C:\Users\Talha\linkgrab-backup-2026-12-23.zip`).
Create a fresh one any time after a Git commit:

```powershell
cd C:\Users\Talha\linkgrab
git archive --format=zip -o ..\linkgrab-backup.zip HEAD
```

### Push to GitHub (private repo recommended)

The folder is already a Git repository with a first commit. To publish it:

1. Set your Git identity (once per PC):
   ```powershell
   git config --global user.name "Your Name"
   git config --global user.email "you@example.com"
   ```
2. Create an empty **private** repository on github.com (no README, no .gitignore).
3. Connect and push:
   ```powershell
   cd C:\Users\Talha\linkgrab
   git remote add origin https://github.com/YOUR-USERNAME/linkgrab.git
   git push -u origin main
   ```
4. After any future edits:
   ```powershell
   git add -A
   git commit -m "describe your change"
   git push
   ```

`.gitignore` already keeps `__pycache__`, `.env`, logs and editor files out of Git. **Never commit real secrets or cookies** — if you ever add an `.env`, it stays local.

### Backup habits

- Push to GitHub after every working change
- Keep one ZIP copy on a USB drive or cloud drive (OneDrive, Google Drive)
- The folder is portable: copy it to any PC with Python + ffmpeg and run `run.bat`

---

## 7. Security checklist (before going public)

Already built in:

- **CORS allowlist** — `ALLOWED_ORIGINS` (comma-separated exact origins) plus optional `ALLOWED_ORIGIN_REGEX` for Vercel preview URLs; methods are limited to `GET, POST, OPTIONS` and headers to `Content-Type`
- **Per-IP rate limit** — max new jobs per IP per window (`10` per 10 min by default, `5` per 10 min in `render.yaml`); extra requests get HTTP `429` with a `Retry-After` header and a friendly message in the UI
- **Concurrency caps** — max jobs running at once per IP (`2`) and on the whole server (`6`; `render.yaml` uses `2` / `3`) so one user can't fill the disk or CPU
- **Request + input limits** — POST bodies over 64 KB are rejected (`413`), max 25 URLs per job, max URL length 2048, quality/format validated against an allowlist
- **SSRF guard** — only public `http(s)` URLs are accepted; localhost, private, link-local, multicast and reserved IPs are blocked; filenames are sanitized
- **API docs disabled** — `/docs`, `/redoc` and `/openapi.json` are off unless `ENABLE_DOCS=1`
- **Safe headers** — `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer` on backend responses; Vercel adds its headers on the frontend
- **Temp file hygiene** — old jobs are deleted after 2 hours; a server restart clears the temp folder
- **No secrets in the project** — no API keys or credentials anywhere

### Backend environment variables

| Variable | Default | What it does |
| --- | --- | --- |
| `ALLOWED_ORIGINS` | `*` | Comma-separated frontend origins allowed by CORS. **Set to your Vercel URL in production** (e.g. `https://linkgrab.vercel.app`), no trailing slash. |
| `ALLOWED_ORIGIN_REGEX` | empty | Optional regex for extra origins, e.g. `^https://linkgrab-.*\.vercel\.app$` for previews. |
| `TRUST_PROXY` | `0` | Set `1` behind Render/Railway/Fly/nginx so limits use the real client IP from `X-Forwarded-For`. `render.yaml` sets it. |
| `RATE_LIMIT_JOBS` | `10` | New jobs allowed per IP per window. |
| `RATE_LIMIT_WINDOW_SECONDS` | `600` | Rate-limit window length. |
| `MAX_ACTIVE_JOBS_PER_IP` | `2` | Jobs one IP can run at the same time. |
| `MAX_ACTIVE_JOBS` | `6` | Jobs the whole server can run at the same time. |
| `MAX_JOB_BODY_BYTES` | `65536` | Largest accepted `POST /api/jobs` body. |
| `ENABLE_DOCS` | `0` | Set `1` to re-enable `/docs` for local debugging. |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Local bind address. Docker overrides host to `0.0.0.0` and uses the host's `PORT`. |

`.env.example` lists all of them. Limits are stored **in memory per backend instance**; if you run several instances behind a load balancer, put Cloudflare in front or use a shared store (Redis) for global limits.

Do this when deploying:

1. **Lock CORS** — on Render set `ALLOWED_ORIGINS=https://your-project.vercel.app` (and `TRUST_PROXY=1`, already in `render.yaml`). Never leave `ALLOWED_ORIGINS=*` on a public server.
2. **Use HTTPS** — Vercel and Render provide it automatically; never run a public downloader over plain HTTP.
3. **Keep secrets out of Git** — use the hosting provider's "Environment Variables" panel instead of files; `.env` is in `.gitignore`.
4. **Update yt-dlp regularly** — `pip install -U yt-dlp` (or rebuild the Docker image). Old versions break and may have vulnerabilities.
5. **Watch disk & logs** — free hosting tiers sleep or run out of space; check the dashboard. The free Render disk is small, so bulk jobs with large videos can fail there.
6. **Expect YouTube bot checks on cloud IPs** — datacenter IPs (Render/Railway/VPS) are often asked to "sign in to confirm you're not a bot", so some YouTube downloads that work locally may fail on hosting; TikTok/Instagram/Facebook may also demand login for some posts.
7. **Keep it private at first** — share the link with friends only while you test which platforms work.
8. **Respect the law & hosting terms** — downloader apps attract DMCA/abuse reports. Keep the disclaimer, don't use YouTube branding as your own, and follow your host's terms.
9. **Redirect safety** — the SSRF check validates the pasted URL, not every redirect followed by yt-dlp. Don't run this on a host with access to sensitive internal services or cloud metadata.
10. **Do not add "cookies" uploads casually** — users' session cookies are sensitive. If you add cookie support, keep them server-side only, never in Git, and never expose them via the API.
