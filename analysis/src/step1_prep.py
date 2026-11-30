# ==== 手順1：整形（ActivityWatchの書き出し → 分析用の2つのCSV） ====
import os
from pathlib import Path

# ---- 入出力の場所（リポジトリ直下からの相対。環境変数で切り替えられる）----
#   入力（ActivityWatchの書き出し）：data/sample（ダミー）。実データは data/raw に置き、AW_DATA_DIR=data/raw で指定する
#   出力（途中のCSVや結果）        ：output/
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('AW_DATA_DIR', ROOT / 'data' / 'sample'))
OUT_DIR = Path(os.environ.get('AW_OUT_DIR', ROOT / 'output'))
OUT_DIR.mkdir(parents=True, exist_ok=True)
import json, csv
from collections import Counter
from datetime import datetime, timezone, timedelta

UP  = str(DATA_DIR) + '/'      # 入力の置き場所
OUT = str(OUT_DIR) + '/'       # 出力の置き場所
JST = timezone(timedelta(hours=9))   # 日本時間（元データはUTCなので変換が必要）
CUT = timedelta(hours=4)             # 1日の区切り＝朝4時（本人確認済み）

# 元データは「書き出した時点までの全記録」。aw-buckets-export.json（最新）を主に使い、
# ロック解除だけ欠けがあるので aw-buckets-export-oldest.json（古い書き出し）で補う
main   = json.load(open(UP + 'aw-buckets-export.json'))['buckets']
oldest = json.load(open(UP + 'aw-buckets-export-oldest.json'))['buckets']

def to_jst(s):
    # '2026-09-20T02:22:00Z' などのUTC文字列 → 日本時間のdatetime
    return datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(JST)

def day4(t):
    # 朝4時区切りの「日」：4時間引いた日付。例）9/21 02:00 → 9/20の夜として数える
    return (t - CUT).date()

# ---------- A) 前面アプリ（aw-watcher-android） ----------
raw = main['aw-watcher-android']['events']
rows, split_count = [], 0
for e in raw:
    st = to_jst(e['timestamp'])
    en = st + timedelta(seconds=e['duration'])
    first = True
    while st < en:
        # st が属する日の「終わり」＝翌朝4:00
        d0 = (st - CUT).replace(hour=0, minute=0, second=0, microsecond=0)
        boundary = d0 + timedelta(days=1) + CUT
        seg_end = min(en, boundary)          # 4時をまたぐなら、そこで切る
        if not first: split_count += 1       # 分割で増えた行を数える（確認用）
        first = False
        rows.append((day4(st).isoformat(), st.isoformat(),
                     (seg_end - st).total_seconds(),
                     e['data']['package'],   # classname(画面名)ではなくパッケージで集計
                     e['data']['app']))
        st = seg_end

with open(OUT + 'events_clean.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['day4', 'start_jst', 'sec', 'package', 'app'])
    w.writerows(rows)

# ---------- B) ロック解除（aw-watcher-android-unlock） ----------
# 時刻だけが入っている。2ファイルを時刻で和集合にして重複を消す
ts_main   = {e['timestamp'] for e in main['aw-watcher-android-unlock']['events']}
ts_oldest = {e['timestamp'] for e in oldest['aw-watcher-android-unlock']['events']}
unlocks = sorted(to_jst(t) for t in (ts_main | ts_oldest))
with open(OUT + 'unlock_clean.csv', 'w', newline='') as f:
    w = csv.writer(f)
    w.writerow(['day4', 'time_jst'])
    for t in unlocks:
        w.writerow([day4(t).isoformat(), t.isoformat()])

# ---------- C) 確認：整形で何が変わったか ----------
raw_sec = sum(e['duration'] for e in raw)
out_sec = sum(r[2] for r in rows)
print(f'前面アプリ 元イベント {len(raw):,} → 整形後 {len(rows):,} 行（4時またぎで {split_count} 行増）')
print(f'  合計時間 元 {raw_sec/3600:.1f}h → 整形後 {out_sec/3600:.1f}h （差 {abs(raw_sec-out_sec):.1f}秒）')
print(f'  Webバケット {len(main["aw-watcher-android-web"]["events"]):,} 件は使わない')
print(f'ロック解除 本体:{len(ts_main):,} + 最古:{len(ts_oldest):,} → 和集合 {len(unlocks):,}')

days = sorted({r[0] for r in rows})
print(f'期間 {days[0]} 〜 {days[-1]}（{len(days)}日）')
# 抜けている日がないか（連続しているか）
d0, d1 = datetime.fromisoformat(days[0]), datetime.fromisoformat(days[-1])
print('  抜けた日:', [str((d0+timedelta(i)).date()) for i in range((d1-d0).days+1)
                     if str((d0+timedelta(i)).date()) not in days] or 'なし')
# 初日・最終日は一部だけなので、分析から外す候補
per_day = Counter()
for r in rows: per_day[r[0]] += r[2]
for d in (days[0], days[-1]):
    print(f'  端の日 {d}: 記録 {per_day[d]/3600:.1f}h / 開始 {min(r[1] for r in rows if r[0]==d)[11:16]}')
