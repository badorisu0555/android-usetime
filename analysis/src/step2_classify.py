# ==== 手順2：分類（整形済みデータにカテゴリを当てる） ====
import os
from pathlib import Path

# ---- 入出力の場所（リポジトリ直下からの相対。環境変数で切り替えられる）----
#   入力（ActivityWatchの書き出し）：data/sample（ダミー）。実データは data/raw に置き、AW_DATA_DIR=data/raw で指定する
#   出力（途中のCSVや結果）        ：output/
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('AW_DATA_DIR', ROOT / 'data' / 'sample'))
OUT_DIR = Path(os.environ.get('AW_OUT_DIR', ROOT / 'output'))
OUT_DIR.mkdir(parents=True, exist_ok=True)
import sys, csv
sys.path.insert(0, str(Path(__file__).resolve().parent))   # 同じフォルダの category_map を読めるようにする
from collections import defaultdict
try:
    # 本人用の全アプリ表（公開しない）があれば、そちらを使う
    from category_map_private import CATEGORY, UNSURE   # パッケージ名 → カテゴリ（本人確定）
except ImportError:
    from category_map import CATEGORY, UNSURE           # 公開用の最小版

ENT = {'SNS', 'ゲーム'}                        # 娯楽に数えるカテゴリ
rows = list(csv.DictReader(open(str(OUT_DIR / 'events_clean.csv'))))

# --- 1) カテゴリを当てる。表にないパッケージは「未分類」にする（娯楽の合計には入れない）
unclassified = defaultdict(lambda: [0.0, set(), ''])   # package -> [秒, 日の集合, アプリ名]
for r in rows:
    cat = CATEGORY.get(r['package'])
    if cat is None:
        cat = '未分類'
        u = unclassified[r['package']]
        u[0] += float(r['sec'])      # 秒を足す
        u[1].add(r['day4'])          # 使った日を追加
        u[2] = r['app']              # アプリ名
    r['category'] = cat
    r['entertainment'] = 'yes' if cat in ENT else 'no'   # 娯楽フラグ

# --- 2) 保存（手順3以降はこのファイルを使う）
with open(str(OUT_DIR / 'events_classified.csv'), 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)

# --- 3) 確認：カテゴリ別の合計時間
tot = sum(float(r['sec']) for r in rows)
by_cat = defaultdict(float)
for r in rows: by_cat[r['category']] += float(r['sec'])
print(f'全体 {tot/3600:.1f}時間（{len(rows):,}行）')
print('--- カテゴリ別（時間 / 割合）')
for c, s in sorted(by_cat.items(), key=lambda x: -x[1]):
    print(f'  {c:6s} {s/3600:7.1f}h  {s/tot*100:5.1f}%')
ent = sum(s for c, s in by_cat.items() if c in ENT)
print(f'娯楽（SNS+ゲーム） {ent/60:,.0f}分 = {ent/3600:.1f}h（{ent/tot*100:.1f}%）')

# --- 4) 確認：娯楽アプリ別の合計
by_app = defaultdict(float)
for r in rows:
    if r['entertainment'] == 'yes': by_app[(r['app'], r['category'])] += float(r['sec'])
print('--- 娯楽アプリ別（分、上位）')
for (a, c), s in sorted(by_app.items(), key=lambda x: -x[1])[:12]:
    print(f'  {a:14s} {c:4s} {s/60:8.1f}')
print(f'  （娯楽アプリ数 {len(by_app)}）')

# --- 5) 未分類の報告
print('--- 未分類（表にないパッケージ）:', len(unclassified), '件')
for p, (s, d, a) in sorted(unclassified.items(), key=lambda x: -x[1][0]):
    print(f'  {a} | {p} | {s/60:.1f}分 | {len(d)}日')

# --- 6) 本人が「要確認」にしていたアプリの利用量
print('--- 用途不明で仮分類したアプリ（要確認）')
by_pkg = defaultdict(float)
for r in rows: by_pkg[r['package']] += float(r['sec'])
for p in UNSURE:
    print(f'  {p} | {CATEGORY[p]} | {by_pkg.get(p,0)/60:.1f}分')
