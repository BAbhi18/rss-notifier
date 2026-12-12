import os
import subprocess
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

USER = os.environ["LB_USER"].strip().lower()
TOPIC = os.environ["NTFY_TOPIC"].strip()
RSS_URL = f"https://letterboxd.com/{USER}/rss/"
STATE_FILE = "seen.txt"
INTERVAL = 60                                   # check every 60 seconds
RUN_SECONDS = int(os.environ.get("RUN_SECONDS", 340 * 60))  # ~5h40m per job
FAIL_ALERT_AFTER = 15                           # warn after ~15 min of failures

etag = None
last_modified = None


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True)


def load_seen():
    git("pull", "--rebase", "-q")
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE) as f:
        return [line.strip() for line in f if line.strip()]


def save_seen(seen):
    with open(STATE_FILE, "w") as f:
        f.write("\n".join(seen[-200:]) + "\n")
    git("add", STATE_FILE)
    if git("commit", "-q", "-m", "update").returncode != 0:
        return
    for attempt in range(4):
        if git("push", "-q").returncode == 0:
            return
        git("pull", "--rebase", "-q")
        time.sleep(2 * (attempt + 1))
    log("push failed")


def notify(title, message, link=None, priority="default"):
    headers = {"Title": title, "Priority": priority}
    if link:
        headers["Click"] = link
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}", data=message.encode("utf-8"), headers=headers
    )
    for attempt in range(3):
        try:
            urllib.request.urlopen(req, timeout=20)
            return True
        except Exception as e:
            log("ntfy error:", e)
            time.sleep(3)
    return False


def fetch():
    """Returns a list of (guid, title, link), newest first, or None if unchanged."""
    global etag, last_modified
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    try:
        resp = urllib.request.urlopen(
            urllib.request.Request(RSS_URL, headers=headers), timeout=30
        )
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return None
        raise
    etag = resp.headers.get("ETag")
    last_modified = resp.headers.get("Last-Modified")
    root = ET.fromstring(resp.read())
    items = []
    for item in root.findall("./channel/item"):
        guid = (item.findtext("guid") or item.findtext("link") or "").strip()
        if guid:
            items.append((
                guid,
                (item.findtext("title") or "New activity").strip(),
                (item.findtext("link") or f"https://letterboxd.com/{USER}/").strip(),
            ))
    return items


def main():
    seen = load_seen()
    first_run = seen is None
    seen = seen or []
    fails = 0
    warned = False
    end = time.time() + RUN_SECONDS

    while True:
        started = time.time()
        try:
            items = fetch()
            fails = 0
            if warned:
                notify("Tracker working again", "Letterboxd feed is readable again.")
                warned = False
            if items is not None:
                if first_run:
                    seen = [g for g, _, _ in reversed(items)]
                    save_seen(seen)
                    first_run = False
                    log(f"first run: saved {len(seen)} existing entries, no alerts")
                else:
                    new = [it for it in items if it[0] not in seen]
                    for guid, title, link in reversed(new):  # oldest first
                        log("NEW:", title)
                        notify("New Letterboxd Activity", f"{USER} logged: {title}", link)
                        seen.append(guid)
                    if new:
                        seen = seen[-200:]
                        save_seen(seen)
        except Exception as e:
            fails += 1
            log(f"check failed ({fails}):", e)
            if fails == FAIL_ALERT_AFTER and not warned:
                notify("Letterboxd tracker problem",
                       f"Can't read the feed for {fails} minutes: {e}", priority="high")
                warned = True

        if time.time() >= end:
            break
        time.sleep(max(1, INTERVAL - (time.time() - started)))


if __name__ == "__main__":
    main()
