# ==== 手順4：仮説の検証（H1・H2・H3） ====
# 方針：機械学習は使わず「使いすぎの日」と「通常の日」を比べる。差には信頼区間（ブートストラップ）をつける
#   H1：同じアプリでの連続利用が、使いすぎの日は大きい（7割を超えていそう）
#   H2：夜の19〜21時に集中していそう
#   H3：日中にほとんど使えなかった日に、使いすぎていそう
# 各ブロックは「計算 → すぐ結果を表示」の順に、上から読めば結果まで追える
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
import statistics as st
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
from scipy.stats import spearmanr

THRESHOLD = 240          # 使いすぎの基準（分）。240分を超えた日＝使いすぎの日
MERGE_GAP = 60           # 同じアプリでこの秒数以内の再開は「1回の連続利用」にまとめる
LONG = 16                # 「長い連続利用」の基準（分）。手順3の上位10%＝16分
EVENING = (19, 21)       # 夜の時間帯：19時台と20時台（19:00〜21:00）
DAYTIME = (9, 18)        # 日中：9時台〜17時台（9:00〜18:00）
N_BOOT = 2000            # ブートストラップの繰り返し回数
rng = np.random.default_rng(42)     # 乱数の種を固定（何回実行しても同じ結果になる）

summary = []             # 結果のまとめ表（最後にCSVにする）。1行＝[仮説, 指標, 使いすぎ, 通常, 差, 下限, 上限]


# ---------------------------------------------------------------
# 準備：データの読み込みと、日ごとの合計
# ---------------------------------------------------------------
rows = []                                           # 娯楽アプリの行を入れるリスト
with open(str(OUT_DIR / 'events_classified.csv')) as f:
    for r in csv.DictReader(f):                     # CSVを1行ずつ、辞書にして取り出す
        if r['entertainment'] != 'yes':             # 娯楽でない行は使わない
            continue
        r['sec'] = float(r['sec'])                              # 文字 → 数字
        r['t'] = datetime.fromisoformat(r['start_jst'])         # 文字 → 時刻
        rows.append(r)

all_days = set()                                    # データにある日付
with open(str(OUT_DIR / 'events_clean.csv')) as f:
    for r in csv.DictReader(f):
        all_days.add(r['day4'])
all_days = sorted(all_days)                         # 日付順に並べる
full_days = all_days[1:-1]                          # 初日・最終日は1日分そろっていないので外す（54日）

# 日ごとの娯楽合計（分）。使わなかった日も0分で用意しておく
day_min = {}
for d in full_days:
    day_min[d] = 0.0
for r in rows:
    if r['day4'] in day_min:                        # 対象の日だけ
        day_min[r['day4']] += r['sec'] / 60         # その日の合計に、この行の分数を足す

# 日ごとの「アプリ別の分」と「時間帯別の分」を作る（H1・H2・H3で使う）
app_min = defaultdict(lambda: defaultdict(float))   # app_min[日][アプリ名] = 分
hour_min = defaultdict(lambda: defaultdict(float))  # hour_min[日][時] = 分（時は4〜27、24〜27は深夜0〜3時）
for r in rows:
    day = r['day4']
    if day not in day_min:
        continue
    app_min[day][r['app']] += r['sec'] / 60         # アプリごとの合計に足す

    # 利用が1時間の枠をまたぐときは、枠ごとに切って振り分ける（例：19:50〜20:20 → 19時台10分・20時台20分）
    start = r['t']
    end = start + timedelta(seconds=r['sec'])
    while start < end:
        next_hour = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        piece_end = min(end, next_hour)             # 枠の終わりか、利用の終わりの早いほう
        hour = start.hour if start.hour >= 4 else start.hour + 24     # 深夜0〜3時は24〜27時にする
        hour_min[day][hour] += (piece_end - start).total_seconds() / 60
        start = piece_end

# 日中（9〜18時）のロック解除回数（忙しさの目安）
unlock_day = defaultdict(int)                       # unlock_day[日] = 日中のロック解除の回数
with open(str(OUT_DIR / 'unlock_clean.csv')) as f:
    for r in csv.DictReader(f):
        t = datetime.fromisoformat(r['time_jst'])
        if DAYTIME[0] <= t.hour < DAYTIME[1]:       # 日中の時間帯だけ数える
            unlock_day[r['day4']] += 1

# 使いすぎの日／通常の日
over_days = []
normal_days = []
for d in full_days:
    if day_min[d] > THRESHOLD:
        over_days.append(d)
    else:
        normal_days.append(d)

# 連続利用（同じアプリで60秒以内の再開は1回）を、1回ごとの [日, アプリ, 長さ(分)] にする
grouped = defaultdict(list)                         # (日, アプリ) → [(開始, 秒), ...]
for r in rows:
    if r['day4'] in day_min:
        grouped[(r['day4'], r['app'])].append((r['t'], r['sec']))
sessions = []                                       # 1回ごとの [日, アプリ, 分]
for (day, app), events in grouped.items():
    events.sort()                                   # 開始時刻の早い順
    current = None                                  # 今つないでいる利用 [開始, 終了, 秒]
    for start, sec in events:
        end = start + timedelta(seconds=sec)
        if current and (start - current[1]).total_seconds() <= MERGE_GAP:
            current[1] = max(current[1], end)       # すき間が短い → 同じ1回の続き
            current[2] += sec
        else:
            if current:
                sessions.append([day, app, current[2] / 60])    # 前の利用を確定
            current = [start, end, sec]
    sessions.append([day, app, current[2] / 60])    # 最後の1回

print(f'使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日\n')


# ---------------------------------------------------------------
# 共通の道具：2グループの平均の差と、その信頼区間
# ---------------------------------------------------------------
def boot_diff(a, b):
    """a の平均 − b の平均 と、95%信頼区間を返す。
    やり方：a と b それぞれから「日を重複ありで引き直す」ことを N_BOOT 回くり返し、
    そのたびに差を出す。差のばらつきから、95%の範囲（下限・上限）を決める"""
    a = np.array(a, dtype=float)
    b = np.array(b, dtype=float)
    diffs = []
    for i in range(N_BOOT):
        sample_a = rng.choice(a, size=len(a), replace=True)     # a から、日数ぶん引き直す
        sample_b = rng.choice(b, size=len(b), replace=True)
        diffs.append(sample_a.mean() - sample_b.mean())
    low, high = np.percentile(diffs, [2.5, 97.5])
    return a.mean() - b.mean(), low, high


def compare(label, hypothesis, values):
    """values[日] = その日の値。使いすぎの日と通常の日を比べて表示し、summary に記録する"""
    a = []
    for d in over_days:
        a.append(values[d])
    b = []
    for d in normal_days:
        b.append(values[d])
    diff, low, high = boot_diff(a, b)
    # 95%区間が0をまたがなければ「差がある」。またぐなら「差があるとは言えない」
    verdict = '差あり' if (low > 0 or high < 0) else '差があるとは言えない'
    print(f'  {label}: 使いすぎ{np.mean(a):6.1f} / 通常{np.mean(b):6.1f} / 差{diff:+6.1f} '
          f'（95%区間 {low:+.1f}〜{high:+.1f}）→ {verdict}')
    summary.append([hypothesis, label, round(np.mean(a), 1), round(np.mean(b), 1),
                    round(diff, 1), round(low, 1), round(high, 1), verdict])


def compare_halves(label, values):
    """前半27日と後半27日で、別々に差を出す（同じ向きなら、たまたまではない手がかり）"""
    half = len(full_days) // 2
    for name, days in (('前半', full_days[:half]), ('後半', full_days[half:])):
        a = []
        b = []
        for d in days:
            if day_min[d] > THRESHOLD:
                a.append(values[d])
            else:
                b.append(values[d])
        print(f'    {name}（使いすぎ{len(a)}日/通常{len(b)}日）: 差 {np.mean(a) - np.mean(b):+.1f}')


# ---------------------------------------------------------------
# H1：同じアプリでの連続利用が、使いすぎの日は大きいか
# ---------------------------------------------------------------
print('[H1] 同じアプリでの連続利用')

def long_share_by_day(long_min):
    """日ごと：long_min 分以上の連続利用が、その日の娯楽時間に占める割合(%)"""
    long_total = defaultdict(float)                 # その日の「長い連続利用」の合計分
    for day, app, minutes in sessions:
        if minutes >= long_min:
            long_total[day] += minutes
    result = {}
    for d in full_days:
        result[d] = long_total[d] / day_min[d] * 100
    return result

# (a) 長い連続利用が、娯楽時間に占める割合(%)
share_a = long_share_by_day(LONG)
compare(f'(a) {LONG}分以上の連続利用の割合(%)', 'H1', share_a)
compare_halves('(a)', share_a)

# (b) 最も使った1アプリが、娯楽時間に占める割合(%)
share_b = {}
for d in full_days:
    top = max(app_min[d].values())                  # その日いちばん使ったアプリの分
    share_b[d] = top / day_min[d] * 100
compare('(b) 最多1アプリの割合(%)', 'H1', share_b)
compare_halves('(b)', share_b)

# 「7割を超える」という見立てが当たる日数
for name, values in (('(a)', share_a), ('(b)', share_b)):
    n_over = 0
    for d in over_days:
        if values[d] > 70:
            n_over += 1
    n_norm = 0
    for d in normal_days:
        if values[d] > 70:
            n_norm += 1
    print(f'  {name} が70%超の日：使いすぎ{n_over}/{len(over_days)}日、通常{n_norm}/{len(normal_days)}日')

# 感度分析：「長い」の基準を変えても同じか
print('  感度（(a)の「長い」の基準を変える）')
for long_min in (15, 30):
    alt = long_share_by_day(long_min)
    a = []
    for d in over_days:
        a.append(alt[d])
    b = []
    for d in normal_days:
        b.append(alt[d])
    diff, low, high = boot_diff(a, b)
    print(f'    {long_min}分以上: 差{diff:+.1f}（95%区間 {low:+.1f}〜{high:+.1f}）')


# ---------------------------------------------------------------
# H2：夜の19〜21時に集中しているか
# ---------------------------------------------------------------
print('\n[H2] 夜の19〜21時')
evening_min = {}                                    # 19〜21時の娯楽の分
evening_share = {}                                  # 1日の娯楽に占める割合(%)
for d in full_days:
    total = 0.0
    for h in range(EVENING[0], EVENING[1]):         # 19時台、20時台
        total += hour_min[d][h]
    evening_min[d] = total
    evening_share[d] = total / day_min[d] * 100

compare('19〜21時の分', 'H2', evening_min)
compare_halves('19〜21時の分', evening_min)
compare('19〜21時の割合(%)', 'H2', evening_share)
compare_halves('19〜21時の割合(%)', evening_share)

# 他の時間帯と比べて、19〜21時は本当に多いか：2時間ごとの枠で、1日の娯楽に占める割合の平均
print('  2時間ごとの枠の平均割合（均等なら約8.3%）')
block_rows = []
for start in range(4, 28, 2):                       # 4〜6時, 6〜8時, ... 26〜28時
    shares = []
    for d in full_days:
        total = hour_min[d][start] + hour_min[d][start + 1]
        shares.append(total / day_min[d] * 100)
    label = f'{start % 24:2d}〜{(start + 2) % 24:2d}時'
    block_rows.append((label, np.mean(shares)))
for label, value in sorted(block_rows, key=lambda x: -x[1])[:4]:    # 割合の大きい順に上位4つ
    print(f'    {label} {value:5.1f}%')


# ---------------------------------------------------------------
# H3：日中にほとんど使えなかった日に、使いすぎるか
# ---------------------------------------------------------------
print('\n[H3] 日中（9〜18時）が少ない日')
day_use = {}                                        # 日中の娯楽の分
for d in full_days:
    total = 0.0
    for h in range(DAYTIME[0], DAYTIME[1]):         # 9時台〜17時台
        total += hour_min[d][h]
    day_use[d] = total

def tertile_report(title, values, name):
    """values[日] の少ない順に3群（少ない・中くらい・多い）に分けて、使いすぎた日の割合を比べる"""
    ordered = sorted(full_days, key=lambda d: values[d])        # 少ない順に並べる
    size = len(ordered) // 3                                    # 1群の日数（54日 → 18日）
    groups = {'少ない群': ordered[:size], '中くらい群': ordered[size:size * 2], '多い群': ordered[size * 2:]}
    flags = {}                                                  # 群ごとの 超えた(1)/超えない(0) のリスト
    print(f'  {title}（群ごとの 平均値 / 使いすぎた日の割合）')
    for gname, days in groups.items():
        flag_list = []
        for d in days:
            flag_list.append(1 if day_min[d] > THRESHOLD else 0)
        flags[gname] = flag_list
        mean_value = np.mean([values[d] for d in days])
        print(f'    {gname}（{len(days)}日）{name}の平均{mean_value:6.1f} / 使いすぎ {sum(flag_list)}日 = {np.mean(flag_list) * 100:.0f}%')
    diff, low, high = boot_diff(flags['少ない群'], flags['多い群'])
    verdict = '差あり' if (low > 0 or high < 0) else '差があるとは言えない'
    print(f'    少ない群 − 多い群 の使いすぎ割合の差 {diff * 100:+.0f}pt（95%区間 {low * 100:+.0f}〜{high * 100:+.0f}pt）→ {verdict}')
    summary.append(['H3', f'{title}：少ない群−多い群の使いすぎ割合(pt)', round(np.mean(flags['少ない群']) * 100, 1),
                    round(np.mean(flags['多い群']) * 100, 1), round(diff * 100, 1),
                    round(low * 100, 1), round(high * 100, 1), verdict])
    return groups

groups_use = tertile_report('日中の娯楽の分', day_use, '日中の娯楽分')

# 日中のロック解除回数（忙しさの目安）でも同じことをする
day_unlock = {}
for d in full_days:
    day_unlock[d] = unlock_day[d]
groups_unlock = tertile_report('日中のロック解除回数', day_unlock, '解除回数')

# 日中の娯楽が少ない日ほど、夜に増えるか（相関：順位の関連の強さ。-1〜+1）
x = []
y = []
for d in full_days:
    x.append(day_use[d])
    y.append(day_min[d] - day_use[d])               # 日中以外の娯楽の分
rho, p = spearmanr(x, y)
print(f'  日中の娯楽分 と 日中以外の娯楽分 の順位相関 {rho:+.2f}（p={p:.2f}）')


# ---------------------------------------------------------------
# 感度分析：使いすぎの基準を変えても結論が同じか
# ---------------------------------------------------------------
print('\n[感度] 使いすぎの基準を変える（差は 使いすぎ−通常。H1(a)・H2(割合)・H3(日中分の少ない群−多い群)）')
for th in (210, 240, 270):
    over = []
    normal = []
    for d in full_days:
        if day_min[d] > th:
            over.append(d)
        else:
            normal.append(d)
    line = f'  {th}分（使いすぎ{len(over)}日）:'
    for name, values in (('H1(a)', share_a), ('H2割合', evening_share)):
        a = []
        for d in over:
            a.append(values[d])
        b = []
        for d in normal:
            b.append(values[d])
        diff, low, high = boot_diff(a, b)
        line += f' {name} {diff:+.1f}（{low:+.1f}〜{high:+.1f}）'
    # H3：日中の娯楽が少ない群と多い群の、使いすぎた日の割合の差
    ordered = sorted(full_days, key=lambda d: day_use[d])
    low_g, high_g = ordered[:18], ordered[36:]
    low_rate = np.mean([1 if day_min[d] > th else 0 for d in low_g])
    high_rate = np.mean([1 if day_min[d] > th else 0 for d in high_g])
    line += f' H3 {(low_rate - high_rate) * 100:+.0f}pt'
    print(line)


# ---------------------------------------------------------------
# 保存：日ごとの値と、結果のまとめ
# ---------------------------------------------------------------
with open(str(OUT_DIR / 'result_step4_daily.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['日', '娯楽合計(分)', '判定', 'H1a:長い連続の割合(%)', 'H1b:最多アプリの割合(%)',
                'H2:19〜21時(分)', 'H2:19〜21時の割合(%)', 'H3:日中の娯楽(分)', 'H3:日中のロック解除回数'])
    for d in full_days:
        flag = '使いすぎ' if day_min[d] > THRESHOLD else '通常'
        w.writerow([d, round(day_min[d], 1), flag, round(share_a[d], 1), round(share_b[d], 1),
                    round(evening_min[d], 1), round(evening_share[d], 1), round(day_use[d], 1), day_unlock[d]])

with open(str(OUT_DIR / 'result_step4_summary.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['仮説', '指標', '使いすぎの日(または少ない群)', '通常の日(または多い群)', '差', '95%区間の下限', '95%区間の上限', '判定'])
    w.writerows(summary)
