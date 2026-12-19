import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
BASE = "https://turk-dl.org"
SEEN_FILE = Path("seen.json")
SITE_BASELINE_FILE = Path("turkdl_baseline.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CinemaAlertBot/3.0)"}
session = requests.Session()
session.headers.update(HEADERS)

# ZarFilm remains a public Telegram preview source; TurkDL is checked on its website.
SOURCES = [
    {"name": "زرفیلم", "type": "telegram", "channel": "zarfilmzz"},
    {"name": "TurkDL", "type": "website"},
]

LISTING_PAGES = [
    BASE + "/",
    BASE + "/?is_category=&s=&type=film",
    BASE + "/?is_category=&s=&type=series",
]

def send_telegram(text, photo=None):
    root = f"https://api.telegram.org/bot{TOKEN}/"
    if photo:
        try:
            r = session.post(root + "sendPhoto",
                             data={"chat_id": CHAT_ID, "photo": photo, "caption": text[:1024]},
                             timeout=30)
            r.raise_for_status()
            if r.json().get("ok"):
                return
        except Exception as exc:
            print(f"Photo send fallback: {exc}")
    r = session.post(root + "sendMessage",
                     data={"chat_id": CHAT_ID, "text": text[:4096],
                           "disable_web_page_preview": "true"}, timeout=30)
    r.raise_for_status()
    if not r.json().get("ok"):
        raise RuntimeError(r.text)


def clean_text(value):
    return re.sub(r"\s+", " ", value or "").strip()


def parse_telegram_channel(channel):
    r = session.get(f"https://t.me/s/{channel}", timeout=35)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    result = []
    for node in soup.select(".tgme_widget_message")[-30:]:
        pid = node.get("data-post")
        body = node.select_one(".tgme_widget_message_text")
        if not pid or not body:
            continue
        date = node.select_one(".tgme_widget_message_date")
        link = date.get("href") if date else f"https://t.me/{pid}"
        result.append({"id": pid, "title": clean_text(body.get_text(" ", strip=True))[:180],
                       "text": body.get_text("\n", strip=True), "url": link, "photo": None})
    return result


def likely_release_post(text):
    low = text.lower()
    if any(x in low for x in ("ربات", "رباط", "عضو کانال", "اینستاگرام", "کد تخفیف")):
        return False
    if not any(x in low for x in ("منتشر شد", "قرار گرفت", "قسمت", "فصل", "دوبله", "فیلم", "سریال")):
        return False
    return True


def extract_site_items():
    found = {}
    for page_url in LISTING_PAGES:
        try:
            response = session.get(page_url, timeout=40)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, "html.parser")
        except Exception as exc:
            print(f"TurkDL listing error {page_url}: {exc}")
            continue

        for a in soup.find_all("a", href=True):
            title = clean_text(a.get_text(" ", strip=True))
            href = urljoin(page_url, a["href"])
            parsed = urlparse(href)
            if parsed.netloc not in ("turk-dl.org", "www.turk-dl.org"):
                continue
            if not title or len(title) < 5:
                continue
            if not re.search(r"(دانلود\s+(فیلم|سریال)|دانلود\s+.*\s+\d{4}|ادامه و دانلود)", title, re.I):
                continue
            if any(x in title for x in ("ادامه و دانلود", "بیشتر", "صفحه اصلی")):
                continue

            # Prefer the nearest card-like parent containing useful metadata.
            card = a
            for _ in range(5):
                if card.parent and len(clean_text(card.parent.get_text(" ", strip=True))) > 100:
                    card = card.parent
                    break
                if card.parent:
                    card = card.parent
            card_text = clean_text(card.get_text(" ", strip=True))
            image = card.find("img")
            photo = None
            if image:
                photo = image.get("data-src") or image.get("src")
                if photo:
                    photo = urljoin(page_url, photo)

            # Use canonical item URL as stable identity; never use direct file links.
            key = href.split("#")[0].rstrip("/")
            found[key] = {
                "id": key,
                "title": re.sub(r"^دانلود\s+", "", title, flags=re.I)[:200],
                "text": card_text[:1800],
                "url": key,
                "photo": photo,
            }
    return list(found.values())


def metadata_lines(item):
    text = item.get("text", "")
    lines = []
    patterns = [
        ("کشور", r"محصول کشور\s*([^\s،]+(?:\s+[^\s،]+)?)"),
        ("کیفیت", r"\b(WebDL|WEB-DL|BluRay|HD cam|HDTV|WEBRip|1080p|720p|2160p)\b"),
        ("سال", r"\b((?:19|20)\d{2})\b"),
        ("امتیاز", r"\b(\d(?:\.\d)?/10)\b"),
    ]
    for label, pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            lines.append(f"{label}: {match.group(1)}")
    if "دوبله فارسی" in text:
        lines.append("دوبله فارسی: بله")
    if "زیرنویس فارسی" in text:
        lines.append("زیرنویس فارسی: بله")
    # Keep genre-like labels only when visible in the site's card text.
    known_genres = ("درام", "اکشن", "کمدی", "عاشقانه", "ترسناک", "جنایی",
                    "معمایی", "هیجان انگیز", "فانتزی", "خانوادگی", "ماجراجویی")
    genres = [g for g in known_genres if g in text]
    if genres:
        lines.append("ژانر: " + "، ".join(dict.fromkeys(genres)))
    return lines


def notify_site(item):
    message = ["🎬 عنوان تازه/به‌روزشده در TurkDL", f"عنوان: {item['title']}"]
    message.extend(metadata_lines(item))
    message.extend([
        "منبع: وب‌سایت TurkDL",
        "اطلاعات فقط از متن قابل مشاهده صفحه استخراج شده؛ ممکن است کامل نباشد.",
        "لینک مستقیم دانلود ارسال نمی‌شود؛ مجازبودن آن مستقلاً تأیید نشده است.",
        f"صفحه اثر: {item['url']}",
    ])
    send_telegram("\n".join(message), item.get("photo"))


def main():
    seen = set(json.loads(SEEN_FILE.read_text(encoding="utf-8"))) if SEEN_FILE.exists() else set()

    # TurkDL website: first successful scan creates a baseline to avoid flooding
    # the user with the site's existing catalogue. Later runs alert on new URLs.
    site_items = extract_site_items()
    baseline_exists = SITE_BASELINE_FILE.exists()
    site_ids = {f"turkdl:{item['id']}" for item in site_items}
    if not baseline_exists and site_items:
        seen.update(site_ids)
        SITE_BASELINE_FILE.write_text(json.dumps({"initialized": True}, indent=2), encoding="utf-8")
        print(f"TurkDL baseline saved ({len(site_items)} existing catalogue items); no initial flood.")
    elif baseline_exists:
        for item in site_items:
            key = f"turkdl:{item['id']}"
            if key in seen:
                continue
            try:
                notify_site(item)
                seen.add(key)
            except Exception as exc:
                print(f"TurkDL notify error {item['url']}: {exc}")

    # ZarFilm Telegram preview remains enabled, with simple ad filtering.
    try:
        posts = parse_telegram_channel("zarfilmzz")
        for post in posts:
            key = f"zarfilmzz:{post['id']}"
            if key in seen:
                continue
            if likely_release_post(post["text"]):
                send_telegram(
                    "🎬 اعلان تازه از زرفیلم\n"
                    f"{post['title']}\n"
                    "توجه: این اعلان بر اساس متن پست است و نیازمند بررسی دستی است.\n"
                    "لینک دانلود غیررسمی ارسال نمی‌شود.\n"
                    f"مشاهده پست: {post['url']}"
                )
            seen.add(key)
    except Exception as exc:
        print(f"ZarFilm source error: {exc}")

    SEEN_FILE.write_text(json.dumps(sorted(seen), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Finished. TurkDL listing items: {len(site_items)}; total saved IDs: {len(seen)}")


if __name__ == "__main__":
    main()
