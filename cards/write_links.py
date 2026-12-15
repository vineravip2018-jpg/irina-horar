import argparse
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

CSV_TEMPLATE = "https://docs.google.com/spreadsheets/d/{doc_id}/export?format=csv&gid=0"


def fetch_posts_csv(doc_id, timeout=45):
    if not doc_id:
        raise RuntimeError("Не задан POSTS_DOC_ID")
    url = CSV_TEMPLATE.format(doc_id=urllib.parse.quote(doc_id, safe=""))
    req = urllib.request.Request(url, headers={"User-Agent": "irina-horar-cards"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8")
    except Exception as e:
        code = getattr(e, "code", "")
        raise RuntimeError(f"Не удалось прочитать Posts CSV (HTTP {code or 'network'})") from None
    records = list(csv.reader(io.StringIO(text)))
    if not records:
        raise RuntimeError("Posts CSV пуст")
    header = [h.strip() for h in records[0]]
    need = ["post_id", "channel", "image_url"]
    for col in need:
        if col not in header:
            raise RuntimeError(f"В Posts CSV нет колонки {col}")
    idx = {name: header.index(name) for name in header if name}
    rows = {}
    for line_no, rec in enumerate(records[1:], start=2):
        row = {"row_number": line_no}
        for name, col in idx.items():
            row[name] = rec[col] if col < len(rec) else ""
        rows[line_no] = row
    return rows


def call_endpoint(url, payload, timeout=40):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def main():
    ap = argparse.ArgumentParser(description="Запись image_url в Posts через kilo-sheets с проверкой post_id")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--endpoint", default=os.environ.get("KILO_SHEETS_URL", ""))
    ap.add_argument("--doc-id", default=os.environ.get("POSTS_DOC_ID", ""))
    ap.add_argument("--skip-readback-verify", action="store_true", help="Только для локального mock-теста")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    endpoint = (args.endpoint or "").strip()
    if not endpoint:
        raise RuntimeError("Не задан KILO_SHEETS_URL")
    doc_id = (args.doc_id or "").strip()
    with open(args.manifest, encoding="utf-8") as f:
        rows = json.load(f)
    if isinstance(rows, dict) and "rows" in rows:
        rows = rows["rows"]
    if not isinstance(rows, list):
        raise RuntimeError("Манифест должен быть списком строк")
    written = 0
    skipped = 0
    targets = []
    for row in rows:
        rn = int(row.get("row") or row.get("row_number"))
        pid = str(row.get("post_id") or "").strip()
        channel = str(row.get("channel") or "").strip()
        target = str(row.get("image_url") or "").strip()
        if not target and row.get("image_id"):
            target = "https://irina-horar.ru/assets/kanal/" + str(row["image_id"]).strip() + ".jpg"
        if not pid or not target:
            raise RuntimeError(f"Строка {rn}: в манифесте нет post_id/image_url")
        # Сверка непосредственно перед записью: защита от сдвига строк в таблице.
        fresh = fetch_posts_csv(doc_id)
        current = fresh.get(rn)
        if not current:
            raise RuntimeError(f"Строка {rn}: не найдена в Posts, запись отменена")
        if str(current.get("post_id") or "").strip() != pid:
            raise RuntimeError(f"Строка {rn}: post_id не совпал, запись отменена")
        if channel and str(current.get("channel") or "").strip() != channel:
            raise RuntimeError(f"Строка {rn}: channel не совпал, запись отменена")
        if str(current.get("image_url") or "").strip() == target:
            skipped += 1
            if not args.quiet:
                print(f"row {rn}: уже заполнено")
            targets.append((rn, target))
            continue
        payload = {
            "operation": "write",
            "documentId": doc_id,
            "sheetName": "Posts",
            "range": f"F{rn}:F{rn}",
            "values": [[target]],
        }
        st = call_endpoint(endpoint, payload)
        if st != 200:
            raise RuntimeError(f"Строка {rn}: kilo-sheets вернул HTTP {st}")
        written += 1
        targets.append((rn, target))
        if not args.quiet:
            print(f"row {rn}: HTTP {st}")
    if not args.skip_readback_verify:
        for attempt in range(5):
            fresh = fetch_posts_csv(doc_id)
            bad = []
            for rn, target in targets:
                current = fresh.get(rn)
                if not current or str(current.get("image_url") or "").strip() != target:
                    bad.append(rn)
            if not bad:
                break
            if attempt == 4:
                raise RuntimeError("Проверка записи image_url не прошла для строк: " + ", ".join(str(x) for x in bad))
            time.sleep(2)
    if args.quiet:
        print(f"write: строк {len(rows)}, записано {written}, уже было {skipped}")
    else:
        print(f"write: строк {len(rows)}, записано {written}, уже было {skipped}")


if __name__ == "__main__":
    main()
