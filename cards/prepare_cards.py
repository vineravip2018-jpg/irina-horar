import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

MSK = timezone(timedelta(hours=3))
BASE_URL = "https://irina-horar.ru/assets/kanal/"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = "vineravip2018-jpg/irina-horar"
CHANNELS = {"vk_irina", "ok_irina"}


def parse_msk(value):
    s = str(value or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{4})[ ,]+(\d{1,2}):(\d{2})(?::(\d{2}))?$", s)
    if m:
        return datetime(int(m[3]), int(m[2]), int(m[1]), int(m[4]), int(m[5]), int(m[6] or 0), tzinfo=MSK)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=MSK)
        return dt
    except Exception:
        return None


def normalize_title(value):
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


API_HEADER = "X-Cards-Key"


def api_request(operation, payload=None):
    url = os.environ.get("CARDS_API_URL", "").strip()
    key = os.environ.get("CARDS_API_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("Не заданы CARDS_API_URL/CARDS_API_KEY")
    body = {"operation": operation}
    if payload:
        body.update(payload)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8", API_HEADER: key},
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            raw = r.read().decode("utf-8")
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw or "{}")
        except Exception:
            return e.code, {}
    except Exception:
        raise RuntimeError("Cards API: сетевая ошибка") from None


def fetch_posts_api():
    st, data = api_request("getPosts")
    if st != 200 or not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("rows"), list):
        raise RuntimeError(f"Cards API getPosts: ошибка (HTTP {st})")
    allowed = {"row_number", "post_id", "channel", "publish_at", "title", "image_url", "approved", "status"}
    out = []
    for r in data["rows"]:
        if not isinstance(r, dict):
            continue
        item = {k: ("" if r.get(k) is None else str(r.get(k))) for k in allowed if k != "row_number"}
        item["row_number"] = int(r.get("row_number"))
        out.append(item)
    return out


def load_posts(args):
    if args.posts_json:
        with open(args.posts_json, encoding="utf-8") as f:
            data = json.load(f)
        return data["posts"] if isinstance(data, dict) and "posts" in data else data
    posts = fetch_posts_api()
    print(f"Posts: строк {len(posts)}")
    return posts


def find_browser(explicit):
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("CHROME_PATH"):
        candidates.append(os.environ["CHROME_PATH"])
    candidates += [
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("Не найден Chrome/Chromium/Edge; укажите --chrome")


def run(cmd, env=None, quiet=False, label=None):
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    if not quiet:
        if res.stdout:
            print(res.stdout.rstrip())
        if res.stderr:
            print(res.stderr.rstrip(), file=sys.stderr)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip().splitlines()
        msg = detail[-1] if detail else f"код {res.returncode}"
        raise RuntimeError(f"{label or cmd[0]}: ошибка ({msg[:300]})")
    return res


def gh_api(method, path, token, payload=None):
    url = "https://api.github.com" + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "irina-horar-cards")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw or "{}")
        except Exception:
            return e.code, {"message": raw[:300]}
    except Exception:
        return 0, {}


def wait_pages_and_verify(urls, uploaded, target_commit, quiet=False):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO).strip()
    if uploaded and token:
        st, build = gh_api("POST", f"/repos/{repo}/pages/builds", token, {})
        build_id = None
        if isinstance(build, dict):
            build_id = build.get("id")
            if not build_id and str(build.get("url") or "").rstrip("/").split("/")[-1].isdigit():
                build_id = str(build.get("url")).rstrip("/").split("/")[-1]
        if not build_id:
            if not quiet:
                print(f"pages: запрос сборки HTTP {st}; жду завершения сборки по статусу")
        built = False
        for _ in range(90):
            if build_id:
                st2, b = gh_api("GET", f"/repos/{repo}/pages/builds/{build_id}", token)
            else:
                st2, b = gh_api("GET", f"/repos/{repo}/pages/builds/latest", token)
            status = str((b or {}).get("status") or "") if isinstance(b, dict) else ""
            commit = str((b or {}).get("commit") or "") if isinstance(b, dict) else ""
            commit_ok = (not target_commit) or (commit == target_commit)
            if status == "errored":
                raise RuntimeError("Сборка GitHub Pages завершилась ошибкой")
            if status == "built" and commit_ok:
                built = True
                break
            time.sleep(5)
        if not built:
            raise RuntimeError("Таймаут ожидания сборки GitHub Pages")
        print("pages: сборка завершена, проверяю URL")
    unique_urls = sorted(set(urls))
    last_bad = 0
    for _ in range(60):
        bad = 0
        for u in unique_urls:
            try:
                req = urllib.request.Request(
                    u, headers={"User-Agent": "irina-horar-cards", "Cache-Control": "no-cache"}
                )
                with urllib.request.urlopen(req, timeout=30) as r:
                    head = r.read(2)
                    ctype = r.headers.get("Content-Type", "")
                    if r.status != 200 or not ctype.lower().startswith("image/jpeg") or head != b"\xff\xd8":
                        bad += 1
            except Exception:
                bad += 1
        if bad == 0:
            print(f"url-check: {len(unique_urls)} изображений доступны (HTTP 200, image/jpeg)")
            return
        last_bad = bad
        time.sleep(5)
    raise RuntimeError(f"URL не стали доступны после развёртывания Pages (осталось {last_bad})")


def main():
    ap = argparse.ArgumentParser(description="Подготовка wide-карточек ВК/ОК из черновиков Posts")
    ap.add_argument("--posts-json", help="Локальный снимок строк Posts (только для изолированного теста)")
    ap.add_argument("--work-dir", required=True, help="Временная папка для batch.json, PNG, JPEG и manifest.json")
    ap.add_argument("--chrome", help="Путь к Chrome/Chromium/Edge")
    ap.add_argument("--skip-write", action="store_true")
    ap.add_argument("--skip-url-check", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="Не выводить содержимое таблицы и подробности по строкам")
    args = ap.parse_args()
    quiet = bool(args.quiet or os.environ.get("CARDS_QUIET") == "1")
    os.makedirs(args.work_dir, exist_ok=True)
    posts = load_posts(args)
    now = datetime.now(MSK)

    groups = {}
    for row in posts:
        channel = str(row.get("channel") or "").strip()
        status = str(row.get("status") or "").strip().upper()
        if channel not in CHANNELS or status != "NEW":
            continue
        title = str(row.get("title") or "").strip()
        pid = str(row.get("post_id") or "").strip()
        if not title or not pid:
            continue
        dt = parse_msk(row.get("publish_at"))
        if not dt or dt <= now:
            continue
        groups.setdefault(normalize_title(title), []).append(row)

    batch = []
    manifest_rows = []
    for key, group in groups.items():
        group.sort(key=lambda r: int(r.get("row_number") or 0))
        pending = [r for r in group if not str(r.get("image_url") or "").strip()]
        if not pending:
            continue
        existing_id = ""
        for r in group:
            url = str(r.get("image_url") or "").strip()
            if url.startswith(BASE_URL) and url.endswith(".jpg"):
                existing_id = url[len(BASE_URL):-4]
                break
        if existing_id:
            image_id = existing_id
        else:
            preferred = next((r for r in group if str(r.get("post_id") or "").strip().startswith("vk_")), group[0])
            image_id = str(preferred["post_id"]).strip()
        if not re.match(r"^[a-z0-9_]{1,64}$", image_id, re.I):
            raise RuntimeError("Некорректный image_id черновика")
        canonical_title = str(group[0].get("title") or "").strip()
        if not any(b["id"] == image_id for b in batch):
            batch.append({"id": image_id, "format": "wide", "title": canonical_title})
        for r in pending:
            manifest_rows.append({
                "row": int(r.get("row_number")),
                "row_number": int(r.get("row_number")),
                "post_id": str(r.get("post_id") or "").strip(),
                "channel": str(r.get("channel") or "").strip(),
                "publish_at": str(r.get("publish_at") or "").strip(),
                "title": str(r.get("title") or "").strip(),
                "image_id": image_id,
                "image_url": "",
            })
    if not manifest_rows:
        print("Нет черновиков ВК/ОК с пустым image_url — делать нечего.")
        return

    batch_path = os.path.join(args.work_dir, "batch.json")
    manifest_path = os.path.join(args.work_dir, "manifest.json")
    with open(batch_path, "w", encoding="utf-8") as f:
        json.dump(batch, f, ensure_ascii=False, indent=2)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_rows, f, ensure_ascii=False, indent=2)
    print(f"Черновиков: {len(manifest_rows)} | уникальных картинок: {len(batch)}")
    if not quiet:
        for m in manifest_rows:
            print(f"  row {m['row']}: {m['post_id']} [{m['channel']}] -> {m['image_id']} | {m['title']}")

    brand_dir = os.environ.get("CARDS_BRAND_DIR") or os.path.join(SCRIPT_DIR, "brand")
    if not os.path.isdir(brand_dir):
        raise RuntimeError("Не найдена папка утверждённого шаблона brand")
    png_dir = os.path.join(args.work_dir, "png")
    jpg_dir = os.path.join(args.work_dir, "jpg")
    browser = find_browser(args.chrome)
    run(["node", os.path.join(brand_dir, "render_final.mjs"), browser, png_dir, batch_path],
        quiet=quiet, label="render")
    if quiet:
        print(f"render: {len(batch)} карточек 1920x1080 готовы")

    upload_cmd = [
        sys.executable, os.path.join(SCRIPT_DIR, "upload_cards.py"),
        "--manifest", manifest_path, "--src", png_dir, "--out", jpg_dir,
    ]
    if quiet:
        upload_cmd.append("--quiet")
    run(upload_cmd, quiet=quiet, label="upload")

    with open(manifest_path, encoding="utf-8") as f:
        after_upload = json.load(f)
    urls = [str(r.get("image_url") or "").strip() for r in after_upload if str(r.get("image_url") or "").strip()]
    uploaded = any(str(r.get("image_action") or "") == "uploaded" for r in after_upload)
    uploaded_commits = []
    for r in after_upload:
        if str(r.get("image_action") or "") == "uploaded":
            c = str(r.get("image_commit") or "").strip()
            if c and c not in uploaded_commits:
                uploaded_commits.append(c)
    target_commit = uploaded_commits[-1] if uploaded_commits else ""
    if quiet:
        acts = {r.get("image_id"): r.get("image_action") for r in after_upload}
        print(f"upload: картинок {len(acts)}, загружено {sum(1 for a in acts.values() if a == 'uploaded')}, уже было {sum(1 for a in acts.values() if a == 'exists')}")
    if not args.skip_url_check:
        wait_pages_and_verify(urls, uploaded, target_commit, quiet=quiet)

    if args.skip_write:
        print("Запись ссылок пропущена (--skip-write).")
        return
    write_cmd = [sys.executable, os.path.join(SCRIPT_DIR, "write_links.py"), "--manifest", manifest_path]
    if quiet:
        write_cmd.append("--quiet")
    run(write_cmd, quiet=quiet, label="write")
    if quiet:
        print(f"write: обработано строк {len(after_upload)}")
    print("Цикл завершён.")


if __name__ == "__main__":
    main()
