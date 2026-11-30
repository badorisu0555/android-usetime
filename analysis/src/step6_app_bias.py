# ==== アプリごとの偏り：使いすぎの日に、占める割合が大きくなるアプリはあるか ====
# 見るもの（アプリごと）
#   割合：その日の娯楽時間のうち、そのアプリが占める割合(%)。日ごとに出して、日の平均を比べる
#   分数：そのアプリの1日あたりの分数（使わなかった日は0分）
# 割合は全アプリの合計が100%なので、あるアプリが増えれば、ほかのアプリは減る関係にある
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

import numpy as np

THRESHOLD = 240          # 使いすぎの基準（分）
N_BOOT = 2000            # ブートストラップの繰り返し回数
MIN_TOTAL = 100          # 54日の合計がこの分数以上のアプリだけ個別に見る（それ未満は「その他の娯楽」にまとめる）
rng = np.random.default_rng(42)     # 乱数の種を固定（何回実行しても同じ結果）


# ---------------------------------------------------------------
# 準備：日ごと・アプリごとの娯楽の分数
# ---------------------------------------------------------------
rows = []
with open(str(OUT_DIR / 'events_classified.csv')) as f:
    for r in csv.DictReader(f):
        if r['entertainment'] == 'yes':             # 娯楽アプリの行だけ
            r['sec'] = float(r['sec'])
            rows.append(r)

all_days = set()
with open(str(OUT_DIR / 'events_clean.csv')) as f:
    for r in csv.DictReader(f):
        all_days.add(r['day4'])
all_days = sorted(all_days)
full_days = all_days[1:-1]                          # 初日・最終日は外す（54日）

app_min = defaultdict(lambda: defaultdict(float))   # app_min[日][アプリ名] = その日のそのアプリの分
day_min = {}                                        # 日ごとの娯楽合計
for d in full_days:
    day_min[d] = 0.0
for r in rows:
    if r['day4'] in day_min:
        app_min[r['day4']][r['app']] += r['sec'] / 60
        day_min[r['day4']] += r['sec'] / 60

# アプリごとの54日合計 → 合計が小さいアプリは「その他の娯楽」にまとめる
app_total = defaultdict(float)
for d in full_days:
    for app, m in app_min[d].items():
        app_total[app] += m
main_apps = []                                      # 個別に見るアプリ（合計の大きい順）
for app, m in sorted(app_total.items(), key=lambda x: -x[1]):
    if m >= MIN_TOTAL:
        main_apps.append(app)
print(f'個別に見るアプリ：{main_apps}')
print(f'（それ以外の娯楽アプリ{len(app_total) - len(main_apps)}個は「その他の娯楽」にまとめる）')

# 日ごとの、アプリ別の分数と割合を作る。表のキーが「アプリ名」
minutes = {}            # minutes[アプリ][日] = 分
share = {}              # share[アプリ][日] = 割合(%)
for app in main_apps + ['その他の娯楽']:
    minutes[app] = {}
    share[app] = {}
for d in full_days:
    other = day_min[d]                              # 「その他の娯楽」は、合計から個別のアプリを引いた残り
    for app in main_apps:
        m = app_min[d][app]
        minutes[app][d] = m
        share[app][d] = m / day_min[d] * 100
        other -= m
    minutes['その他の娯楽'][d] = other
    share['その他の娯楽'][d] = other / day_min[d] * 100


def split_days(threshold):
    """基準を超えた日（使いすぎ）と、超えなかった日（通常）に分ける"""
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


def values_of(table, days):
    """table[日] から、指定した日の値のリストを作る"""
    result = []
    for d in days:
        result.append(table[d])
    return result


over_days, normal_days = split_days(THRESHOLD)
print(f'\n使いすぎの基準：{THRESHOLD}分超  対象{len(full_days)}日 → 使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日')


# ---------------------------------------------------------------
# 1) アプリごとの割合：使いすぎの日 vs 通常の日
# ---------------------------------------------------------------
print('\n[1] 娯楽時間に占める割合（日ごとに出した割合の平均）')
print('    アプリ          使いすぎ  通常    差(pt)   95%区間          判定')
result_rows = []
for app in main_apps + ['その他の娯楽']:
    a = values_of(share[app], over_days)
    b = values_of(share[app], normal_days)
    diff, low, high = boot_diff(a, b)
    print(f'    {app:12s} {np.mean(a):6.1f}%  {np.mean(b):5.1f}%  {diff:+6.1f}  ({low:+6.1f}〜{high:+6.1f})  {judge(low, high)}')
    result_rows.append([app, round(np.mean(a), 1), round(np.mean(b), 1), round(diff, 1), round(low, 1), round(high, 1), judge(low, high)])


# ---------------------------------------------------------------
# 2) アプリごとの分数：使いすぎの日 vs 通常の日
# ---------------------------------------------------------------
print('\n[2] 1日あたりの分数（使わなかった日は0分）')
print('    アプリ          使いすぎ  通常    差(分)   95%区間          判定   使った日の割合(使いすぎ/通常)')
minute_rows = []
for app in main_apps + ['その他の娯楽']:
    a = values_of(minutes[app], over_days)
    b = values_of(minutes[app], normal_days)
    diff, low, high = boot_diff(a, b)
    # そのアプリを1分以上使った日が、各グループの何%か
    used_a = sum(1 for v in a if v >= 1) / len(a) * 100
    used_b = sum(1 for v in b if v >= 1) / len(b) * 100
    print(f'    {app:12s} {np.mean(a):6.1f}  {np.mean(b):6.1f}  {diff:+6.1f}  ({low:+6.1f}〜{high:+6.1f})  {judge(low, high)}  {used_a:.0f}% / {used_b:.0f}%')
    minute_rows.append([app, round(np.mean(a), 1), round(np.mean(b), 1), round(diff, 1), round(low, 1), round(high, 1),
                        judge(low, high), round(used_a), round(used_b)])


# ---------------------------------------------------------------
# 3) 前半27日・後半27日で、割合の差は同じ向きか
# ---------------------------------------------------------------
print('\n[3] 割合の差（使いすぎ−通常、pt）を前半・後半で別々に')
half = len(full_days) // 2
halves = (('前半', full_days[:half]), ('後半', full_days[half:]))
for part_name, days in halves:
    over_p = []
    normal_p = []
    for d in days:
        if day_min[d] > THRESHOLD:
            over_p.append(d)
        else:
            normal_p.append(d)
    line = f'  {part_name}（使いすぎ{len(over_p)}日/通常{len(normal_p)}日）:'
    for app in main_apps:
        a = values_of(share[app], over_p)
        b = values_of(share[app], normal_p)
        line += f' {app} {np.mean(a) - np.mean(b):+.0f}'
    print(line)


# ---------------------------------------------------------------
# 4) 感度分析：使いすぎの基準を変えても同じか
# ---------------------------------------------------------------
print('\n[4] 割合の差（pt）を、使いすぎの基準を変えて')
for th in (210, 240, 270):
    over_t, normal_t = split_days(th)
    line = f'  {th}分（使いすぎ{len(over_t)}日）:'
    for app in main_apps:
        a = values_of(share[app], over_t)
        b = values_of(share[app], normal_t)
        line += f' {app} {np.mean(a) - np.mean(b):+.0f}'
    print(line)


# ---------------------------------------------------------------
# 保存
# ---------------------------------------------------------------
with open(str(OUT_DIR / 'result_app_bias.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['アプリ', '使いすぎの日の割合(%)', '通常の日の割合(%)', '差(pt)', '95%区間の下限', '95%区間の上限', '判定',
                '使いすぎの日の分数', '通常の日の分数', '差(分)', '分数の下限', '分数の上限', '分数の判定',
                '使った日の割合(使いすぎ)%', '使った日の割合(通常)%'])
    for i in range(len(result_rows)):
        w.writerow(result_rows[i] + minute_rows[i][1:])
