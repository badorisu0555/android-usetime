# ==============================================================================
# 前兆アラートの決め方（会話で一緒に決めた流れを、上から順に再現するコード）
# ==============================================================================
# 警報A（日単位）：「18時の時点で、その日の娯楽の累積が100分以上」→「今日は使いすぎそう」
#   1-1  まず「何時に判定するか」を決める           → 18時
#        （時刻ごとに、最良の基準での当てた率・誤警報率・猶予を比べる）
#   1-2  次に、18時の「基準（閾値）」を決める        → 100分
#        （基準を動かして、当てた率・誤警報率・F1などを比べる）
#   1-3  前半で決めて後半で確かめる
#
# 警報B（使用中）：「同じアプリの連続利用が40分に達した時点」→「この利用は長引きそう」
#   2-1  連続利用の長さ（時間）の候補を動かして、警報の回数・続く率・止められた分・F1を比べる → 40分
#
# 3  決定案（A＋B）の成績
#
# 共通のルール
#   ・「その時点までに分かる情報だけ」で判定する
#   ・使いすぎ＝1日の娯楽合計が240分超（54日のうち、使いすぎ22日 / 通常32日）
#   ・機械学習は使わず、基準値を動かして成績を見る
#   ・誤警報を減らすことを優先する（本人の方針）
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





# ------------------------------------------------------------------------------
# 共通の道具
# ------------------------------------------------------------------------------
def cumulative_at(day, hour):
    """その日の朝4時から hour 時までの、娯楽の累積分（hour時になった瞬間までに分かっている分）"""
    total = 0.0
    for h in range(4, hour):         # 4時台〜(hour-1)時台を足す
        total += hour_min[day][h]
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


# 使いすぎの日が240分に達した時刻（「猶予」＝警報から240分到達までの時間 の計算に使う）
cross240 = {}
for d in over_days:
    cross240[d] = cross_time(d, THRESHOLD)


def evaluate(days, hour, x):
    """days の中で「hour時の累積が x 分以上なら警報」としたときの (当てた日, 対象の使いすぎ日, 誤警報の日, 通常の日) を返す。
    hour 時までにすでに240分を超えた使いすぎの日は、予測にならないので対象から外す"""
    hit = 0
    n_target = 0
    false_alarm = 0
    n_normal = 0
    for d in days:
        c = cumulative_at(d, hour)
        if day_min[d] > THRESHOLD:
            if c > THRESHOLD:
                continue                 # もう超えている日は外す
            n_target += 1
            if c >= x:
                hit += 1
        else:
            n_normal += 1
            if c >= x:
                false_alarm += 1
    return hit, n_target, false_alarm, n_normal


def margin_median(hour, x):
    """警報が出た使いすぎの日について、hour時から240分到達までの分の中央値（猶予）"""
    margins = []
    for d in over_days:
        c = cumulative_at(d, hour)
        if c > THRESHOLD or c < x:
            continue
        base = datetime.fromisoformat(d).replace(tzinfo=cross240[d].tzinfo) + timedelta(hours=hour)   # 判定時刻（例：18時）
        margins.append((cross240[d] - base).total_seconds() / 60)
    return float(np.median(margins))


def f_beta(precision, recall, beta):
    """F値。beta=1 が F1（当てた率と適合率の調和平均）。beta が1より小さいと適合率（誤警報の少なさ）を重視する"""
    if precision + recall == 0:
        return 0.0
    b2 = beta * beta
    return (1 + b2) * precision * recall / (b2 * precision + recall)


def scores(hit, miss, fa, ok):
    """hit=当てた使いすぎの日、miss=取りこぼし、fa=誤警報の通常の日、ok=警報が出なかった通常の日 から指標を返す。
    当てた率(再現率)・誤警報率・適合率（警報が出たとき本当に使いすぎだった割合）・J・F1・F0.5・MCC"""
    recall = hit / (hit + miss)
    fpr = fa / (fa + ok)
    precision = hit / (hit + fa) if hit + fa > 0 else 0.0
    j = recall - fpr                                 # Youden の J：当てた率 − 誤警報率
    f1 = f_beta(precision, recall, 1)
    f05 = f_beta(precision, recall, 0.5)
    denom = np.sqrt((hit + fa) * (hit + miss) * (ok + fa) * (ok + miss))
    mcc = (hit * ok - fa * miss) / denom if denom > 0 else 0.0
    return recall, fpr, precision, j, f1, f05, mcc


half = len(full_days) // 2
first_half = full_days[:half]
second_half = full_days[half:]

print(f'使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日')


# ==============================================================================
# 1. 警報A：18時の累積100分
# ==============================================================================
print('\n==================== 警報A：日単位の警報 ====================')

# ------------------------------------------------------------------------------
# 1-1) 何時に判定するか：時刻ごとに、最良の基準での成績と猶予を比べる
# ------------------------------------------------------------------------------
print('\n[1-1] 判定時刻を決める')
print('      最良の基準＝ 当てた率 − 誤警報率 が最大になる基準。猶予＝警報が出てから240分に達するまでの時間の中央値')
print('      時刻   最良の基準  当てた率         誤警報率         猶予（警報→240分到達）')
X_LIST = list(range(30, 240, 10))        # 試す基準（累積が何分以上なら警報）
rows_time = []
for hour in (9, 12, 15, 18, 21):
    # 最良の基準：J が最大のもの。同点なら大きい基準（誤警報が少ない側）
    best = None
    for x in X_LIST:
        hit, n_t, fa, n_n = evaluate(full_days, hour, x)
        j = hit / n_t - fa / n_n
        if best is None or j >= best[0]:
            best = (j, x)
    x = best[1]
    hit, n_t, fa, n_n = evaluate(full_days, hour, x)
    margin = margin_median(hour, x)
    print(f'      {hour:2d}時   {x:4d}分     {hit:2d}/{n_t:2d}日={hit / n_t * 100:3.0f}%   {fa:2d}/{n_n:2d}日={fa / n_n * 100:3.0f}%   {margin / 60:4.1f}時間')
    rows_time.append([hour, x, hit, n_t, round(hit / n_t * 100), fa, n_n, round(fa / n_n * 100), round(margin)])
print('      【実データでの結論】→ 18時：当てた率86%・誤警報9%と成績が良く、猶予も約4.5時間ある。21時は猶予が約1.7時間と短く、15時以前は当てた率が低いか誤警報が多い。18時に決定')

# ------------------------------------------------------------------------------
# 1-2) 18時の基準（閾値）を決める：基準を動かして、当てた率・誤警報率・F1などを比べる
# ------------------------------------------------------------------------------
HOUR = 18
print('\n[1-2] 18時の基準を決める（累積が x 分以上なら警報）')
print('      基準  当てた率 誤警報率 適合率   J     F1    F0.5  MCC   猶予')
rows_a = []
for x in list(range(60, 130, 10)) + [140, 160]:
    hit, n_t, fa, n_n = evaluate(full_days, HOUR, x)
    recall, fpr, precision, j, f1, f05, mcc = scores(hit, n_t - hit, fa, n_n - fa)
    margin = margin_median(HOUR, x)
    print(f'      {x:3d}分  {recall * 100:4.0f}%   {fpr * 100:4.0f}%   {precision * 100:4.0f}%  {j:.2f}  {f1:.2f}  {f05:.2f}  {mcc:.2f}  {margin / 60:3.1f}時間')
    rows_a.append([x, hit, n_t, fa, n_n, round(recall * 100), round(fpr * 100), round(precision * 100),
                   round(j, 2), round(f1, 2), round(f05, 2), round(mcc, 2), round(margin)])
print('      【実データでの結論】→ J・F1・F0.5・MCC のすべてで100分が最大。誤警報重視のF0.5でも100分が最大。18時の基準は100分に決定')

# 100分の誤警報になった通常の日は、実際には何分使った日か
fa_days = []
for d in normal_days:
    if cumulative_at(d, HOUR) >= 100:
        fa_days.append(round(day_min[d]))
fa_days.sort(reverse=True)
print(f'      （基準100分で誤警報になった通常の日の1日の合計：{fa_days}分 ＝ 使いすぎ寸前の日）')

# ------------------------------------------------------------------------------
# 1-3) 前半で基準を決めて後半で確かめる（逆向きも）
# ------------------------------------------------------------------------------
print('\n[1-3] 18時：前半で基準を決める → 後半で確かめる（逆向きも）')
for name_a, days_a, name_b, days_b in (('前半', first_half, '後半', second_half),
                                       ('後半', second_half, '前半', first_half)):
    best = None
    for x in X_LIST:
        hit, n_t, fa, n_n = evaluate(days_a, HOUR, x)
        j = hit / n_t - fa / n_n
        if best is None or j >= best[0]:
            best = (j, x)
    x = best[1]
    hit, n_t, fa, n_n = evaluate(days_b, HOUR, x)
    print(f'      {name_a}で決めた基準{x:3d}分 → {name_b}で 当てた率 {hit}/{n_t}日  誤警報 {fa}/{n_n}日')
print('      【実データでの結論】※前半は使いすぎの日が5日だけなので参考程度')


# ==============================================================================
# 2. 警報B：連続利用 40分
# ==============================================================================
print('\n==================== 警報B：使用中の警報 ====================')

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


EXTRA = 10                       # 「さらに続く」の目安：警報の後、あと10分以上続くか
over_set = set(over_days)

# ------------------------------------------------------------------------------
# 2-1) 連続利用の長さ（警報を出す時間）を動かして比べる
#   Bが出た日        ＝ その日に、連続利用が M 分に達した回が1回以上あった日
#   Bだけの F1       ＝ 「Bが1回でも出た日 ＝ 使いすぎの日と予測した日」としたときの F1
#   止められた分/日   ＝ 警報のあとに続いた利用の分（警報で止められたとしたら減らせた分）
# ------------------------------------------------------------------------------
print('\n[2-1] 連続利用が M 分に達した時点で警報を出すとしたら')
print('      M     Bが出た日（使いすぎ/通常）   1日の回数(使いすぎ/通常)  +10分続く率  止められた分/日(使いすぎ/通常)  Bだけの F1')
rows_b = []
b_days_by_m = {}                 # M ごとの「Bが出た日」の集合（あとの決定案で使う）
for m in (10, 15, 20, 30, 35, 40, 45, 50, 60):
    count = defaultdict(int)     # 日ごとのBの回数
    saved = defaultdict(float)   # 日ごとの「警報のあとに続いた分」
    reached_n = 0
    continue_n = 0
    for s in sessions_t:
        if s['minutes'] >= m:
            reached_n += 1
            count[s['day']] += 1
            saved[s['day']] += s['minutes'] - m
            if s['minutes'] >= m + EXTRA:
                continue_n += 1
    b_over = 0
    b_normal = 0
    times_over = 0
    times_normal = 0
    saved_over = 0.0
    saved_normal = 0.0
    day_set = set()
    for d in over_days:
        if count[d] >= 1:
            b_over += 1
            day_set.add(d)
        times_over += count[d]
        saved_over += saved[d]
    for d in normal_days:
        if count[d] >= 1:
            b_normal += 1
            day_set.add(d)
        times_normal += count[d]
        saved_normal += saved[d]
    b_days_by_m[m] = (day_set, count)
    n_o = len(over_days)
    n_n = len(normal_days)
    recall, fpr, precision, j, f1, f05, mcc = scores(b_over, n_o - b_over, b_normal, n_n - b_normal)
    print(f'      {m:2d}分   {b_over:2d}日 / {b_normal:2d}日 ({b_over / n_o * 100:3.0f}% / {b_normal / n_n * 100:3.0f}%)   '
          f'{times_over / n_o:4.1f}回 / {times_normal / n_n:4.1f}回       {continue_n / reached_n * 100:3.0f}%        '
          f'{saved_over / n_o:5.1f}分 / {saved_normal / n_n:5.1f}分            {f1:.2f}')
    rows_b.append([m, b_over, b_normal, round(times_over / n_o, 2), round(times_normal / n_n, 2),
                   round(continue_n / reached_n * 100), round(saved_over / n_o, 1), round(saved_normal / n_n, 1), round(f1, 3)])
print('      【実データでの結論】→ 30分は通常の日の半分で警報が出てうるさい。Bだけの F1 は40分が最大（0.78）。45分以上は当てた日が急に減る。40分に決定')


# ==============================================================================
# 3. 決定案（A：18時の累積100分 ＋ B：連続利用40分）の成績
# ==============================================================================
print('\n==================== 決定案：A（18時100分）＋ B（連続40分） ====================')
A_MIN = 100
B_MIN = 40

a_days = set()                   # 警報Aが出た日（18時までにすでに240分を超えた日は予測にならないので入れない）
for d in full_days:
    c = cumulative_at(d, HOUR)
    if A_MIN <= c <= THRESHOLD:
        a_days.add(d)
b_days, b_count = b_days_by_m[B_MIN]

n_o = len(over_days)
n_n = len(normal_days)
print('\n[3-1] 日ごとの警報の出方と、日単位の F1（警報が1回でも出た日 ＝ 使いすぎの日と予測）')
print('      警報の組み合わせ     当てた日(使いすぎ)  誤警報の日(通常)  当てた率  適合率   F1')
rows_c = []
for name, day_set in (('Aだけ', a_days), ('Bだけ', b_days), ('A または B', a_days | b_days)):
    hit = len(day_set & over_set)
    fa = len(day_set) - hit
    recall, fpr, precision, j, f1, f05, mcc = scores(hit, n_o - hit, fa, n_n - fa)
    print(f'      {name:10s}          {hit:2d}/{n_o}日            {fa:2d}/{n_n}日        {recall * 100:4.0f}%    {precision * 100:4.0f}%   {f1:.2f}')
    rows_c.append([name, hit, fa, round(recall * 100), round(precision * 100), round(f1, 3)])

total_alerts_over = 0
total_alerts_normal = 0
for d in over_days:
    total_alerts_over += (1 if d in a_days else 0) + b_count[d]
for d in normal_days:
    total_alerts_normal += (1 if d in a_days else 0) + b_count[d]
print(f'      1日あたりの警報回数（A＋B）  使いすぎの日 {total_alerts_over / n_o:.1f}回 / 通常の日 {total_alerts_normal / n_n:.1f}回')

print('\n[3-2] 通常の日で警報が出た日（1日の合計 / A / Bの回数）')
noisy = []
for d in normal_days:
    if d in a_days or b_count[d] > 0:
        noisy.append((round(day_min[d]), 'A' if d in a_days else '-', b_count[d]))
noisy.sort(reverse=True)
print('      ' + ' / '.join(f'{t}分(A:{a}, B:{b}回)' for t, a, b in noisy))
totals = []
for t, a, b in noisy:
    totals.append(t)
print(f'      → 警報が出た通常の日は、合計が{min(totals)}〜{max(totals)}分と、よく使った日が中心')

# ==============================================================================
# 4. 保存
# ==============================================================================
def save(path, header_row, data):
    """CSVに保存する（Excelで開いても文字化けしないよう utf-8-sig）"""
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(header_row)
        w.writerows(data)


save(str(OUT_DIR / 'result_decision_A_time.csv'),
     ['判定時刻(時)', '最良の基準(分)', '当てた日', '対象の使いすぎ日', '当てた率(%)', '誤警報の日', '通常の日', '誤警報率(%)', '猶予の中央値(分)'], rows_time)
save(str(OUT_DIR / 'result_decision_A_threshold.csv'),
     ['18時の基準(分)', '当てた日', '対象の使いすぎ日', '誤警報の日', '通常の日', '当てた率(%)', '誤警報率(%)', '適合率(%)', 'J', 'F1', 'F0.5', 'MCC', '猶予の中央値(分)'], rows_a)
save(str(OUT_DIR / 'result_decision_B_threshold.csv'),
     ['Bの長さ(分)', 'Bが出た使いすぎの日', 'Bが出た通常の日', '1日の回数(使いすぎ)', '1日の回数(通常)', '+10分続く率(%)',
      '止められた分/日(使いすぎ)', '止められた分/日(通常)', 'Bだけの F1'], rows_b)
save(str(OUT_DIR / 'result_decision_combined.csv'),
     ['警報の組み合わせ', '当てた使いすぎの日', '誤警報の通常の日', '当てた率(%)', '適合率(%)', 'F1'], rows_c)
