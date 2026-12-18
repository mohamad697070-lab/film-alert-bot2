import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
SEEN_FILE = Path("seen.json")

def get_json(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)

def send_message(text):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text}).encode()
    urllib.request.urlopen(url, data=data, timeout=30).read()

def main():
    seen = json.loads(SEEN_FILE.read_text("utf-8")) if SEEN_FILE.exists() else []
    query = 'mediatype:movies AND licenseurl:*'
    url = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode({
        "q": query,
        "fl[]": ["identifier", "title", "year", "description"],
        "sort[]": "date desc",
        "rows": 20,
        "page": 1,
        "output": "json"
    }, doseq=True)
    docs = get_json(url)["response"]["docs"]
    new_items = []
    for item in docs:
        identifier = item.get("identifier")
        if not identifier or identifier in seen:
            continue
        metadata_url = f"https://archive.org/metadata/{urllib.parse.quote(identifier)}"
        metadata = get_json(metadata_url)
        files = metadata.get("files", [])
        video = next((f for f in files if f.get("name", "").lower().endswith((".mp4", ".m4v", ".ogv", ".webm"))), None)
        if not video:
            continue
        title = item.get("title", identifier)
        year = item.get("year", "نامشخص")
        link = f"https://archive.org/details/{identifier}"
        new_items.append(f"🎬 {title}\nسال: {year}\nلینک مشاهده/دریافت: {link}")
        seen.append(identifier)
    for message in new_items:
        send_message(message)
    SEEN_FILE.write_text(json.dumps(seen[-2000:], ensure_ascii=False, indent=2), "utf-8")

if __name__ == "__main__":
    main()
