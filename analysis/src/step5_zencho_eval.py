# ==============================================================================
# 前兆評価：候補1（時刻ごとの累積）と 候補4（連続利用の長さ）
# ==============================================================================
#   候補1：12・15・18・21時の時点で、娯楽の累積が○分以上なら「今日は使いすぎそう」と警報を出す
#          → 当てた率・誤警報率・猶予（240分到達までの残り時間）を見る
#   候補2：候補1と同じ見方で、判定に「zetaだけの累積」を使う（zeta限定）
#   候補4：同じアプリの連続利用が○分に達した時点で警報を出す
#          → 達した後さらに続く確率、警報の回数、止められた分を見る
#
# 共通のルール
#   ・「その時点までに分かる情報だけ」で判定する（あとの時間の情報は使わない）
#   ・使いすぎ＝1日の娯楽合計が240分超（使いすぎ22日 / 通常32日、54日）
#   ・機械学習は使わず、基準値（閾値）を動かして成績を見る
# ==============================================================================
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
from scipy.stats import spearmanr

THRESHOLD = 240          # 使いすぎの基準（分）。240分を超えた日＝使いすぎの日
MERGE_GAP = 60           # 同じアプリでこの秒数以内の再開は「1回の連続利用」にまとめる
LONG = 16                # 「長い連続利用」の基準（分）。上位10%＝16分
EVENING = (19, 21)       # H2：夜の時間帯（19時台と20時台）
DAYTIME = (9, 18)        # H3・H4：日中（9時台〜17時台）
N_BOOT = 2000            # ブートストラップの繰り返し回数
rng = np.random.default_rng(42)     # 乱数の種を固定（何回実行しても同じ結果になる）


# ==============================================================================
# 0. 準備：データを読み込み、日ごとの値を作る
# ==============================================================================
rows = []                                           # 娯楽アプリの行を入れるリスト
with open(str(OUT_DIR / 'events_classified.csv')) as f:
    for r in csv.DictReader(f):                     # CSVを1行ずつ、辞書にして取り出す
        if r['entertainment'] != 'yes':             # 娯楽でない行は使わない
            continue
        r['sec'] = float(r['sec'])                              # 文字 → 数字
        r['t'] = datetime.fromisoformat(r['start_jst'])         # 文字 → 時刻
        rows.append(r)

all_days = set()                                    # データにある日付（4時区切り）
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

# 日ごとの「アプリ別の分」と「時間帯別の分」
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


# ------------------------------------------------------------------------------
# 共通の道具
# ------------------------------------------------------------------------------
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


def values_of(table, days):
    """table[日] から、指定した日の値だけを取り出したリストを返す"""
    result = []
    for d in days:
        result.append(table[d])
    return result


def count_at_least(values, limit):
    """values のうち、limit 以上の数を数える"""
    n = 0
    for v in values:
        if v >= limit:
            n += 1
    return n


def over_rate(days, threshold):
    """days のうち、使いすぎの日（基準超え）の割合。0〜1"""
    n = 0
    for d in days:
        if day_min[d] > threshold:
            n += 1
    return n / len(days)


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


def judge(low, high):
    """95%区間が0をまたがなければ「差あり」。またぐなら「差があるとは言えない」"""
    if low > 0 or high < 0:
        return '差あり'
    return '差があるとは言えない'


over_days, normal_days = split_days(THRESHOLD)



# ==============================================================================
# 1. 候補1：時刻ごとの累積合計
# ==============================================================================
print('===== 候補1：時刻ごとの累積合計 =====')
print(f'使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日\n')

CHECK_HOURS = (12, 15, 18, 21)       # 警報を判定する時刻（時）
X_LIST = list(range(30, 240, 10))    # 試す基準（累積が何分以上なら警報）


# zetaだけの時間別の分（hour_min と同じ作り方。利用が1時間の枠をまたぐときは切って振り分ける）
zeta_hour_min = defaultdict(lambda: defaultdict(float))     # zeta_hour_min[日][時] = zetaの分
for r in rows:
    if r['app'] != 'zeta' or r['day4'] not in day_min:
        continue
    start = r['t']
    end = start + timedelta(seconds=r['sec'])
    while start < end:
        next_hour = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        piece_end = min(end, next_hour)
        hour = start.hour if start.hour >= 4 else start.hour + 24
        zeta_hour_min[r['day4']][hour] += (piece_end - start).total_seconds() / 60
        start = piece_end


def cumulative_at(day, hour, table=None):
    """その日の朝4時から hour 時までの累積分（hour時になった瞬間までに分かっている分）。
    table を省略すると娯楽の合計、zeta_hour_min を渡すとzetaだけの累積になる"""
    if table is None:
        table = hour_min
    total = 0.0
    for h in range(4, hour):         # 4時台〜(hour-1)時台を足す
        total += table[day][h]
    return total


def cross_time(day, minutes):
    """その日の娯楽の累積が minutes 分に達した時刻を返す（達しなければ None）"""
    events = []
    for r in rows:
        if r['day4'] == day:
            events.append((r['t'], r['sec']))
    events.sort()                                   # 開始時刻の早い順
    total = 0.0
    for t, sec in events:
        if total + sec / 60 >= minutes:
            remain = (minutes - total) * 60         # 達するまでに必要な残りの秒数
            return t + timedelta(seconds=remain)
        total += sec / 60
    return None


# 使いすぎの日が240分に達した時刻（猶予の計算に使う）
cross240 = {}
for d in over_days:
    cross240[d] = cross_time(d, THRESHOLD)


def evaluate(days, hour, x, table=None):
    """days の中で「hour時の累積が x 分以上なら警報」としたときの成績を返す。
    すでに hour 時までに（娯楽の合計で）240分を超えた日は、予測にならないので対象から外す。
    table を渡すと、警報の判定にはその表（例：zetaだけ）の累積を使う"""
    hit = 0              # 警報が出た使いすぎの日
    n_target = 0         # 警報の対象になる使いすぎの日（まだ240分に達していない日）
    false_alarm = 0      # 警報が出た通常の日
    n_normal = 0
    for d in days:
        total_c = cumulative_at(d, hour)             # 娯楽の合計の累積（もう超えているかの判定用）
        c = cumulative_at(d, hour, table)            # 警報の判定に使う累積
        if day_min[d] > THRESHOLD:
            if total_c > THRESHOLD:
                continue                 # もう超えている日は外す
            n_target += 1
            if c >= x:
                hit += 1
        else:
            n_normal += 1
            if c >= x:
                false_alarm += 1
    return hit, n_target, false_alarm, n_normal


def best_x(days, hour, table=None, x_list=None):
    """当てた率 − 誤警報率（Youden の J）が最大になる基準 x を返す。同点なら大きい x（誤警報が少ない側）"""
    best = None
    for x in (x_list or X_LIST):
        hit, n_t, fa, n_n = evaluate(days, hour, x, table)
        if n_t == 0 or n_n == 0:
            continue
        j = hit / n_t - fa / n_n
        if best is None or j >= best[0]:
            best = (j, x)
    return best[1] if best else None


# ------------------------------------------------------------------------------
# 1-1) 時刻ごとに、いちばん良い基準と成績（全54日）
# ------------------------------------------------------------------------------
print('[1] 時刻ごとの最良の基準（当てた率 − 誤警報率 が最大）')
print('    時刻  基準   当てた率        誤警報率        猶予（警報→240分到達までの分の中央値）')
rows1 = []
for hour in CHECK_HOURS:
    x = best_x(full_days, hour)
    hit, n_t, fa, n_n = evaluate(full_days, hour, x)
    # 猶予：警報が出た使いすぎの日について、判定時刻から240分到達までの分
    margins = []
    for d in over_days:
        if cumulative_at(d, hour) > THRESHOLD or cumulative_at(d, hour) < x:
            continue
        base = datetime.fromisoformat(d).replace(tzinfo=cross240[d].tzinfo) + timedelta(hours=hour)   # 判定時刻（例：18時）。cross240と同じタイムゾーンにそろえる
        margins.append((cross240[d] - base).total_seconds() / 60)
    median_margin = float(np.median(margins)) if margins else float('nan')
    print(f'    {hour:2d}時  {x:3d}分  {hit:2d}/{n_t:2d}日={hit / n_t * 100:3.0f}%   {fa:2d}/{n_n:2d}日={fa / n_n * 100:3.0f}%   {median_margin:6.0f}分')
    rows1.append([hour, x, hit, n_t, round(hit / n_t * 100), fa, n_n, round(fa / n_n * 100), round(median_margin)])

# ------------------------------------------------------------------------------
# 1-2) 基準を動かしたときの成績（取りこぼしと誤警報のトレードオフ）
# ------------------------------------------------------------------------------
print('\n[2] 基準を動かしたとき（当てた率% / 誤警報率%）')
scan_rows = []
header_line = '    基準 ' + ' '.join(f'{h:2d}時      ' for h in CHECK_HOURS)
print(header_line)
for x in range(40, 200, 20):
    line = f'    {x:3d}分'
    for hour in CHECK_HOURS:
        hit, n_t, fa, n_n = evaluate(full_days, hour, x)
        line += f'  {hit / n_t * 100:3.0f}/{fa / n_n * 100:3.0f}  '
        scan_rows.append([hour, x, round(hit / n_t * 100), round(fa / n_n * 100)])
    print(line)

# ------------------------------------------------------------------------------
# 1-3) 前半で基準を決めて後半で確かめる（逆向きもやる）
# ------------------------------------------------------------------------------
print('\n[3] 前半で基準を決める → 後半で確かめる（逆向きも）')
half = len(full_days) // 2
first_half = full_days[:half]
second_half = full_days[half:]
check_rows = []
for hour in CHECK_HOURS:
    for name_a, days_a, name_b, days_b in (('前半', first_half, '後半', second_half),
                                           ('後半', second_half, '前半', first_half)):
        x = best_x(days_a, hour)
        hit, n_t, fa, n_n = evaluate(days_b, hour, x)
        print(f'    {hour:2d}時  {name_a}で決めた基準{x:3d}分 → {name_b}で 当てた率 {hit}/{n_t}日  誤警報 {fa}/{n_n}日')
        check_rows.append([hour, name_a + '→' + name_b, x, hit, n_t, fa, n_n])

# ------------------------------------------------------------------------------
# 1-4) 候補2：zetaだけの累積（警報の判定を「zetaの累積が○分以上」にする）
# ------------------------------------------------------------------------------
print('\n[4] 候補2：zetaだけの累積（基準は10分刻み。使いすぎの日の対象は[1]と同じ）')
X_ZETA = list(range(10, 200, 10))
print('    時刻  基準   当てた率        誤警報率        猶予（中央値）  ※[1]の合計の累積との比較用に、同じ時刻の合計の成績を右に再掲')
rows_zeta = []
for hour in CHECK_HOURS:
    x = best_x(full_days, hour, zeta_hour_min, X_ZETA)
    hit, n_t, fa, n_n = evaluate(full_days, hour, x, zeta_hour_min)
    margins = []
    for d in over_days:
        c_total = cumulative_at(d, hour)
        c_zeta = cumulative_at(d, hour, zeta_hour_min)
        if c_total > THRESHOLD or c_zeta < x:
            continue
        base = datetime.fromisoformat(d).replace(tzinfo=cross240[d].tzinfo) + timedelta(hours=hour)
        margins.append((cross240[d] - base).total_seconds() / 60)
    median_margin = float(np.median(margins)) if margins else float('nan')
    # 比較用：同じ時刻の「合計の累積」での最良成績
    x_all = best_x(full_days, hour)
    h2, nt2, f2, nn2 = evaluate(full_days, hour, x_all)
    print(f'    {hour:2d}時  {x:3d}分  {hit:2d}/{n_t:2d}日={hit / n_t * 100:3.0f}%   {fa:2d}/{n_n:2d}日={fa / n_n * 100:3.0f}%   {median_margin:6.0f}分     '
          f'| 合計{x_all}分: {h2 / nt2 * 100:3.0f}% / {f2 / nn2 * 100:3.0f}%')
    rows_zeta.append([hour, x, hit, n_t, round(hit / n_t * 100), fa, n_n, round(fa / n_n * 100), round(median_margin)])

print('\n[5] zetaの基準を動かしたとき（当てた率% / 誤警報率%）')
zeta_scan = []
print('    基準 ' + ' '.join(f'{h:2d}時      ' for h in CHECK_HOURS))
for x in range(20, 160, 20):
    line = f'    {x:3d}分'
    for hour in CHECK_HOURS:
        hit, n_t, fa, n_n = evaluate(full_days, hour, x, zeta_hour_min)
        line += f'  {hit / n_t * 100:3.0f}/{fa / n_n * 100:3.0f}  '
        zeta_scan.append([hour, x, round(hit / n_t * 100), round(fa / n_n * 100)])
    print(line)

print('\n[6] zetaでも「前半で決めて後半で確かめる」（逆向きも）')
for hour in CHECK_HOURS:
    for name_a, days_a, name_b, days_b in (('前半', first_half, '後半', second_half),
                                           ('後半', second_half, '前半', first_half)):
        x = best_x(days_a, hour, zeta_hour_min, X_ZETA)
        hit, n_t, fa, n_n = evaluate(days_b, hour, x, zeta_hour_min)
        print(f'    {hour:2d}時  {name_a}で決めた基準{x:3d}分 → {name_b}で 当てた率 {hit}/{n_t}日  誤警報 {fa}/{n_n}日')



# ==============================================================================
# 2. 候補4：連続利用の長さ
# ==============================================================================
print('\n===== 候補4：連続利用の長さ =====')

# 連続利用を「開始・終了・分」つきで作り直す（同じ日・同じアプリで60秒以内の再開は1回）
sessions_t = []
for (day, app), events in grouped.items():
    events.sort()
    current = None                                   # [開始, 終了, 秒]
    for start, sec in events:
        end = start + timedelta(seconds=sec)
        if current and (start - current[1]).total_seconds() <= MERGE_GAP:
            current[1] = max(current[1], end)
            current[2] += sec
        else:
            if current:
                sessions_t.append({'day': day, 'app': app, 'start': current[0], 'minutes': current[2] / 60})
            current = [start, end, sec]
    sessions_t.append({'day': day, 'app': app, 'start': current[0], 'minutes': current[2] / 60})

MILESTONES = (10, 15, 20, 30)     # 警報を出す連続利用の長さの候補（分）
EXTRA = 10                        # 「さらに続く」の目安：警報の後、あと10分以上続くか
over_set = set(over_days)
base_rate = len(over_days) / len(full_days)
print(f'連続利用の数：{len(sessions_t)}回  （基準：使いすぎの日の割合 {base_rate * 100:.0f}%）\n')

print('[7] 連続利用が M 分に達した時点で警報を出すとしたら')
print('    M   1日の警報回数(使いすぎ/通常)  さらに+10分続く率  その日が使いすぎの率  止められた分/日(使いすぎ/通常)')
rows4 = []
for m in MILESTONES:
    count_over = 0               # 使いすぎの日に出る警報の回数（延べ）
    count_normal = 0
    saved_over = 0.0             # 止められた分（警報後に続いた分の合計）
    saved_normal = 0.0
    continue_n = 0               # 警報の後、さらに EXTRA 分以上続いた数
    over_day_n = 0               # 警報が出た連続利用のうち、その日が使いすぎの日だった数
    reached_n = 0
    for s in sessions_t:
        if s['minutes'] < m:
            continue
        reached_n += 1
        remain = s['minutes'] - m                    # 警報のあとに続いた分
        if s['minutes'] >= m + EXTRA:
            continue_n += 1
        if s['day'] in over_set:
            over_day_n += 1
            count_over += 1
            saved_over += remain
        else:
            count_normal += 1
            saved_normal += remain
    per_over = count_over / len(over_days)           # 1日あたりの警報回数
    per_normal = count_normal / len(normal_days)
    print(f'    {m:2d}分   {per_over:4.1f}回 / {per_normal:4.1f}回          {continue_n / reached_n * 100:4.0f}%            '
          f'{over_day_n / reached_n * 100:4.0f}%              {saved_over / len(over_days):5.1f}分 / {saved_normal / len(normal_days):5.1f}分')
    rows4.append([m, round(per_over, 2), round(per_normal, 2), round(continue_n / reached_n * 100),
                  round(over_day_n / reached_n * 100), round(saved_over / len(over_days), 1),
                  round(saved_normal / len(normal_days), 1), reached_n])

# アプリ別：どのアプリの連続利用が、15分に達しやすいか
print('\n[8] 15分以上の連続利用を、アプリ別に（回数と、さらに+10分続く率）')
app_stat = defaultdict(lambda: [0, 0])               # [15分以上の回数, 25分以上の回数]
for s in sessions_t:
    if s['minutes'] >= 15:
        app_stat[s['app']][0] += 1
        if s['minutes'] >= 25:
            app_stat[s['app']][1] += 1
rows5 = []
for app, (n15, n25) in sorted(app_stat.items(), key=lambda x: -x[1][0])[:6]:
    print(f'    {app:12s} {n15:3d}回  続く率 {n25 / n15 * 100:3.0f}%')
    rows5.append([app, n15, round(n25 / n15 * 100)])

# ==============================================================================
# 3. 保存
# ==============================================================================
with open(str(OUT_DIR / 'result_zencho1_best.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['判定時刻(時)', '最良の基準(分)', '当てた日', '対象の使いすぎ日', '当てた率(%)', '誤警報の日', '通常の日', '誤警報率(%)', '猶予の中央値(分)'])
    w.writerows(rows1)
with open(str(OUT_DIR / 'result_zencho1_scan.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['判定時刻(時)', '基準(分)', '当てた率(%)', '誤警報率(%)'])
    w.writerows(scan_rows)
with open(str(OUT_DIR / 'result_zencho1_halves.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['判定時刻(時)', '決める側→確かめる側', '基準(分)', '当てた日', '対象の使いすぎ日', '誤警報の日', '通常の日'])
    w.writerows(check_rows)
with open(str(OUT_DIR / 'result_zencho4_milestone.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['警報の長さ(分)', '1日の警報回数(使いすぎ)', '1日の警報回数(通常)', 'さらに+10分続く率(%)',
                'その日が使いすぎの率(%)', '止められた分/日(使いすぎ)', '止められた分/日(通常)', '警報の延べ数'])
    w.writerows(rows4)
with open(str(OUT_DIR / 'result_zencho2_zeta_best.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['判定時刻(時)', '最良の基準(zeta分)', '当てた日', '対象の使いすぎ日', '当てた率(%)', '誤警報の日', '通常の日', '誤警報率(%)', '猶予の中央値(分)'])
    w.writerows(rows_zeta)
with open(str(OUT_DIR / 'result_zencho2_zeta_scan.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['判定時刻(時)', 'zeta基準(分)', '当てた率(%)', '誤警報率(%)'])
    w.writerows(zeta_scan)
