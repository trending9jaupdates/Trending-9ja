#!/usr/bin/env python3
"""Trending9ja auto-update bot.

Pulls headlines from the RSS feeds in feeds.json, asks the free Gemini API to
write short ORIGINAL briefs from each source article, then builds the story
pages and updates the homepage, category pages, archive and sitemap.

Sensitive stories (allegations, deaths, crime, Health ...) are saved as drafts
in bot/drafts/ and only published when you approve them.
"""
import argparse
import datetime
import email.utils
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOT = ROOT / "bot"
CFG = json.load(open(BOT / "config.json", encoding="utf-8"))

CAT_ALIASES = {"Football": "Sports"}


def norm_cat(c):
    return CAT_ALIASES.get(c, c)


CATS = {
    "Politics": "politics.html",
    "Business": "business.html",
    "Entertainment": "entertainment.html",
    "Sports": "sports.html",
    "Music": "music.html",
    "Movies": "movies.html",
    "Health": "health.html",
    "Tech/AI": "tech-ai.html",
}
REGION_PAGES = {
    "Nigeria": "politics-nigeria.html",
    "USA": "politics-usa.html",
    "Europe": "politics-europe.html",
    "World": "politics-world.html",
}
EMOJI = {"Politics": "🗳️", "Entertainment": "🎬", "Sports": "🏅", "Football": "⚽", "Music": "🎤",
         "Movies": "🎥", "Health": "🩺", "Tech/AI": "📱", "Business": "💼"}

IMG_FALLBACK = ("this.onerror=null;this.src='data:image/svg+xml;utf8,<svg xmlns=%22http://www.w3.org/2000/svg%22 "
                "width=%22800%22 height=%22400%22><rect width=%22100%25%22 height=%22100%25%22 fill=%22%23008751%22/>"
                "<text x=%2250%25%22 y=%2250%25%22 fill=%22white%22 font-family=%22sans-serif%22 font-size=%2236%22 "
                "text-anchor=%22middle%22>Trending9ja</text></svg>'")

SYSTEM_PROMPT = """You are a news writer for Trending9ja, a Nigerian news and entertainment blog.
Write an ORIGINAL short news brief from the source article you are given.

Hard rules:
- Use ONLY facts that appear in the source text. Never invent quotes, numbers, names, dates or places.
- Do not copy sentences. Rewrite everything in your own words (never reuse more than 6 words in a row).
- Attribute claims to the source, e.g. "according to Punch". Use words like "alleged" or "claims" for allegations.
- Never state an accusation as fact. Say who alleges it. Do not say anyone is guilty unless a court has said so.
- Neutral, clear Nigerian English. No hype, no opinions.
- Headline: catchy but accurate, at most 90 characters.
- Body: 4 to 7 short paragraphs, about 220 to 420 words in total when the sources give enough detail. Never pad or guess.
  If the sources are too thin for at least 150 words of real facts, set skip=true.
- Open with the key fact. Then who, what, when and where. Then background and reactions that appear in the sources,
  then what happens next if the sources say so.
- When ADDITIONAL SOURCES are given, combine all their facts into ONE story and say which outlet reported what.
  Where outlets disagree, say so plainly.
- summary: one sentence of at most 170 characters.
- category must be one of: Politics, Business, Entertainment, Sports, Music, Movies, Health, Tech/AI.
- Sports means football, athletics, boxing, basketball and every other sport. Nigerian teams, players and events matter most.
- Business means the economy, markets, banking, naira and inflation, CBN, oil and gas, companies, trade, investment, jobs and money.
  Elections, parties and government appointments are Politics. A story mainly about money or companies is Business.
- If category is Politics, region must be one of: Nigeria, USA, Europe, World. Otherwise region is null.
- image_query: the name of the main public person, team, organisation or place the story is about (for example "Bola Tinubu" or "Super Eagles"), used to find a free-licence photo. Leave it empty if there is no single clear subject, or if the story is about a crime or an accusation.
- skip=true if the source text is too thin to write from, is an advert, a list/roundup, not news, or graphic.
- sensitive=true if the story involves allegations against named people, deaths, accidents, crime, health claims,
  ethnic or religious tension, or anything unverified or contested. Explain briefly in sensitive_reason.

Reply with JSON only, in this shape:
{"skip": false, "skip_reason": "", "title": "", "summary": "", "category": "", "region": null,
 "paragraphs": ["", "", "", ""], "image_query": "", "sensitive": false, "sensitive_reason": ""}"""


# --------------------------------------------------------------------------- helpers
def log(*a):
    print(*a, flush=True)


def tz_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=CFG["timezone_offset_hours"])))


def read(p):
    return Path(p).read_text(encoding="utf-8")


def write(p, t):
    Path(p).write_text(t, encoding="utf-8")


def esc(t):
    return html.escape(html.unescape(str(t)), quote=True)


def txt(t):
    return html.escape(html.unescape(str(t)), quote=False)


def clean_text(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Trending9jaBot/1.0; +https://trending9ja.com.ng)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def slugify(title, existing):
    words = re.sub(r"[^a-z0-9 ]", "", title.lower().replace("&", " and ")).split()
    stop = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "as", "at", "by", "is", "after", "over"}
    words = [w for w in words if w not in stop][:6] or ["story"]
    base = "-".join(words)
    slug, n = base, 2
    while (ROOT / "news" / f"{slug}.html").exists() or slug in existing:
        slug = f"{base}-{n}"
        n += 1
    return slug


def outlet_key(name):
    """'Vanguard' and 'Vanguard Business' (or BBC Africa / BBC World) are one outlet, not two sources."""
    parts = re.sub(r"^the\s+", "", name.lower()).split()
    return parts[0] if parts else name.lower()


def tokens(t):
    return {w for w in re.sub(r"[^a-z0-9 ]", " ", t.lower()).split() if len(w) > 3}


def similar(a, b):
    A, B = tokens(a), tokens(b)
    if not A or not B:
        return False
    return len(A & B) / len(A | B) >= 0.55


def age_label(days):
    return "Today" if days <= 0 else "Yesterday" if days == 1 else f"{days} days ago"


# --------------------------------------------------------------------------- state
def load_state():
    p = BOT / "state.json"
    try:
        s = json.load(open(p, encoding="utf-8"))
    except Exception:
        s = {}
    s.setdefault("seen", {})
    s.setdefault("published", [])
    return s


def save_state(s, today):
    cut = (today - datetime.timedelta(days=10)).isoformat()
    s["seen"] = {k: v for k, v in s["seen"].items() if v >= cut}
    s["published"] = [p for p in s["published"] if p["date"] >= cut]
    r = s.get("retries", {})
    s["retries"] = dict(list(r.items())[-200:])
    write(BOT / "state.json", json.dumps(s, indent=1, ensure_ascii=False))


# --------------------------------------------------------------------------- feeds
def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = email.utils.parsedate_to_datetime(s)
    except Exception:
        d = None
    if d is None:
        try:
            d = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d


def parse_feed(data):
    root = ET.fromstring(data)
    ln = lambda e: e.tag.split("}")[-1]
    items = []
    for it in root.iter():
        if ln(it) not in ("item", "entry"):
            continue
        d = {"title": "", "link": "", "desc": "", "date": None, "image": ""}
        for c in it:
            n = ln(c)
            u = c.attrib.get("url", "")
            if u and n in ("content", "thumbnail", "enclosure") and not d["image"]:
                kind = (c.attrib.get("type", "") + c.attrib.get("medium", "")).lower()
                if "image" in kind or re.search(r"\.(jpe?g|png|webp)(\?|$)", u, re.I):
                    d["image"] = u
            if n == "title":
                d["title"] = clean_text(c.text)
            elif n == "link":
                d["link"] = (c.text or c.attrib.get("href") or "").strip()
            elif n in ("description", "summary", "encoded", "content"):
                t = clean_text(c.text)
                if len(t) > len(d["desc"]):
                    d["desc"] = t
            elif n in ("pubDate", "published", "updated", "date"):
                d["date"] = d["date"] or parse_date(c.text)
        if d["title"] and d["link"]:
            items.append(d)
    return items


def find_lead_image(raw, page_url):
    """The lead image the source site itself declares for sharing (og:image / twitter:image)."""
    for pat in (r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]*content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*property=["\']og:image["\']',
                r'<meta[^>]+name=["\']twitter:image["\'][^>]*content=["\']([^"\']+)',
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*name=["\']twitter:image["\']'):
        m = re.search(pat, raw, re.I)
        if m:
            return urllib.parse.urljoin(page_url, html.unescape(m.group(1)).strip())
    return ""


def article_text(url, fallback, limit=3500):
    """Returns (text, lead_image_url)."""
    try:
        raw = http_get(url).decode("utf-8", "ignore")
        image = find_lead_image(raw, url)
        body_raw = re.sub(r"(?is)<(script|style|nav|footer|aside|form|header)[^>]*>.*?</\1>", " ", raw)
        paras = [clean_text(p) for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", body_raw)]
        paras = [p for p in paras if len(p.split()) >= 8]
        body = "\n".join(paras)
        if len(body) > 300:
            return body[:limit], image
        return (fallback or "")[:limit], image
    except Exception as e:
        log("   (could not fetch article page:", e, ")")
    return (fallback or "")[:limit], ""


def _fit_ratio(im):
    """Instagram only takes pictures between 4:5 and 1.91:1, so crop anything wider or taller."""
    w, h = im.size
    r = w / h
    if r > 1.91:
        nw = int(h * 1.91)
        x = (w - nw) // 2
        return im.crop((x, 0, x + nw, h))
    if r < 0.8:
        return im.crop((0, 0, w, int(w / 0.8)))   # keep the top of tall pictures (faces)
    return im


IMG_HASHES = set()
BAD_IMG_WORDS = ("logo", "placeholder", "default", "favicon", "/icon", "avatar", "blank", "watermark", "sprite")


def download_image(url, out):
    """Download, check and shrink a source image. Returns its hash if saved, else None."""
    from PIL import Image
    import hashlib
    import io
    if any(w in url.lower() for w in BAD_IMG_WORDS):
        log("   (skipping image - looks like a logo or placeholder)")
        return None
    try:
        data = http_get(url, timeout=30)
        if len(data) < 15000 or len(data) > 12_000_000:
            return None
        digest = hashlib.md5(data).hexdigest()
        if digest in IMG_HASHES:
            log("   (skipping image - the same picture was already used on another story)")
            return None
        im = Image.open(io.BytesIO(data))
        im.load()
        w, h = im.size
        if w < CFG["min_image_width"] or h < 250 or w / h > 3.2 or w / h < 0.5:
            return None
        im = _fit_ratio(im.convert("RGB"))
        if im.width > 1200:
            im = im.resize((1200, round(im.height * 1200 / im.width)), Image.LANCZOS)
        im.save(out, "JPEG", quality=85)
        return digest
    except Exception as e:
        log("   (image download failed:", e, ")")
        return None


def collect_candidates(existing_titles, state, now_utc):
    feeds = json.load(open(BOT / "feeds.json", encoding="utf-8"))["feeds"]
    per_feed = []
    for f in feeds:
        try:
            items = parse_feed(http_get(f["url"]))
        except Exception as e:
            log(f"!! Feed failed: {f['name']} ({e})")
            continue
        fresh = []
        for it in items:
            if it["link"] in state["seen"]:
                continue
            if it["date"] and (now_utc - it["date"]).total_seconds() > CFG["max_age_hours"] * 3600:
                continue
            it["source"], it["hint"] = f["name"], f.get("hint", "")
            it["images_ok"] = f.get("images", True)
            it["outlet"] = outlet_key(f.get("outlet", f["name"]))
            fresh.append(it)
        fresh.sort(key=lambda x: x["date"] or now_utc, reverse=True)
        per_feed.append(fresh[: CFG["per_feed_limit"]])
        log(f"   {f['name']}: {len(fresh)} fresh items")
    # round-robin so one site cannot dominate; count how many outlets carry the same story
    out, titles = [], list(existing_titles)
    for i in range(max((len(x) for x in per_feed), default=0)):
        for lst in per_feed:
            if i < len(lst):
                it = lst[i]
                twin = next((o for o in out if similar(it["title"], o["title"])), None)
                if twin is not None:
                    if it["outlet"] != twin["outlet"]:
                        twin.setdefault("also", {})[it["outlet"]] = it["source"]
                        if len(twin.setdefault("twins", [])) < 2:
                            twin["twins"].append(it)
                    state["seen"][it["link"]] = tz_now().date().isoformat()
                    continue
                if any(similar(it["title"], t) for t in titles):
                    state["seen"][it["link"]] = tz_now().date().isoformat()
                    continue
                titles.append(it["title"])
                out.append(it)
    return out


# --------------------------------------------------------------------------- Gemini
GEM_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEADLINE = [None]  # set in main(): the run stops asking Gemini when time is up


def out_of_time():
    return DEADLINE[0] is not None and time.time() > DEADLINE[0]


def _gem_call(model, body, key, timeout=None):
    timeout = timeout or CFG.get("gemini_timeout", 60)
    req = urllib.request.Request(
        f"{GEM_BASE}/models/{model}:generateContent", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _http_msg(e):
    try:
        raw = e.read().decode("utf-8", "ignore")
        try:
            raw = json.loads(raw)["error"]["message"]
        except Exception:
            pass
        return re.sub(r"\s+", " ", raw)[:160]
    except Exception:
        return ""


def list_models(key):
    """Models this key can use for generateContent, best Flash models first."""
    req = urllib.request.Request(f"{GEM_BASE}/models?pageSize=200", headers={"x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    names = [m["name"].split("/")[-1] for m in data.get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    bad = ("image", "tts", "live", "audio", "embedding", "robotics", "computer", "native", "learnlm", "gemma", "veo", "imagen")
    flash = [n for n in names if "flash" in n and not any(x in n for x in bad)]

    def ver(n):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        return float(m.group(1)) if m else 0.0
    flash.sort(key=lambda n: (("lite" in n), -ver(n), n))
    return names, flash


def gemini(user_prompt):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Gemini failed - GEMINI_API_KEY is not set")
    configured = [x.strip() for x in (os.environ.get("GEMINI_MODELS") or CFG["gemini_models"]).split(",") if x.strip()]
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
    }
    errors, tried = [], []

    def run(models):
        for m in models:
            if m in tried:
                continue
            tried.append(m)
            for attempt in range(2):
                if out_of_time():
                    errors.append("run time limit reached")
                    return None
                try:
                    data = _gem_call(m, body, key)
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
                    result = json.loads(text)
                    if m != configured[0]:
                        log(f"   (used model {m})")
                    return result
                except urllib.error.HTTPError as e:
                    errors.append(f"{m}: HTTP {e.code} {_http_msg(e)}")
                    if e.code == 429 and attempt == 0:
                        time.sleep(25)
                        continue
                    break  # next model
                except Exception as e:
                    errors.append(f"{m}: {str(e)[:100]}")
                    time.sleep(3)
        return None

    out = run(configured)
    if out is None:
        try:  # none of the configured names worked - ask Google what this key can use
            _, flash = list_models(key)
            out = run(flash[:4])
        except Exception as e:
            errors.append(f"model list: {str(e)[:100]}")
    if out is None:
        raise RuntimeError("Gemini failed - " + " | ".join(errors))
    return out


def diagnose_gemini():
    """Used by dry runs: shows which models your key can use and whether each one answers."""
    key = os.environ.get("GEMINI_API_KEY")
    lines = ["### Gemini check"]
    if not key:
        return lines + ["- No GEMINI_API_KEY found"]
    configured = [x.strip() for x in (os.environ.get("GEMINI_MODELS") or CFG["gemini_models"]).split(",") if x.strip()]
    try:
        names, flash = list_models(key)
        lines.append(f"- Your key can see {len(names)} models. Flash models: {', '.join(flash[:8]) or 'none found'}")
    except urllib.error.HTTPError as e:
        lines.append(f"- Could not list models: HTTP {e.code} {_http_msg(e)}")
        flash = []
    except Exception as e:
        lines.append(f"- Could not list models: {str(e)[:120]}")
        flash = []
    body = {"contents": [{"role": "user", "parts": [{"text": "Reply with the single word OK"}]}]}
    for m in list(dict.fromkeys(configured + flash[:2]))[:5]:
        try:
            data = _gem_call(m, body, key, timeout=30)
            ans = data["candidates"][0]["content"]["parts"][0]["text"].strip()[:20]
            lines.append(f"- `{m}`: works (replied: {ans})")
        except urllib.error.HTTPError as e:
            lines.append(f"- `{m}`: HTTP {e.code} {_http_msg(e)}")
        except Exception as e:
            lines.append(f"- `{m}`: {str(e)[:120]}")
        time.sleep(2)
    return lines


def write_story(item, body, extra=None):
    prompt = (f"SOURCE NAME: {item['source']}\nSOURCE HINT: {item['hint']}\n"
              f"SOURCE HEADLINE: {item['title']}\n\nSOURCE TEXT:\n{body}")
    for name, title, text in (extra or []):
        prompt += f"\n\nADDITIONAL SOURCE ({name}) HEADLINE: {title}\nADDITIONAL SOURCE ({name}) TEXT:\n{text}"
    return gemini(prompt)


def validate(d):
    """Return a cleaned story dict or None."""
    if not isinstance(d, dict) or d.get("skip"):
        return None
    cat = norm_cat(d.get("category"))
    if cat not in CATS:
        return None
    title = clean_text(d.get("title", ""))[:110]
    summary = clean_text(d.get("summary", ""))[:200]
    paras = [clean_text(p) for p in (d.get("paragraphs") or []) if isinstance(p, str)]
    paras = [p for p in paras if len(p.split()) >= 8][:8]
    if len(title) < 15 or len(summary) < 20 or len(paras) < 2:
        return None
    if sum(len(p.split()) for p in paras) < CFG.get("min_story_words", 150):
        return None
    region = d.get("region") if cat == "Politics" else None
    if cat == "Politics" and region not in REGION_PAGES:
        region = "Nigeria"
    return {"title": title, "summary": summary, "category": cat, "region": region, "paragraphs": paras,
            "image_query": clean_text(d.get("image_query", ""))[:60],
            "sensitive": bool(d.get("sensitive")), "sensitive_reason": clean_text(d.get("sensitive_reason", ""))}


# --------------------------------------------------------------------------- branded image
def make_card(title, category, out):
    from PIL import Image, ImageDraw, ImageFont
    W, H = 1200, 630
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    c1, c2 = (0, 102, 64), (0, 168, 107)
    for x in range(W):
        t = x / W
        d.line([(x, 0), (x, H)], fill=tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3)))

    def font(sz):
        for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
            if os.path.exists(p):
                return ImageFont.truetype(p, sz)
        return ImageFont.load_default()

    f_title, f_chip, f_brand = font(66), font(30), font(34)
    # category chip
    label = category.upper()
    w = d.textlength(label, font=f_chip)
    d.rounded_rectangle([60, 55, 60 + w + 44, 55 + 56], radius=12, fill=(255, 255, 255))
    d.text((82, 61), label, font=f_chip, fill=(0, 102, 64))
    # wrapped headline
    words, lines, cur = title.split(), [], ""
    for wd in words:
        trial = (cur + " " + wd).strip()
        if d.textlength(trial, font=f_title) <= W - 120:
            cur = trial
        else:
            lines.append(cur)
            cur = wd
    lines.append(cur)
    if len(lines) > 5:
        lines = lines[:5]
        lines[-1] = lines[-1].rstrip(" ,.;:") + "..."
    y = 150
    for ln_ in lines:
        d.text((60, y), ln_, font=f_title, fill=(255, 255, 255))
        y += 80
    # brand footer
    d.rectangle([0, H - 90, W, H], fill=(0, 70, 44))
    d.text((60, H - 66), "TRENDING9JA", font=f_brand, fill=(255, 255, 255))
    logo = ROOT / "assets" / "logo.jpg"
    if logo.exists():
        try:
            lg = Image.open(logo).convert("RGB").resize((60, 60))
            img.paste(lg, (W - 120, H - 75))
        except Exception:
            pass
    img.save(out, "JPEG", quality=88)


# --------------------------------------------------------------------------- cards and pages
def img_tag(prefix, sid, alt):
    return (f'<img src="{prefix}assets/img/{sid}.jpg" alt="{esc(alt)}" loading="lazy" '
            f'referrerpolicy="no-referrer" onerror="{IMG_FALLBACK}">')


def card_html(s, today, prefix=""):
    d = datetime.date.fromisoformat(s["date"])
    days = (today - d).days
    chip = f'<span class="region-chip">{s["region"]}</span>' if s.get("region") else ""
    badge = '<span class="new-badge">NEW</span> ' if days <= 3 else ""
    nice = f"{d.strftime('%B')} {d.day}, {d.year}"
    return (f'<article class="post-card" data-date="{s["date"]}"><a class="card-link" href="{prefix}news/{s["id"]}.html" '
            f'aria-label="{esc(s["title"])}"></a>\n  {img_tag(prefix, s["id"], s["title"])}\n'
            f'  <div class="post-content"><span class="category-tag">{s["category"]}</span>{chip}\n'
            f'  <h3>{txt(s["title"])}</h3><p>{txt(s["summary"])}</p>\n'
            f'  <div class="card-meta">{badge}<time datetime="{s["date"]}">{nice}</time> · {age_label(days)}</div>'
            f'</div></article>')


def add_card(page, s, today, marker='<div class="posts-grid">', count=True):
    p = ROOT / page
    if not p.exists():
        return
    t = read(p)
    i = t.find(marker)
    if i < 0:
        log("   !! no card grid in", page)
        return
    j = i + len(marker)
    t = t[:j] + card_html(s, today) + t[j:]
    t = re.sub(r'<p class="empty-note[^>]*>.*?</p>', "", t, count=1, flags=re.S)
    if count:
        t = re.sub(r"(\()(\d+)( stories\))", lambda m: m.group(1) + str(int(m.group(2)) + 1) + m.group(3), t, count=1)
    write(p, t)


def bump_home(cat):
    p = ROOT / "index.html"
    t = read(p)
    t = re.sub(r"(<h3>" + re.escape(cat) + r"</h3><small>)(\d+)( stories</small>)",
               lambda m: m.group(1) + str(int(m.group(2)) + 1) + m.group(3), t)
    write(p, t)


def parse_cards(page, limit, exclude=None):
    t = read(ROOT / page)
    cards = re.findall(r'<article class="post-card" data-date="[^"]+">.*?</article>', t, re.S)
    out = []
    for c in cards:
        if exclude and f"news/{exclude}.html" in c:
            continue
        out.append(c)
        if len(out) >= limit:
            break
    return out


def trend_box(sid, today):
    items = []
    for c in parse_cards("archive.html", 5, exclude=sid):
        href = re.search(r'href="news/([^"]+)\.html"', c).group(1)
        cat = re.search(r'class="category-tag">([^<]+)', c).group(1)
        title = re.search(r"<h3>(.*?)</h3>", c, re.S).group(1)
        dt = datetime.date.fromisoformat(re.search(r'data-date="([^"]+)"', c).group(1))
        items.append(f'<li><a href="../news/{href}.html"><span class="mini-tag">{cat}</span>{title}'
                     f'<small>{age_label((today - dt).days)}</small></a></li>')
    return f'<div class="trend-box"><h3>Latest</h3><ul>{"".join(items)}</ul></div>'


def related_section(s):
    cards = []
    for c in parse_cards(CATS[s["category"]], 4, exclude=s["id"]):
        cards.append(c.replace('href="news/', 'href="../news/').replace('src="assets/', 'src="../assets/'))
    cards = cards[:3]
    return ('<section class="related-wrap"><section class="related"><h2>Related stories</h2>'
            '<div class="posts-grid">' + "".join(cards) + "</div></section></section>")


def build_story_page(s, today):
    t = read(BOT / "story_template.html")
    pg = CATS[s["category"]]
    base = CFG["canonical_base"]
    url = f"{base}/news/{s['id']}.html"
    sub = lambda pat, rep, text, **kw: re.sub(pat, lambda m: rep, text, count=1, **kw)
    t = sub(r"<title>.*?</title>", f"<title>{txt(s['title'])} | Trending9ja</title>", t, flags=re.S)
    t = sub(r'<meta name="description" content="[^"]*">', f'<meta name="description" content="{esc(s["summary"])}">', t)
    t = sub(r'<link rel="canonical" href="[^"]*">', f'<link rel="canonical" href="{url}">', t)
    t = sub(r'<meta property="og:title" content="[^"]*">', f'<meta property="og:title" content="{esc(s["title"])} | Trending9ja">', t)
    t = sub(r'<meta property="og:description" content="[^"]*">', f'<meta property="og:description" content="{esc(s["summary"])}">', t)
    t = sub(r'<meta property="og:image" content="[^"]*">', f'<meta property="og:image" content="{base}/assets/img/{s["id"]}.jpg">', t)
    t = sub(r'<meta property="og:url" content="[^"]*">', f'<meta property="og:url" content="{url}">', t)
    t = t.replace(" class=active", "")
    t = t.replace(f'<a href="../{pg}">', f'<a href="../{pg}" class=active>', 1)
    t = sub(r'<div class="article-layout" data-date="[^"]*">', f'<div class="article-layout" data-date="{s["date"]}">', t)
    t = sub(r'<nav class="crumbs">.*?</nav>',
            f'<nav class="crumbs"><a href="../index.html">Home</a> › <a href="../{pg}">{s["category"]}</a></nav>', t, flags=re.S)
    chip = f'<span class="region-chip">{s["region"]}</span>' if s.get("region") else ""
    t = sub(r'<span class="category-tag">[^<]*</span>(<span class="region-chip">[^<]*</span>)?\n<h1>.*?</h1>',
            f'<span class="category-tag">{s["category"]}</span>{chip}\n<h1>{txt(s["title"])}</h1>', t, flags=re.S)
    d = datetime.date.fromisoformat(s["date"])
    nice = f"{d.strftime('%B')} {d.day}, {d.year}"
    t = sub(r'<p class="meta">.*?</p>',
            f'<p class="meta">By Trending9ja Staff • <time datetime="{s["date"]}">{nice}</time> • {s["read"]} min read</p>',
            t, flags=re.S)
    paras = "".join(f"<p>{txt(p)}</p>" for p in s["paragraphs"])
    credit = f'<p class="credit">{txt(s["credit"])}</p>' if s.get("credit") else ""
    block = img_tag("../", s["id"], s["title"]) + credit + paras
    t = re.sub(r'(<p class="meta">.*?</p>\n).*?(\n<div class="ad-slot" data-slot="article"></div>)',
               lambda m: m.group(1) + block + m.group(2), t, count=1, flags=re.S)
    linked = {x["name"]: x["url"] for x in s.get("also_links", [])}
    extra = "".join(
        (f' · <a href="{esc(linked[n])}" target="_blank" rel="noopener">{txt(n)}</a>' if n in linked else f" · {txt(n)}")
        for n in s.get("also_sources", []))
    if s.get("source_url"):
        src = (f'<strong>Sources:</strong> <a href="{esc(s["source_url"])}" target="_blank" rel="noopener">'
               f'{txt(s["source_name"])}</a>{extra}')
    else:
        src = f'<strong>Sources:</strong> {txt(s["source_name"])}{extra}'
    t = re.sub(r'<p class="sources">.*?</p>', lambda m: f'<p class="sources">{src}</p>', t, count=1, flags=re.S)
    t = re.sub(r'<a class="back-btn" href="[^"]*">[^<]*</a>',
               lambda m: f'<a class="back-btn" href="../{pg}">← More {s["category"]} stories</a>', t, count=1)
    t = re.sub(r'<div class="trend-box">.*?</ul></div>', lambda m: trend_box(s["id"], today), t, count=1, flags=re.S)
    t = re.sub(r'<section class="related-wrap">.*?</section></section>', lambda m: related_section(s), t, count=1, flags=re.S)
    write(ROOT / "news" / f"{s['id']}.html", t)


def add_sitemap(sid):
    p = ROOT / "sitemap.xml"
    if not p.exists():
        return
    t = read(p)
    m = re.search(r"<loc>(https?://[^/<]+)", t)
    base = m.group(1) if m else CFG["canonical_base"]
    t = t.replace("</urlset>", f"<url><loc>{base}/news/{sid}.html</loc></url></urlset>")
    write(p, t)


CARDMETA = re.compile(r'<div class="card-meta">(?:<span class="new-badge">NEW</span> )?'
                      r'<time datetime="(\d{4}-\d{2}-\d{2})">([^<]*)</time> · [^<]*</div>')


def refresh_labels(today):
    """Keep 'Today / Yesterday / N days ago' and the NEW badge correct on listing pages."""
    def rep(m):
        days = (today - datetime.date.fromisoformat(m.group(1))).days
        badge = '<span class="new-badge">NEW</span> ' if days <= 3 else ""
        return (f'<div class="card-meta">{badge}<time datetime="{m.group(1)}">{m.group(2)}</time> · '
                f'{age_label(days)}</div>')
    for p in ROOT.glob("*.html"):
        t = read(p)
        t2 = CARDMETA.sub(rep, t)
        if t2 != t:
            write(p, t2)


def publish(s, today):
    """s needs: id,title,summary,category,region,paragraphs,source_name,source_url,date"""
    s["read"] = max(1, round(sum(len(p.split()) for p in s["paragraphs"]) / 200))
    (ROOT / "assets" / "img").mkdir(parents=True, exist_ok=True)
    out = ROOT / "assets" / "img" / f"{s['id']}.jpg"
    owner_credit = s.get("credit", "")
    s["credit"] = ""
    digest = None
    if s.get("local_image"):
        save_local_image(s["local_image"], out)
        s["credit"] = owner_credit
    elif CFG.get("use_source_images", True) and s.get("image_url") \
            and outlet_key(s["source_name"]) not in CFG.get("card_only_outlets", []):
        digest = download_image(s["image_url"], out)
    if s.get("local_image"):
        pass
    elif digest:
        IMG_HASHES.add(digest)
        s["credit"] = f"Photo: {s['source_name']}"
    else:
        got = None
        if CFG.get("commons_fallback", True) and s.get("image_query") and not s.get("sensitive"):
            got = commons_photo(s["image_query"], out)
        if got:
            IMG_HASHES.add(got["digest"])
            s["credit"] = got["credit"]
        else:
            make_card(s["title"], s["category"], out)
    add_card("index.html", s, today, '<div class="posts-main"><div class="posts-grid">', count=False)
    # index has no "(N stories)" counter, but its category tiles do
    bump_home(s["category"])
    add_card(CATS[s["category"]], s, today)
    if s["category"] == "Politics" and s.get("region"):
        add_card(REGION_PAGES[s["region"]], s, today)
    add_card("archive.html", s, today)
    build_story_page(s, today)
    add_sitemap(s["id"])



# --------------------------------------------------------------------------- one-time: Business category
BIZ_DESC = "Nigerian economy, markets, banking, oil and gas, companies and business news."
BIZ_FEEDS = [
    {"name": "Nairametrics", "url": "https://nairametrics.com/feed/", "hint": "Business: Nigerian economy and markets"},
    {"name": "BusinessDay", "url": "https://businessday.ng/feed/", "hint": "Business: Nigerian business news"},
    {"name": "Vanguard Business", "url": "https://www.vanguardngr.com/category/business/feed/", "hint": "Business news"},
    {"name": "BBC Business", "url": "https://feeds.bbci.co.uk/news/business/rss.xml", "hint": "Business: world economy and companies"},
]


def ensure_business_category(dry=False):
    """Adds the Business category to the live site once (safe to run again)."""
    if (ROOT / "business.html").exists() and "business.html" in read(ROOT / "index.html"):
        return False
    if dry:
        log("Business category is not on the site yet - it will be added on the next real run.")
        return False
    log("Adding the Business category ...")
    # 1) the category page, copied from the Tech/AI page
    if not (ROOT / "business.html").exists():
        t = read(ROOT / "tech-ai.html")
        h = t.index("</head>")
        head = t[:h].replace("tech-ai.html", "business.html").replace("Tech/AI News", "Business News")
        head = head.replace("Artificial intelligence, digital innovation and tech developments in Nigeria.", BIZ_DESC)
        body = t[h:]
        body = re.sub(r'<article class="post-card".*?</article>', "", body, flags=re.S)
        body = re.sub(r'<h1 class="sec-title">[^<]*</h1><p class="feed-sub">.*?</p>',
                      f'<h1 class="sec-title">Business</h1><p class="feed-sub">{BIZ_DESC} (0 stories)</p>'
                      '\n<p class="empty-note feed-sub">The first Business stories are being added - check back shortly.</p>',
                      body, count=1, flags=re.S)
        write(ROOT / "business.html", head + body)
    # 2) menu link (after Politics) on every page
    nav = re.compile(r'(<li><a href="((?:\.\./)?)politics\.html"(?: class=active)?>Politics</a></li>)')
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")):
        t = read(p)
        if "Business</a></li>" in t:
            continue
        t2 = nav.sub(lambda m: m.group(1) + f'<li><a href="{m.group(2)}business.html">Business</a></li>', t, count=1)
        if t2 != t:
            write(p, t2)
    # Business page: highlight its own menu item instead of Tech/AI
    b = read(ROOT / "business.html")
    b = b.replace(" class=active", "").replace('<a href="business.html">Business</a>', '<a href="business.html" class=active>Business</a>', 1)
    write(ROOT / "business.html", b)
    # 3) homepage tile and the "By topic" lists
    tile = re.compile(r'(<a class="category-card" href="politics\.html">.*?</a>)', re.S)
    topic = re.compile(r'(<li><a href="politics\.html">Politics<small>\d+ stories</small></a></li>)')
    for p in ROOT.glob("*.html"):
        t = read(p)
        t2 = t
        if 'href="business.html"><i class' not in t2:
            t2 = tile.sub(lambda m: m.group(1) + '<a class="category-card" href="business.html"><i class="fas fa-chart-line"></i>'
                          '<h3>Business</h3><small>0 stories</small></a>', t2, count=1)
        if ">Business<small>" not in t2:
            t2 = topic.sub(lambda m: m.group(1) + '<li><a href="business.html">Business<small>0 stories</small></a></li>', t2)
        if t2 != t:
            write(p, t2)
    # 4) sitemap
    sm = ROOT / "sitemap.xml"
    if sm.exists() and "business.html" not in read(sm):
        t = read(sm)
        m = re.search(r"<loc>(https?://[^/<]+)", t)
        base = m.group(1) if m else CFG["canonical_base"]
        write(sm, t.replace("</urlset>", f"<url><loc>{base}/business.html</loc></url></urlset>"))
    # 5) business news feeds
    fp = BOT / "feeds.json"
    data = json.load(open(fp, encoding="utf-8"))
    have = {f["url"] for f in data["feeds"]}
    added = [f for f in BIZ_FEEDS if f["url"] not in have]
    if added:
        data["feeds"] += added
        write(fp, json.dumps(data, indent=2, ensure_ascii=False))
    return True



def apply_card_overrides():
    """Replaces the picture of the stories listed in config 'force_card_ids' with the green headline card."""
    done = []
    for sid in CFG.get("force_card_ids", []):
        page = ROOT / "news" / f"{sid}.html"
        if not page.exists():
            continue
        t = read(page)
        if '<p class="credit">' not in t:
            continue  # already fixed
        title = html.unescape(re.sub(r"<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", t, re.S).group(1)))
        m = re.search(r'<span class="category-tag">([^<]+)', t)
        make_card(title, m.group(1) if m else "News", ROOT / "assets" / "img" / f"{sid}.jpg")
        write(page, re.sub(r'<p class="credit">[^<]*</p>', "", t, count=1))
        done.append(sid)
    return done



# --------------------------------------------------------------------------- admin-page jobs
INBOX = BOT / "inbox"


def save_local_image(path, out):
    from PIL import Image
    im = Image.open(path)
    im.load()
    im = _fit_ratio(im.convert("RGB"))
    if im.width > 1200:
        im = im.resize((1200, round(im.height * 1200 / im.width)), Image.LANCZOS)
    im.save(out, "JPEG", quality=88)


def job_file(job, key):
    """Resolve an uploaded file named in a job; it must live inside bot/inbox/."""
    name = (job.get("files") or {}).get(key) or key
    p = (ROOT / name).resolve()
    if INBOX.resolve() not in p.parents or not p.exists():
        raise ValueError(f"attached picture '{key}' was not found")
    return p


def set_credit(page_text, sid, credit):
    """credit None = leave, '' = remove, text = set."""
    if credit is None:
        return page_text
    if credit == "":
        return re.sub(r'<p class="credit">[^<]*</p>', "", page_text, count=1)
    new = f'<p class="credit">{txt(credit)}</p>'
    if '<p class="credit">' in page_text:
        return re.sub(r'<p class="credit">[^<]*</p>', lambda m: new, page_text, count=1)
    return re.sub(r'(<img src="\.\./assets/img/' + re.escape(sid) + r'\.jpg"[^>]*>)', lambda m: m.group(1) + new,
                  page_text, count=1)


CARD_RE = r'<article class="post-card" data-date="[^"]+">(?:(?!</article>).)*?href="(?:\.\./)?news/{id}\.html"(?:(?!</article>).)*</article>'



# --------------------------------------------------------------------------- approval queue for sharing
SHARE_TARGETS = ("telegram", "facebook", "instagram", "newsletter")


def queue_share(state, sid, title, category):
    """A new story is live on the site; it now waits for the owner's OK before it is shared."""
    if CFG.get("share_mode", "approve") == "auto":
        day = tz_now().date().isoformat()
        counts = state.setdefault("auto_count", {})
        for d in [d for d in counts if d != day]:
            counts.pop(d)
        if counts.get(day, 0) < CFG.get("auto_share_per_day", 10):
            counts[day] = counts.get(day, 0) + 1
            state.setdefault("approved_share", {})[sid] = list(CFG.get("auto_targets", ["telegram"]))
            return
        # daily limit reached: it stays on the site and waits for your OK
    pend = state.setdefault("pending_share", [])
    if not any(p["id"] == sid for p in pend):
        pend.append({"id": sid, "title": title, "category": category, "ts": tz_now().isoformat()})


def drop_from_share(state, ids):
    ids = set(ids)
    state["pending_share"] = [p for p in state.get("pending_share", []) if p["id"] not in ids]
    for sid in ids:
        state.get("approved_share", {}).pop(sid, None)


def job_share(job, state, today):
    ids = job.get("ids") or ([job["id"]] if job.get("id") else [])
    targets = [t for t in job.get("targets", []) if t in SHARE_TARGETS]
    n = 0
    for sid in ids:
        if not (ROOT / "news" / f"{sid}.html").exists():
            continue
        state["pending_share"] = [p for p in state.get("pending_share", []) if p["id"] != sid]
        if targets:
            state.setdefault("approved_share", {})[sid] = targets
            n += 1
    if not targets:
        return f"Skipped sharing for {len(ids)} stor{'y' if len(ids) == 1 else 'ies'}"
    return f"Approved {n} stor{'y' if n == 1 else 'ies'} for sharing to {', '.join(targets)}"


def write_review(state):
    """A small public file the Studio page reads to show the 'To review' list."""
    done = state.get("shared", {})
    recent = [{"id": i, "targets": sorted(t.keys())} for i, t in list(done.items())[-12:]]
    data = {"pending": state.get("pending_share", []), "approved": state.get("approved_share", {}),
            "targets": state.get("targets_available", ["telegram"]), "shared": recent, "updated": tz_now().isoformat()}
    write(BOT / "review.json", json.dumps(data, indent=1, ensure_ascii=False))


def job_post(job, state, today):
    cat = norm_cat(job.get("category"))
    if cat not in CATS:
        raise ValueError(f"category must be one of: {', '.join(CATS)}")
    title = clean_text(job.get("title", ""))
    body = (job.get("body") or "").strip()
    if len(title) < 8 or len(body) < 40:
        raise ValueError("a post needs a title and some text")
    region = job.get("region") if cat == "Politics" else None
    if cat == "Politics" and region not in REGION_PAGES:
        region = "Nigeria"
    paras = [clean_text(p) for p in re.split(r"\n\s*\n", body) if clean_text(p)]
    summary = clean_text(job.get("summary", "")) or (paras[0][:170].rsplit(" ", 1)[0] + "...")
    if job.get("rewrite"):
        try:
            r = validate(write_story({"source": job.get("source_name") or "Trending9ja", "hint": cat, "title": title}, body[:3500]))
            if r:
                title, summary, paras = r["title"], r["summary"], r["paragraphs"]
        except Exception as e:
            log("   (rewrite skipped:", e, ")")
    s = {"id": slugify(title, set()), "title": title, "summary": summary[:200], "category": cat, "region": region,
         "paragraphs": paras, "source_name": job.get("source_name") or "Trending9ja",
         "source_url": job.get("source_url") or "", "date": today.isoformat(), "sensitive": False,
         "credit": (job.get("credit") or "")}
    if job.get("image"):
        s["local_image"] = job_file(job, job["image"])
    publish(s, today)
    state["published"].append({"id": s["id"], "date": s["date"], "title": s["title"], "category": cat,
                               "ts": tz_now().isoformat()})
    queue_share(state, s["id"], s["title"], cat)
    return f"Published: {title} (`{s['id']}`)"


def job_image(job, state, today):
    sid = job.get("id", "")
    page = ROOT / "news" / f"{sid}.html"
    if not page.exists():
        raise ValueError(f"story '{sid}' not found")
    t = read(page)
    out = ROOT / "assets" / "img" / f"{sid}.jpg"
    if job.get("image"):
        save_local_image(job_file(job, job["image"]), out)
        credit = job.get("credit")
        what = "new picture"
    else:  # green headline card
        title = html.unescape(re.sub(r"<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", t, re.S).group(1)))
        m = re.search(r'<span class="category-tag">([^<]+)', t)
        make_card(title, m.group(1) if m else "News", out)
        credit = ""
        what = "headline card"
    write(page, set_credit(t, sid, credit))
    return f"Picture changed ({what}): `{sid}`"


def job_delete(job, state, today):
    sid = job.get("id", "")
    page = ROOT / "news" / f"{sid}.html"
    if page.exists():
        t = read(page)
        cat_m = re.search(r'<span class="category-tag">([^<]+)', t)
        cat = cat_m.group(1) if cat_m else ""
        page.unlink()
    else:  # already deleted by hand: still clean up the cards and lists
        arch = read(ROOT / "archive.html") if (ROOT / "archive.html").exists() else ""
        if f"news/{sid}.html" not in arch and f"news/{sid}.html" not in read(ROOT / "index.html"):
            raise ValueError(f"story '{sid}' not found")
        m = re.search(CARD_RE.format(id=re.escape(sid)), arch, re.S)
        c = re.search(r'class="category-tag">([^<]+)', m.group(0)) if m else None
        cat = c.group(1) if c else ""
    img = ROOT / "assets" / "img" / f"{sid}.jpg"
    if img.exists():
        img.unlink()
    rx = re.compile(CARD_RE.format(id=re.escape(sid)), re.S)
    li = re.compile(r'<li><a href="(?:\.\./)?news/' + re.escape(sid) + r'\.html">.*?</li>', re.S)
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")):
        x = read(p)
        y, n = rx.subn("", x)
        y = li.sub("", y)
        if n and p.parent == ROOT:
            y = re.sub(r"(\()(\d+)( stories\))", lambda m: m.group(1) + str(max(0, int(m.group(2)) - n)) + m.group(3), y, count=1)
            if p.name == "index.html" and cat:
                y = re.sub(r"(<h3>" + re.escape(cat) + r"</h3><small>)(\d+)( stories</small>)",
                           lambda m: m.group(1) + str(max(0, int(m.group(2)) - 1)) + m.group(3), y)
        if y != x:
            write(p, y)
    sm = ROOT / "sitemap.xml"
    if sm.exists():
        write(sm, re.sub(r"<url><loc>[^<]*/news/" + re.escape(sid) + r"\.html</loc></url>", "", read(sm)))
    state["published"] = [p for p in state["published"] if p["id"] != sid]
    drop_from_share(state, [sid])
    return f"Removed: `{sid}`"


def job_edit(job, state, today):
    sid = job.get("id", "")
    page = ROOT / "news" / f"{sid}.html"
    if not page.exists():
        raise ValueError(f"story '{sid}' not found")
    pairs = [(txt(r["old"]), txt(r["new"])) for r in job.get("replace", []) if r.get("old")]
    if not pairs:
        raise ValueError("nothing to change")
    t = read(page)
    for old, new in pairs:
        if old not in t:
            raise ValueError(f"the text '{old[:40]}' was not found in the story")
        t = t.replace(old, new)
    write(page, t)
    rx = re.compile(CARD_RE.format(id=re.escape(sid)), re.S)
    for p in ROOT.glob("*.html"):
        x = read(p)
        y = rx.sub(lambda m: _apply_pairs(m.group(0), pairs), x)
        if y != x:
            write(p, y)
    return f"Edited: `{sid}` ({len(pairs)} change{'s' if len(pairs) != 1 else ''})"


def _apply_pairs(block, pairs):
    for old, new in pairs:
        block = block.replace(old, new)
    return block


JOB_TYPES = {"post": job_post, "image": job_image, "delete": job_delete, "edit": job_edit, "share": job_share}


def process_jobs(state, today, dry):
    lines = []
    if not INBOX.exists():
        return lines
    files = sorted(INBOX.glob("*.json"))
    if files:
        lines.append(f"### Admin jobs: {len(files)}")
    log_p = BOT / "inbox_log.json"
    try:
        history = json.load(open(log_p, encoding="utf-8"))
    except Exception:
        history = []
    for p in files:
        try:
            job = json.load(open(p, encoding="utf-8"))
            kind = job.get("type", "")
            if kind == "run":
                msg = "Ran the bot on request"
            elif kind not in JOB_TYPES:
                raise ValueError(f"unknown job type '{kind}'")
            elif dry:
                msg = f"(dry run) would do: {kind}"
            else:
                msg = JOB_TYPES[kind](job, state, today)
            ok = True
        except Exception as e:
            ok, msg = False, f"FAILED - {str(e)[:200]}"
            job = {}
        lines.append(f"- {'OK' if ok else 'X'} {p.name}: {msg}")
        if not dry:
            history.append({"job": p.name, "ok": ok, "message": msg, "at": tz_now().isoformat()})
            for key in list((job.get("files") or {}).values()):
                f = (ROOT / key).resolve()
                if INBOX.resolve() in f.parents and f.exists():
                    f.unlink()
            p.unlink()
    if not dry and files:
        write(log_p, json.dumps(history[-60:], indent=1, ensure_ascii=False))
    return lines



# --------------------------------------------------------------------------- self-healing housekeeping
def remove_orphan_cards(state):
    """Removes cards (and sitemap entries) for stories whose page no longer exists, e.g. deleted by hand."""
    existing = {p.stem for p in (ROOT / "news").glob("*.html")}
    card = re.compile(r'<article class="post-card" data-date="[^"]+">(?:(?!</article>).)*?</article>', re.S)
    removed_ids, home_cats = set(), []
    for p in ROOT.glob("*.html"):
        t = read(p)
        gone = 0

        def check(m):
            nonlocal gone
            href = re.search(r'href="news/([^"]+)\.html"', m.group(0))
            if not href or href.group(1) in existing:
                return m.group(0)
            gone += 1
            removed_ids.add(href.group(1))
            if p.name == "index.html":
                c = re.search(r'class="category-tag">([^<]+)', m.group(0))
                if c:
                    home_cats.append(c.group(1))
            return ""
        t2 = card.sub(check, t)
        if gone:
            if p.name != "index.html":
                t2 = re.sub(r"(\()(\d+)( stories\))", lambda m: m.group(1) + str(max(0, int(m.group(2)) - gone)) + m.group(3), t2, count=1)
            write(p, t2)
    if home_cats:
        t = read(ROOT / "index.html")
        for c in home_cats:
            t = re.sub(r"(<h3>" + re.escape(c) + r"</h3><small>)(\d+)( stories</small>)",
                       lambda m: m.group(1) + str(max(0, int(m.group(2)) - 1)) + m.group(3), t, count=1)
        write(ROOT / "index.html", t)
    sm = ROOT / "sitemap.xml"
    if sm.exists():
        t = read(sm)
        gone_urls = [i for i in re.findall(r"/news/([^<]+)\.html</loc>", t) if i not in existing]
        for i in gone_urls:
            t = re.sub(r"<url><loc>[^<]*/news/" + re.escape(i) + r"\.html</loc></url>", "", t)
            removed_ids.add(i)
        if gone_urls:
            write(sm, t)
    if removed_ids:
        state["published"] = [p for p in state["published"] if p["id"] not in removed_ids]
        drop_from_share(state, removed_ids)
        log("Cleaned up deleted stories:", ", ".join(sorted(removed_ids)))
    return sorted(removed_ids)


def fix_business_nav():
    """Makes sure every page has the Business menu link (new story pages are built from an older template)."""
    if not (ROOT / "business.html").exists():
        return 0
    nav = re.compile(r'(<li><a href="((?:\.\./)?)politics\.html"(?: class=active)?>Politics</a></li>)')
    n = 0
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")):
        t = read(p)
        if "<nav" not in t or "Business</a></li>" in t:
            continue
        t2 = nav.sub(lambda m: m.group(1) + f'<li><a href="{m.group(2)}business.html">Business</a></li>', t, count=1)
        if t2 != t:
            write(p, t2)
            n += 1
    return n


def sync_topic_counts():
    """Copies the counts from the homepage tiles into every 'By topic' list so they agree."""
    idx = ROOT / "index.html"
    if not idx.exists():
        return
    counts = dict(re.findall(r"<h3>([^<]+)</h3><small>(\d+) stories</small>", read(idx)))
    if not counts:
        return
    li = re.compile(r'(<li><a href="[^"]+\.html">)([^<]+)(<small>)\d+( stories</small></a></li>)')
    for p in ROOT.glob("*.html"):
        t = read(p)
        t2 = li.sub(lambda m: m.group(1) + m.group(2) + m.group(3) + counts.get(m.group(2), "0") + m.group(4)
                    if m.group(2) in counts else m.group(0), t)
        if t2 != t:
            write(p, t2)



# --------------------------------------------------------------------------- one-time: no ads, Football -> Sports
SPORTS_FEEDS = [
    {"name": "Complete Sports", "url": "https://www.completesports.com/feed/", "hint": "Sports: Nigerian sports news"},
    {"name": "Vanguard Sports", "url": "https://www.vanguardngr.com/category/sports/feed/", "hint": "Sports: Nigerian sports news"},
    {"name": "Punch Sports", "url": "https://punchng.com/topics/sports/feed/", "hint": "Sports: Nigerian sports news"},
    {"name": "BBC Sport Africa", "url": "https://feeds.bbci.co.uk/sport/africa/rss.xml", "hint": "Sports: African sport"},
]
SPORTS_DESC = "Nigerian sports news: Super Eagles, Super Falcons, NPFL, athletics, boxing and more."
NG_SPORT = re.compile(
    r"nigeria|naija|super eagles|super falcons|flying eagles|golden eaglets|falconets|d.tigers|d.tigress|npfl|nff\b|"
    r"osimhen|lookman|iwobi|ndidi|chukwueze|onyeka|boniface|aribo|awoniyi|bassey|okoye|enyimba|remo stars|rivers united|"
    r"plateau united|shooting stars|kano pillars|rangers international|lagos|abuja|amusan|brume|oborodudu|joshua|team nigeria", re.I)


# only the Football category page - never a story whose file name happens to contain "football"
_FB_LINK = re.compile(r'(?<=["/])(?<!news/)football\.html')


def is_nigerian_sport(text):
    return bool(NG_SPORT.search(text or ""))


def _remove_balanced(t, start_pat, tag="div"):
    while True:
        m = re.search(start_pat, t)
        if not m:
            return t
        depth, end = 0, None
        for tm in re.finditer(r"<(/?)" + tag + r"\b[^>]*>", t[m.start():]):
            depth += -1 if tm.group(1) else 1
            if depth == 0:
                end = m.start() + tm.end()
                break
        if end is None:
            return t
        t = t[:m.start()] + t[end:]


def clean_page(t):
    """Removes the ESN advert and Monetag tag, and renames Football to Sports, in one page."""
    t = re.sub(r'<aside class="esn-side esn-ad".*?</aside>\s*', "", t, flags=re.S)
    t = re.sub(r'<section class="esn-banner-wrap esn-ad".*?</section>\s*', "", t, flags=re.S)
    t = _remove_balanced(t, r'<div class="esn-overlay esn-ad"')
    t = re.sub(r'<meta name="monetag" content="[^"]*">', "", t)
    t = _FB_LINK.sub("sports.html", t)
    t = t.replace("Super Eagles, AFCON and the African football headlines.", SPORTS_DESC)
    t = t.replace(">Football<", ">Sports<").replace("More Football stories", "More Sports stories")
    t = t.replace("Football News |", "Sports News |").replace("music, football, movies", "music, sports, movies")
    return t


def apply_site_changes(dry=False):
    """Once: remove ESN + Monetag, rename Football to Sports. Safe to run again."""
    idx = read(ROOT / "index.html")
    done = (ROOT / "sports.html").exists() and "esnPopup" not in idx
    if done:
        return False
    if dry:
        log("Site changes (no ads, Football -> Sports) will be applied on the next real run.")
        return False
    log("Removing ads and renaming Football to Sports ...")
    fb, sp = ROOT / "football.html", ROOT / "sports.html"
    if fb.exists() and not sp.exists() and "http-equiv=\"refresh\"" not in read(fb):
        write(sp, read(fb))
    pages = list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]
    for p in pages:
        if not p.exists():
            continue
        t = read(p)
        t2 = clean_page(t)
        if t2 != t:
            write(p, t2)
    # the old Football address now forwards to Sports
    base = CFG["canonical_base"]
    write(fb, '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Sports News | Trending9ja</title>'
              f'<link rel="canonical" href="{base}/sports.html"><meta http-equiv="refresh" content="0; url=sports.html">'
              '<meta name="robots" content="noindex"></head><body><p>This page has moved to <a href="sports.html">Sports</a>.</p></body></html>')
    sm = ROOT / "sitemap.xml"
    if sm.exists():
        write(sm, _FB_LINK.sub("sports.html", read(sm)))
    # scripts: Monetag + ESN popup out, featured card anchored to the top of the sidebar
    cfg = ROOT / "assets" / "config.js"
    t = read(cfg)
    t = re.sub(r"/\* ===== MONETAG ADS =====.*?\n\};", "var MONETAG_CONFIG = {};   /* Monetag removed */", t, count=1, flags=re.S)
    write(cfg, t)
    sj = ROOT / "assets" / "site.js"
    t = read(sj)
    a = t.find("  // ---- Monetag:")
    b = t.find("  // ---- cookie notice ----")
    if a >= 0 and b > a:
        t = t[:a] + t[b:]
    old = ("    var esn = document.querySelector('.side-col > .esn-side');\n"
           "    if (esn && inNews && location.pathname.indexOf(F.slug) === -1) esn.insertAdjacentHTML('afterend', card('feat-side'));")
    new = ("    var side = document.querySelector('.side-col');\n"
           "    if (side && inNews && location.pathname.indexOf(F.slug) === -1) side.insertAdjacentHTML('afterbegin', card('feat-side'));")
    t = t.replace(old, new)
    write(sj, t)
    logo = ROOT / "assets" / "esn-logo.jpg"
    if logo.exists():
        logo.unlink()
    # sports news feeds
    fp = BOT / "feeds.json"
    data = json.load(open(fp, encoding="utf-8"))
    have = {f["url"] for f in data["feeds"]}
    added = [f for f in SPORTS_FEEDS if f["url"] not in have]
    for f in data["feeds"]:
        if f.get("hint") == "Football":
            f["hint"] = "Sports (football)"
    if True:
        data["feeds"] += added
        write(fp, json.dumps(data, indent=2, ensure_ascii=False))
    return True



# --------------------------------------------------------------------------- pictures that are not ours
_IMG_AFTER_META = re.compile(r'(<p class="meta">(?:(?!</p>).)*</p>\s*)(<img\b[^>]*?\bsrc=")([^"]+)(")((?:[^>"]|"[^"]*")*>)(<p class="credit">[^<]*</p>)?', re.S)


def _own_host(url):
    from urllib.parse import urlparse
    host = urlparse(url).netloc.lower()
    return (not host) or host.endswith("trending9ja.com.ng") or host.endswith("github.io")


def cleanup_images(mode):
    """Stories that hotlink other sites' pictures (and, in mode 'all_source', stories using a source's photo)
    get the green headline card instead."""
    if mode not in ("hotlinks", "all_source"):
        return []
    outlets = set()
    try:
        outlets = {f["name"] for f in json.load(open(BOT / "feeds.json", encoding="utf-8"))["feeds"]}
    except Exception:
        pass
    swaps, fixed = set(), []
    for page in sorted((ROOT / "news").glob("*.html")):
        t = read(page)
        m = _IMG_AFTER_META.search(t)
        if not m:
            continue
        src, credit = m.group(3), m.group(6) or ""
        external = not _own_host(src)
        sourced = False
        if mode == "all_source" and not external:
            who = re.search(r"Photo: ([^<]+)", credit)
            sourced = bool(who and who.group(1).strip() in outlets)
        if not (external or sourced):
            continue
        sid = page.stem
        title_m = re.search(r"<h1>(.*?)</h1>", t, re.S)
        cat_m = re.search(r'<span class="category-tag">([^<]+)', t)
        title = html.unescape(re.sub(r"<[^>]+>", "", title_m.group(1))) if title_m else sid
        make_card(title, cat_m.group(1) if cat_m else "News", ROOT / "assets" / "img" / f"{sid}.jpg")
        new_src = f"../assets/img/{sid}.jpg"
        t = t[:m.start(2)] + m.group(2) + new_src + m.group(4) + m.group(5) + t[m.end():]
        t = re.sub(r'(<meta property="og:image" content=")[^"]*(">)',
                   lambda mm: mm.group(1) + f'{CFG["canonical_base"]}/assets/img/{sid}.jpg' + mm.group(2), t, count=1)
        write(page, t)
        if external:
            swaps.add(sid)
        fixed.append(sid)
    if swaps:  # the same pictures on cards in lists and related boxes
        card_img = re.compile(r'(href="((?:\.\./)?)news/([^"]+)\.html"[^>]*></a>\s*<img\b[^>]*?\bsrc=")([^"]+)(")')
        ids = set(swaps)

        def to_local(m):
            if m.group(3) not in ids or _own_host(m.group(4)):
                return m.group(0)
            return m.group(1) + f"{m.group(2)}assets/img/{m.group(3)}.jpg" + m.group(5)
        for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")):
            t = read(p)
            t2 = card_img.sub(to_local, t)
            if t2 != t:
                write(p, t2)
    return fixed



ALLOWED_LICENSE = re.compile(r"^(cc0|public domain|pd\b|cc[ -]by(-sa)? \d)", re.I)


def commons_photo(query, out):
    """A free-licence photo of the story's main subject from Wikimedia Commons, or None."""
    from urllib.parse import urlencode
    q = re.sub(r"[^\w' .-]", " ", query or "").strip()
    if len(q) < 4:
        return None
    params = {"action": "query", "format": "json", "generator": "search", "gsrsearch": q + " filetype:bitmap",
              "gsrnamespace": "6", "gsrlimit": "10", "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
              "iiurlwidth": "1200"}
    try:
        data = json.loads(http_get("https://commons.wikimedia.org/w/api.php?" + urlencode(params)).decode("utf-8", "ignore"))
    except Exception as e:
        log("   (Wikimedia search failed:", e, ")")
        return None
    pages = sorted(((data.get("query") or {}).get("pages") or {}).values(), key=lambda p: p.get("index", 99))
    toks = [t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) > 2]
    for pg in pages:
        info = (pg.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not ALLOWED_LICENSE.search(lic) or info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        if (info.get("width") or 0) < 800:
            continue
        desc = re.sub(r"<[^>]+>", " ", (meta.get("ImageDescription") or {}).get("value", "")).lower()
        if not all(t in pg.get("title", "").lower() or t in desc for t in toks):
            continue
        digest = download_image(info.get("thumburl") or info.get("url"), out)
        if not digest:
            continue
        artist = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", "")))).strip()[:60]
        return {"digest": digest, "credit": f"Photo: {artist or 'Unknown author'} / Wikimedia Commons ({lic})"}
    return None


def thin_stories(min_words):
    out = []
    for page in sorted((ROOT / "news").glob("*.html")):
        t = read(page)
        m = re.search(r'<p class="meta">.*?</p>(.*?)<div class="ad-slot" data-slot="article">', t, re.S)
        if not m:
            continue
        words = sum(len(re.sub(r"<[^>]+>", "", p).split()) for p in re.findall(r"<p>(.*?)</p>", m.group(1), re.S))
        if words < min_words:
            out.append((page.stem, words))
    return sorted(out, key=lambda x: x[1])



# --------------------------------------------------------------------------- Google AdSense tags
ADSENSE_RE = re.compile(r"^ca-pub-\d{10,20}$")
_AD_META = re.compile(r'<meta name="google-adsense-account" content="[^"]*">')
_AD_SCRIPT = re.compile(r'<script async src="https://pagead2\.googlesyndication\.com/pagead/js/adsbygoogle\.js\?client=[^"]*" crossorigin="anonymous"></script>')


def apply_adsense():
    """Puts the AdSense verification code straight into every page's HTML (what Google's crawler reads)."""
    client = (CFG.get("adsense_client") or "").strip()
    if not client:  # not using AdSense: remove the tags from every page
        gone = 0
        for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]:
            if p.exists():
                t = read(p)
                t2 = _AD_SCRIPT.sub("", _AD_META.sub("", t))
                if t2 != t:
                    write(p, t2)
                    gone += 1
        return gone or None
    if not ADSENSE_RE.match(client):
        log("!! adsense_client in config.json is not a valid publisher ID (it looks like ca-pub-1234567890123456)")
        return None
    tags = (f'<meta name="google-adsense-account" content="{client}">'
            f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={client}" '
            'crossorigin="anonymous"></script>')
    changed = 0
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]:
        if not p.exists():
            continue
        t = read(p)
        if "<head>" not in t:
            continue
        if 'name="robots" content="noindex' in t:      # private pages (e.g. Studio) get no ad code
            t3 = _AD_SCRIPT.sub("", _AD_META.sub("", t))
            if t3 != t:
                write(p, t3)
                changed += 1
            continue
        if f'content="{client}"' in t and f"client={client}\"" in t:
            continue
        t2 = _AD_META.sub("", t)
        t2 = _AD_SCRIPT.sub("", t2)
        t2 = t2.replace("<head>", "<head>" + tags, 1)
        write(p, t2)
        changed += 1
    ads = ROOT / "ads.txt"
    line = f"google.com, pub-{client[len('ca-pub-'):]}, DIRECT, f08c47fec0942fa0\n"
    if not ads.exists() or read(ads) != line:
        write(ads, line)
        changed += 1
    return changed



# --------------------------------------------------------------------------- newsletter signup box (Kit)
# built in, so the box still appears if config.json is an older copy
KIT_UID_DEFAULT = "2c98cd0619"
KIT_SRC_DEFAULT = "https://trending9ja-com-ng.kit.com/2c98cd0619/index.js"
SIGNUP_CSS = """
/* ===== newsletter signup ===== */
.signup-box{max-width:560px;margin:3rem auto 0;padding:1.4rem 1.2rem;background:#fff;border:2px solid #006640;border-radius:14px;text-align:center}
.signup-box h3{margin:0 0 .4rem;color:#006640;font-size:1.25rem}
.signup-box p{margin:.2rem 0 .8rem;color:#444}
.signup-box .signup-note{font-size:.78rem;color:#777;margin:.8rem 0 0}
"""
_SIGNUP_RE = re.compile(r'<section class="signup-box" id="newsletter">.*?</section>', re.S)
PRIVACY_NEWSLETTER = ("<h2>Email newsletter</h2><p>If you subscribe to our newsletter, we store your email address with our "
                      "email provider, Kit, so we can send you our top stories. You can unsubscribe at any time using the link "
                      "in every email, and we will then stop emailing you. We do not sell your email address.</p>")


def apply_newsletter():
    """Puts the Kit signup box above the footer of every page (and in the template for new stories)."""
    uid = (CFG.get("kit_form_uid") or KIT_UID_DEFAULT).strip()
    src = (CFG.get("kit_form_src") or KIT_SRC_DEFAULT).strip()
    if not uid or not src.startswith("https://"):
        return None

    def box(prefix):
        return ('<section class="signup-box" id="newsletter"><h3>Get the top stories in your inbox</h3>'
                "<p>Nigeria's trending news, politics and entertainment, straight to your email.</p>"
                f'<script async data-uid="{uid}" src="{src}"></script>'
                f'<p class="signup-note">By subscribing you agree to our <a href="{prefix}privacy.html">Privacy Policy</a>. '
                "Unsubscribe any time.</p></section>")
    changed = 0
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]:
        if not p.exists():
            continue
        t = read(p)
        if "<footer>" not in t or 'name="robots" content="noindex' in t:
            continue
        if f'data-uid="{uid}"' in t and f'src="{src}"' in t:
            continue
        prefix = "../" if p.parent.name in ("news", "bot") else ""
        t2 = _SIGNUP_RE.sub("", t)
        t2 = t2.replace("<footer>", box(prefix) + "<footer>", 1)
        write(p, t2)
        changed += 1
    css = ROOT / "assets" / "style.css"
    if css.exists() and "newsletter signup" not in read(css):
        write(css, read(css) + SIGNUP_CSS)
        changed += 1
    # the older Brevo box (config.js + site.js) is switched off, so visitors see only the Kit box
    cj = ROOT / "assets" / "config.js"
    if cj.exists():
        tj = read(cj)
        m = re.search(r"(var NEWSLETTER_CONFIG = \{\s*action: ')([^']*)(')", tj)
        if m and m.group(2):
            write(cj, tj[:m.start(2)] + tj[m.end(2):])
            changed += 1
    pv = ROOT / "privacy.html"
    if pv.exists() and "Email newsletter" not in read(pv) and "<h2>Your rights</h2>" in read(pv):
        write(pv, read(pv).replace("<h2>Your rights</h2>", PRIVACY_NEWSLETTER + "<h2>Your rights</h2>", 1))
        changed += 1
    return changed



# --------------------------------------------------------------------------- keeping the whole site consistent
_CARD_BLOCK = re.compile(r'<article class="post-card" data-date="([^"]+)">(?:(?!</article>).)*?</article>', re.S)
SOCIAL_NAMES = [("x.com", "X"), ("twitter.com", "X"), ("instagram.com", "Instagram"), ("facebook.com", "Facebook"),
                ("tiktok.com", "TikTok"), ("youtube.com", "YouTube"), ("t.me", "Telegram")]


def _page_meta(sid):
    t = read(ROOT / "news" / f"{sid}.html")
    h1 = re.search(r"<h1>(.*?)</h1>", t, re.S)
    cat = re.search(r'class="category-tag">([^<]+)', t)
    day = re.search(r'article-layout" data-date="([^"]+)"', t)
    if not (h1 and cat and day):
        return None, t
    d = re.search(r'<meta name="description" content="([^"]*)"', t)
    r = re.search(r'class="region-chip">([^<]+)', t)
    return {"id": sid, "title": html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip(),
            "summary": html.unescape(d.group(1)) if d else "", "category": cat.group(1),
            "region": r.group(1) if r else None, "date": day.group(1)}, t


def _ensure_picture(meta, t):
    """Every story gets assets/img/<id>.jpg (copy of its own picture, or a headline card)."""
    sid, target = meta["id"], ROOT / "assets" / "img" / f"{meta['id']}.jpg"
    m = re.search(r'<p class="meta">(?:(?!</p>).)*</p>\s*<img\b[^>]*?\bsrc="([^"]+)"', t, re.S)
    if target.exists():
        return
    if m and not m.group(1).startswith("http"):
        src = (ROOT / "news" / m.group(1)).resolve()
        if src.exists():
            target.write_bytes(src.read_bytes())
            return
    make_card(meta["title"], meta["category"], target)
    if not m:  # the story page had no picture at all: give it the card
        page = ROOT / "news" / f"{sid}.html"
        t2 = re.sub(r'(<p class="meta">(?:(?!</p>).)*</p>\s*)', lambda mm: mm.group(1) + img_tag("../", sid, meta["title"]) + "\n",
                    t, count=1, flags=re.S)
        if t2 != t:
            write(page, t2)


def _insert_sorted(path, meta, today):
    t = read(path)
    cards = list(_CARD_BLOCK.finditer(t))
    pos = next((m.start() for m in cards if m.group(1) < meta["date"]), None)
    if pos is None:
        if cards:
            pos = cards[-1].end()
        else:
            i = t.find('<div class="posts-grid">')
            if i < 0:
                return False
            pos = i + len('<div class="posts-grid">')
    write(path, t[:pos] + card_html(meta, today) + t[pos:])
    return True


def reconcile_listings(today):
    """Stories that exist but are missing from the archive / category / region lists get their cards."""
    added = []
    for page in sorted((ROOT / "news").glob("*.html")):
        meta, t = _page_meta(page.stem)
        if not meta or meta["category"] not in CATS:
            continue
        targets = ["archive.html", CATS[meta["category"]]]
        if meta["category"] == "Politics" and meta["region"] in REGION_PAGES:
            targets.append(REGION_PAGES[meta["region"]])
        todo = [x for x in targets if (ROOT / x).exists() and f"news/{page.stem}.html" not in read(ROOT / x)]
        if not todo:
            continue
        _ensure_picture(meta, t)
        for x in todo:
            _insert_sorted(ROOT / x, meta, today)
        added.append(page.stem)
    return added


def remove_dead_links_in_news():
    """Related-story boxes and 'Latest' lists inside story pages must not point at deleted stories."""
    existing = {p.stem for p in (ROOT / "news").glob("*.html")}
    li = re.compile(r'<li><a href="(?:\.\./)?news/([^"]+)\.html">.*?</li>', re.S)
    n = 0
    for p in (ROOT / "news").glob("*.html"):
        t = read(p)

        def drop(m):
            href = re.search(r'href="(?:\.\./)?news/([^"]+)\.html"', m.group(0))
            return "" if href and href.group(1) not in existing else m.group(0)
        t2 = _CARD_BLOCK.sub(drop, t)
        t2 = li.sub(lambda m: "" if m.group(1) not in existing else m.group(0), t2)
        if t2 != t:
            write(p, t2)
            n += 1
    return n


def sync_counts():
    """Story counts come from what is really on each list, so they can never drift."""
    def cards(p):
        return len(_CARD_BLOCK.findall(read(ROOT / p)))
    for pg in ["archive.html"] + list(CATS.values()) + list(REGION_PAGES.values()):
        if (ROOT / pg).exists():
            t = read(ROOT / pg)
            t2 = re.sub(r"\(\d+ stories\)", f"({cards(pg)} stories)", t, count=1)
            if t2 != t:
                write(ROOT / pg, t2)
    idx = ROOT / "index.html"
    t = read(idx)
    for cat, pg in CATS.items():
        if (ROOT / pg).exists():
            t = re.sub(r"(<h3>" + re.escape(cat) + r"</h3><small>)\d+( stories</small>)", lambda m: m.group(1) + str(cards(pg)) + m.group(2), t)
    write(idx, t)
    sync_topic_counts()


def sync_sitemap():
    sm = ROOT / "sitemap.xml"
    if not sm.exists():
        return 0
    t = read(sm)
    m = re.search(r"<loc>(https?://[^/<]+)", t)
    base = m.group(1) if m else CFG["canonical_base"]
    first = t.find("<url>")
    if first < 0:
        return 0
    keep, have = [], set()
    for u in re.findall(r"<url>.*?</url>", t, re.S):
        loc = re.search(r"<loc>([^<]*)</loc>", u).group(1)
        f = loc[len(base):].lstrip("/") or "index.html"
        if (ROOT / f).exists() and f != "football.html":
            keep.append(u)
            have.add(f)
    wanted = []
    for p in sorted(ROOT.glob("*.html")) + sorted((ROOT / "news").glob("*.html")):
        f = p.relative_to(ROOT).as_posix()
        head = read(p)[:3000]
        if f == "football.html" or 'name="robots" content="noindex' in head:
            continue
        wanted.append(f)
    added = 0
    for f in wanted:
        if f not in have:
            keep.append(f"<url><loc>{base}/{'' if f == 'index.html' else f}</loc></url>")
            added += 1
    new = t[:first] + "".join(keep) + "</urlset>\n"
    removed = len(re.findall(r"<url>", t)) - (len(keep) - added)
    if new != t:
        write(sm, new)
    return added + max(0, removed)


def remove_orphan_images():
    corpus = []
    for pat in ("*.html", "news/*.html", "assets/*.js", "assets/*.css", "bot/story_template.html"):
        for p in ROOT.glob(pat):
            corpus.append(read(p))
    blob = "\n".join(corpus)
    img_dir = ROOT / "assets" / "img"
    dead = [f for f in img_dir.glob("*") if f.is_file() and f.name not in blob]
    if len(dead) > 60:   # something is off: do not delete blindly
        log("!! too many unused pictures to delete safely:", len(dead))
        return 0
    for f in dead:
        f.unlink()
    return len(dead)


def clean_strays():
    n = 0
    if INBOX.exists():
        for f in INBOX.iterdir():
            if f.is_file() and f.suffix != ".json":
                f.unlink()
                n += 1
    return n


def remove_configured_stories(state, today):
    ids = CFG.get("remove_story_ids") or []
    done = []
    for sid in ids:
        sid = str(sid).strip().replace("https://trending9ja.com.ng/news/", "").replace(".html", "")
        if (ROOT / "news" / f"{sid}.html").exists():
            try:
                job_delete({"id": sid}, state, today)
                done.append(sid)
            except Exception as e:
                log("   could not remove", sid, e)
    if ids:
        cp = BOT / "config.json"
        data = json.load(open(cp, encoding="utf-8"))
        data["remove_story_ids"] = []
        write(cp, json.dumps(data, indent=2, ensure_ascii=False))
    return done


def apply_content_fixes(state, today):
    """Placeholder text and out-of-date wording on the About, Contact, Terms and Privacy pages."""
    notes = []
    c = ROOT / "contact.html"
    if c.exists():
        t = read(c)
        email = (CFG.get("contact_email") or "").strip()
        if "[YOUR CONTACT EMAIL HERE]" in t:
            if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                t = t.replace("<strong>[YOUR CONTACT EMAIL HERE]</strong>",
                              f'<strong><a href="mailto:{email}">{email}</a></strong>')
            else:
                notes.append('The Contact page still shows a placeholder for your email. Add "contact_email" to bot/config.json.')
        if re.search(r"<p>\[Add your X[^\]]*\]</p>", t):
            foot = read(ROOT / "index.html")
            foot = foot[foot.find("<footer>"):]
            links, seen = [], set()
            for u in re.findall(r'href="(https?://[^"]+)"', foot):
                for dom, name in SOCIAL_NAMES:
                    if re.search(r"(^|//|\.)" + re.escape(dom) + r"/", u) and name not in seen:
                        seen.add(name)
                        links.append(f'<a href="{u}" target="_blank" rel="noopener">{name}</a>')
            if links:
                t = re.sub(r"<p>\[Add your X[^\]]*\]</p>", lambda m: "<p>" + " &middot; ".join(links) + "</p>", t, count=1)
        write(c, t)
    changed = False
    tp = ROOT / "terms.html"
    if tp.exists():
        t = read(tp)
        t2 = t.replace(", including Google AdSense ads and promotions for the Entrepreneur Support Network", ", including Google AdSense ads")
        if t2 != t:
            write(tp, t2)
            changed = True
    ab = ROOT / "about.html"
    if ab.exists():
        t = read(ab)
        t2 = t.replace("covering politics, football, music, movies, health, tech/AI",
                       "covering politics, business, sports, entertainment, music, movies, health, tech/AI")
        if t2 != t:
            write(ab, t2)
    if changed or not state.get("policy_dates_v1"):
        stamp = f"Last updated: {today.day} {today.strftime('%B %Y')}"
        for pg in ("terms.html", "privacy.html"):
            p = ROOT / pg
            if p.exists():
                t = read(p)
                write(p, re.sub(r"Last updated: [0-9]{1,2} [A-Za-z]+ [0-9]{4}", stamp, t, count=1))
        state["policy_dates_v1"] = True
    return notes



# --------------------------------------------------------------------------- Monetag (ads) - controlled from bot/config.json
MONETAG_JS = "  // ---- Monetag (bot-managed) ----\n  (function () {\n    var M = window.MONETAG_CONFIG || {};\n    if (!M.enabled) return;\n    var path = location.pathname;\n    if (/(^|\\/)(about|contact|privacy|terms)\\.html$/.test(path)) return;      // no ads on the policy pages\n    var inNews = path.indexOf('/news/') >= 0;\n    var isHome = path === '/' || /(^|\\/)index\\.html$/.test(path) || /\\/Trending-9ja\\/?$/.test(path);\n    var art = document.getElementsByClassName('full-post')[0];\n    if (inNews) {\n      if (!art) return;\n      var words = (art.textContent || '').replace(/\\s+/g, ' ').trim().split(' ').length;\n      if (words < (M.minWords || 150)) return;                                  // thin pages get no ads\n    }\n    var S = M.sponsored || {}, L = M.layout || {};\n    var texts = (S.texts && S.texts.length) ? S.texts : [S.text || 'Learn more'], tix = 0;\n    function nextText() { return texts[(tix++) % texts.length]; }\n    function urlFor(slot) { return (S.urls && S.urls[slot]) || S.url; }\n    function has(e, re) { return re.test((e && e.className) || ''); }\n    function mk(tag, cls, text) { var e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; }\n    function link(slot, cls) {\n      var a = mk('a', cls, nextText()); a.href = urlFor(slot); a.target = '_blank'; a.rel = 'sponsored nofollow noopener'; return a;\n    }\n    function strip(slot) { var d = mk('div', 'ad-strip'); d.appendChild(mk('span', 'ad-label', S.label || 'Sponsored')); d.appendChild(link(slot, 'ad-link')); return d; }\n    function box(slot, extra) {\n      var d = mk('div', 'ad-box' + (extra ? ' ' + extra : '')); d.appendChild(mk('span', 'ad-label', S.label || 'Sponsored'));\n      d.appendChild(link(slot, 'ad-link')); d.appendChild(mk('span', 'ad-go', 'Learn more \\u2192')); return d;\n    }\n    function line(slot) {\n      var d = mk('div', 'sponsor-line'); d.appendChild(mk('span', '', S.label || 'Sponsored')); d.appendChild(link(slot, '')); return d;\n    }\n    function feedCard() {\n      var c = mk('article', 'post-card sponsored-card');\n      var a = mk('a', 'card-link'); a.href = urlFor('feed'); a.target = '_blank'; a.rel = 'sponsored nofollow noopener'; a.setAttribute('aria-label', S.label || 'Sponsored');\n      var b = mk('div', 'post-content'); b.appendChild(mk('span', 'category-tag', S.label || 'Sponsored'));\n      c.appendChild(a); c.appendChild(mk('div', 'ph sp-ph', nextText())); c.appendChild(b); return c;\n    }\n    function after(node, el) { if (node && node.parentNode) node.parentNode.insertBefore(el, node.nextSibling); }\n    function skip(p) {\n      for (var e = p; e && e !== art; e = e.parentNode) {\n        if (has(e, /(^|\\s)(prev-box|listen-box|share|update-box|nl-box|signup-box|related|sources|credit|meta)(\\s|$)/)) return true;\n      }\n      return false;\n    }\n    if (S.url) {\n      var hdr = document.getElementsByTagName('header')[0];\n      if (L.topStrip) after(hdr, strip('top'));\n      if (inNews) {\n        var ps = [].filter.call(art.getElementsByTagName('p'), function (p) { return !skip(p); });\n        var marks = Array.isArray(L.inArticleAfter) ? L.inArticleAfter : [3], seen = {}, targets = [];\n        marks.forEach(function (n) { var p = ps[Math.min(n, ps.length) - 1]; if (p && !seen[n]) { seen[n] = 1; targets.push(p); } });\n        if (L.afterStory && ps.length > 5) targets.push(ps[ps.length - 1]);\n        targets.forEach(function (p, i) { after(p, line(i === targets.length - 1 && L.afterStory ? 'end' : 'article' + i)); });\n        var rel = document.getElementsByClassName('related-wrap')[0];\n        if (L.beforeRelated && rel && rel.parentNode) rel.parentNode.insertBefore(box('related', 'ad-wide'), rel);\n      }\n      var side = document.getElementsByClassName('side-col')[0];\n      if (side && L.sidebar > 0) {\n        side.insertBefore(box('side1', 'ad-sticky'), side.firstChild);\n        if (L.sidebar > 1) side.appendChild(box('side2'));\n      }\n      if (!inNews) {\n        var grids = document.getElementsByClassName('posts-grid');\n        var shown = grids[0] ? [].filter.call(grids[0].children, function (c) { return has(c, /(^|\\s)post-card(\\s|$)/) && c.style.display !== 'none'; }) : [];\n        if (L.homeBannerAfterCards > 0 && shown.length >= L.homeBannerAfterCards) after(shown[L.homeBannerAfterCards - 1], box('home', 'ad-wide'));\n        var placed = 0, max = L.feedMax || 2;\n        for (var g = 0; g < grids.length && L.feedEvery > 0 && placed < max; g++) {\n          var cards = [].filter.call(grids[g].children, function (c) { return has(c, /(^|\\s)post-card(\\s|$)/) && c.style.display !== 'none'; });\n          for (var i = L.feedEvery - 1; i < cards.length && placed < max; i += L.feedEvery) { after(cards[i], feedCard()); placed++; }\n        }\n      }\n      var ft = document.getElementsByTagName('footer')[0];\n      if (L.footerStrip && ft && ft.parentNode) ft.parentNode.insertBefore(strip('footer'), ft);\n      var closed = false; try { closed = !!sessionStorage.getItem('adAnchorClosed'); } catch (e) { /* private mode */ }\n      if (L.mobileAnchor && !closed && (window.innerWidth || 1024) <= 700 && document.body) {\n        var an = mk('div', 'ad-anchor'); an.appendChild(mk('span', 'ad-label', S.label || 'Sponsored')); an.appendChild(link('anchor', 'ad-link'));\n        var x = mk('button', 'ad-close', '\\u00d7'); x.setAttribute('aria-label', 'Close');\n        x.onclick = function () { if (an.parentNode) an.parentNode.removeChild(an); document.body.style.paddingBottom = ''; try { sessionStorage.setItem('adAnchorClosed', '1'); } catch (e) { /* ignore */ } };\n        an.appendChild(x); document.body.appendChild(an); document.body.style.paddingBottom = '64px';\n      }\n    }\n    (M.zones || []).forEach(function (z) {\n      if (!z || !z.zone || !z.src) return;\n      var on = z.on || 'story_open';\n      if (on === 'story_open' && !inNews) return;\n      if (on === 'home' && !isHome) return;\n      var sc = document.createElement('script'); sc.dataset.zone = z.zone; sc.src = z.src; sc.async = true;\n      (document.body || document.documentElement).appendChild(sc);\n    });\n  })();\n  // ---- end Monetag ----\n"
MONETAG_CSS = '\n/* ===== ad layout ===== */\n.ad-strip{display:flex;gap:.6rem;align-items:center;justify-content:center;padding:.45rem 1rem;background:#f4f7f5;border-bottom:1px solid #dbe4df;font-size:.88rem}\n.ad-label{font-size:.68rem;text-transform:uppercase;letter-spacing:.06em;color:#777}\n.ad-link{color:#006640;font-weight:600;text-decoration:none}\n.ad-link:hover{text-decoration:underline}\n.ad-box{display:flex;flex-direction:column;gap:.35rem;padding:1rem;background:#fff;border:1px solid #dbe4df;border-radius:12px;text-align:center}\n.ad-box .ad-link{font-size:1.05rem}\n.ad-box .ad-go{font-size:.85rem;color:#777}\n.ad-wide{margin:1.2rem 0;grid-column:1 / -1}\n.ad-sticky{position:sticky;top:1rem}\n.ad-anchor{position:fixed;left:0;right:0;bottom:0;z-index:50;display:flex;gap:.6rem;align-items:center;justify-content:center;padding:.7rem 2.6rem .7rem 1rem;background:#fff;border-top:1px solid #dbe4df;box-shadow:0 -2px 10px rgba(0,0,0,.12);font-size:.92rem}\n.ad-anchor .ad-close{position:absolute;right:.4rem;top:50%;transform:translateY(-50%);width:34px;height:34px;border:0;background:transparent;font-size:1.5rem;color:#555;cursor:pointer}\n@media(min-width:701px){.ad-anchor{display:none}}\n'
_MT_META = re.compile(r'<meta name="monetag" content="[^"]*">')


def _monetag_block(m):
    s_ = m.get("sponsored") or {}
    L = m.get("layout") or {}
    texts = s_.get("texts") or ([s_["text"]] if s_.get("text") else ["Learn more"])
    after = L.get("in_article_after")
    if after is None:
        after = [int(s_.get("after_paragraph", 3))]
    obj = {"enabled": bool(m.get("enabled"))}
    if obj["enabled"]:
        obj.update({
            "minWords": int(m.get("min_story_words", 150)),
            "sponsored": {"url": s_.get("url", ""), "label": s_.get("label", "Sponsored"), "texts": texts,
                          "urls": {k: v for k, v in (s_.get("urls") or {}).items() if str(v).startswith("https://")}},
            "layout": {"topStrip": bool(L.get("top_strip", False)),
                       "homeBannerAfterCards": int(L.get("home_banner_after_cards", 0)),
                       "feedEvery": int(L.get("feed_every", s_.get("feed_every", 0))),
                       "feedMax": int(L.get("feed_max", s_.get("feed_max", 2))),
                       "sidebar": int(L.get("sidebar", 0)),
                       "inArticleAfter": [int(x) for x in after],
                       "afterStory": bool(L.get("after_story", s_.get("after_story", True))),
                       "beforeRelated": bool(L.get("before_related", False)),
                       "mobileAnchor": bool(L.get("mobile_anchor", False)),
                       "footerStrip": bool(L.get("footer_strip", False))},
            "zones": [{"zone": str(z.get("zone", "")), "src": z.get("src", ""), "on": z.get("on", "story_open")}
                      for z in (m.get("zones") or [])
                      if z.get("zone") and str(z.get("src", "")).startswith("https://") and z.get("on", "story_open") != "off"]})
    return ("/* ===== MONETAG (managed by the bot - edit bot/config.json, not this file) ===== */\n"
            "var MONETAG_CONFIG = " + json.dumps(obj, indent=2, ensure_ascii=False) + ";\n/* ===== END MONETAG ===== */")


def apply_monetag():
    """Writes the Monetag settings from bot/config.json into the site: config.js, the loader in site.js,
    the verification tag in every page. 'enabled': false switches everything off again."""
    m = CFG.get("monetag")
    if m is None:
        return None
    changed = 0
    block = _monetag_block(m)
    cj = ROOT / "assets" / "config.js"
    if cj.exists():
        t = read(cj)
        if "===== MONETAG (managed" in t:
            new = re.sub(r"/\* ===== MONETAG \(managed.*?===== END MONETAG ===== \*/", lambda _: block, t, flags=re.S)
        else:
            new = re.sub(r"/\* ===== MONETAG ADS =====.*?\n\};", lambda _: block, t, count=1, flags=re.S)
            if new == t:
                new = re.sub(r"var MONETAG_CONFIG = \{\};[^\n]*", lambda _: block, t, count=1)
            if new == t:
                new = t.rstrip() + "\n\n" + block + "\n"
        if new != t:
            write(cj, new)
            changed += 1
    sj = ROOT / "assets" / "site.js"
    if sj.exists():
        t = read(sj)
        if "// ---- Monetag (bot-managed) ----" in t:
            new = re.sub(r"  // ---- Monetag \(bot-managed\) ----.*?  // ---- end Monetag ----\n", lambda _: MONETAG_JS, t, flags=re.S)
        else:
            i = t.find("  // ---- cookie notice ----")
            new = (t[:i] + MONETAG_JS + "\n" + t[i:]) if i >= 0 else t + "\n" + MONETAG_JS
        if new != t:
            write(sj, new)
            changed += 1
    css = ROOT / "assets" / "style.css"
    if css.exists() and "===== ad layout =====" not in read(css):
        write(css, read(css) + MONETAG_CSS)
        changed += 1
    tag = (m.get("verification_meta") or "").strip()
    want = f'<meta name="monetag" content="{tag}">' if (m.get("enabled") and tag) else ""
    for p in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]:
        if not p.exists():
            continue
        t = read(p)
        if "<head>" not in t or 'name="robots" content="noindex' in t:
            continue
        cur = _MT_META.findall(t)
        if (want and cur == [want]) or (not want and not cur):
            continue
        new = _MT_META.sub("", t)
        if want:
            new = new.replace("<head>", "<head>" + want, 1)
        if new != t:
            write(p, new)
            changed += 1
    return changed



# --------------------------------------------------------------------------- theme: green screen, floating header
THEME_CSS = '\n/* ===== THEME SKIN (managed by the bot - edit bot/config.json, not this file) ===== */\nhtml{background:#004d33}\nbody{background-color:#005a39;background-image:radial-gradient(1100px 520px at 12% -8%,rgba(0,168,107,.55),transparent 62%),radial-gradient(900px 480px at 100% 6%,rgba(0,135,81,.5),transparent 60%),linear-gradient(180deg,#006640 0%,#005a39 45%,#00432b 100%);background-attachment:fixed;background-repeat:no-repeat;min-height:100vh}\nheader{position:sticky;top:12px;z-index:1000;margin:12px auto 0;width:calc(100% - 24px);max-width:1240px;border-radius:22px;background:linear-gradient(150deg,#ffffff 0%,#eef6f1 100%);box-shadow:0 22px 40px rgba(0,0,0,.38),0 6px 14px rgba(0,0,0,.22),inset 0 1px 0 #fff,inset 0 -4px 0 rgba(0,102,64,.2);perspective:1000px;--hy:0%;--rx:0deg;--ry:0deg;transform:translate3d(0,var(--hy),0) rotateX(var(--rx)) rotateY(var(--ry));transition:transform .35s ease,opacity .3s ease}\nheader.hdr-hidden{--hy:-175%;opacity:0;pointer-events:none}\n.nav-container{padding:.6rem 1.4rem;transform-style:preserve-3d}\n.logo img{height:52px;border-radius:10px;filter:drop-shadow(0 6px 8px rgba(0,0,0,.25))}\nnav ul{flex-wrap:wrap;gap:.3rem .6rem;justify-content:center}\nnav a{display:inline-block;padding:.4rem .8rem;border-radius:999px;transition:background .25s,color .25s,transform .25s}\nnav a:hover{background:rgba(0,135,81,.12);transform:translateY(-2px)}\nnav a.active{background:var(--green);color:#fff;border-bottom:0;box-shadow:0 6px 12px rgba(0,135,81,.45)}\n@keyframes t9float{0%,100%{transform:translateY(-2px) rotateX(1.6deg)}50%{transform:translateY(3px) rotateX(-1.2deg)}}\n@media (prefers-reduced-motion:no-preference){.nav-container{animation:t9float 7s ease-in-out infinite}.logo img{transition:transform .3s}.logo img:hover{transform:translateZ(30px) scale(1.06) rotate(-2deg)}}\n@media (prefers-reduced-motion:reduce){header{transition:none}}\n.hero{max-width:1240px;width:calc(100% - 24px);margin:1.2rem auto 0;border-radius:28px;background:linear-gradient(135deg,rgba(0,102,64,.78),rgba(0,168,107,.5));box-shadow:0 22px 50px rgba(0,0,0,.3),inset 0 1px 0 rgba(255,255,255,.25);backdrop-filter:blur(6px)}\n.posts-section,.categories,.related-wrap{background:rgba(255,255,255,.97);border-radius:26px;padding:2rem;margin:2rem auto;max-width:1240px;width:calc(100% - 24px);box-shadow:0 22px 50px rgba(0,0,0,.28)}\n.article-layout{margin-top:1.4rem}\n.ad-strip{max-width:1240px;width:calc(100% - 24px);margin:12px auto 0;border-radius:14px;border-bottom:0;box-shadow:0 8px 20px rgba(0,0,0,.2)}\nfooter{border-radius:30px 30px 0 0;margin-top:3rem}\n@media(max-width:720px){header{top:6px;margin-top:6px;width:calc(100% - 12px);border-radius:16px}.nav-container{padding:.5rem .8rem;gap:.4rem}.logo img{height:42px}nav a{padding:.3rem .55rem;font-size:.85rem}.hero{width:calc(100% - 12px);border-radius:20px}.posts-section,.categories,.related-wrap{padding:1rem;border-radius:18px;width:calc(100% - 12px);margin:1rem auto}}\n/* ===== END THEME SKIN ===== */\n'
THEME_JS = "  // ---- Floating header (theme, bot-managed) ----\n  (function () {\n    var HIDE = __HIDE__, UP = __UP__;\n    var h = document.getElementsByTagName('header')[0];\n    if (!h) return;\n    var lastY = window.pageYOffset || 0, ticking = false, upDist = 0;\n    function show() { h.className = h.className.replace(/\\s*hdr-hidden/g, ''); }\n    function hide() { if (!/hdr-hidden/.test(h.className)) h.className += ' hdr-hidden'; }\n    function step() {\n      ticking = false;\n      var y = window.pageYOffset || (document.documentElement && document.documentElement.scrollTop) || 0, dy = y - lastY;\n      lastY = y;\n      if (y < 80) { show(); upDist = 0; return; }\n      if (dy > 4) { upDist = 0; hide(); }\n      else if (dy < -4 && UP) { upDist += -dy; if (upDist > 60) show(); }\n    }\n    if (HIDE) window.addEventListener('scroll', function () {\n      if (!ticking) { ticking = true; (window.requestAnimationFrame || window.setTimeout)(step); }\n    }, { passive: true });\n    h.addEventListener('focusin', show);\n    try {\n      if (window.matchMedia && window.matchMedia('(pointer: fine)').matches && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {\n        h.addEventListener('mousemove', function (e) {\n          var r = h.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;\n          h.style.setProperty('--ry', (x * 4).toFixed(2) + 'deg'); h.style.setProperty('--rx', (-y * 5).toFixed(2) + 'deg');\n        });\n        h.addEventListener('mouseleave', function () { h.style.setProperty('--rx', '0deg'); h.style.setProperty('--ry', '0deg'); });\n      }\n    } catch (e) { /* no tilt */ }\n  })();\n  // ---- end Floating header ----\n"


def apply_theme():
    """Full-screen theme colour, a floating 3D header that slides away while scrolling. bot/config.json > theme."""
    t = CFG.get("theme")
    if t is None:
        return None
    on = bool(t.get("enabled"))
    changed = 0
    color = (t.get("browser_color") or "").strip()
    want = f'<meta name="theme-color" content="{color}">' if (on and re.match(r"^#[0-9a-fA-F]{6}$", color)) else ""
    for pg in list(ROOT.glob("*.html")) + list((ROOT / "news").glob("*.html")) + [BOT / "story_template.html"]:
        if not pg.exists():
            continue
        h = read(pg)
        if "<head>" not in h or 'name="robots" content="noindex' in h:
            continue
        cur = re.findall(r'<meta name="theme-color" content="[^"]*">', h)
        if (want and cur == [want]) or (not want and not cur):
            continue
        h2 = re.sub(r'<meta name="theme-color" content="[^"]*">', "", h)
        if want:
            h2 = h2.replace("<head>", "<head>" + want, 1)
        if h2 != h:
            write(pg, h2)
            changed += 1
    css = ROOT / "assets" / "style.css"
    if css.exists():
        c = read(css)
        m = re.search(r"\n?/\* ===== THEME SKIN \(managed.*?===== END THEME SKIN ===== \*/\n?", c, flags=re.S)
        if on and m and m.group(0).strip() == THEME_CSS.strip():
            c2 = c                                   # already up to date
        else:
            c2 = (c[:m.start()] + c[m.end():]) if m else c
            if on:
                c2 = c2.rstrip("\n") + "\n" + THEME_CSS
        if c2 != c:
            write(css, c2)
            changed += 1
    sj = ROOT / "assets" / "site.js"
    if sj.exists():
        s_ = read(sj)
        pat = r"  // ---- Floating header \(theme, bot-managed\) ----.*?  // ---- end Floating header ----\n"
        js = (THEME_JS.replace("__HIDE__", "true" if t.get("hide_header_on_scroll", True) else "false")
              .replace("__UP__", "true" if t.get("show_header_on_scroll_up", True) else "false"))
        m = re.search(pat, s_, flags=re.S)
        if on and m and m.group(0) == js:
            s2 = s_
        else:
            s2 = (s_[:m.start()] + s_[m.end():]) if m else s_
            if on:
                i = s2.find("  // ---- cookie notice ----")
                s2 = (s2[:i] + js + s2[i:]) if i >= 0 else s2 + "\n" + js
        if s2 != s_:
            write(sj, s2)
            changed += 1
    return changed



# --------------------------------------------------------------------------- popup advert (direct advertiser)
POPUP_JS = "  // ---- Popup ad (bot-managed) ----\n  (function () {\n    var P = __POPUP__;\n    if (!P || !P.image || !P.url) return;\n    var path = location.pathname;\n    if (/(^|\\/)(about|contact|privacy|terms)\\.html$/.test(path)) return;      // never on the policy pages\n    var inNews = path.indexOf('/news/') >= 0;\n    var home = path === '/' || /(^|\\/)index\\.html$/.test(path) || /\\/Trending-9ja\\/?$/.test(path);\n    var kind = inNews ? 'story' : (home ? 'home' : 'category');\n    if ((P.pages || []).indexOf(kind) < 0) return;\n    if (inNews) {\n      var art = document.getElementsByClassName('full-post')[0];\n      if (!art) return;\n      var words = (art.textContent || '').replace(/\\s+/g, ' ').trim().split(' ').length;\n      if (words < (P.minWords || 150)) return;                                  // thin pages get no ads\n    }\n    var key = 'popup_' + P.campaign, now = Date.now();\n    try {\n      var last = parseInt(localStorage.getItem(key) || '0', 10);\n      if (last && now - last < (P.everyHours || 12) * 3600000) return;          // once per visitor per period\n    } catch (e) { /* storage blocked: still show, but only once per page */ }\n    function mk(tag, cls, text) { var e = document.createElement(tag); e.className = cls; if (text) e.textContent = text; return e; }\n    function open() {\n      if (document.getElementById('t9-popup') || !document.body) return;\n      var ov = mk('div', 't9-popup'); ov.id = 't9-popup'; ov.setAttribute('role', 'dialog'); ov.setAttribute('aria-modal', 'true');\n      ov.setAttribute('aria-label', (P.label || 'Sponsored') + ': ' + (P.alt || ''));\n      var card = mk('div', 't9-popup-card'), tag = mk('span', 't9-popup-tag', P.label || 'Sponsored');\n      var x = mk('button', 't9-popup-close', '\\u00d7'); x.setAttribute('aria-label', 'Close advert');\n      var a = document.createElement('a'); a.href = P.url; a.target = '_blank'; a.rel = 'sponsored nofollow noopener';\n      var img = document.createElement('img'); img.src = P.image; img.alt = P.alt || ''; a.appendChild(img);\n      card.appendChild(tag); card.appendChild(x); card.appendChild(a); ov.appendChild(card); document.body.appendChild(ov);\n      document.body.className += ' t9-popup-open';\n      function onKey(e) { if (e.key === 'Escape' || e.keyCode === 27) close(); }\n      function close() {\n        if (ov.parentNode) ov.parentNode.removeChild(ov);\n        document.body.className = document.body.className.replace(/\\s*t9-popup-open/g, '');\n        document.removeEventListener('keydown', onKey);\n      }\n      x.onclick = close;\n      ov.onclick = function (e) { if (e.target === ov) close(); };\n      a.onclick = function () { setTimeout(close, 300); };\n      document.addEventListener('keydown', onKey);\n      try { x.focus(); } catch (e) { /* ignore */ }\n      try { localStorage.setItem(key, String(now)); } catch (e) { /* ignore */ }\n    }\n    setTimeout(open, (P.delaySeconds || 8) * 1000);\n  })();\n  // ---- end Popup ad ----\n"
POPUP_CSS = '\n/* ===== POPUP AD (managed by the bot - edit bot/config.json, not this file) ===== */\n.t9-popup{position:fixed;top:0;right:0;bottom:0;left:0;z-index:2000;background:rgba(0,0,0,.72);display:flex;align-items:center;justify-content:center;padding:12px;animation:t9fade .25s ease}\n.t9-popup-card{position:relative;width:min(92vw,520px);max-height:94vh;background:#111;border-radius:18px;box-shadow:0 30px 80px rgba(0,0,0,.6);overflow:hidden}\n.t9-popup-card img{display:block;width:100%;height:auto;max-height:92vh;object-fit:contain}\n.t9-popup-tag{position:absolute;left:10px;top:10px;z-index:2;background:rgba(0,0,0,.7);color:#fff;font-size:.7rem;text-transform:uppercase;letter-spacing:.06em;padding:.25rem .6rem;border-radius:999px}\n.t9-popup-close{position:absolute;right:8px;top:8px;z-index:2;width:44px;height:44px;border-radius:50%;border:0;background:rgba(0,0,0,.75);color:#fff;font-size:1.8rem;line-height:1;cursor:pointer}\nbody.t9-popup-open{overflow:hidden}\n@keyframes t9fade{from{opacity:0}to{opacity:1}}\n/* ===== END POPUP AD ===== */\n'


def apply_popup():
    """A popup advert for a direct advertiser (e.g. Wonda Luxe). Returns (files_changed, note)."""
    p = CFG.get("popup")
    if p is None:
        return None, None
    on, note = bool(p.get("enabled")), None
    img = (p.get("image") or "").lstrip("/")
    ipath = (ROOT / img).resolve() if img else None
    if on and (not ipath or ROOT.resolve() not in ipath.parents or not ipath.exists()):
        on, note = False, f"The popup ad is switched off until its picture is in the repo: upload it as {img or 'the image file'}."
    url = (p.get("url") or "").strip()
    if on and not url.startswith("https://"):
        on, note = False, "The popup ad needs a web address starting with https:// (config: popup.url)."
    if on and p.get("utm", True):
        sep = "&" if "?" in url else "?"
        if "utm_source" not in url:
            url += f"{sep}utm_source=trending9ja&utm_medium=popup&utm_campaign={p.get('campaign', 'popup')}"
    changed = 0
    css = ROOT / "assets" / "style.css"
    if css.exists():
        c = read(css)
        m = re.search(r"\n?/\* ===== POPUP AD \(managed.*?===== END POPUP AD ===== \*/\n?", c, flags=re.S)
        if on and m and m.group(0).strip() == POPUP_CSS.strip():
            c2 = c
        else:
            c2 = (c[:m.start()] + c[m.end():]) if m else c
            if on:
                c2 = c2.rstrip("\n") + "\n" + POPUP_CSS
        if c2 != c:
            write(css, c2)
            changed += 1
    sj = ROOT / "assets" / "site.js"
    if sj.exists():
        s_ = read(sj)
        conf = {"campaign": p.get("campaign", "popup"), "image": "/" + img, "url": url, "alt": p.get("alt", ""),
                "label": p.get("label", "Sponsored"), "delaySeconds": int(p.get("delay_seconds", 8)),
                "everyHours": float(p.get("every_hours", 12)), "pages": list(p.get("pages") or ["home", "story"]),
                "minWords": int(p.get("min_story_words", 150))}
        js = POPUP_JS.replace("__POPUP__", json.dumps(conf, ensure_ascii=False))
        pat = r"  // ---- Popup ad \(bot-managed\) ----.*?  // ---- end Popup ad ----\n"
        m = re.search(pat, s_, flags=re.S)
        if on and m and m.group(0) == js:
            s2 = s_
        else:
            s2 = (s_[:m.start()] + s_[m.end():]) if m else s_
            if on:
                i = s2.find("  // ---- cookie notice ----")
                s2 = (s2[:i] + js + s2[i:]) if i >= 0 else s2 + "\n" + js
        if s2 != s_:
            write(sj, s2)
            changed += 1
    return changed, note


# --------------------------------------------------------------------------- drafts, gist, summary
def save_draft(s, reason):
    s = dict(s, reason=reason, created=tz_now().date().isoformat())
    write(BOT / "drafts" / f"{s['id']}.json", json.dumps(s, indent=1, ensure_ascii=False))


def expire_drafts(today):
    for p in (BOT / "drafts").glob("*.json"):
        try:
            c = datetime.date.fromisoformat(json.load(open(p, encoding="utf-8"))["created"])
        except Exception:
            continue
        if (today - c).days > CFG["draft_expiry_days"]:
            p.unlink()


def write_gist(state, today):
    items = [p for p in state["published"] if p["date"] == today.isoformat()][-CFG["gist_size"]:]
    if not items:
        return ""
    base = CFG["site_url"]
    lines = ["🔥 GIST OF THE DAY", ""]
    for p in reversed(items):
        lines += [f"{EMOJI.get(p['category'], '📰')} {p['title']}", f"{base}/news/{p['id']}.html", ""]
    lines += ["👉 Visit *Trending9ja* to keep up with the latest trends:", base + "/"]
    out = "\n".join(lines)
    write(BOT / "gist.txt", out)
    return out


def step_summary(lines):
    text = "\n".join(lines)
    log(text)
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(text + "\n")


# --------------------------------------------------------------------------- main
def existing_titles(state=None):
    t = read(ROOT / "archive.html") if (ROOT / "archive.html").exists() else ""
    out = [html.unescape(x) for x in re.findall(r'aria-label="([^"]+)"', t)]
    if state:
        out += [p["src_title"] for p in state.get("published", []) if p.get("src_title")]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--approve", default="")
    ap.add_argument("--reject", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--jobs-only", action="store_true")
    a = ap.parse_args(argv)

    if not a.approve and not a.reject and not os.environ.get("GEMINI_API_KEY"):
        sys.exit("STOP: the GEMINI_API_KEY secret is missing. Add it in Settings > Secrets and variables > Actions.")

    (BOT / "drafts").mkdir(parents=True, exist_ok=True)
    DEADLINE[0] = time.time() + CFG.get("max_run_minutes", 8) * 60
    biz_added = ensure_business_category(a.dry_run)
    site_changed = apply_site_changes(a.dry_run)
    now = tz_now()
    today = now.date()
    state = load_state()
    IMG_HASHES.update(state.get("image_hashes", []))
    summary = [f"## Auto update - {now.strftime('%d %b %Y %H:%M')} (WAT)"]
    published_now, drafted, skipped = [], [], []
    if site_changed:
        summary.append("- Removed the ESN advert and Monetag ads, and renamed **Football** to **Sports** (new sports feeds added).")
    if biz_added:
        summary.append("- Added the **Business** category to the site (menu, page, homepage tile, sitemap, news feeds).")
    if not a.dry_run:
        fixed = apply_card_overrides()
        if fixed:
            summary.append(f"- Replaced the picture with a headline card on: {', '.join(fixed)}")
    if a.dry_run:
        summary += diagnose_gemini()

    # 1) drafts you rejected / approved
    for sid in [x.strip() for x in a.reject.split(",") if x.strip()]:
        p = BOT / "drafts" / f"{sid}.json"
        if p.exists():
            p.unlink()
            summary.append(f"- Rejected draft `{sid}`")
    for sid in [x.strip() for x in a.approve.split(",") if x.strip()]:
        p = BOT / "drafts" / f"{sid}.json"
        if not p.exists():
            summary.append(f"- Draft `{sid}` not found (expired or already handled)")
            continue
        s = json.load(open(p, encoding="utf-8"))
        s["category"] = norm_cat(s.get("category", ""))
        s["date"] = today.isoformat()
        if not a.dry_run:
            publish(s, today)
            p.unlink()
            state["published"].append({"id": s["id"], "date": s["date"], "title": s["title"], "category": s["category"], "ts": tz_now().isoformat()})
            queue_share(state, s["id"], s["title"], s["category"])
        published_now.append(s)

    # 1b) instructions sent from the admin page
    summary += process_jobs(state, today, a.dry_run)

    # 2) fresh stories
    done_today = len([p for p in state["published"] if p["date"] == today.isoformat()])
    room_day = max(0, CFG["max_per_day"] - done_today)
    pending = len(list((BOT / "drafts").glob("*.json")))
    if a.jobs_only:
        summary.append("- Jobs-only run: news fetch skipped.")
    elif room_day == 0:
        summary.append(f"- Daily limit of {CFG['max_per_day']} reached - no new stories this run.")
    else:
        log("Reading feeds ...")
        cands = collect_candidates(existing_titles(state), state, datetime.datetime.now(datetime.timezone.utc))
        log(f"{len(cands)} candidate stories after de-duplication")
        made, tried, fails = 0, 0, 0
        for it in cands:
            if made >= min(CFG["max_per_run"], room_day) or tried >= CFG["max_per_run"] * 3:
                break
            if out_of_time():
                summary.append("- Stopped early: the run's time limit was reached (will continue next run).")
                break
            if fails >= 3:
                summary.append("- Stopped early: 3 stories in a row failed.")
                break
            tried += 1
            log(f"-> {it['source']}: {it['title']}")
            state["seen"][it["link"]] = today.isoformat()
            try:
                body, page_img = article_text(it["link"], it["desc"])
                extra = []
                for tw in it.get("twins", [])[:2]:
                    tb, _ = article_text(tw["link"], tw["desc"], limit=2500)
                    if len(tb.split()) >= 40:
                        extra.append((tw["source"], tw["title"], tb))
                total_words = len(body.split()) + sum(len(e[2].split()) for e in extra)
                if total_words < CFG.get("min_source_words", 120):
                    skipped.append((it["title"], f"not enough source material ({total_words} words)"))
                    continue
                s = validate(write_story(it, body, extra))
            except Exception as e:
                log("   !! failed:", e)
                fails += 1
                skipped.append((it["title"], str(e)[:600]))
                if "Gemini failed" in str(e):
                    break  # quota or key problem - stop, try again next run
                continue
            time.sleep(CFG["seconds_between_calls"])
            fails = 0
            if not s:
                skipped.append((it["title"], "Gemini skipped or output invalid"))
                continue
            s.update(id=slugify(s["title"], {x["id"] for x in published_now}),
                     source_name=it["source"], source_url=it["link"], date=today.isoformat(),
                     image_url=(page_img or it.get("image", "")) if it.get("images_ok", True) else "")
            s["also_sources"] = sorted(it.get("also", {}).values())
            s["also_links"] = [{"name": tw["source"], "url": tw["link"]} for tw in it.get("twins", [])[:2]]
            if s["category"] == "Sports" and CFG.get("sports_nigeria_focus", True):
                s["ng"] = is_nigerian_sport(" ".join([s["title"], s["summary"]] + s["paragraphs"]))
                if not s["ng"]:
                    used = sum(1 for p in state["published"] if p["date"] == today.isoformat()
                               and p.get("category") == "Sports" and not p.get("ng", True))
                    if used >= CFG.get("sports_world_per_day", 3):
                        skipped.append((s["title"], "world sports story - daily limit for non-Nigerian sports reached"))
                        continue
            rule = CFG.get("sensitive_rule", "confirm")
            if s["sensitive"] and rule == "confirm" and not s["also_sources"]:
                n = state.setdefault("retries", {}).get(it["link"], 0) + 1
                state["retries"][it["link"]] = n
                if n < 3:
                    state["seen"].pop(it["link"], None)  # look at it again next run
                skipped.append((s["title"], f"sensitive story with only one source so far ({n}/3 checks) - "
                                            f"published only when another outlet carries it"))
                continue
            review = s["category"] in CFG["review_categories"] or (s["sensitive"] and rule == "hold")
            if review:
                if pending >= CFG["max_pending_drafts"]:
                    skipped.append((s["title"], "too many drafts waiting"))
                    continue
                if not a.dry_run:
                    save_draft(s, s["sensitive_reason"] or f"{s['category']} stories need approval")
                pending += 1
                drafted.append(s)
                continue
            if not a.dry_run:
                publish(s, today)
                state["published"].append({"id": s["id"], "date": s["date"], "title": s["title"], "category": s["category"], "ts": tz_now().isoformat(),
                                        "ng": s.get("ng", True), "src_title": it["title"]})
                queue_share(state, s["id"], s["title"], s["category"])
            published_now.append(s)
            made += 1

    # 3) housekeeping
    if not a.dry_run:
        state["image_hashes"] = sorted(IMG_HASHES)[-600:]
        cutoff = (tz_now() - datetime.timedelta(days=CFG.get("pending_days", 7))).isoformat()
        state["pending_share"] = [p for p in state.get("pending_share", []) if p.get("ts", cutoff) >= cutoff]
        write_review(state)
        gone = remove_configured_stories(state, today)
        if gone:
            summary.append(f"- Removed the stories you listed: {', '.join(gone)}")
        cleaned = remove_orphan_cards(state)
        if cleaned:
            summary.append(f"- Removed leftover cards of deleted stories: {', '.join(cleaned)}")
        if fix_business_nav():
            summary.append("- Added the Business menu link to pages that were missing it.")
        added_cards = reconcile_listings(today)
        if added_cards:
            summary.append(f"- Added {len(added_cards)} stories that were missing from the archive/category lists: " + ", ".join(added_cards[:10]))
        dead = remove_dead_links_in_news()
        if dead:
            summary.append(f"- Removed links to deleted stories from {dead} story pages.")
        sync_counts()
        sm_changed = sync_sitemap()
        if sm_changed:
            summary.append(f"- Sitemap brought up to date ({sm_changed} changes).")
        for note in apply_content_fixes(state, today):
            summary.append("- " + note)
        dead_img = remove_orphan_images()
        if dead_img:
            summary.append(f"- Removed {dead_img} unused pictures (left behind by deleted stories).")
        stray = clean_strays()
        if stray:
            summary.append(f"- Removed {stray} stray file(s) from bot/inbox.")
        nl_changed = apply_newsletter()
        if nl_changed:
            summary.append(f"- Newsletter signup box added or updated on {nl_changed} files.")
        ad_changed = apply_adsense()
        if ad_changed:
            summary.append(f"- AdSense code {'added to' if (CFG.get('adsense_client') or '').strip() else 'removed from'} {ad_changed} files.")
        th_changed = apply_theme()
        if th_changed:
            summary.append(f"- Theme applied ({'ON' if (CFG.get('theme') or {}).get('enabled') else 'OFF'}, {th_changed} files updated).")
        pu_changed, pu_note = apply_popup()
        if pu_changed:
            summary.append(f"- Popup ad settings applied ({pu_changed} files updated; {'ON' if (CFG.get('popup') or {}).get('enabled') and not pu_note else 'OFF'}).")
        if pu_note:
            summary.append("- " + pu_note)
        mt_changed = apply_monetag()
        if mt_changed:
            summary.append(f"- Monetag settings applied ({mt_changed} files updated; "
                           f"{'ON' if (CFG.get('monetag') or {}).get('enabled') else 'OFF'}).")
        swapped = cleanup_images(CFG.get("image_cleanup", "hotlinks"))
        if swapped:
            summary.append(f"- Replaced pictures taken from other sites with headline cards on {len(swapped)} stories: "
                           + ", ".join(swapped[:12]) + (" ..." if len(swapped) > 12 else ""))
        if state.get("thin_report") != today.isoformat():
            thin = thin_stories(CFG.get("thin_story_words", 90))
            state["thin_report"] = today.isoformat()
            if thin:
                summary.append(f"### Thin stories (under {CFG.get('thin_story_words', 90)} words): {len(thin)}")
                summary.append("Consider removing or expanding these. Remove one from Studio, or with a delete job.")
                summary += [f"- `{i}` ({w} words)" for i, w in thin[:20]]
        expire_drafts(today)
        refresh_labels(today)
        write_gist(state, today)
        save_state(state, today)

    tag = " (dry run - nothing saved)" if a.dry_run else ""
    summary.append(f"### Published: {len(published_now)}{tag}")
    summary += [f"- [{s['category']}] {s['title']}  (`{s['id']}`)"
                + (f" - sensitive, also carried by {', '.join(s['also_sources'])}" if s.get("sensitive") and s.get("also_sources") else "")
                for s in published_now]
    if drafted:
        summary.append(f"### Waiting for your approval: {len(drafted)}")
        summary += [f"- `{s['id']}` - {s['title']}  _(why: {s['reason'] if 'reason' in s else s['sensitive_reason']})_" for s in drafted]
        summary.append("To publish: Actions > Auto update site > Run workflow > put the ids in **approve_ids**.")
    if skipped:
        summary.append(f"### Skipped: {len(skipped)}")
        summary += [f"- {t} - {r}" for t, r in skipped[:15]]
    waiting = state.get("pending_share", [])
    if waiting and CFG.get("share_mode", "approve") == "approve":
        summary.append(f"### Waiting for your OK to share: {len(waiting)}")
        summary += [f"- {w['title']}" for w in waiting[:15]]
        summary.append("Open Studio and tap **Review** to read, change the picture and approve.")
    all_pending = sorted((BOT / "drafts").glob("*.json"))
    if all_pending:
        summary.append(f"### All drafts waiting ({len(all_pending)})")
        for p in all_pending:
            d = json.load(open(p, encoding="utf-8"))
            summary.append(f"- `{d['id']}` - {d['title']}")
    gist = (BOT / "gist.txt")
    if published_now and gist.exists() and not a.dry_run:
        summary += ["### Gist of the Day (copy for WhatsApp)", "```", read(gist), "```"]
    step_summary(summary)


if __name__ == "__main__":
    main()
