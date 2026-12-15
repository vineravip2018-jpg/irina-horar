import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

API_HEADER = "X-Cards-Key"
POST_ID_RE = re.compile(r"^(vk|ok)_[a-z0-9_]{1,48}$")
URL_RE = re.compile(r"^https://irina-horar\.ru/assets/kanal/(?:vk|ok)_[a-z0-9_]{1,48}\.jpg$")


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


def main():
    ap = argparse.ArgumentParser(description="Запись image_url через ограниченный Cards Queue API")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    with open(args.manifest, encoding="utf-8") as f:
        rows = json.load(f)
    if isinstance(rows, dict) and "rows" in rows:
        rows = rows["rows"]
    if not isinstance(rows, list):
        raise RuntimeError("Манифест должен быть списком строк")
    targets = []
    for row in rows:
        rn = int(row.get("row") or row.get("row_number"))
        pid = str(row.get("post_id") or "").strip()
        channel = str(row.get("channel") or "").strip()
        target = str(row.get("image_url") or "").strip()
        if not target and row.get("image_id"):
            target = "https://irina-horar.ru/assets/kanal/" + str(row["image_id"]).strip() + ".jpg"
        if not POST_ID_RE.match(pid) or channel not in ("vk_irina", "ok_irina"):
            raise RuntimeError(f"Строка {rn}: недопустимые post_id/channel")
        if (channel == "vk_irina") != pid.startswith("vk_"):
            raise RuntimeError(f"Строка {rn}: канал не соответствует post_id")
        if not URL_RE.match(target):
            raise RuntimeError(f"Строка {rn}: недопустимый адрес картинки")
        st, res = api_request("setImageUrl", {
            "row_number": rn, "post_id": pid, "channel": channel, "image_url": target,
        })
        if st != 200 or not isinstance(res, dict) or not res.get("ok") or int(res.get("row_number") or 0) != rn:
            err = res.get("error") if isinstance(res, dict) else ""
            raise RuntimeError(f"Строка {rn}: запись отклонена (HTTP {st}, {err})")
        targets.append((rn, pid, channel, target))
        if not args.quiet:
            print(f"row {rn}: HTTP {st}")
    for attempt in range(5):
        st, data = api_request("getPosts")
        if st != 200 or not isinstance(data, dict) or not data.get("ok") or not isinstance(data.get("rows"), list):
            raise RuntimeError(f"Проверка чтением: ошибка (HTTP {st})")
        by_row = {int(r["row_number"]): r for r in data["rows"] if isinstance(r, dict) and str(r.get("row_number", "")).isdigit()}
        bad = []
        for rn, pid, channel, target in targets:
            r = by_row.get(rn)
            if not r or str(r.get("post_id")) != pid or str(r.get("channel")) != channel or str(r.get("image_url") or "") != target:
                bad.append(rn)
        if not bad:
            break
        if attempt == 4:
            raise RuntimeError("Проверка записи не прошла для строк: " + ", ".join(str(x) for x in bad))
        time.sleep(2)
    print(f"write: строк {len(rows)}, записано {len(targets)}")


if __name__ == "__main__":
    main()
