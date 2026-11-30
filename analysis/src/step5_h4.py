# ==== H4の検証：「使いすぎの日は、使いすぎてない日と比べて、日中と朝方によく見ている」 ====
# 「よく見ている」を、次の2つで測る
#   (1) その時間帯の娯楽の分数（絶対量）… 使いすぎの日は合計が大きいので、どの時間帯も増えやすい
#   (2) その時間帯が1日の娯楽に占める割合（偏り）… 「その時間帯に特に偏っているか」はこちらで見る
# 時間帯の区切り（4時始まり。24〜27時は深夜0〜3時）
#   朝方 4〜9時 / 日中 9〜18時（本人確認済み） / 夜 18〜24時 / 深夜 24〜28時
import os
from pathlib import Path

# ---- 入出力の場所（リポジトリ直下からの相対。環境変数で切り替えられる）----
#   入力（ActivityWatchの書き出し）：data/sample（ダミー）。実データは data/raw に置き、AW_DATA_DIR=data/raw で指定する
#   出力（途中のCSVや結果）        ：output/
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('AW_DATA_DIR', ROOT / 'data' / 'sample'))
OUT_DIR = Path(os.environ.get('AW_OUT_DIR', ROOT / 'output'))
OUT_DIR.mkdir(parents=True, exist_ok=True)
import csv
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

THRESHOLD = 240          # 使いすぎの基準（分）
N_BOOT = 2000            # ブートストラップの繰り返し回数
rng = np.random.default_rng(42)     # 乱数の種を固定（何回実行しても同じ結果）

WINDOWS = {              # 時間帯の名前 → (開始時, 終了時)。終了時は含まない
    '朝方': (4, 9),
    '日中': (9, 18),
    '夜': (18, 24),
    '深夜': (24, 28),
}


# ---------------------------------------------------------------
# 準備：日ごと・時間ごとの娯楽の分数を作る
# ---------------------------------------------------------------
rows = []                                           # 娯楽アプリの行を入れるリスト
with open(str(OUT_DIR / 'events_classified.csv')) as f:
    for r in csv.DictReader(f):
        if r['entertainment'] != 'yes':             # 娯楽でない行は使わない
            continue
        r['sec'] = float(r['sec'])
        r['t'] = datetime.fromisoformat(r['start_jst'])
        rows.append(r)

all_days = set()
with open(str(OUT_DIR / 'events_clean.csv')) as f:
    for r in csv.DictReader(f):
        all_days.add(r['day4'])
all_days = sorted(all_days)
full_days = all_days[1:-1]                          # 初日・最終日は1日分そろっていないので外す（54日）

day_min = {}                                        # 日ごとの娯楽の合計（分）
for d in full_days:
    day_min[d] = 0.0
hour_min = defaultdict(lambda: defaultdict(float))  # hour_min[日][時] = 分（時は4〜27）

for r in rows:
    day = r['day4']
    if day not in day_min:
        continue
    day_min[day] += r['sec'] / 60

    # 利用が1時間の枠をまたぐときは、枠ごとに切って振り分ける
    start = r['t']
    end = start + timedelta(seconds=r['sec'])
    while start < end:
        next_hour = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        piece_end = min(end, next_hour)
        hour = start.hour if start.hour >= 4 else start.hour + 24
        hour_min[day][hour] += (piece_end - start).total_seconds() / 60
        start = piece_end


def window_minutes(day, start_hour, end_hour):
    """その日の、start_hour時台〜(end_hour-1)時台の娯楽の分数を足して返す"""
    total = 0.0
    for h in range(start_hour, end_hour):
        total += hour_min[day][h]
    return total


def split_days(threshold):
    """基準を超えた日（使いすぎ）と、超えなかった日（通常）に分けて返す"""
    over = []
    normal = []
    for d in full_days:
        if day_min[d] > threshold:
            over.append(d)
        else:
            normal.append(d)
    return over, normal


def boot_diff(a, b):
    """a の平均 − b の平均 と、95%信頼区間（日を重複ありで引き直す方法）を返す"""
    a = np.array(a, dtype=float)
    b = np.array(b, dtype=float)
    diffs = []
    for i in range(N_BOOT):
        sample_a = rng.choice(a, size=len(a), replace=True)
        sample_b = rng.choice(b, size=len(b), replace=True)
        diffs.append(sample_a.mean() - sample_b.mean())
    low, high = np.percentile(diffs, [2.5, 97.5])
    return a.mean() - b.mean(), low, high


def judge(low, high):
    """95%区間が0をまたがなければ「差あり」"""
    if low > 0 or high < 0:
        return '差あり'
    return '差があるとは言えない'


over_days, normal_days = split_days(THRESHOLD)
print(f'使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日\n')

summary = []        # 結果のまとめ（CSVにする）


# ---------------------------------------------------------------
# 1) 時間帯ごとに、使いすぎの日と通常の日を比べる
# ---------------------------------------------------------------
print('[1] 時間帯別：使いすぎの日 vs 通常の日')
print('    ※ 分数は、合計が大きい日ほどどの時間帯も増えやすい。偏りは「割合」で見る')
day_share = {}                      # day_share[時間帯名][日] = 1日の娯楽に占める割合(%)
for name, (h0, h1) in WINDOWS.items():
    minutes = {}
    share = {}
    for d in full_days:
        minutes[d] = window_minutes(d, h0, h1)
        share[d] = minutes[d] / day_min[d] * 100
    day_share[name] = share

    # 分数の比較
    a = []
    for d in over_days:
        a.append(minutes[d])
    b = []
    for d in normal_days:
        b.append(minutes[d])
    diff, low, high = boot_diff(a, b)
    print(f'  {name}（{h0 % 24}〜{h1 % 24 if h1 % 24 else 24}時）分数: 使いすぎ{np.mean(a):6.1f} / 通常{np.mean(b):6.1f} / '
          f'差{diff:+6.1f}（{low:+.1f}〜{high:+.1f}）→ {judge(low, high)}')
    summary.append(['H4', f'{name}の分数', round(np.mean(a), 1), round(np.mean(b), 1),
                    round(diff, 1), round(low, 1), round(high, 1), judge(low, high)])

    # 割合の比較
    a = []
    for d in over_days:
        a.append(share[d])
    b = []
    for d in normal_days:
        b.append(share[d])
    diff, low, high = boot_diff(a, b)
    print(f'    {"":>11s} 割合: 使いすぎ{np.mean(a):5.1f}% / 通常{np.mean(b):5.1f}% / '
          f'差{diff:+5.1f}pt（{low:+.1f}〜{high:+.1f}）→ {judge(low, high)}')
    summary.append(['H4', f'{name}の割合(%)', round(np.mean(a), 1), round(np.mean(b), 1),
                    round(diff, 1), round(low, 1), round(high, 1), judge(low, high)])


# ---------------------------------------------------------------
# 2) 1時間ごとの平均（どの時間で差が出ているか）
# ---------------------------------------------------------------
print('\n[2] 1時間ごとの平均分（使いすぎの日 / 通常の日 / 差）')
hourly_rows = []
for h in range(4, 28):
    a = []
    for d in over_days:
        a.append(hour_min[d][h])
    b = []
    for d in normal_days:
        b.append(hour_min[d][h])
    ratio = np.mean(a) / np.mean(b) if np.mean(b) > 0 else float('nan')
    hourly_rows.append([h, round(np.mean(a), 1), round(np.mean(b), 1), round(np.mean(a) - np.mean(b), 1), round(ratio, 2)])
    bar = '■' * int(max(np.mean(a) - np.mean(b), 0) / 1.5)           # 使いすぎの日のほうが多い分を棒で表示
    print(f'  {h:2d}時台 {np.mean(a):5.1f} / {np.mean(b):5.1f} / 差{np.mean(a) - np.mean(b):+5.1f}分 {bar}')


# ---------------------------------------------------------------
# 3) 前半27日と後半27日で、同じ向きか
# ---------------------------------------------------------------
print('\n[3] 前半27日・後半27日で別々に（割合の差pt。使いすぎ−通常）')
half = len(full_days) // 2
for part_name, days in (('前半', full_days[:half]), ('後半', full_days[half:])):
    over_p, normal_p = [], []
    for d in days:
        if day_min[d] > THRESHOLD:
            over_p.append(d)
        else:
            normal_p.append(d)
    line = f'  {part_name}（使いすぎ{len(over_p)}日/通常{len(normal_p)}日）:'
    for name in ('朝方', '日中'):
        a = []
        for d in over_p:
            a.append(day_share[name][d])
        b = []
        for d in normal_p:
            b.append(day_share[name][d])
        line += f' {name} {np.mean(a) - np.mean(b):+.1f}pt'
    print(line)


# ---------------------------------------------------------------
# 4) 感度分析：使いすぎの基準と、「朝方」の範囲を変えても同じか
# ---------------------------------------------------------------
print('\n[4] 感度（割合の差pt = 使いすぎ−通常、95%区間）')
print('  使いすぎの基準を変える')
for th in (210, 240, 270):
    over_t, normal_t = split_days(th)
    line = f'    {th}分（使いすぎ{len(over_t)}日）:'
    for name in ('朝方', '日中'):
        a = []
        for d in over_t:
            a.append(day_share[name][d])
        b = []
        for d in normal_t:
            b.append(day_share[name][d])
        diff, low, high = boot_diff(a, b)
        line += f' {name} {diff:+.1f}（{low:+.1f}〜{high:+.1f}）'
    print(line)

print('  「朝方」の範囲を変える（基準は240分）')
for h0, h1 in ((4, 9), (6, 9), (6, 12)):
    a = []
    for d in over_days:
        a.append(window_minutes(d, h0, h1) / day_min[d] * 100)
    b = []
    for d in normal_days:
        b.append(window_minutes(d, h0, h1) / day_min[d] * 100)
    diff, low, high = boot_diff(a, b)
    print(f'    {h0}〜{h1}時: 使いすぎ{np.mean(a):5.1f}% / 通常{np.mean(b):5.1f}% / 差{diff:+.1f}pt（{low:+.1f}〜{high:+.1f}）→ {judge(low, high)}')


# ---------------------------------------------------------------
# 保存
# ---------------------------------------------------------------
with open(str(OUT_DIR / 'result_H4_hourly.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['時(4〜27)', '使いすぎの日の平均(分)', '通常の日の平均(分)', '差(分)', '比(使いすぎ÷通常)'])
    w.writerows(hourly_rows)

with open(str(OUT_DIR / 'result_H4_summary.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['仮説', '指標', '使いすぎの日', '通常の日', '差', '95%区間の下限', '95%区間の上限', '判定'])
    w.writerows(summary)
