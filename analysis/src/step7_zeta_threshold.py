# ==== zetaの閾値：「zetaをどれだけ使ったら、その日は使いすぎになりやすいか」 ====
# 考え方：zetaの分数に「しきい値」を置いて、しきい値以上なら「使いすぎの日」と予想する。
#   使いすぎの日のうち、予想が当たった割合   ＝ 当てた率（再現率）
#   通常の日のうち、予想が外れた（誤警報の）割合 ＝ 誤警報率
#   「当てた率 − 誤警報率」（J）が最大になるしきい値を、候補にする
# 注意：zetaは娯楽合計の一部なので、zetaが多い日が使いすぎになりやすいのは、ある程度は当たり前。
#       ここでは「どのあたりが境目か」と「その日の途中でも使えるか」を見る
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
APP = 'zeta'
N_BOOT = 1000            # 境目のぶれを見るための、引き直しの回数
rng = np.random.default_rng(42)     # 乱数の種を固定


# ---------------------------------------------------------------
# 準備：日ごとの合計と、日ごと・時間ごとのzeta／全体の分数
# ---------------------------------------------------------------
rows = []
with open(str(OUT_DIR / 'events_classified.csv')) as f:
    for r in csv.DictReader(f):
        if r['entertainment'] == 'yes':
            r['sec'] = float(r['sec'])
            r['t'] = datetime.fromisoformat(r['start_jst'])
            rows.append(r)

all_days = set()
with open(str(OUT_DIR / 'events_clean.csv')) as f:
    for r in csv.DictReader(f):
        all_days.add(r['day4'])
all_days = sorted(all_days)
full_days = all_days[1:-1]                          # 初日・最終日は外す（54日）

day_min = {}                                        # 日ごとの娯楽合計（分）
zeta_day = {}                                       # 日ごとのzetaの分
for d in full_days:
    day_min[d] = 0.0
    zeta_day[d] = 0.0
hour_zeta = defaultdict(lambda: defaultdict(float))     # hour_zeta[日][時] = zetaの分（時は4〜27）
hour_all = defaultdict(lambda: defaultdict(float))      # hour_all[日][時] = 娯楽全体の分

for r in rows:
    day = r['day4']
    if day not in day_min:
        continue
    day_min[day] += r['sec'] / 60
    if r['app'] == APP:
        zeta_day[day] += r['sec'] / 60

    # 1時間の枠をまたぐ利用は、枠ごとに切って振り分ける
    start = r['t']
    end = start + timedelta(seconds=r['sec'])
    while start < end:
        next_hour = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        piece_end = min(end, next_hour)
        hour = start.hour if start.hour >= 4 else start.hour + 24
        minutes = (piece_end - start).total_seconds() / 60
        hour_all[day][hour] += minutes
        if r['app'] == APP:
            hour_zeta[day][hour] += minutes
        start = piece_end


def label_of(day, threshold):
    """その日が使いすぎなら True"""
    return day_min[day] > threshold


def confusion(values, days, cut, threshold):
    """values[日] >= cut なら「使いすぎ」と予想したときの、4つの数を返す
    tp：予想も実際も使いすぎ / fn：実際は使いすぎなのに見逃し
    fp：実際は通常なのに誤警報 / tn：予想も実際も通常"""
    tp = fn = fp = tn = 0
    for d in days:
        predicted = values[d] >= cut
        actual = label_of(d, threshold)
        if predicted and actual:
            tp += 1
        elif (not predicted) and actual:
            fn += 1
        elif predicted and (not actual):
            fp += 1
        else:
            tn += 1
    return tp, fn, fp, tn


def rates(tp, fn, fp, tn):
    """当てた率・誤警報率・J・的中率（警報が出た日のうち本当に使いすぎだった割合）を返す"""
    tpr = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    precision = tp / (tp + fp) if (tp + fp) > 0 else float('nan')
    return tpr, fpr, tpr - fpr, precision


def best_cut(values, days, threshold):
    """Jが最大になるしきい値を返す（同点なら小さいほう）。候補は、その日々の値そのもの"""
    best = None
    for cut in sorted(set(round(values[d], 1) for d in days)):
        tp, fn, fp, tn = confusion(values, days, cut, threshold)
        tpr, fpr, j, precision = rates(tp, fn, fp, tn)
        if best is None or j > best[1] + 1e-9:
            best = (cut, j)
    return best[0]


over_days = [d for d in full_days if label_of(d, THRESHOLD)]
normal_days = [d for d in full_days if not label_of(d, THRESHOLD)]
print(f'使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日')


# ---------------------------------------------------------------
# 1) zetaの1日の分数：使いすぎの日と通常の日の分布
# ---------------------------------------------------------------
print('\n[1] zetaの1日の分数の分布')
for name, days in (('使いすぎの日', over_days), ('通常の日', normal_days)):
    values = sorted(zeta_day[d] for d in days)
    print(f'  {name}（{len(days)}日）: 最小{values[0]:.0f} / 25%点{np.percentile(values, 25):.0f} / '
          f'中央値{np.median(values):.0f} / 75%点{np.percentile(values, 75):.0f} / 最大{values[-1]:.0f}分')
    zero = sum(1 for v in values if v < 1)
    print(f'    zetaを使わなかった日：{zero}日')


# ---------------------------------------------------------------
# 2) しきい値ごとの当たり方（1日の合計）
# ---------------------------------------------------------------
print('\n[2] しきい値ごとの当たり方（zetaの1日の分数 ≥ しきい値 なら「使いすぎ」と予想）')
print('   しきい値   当てた率   誤警報率    J     警報の日数  警報が当たった割合')
table = []
for cut in range(0, 201, 10):
    tp, fn, fp, tn = confusion(zeta_day, full_days, cut, THRESHOLD)
    tpr, fpr, j, precision = rates(tp, fn, fp, tn)
    print(f'   {cut:4d}分   {tpr * 100:5.0f}%   {fpr * 100:5.0f}%   {j:+.2f}   {tp + fp:3d}日     {precision * 100:5.0f}%')
    table.append([cut, round(tpr * 100), round(fpr * 100), round(j, 2), tp + fp, round(precision * 100)])

best = best_cut(zeta_day, full_days, THRESHOLD)
tp, fn, fp, tn = confusion(zeta_day, full_days, best, THRESHOLD)
tpr, fpr, j, precision = rates(tp, fn, fp, tn)
print(f'\n  Jが最大のしきい値：{best:.0f}分 → 当てた率{tpr * 100:.0f}%（{tp}/{tp + fn}日）、'
      f'誤警報率{fpr * 100:.0f}%（{fp}/{fp + tn}日）、警報が当たった割合{precision * 100:.0f}%')

with open(str(OUT_DIR / 'result_zeta_threshold.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['zetaの分(しきい値)', '当てた率(%)', '誤警報率(%)', 'J(当てた率-誤警報率)', '警報が出た日数', '警報が当たった割合(%)'])
    w.writerows(table)


# ---------------------------------------------------------------
# 3) 境目は安定しているか（日を引き直して、最適なしきい値のばらつきを見る）
# ---------------------------------------------------------------
print('\n[3] 最適なしきい値のぶれ')
boot_cuts = []
for i in range(N_BOOT):
    sample = list(rng.choice(full_days, size=len(full_days), replace=True))   # 日を重複ありで引き直す
    # 引き直した日で、しきい値を決め直す（重複した日は values の辞書に1つだけなので、一意にして使う）
    unique_days = sorted(set(sample))
    boot_cuts.append(best_cut(zeta_day, unique_days, THRESHOLD))
low, high = np.percentile(boot_cuts, [2.5, 97.5])
print(f'  引き直しても、最適なしきい値は {low:.0f}〜{high:.0f}分（中央値{np.median(boot_cuts):.0f}分）の範囲に入る')

# 前半で決めて後半で試す／後半で決めて前半で試す
print('\n  前半で決めて後半で試す（逆も）')
half = len(full_days) // 2
first_half, second_half = full_days[:half], full_days[half:]
for train_name, train, test_name, test in (('前半', first_half, '後半', second_half), ('後半', second_half, '前半', first_half)):
    cut = best_cut(zeta_day, train, THRESHOLD)
    tp, fn, fp, tn = confusion(zeta_day, test, cut, THRESHOLD)
    tpr, fpr, j, precision = rates(tp, fn, fp, tn)
    print(f'    {train_name}で決めたしきい値{cut:.0f}分 → {test_name}では 当てた率{tpr * 100:.0f}%（{tp}/{tp + fn}）、誤警報率{fpr * 100:.0f}%（{fp}/{fp + tn}）')

# 使いすぎの基準を変えたとき
print('\n  使いすぎの基準を変えたとき')
for th in (210, 240, 270):
    n_over = sum(1 for d in full_days if label_of(d, th))
    cut = best_cut(zeta_day, full_days, th)
    tp, fn, fp, tn = confusion(zeta_day, full_days, cut, th)
    tpr, fpr, j, precision = rates(tp, fn, fp, tn)
    print(f'    {th}分（使いすぎ{n_over}日）: 最適なしきい値{cut:.0f}分 → 当てた率{tpr * 100:.0f}%、誤警報率{fpr * 100:.0f}%')


# ---------------------------------------------------------------
# 4) 日の途中でも使えるか（時刻ごとの、そこまでの累積分数）
# ---------------------------------------------------------------
print('\n[4] 日の途中の累積（その時刻までのzetaの累積分 ≥ しきい値）。比較：娯楽全体の累積')
print('   時刻   対象        最適しきい値  当てた率  誤警報率   J')
cum_rows = []
for hour in (12, 15, 18, 21):
    for name, source in (('zeta', hour_zeta), ('娯楽全体', hour_all)):
        values = {}
        for d in full_days:
            total = 0.0
            for h in range(4, hour):            # 4時台〜(hour-1)時台の累積
                total += source[d][h]
            values[d] = total
        cut = best_cut(values, full_days, THRESHOLD)
        tp, fn, fp, tn = confusion(values, full_days, cut, THRESHOLD)
        tpr, fpr, j, precision = rates(tp, fn, fp, tn)
        print(f'   {hour:2d}時  {name:6s}   {cut:7.0f}分     {tpr * 100:4.0f}%    {fpr * 100:4.0f}%   {j:+.2f}')
        cum_rows.append([hour, name, round(cut), round(tpr * 100), round(fpr * 100), round(j, 2)])

with open(str(OUT_DIR / 'result_zeta_cumulative.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['時刻(その時までの累積)', '対象', '最適しきい値(分)', '当てた率(%)', '誤警報率(%)', 'J'])
    w.writerows(cum_rows)
