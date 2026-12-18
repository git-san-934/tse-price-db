# 設計

## 実装
- `scripts/backfill_from_sbi.py` を新規追加し、`fetch_prices.py` の `sync_prices()` の直後に `backfill_from_sbi(conn)` を呼ぶ。
- 取得先: `https://git-san-934.github.io/portal/sbi-screener/data/`(失敗時は raw.githubusercontent.com の同じパス)。
  `index.json` の日付一覧から直近10日分の `history/YYYY-MM-DD.json` を読む(土日の日付は除外)。
- コード変換: スクリーナーの4桁コード(`7203`, `130A`)→ DB の5桁表記(`72030`, `130A0`)。
- その日の行が無い銘柄だけ `INSERT OR IGNORE` で追加:
  - open = high = low = close = price(現在値)
  - volume = 当日売買代金(千円)× 1000 ÷ price の概算。売買代金が無ければ NULL。
- 追加した銘柄だけ `recompute_ma()` で移動平均を再計算する。
- 補完した行がある場合、latest.json の `source` を「Yahoo Finance (yfinance) + SBIスクリーナー補完」にする。

## 自己修復
後日 yfinance がその日の日足を返せば、`fetch_prices.py` の `INSERT OR REPLACE` で本物の OHLCV に置き換わる。

## 影響範囲・制約
- スクリーナーは1日1回の手動アップロードのため、アップロードが無かった日は補完できない。
- スクリーナーの値は「アップロード時点の現在値」なので、大引け前のCSVなら終値とずれる。
- ETF・TOKYO PRO MARKET などスクリーナーに無い銘柄は補完されない。
- 週次DB(prices_weekly.db)は対象外。
