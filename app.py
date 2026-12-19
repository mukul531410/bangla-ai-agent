"""Free Bangla agent v2 for shared cPanel hosting (stdlib only, no pip).

Chat + Automation panel + To-do + daily content/job search (cron) +
CV upload -> tailored CV suggestions + cover letter + approval-before-send
email apply + Google Calendar/Gmail (OAuth2) + Messenger webhook.

Env vars (cPanel > Setup Python App):
  GROQ_API_KEY / GEMINI_API_KEY   LLM (Gemini primary, Groq fallback)
  AUTOMATION_TOKEN                protects /run-automations (cron)
  AGENT_TOKEN                     optional panel/chat password token
  SMTP_HOST SMTP_PORT SMTP_USER SMTP_PASS SMTP_FROM   email apply sending
  GOOGLE_CLIENT_ID GOOGLE_CLIENT_SECRET GOOGLE_REDIRECT_URI
  MESSENGER_PAGE_TOKEN MESSENGER_VERIFY_TOKEN
  MOCK_LLM=1                      local testing without a key
"""
import base64, hashlib, hmac, html, io, json, os, re, smtplib, sqlite3
import time, urllib.parse, urllib.request, urllib.error, zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("AGENT_DB", os.path.join(BASE, "agent.db"))
DHAKA = timezone(timedelta(hours=6))

SYSTEM = (
    "তুমি একজন বাংলা কনটেন্ট সহকারী। ব্যবহারকারী Facebook/YouTube-এর জন্য "
    "কুরআন ও বিজ্ঞান, স্যাটায়ার আর faceless reel বানান। "
    "জবাব বাংলায়, ছোট ও কাজের দাও: হুক, টাইটেল, স্ক্রিপ্টের খসড়া, ক্যাপশন। "
    "কপিরাইটযুক্ত লেখা হুবহু দিও না; ধর্মীয় বিষয়ে সম্মানজনক ও সতর্ক থাকো, "
    "নিশ্চিত না হলে তা বলো। "
    "Reply style (very important): write like a friendly chat, natural Bangla, "
    "not overly formal. Use short paragraphs. For lists use simple numbered "
    "items (1. 2. 3.) or bullet points (-). Use **bold** only for headings "
    "or key titles. NEVER use markdown tables (no |---| rows), never use "
    "horizontal rules (---), never use blockquotes. Keep it clean and easy "
    "to read on a phone. If user writes English, reply in English with same style."
)

def strip_markdown(text):
    """Plain-text version for Messenger: remove markdown symbols/tables."""
    lines = []
    raw_lines = (text or "").splitlines()
    for idx, line in enumerate(raw_lines):
        s = line.strip()
        if re.fullmatch(r"\|?[\s:|-]+\|?", s) and "-" in s:
            continue  # table separator / horizontal rule
        if s.startswith("|") and s.endswith("|"):
            nxt = raw_lines[idx + 1].strip() if idx + 1 < len(raw_lines) else ""
            if re.fullmatch(r"\|?[\s:|-]+\|?", nxt) and "-" in nxt:
                continue  # table header row
            cells = [c.strip() for c in s.strip("|").split("|") if c.strip()]
            s = " — ".join(cells)
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"^>\s?", "", s)
        lines.append(s)
    out = "\n".join(lines)
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out)
    out = re.sub(r"(?<!\w)\*(.+?)\*(?!\w)", r"\1", out)
    out = out.replace("`", "")
    return re.sub(r"\n{3,}", "\n\n", out).strip()

# ---------------- LLM ----------------
def call_gemini(key, message, system=SYSTEM):
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"parts": [{"text": message}]}]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key,
                 "User-Agent": "Mozilla/5.0 agent"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    return data["candidates"][0]["content"]["parts"][0]["text"]

def call_groq(key, message, system=SYSTEM):
    url = "https://api.groq.com/openai/v1/chat/completions"
    body = {"model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b"),
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": message}]}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key,
                 "User-Agent": "Mozilla/5.0 agent"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    return data["choices"][0]["message"]["content"]

def answer(message, system=SYSTEM):
    if os.environ.get("MOCK_LLM"):
        return ("[MOCK উত্তর] তোমার বার্তা পেয়েছি: " + message[:120] +
                "\n\nহুক: ১৪৫০ বছরেও বদলায়নি! (mock cover letter / content)")
    g, q = os.environ.get("GEMINI_API_KEY"), os.environ.get("GROQ_API_KEY")
    if g:
        try:
            return call_gemini(g, message, system)
        except Exception:
            if not q:
                raise
    if q:
        return call_groq(q, message, system)
    return "API key বসানো হয়নি — cPanel-এ GEMINI_API_KEY বা GROQ_API_KEY environment variable যোগ করো।"

# ---------------- DB ----------------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS todos(id INTEGER PRIMARY KEY, text TEXT,
        done INTEGER DEFAULT 0, created TEXT);
    CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS results(id INTEGER PRIMARY KEY, kind TEXT,
        title TEXT, body TEXT, meta TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS cv(id INTEGER PRIMARY KEY CHECK(id=1),
        filename TEXT, text TEXT, updated TEXT);
    CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, kind TEXT,
        title TEXT, to_addr TEXT, subject TEXT, body TEXT, meta TEXT,
        status TEXT DEFAULT 'pending', created TEXT);
    CREATE TABLE IF NOT EXISTS google(id INTEGER PRIMARY KEY CHECK(id=1),
        refresh_token TEXT, access_token TEXT, expiry INTEGER);
    """)
    return conn

def now_str():
    return datetime.now(DHAKA).strftime("%Y-%m-%d %H:%M")

def cfg_get(conn, key, default=""):
    row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default

def cfg_set(conn, key, value):
    conn.execute("INSERT INTO config(key,value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

def add_result(conn, kind, title, body, meta=None):
    cur = conn.execute("INSERT INTO results(kind,title,body,meta,created) VALUES(?,?,?,?,?)",
                       (kind, title, body, json.dumps(meta or {}, ensure_ascii=False), now_str()))
    return cur.lastrowid

# ---------------- CV text extraction ----------------
def extract_cv(filename, data):
    name = filename.lower()
    if name.endswith(".txt"):
        return data.decode("utf-8", "ignore")
    if name.endswith(".docx"):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>", "\n", xml)
            return html.unescape(re.sub(r"<[^>]+>", "", xml)).strip()
        except Exception as e:
            return f"[DOCX পড়া যায়নি: {e}]"
    if name.endswith(".pdf"):
        # best-effort: pull text-showing strings from uncompressed streams
        texts = []
        for m in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*Tj", data):
            s = m.group(0)[1:m.group(0).rfind(b")")]
            texts.append(s.decode("latin-1", "ignore"))
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
            try:
                import zlib
                dec = zlib.decompress(m.group(1))
                for t in re.finditer(rb"\((?:[^()\\]|\\.)*\)\s*Tj", dec):
                    s = t.group(0)[1:t.group(0).rfind(b")")]
                    texts.append(s.decode("latin-1", "ignore"))
            except Exception:
                pass
        out = "\n".join(texts).strip()
        return out or "[PDF থেকে লেখা বের করা যায়নি — TXT বা DOCX আপলোড করো, অথবা CV-র লেখা paste করো]"
    return data.decode("utf-8", "ignore")

def parse_multipart(environ):
    ctype = environ.get("CONTENT_TYPE", "")
    m = re.search(r"boundary=(.+)$", ctype)
    if not m:
        return {}, {}
    boundary = m.group(1).strip().strip('"').encode()
    n = int(environ.get("CONTENT_LENGTH") or 0)
    raw = environ["wsgi.input"].read(n)
    fields, files = {}, {}
    for part in raw.split(b"--" + boundary):
        if b"\r\n\r\n" not in part:
            continue
        head, body = part.split(b"\r\n\r\n", 1)
        body = body.rstrip(b"\r\n-")
        disp = head.decode("utf-8", "ignore")
        name_m = re.search(r'name="([^"]+)"', disp)
        if not name_m:
            continue
        file_m = re.search(r'filename="([^"]*)"', disp)
        if file_m and file_m.group(1):
            files[name_m.group(1)] = (file_m.group(1), body)
        else:
            fields[name_m.group(1)] = body.decode("utf-8", "ignore")
    return fields, files

# ---------------- Job search (public APIs) ----------------
def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 agent"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def search_jobs(keywords, platforms):
    kws = [k.strip().lower() for k in re.split(r"[,;]", keywords) if k.strip()]
    jobs, errors = [], []
    def match(text):
        t = (text or "").lower()
        return not kws or any(k in t for k in kws)
    if "remotive" in platforms:
        try:
            for j in fetch_json("https://remotive.com/api/remote-jobs?limit=50").get("jobs", []):
                blob = j.get("title", "") + " " + j.get("description", "")
                if match(blob):
                    jobs.append({"title": j.get("title"), "company": j.get("company_name"),
                                 "url": j.get("url"), "desc": re.sub(r"<[^>]+>", " ", j.get("description", ""))[:1500],
                                 "source": "Remotive"})
        except Exception as e:
            errors.append(f"Remotive: {e}")
    if "arbeitnow" in platforms:
        try:
            for j in fetch_json("https://www.arbeitnow.com/api/job-board-api").get("data", []):
                blob = j.get("title", "") + " " + j.get("description", "")
                if match(blob):
                    jobs.append({"title": j.get("title"), "company": j.get("company_name"),
                                 "url": j.get("url"), "desc": re.sub(r"<[^>]+>", " ", j.get("description", ""))[:1500],
                                 "source": "Arbeitnow"})
        except Exception as e:
            errors.append(f"Arbeitnow: {e}")
    if "remoteok" in platforms:
        try:
            data = fetch_json("https://remoteok.com/api")
            for j in data[1:] if isinstance(data, list) else []:
                blob = str(j.get("position", "")) + " " + str(j.get("description", ""))
                if match(blob):
                    jobs.append({"title": j.get("position"), "company": j.get("company"),
                                 "url": j.get("url"), "desc": re.sub(r"<[^>]+>", " ", str(j.get("description", "")))[:1500],
                                 "source": "RemoteOK"})
        except Exception as e:
            errors.append(f"RemoteOK: {e}")
    for j in jobs:
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", j.get("desc", ""))
        j["email"] = m.group(0) if m else ""
    return jobs[:20], errors

# ---------------- Automations ----------------
def run_automations(force=False):
    conn = db()
    out = []
    today = datetime.now(DHAKA).strftime("%Y-%m-%d")
    hhmm = datetime.now(DHAKA).strftime("%H:%M")
    # daily content
    if cfg_get(conn, "content_enabled") == "1":
        due = hhmm >= (cfg_get(conn, "content_time", "09:00") or "09:00")
        if force or (due and cfg_get(conn, "content_last") != today):
            prompt = cfg_get(conn, "content_prompt") or "আজকের জন্য কুরআন ও বিজ্ঞান নিয়ে ৩টা ভাইরাল হুক আর টাইটেল দাও"
            try:
                reply = answer(prompt)
                add_result(conn, "content", "প্রতিদিনের কনটেন্ট " + today, reply)
                cfg_set(conn, "content_last", today)
                out.append("content: done")
            except Exception as e:
                out.append(f"content: error {e}")
    # job search
    if cfg_get(conn, "jobs_enabled") == "1":
        due = hhmm >= (cfg_get(conn, "jobs_time", "09:00") or "09:00")
        if force or (due and cfg_get(conn, "jobs_last") != today):
            kws = cfg_get(conn, "jobs_keywords")
            platforms = cfg_get(conn, "jobs_platforms", "remotive,arbeitnow,remoteok")
            jobs, errors = search_jobs(kws, platforms)
            seen = set()
            added = 0
            for row in conn.execute("SELECT meta FROM results WHERE kind='job'"):
                try:
                    seen.add(json.loads(row["meta"]).get("url"))
                except Exception:
                    pass
            for j in jobs:
                if j.get("url") in seen:
                    continue
                body = f"{j.get('company','')}\n{j.get('url','')}\n" + \
                       (f"Email: {j['email']}\n" if j.get("email") else "") + j.get("desc", "")
                add_result(conn, "job", f"{j.get('title','')} — {j.get('company','')} ({j.get('source','')})",
                           body, j)
                added += 1
            cfg_set(conn, "jobs_last", today)
            out.append(f"jobs: {added} new" + (f", errors: {errors}" if errors else ""))
    # todo digest
    if cfg_get(conn, "todo_digest") == "1" and (force or cfg_get(conn, "todo_last") != today):
        rows = conn.execute("SELECT text FROM todos WHERE done=0").fetchall()
        body = "\n".join("• " + r["text"] for r in rows) or "সব কাজ শেষ! 🎉"
        add_result(conn, "todo", "আজকের বাকি কাজ " + today, body)
        cfg_set(conn, "todo_last", today)
        out.append("todo digest: done")
    conn.commit(); conn.close()
    return out

# ---------------- Email sending ----------------
def send_smtp(to_addr, subject, body):
    host, user, pw = (os.environ.get("SMTP_HOST"), os.environ.get("SMTP_USER"),
                      os.environ.get("SMTP_PASS"))
    if not (host and user and pw):
        return False, "SMTP সেট করা নেই (SMTP_HOST/USER/PASS env var দাও)"
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM", user)
    msg["To"] = to_addr; msg["Subject"] = subject
    msg.set_content(body)
    port = int(os.environ.get("SMTP_PORT", "465"))
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=30) as s:
            s.login(user, pw); s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls(); s.login(user, pw); s.send_message(msg)
    return True, "পাঠানো হয়েছে"

# ---------------- Google OAuth / Calendar / Gmail ----------------
GOOGLE_SCOPES = ("https://www.googleapis.com/auth/calendar "
                 "https://www.googleapis.com/auth/gmail.readonly "
                 "https://www.googleapis.com/auth/gmail.send")

def google_configured():
    return bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"))

def google_redirect_uri(environ):
    if os.environ.get("GOOGLE_REDIRECT_URI"):
        return os.environ["GOOGLE_REDIRECT_URI"]
    return "https://" + environ.get("HTTP_HOST", "") + "/google/callback"

def google_token(conn):
    row = conn.execute("SELECT * FROM google WHERE id=1").fetchone()
    if not row or not row["refresh_token"]:
        return None
    if row["access_token"] and row["expiry"] and row["expiry"] > time.time() + 60:
        return row["access_token"]
    data = urllib.parse.urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": row["refresh_token"], "grant_type": "refresh_token"}).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as r:
        tok = json.load(r)
    conn.execute("UPDATE google SET access_token=?, expiry=? WHERE id=1",
                 (tok["access_token"], int(time.time()) + tok.get("expires_in", 3600)))
    conn.commit()
    return tok["access_token"]

def google_api(conn, method, url, body=None):
    token = google_token(conn)
    if not token:
        raise RuntimeError("Google সংযোগ নেই — প্যানেল থেকে Connect করো")
    req = urllib.request.Request(url, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}

def gmail_send(conn, to_addr, subject, body):
    raw = base64.urlsafe_b64encode(
        f"To: {to_addr}\r\nSubject: {subject}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{body}"
        .encode()).decode()
    google_api(conn, "POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
               {"raw": raw})
    return True, "Gmail দিয়ে পাঠানো হয়েছে"

# ---------------- Messenger webhook ----------------
def messenger_send(psid, text):
    token = os.environ.get("MESSENGER_PAGE_TOKEN")
    if not token:
        return False
    url = "https://graph.facebook.com/v19.0/me/messages?access_token=" + urllib.parse.quote(token)
    body = {"recipient": {"id": psid}, "message": {"text": strip_markdown(text)[:1900]}}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()
    return True

# ---------------- Pages ----------------
CHAT_PAGE = """<!doctype html><html lang=bn><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>আমার Agent</title>
<style>
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:'Noto Sans Bengali','Hind Siliguri',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
background:radial-gradient(1000px 500px at 80% -10%,#1d2f5e 0,transparent 60%),radial-gradient(800px 400px at 0 110%,#3a2c08 0,transparent 55%),#0b1226;
color:#eef1f8;min-height:100vh;line-height:1.6}
a{color:#e8c766;text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:10;backdrop-filter:blur(12px);background:rgba(11,18,38,.82);
border-bottom:1px solid rgba(212,175,55,.35);padding:14px 20px;display:flex;align-items:center;gap:14px;justify-content:space-between}
.logo{display:flex;align-items:center;gap:12px}
.logo .mark{width:42px;height:42px;border-radius:12px;background:linear-gradient(135deg,#f0d27a,#b8860b);
display:flex;align-items:center;justify-content:center;box-shadow:0 6px 18px rgba(212,175,55,.35);flex:none}
.logo h1{font-size:20px;margin:0;letter-spacing:.2px}.logo p{margin:0;font-size:12.5px;color:#a9b4d0}
.navbtn{background:rgba(212,175,55,.12);border:1px solid rgba(212,175,55,.5);color:#f0d27a;
padding:9px 16px;border-radius:999px;font-weight:600;font-size:14px;white-space:nowrap}
.navbtn:hover{background:rgba(212,175,55,.22);text-decoration:none}
.langbtn{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.25);color:#eef1f8;padding:8px 14px;border-radius:999px;font-weight:700;font-size:13.5px;cursor:pointer;box-shadow:none;margin:0}
.hdrright{display:flex;gap:10px;align-items:center}
.wrap{max-width:880px;margin:0 auto;padding:22px 16px 40px}
.card,section{background:linear-gradient(180deg,rgba(255,255,255,.055),rgba(255,255,255,.028));
border:1px solid rgba(255,255,255,.09);border-radius:18px;padding:20px;margin:0 0 18px;
box-shadow:0 10px 30px rgba(0,0,0,.35)}
section h3{margin:0 0 14px;font-size:17px;display:flex;align-items:center;gap:10px;color:#f5e3a8}
section h3 svg{flex:none}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.grid section{margin:0}
@media(max-width:720px){.grid{grid-template-columns:1fr}.logo p{display:none}}
input[type=text],input:not([type]),input[type=time],input[type=datetime-local],input[type=file],textarea{
width:100%;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.16);color:#eef1f8;
border-radius:12px;padding:11px 14px;font:inherit;font-size:15px;margin:6px 0;outline:none}
input:focus,textarea:focus{border-color:#d4af37;box-shadow:0 0 0 3px rgba(212,175,55,.22)}
input[type=file]{padding:9px}input[type=checkbox]{accent-color:#d4af37;width:17px;height:17px;vertical-align:-3px}
label{cursor:pointer}small{color:#a9b4d0}
button{background:linear-gradient(135deg,#f0d27a,#c9971c);color:#231a02;border:0;border-radius:12px;
padding:10px 18px;font:inherit;font-weight:700;font-size:14.5px;cursor:pointer;margin:6px 6px 6px 0;
box-shadow:0 6px 16px rgba(212,175,55,.28);transition:transform .12s,box-shadow .12s}
button:hover{transform:translateY(-1px);box-shadow:0 9px 20px rgba(212,175,55,.38)}
button:active{transform:translateY(0)}
button.ghost{background:rgba(255,255,255,.07);color:#eef1f8;border:1px solid rgba(255,255,255,.18);box-shadow:none}
button.danger{background:rgba(255,90,90,.14);color:#ff9c9c;border:1px solid rgba(255,90,90,.4);box-shadow:none;padding:6px 11px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.row>*{flex:1}.row>button{flex:none}
.empty{color:#8b97b8;text-align:center;padding:18px 10px;border:1.5px dashed rgba(255,255,255,.14);border-radius:14px;font-size:14.5px}
.item{background:rgba(255,255,255,.045);border:1px solid rgba(255,255,255,.09);border-radius:14px;padding:13px 15px;margin:10px 0}
.item.approval{border-color:rgba(212,175,55,.55);background:rgba(212,175,55,.06)}
.todo{display:flex;align-items:center;gap:10px;background:rgba(255,255,255,.045);
border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:9px 13px;margin:8px 0}
.todo label{flex:1}.todo s{color:#8b97b8}
#msg{color:#f0d27a;font-weight:600}
.actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 18px}
/* chat */
.chatwrap{max-width:760px;margin:0 auto;padding:20px 16px 130px}
#log{display:flex;flex-direction:column;gap:12px}
.bubble{max-width:82%;padding:12px 16px;border-radius:18px;line-height:1.65;word-wrap:break-word;
box-shadow:0 6px 18px rgba(0,0,0,.3);animation:pop .18s ease}
@keyframes pop{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.bubble.me{align-self:flex-end;background:linear-gradient(135deg,#f0d27a,#c9971c);color:#231a02;border-bottom-right-radius:6px}
.bubble.agent{align-self:flex-start;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.1);border-bottom-left-radius:6px}
.bubble .who{font-size:11.5px;font-weight:700;opacity:.65;display:block;margin-bottom:3px}
.bubble p{margin:0 0 8px}.bubble p:last-child{margin-bottom:0}
.bubble strong{color:#f5e3a8}.bubble.me strong{color:#231a02}
.bubble ul,.bubble ol{margin:4px 0 10px;padding-left:22px}
.bubble li{margin:5px 0}
.bubble h4{margin:10px 0 6px;font-size:16px;color:#f5e3a8}
.bubble code{background:rgba(255,255,255,.12);padding:1px 6px;border-radius:6px;font-size:13.5px}
.welcome{text-align:center;padding:34px 18px;color:#a9b4d0}
.welcome h2{color:#f5e3a8;margin:0 0 8px;font-size:24px}
.chips{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin-top:16px}
.chip{background:rgba(212,175,55,.1);border:1px solid rgba(212,175,55,.45);color:#f0d27a;
border-radius:999px;padding:7px 14px;font-size:13.5px;cursor:pointer}
.chip:hover{background:rgba(212,175,55,.22)}
.composer{position:fixed;left:0;right:0;bottom:0;z-index:10;background:rgba(11,18,38,.88);backdrop-filter:blur(12px);
border-top:1px solid rgba(212,175,55,.3);padding:14px 16px}
.composer .inner{max-width:760px;margin:0 auto;display:flex;gap:10px}
.composer input{flex:1;margin:0;border-radius:999px;padding:13px 20px}
.composer button{margin:0;border-radius:999px;padding:13px 26px}
.typing{color:#a9b4d0;font-style:italic}
</style></head><body>
<header><div class="logo"><div class="mark"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#231a02" stroke-width="2" stroke-linecap="round"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M8 4h8"/><circle cx="9" cy="14" r="1" fill="#231a02"/><circle cx="15" cy="14" r="1" fill="#231a02"/></svg></div>
<div><h1 data-i18n=agentName>আমার বাংলা Agent</h1><p data-i18n=tagline>তোমার পার্সোনাল অ্যাসিস্ট্যান্ট — ২৪ ঘণ্টা চালু</p></div></div><div class="hdrright"><button class="langbtn" id=langbtn onclick=toggleLang()>EN</button><a class="navbtn" href="panel" data-i18n=panel>Automation প্যানেল</a></div></header>
<div class="chatwrap"><div id=log>
<div class="welcome" id=welcome><h2 data-i18n=welcomeH>আসসালামু আলাইকুম!</h2>
<p data-i18n=welcomeP>কী সাহায্য লাগবে বলো — হুক, টাইটেল, স্ক্রিপ্ট, ক্যাপশন, বা যেকোনো প্রশ্ন।</p>
<div class="chips">
<span class="chip" onclick="quick(this)" data-i18n=chip1>কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও</span>
<span class="chip" onclick="quick(this)" data-i18n=chip2>আজকের ভিডিওর টাইটেল সাজাও</span>
<span class="chip" onclick="quick(this)" data-i18n=chip3>একটা Facebook ক্যাপশন লেখো</span>
</div></div></div></div>
<div class="composer"><div class="inner">
<input id=m data-i18n-ph=phChat placeholder="লেখো… যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও" autocomplete=off>
<button onclick=send() data-i18n=send>পাঠাও</button></div></div>

<script>
const I18N={
bn:{title:'আমার Agent',panelTitle:'Automation প্যানেল',agentName:'আমার বাংলা Agent',tagline:'তোমার পার্সোনাল অ্যাসিস্ট্যান্ট — ২৪ ঘণ্টা চালু',panel:'Automation প্যানেল',backChat:'← চ্যাটে ফিরো',panelTag:'To-do · কনটেন্ট · Job · CV · Email — সব এক জায়গায়',welcomeH:'আসসালামু আলাইকুম!',welcomeP:'কী সাহায্য লাগবে বলো — হুক, টাইটেল, স্ক্রিপ্ট, ক্যাপশন, বা যেকোনো প্রশ্ন।',chip1:'কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও',chip2:'আজকের ভিডিওর টাইটেল সাজাও',chip3:'একটা Facebook ক্যাপশন লেখো',phChat:'লেখো… যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও',send:'পাঠাও',you:'তুমি',typing:'Agent লিখছে…',connErr:'সংযোগে সমস্যা হলো, আবার চেষ্টা করো।',
todoH:'To-do list',phTodo:'নতুন কাজ লেখো',add:'যোগ করো',todoDigest:'প্রতিদিন বাকি কাজের তালিকা বানাও',contentH:'প্রতিদিনের কনটেন্ট',on:'চালু',time:'সময়',phContent:'কী বানাবে? যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক',jobH:'Job search',phKeywords:'Keywords, কমা দিয়ে: video editor, content writer',cvH:'CV আপলোড',upload:'আপলোড',phCv:'অথবা CV-র লেখা এখানে paste করো',saveText:'লেখা সেভ করো',saveSettings:'সেটিং সেভ করো',runNow:'এখনই automation চালাও (টেস্ট)',resultsH:'ফলাফল (Results inbox)',approvalH:'Approval queue',approvalNote:'(তুমি approve না করলে কিছু পাঠানো হবে না)',googleH:'Google Calendar + Gmail',phMeet:'Meeting-এর নাম',setMeet:'Meeting সেট করো',inbox:'Inbox দেখো',messengerH:'Messenger সংযোগ',
emptyTodo:'কোনো কাজ নেই — উপরে নতুন কাজ যোগ করো',del:'মুছো',saved:'সেভ হয়েছে',nothingOn:'কিছু চালু নেই',emptyResults:'এখনো ফলাফল নেই — automation চালু করলেই এখানে জমা হবে',prepare:'CV সাজাও + Cover letter বানাও',making:'বানাচ্ছি…',ready:'তৈরি! Approval queue / ফলাফলে দেখো',emptyApproval:'Approval-এর জন্য কিছু নেই',approveSend:'Approve করে পাঠাও',cancel:'বাতিল',cvSaved:'CV সেভ হয়েছে',cvHas:'CV আছে: ',chars:' অক্ষর, ',cvNone:'CV এখনো দেওয়া হয়নি',googleOn:'Google সংযোগ আছে',googleConnect:'Google Connect করো',googleOff:'Google সেট করা নেই — README দেখে GOOGLE_CLIENT_ID/SECRET বসাও',noMeeting:'Meeting নেই',meetSet:'Meeting সেট হয়েছে',draftReply:'উত্তরের খসড়া বানাও',inboxEmpty:'Inbox খালি',draftQueued:'খসড়া approval queue-তে গেছে',msgrOn:'Messenger চালু আছে',msgrOff:'Messenger সেট করা নেই — README-র ধাপ অনুযায়ী Meta app বানিয়ে MESSENGER_PAGE_TOKEN বসাও। Webhook URL: '},
en:{title:'My Agent',panelTitle:'Automation Panel',agentName:'My Agent',tagline:'Your personal assistant — on 24 hours',panel:'Automation Panel',backChat:'← Back to chat',panelTag:'To-do · Content · Jobs · CV · Email — all in one place',welcomeH:'Assalamu Alaikum!',welcomeP:'Tell me what you need — hooks, titles, scripts, captions, or any question.',chip1:'Give me 3 hooks about Quran and science',chip2:'Suggest a title for the video',chip3:'Write a Facebook caption',phChat:'Type… e.g. Give me 3 hooks about Quran and science',send:'Send',you:'You',typing:'Agent is typing…',connErr:'Connection problem, please try again.',
todoH:'To-do list',phTodo:'Write a new task',add:'Add',todoDigest:'Make a daily list of pending tasks',contentH:'Daily content',on:'On',time:'Time',phContent:'What to create? e.g. 3 hooks about Quran and science',jobH:'Job search',phKeywords:'Keywords, comma separated: video editor, content writer',cvH:'Upload CV',upload:'Upload',phCv:'Or paste your CV text here',saveText:'Save text',saveSettings:'Save settings',runNow:'Run automation now (test)',resultsH:'Results inbox',approvalH:'Approval queue',approvalNote:'(nothing is sent without your approval)',googleH:'Google Calendar + Gmail',phMeet:'Meeting title',setMeet:'Set meeting',inbox:'View inbox',messengerH:'Messenger connection',
emptyTodo:'No tasks — add a new one above',del:'Delete',saved:'Saved',nothingOn:'Nothing is on',emptyResults:'No results yet — turn on automation and results will collect here',prepare:'Tailor CV + write cover letter',making:'Creating…',ready:'Done! Check approval queue / results',emptyApproval:'Nothing awaiting approval',approveSend:'Approve and send',cancel:'Cancel',cvSaved:'CV saved',cvHas:'CV on file: ',chars:' characters, ',cvNone:'No CV uploaded yet',googleOn:'Google connected',googleConnect:'Connect Google',googleOff:'Google not set up — see README and add GOOGLE_CLIENT_ID/SECRET',noMeeting:'No meetings',meetSet:'Meeting set',draftReply:'Draft a reply',inboxEmpty:'Inbox empty',draftQueued:'Draft added to approval queue',msgrOn:'Messenger is on',msgrOff:'Messenger not set up — follow README to create a Meta app and add MESSENGER_PAGE_TOKEN. Webhook URL: '}};
let LANG=localStorage.getItem('agent_lang')||((document.cookie.match(/agent_lang=(bn|en)/)||[])[1])||'bn';
function t(k){return (I18N[LANG]&&I18N[LANG][k])||I18N.bn[k]||k}
function applyLang(){document.documentElement.lang=LANG;
document.querySelectorAll('[data-i18n]').forEach(e=>{e.textContent=t(e.dataset.i18n)});
document.querySelectorAll('[data-i18n-ph]').forEach(e=>{e.placeholder=t(e.dataset.i18nPh)});
let b=document.getElementById('langbtn');if(b)b.textContent=LANG=='bn'?'EN':'বাংলা';
if(document.getElementById('log'))document.title=t('title');
if(document.getElementById('todos'))document.title=t('panelTitle');}
function toggleLang(){LANG=LANG=='bn'?'en':'bn';localStorage.setItem('agent_lang',LANG);
document.cookie='agent_lang='+LANG+';path=/;max-age=31536000';applyLang();
if(typeof loadTodos=='function'){loadTodos();loadResults();loadApprovals();loadCv();loadGoogle();loadMessenger();}}
document.addEventListener('DOMContentLoaded',applyLang);
</script>
<script>
function esc(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
function inline(s){return s.replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>')
.replace(/(^|[^*])\*([^*\\n]+)\*/g,'$1<em>$2</em>')
.replace(/`([^`]+)`/g,'<code>$1</code>')}
function md(src){
let lines=esc(src||'').split(/\\r?\\n/),html='',list=null,para=[];
function flushP(){if(para.length){html+='<p>'+para.map(inline).join('<br>')+'</p>';para=[]}}
function closeList(){if(list){html+='</'+list+'>';list=null}}
for(let i=0;i<lines.length;i++){let raw=lines[i],line=raw.trim();
if(!line){flushP();closeList();continue}
if(/^\|?[\s:|-]+\|?$/.test(line)&&line.includes('-'))continue;
if(/^---+$/.test(line))continue;
if(line.startsWith('|')&&line.endsWith('|')){
let nxt=(lines[i+1]||'').trim();
if(/^\|?[\s:|-]+\|?$/.test(nxt)&&nxt.includes('-'))continue;
let cells=line.replace(/^\||\|$/g,'').split('|').map(c=>c.trim()).filter(Boolean);
if(cells.length){flushP();if(list!=='ol'){closeList();html+='<ol>';list='ol'}
html+='<li>'+cells.map(inline).join(' — ')+'</li>'}continue}
let h=line.match(/^#{1,6}\s+(.*)/);
if(h){flushP();closeList();html+='<h4>'+inline(h[1])+'</h4>';continue}
let b=line.match(/^[-*•]\s+(.*)/);
if(b){flushP();if(list!=='ul'){closeList();html+='<ul>';list='ul'}
html+='<li>'+inline(b[1])+'</li>';continue}
let n=line.match(/^\d+[.)]\s+(.*)/);
if(n){flushP();if(list!=='ol'){closeList();html+='<ol>';list='ol'}
html+='<li>'+inline(n[1])+'</li>';continue}
closeList();para.push(line.replace(/^&gt;\s?/,''))}
flushP();closeList();return html}
function quick(el){document.getElementById('m').value=el.textContent;send()}
async function send(){let m=document.getElementById('m'),log=document.getElementById('log');
let v=m.value.trim();if(!v)return;let w=document.getElementById('welcome');if(w)w.remove();
log.innerHTML+='<div class="bubble me"><span class="who">'+t('you')+'</span>'+esc(v)+'</div>';m.value='';
log.innerHTML+='<div class="bubble agent typing" id=typing>'+t('typing')+'</div>';
window.scrollTo(0,document.body.scrollHeight);
try{let r=await fetch('chat',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({message:v})});let d=await r.json();
document.getElementById('typing').outerHTML='<div class="bubble agent"><span class="who">Agent</span>'+
md((d.reply||d.error)||'')+'</div>';}
catch(e){document.getElementById('typing').outerHTML='<div class="bubble agent">'+t('connErr')+'</div>';}
window.scrollTo(0,document.body.scrollHeight);}
document.getElementById('m').addEventListener('keydown',function(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}});
</script></body></html>"""

PANEL_PAGE = """<!doctype html><html lang=bn><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Automation প্যানেল</title>
<style>
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;font-family:'Noto Sans Bengali','Hind Siliguri',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
background:radial-gradient(1000px 500px at 80% -10%,#1d2f5e 0,transparent 60%),radial-gradient(800px 400px at 0 110%,#3a2c08 0,transparent 55%),#0b1226;
color:#eef1f8;min-height:100vh;line-height:1.6}
a{color:#e8c766;text-decoration:none}a:hover{text-decoration:underline}
header{position:sticky;top:0;z-index:10;backdrop-filter:blur(12px);background:rgba(11,18,38,.82);
border-bottom:1px solid rgba(212,175,55,.35);padding:14px 20px;display:flex;align-items:center;gap:14px;justify-content:space-between}
.logo{display:flex;align-items:center;gap:12px}
.logo .mark{width:42px;height:42px;border-radius:12px;background:linear-gradient(135deg,#f0d27a,#b8860b);
display:flex;align-items:center;justify-content:center;box-shadow:0 6px 18px rgba(212,175,55,.35);flex:none}
.logo h1{font-size:20px;margin:0;letter-spacing:.2px}.logo p{margin:0;font-size:12.5px;color:#a9b4d0}
.navbtn{background:rgba(212,175,55,.12);border:1px solid rgba(212,175,55,.5);color:#f0d27a;
padding:9px 16px;border-radius:999px;font-weight:600;font-size:14px;white-space:nowrap}
.navbtn:hover{background:rgba(212,175,55,.22);text-decoration:none}
.langbtn{background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.25);color:#eef1f8;padding:8px 14px;border-radius:999px;font-weight:700;font-size:13.5px;cursor:pointer;box-shadow:none;margin:0}
.hdrright{display:flex;gap:10px;align-items:center}
.wrap{max-width:880px;margin:0 auto;padding:22px 16px 40px}
.card,section{background:linear-gradient(180deg,rgba(255,255,255,.055),rgba(255,255,255,.028));
border:1px solid rgba(255,255,255,.09);border-radius:18px;padding:20px;margin:0 0 18px;
box-shadow:0 10px 30px rgba(0,0,0,.35)}
section h3{margin:0 0 14px;font-size:17px;display:flex;align-items:center;gap:10px;color:#f5e3a8}
section h3 svg{flex:none}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.grid section{margin:0}
@media(max-width:720px){.grid{grid-template-columns:1fr}.logo p{display:none}}
input[type=text],input:not([type]),input[type=time],input[type=datetime-local],input[type=file],textarea{
width:100%;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.16);color:#eef1f8;
border-radius:12px;padding:11px 14px;font:inherit;font-size:15px;margin:6px 0;outline:none}
input:focus,textarea:focus{border-color:#d4af37;box-shadow:0 0 0 3px rgba(212,175,55,.22)}
input[type=file]{padding:9px}input[type=checkbox]{accent-color:#d4af37;width:17px;height:17px;vertical-align:-3px}
label{cursor:pointer}small{color:#a9b4d0}
button{background:linear-gradient(135deg,#f0d27a,#c9971c);color:#231a02;border:0;border-radius:12px;
padding:10px 18px;font:inherit;font-weight:700;font-size:14.5px;cursor:pointer;margin:6px 6px 6px 0;
box-shadow:0 6px 16px rgba(212,175,55,.28);transition:transform .12s,box-shadow .12s}
button:hover{transform:translateY(-1px);box-shadow:0 9px 20px rgba(212,175,55,.38)}
button:active{transform:translateY(0)}
button.ghost{background:rgba(255,255,255,.07);color:#eef1f8;border:1px solid rgba(255,255,255,.18);box-shadow:none}
button.danger{background:rgba(255,90,90,.14);color:#ff9c9c;border:1px solid rgba(255,90,90,.4);box-shadow:none;padding:6px 11px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.row>*{flex:1}.row>button{flex:none}
.empty{color:#8b97b8;text-align:center;padding:18px 10px;border:1.5px dashed rgba(255,255,255,.14);border-radius:14px;font-size:14.5px}
.item{background:rgba(255,255,255,.045);border:1px solid rgba(255,255,255,.09);border-radius:14px;padding:13px 15px;margin:10px 0}
.item.approval{border-color:rgba(212,175,55,.55);background:rgba(212,175,55,.06)}
.todo{display:flex;align-items:center;gap:10px;background:rgba(255,255,255,.045);
border:1px solid rgba(255,255,255,.08);border-radius:12px;padding:9px 13px;margin:8px 0}
.todo label{flex:1}.todo s{color:#8b97b8}
#msg{color:#f0d27a;font-weight:600}
.actions{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin:4px 0 18px}
/* chat */
.chatwrap{max-width:760px;margin:0 auto;padding:20px 16px 130px}
#log{display:flex;flex-direction:column;gap:12px}
.bubble{max-width:82%;padding:12px 16px;border-radius:18px;line-height:1.65;word-wrap:break-word;
box-shadow:0 6px 18px rgba(0,0,0,.3);animation:pop .18s ease}
@keyframes pop{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.bubble.me{align-self:flex-end;background:linear-gradient(135deg,#f0d27a,#c9971c);color:#231a02;border-bottom-right-radius:6px}
.bubble.agent{align-self:flex-start;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.1);border-bottom-left-radius:6px}
.bubble .who{font-size:11.5px;font-weight:700;opacity:.65;display:block;margin-bottom:3px}
.welcome{text-align:center;padding:34px 18px;color:#a9b4d0}
.welcome h2{color:#f5e3a8;margin:0 0 8px;font-size:24px}
.chips{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin-top:16px}
.chip{background:rgba(212,175,55,.1);border:1px solid rgba(212,175,55,.45);color:#f0d27a;
border-radius:999px;padding:7px 14px;font-size:13.5px;cursor:pointer}
.chip:hover{background:rgba(212,175,55,.22)}
.composer{position:fixed;left:0;right:0;bottom:0;z-index:10;background:rgba(11,18,38,.88);backdrop-filter:blur(12px);
border-top:1px solid rgba(212,175,55,.3);padding:14px 16px}
.composer .inner{max-width:760px;margin:0 auto;display:flex;gap:10px}
.composer input{flex:1;margin:0;border-radius:999px;padding:13px 20px}
.composer button{margin:0;border-radius:999px;padding:13px 26px}
.typing{color:#a9b4d0;font-style:italic}
</style></head><body>
<header><div class="logo"><div class="mark"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#231a02" stroke-width="2" stroke-linecap="round"><rect x="4" y="8" width="16" height="12" rx="3"/><path d="M12 8V4M8 4h8"/><circle cx="9" cy="14" r="1" fill="#231a02"/><circle cx="15" cy="14" r="1" fill="#231a02"/></svg></div>
<div><h1 data-i18n=panelTitle>Automation প্যানেল</h1><p data-i18n=panelTag>To-do · কনটেন্ট · Job · CV · Email — সব এক জায়গায়</p></div></div><div class="hdrright"><button class="langbtn" id=langbtn onclick=toggleLang()>EN</button><a class="navbtn" href="./" data-i18n=backChat>← চ্যাটে ফিরো</a></div></header>
<div class="wrap">
<div class="grid">
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg> <span data-i18n=todoH>To-do list</span></h3><div id=todos></div>
<div class="row"><input id=todo data-i18n-ph=phTodo placeholder="নতুন কাজ লেখো"><button onclick=addTodo() data-i18n=add>যোগ করো</button></div>
<label><input type=checkbox id=todo_digest> <span data-i18n=todoDigest>প্রতিদিন বাকি কাজের তালিকা বানাও</span></label></section>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 9h5M2 15h5M17 9h5M17 15h5"/></svg> <span data-i18n=contentH>প্রতিদিনের কনটেন্ট</span></h3>
<div class="row"><label><input type=checkbox id=content_enabled> <span data-i18n=on>চালু</span></label>
<label><span data-i18n=time>সময়</span> <input type=time id=content_time value="09:00"></label></div>
<textarea id=content_prompt rows=2 data-i18n-ph=phContent placeholder="কী বানাবে? যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক"></textarea></section>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg> <span data-i18n=jobH>Job search</span></h3>
<div class="row"><label><input type=checkbox id=jobs_enabled> <span data-i18n=on>চালু</span></label>
<label><span data-i18n=time>সময়</span> <input type=time id=jobs_time value="09:00"></label></div>
<input id=jobs_keywords data-i18n-ph=phKeywords placeholder="Keywords, কমা দিয়ে: video editor, content writer">
<input id=jobs_platforms value="remotive,arbeitnow,remoteok"></section>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 13h6M9 17h6"/></svg> <span data-i18n=cvH>CV আপলোড</span></h3><div id=cvinfo></div>
<form id=cvform enctype="multipart/form-data"><div class="row">
<input type=file name=cv accept=".pdf,.docx,.txt"><button data-i18n=upload>আপলোড</button></div></form>
<textarea id=cvtext rows=3 data-i18n-ph=phCv placeholder="অথবা CV-র লেখা এখানে paste করো"></textarea>
<button class=ghost onclick=saveCvText() data-i18n=saveText>লেখা সেভ করো</button></section>
</div>
<div class="actions"><button onclick=saveConfig() data-i18n=saveSettings>সেটিং সেভ করো</button>
<button class=ghost onclick=runNow() data-i18n=runNow>এখনই automation চালাও (টেস্ট)</button> <span id=msg></span></div>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.7 4H7.3a2 2 0 0 0-1.8 1.1z"/></svg> <span data-i18n=resultsH>ফলাফল (Results inbox)</span></h3><div id=results></div></section>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-10 6L2 7"/></svg> <span data-i18n=approvalH>Approval queue</span> <small data-i18n=approvalNote>(তুমি approve না করলে কিছু পাঠানো হবে না)</small></h3><div id=approvals></div></section>
<div class="grid">
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg> <span data-i18n=googleH>Google Calendar + Gmail</span></h3><div id=google></div>
<input id=meet_title data-i18n-ph=phMeet placeholder="Meeting-এর নাম">
<div class="row"><input type=datetime-local id=meet_when><button onclick=addMeeting() data-i18n=setMeet>Meeting সেট করো</button></div>
<div id=meetings></div><button class=ghost onclick=loadInbox() data-i18n=inbox>Inbox দেখো</button><div id=inbox></div></section>
<section><h3><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#e8c766" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg> <span data-i18n=messengerH>Messenger সংযোগ</span></h3><div id=messenger></div></section>
</div></div>

<script>
const I18N={
bn:{title:'আমার Agent',panelTitle:'Automation প্যানেল',agentName:'আমার বাংলা Agent',tagline:'তোমার পার্সোনাল অ্যাসিস্ট্যান্ট — ২৪ ঘণ্টা চালু',panel:'Automation প্যানেল',backChat:'← চ্যাটে ফিরো',panelTag:'To-do · কনটেন্ট · Job · CV · Email — সব এক জায়গায়',welcomeH:'আসসালামু আলাইকুম!',welcomeP:'কী সাহায্য লাগবে বলো — হুক, টাইটেল, স্ক্রিপ্ট, ক্যাপশন, বা যেকোনো প্রশ্ন।',chip1:'কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও',chip2:'আজকের ভিডিওর টাইটেল সাজাও',chip3:'একটা Facebook ক্যাপশন লেখো',phChat:'লেখো… যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক দাও',send:'পাঠাও',you:'তুমি',typing:'Agent লিখছে…',connErr:'সংযোগে সমস্যা হলো, আবার চেষ্টা করো।',
todoH:'To-do list',phTodo:'নতুন কাজ লেখো',add:'যোগ করো',todoDigest:'প্রতিদিন বাকি কাজের তালিকা বানাও',contentH:'প্রতিদিনের কনটেন্ট',on:'চালু',time:'সময়',phContent:'কী বানাবে? যেমন: কুরআন ও বিজ্ঞান নিয়ে ৩টা হুক',jobH:'Job search',phKeywords:'Keywords, কমা দিয়ে: video editor, content writer',cvH:'CV আপলোড',upload:'আপলোড',phCv:'অথবা CV-র লেখা এখানে paste করো',saveText:'লেখা সেভ করো',saveSettings:'সেটিং সেভ করো',runNow:'এখনই automation চালাও (টেস্ট)',resultsH:'ফলাফল (Results inbox)',approvalH:'Approval queue',approvalNote:'(তুমি approve না করলে কিছু পাঠানো হবে না)',googleH:'Google Calendar + Gmail',phMeet:'Meeting-এর নাম',setMeet:'Meeting সেট করো',inbox:'Inbox দেখো',messengerH:'Messenger সংযোগ',
emptyTodo:'কোনো কাজ নেই — উপরে নতুন কাজ যোগ করো',del:'মুছো',saved:'সেভ হয়েছে',nothingOn:'কিছু চালু নেই',emptyResults:'এখনো ফলাফল নেই — automation চালু করলেই এখানে জমা হবে',prepare:'CV সাজাও + Cover letter বানাও',making:'বানাচ্ছি…',ready:'তৈরি! Approval queue / ফলাফলে দেখো',emptyApproval:'Approval-এর জন্য কিছু নেই',approveSend:'Approve করে পাঠাও',cancel:'বাতিল',cvSaved:'CV সেভ হয়েছে',cvHas:'CV আছে: ',chars:' অক্ষর, ',cvNone:'CV এখনো দেওয়া হয়নি',googleOn:'Google সংযোগ আছে',googleConnect:'Google Connect করো',googleOff:'Google সেট করা নেই — README দেখে GOOGLE_CLIENT_ID/SECRET বসাও',noMeeting:'Meeting নেই',meetSet:'Meeting সেট হয়েছে',draftReply:'উত্তরের খসড়া বানাও',inboxEmpty:'Inbox খালি',draftQueued:'খসড়া approval queue-তে গেছে',msgrOn:'Messenger চালু আছে',msgrOff:'Messenger সেট করা নেই — README-র ধাপ অনুযায়ী Meta app বানিয়ে MESSENGER_PAGE_TOKEN বসাও। Webhook URL: '},
en:{title:'My Agent',panelTitle:'Automation Panel',agentName:'My Agent',tagline:'Your personal assistant — on 24 hours',panel:'Automation Panel',backChat:'← Back to chat',panelTag:'To-do · Content · Jobs · CV · Email — all in one place',welcomeH:'Assalamu Alaikum!',welcomeP:'Tell me what you need — hooks, titles, scripts, captions, or any question.',chip1:'Give me 3 hooks about Quran and science',chip2:'Suggest a title for the video',chip3:'Write a Facebook caption',phChat:'Type… e.g. Give me 3 hooks about Quran and science',send:'Send',you:'You',typing:'Agent is typing…',connErr:'Connection problem, please try again.',
todoH:'To-do list',phTodo:'Write a new task',add:'Add',todoDigest:'Make a daily list of pending tasks',contentH:'Daily content',on:'On',time:'Time',phContent:'What to create? e.g. 3 hooks about Quran and science',jobH:'Job search',phKeywords:'Keywords, comma separated: video editor, content writer',cvH:'Upload CV',upload:'Upload',phCv:'Or paste your CV text here',saveText:'Save text',saveSettings:'Save settings',runNow:'Run automation now (test)',resultsH:'Results inbox',approvalH:'Approval queue',approvalNote:'(nothing is sent without your approval)',googleH:'Google Calendar + Gmail',phMeet:'Meeting title',setMeet:'Set meeting',inbox:'View inbox',messengerH:'Messenger connection',
emptyTodo:'No tasks — add a new one above',del:'Delete',saved:'Saved',nothingOn:'Nothing is on',emptyResults:'No results yet — turn on automation and results will collect here',prepare:'Tailor CV + write cover letter',making:'Creating…',ready:'Done! Check approval queue / results',emptyApproval:'Nothing awaiting approval',approveSend:'Approve and send',cancel:'Cancel',cvSaved:'CV saved',cvHas:'CV on file: ',chars:' characters, ',cvNone:'No CV uploaded yet',googleOn:'Google connected',googleConnect:'Connect Google',googleOff:'Google not set up — see README and add GOOGLE_CLIENT_ID/SECRET',noMeeting:'No meetings',meetSet:'Meeting set',draftReply:'Draft a reply',inboxEmpty:'Inbox empty',draftQueued:'Draft added to approval queue',msgrOn:'Messenger is on',msgrOff:'Messenger not set up — follow README to create a Meta app and add MESSENGER_PAGE_TOKEN. Webhook URL: '}};
let LANG=localStorage.getItem('agent_lang')||((document.cookie.match(/agent_lang=(bn|en)/)||[])[1])||'bn';
function t(k){return (I18N[LANG]&&I18N[LANG][k])||I18N.bn[k]||k}
function applyLang(){document.documentElement.lang=LANG;
document.querySelectorAll('[data-i18n]').forEach(e=>{e.textContent=t(e.dataset.i18n)});
document.querySelectorAll('[data-i18n-ph]').forEach(e=>{e.placeholder=t(e.dataset.i18nPh)});
let b=document.getElementById('langbtn');if(b)b.textContent=LANG=='bn'?'EN':'বাংলা';
if(document.getElementById('log'))document.title=t('title');
if(document.getElementById('todos'))document.title=t('panelTitle');}
function toggleLang(){LANG=LANG=='bn'?'en':'bn';localStorage.setItem('agent_lang',LANG);
document.cookie='agent_lang='+LANG+';path=/;max-age=31536000';applyLang();
if(typeof loadTodos=='function'){loadTodos();loadResults();loadApprovals();loadCv();loadGoogle();loadMessenger();}}
document.addEventListener('DOMContentLoaded',applyLang);
</script>
<script>
const $=id=>document.getElementById(id);
async function api(p,m,b){let r=await fetch(p,{method:m||'GET',headers:{'Content-Type':'application/json'},
body:b?JSON.stringify(b):undefined});return r.json()}
function esc(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/\\n/g,'<br>')}
async function loadTodos(){let d=await api('api/todos');$('todos').innerHTML=d.todos.map(t=>
`<div class=todo><label><input type=checkbox ${t.done?'checked':''} onchange="toggleTodo(${t.id})">
${t.done?'<s>'+esc(t.text)+'</s>':esc(t.text)}</label>
<button class=danger onclick="delTodo(${t.id})">${t('del')}</button></div>`).join('')||'<div class=empty>'+t('emptyTodo')+'</div>'}
async function addTodo(){await api('api/todos','POST',{text:$('todo').value});$('todo').value='';loadTodos()}
async function toggleTodo(id){await api('api/todos/'+id+'/toggle','POST',{});loadTodos()}
async function delTodo(id){await api('api/todos/'+id+'/delete','POST',{});loadTodos()}
async function loadConfig(){let c=(await api('api/config')).config;
for(let k of['content_enabled','jobs_enabled','todo_digest'])$(k).checked=c[k]=='1';
for(let k of['content_time','content_prompt','jobs_time','jobs_keywords','jobs_platforms'])
if(c[k])$(k).value=c[k]}
async function saveConfig(){let c={};for(let k of['content_enabled','jobs_enabled','todo_digest'])
c[k]=$(k).checked?'1':'0';for(let k of['content_time','content_prompt','jobs_time','jobs_keywords','jobs_platforms'])
c[k]=$(k).value;await api('api/config','POST',c);$('msg').textContent=t('saved')}
async function runNow(){let d=await api('api/run-now','POST',{});$('msg').textContent=(d.ran||[]).join(', ')||t('nothingOn');loadResults()}
async function loadResults(){let d=await api('api/results');$('results').innerHTML=d.results.map(r=>
`<div class=item>
<b>${esc(r.title)}</b> <small>${r.created} · ${r.kind}</small><p>${esc(r.body)}</p>
${r.kind=='job'?`<button onclick="prepare(${r.id})">${t('prepare')}</button>`:''}</div>`).join('')||'<div class=empty>'+t('emptyResults')+'</div>'}
async function prepare(id){$('msg').textContent=t('making');let d=await api('api/jobs/'+id+'/prepare','POST',{});
alert(d.error||t('ready'));loadResults();loadApprovals()}
async function loadApprovals(){let d=await api('api/approvals');$('approvals').innerHTML=d.approvals.map(a=>
`<div class="item approval">
<b>${esc(a.title)}</b> [${a.status}]<br>To: ${esc(a.to_addr)}<br>Subject: ${esc(a.subject)}
<p>${esc(a.body)}</p>${a.status=='pending'?
`<button onclick="approve(${a.id})">${t('approveSend')}</button>
<button onclick="reject(${a.id})">${t('cancel')}</button>`:''}</div>`).join('')||'<div class=empty>'+t('emptyApproval')+'</div>'}
async function approve(id){let d=await api('api/approvals/'+id+'/approve','POST',{});alert(d.message||d.error);loadApprovals()}
async function reject(id){await api('api/approvals/'+id+'/reject','POST',{});loadApprovals()}
$('cvform').onsubmit=async e=>{e.preventDefault();let r=await fetch('api/cv',{method:'POST',body:new FormData(e.target)});
let d=await r.json();alert(d.error||t('cvSaved'));loadCv()};
async function saveCvText(){await api('api/cv-text','POST',{text:$('cvtext').value});loadCv()}
async function loadCv(){let d=await api('api/cv');$('cvinfo').innerHTML=d.cv?
t('cvHas')+esc(d.cv.filename)+' ('+d.cv.chars+t('chars')+d.cv.updated+')':t('cvNone')}
async function loadGoogle(){let d=await api('api/google/status');$('google').innerHTML=d.connected?
t('googleOn'):(d.configured?'<a href="google/connect"><button>'+t('googleConnect')+'</button></a>':
t('googleOff'));if(d.connected)loadMeetings()}
async function loadMeetings(){let d=await api('api/calendar/events');$('meetings').innerHTML=
(d.events||[]).map(e=>'<div class=item>'+esc(e.summary)+' — '+esc(e.start)+'</div>').join('')||esc(d.error||t('noMeeting'))}
async function addMeeting(){let d=await api('api/calendar/events','POST',
{title:$('meet_title').value,when:$('meet_when').value});alert(d.error||t('meetSet'));loadMeetings()}
async function loadInbox(){let d=await api('api/gmail/inbox');$('inbox').innerHTML=(d.messages||[]).map(m=>
`<div class=item><b>${esc(m.subject)}</b><br>
${esc(m.from)}<p>${esc(m.snippet)}</p>
<button onclick="draftReply('${m.id}')">${t('draftReply')}</button></div>`).join('')||esc(d.error||t('inboxEmpty'))}
async function draftReply(id){let d=await api('api/gmail/draft-reply','POST',{id});alert(d.error||t('draftQueued'));loadApprovals()}
async function loadMessenger(){let d=await api('api/messenger/status');$('messenger').innerHTML=d.configured?
t('msgrOn'):t('msgrOff')+'<b>'+location.origin+'/webhook/messenger</b>'}
loadTodos();loadConfig();loadResults();loadApprovals();loadCv();loadGoogle();loadMessenger();
</script></body></html>"""

# ---------------- WSGI app ----------------
def application(environ, start_response):
    path, method = environ.get("PATH_INFO", "/"), environ.get("REQUEST_METHOD", "GET")
    qs = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
    def send(code, body, ctype="application/json; charset=utf-8", extra=None):
        b = body.encode() if isinstance(body, str) else body
        headers = [("Content-Type", ctype), ("Content-Length", str(len(b)))] + (extra or [])
        start_response(code, headers)
        return [b]
    def jout(obj, code="200 OK"):
        return send(code, json.dumps(obj, ensure_ascii=False))
    def read_json():
        n = int(environ.get("CONTENT_LENGTH") or 0)
        return json.loads(environ["wsgi.input"].read(n) or b"{}")
    # panel auth (optional)
    token = os.environ.get("AGENT_TOKEN")
    authed = (not token or environ.get("HTTP_X_AGENT_TOKEN") == token or
              f"agent_token={token}" in environ.get("HTTP_COOKIE", "") or
              qs.get("token", [""])[0] == token)
    try:
        if path in ("/", ""):
            return send("200 OK", CHAT_PAGE, "text/html; charset=utf-8")
        if path == "/health":
            return jout({"ok": True, "provider":
                "gemini" if os.environ.get("GEMINI_API_KEY") else
                "groq" if os.environ.get("GROQ_API_KEY") else "none"})
        if path == "/chat" and method == "POST":
            if token and not authed:
                return jout({"error": "token লাগবে"}, "401 Unauthorized")
            msg = read_json().get("message", "").strip()
            if not msg:
                return jout({"error": "message খালি"}, "400 Bad Request")
            return jout({"reply": answer(msg)})
        if path == "/panel":
            if token and not authed:
                return send("401 Unauthorized", "প্যানেলে ঢুকতে ?token=তোমার-টোকেন যোগ করো",
                            "text/plain; charset=utf-8")
            extra = [("Set-Cookie", f"agent_token={token}; Path=/; HttpOnly")] if token else []
            return send("200 OK", PANEL_PAGE, "text/html; charset=utf-8", extra)
        if path == "/run-automations":
            atok = os.environ.get("AUTOMATION_TOKEN")
            given = environ.get("HTTP_X_AUTOMATION_TOKEN") or qs.get("token", [""])[0]
            if not atok:
                return jout({"error": "AUTOMATION_TOKEN env var সেট করো"}, "503 Service Unavailable")
            if given != atok:
                return jout({"error": "ভুল token"}, "401 Unauthorized")
            return jout({"ran": run_automations(force=qs.get("force", [""])[0] == "1")})
        # Messenger webhook
        if path == "/webhook/messenger":
            verify = os.environ.get("MESSENGER_VERIFY_TOKEN", "")
            if method == "GET":
                if qs.get("hub.mode", [""])[0] == "subscribe" and verify and \
                        qs.get("hub.verify_token", [""])[0] == verify:
                    return send("200 OK", qs.get("hub.challenge", [""])[0], "text/plain")
                return send("403 Forbidden", "verify token মেলেনি", "text/plain; charset=utf-8")
            if not os.environ.get("MESSENGER_PAGE_TOKEN"):
                return jout({"error": "Messenger সেট করা নেই — MESSENGER_PAGE_TOKEN বসাও"})
            data = read_json()
            for entry in data.get("entry", []):
                for ev in entry.get("messaging", []):
                    text = (ev.get("message") or {}).get("text")
                    psid = (ev.get("sender") or {}).get("id")
                    if text and psid:
                        try:
                            messenger_send(psid, answer(text))
                        except Exception:
                            pass
            return jout({"ok": True})
        # Google OAuth
        if path == "/google/connect":
            if not google_configured():
                return send("503 Service Unavailable",
                    "আগে GOOGLE_CLIENT_ID আর GOOGLE_CLIENT_SECRET env var বসাও (README দেখো)",
                    "text/plain; charset=utf-8")
            params = {"client_id": os.environ["GOOGLE_CLIENT_ID"],
                      "redirect_uri": google_redirect_uri(environ),
                      "response_type": "code", "scope": GOOGLE_SCOPES,
                      "access_type": "offline", "prompt": "consent"}
            url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
            return send("302 Found", "", "text/plain", [("Location", url)])
        if path == "/google/callback":
            code = qs.get("code", [""])[0]
            if not code:
                return send("400 Bad Request", "Google থেকে code আসেনি: " +
                            qs.get("error", [""])[0], "text/plain; charset=utf-8")
            data = urllib.parse.urlencode({
                "code": code, "client_id": os.environ["GOOGLE_CLIENT_ID"],
                "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
                "redirect_uri": google_redirect_uri(environ),
                "grant_type": "authorization_code"}).encode()
            req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data,
                headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=30) as r:
                tok = json.load(r)
            conn = db()
            conn.execute("INSERT INTO google(id,refresh_token,access_token,expiry) VALUES(1,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET refresh_token=excluded.refresh_token,"
                         "access_token=excluded.access_token,expiry=excluded.expiry",
                         (tok.get("refresh_token", ""), tok.get("access_token", ""),
                          int(time.time()) + tok.get("expires_in", 3600)))
            conn.commit(); conn.close()
            return send("302 Found", "", "text/plain", [("Location", "/panel")])
        # ---- panel APIs ----
        if path.startswith("/api/"):
            if token and not authed:
                return jout({"error": "token লাগবে"}, "401 Unauthorized")
            conn = db()
            try:
                return handle_api(conn, path, method, read_json, jout, environ)
            finally:
                conn.commit(); conn.close()
        return jout({"error": "not found"}, "404 Not Found")
    except urllib.error.HTTPError as e:
        return jout({"error": f"API error {e.code} — key বা free quota চেক করো"}, "502 Bad Gateway")
    except Exception as e:
        return jout({"error": str(e)}, "500 Internal Server Error")

def handle_api(conn, path, method, read_json, jout, environ):
    if path == "/api/todos" and method == "GET":
        rows = conn.execute("SELECT * FROM todos ORDER BY done, id DESC").fetchall()
        return jout({"todos": [dict(r) for r in rows]})
    if path == "/api/todos" and method == "POST":
        text = read_json().get("text", "").strip()
        if text:
            conn.execute("INSERT INTO todos(text,created) VALUES(?,?)", (text, now_str()))
        return jout({"ok": True})
    m = re.match(r"^/api/todos/(\d+)/(toggle|delete)$", path)
    if m and method == "POST":
        if m.group(2) == "toggle":
            conn.execute("UPDATE todos SET done=1-done WHERE id=?", (m.group(1),))
        else:
            conn.execute("DELETE FROM todos WHERE id=?", (m.group(1),))
        return jout({"ok": True})
    if path == "/api/config" and method == "GET":
        rows = conn.execute("SELECT key,value FROM config").fetchall()
        return jout({"config": {r["key"]: r["value"] for r in rows}})
    if path == "/api/config" and method == "POST":
        for k, v in read_json().items():
            if re.match(r"^[a-z_]+$", k):
                cfg_set(conn, k, str(v))
        return jout({"ok": True})
    if path == "/api/run-now" and method == "POST":
        return jout({"ran": run_automations(force=True)})
    if path == "/api/results":
        rows = conn.execute("SELECT id,kind,title,body,created FROM results ORDER BY id DESC LIMIT 50").fetchall()
        return jout({"results": [dict(r) for r in rows]})
    if path == "/api/cv" and method == "GET":
        row = conn.execute("SELECT filename,text,updated FROM cv WHERE id=1").fetchone()
        return jout({"cv": {"filename": row["filename"], "chars": len(row["text"]),
                            "updated": row["updated"]} if row else None})
    if path == "/api/cv" and method == "POST":
        _, files = parse_multipart(environ)
        if "cv" not in files:
            return jout({"error": "ফাইল পাওয়া যায়নি"}, "400 Bad Request")
        filename, data = files["cv"]
        text = extract_cv(filename, data)
        conn.execute("INSERT INTO cv(id,filename,text,updated) VALUES(1,?,?,?) "
                     "ON CONFLICT(id) DO UPDATE SET filename=excluded.filename,"
                     "text=excluded.text,updated=excluded.updated", (filename, text, now_str()))
        return jout({"ok": True, "chars": len(text)})
    if path == "/api/cv-text" and method == "POST":
        text = read_json().get("text", "").strip()
        conn.execute("INSERT INTO cv(id,filename,text,updated) VALUES(1,'paste করা CV',?,?) "
                     "ON CONFLICT(id) DO UPDATE SET filename=excluded.filename,"
                     "text=excluded.text,updated=excluded.updated", (text, now_str()))
        return jout({"ok": True})
    m = re.match(r"^/api/jobs/(\d+)/prepare$", path)
    if m and method == "POST":
        row = conn.execute("SELECT * FROM results WHERE id=? AND kind='job'", (m.group(1),)).fetchone()
        if not row:
            return jout({"error": "job পাওয়া যায়নি"}, "404 Not Found")
        cv = conn.execute("SELECT text FROM cv WHERE id=1").fetchone()
        if not cv or not cv["text"].strip():
            return jout({"error": "আগে CV আপলোড করো"}, "400 Bad Request")
        meta = json.loads(row["meta"] or "{}")
        prompt = ("নিচের CV আর job description দেখে দুটো জিনিস দাও:\n"
                  "১) এই job-এর জন্য CV-তে কী কী বদল/যোগ করলে ভালো হবে (bullet list)\n"
                  "২) Cover letter — job-এর ভাষায় (job English হলে English, বাংলা হলে বাংলা), "
                  "পেশাদার ও সংক্ষিপ্ত। শুধু CV-তে থাকা সত্য তথ্য ব্যবহার করো, কিছু বানিয়ো না।\n\n"
                  f"=== CV ===\n{cv['text'][:6000]}\n\n=== JOB ===\n{row['title']}\n{row['body'][:3000]}")
        reply = answer(prompt, system="তুমি একজন career সহকারী। সৎ ও পেশাদারভাবে লেখো।")
        add_result(conn, "cover", "CV পরামর্শ + Cover letter: " + row["title"], reply, meta)
        email = meta.get("email", "")
        if email:
            conn.execute("INSERT INTO approvals(kind,title,to_addr,subject,body,meta,created) "
                         "VALUES(?,?,?,?,?,?,?)",
                         ("job_apply", "Job apply: " + row["title"], email,
                          "Application for " + str(meta.get("title", "the position")),
                          reply, json.dumps(meta, ensure_ascii=False), now_str()))
            return jout({"ok": True, "approval": True})
        return jout({"ok": True, "approval": False,
                     "note": "job-এ email নেই — cover letter ফলাফলে আছে, নিজে apply করো: " + str(meta.get("url", ""))})
    if path == "/api/approvals":
        rows = conn.execute("SELECT * FROM approvals ORDER BY id DESC LIMIT 50").fetchall()
        return jout({"approvals": [dict(r) for r in rows]})
    m = re.match(r"^/api/approvals/(\d+)/(approve|reject)$", path)
    if m and method == "POST":
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (m.group(1),)).fetchone()
        if not row or row["status"] != "pending":
            return jout({"error": "pending approval পাওয়া যায়নি"}, "404 Not Found")
        if m.group(2) == "reject":
            conn.execute("UPDATE approvals SET status='rejected' WHERE id=?", (m.group(1),))
            return jout({"ok": True, "message": "বাতিল করা হয়েছে"})
        # approve -> send (Gmail if connected, else SMTP)
        try:
            grow = conn.execute("SELECT refresh_token FROM google WHERE id=1").fetchone()
            if grow and grow["refresh_token"] and google_configured():
                ok, msg = gmail_send(conn, row["to_addr"], row["subject"], row["body"])
            else:
                ok, msg = send_smtp(row["to_addr"], row["subject"], row["body"])
        except Exception as e:
            ok, msg = False, f"পাঠানো যায়নি: {e}"
        if ok:
            conn.execute("UPDATE approvals SET status='sent' WHERE id=?", (m.group(1),))
        return jout({"ok": ok, "message": msg if ok else
                     msg + " — খসড়া queue-তেই আছে, চাইলে copy করে নিজে পাঠাও: " + row["to_addr"]})
    if path == "/api/google/status":
        row = conn.execute("SELECT refresh_token FROM google WHERE id=1").fetchone()
        return jout({"configured": google_configured(),
                     "connected": bool(row and row["refresh_token"])})
    if path == "/api/calendar/events" and method == "GET":
        try:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            data = google_api(conn, "GET",
                "https://www.googleapis.com/calendar/v3/calendars/primary/events"
                f"?timeMin={now}&maxResults=10&singleEvents=true&orderBy=startTime")
            events = [{"summary": e.get("summary", "(নাম নেই)"),
                       "start": (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date", "")}
                      for e in data.get("items", [])]
            return jout({"events": events})
        except Exception as e:
            return jout({"error": str(e), "events": []})
    if path == "/api/calendar/events" and method == "POST":
        d = read_json()
        try:
            start = datetime.fromisoformat(d["when"]).replace(tzinfo=DHAKA)
            end = start + timedelta(hours=1)
            google_api(conn, "POST",
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                {"summary": d.get("title", "Meeting"),
                 "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Dhaka"},
                 "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Dhaka"}})
            return jout({"ok": True})
        except Exception as e:
            return jout({"error": str(e)})
    if path == "/api/gmail/inbox":
        try:
            data = google_api(conn, "GET",
                "https://gmail.googleapis.com/gmail/v1/users/me/messages?maxResults=10&labelIds=INBOX")
            msgs = []
            for ref in data.get("messages", []):
                full = google_api(conn, "GET",
                    f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{ref['id']}"
                    "?format=metadata&metadataHeaders=Subject&metadataHeaders=From")
                headers = {h["name"]: h["value"] for h in
                           (full.get("payload") or {}).get("headers", [])}
                msgs.append({"id": ref["id"], "subject": headers.get("Subject", "(বিষয় নেই)"),
                             "from": headers.get("From", ""), "snippet": full.get("snippet", "")})
            return jout({"messages": msgs})
        except Exception as e:
            return jout({"error": str(e), "messages": []})
    if path == "/api/gmail/draft-reply" and method == "POST":
        mid = read_json().get("id", "")
        try:
            full = google_api(conn, "GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}?format=full")
            headers = {h["name"]: h["value"] for h in
                       (full.get("payload") or {}).get("headers", [])}
            snippet = full.get("snippet", "")
            reply = answer(f"এই email-এর ভদ্র ও সংক্ষিপ্ত উত্তর খসড়া লেখো (email-এর ভাষায়):\n"
                           f"From: {headers.get('From','')}\nSubject: {headers.get('Subject','')}\n{snippet}",
                           system="তুমি একজন email সহকারী।")
            maddr = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", headers.get("From", ""))
            conn.execute("INSERT INTO approvals(kind,title,to_addr,subject,body,meta,created) "
                         "VALUES(?,?,?,?,?,?,?)",
                         ("gmail_reply", "Email উত্তর: " + headers.get("Subject", ""),
                          maddr.group(0) if maddr else "",
                          "Re: " + headers.get("Subject", ""), reply, "{}", now_str()))
            return jout({"ok": True})
        except Exception as e:
            return jout({"error": str(e)})
    if path == "/api/messenger/status":
        return jout({"configured": bool(os.environ.get("MESSENGER_PAGE_TOKEN"))})
    return jout({"error": "not found"}, "404 Not Found")

if __name__ == "__main__":
    from wsgiref.simple_server import make_server
    make_server("127.0.0.1", int(os.environ.get("PORT", "8000")), application).serve_forever()
