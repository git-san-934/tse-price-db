"""yfinanceで更新されなかった銘柄を、SBIスクリーナーの株価で補完する。

yfinance(Yahoo Finance)は銘柄によって直近の日足が返ってこないことがある。
そこで portal リポジトリの SBIスクリーナー共通データ
(https://git-san-934.github.io/portal/sbi-screener/)にある「その日の現在値」を使い、
data/prices.db に行が無い (銘柄, 日付) だけを埋める。

## 補完のルール
- スクリーナーには1日1つの株価(現在値)しか無いため、始値・高値・安値・終値はすべて同じ値にする。
- 出来高はスクリーナーに無いため、当日の売買代金(千円)÷株価で概算する(売買代金が無ければ空)。
- yfinanceの行がすでにある (銘柄, 日付) は上書きしない(INSERT OR IGNORE)。
- 補完した行は、後日yfinanceがその日の日足を返せば fetch_prices.py の INSERT OR REPLACE で
  本物の値に置き換わる(自己修復)。
- 銘柄の最新日より前の日付(途中の欠け)も、スクリーナーにその日のデータがあれば埋める。

GitHub Actions(update-data.yml)では fetch_prices.py の中から呼ばれる。
単体実行も可: `python scripts/backfill_from_sbi.py [スクリーナーのdataフォルダ or URL]`
"""

from __future__ import annotations

import json
import sqlite3
import sys
import urllib.request
from datetime import date
from pathlib import Path

from db_common import DB_PATH, ensure_schema, recompute_ma

# 上から順に試す。Pages(github.io)が本来の公開先で、raw は Pages の再デプロイ待ちや障害時の予備。
SBI_DATA_BASES = [
    "https://git-san-934.github.io/portal/sbi-screener/data",
    "https://raw.githubusercontent.com/git-san-934/portal/main/sbi-screener/data",
]

# スクリーナーの history から何日分さかのぼって補完に使うか。
# prices.db の保持期間(約200日)よりずっと短くてよい(yfinanceの取りこぼしは直近に集中する)。
MAX_DATES = 10


def _load_json(base: str, name: str):
    if not base.startswith(("http://", "https://")):
        return json.loads((Path(base) / name).read_text(encoding="utf-8"))
    req = urllib.request.Request(f"{base}/{name}", headers={"User-Agent": "tse-price-db"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8"))


def to_db_code(sbi_code: str) -> str:
    """スクリーナーの4桁コード('7203', '130A')をDBの5桁表記('72030', '130A0')にする。"""
    return f"{sbi_code}0" if len(sbi_code) == 4 else sbi_code


def load_snapshots(bases: list[str]) -> list[tuple[str, dict[str, tuple[float, int | None]]]]:
    """[(日付, {DBコード: (株価, 概算出来高)})] を古い順に返す。どの取得先も駄目なら空。"""
    for base in bases:
        try:
            index = _load_json(base, "index.json")
            dates = sorted(index.get("dates") or [])[-MAX_DATES:]
            snapshots = []
            for d in dates:
                if date.fromisoformat(d).weekday() >= 5:
                    continue  # 土日は取引日ではない
                data = _load_json(base, f"history/{d}.json")
                cols = data["cols"]
                i_code, i_price = cols.index("code"), cols.index("price")
                i_value = cols.index("value") if "value" in cols else None
                prices = {}
                for row in data["rows"]:
                    price = row[i_price]
                    if price is None or price <= 0:
                        continue
                    value = row[i_value] if i_value is not None else None
                    # 売買代金は千円単位
                    volume = None if value is None else round(value * 1000 / price)
                    prices[to_db_code(str(row[i_code]))] = (float(price), volume)
                snapshots.append((data.get("as_of") or d, prices))
            print(f"[SBI補完] スクリーナーのデータを取得: {base} ({', '.join(d for d, _ in snapshots)})")
            return snapshots
        except Exception as exc:  # noqa: BLE001
            print(f"[SBI補完] 取得失敗 {base}: {exc}")
    return []


def backfill_from_sbi(conn: sqlite3.Connection, bases: list[str] | None = None) -> int:
    """prices に無い (銘柄, 日付) をスクリーナーの株価で埋め、補完した行数を返す。"""
    snapshots = load_snapshots(bases or SBI_DATA_BASES)
    if not snapshots:
        print("[SBI補完] スクリーナーのデータが無いためスキップします")
        return 0

    codes = {r[0] for r in conn.execute("SELECT code FROM stocks")}
    touched: set[str] = set()
    total = 0
    for d, prices in snapshots:
        existing = {r[0] for r in conn.execute("SELECT code FROM prices WHERE date = ?", (d,))}
        rows = [
            (code, d, p, p, p, p, vol)
            for code, (p, vol) in prices.items()
            if code in codes and code not in existing
        ]
        conn.executemany(
            "INSERT OR IGNORE INTO prices (code, date, open, high, low, close, volume) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        touched.update(r[0] for r in rows)
        added = len(rows)
        total += added
        print(f"[SBI補完] {d}: {added}銘柄を補完")

    for code in touched:
        recompute_ma(conn, code)
    conn.commit()
    print(f"[SBI補完] 合計 {total}行を補完しました({len(touched)}銘柄の移動平均を再計算)")
    return total


def main() -> None:
    from db_common import export_json

    bases = sys.argv[1:] or None
    conn = sqlite3.connect(DB_PATH)
    ensure_schema(conn)
    if backfill_from_sbi(conn, bases):
        export_json(conn, source="Yahoo Finance (yfinance) + SBIスクリーナー補完")
    conn.close()


if __name__ == "__main__":
    main()
