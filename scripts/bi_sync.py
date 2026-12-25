"""Kéo các bảng của hệ thống chứng từ về một database PostgreSQL khác để làm BI.

Chạy ở máy BI, không cần Django hay kết nối vào database nguồn: chỉ cần HTTPS và token.
    pip install requests psycopg2-binary

Biến môi trường:
    BI_API_URL      https://<máy-chủ>/api/reports/v1/
    BI_API_TOKEN    token có quyền tables:read
    BI_TARGET_DSN   postgresql://user:pass@host:5432/bi
    BI_TARGET_SCHEMA  mặc định f88_documents

    python bi_sync.py                       đồng bộ mọi bảng một lần
    python bi_sync.py --every 300           lặp lại mỗi 5 phút
    python bi_sync.py --tables d_Shops f_FolderDetail
    python bi_sync.py --full                tải lại toàn bộ

Mỗi bảng ghi trong một giao dịch: BI không bao giờ thấy bảng đang cập nhật dở.
"""
import argparse
import os
import sys
import time
from datetime import datetime

import psycopg2
import requests
from psycopg2 import sql
from psycopg2.extras import Json, execute_values
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TYPES = {"text": "text", "integer": "bigint", "decimal": "numeric", "float": "double precision", "boolean": "boolean",
         "date": "date", "datetime": "timestamp", "time": "time", "uuid": "uuid", "json": "jsonb"}
STATE = "_sync_state"
WARN_DAYS = 14


class Source:
    def __init__(self, root, token):
        self.root = root.rstrip("/") + "/"
        if not self.root.startswith("https://") and not self.root.startswith(("http://127.0.0.1", "http://localhost")):
            raise SystemExit("BI_API_URL phải dùng https để không lộ token.")
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {token}"
        self.http.mount(self.root, HTTPAdapter(max_retries=Retry(total=5, backoff_factor=1, status_forcelist=(429, 502, 503, 504))))

    def get(self, path, **params):
        response = self.http.get(self.root + path, params={k: v for k, v in params.items() if v is not None},
                                 timeout=(10, 180), allow_redirects=False)
        if response.status_code != 200:
            try:
                reason = response.json()["message"]
            except (ValueError, KeyError, TypeError):
                reason = response.text[:200]
            raise RuntimeError(f"{path}: HTTP {response.status_code} {reason}")
        return response.json()

    def pages(self, path, **params):
        page = self.get(path, **params)
        yield page
        while page["next_after"] is not None:
            page = self.get(path, **{**params, "after": page["next_after"]})
            yield page


def prepare_table(cursor, table, page):
    """Tạo bảng nếu chưa có, thêm cột mới nếu nguồn có thêm. Không xóa cột cũ để báo cáo BI không gãy."""
    pk = page["primary_key"]
    cursor.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(table, sql.SQL(", ").join(
        sql.SQL("{} {}{}").format(sql.Identifier(column["name"]), sql.SQL(TYPES[column["type"]]),
                                  sql.SQL(" PRIMARY KEY" if column["name"] == pk else "")) for column in page["columns"])))
    for column in page["columns"]:
        cursor.execute(sql.SQL("ALTER TABLE {} ADD COLUMN IF NOT EXISTS {} {}").format(
            table, sql.Identifier(column["name"]), sql.SQL(TYPES[column["type"]])))


def upsert(cursor, table, page):
    if not page["rows"]:
        return
    pk, names = page["primary_key"], [column["name"] for column in page["columns"]]
    documents = [index for index, column in enumerate(page["columns"]) if column["type"] == "json"]
    for row in page["rows"]:
        for index in documents:
            row[index] = None if row[index] is None else Json(row[index])
    updates = [sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(name)) for name in names if name != pk]
    statement = sql.SQL("INSERT INTO {} ({}) VALUES %s ON CONFLICT ({}) DO {}").format(
        table, sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(pk),
        sql.SQL("UPDATE SET ") + sql.SQL(", ").join(updates) if updates else sql.SQL("NOTHING"))
    execute_values(cursor, statement.as_string(cursor), page["rows"], page_size=1000)


def delete_missing(cursor, source, name, table, page):
    pk = sql.Identifier(page["primary_key"])
    kind = next(TYPES[column["type"]] for column in page["columns"] if column["name"] == page["primary_key"])
    cursor.execute(sql.SQL("CREATE TEMP TABLE _keys (id {}) ON COMMIT DROP").format(sql.SQL(kind)))
    for keys in source.pages(f"tables/{name}/keys/"):
        execute_values(cursor, "INSERT INTO _keys VALUES %s", [(key,) for key in keys["keys"]], page_size=10_000)
    cursor.execute(sql.SQL("DELETE FROM {0} t WHERE NOT EXISTS (SELECT 1 FROM _keys k WHERE k.id = t.{1})").format(table, pk))
    return cursor.rowcount


def sync_table(target, source, schema, name, full=False):
    table = sql.Identifier(schema, name)
    state = sql.Identifier(schema, STATE)
    with target, target.cursor() as cursor:
        cursor.execute(sql.SQL("SELECT since FROM {} WHERE table_name = %s").format(state), [name])
        saved = cursor.fetchone()
        since = None if full or not saved else saved[0]
        first, changed = None, 0
        for page in source.pages(f"tables/{name}/", since=since):
            if first is None:
                first = page
                prepare_table(cursor, table, page)
            elif (page["mode"], page["columns"]) != (first["mode"], first["columns"]):
                raise RuntimeError("Nguồn đổi cấu trúc giữa lúc đọc; lần chạy sau sẽ tự tải lại.")
            upsert(cursor, table, page)
            changed += page["count"]
        cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(table))
        deleted = 0
        if first["mode"] == "full" or cursor.fetchone()[0] != first["total"]:
            deleted = delete_missing(cursor, source, name, table, first)
        cursor.execute(sql.SQL(
            "INSERT INTO {} (table_name, since, source_rows, synced_at) VALUES (%s, %s, %s, now()) ON CONFLICT (table_name) "
            "DO UPDATE SET since = EXCLUDED.since, source_rows = EXCLUDED.source_rows, synced_at = EXCLUDED.synced_at"
        ).format(state), [name, first["next_since"], first["total"]])
    return first["mode"], changed, deleted, first["total"]


def run(source, dsn, schema, only=None, full=False):
    """Trả danh sách bảng lỗi. Một bảng lỗi không chặn các bảng khác."""
    target = psycopg2.connect(dsn)
    failed = []
    try:
        with target, target.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(hashtext(%s))", [f"bi_sync:{schema}"])
            if not cursor.fetchone()[0]:
                raise SystemExit("Một lượt đồng bộ khác đang chạy.")
            cursor.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
            cursor.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} (table_name text PRIMARY KEY, since text, "
                                   "source_rows bigint, synced_at timestamptz)").format(sql.Identifier(schema, STATE)))
        listing = source.get("tables/")
        if listing.get("token_expires_at"):
            expires = datetime.fromisoformat(listing["token_expires_at"])
            if (expires - datetime.now()).days < WARN_DAYS:
                print(f"CẢNH BÁO: token hết hạn lúc {expires:%d/%m/%Y %H:%M}. Hãy tạo token mới và đổi BI_API_TOKEN.",
                      file=sys.stderr, flush=True)
        names = [item["name"] for item in listing["tables"]]
        unknown = set(only or ()) - set(names)
        if unknown:
            raise SystemExit(f"Không có bảng: {', '.join(sorted(unknown))}")
        for name in only or names:
            started = time.monotonic()
            try:
                mode, changed, deleted, total = sync_table(target, source, schema, name, full)
            except (RuntimeError, requests.RequestException, psycopg2.Error) as error:
                failed.append(name)
                print(f"LỖI {name}: {error}", file=sys.stderr, flush=True)
                if target.closed:
                    break
                continue
            if changed or deleted or mode == "full":
                label = "tải lại" if mode == "full" else "cập nhật"
                print(f"{name}: {label} {changed} dòng, xóa {deleted}, nguồn có {total} ({time.monotonic() - started:.1f}s)", flush=True)
    finally:
        target.close()
    return failed


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # console Windows mặc định không in được tiếng Việt
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tables", nargs="+", help="chỉ đồng bộ các bảng này")
    parser.add_argument("--full", action="store_true", help="bỏ mốc cũ, tải lại toàn bộ")
    parser.add_argument("--every", type=int, metavar="GIÂY", help="lặp lại sau mỗi khoảng này")
    options = parser.parse_args()
    missing = [key for key in ("BI_API_URL", "BI_API_TOKEN", "BI_TARGET_DSN") if not os.getenv(key)]
    if missing:
        parser.error(f"thiếu biến môi trường {', '.join(missing)}")
    source = Source(os.environ["BI_API_URL"], os.environ["BI_API_TOKEN"])
    schema = os.getenv("BI_TARGET_SCHEMA", "f88_documents")
    full = options.full
    while True:
        try:
            failed = run(source, os.environ["BI_TARGET_DSN"], schema, options.tables, full)
        except (RuntimeError, requests.RequestException, psycopg2.Error) as error:
            if not options.every:
                raise SystemExit(f"LỖI: {error}")
            print(f"LỖI: {error}", file=sys.stderr, flush=True)
            failed = ["*"]
        if not options.every:
            raise SystemExit(1 if failed else 0)
        full = full and bool(failed)
        time.sleep(options.every)


if __name__ == "__main__":
    main()
