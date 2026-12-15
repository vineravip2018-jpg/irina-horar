import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

import cv2
import numpy as np

DEFAULT_REPO = "vineravip2018-jpg/irina-horar"
BASE_URL = "https://irina-horar.ru/assets/kanal/"


def get_token():
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Не задан GITHUB_TOKEN")
    return token


def repo_name():
    return os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO).strip()


def gh(token, method, url, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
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


def encode_jpeg(png_path, jpg_path):
    img = cv2.imdecode(np.fromfile(png_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("Не удалось прочитать исходный PNG")
    if img.shape[1] != 1920 or img.shape[0] != 1080:
        raise RuntimeError(f"Ожидается wide 1920x1080, получено {img.shape[1]}x{img.shape[0]}")
    os.makedirs(os.path.dirname(jpg_path), exist_ok=True)
    ok, encoded = cv2.imencode(
        ".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 88, int(cv2.IMWRITE_JPEG_PROGRESSIVE), 0]
    )
    if not ok:
        raise RuntimeError("Не удалось сжать JPEG")
    encoded.tofile(jpg_path)
    return os.path.getsize(jpg_path)


def upload_one(token, repo, image_id, src_dir, out_dir, force=False):
    png_path = os.path.join(src_dir, f"wide_{image_id}.png")
    if not os.path.exists(png_path):
        raise RuntimeError(f"Нет исходного PNG для {image_id}")
    jpg_path = os.path.join(out_dir, image_id + ".jpg")
    size = encode_jpeg(png_path, jpg_path)
    api_url = f"https://api.github.com/repos/{repo}/contents/assets/kanal/{image_id}.jpg"
    st_existing, existing = gh(token, "GET", api_url)
    existing_sha = existing.get("sha", "") if st_existing == 200 and isinstance(existing, dict) else ""
    if st_existing == 200 and not force:
        return BASE_URL + image_id + ".jpg", "exists", size, ""
    with open(jpg_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    payload = {"message": f"карточка {image_id}", "content": b64, "branch": "main"}
    if existing_sha:
        payload["sha"] = existing_sha
    st, res = gh(token, "PUT", api_url, payload)
    if st not in (200, 201):
        raise RuntimeError(f"GitHub PUT не удался для {image_id}: HTTP {st}")
    commit = str((res.get("commit") or {}).get("sha") or "") if isinstance(res, dict) else ""
    return BASE_URL + image_id + ".jpg", "uploaded", size, commit


def main():
    ap = argparse.ArgumentParser(description="JPEG 88 + загрузка wide-карточек в assets/kanal через GitHub API")
    ap.add_argument("--manifest", required=True, help="JSON-список строк публикаций")
    ap.add_argument("--src", required=True, help="Папка с wide_<id>.png")
    ap.add_argument("--out", required=True, help="Папка для временных JPEG")
    ap.add_argument("--force", action="store_true", help="Перезаписать существующий файл на GitHub")
    ap.add_argument("--quiet", action="store_true", help="Не выводить имена и размеры файлов")
    args = ap.parse_args()
    token = get_token()
    repo = repo_name()
    with open(args.manifest, encoding="utf-8") as f:
        rows = json.load(f)
    if isinstance(rows, dict) and "rows" in rows:
        rows = rows["rows"]
    if not isinstance(rows, list):
        raise RuntimeError("Манифест должен быть списком строк")
    image_ids = []
    for row in rows:
        image_id = str(row.get("image_id") or row.get("post_id") or "").strip()
        if not image_id:
            raise RuntimeError("В манифесте нет post_id/image_id")
        row["image_id"] = image_id
        if image_id not in image_ids:
            image_ids.append(image_id)
    urls = {}
    actions = {}
    commits = {}
    for image_id in image_ids:
        url, action, _size, commit = upload_one(token, repo, image_id, args.src, args.out, args.force)
        urls[image_id] = url
        actions[image_id] = action
        commits[image_id] = commit
    for row in rows:
        row["image_url"] = urls[row["image_id"]]
        row["image_action"] = actions[row["image_id"]]
        row["image_commit"] = commits[row["image_id"]]
    with open(args.manifest, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    uploaded = sum(1 for a in actions.values() if a == "uploaded")
    existing = sum(1 for a in actions.values() if a == "exists")
    if args.quiet:
        print(f"upload: картинок {len(image_ids)}, загружено {uploaded}, уже было {existing}")
    else:
        for image_id, action in actions.items():
            print(f"{image_id}: {action} -> {urls[image_id]}")
        print(f"upload: картинок {len(image_ids)}, загружено {uploaded}, уже было {existing}")


if __name__ == "__main__":
    main()
