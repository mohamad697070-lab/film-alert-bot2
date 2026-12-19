import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = Path("seen.json")
SOURCES_FILE = Path("sources.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; FilmAlertBot/2.0)"}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)

# These phrases are only heuristics. They do not prove that a title is legally
# available or that every post describes an actual release.
RELEASE_TERMS = (
    "منتشر شد", "قرار گرفت", "انتشار", "قسمت جدید", "قسمت", "فصل جدید",
    "دانلود", "دوبله فارسی", "پخش شد", "اکران آنلاین"
)
UPCOMING_TERMS = (
    "به زودی", "به‌زودی", "تریلر", "پیش نمایش", "پیش‌نمایش",
    "در دست تولید", "در حال تولید", "به زودی منتشر"
)
MEDIA_TERMS = ("فیلم", "سریال", "قسمت", "فصل", "movie", "series", "episode")


def telegram_send(text, photo_url=None):
    """Send a Telegram notification. Fall back to text if photo sending fails."""
    base = f"https://api.telegram.org/bot{TOKEN}/"
    if photo_url:
        try:
            response = SESSION.post(
                base + "sendPhoto",
                data={"chat_id": CHAT_ID, "photo": photo_url, "caption": text[:1024]},
                timeout=30,
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("ok"):
                return
        except requests.RequestException:
            pass
    response = SESSION.post(
        base + "sendMessage",
        data={
            "chat_id": CHAT_ID,
            "text": text[:4096],
            "disable_web_page_preview": "true",
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")


def fetch_channel_posts(channel, limit=30):
    """Read the publicly accessible Telegram preview page for a channel."""
    url = f"https://t.me/s/{channel}"
    response = SESSION.get(url, timeout=35)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    posts = []

    for node in soup.select(".tgme_widget_message")[-limit:]:
        post_id = node.get("data-post")
        body = node.select_one(".tgme_widget_message_text")
        if not post_id or body is None:
            continue

        date_link = node.select_one(".tgme_widget_message_date")
        post_url = date_link.get("href") if date_link else f"https://t.me/{post_id}"

        photo_url = None
        photo_node = node.select_one(".tgme_widget_message_photo_wrap")
        if photo_node:
            style = photo_node.get("style", "")
            match = re.search(r"url\(['\"]?(.*?)['\"]?\)", style)
            if match:
                photo_url = urljoin("https://t.me", match.group(1))

        posts.append({
            "id": post_id,
            "text": body.get_text("\n", strip=True),
            "url": post_url,
            "photo": photo_url,
        })
    return posts


def is_probable_release(text):
    normalized = re.sub(r"\s+", " ", text).lower()
    if any(term in normalized for term in UPCOMING_TERMS):
        return False
    has_release_signal = any(term in normalized for term in RELEASE_TERMS)
    has_media_signal = any(term in normalized for term in MEDIA_TERMS)
    return has_release_signal and has_media_signal


def extract_details(text):
    def first(pattern):
        match = re.search(pattern, text, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    genre = first(r"(?:ژانر)\s*[:：]\s*([^\n\r]+)")
    year = first(r"\b((?:19|20)\d{2})\b")
    quality_matches = re.findall(
        r"\b(?:2160p|1080p|720p|480p|4K|BluRay|WEB-DL|WEBRip)\b",
        text, re.IGNORECASE
    )
    quality = ", ".join(dict.fromkeys(quality_matches))
    episode = first(
        r"(قسمت\s*[\d۰-۹]+(?:\s*(?:و|,|-)\s*[\d۰-۹]+)?"
        r"(?:\s*فصل\s*[\d۰-۹]+)?)"
    )

    tags = []
    lower = text.lower()
    if any(word in lower for word in ("ترکی", "ترک", "turkish", "turkey")):
        tags.append("ترکی")
    if any(word in lower for word in ("هندی", "هند", "indian", "india", "bollywood")):
        tags.append("هندی")
    if any(word in lower for word in ("دوبله فارسی", "دوبله", "دوبله شده")):
        tags.append("دوبله فارسی")
    elif "زیرنویس" in text:
        tags.append("زیرنویس فارسی")
    if any(word in text for word in ("قسمت", "فصل", "سریال")):
        tags.append("سریال/قسمت")
    elif "فیلم" in text or "movie" in lower:
        tags.append("فیلم")

    return genre, year, quality, episode, "، ".join(tags) or "اثر جدید"


def notify(source_name, post):
    text = post["text"]
    genre, year, quality, episode, category = extract_details(text)
    title = next((line.strip() for line in text.splitlines() if line.strip()), "اعلان تازه")
    title = title[:180]

    lines = [
        "🎬 اعلان احتمالی انتشار تازه",
        f"عنوان/سطر اول پست: {title}",
        f"دسته: {category}",
    ]
    if episode:
        lines.append(f"قسمت: {episode}")
    if genre:
        lines.append(f"ژانرِ ذکرشده: {genre}")
    if year:
        lines.append(f"سالِ ذکرشده: {year}")
    if quality:
        lines.append(f"کیفیتِ ذکرشده: {quality}")

    lines.extend([
        f"منبع: {source_name}",
        "توجه: این اعلان از متن پست تشخیص داده شده و نیازمند بررسی دستی است.",
        "لینک دانلود ارسال نمی‌شود؛ مجازبودن آن مستقلاً تأیید نشده است.",
        f"مشاهده پست: {post['url']}",
    ])
    telegram_send("\n".join(lines), post.get("photo"))


def main():
    sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    seen = set(json.loads(SEEN_FILE.read_text(encoding="utf-8"))) if SEEN_FILE.exists() else set()
    newly_seen = set()
    notifications = 0

    for source in sources:
        name = source["name"]
        channel = source["telegram_channel"]
        try:
            posts = fetch_channel_posts(channel)
            print(f"{name}: fetched {len(posts)} public posts")
        except Exception as exc:
            print(f"Source error ({name}): {exc}")
            continue

        for post in posts:
            key = f"{channel}:{post['id']}"
            if key in seen:
                continue
            newly_seen.add(key)
            if is_probable_release(post["text"]):
                try:
                    notify(name, post)
                    notifications += 1
                except Exception as exc:
                    print(f"Notification error ({key}): {exc}")

    seen.update(newly_seen)
    SEEN_FILE.write_text(
        json.dumps(sorted(seen), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(
        f"Finished: {len(sources)} sources, {len(newly_seen)} new posts recorded, "
        f"{notifications} notifications sent."
    )


if __name__ == "__main__":
    main()
