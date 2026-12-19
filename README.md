# My Agent — ফ্রি পার্সোনাল AI অ্যাসিস্ট্যান্ট / Free Personal AI Assistant

একটা সম্পূর্ণ ফ্রি, নিজের সার্ভারে চলা AI চ্যাটবট + automation প্যানেল। কোনো মাসিক খরচ নেই — AI আসে ফ্রি API (Groq / Gemini) থেকে, কোড চলে আপনার নিজের shared hosting (cPanel) বা যেকোনো Python সার্ভারে। শুধু Python standard library ব্যবহার করা হয়েছে, কোনো `pip install` লাগে না।

A completely free, self-hosted AI chatbot + automation panel. No monthly cost — AI comes from free APIs (Groq / Gemini), the code runs on your own shared hosting (cPanel) or any Python server. Pure Python standard library, no `pip install` needed.

---

## ✨ ফিচার / Features

### চ্যাটবট / Chatbot
- বাংলা ও English — যে ভাষায় মেসেজ দেবেন, সেই ভাষায় উত্তর / Replies in the language you write
- Modern dark navy + gold ডিজাইন, chat bubble, quick-chip বাটন (হুক / টাইটেল / ক্যাপশন)
- Enter বা বাটন — দুটোতেই মেসেজ পাঠানো যায়
- **বাংলা / English UI toggle** — পুরো ইন্টারফেস দুই ভাষায়, পছন্দ মনে থাকে

### Automation প্যানেল / Automation Panel (`/panel`)
- **To-do list** — কাজ যোগ করা, done চেক, মুছে ফেলা, প্রতিদিনের digest
- **প্রতিদিনের কনটেন্ট** — নির্দিষ্ট সময়ে হুক/টাইটেল/ক্যাপশন বানিয়ে জমা রাখে
- **Job search** — কীওয়ার্ড অনুযায়ী প্রতিদিন public job API (Remotive, Arbeitnow, RemoteOK) থেকে চাকরি খুঁজে আনে, duplicate বাদ দিয়ে
- **Results inbox** — সব automation-এর ফলাফল timestamp-সহ জমা থাকে
- **Approval queue** — email পাঠানোর আগে আপনার approval লাগে, নিজে থেকে কিছু পাঠায় না

### CV + Job Apply
- CV upload (PDF / DOCX / TXT) বা paste করা যায়
- নির্দিষ্ট job অনুযায়ী CV সাজানোর পরামর্শ + cover letter লিখে দেয় (job-এর ভাষায়)
- Job-এ email থাকলে apply-এর email খসড়া করে approval queue-তে রাখে — **আপনি Approve ক্লিক করলেই** পাঠায় (Gmail সংযোগ থাকলে Gmail দিয়ে, নয়তো SMTP দিয়ে)

### Google Calendar + Gmail (ঐচ্ছিক / Optional)
- Upcoming meeting দেখা, নতুন meeting সেট করা
- Inbox-এর সারসংক্ষেপ, উত্তরের খসড়া তৈরি — approval ছাড়া পাঠায় না

### Messenger (ঐচ্ছিক / Optional)
- Facebook Page-এর Messenger-এ মেসেজ দিলে chatbot উত্তর দেয়, ২৪ ঘণ্টা
- অফিসিয়াল Meta Messenger Platform webhook — মেসেজ সংখ্যার কোনো সীমা নেই

### AI Provider
- **Groq** (ফ্রি) প্রধান অথবা **Gemini** (ফ্রি) প্রধান + Groq fallback — একটার কোটা শেষ হলে অন্যটায় চলে যায়

---

## 📸 স্ক্রিনশট / Screenshots

> নিজের deployment-এর স্ক্রিনশট এখানে যোগ করুন। / Add screenshots of your own deployment here.
>
> - Chat page: dark navy background, gold chat bubbles, quick chips, EN/বাংলা toggle top-right
> - Panel: card grid — To-do, Daily content, Job search, CV upload, Results, Approval, Google, Messenger

---

## 🚀 Quick Start (লোকাল / Local)

```bash
git clone <your-repo-url>
cd agent-github-repo
export GROQ_API_KEY="your-free-groq-key"   # console.groq.com থেকে ফ্রি
python3 app.py
# ব্রাউজারে খুলুন: http://localhost:8000  (PORT env দিয়ে বদলানো যায়)
```

ফ্রি API key:
- **Groq:** https://console.groq.com → API Keys → Create
- **Gemini:** https://aistudio.google.com/apikey → Create API key

দুটোই ফ্রি। যেকোনো একটা থাকলেই চলবে, দুটো থাকলে fallback সুবিধা পাবেন।

---

## 🌐 cPanel-এ Deploy / Deploy on cPanel (Shared Hosting)

1. cPanel → **Setup Python App** → Create Application
   - Python version: 3.11–3.13
   - Application root: `agent_app` (বা পছন্দের নাম)
   - Application URL: আপনার subdomain (যেমন `agent.yourdomain.com`)
   - Application startup file: `app.py`
   - Application entry point: `application`
2. File Manager দিয়ে এই repo-র ফাইলগুলো (`app.py`, `passenger_wsgi.py`) application root-এ upload করুন
3. Setup Python App-এ **Environment variables** যোগ করুন (নিচের টেবিল দেখুন) — অন্তত `GROQ_API_KEY` আর `AUTOMATION_TOKEN`
4. **Restart** করুন
5. ব্রাউজারে subdomain খুলে টেস্ট করুন; প্যানেল পাবেন `/panel` ঠিকানায়

> নোট: কিছু hosting-এ `passenger_wsgi.py` নামের সংঘর্ষ হতে পারে — সেক্ষেত্রে startup file হিসেবে `app.py` ব্যবহার করুন (উপরে যেমন বলা হয়েছে)।

---

## ⚙️ Environment Variables

| Variable | আবশ্যক? | বিবরণ / Description |
|---|---|---|
| `GROQ_API_KEY` | অন্তত একটি AI key | Groq ফ্রি API key (console.groq.com) |
| `GEMINI_API_KEY` | ঐচ্ছিক | Gemini ফ্রি API key — থাকলে প্রধান, Groq fallback |
| `GROQ_MODEL` | ঐচ্ছিক | Groq model নাম (default কোডে দেওয়া আছে) |
| `AUTOMATION_TOKEN` | হ্যাঁ (automation-এর জন্য) | `/run-automations` endpoint-এর গোপন token — লম্বা random লেখা দিন |
| `AGENT_TOKEN` | **জোরালোভাবে সুপারিশ করা** | প্যানেলের পাসওয়ার্ড — সেট না করলে যে কেউ panel খুলতে পারবে; public deployment-এ অবশ্যই সেট করুন |
| `MESSENGER_PAGE_TOKEN` | Messenger-এর জন্য | Facebook Page access token |
| `MESSENGER_VERIFY_TOKEN` | Messenger-এর জন্য | Webhook verify token (নিজে বানানো যেকোনো গোপন লেখা) |
| `GOOGLE_CLIENT_ID` | Google-এর জন্য | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google-এর জন্য | Google OAuth client secret |
| `GOOGLE_REDIRECT_URI` | ঐচ্ছিক | OAuth callback URL (default: আপনার ডোমেইন থেকে তৈরি হয়) |
| `SMTP_HOST` / `SMTP_PORT` | ঐচ্ছিক | Email পাঠানোর SMTP সার্ভার (Gmail না থাকলে) |
| `SMTP_USER` / `SMTP_PASS` | ঐচ্ছিক | SMTP লগইন (app password ব্যবহার করুন) |
| `SMTP_FROM` | ঐচ্ছিক | প্রেরকের email ঠিকানা |
| `PORT` | ঐচ্ছিক | লোকাল রানের port (default 8000) |
| `AGENT_DB` | ঐচ্ছিক | SQLite ডাটাবেসের পথ (default `agent.db`) |

`.env.example` ফাইলে সব নাম দেওয়া আছে — কপি করে নিজের মান বসান, কিন্তু **আসল key কখনো GitHub-এ commit করবেন না**।

---

## ⏰ Cron Setup (Automation চালু রাখতে)

cPanel → **Cron Jobs** → প্রতি ১৫ মিনিটে:

```
curl -s "https://agent.yourdomain.com/run-automations?token=YOUR_AUTOMATION_TOKEN"
```

Minute: `*/15`, বাকি সব `*`। সিস্টেম নিজে চেক করবে কোন কাজের সময় হয়েছে — প্রতিটা কাজ দিনে একবার চলবে।

---

## 💬 Messenger Setup

1. https://developers.facebook.com → My Apps → Create App (Business/Other) → Messenger product যোগ করুন
2. আপনার Facebook Page connect করে **Page access token** তৈরি করুন
3. Webhook সেট করুন:
   - Callback URL: `https://agent.yourdomain.com/webhook/messenger`
   - Verify token: নিজে বানানো গোপন লেখা (একই লেখা `MESSENGER_VERIFY_TOKEN`-এ বসাবেন)
   - Subscribe: `messages`, `messaging_postbacks`
4. cPanel-এ `MESSENGER_PAGE_TOKEN` ও `MESSENGER_VERIFY_TOKEN` বসিয়ে Restart করুন
5. Page-এ মেসেজ পাঠিয়ে টেস্ট করুন

> নোট: App development mode-এ থাকলে শুধু app-এর admin/tester-রা bot-এর উত্তর পাবেন। সবার জন্য চালু করতে Meta app review লাগবে। Messenger-এ মেসেজ সংখ্যার সীমা নেই; শুধু ২৪ ঘণ্টার reply window নিয়ম আছে।

---

## 📅 Google Calendar + Gmail Setup

1. https://console.cloud.google.com → নতুন project → **Google Calendar API** ও **Gmail API** enable করুন
2. OAuth consent screen সেট করুন (External, নিজের email test user হিসেবে যোগ করুন)
3. Credentials → OAuth client ID (Web application) → Authorized redirect URI:
   `https://agent.yourdomain.com/google/callback`
4. `GOOGLE_CLIENT_ID` ও `GOOGLE_CLIENT_SECRET` cPanel-এ বসিয়ে Restart করুন
5. প্যানেলের Google সেকশন থেকে **Connect** বাটনে ক্লিক করে অনুমতি দিন

Scopes: Calendar (meeting দেখা/তৈরি), Gmail readonly (inbox পড়া), Gmail send (শুধু আপনার approval-এর পর)।

---

## 📄 CV / Job Apply Flow

1. প্যানেলে CV upload করুন (PDF/DOCX/TXT) বা লেখা paste করুন
2. Job search চালু করুন কীওয়ার্ড দিয়ে — ফলাফল Results inbox-এ আসবে
3. পছন্দের job-এ **"CV সাজাও + Cover letter"** ক্লিক করুন
4. Cover letter ও CV পরামর্শ তৈরি হবে; job-এ email থাকলে apply email-এর খসড়া **Approval queue**-তে যাবে
5. খসড়া দেখে **Approve** করলেই email পাঠানো হবে — approval ছাড়া কখনো পাঠায় না

---

## 🔒 Security Notes / নিরাপত্তা

- **API key, token, পাসওয়ার্ড কখনো repo-তে commit করবেন না** — শুধু সার্ভারের environment variable-এ রাখুন
- `.gitignore`-এ `.env` ও `agent.db` দেওয়া আছে, তবু commit-এর আগে চেক করুন
- **Panel password-protected রাখুন:** `AGENT_TOKEN` সেট করুন — না করলে panel-এর লিংক জানলেই যে কেউ to-do, CV, results ও approval queue দেখতে পারবে। Panel-এর live link কখনো public post-এ শেয়ার করবেন না
- `AUTOMATION_TOKEN` লম্বা ও random রাখুন
- Email সবসময় approval-এর পর পাঠায় — auto-send নেই
- CV ও to-do ডাটা আপনার নিজের সার্ভারের SQLite-এ থাকে, বাইরে যায় না (শুধু AI উত্তরের জন্য লেখা API-তে যায়)

---

## 🛠️ Tech

- Python 3.11+ standard library only — কোনো dependency নেই
- SQLite ডাটাবেস (`agent.db`, নিজে থেকে তৈরি হয়)
- WSGI app — cPanel Passenger, gunicorn, বা সরাসরি `python3 app.py`

## 📜 License

MIT — ফ্রি ব্যবহার, বদল ও বিতরণ করা যাবে। বিস্তারিত `LICENSE` ফাইলে।

---

## 📬 Contact / যোগাযোগ

- **GitHub repo:** https://github.com/mukul531410/bangla-ai-agent — কোড নিন, issue খুলুন, আর ভালো লাগলে ⭐ Star দিন / Get the code, open an issue, and please ⭐ Star the repo if you find it useful
- **Live demo chatbot / লাইভ ডেমো চ্যাটবট:** https://agent.wpserviceshub.com/ — নিজে চেষ্টা করে দেখুন / Try the chatbot live

> 🔒 Automation panel-এর live link নিরাপত্তার কারণে public করা হয়নি — panel password-protected (`AGENT_TOKEN`)। নিজের deployment-এ অবশ্যই `AGENT_TOKEN` সেট করে panel-এ পাসওয়ার্ড বসান, যাতে শুধু আপনিই ঢুকতে পারেন। / The live automation panel link is not public for security — the panel is password-protected (`AGENT_TOKEN`). On your own deployment, always set `AGENT_TOKEN` so only you can open the panel.

প্রশ্ন, সমস্যা বা নতুন feature-এর idea থাকলে GitHub repo-তে issue খুলুন। / For questions, problems, or feature ideas, please open an issue on the GitHub repo.
