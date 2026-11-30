# ==== 手順3：傾向の把握 ====
# A) 日ごとの娯楽合計  B) 時間帯×曜日  C) アプリの寄与  D) 連続利用の長さ
# 各ブロックは「関数を定義 → すぐ実行して結果を表示 → CSV保存」の順で、上から読めば結果まで追える
#
# 【このファイルでよく出てくる形】 for文で「入れ物」に値を足していく集計
#   入れ物 = 辞書 {}。キー（日付やアプリ名）ごとに、合計を足していく
#   例）minutes['2026-09-21'] += 5.0   →  9/21の合計に5.0分を足す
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
import json
import statistics as st
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np

THRESHOLD = 240            # 使いすぎの基準（分）。本人決定 2026-11-27、確定 2026-11-30（150・180・210分は感度分析で比べる）
MERGE_GAP = 60             # 同じアプリでこの秒数以内の再開は「1回の利用」にまとめる
WEEKDAYS = '月火水木金土日'   # 曜日の番号（月=0 … 日=6）から文字を取り出すために使う


def save_csv(path, header, table):
    """結果をCSVに保存する。utf-8-sig は、Excelでも日本語が文字化けしないための指定"""
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(header)      # 1行目：列の名前
        w.writerows(table)      # 2行目以降：データ（リストのリスト）


# ---------------------------------------------------------------
# 準備：データの読み込み
# ---------------------------------------------------------------
def load_entertainment_rows():
    """分類済みデータから、娯楽アプリの行だけを取り出して、リストにして返す
    1行（辞書）の例：
      {'day4': '2026-09-21', 'start_jst': '2026-09-21T05:40:53+09:00', 'sec': 470.0,
       'package': 'com.supercell.clashroyale', 'app': 'クラロワ', ...,
       't': datetime(...)}   ← 't' は計算に使うため、この関数で足す
    """
    rows = []                                   # 娯楽の行を入れていくリスト（最初は空）
    with open(str(OUT_DIR / 'events_classified.csv')) as f:
        for r in csv.DictReader(f):             # CSVを1行ずつ、辞書にして r に取り出す
            if r['entertainment'] != 'yes':     # 娯楽でない行は飛ばす
                continue
            r['sec'] = float(r['sec'])          # CSVの値は文字なので、数字に直す
            r['t'] = datetime.fromisoformat(r['start_jst'])   # 文字の時刻 → 計算できる時刻
            rows.append(r)                      # 娯楽の行だけ、リストの末尾に追加
    return rows


def load_all_days():
    """データにある日付（4時区切り）を、昇順のリストで返す"""
    with open(str(OUT_DIR / 'events_clean.csv')) as f:
        # {...} は集合。同じ日付が何度出ても1つだけ残る。sorted で日付順に並べる
        return sorted({r['day4'] for r in csv.DictReader(f)})


rows = load_entertainment_rows()
all_days = load_all_days()
full_days = all_days[1:-1]      # 初日・最終日は1日分そろっていないので外す（[1:-1]＝先頭と末尾を除く）


# ---------------------------------------------------------------
# A) 日ごとの娯楽合計（分）
# ---------------------------------------------------------------
def daily_minutes(rows, all_days):
    """日付 → 娯楽の合計分 の辞書を作る。使わなかった日も0分として入れる"""
    # まず全部の日を 0.0 で用意する： {'2026-09-20': 0.0, '2026-09-21': 0.0, ...}
    minutes = {d: 0.0 for d in all_days}
    for r in rows:                              # 娯楽の行を1つずつ見る
        # その行の日付(r['day4'])の合計に、使った分（秒÷60）を足す
        # 例）クラロワ 470秒 → minutes['2026-09-21'] に 7.83 を足す
        minutes[r['day4']] += r['sec'] / 60
    return minutes                              # 全部足し終わった辞書


def report_daily(day_min, full_days):
    # full_days の日だけ、合計分を取り出してリストにする（例：[112.2, 124.7, ...]）
    values = [day_min[d] for d in full_days]
    p10, p90 = np.percentile(values, [10, 90])    # 10%点・90%点（小さい順に並べて10%/90%の位置の値）

    print(f'[A] 日ごとの娯楽合計（{len(full_days)}日・初日と最終日を除く）')
    print(f'  平均{st.mean(values):.0f}分 中央値{st.median(values):.0f}分 '
          f'最小{min(values):.0f} 最大{max(values):.0f} / '
          f'10%点{p10:.0f} 90%点{p90:.0f}')

    # 30分刻みのヒストグラム：「何分台の日が何日あるか」を数える
    counts = defaultdict(int)                   # 入れ物。初めてのキーは自動で 0 から始まる
    for v in values:                            # 日ごとの合計分を1つずつ見る
        # v // 30 は30で割った商（切り捨て）。×30 で30分刻みの下限に戻す
        # 例）v=112.2 → 112.2//30=3 → 3*30=90 → '90分台'の箱
        box = int(v // 30) * 30
        counts[box] += 1                        # その箱の日数を1増やす
    for start in sorted(counts):                # 箱を小さい順に並べて表示
        n = counts[start]
        print(f'  {start:3d}〜{start + 29:3d}分 {"■" * n} {n}日')   # ■ を n 個ならべる

    # ○分を超えた日が何日あるか
    for line in (150, 180, 210, 240):
        n = sum(v > line for v in values)       # 「超えた」なら True(=1)。足すと日数になる
        print(f'  {line}分超: {n}日（{n / len(values) * 100:.0f}%）')


day_min = daily_minutes(rows, all_days)
report_daily(day_min, full_days)

# 使いすぎの日／通常の日に分ける（Cで使う）
# [d for d in ... if 条件] は「条件に合う d だけを集めたリスト」を作る書き方
over_days = [d for d in full_days if day_min[d] > THRESHOLD]
normal_days = [d for d in full_days if day_min[d] <= THRESHOLD]

# CSV保存：1日1行。初日と最終日は1日分そろっていないので「対象外」にする
table = []                                      # CSVの行を入れていくリスト（最初は空）
for d in all_days:                              # 全部の日を1日ずつ見る
    if d not in full_days:
        flag = '対象外'
    elif day_min[d] > THRESHOLD:
        flag = '使いすぎ'
    else:
        flag = '通常'
    weekday = WEEKDAYS[datetime.fromisoformat(d).weekday()]   # 日付 → 曜日の文字
    # 1日ぶんの行 [日付, 曜日, 合計分, 判定] を、table の末尾に追加
    table.append([d, weekday, round(day_min[d], 1), flag])
save_csv(str(OUT_DIR / 'result_A_daily.csv'),
         ['日(4時区切り)', '曜日', '娯楽の合計(分)', '判定(240分超=使いすぎ)'], table)


# ---------------------------------------------------------------
# B) 時間帯×曜日
# ---------------------------------------------------------------
def minutes_by_weekday_hour(rows, full_days):
    """(曜日, 時) → 分 の辞書を作る。
    時は4〜27（深夜0〜3時は24〜27時として、夜の続きに並べる）
    長い利用は、1時間の枠をまたぐので、枠ごとに切って振り分ける"""
    # キーが (曜日の番号, 時) の組。例）cell[(0, 19)] ＝ 月曜の19時台の合計分
    cell = defaultdict(float)                   # 初めてのキーは自動で 0.0 から始まる
    full = set(full_days)                       # set にすると「入っているか」の判定が速い

    for r in rows:                              # 娯楽の行を1つずつ見る
        if r['day4'] not in full:               # 初日・最終日は使わない
            continue
        weekday = datetime.fromisoformat(r['day4']).weekday()   # 4時区切りの日の曜日（月=0）

        start = r['t']                                          # この行の開始時刻
        end = start + timedelta(seconds=r['sec'])               # この行の終了時刻
        # 開始〜終了が1時間の枠をまたぐ間、枠ごとに切り出して足していく
        # 例）19:50〜20:20 → 「19時台に10分」と「20時台に20分」に分ける
        while start < end:
            # 今いる時間の枠の終わり（次の正時）。例）19:50 → 20:00
            hour_end = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            piece_end = min(end, hour_end)                      # 枠の終わりか、利用の終わりの早いほう
            hour = start.hour if start.hour >= 4 else start.hour + 24   # 0〜3時は24〜27時にする
            # (曜日, 時) の合計に、切り出した部分の分数を足す
            cell[(weekday, hour)] += (piece_end - start).total_seconds() / 60
            start = piece_end                                   # 次の枠へ進む
    return cell


def report_weekday_hour(cell, full_days):
    # 時間帯ごとの「1日あたり平均分」：7曜日ぶんを足して、日数で割る
    per_hour = {}
    for h in range(4, 28):                      # 4時台〜27時台
        per_hour[h] = sum(cell[(w, h)] for w in range(7)) / len(full_days)

    print('\n[B] 時間帯別の娯楽（1日あたり平均分）')
    for h in range(4, 28):
        print(f'  {h:2d}時台 {per_hour[h]:5.1f}分 {"■" * int(per_hour[h] / 1.5)}')

    # 曜日ごとの日数を数える（月曜が何日あったか、など）
    days_per_weekday = defaultdict(int)
    for d in full_days:
        days_per_weekday[datetime.fromisoformat(d).weekday()] += 1   # その曜日の日数を1増やす
    # 曜日別の「1日平均」＝その曜日の合計分 ÷ その曜日の日数
    by_weekday = {}
    for w in range(7):
        total = sum(cell[(w, h)] for h in range(4, 28))
        by_weekday[WEEKDAYS[w]] = round(total / days_per_weekday[w])
    print('  曜日別の1日平均（分）:', by_weekday)

    # 多い順に並べて上位3つ（x[1] が分数。マイナスで大きい順）
    top3 = sorted(per_hour.items(), key=lambda x: -x[1])[:3]
    print('  多い時間帯上位3:', [(h, round(m, 1)) for h, m in top3])
    return per_hour


cell = minutes_by_weekday_hour(rows, full_days)
per_hour = report_weekday_hour(cell, full_days)

# CSV保存：曜日×時間帯で1行（時は4〜27。24〜27は深夜0〜3時）
days_per_weekday = defaultdict(int)             # 曜日ごとの日数（平均を出すため）
for d in full_days:
    days_per_weekday[datetime.fromisoformat(d).weekday()] += 1
table = []                                      # CSVの行を入れていくリスト
for w in range(7):                              # 月〜日
    for h in range(4, 28):                      # 4時台〜27時台
        total = cell[(w, h)]
        # 1つの(曜日, 時)ぶんの行 [曜日, 時, 合計分, 1日平均分] を追加
        table.append([WEEKDAYS[w], h, round(total, 1),
                      round(total / days_per_weekday[w], 2)])
save_csv(str(OUT_DIR / 'result_B_weekday_hour.csv'),
         ['曜日', '時(4〜27)', '娯楽の合計(分)', '1日あたり平均(分)'], table)


# ---------------------------------------------------------------
# C) アプリの寄与
# ---------------------------------------------------------------
def app_share(rows, days):
    """指定した日の娯楽について、アプリごとの占有率（%）を辞書で返す
    例）{'zeta': 42.6, 'YouTube': 24.9, ...}"""
    totals = defaultdict(float)                 # アプリ名 → 合計分
    for r in rows:
        if r['day4'] in days:                   # 指定した日の行だけ
            totals[r['app']] += r['sec'] / 60   # そのアプリの合計に分数を足す
    grand = sum(totals.values())                # 全アプリの合計
    # 各アプリの合計 ÷ 全体 × 100 ＝ 占有率(%)
    return {app: m / grand * 100 for app, m in totals.items()}


def report_apps(rows, over_days, normal_days):
    share_over = app_share(rows, set(over_days))        # 使いすぎの日の占有率
    share_normal = app_share(rows, set(normal_days))    # 通常の日の占有率

    print(f'\n[C] アプリの寄与（娯楽に占める%）  '
          f'使いすぎ{len(over_days)}日 / 通常{len(normal_days)}日')
    # 使いすぎの日の占有率が大きい順に、上位6アプリ
    top6 = sorted(share_over, key=lambda a: -share_over[a])[:6]
    for app in top6:
        # .get(app, 0)：通常の日に出てこないアプリは 0 として扱う
        print(f'  {app:12s} 使いすぎ{share_over[app]:5.1f}%  '
              f'通常{share_normal.get(app, 0):5.1f}%')


report_apps(rows, over_days, normal_days)

# CSV保存：娯楽アプリごとに1行（使いすぎの日／通常の日の占有率つき）
share_over = app_share(rows, set(over_days))
share_normal = app_share(rows, set(normal_days))
app_total = defaultdict(float)                  # アプリ名 → 54日の合計分
for r in rows:
    if r['day4'] in set(full_days):
        app_total[r['app']] += r['sec'] / 60    # そのアプリの合計に分数を足す
# 合計が大きい順に並べて、1アプリ1行 [アプリ, 合計分, 使いすぎ日の%, 通常日の%] を作る
table = []                                                   # CSVの行を入れるリスト（最初は空）
ranked = sorted(app_total.items(), key=lambda x: -x[1])      # (アプリ名, 合計分) を合計の大きい順に並べる
for a, m in ranked:                                          # 1アプリずつ、アプリ名 a と合計分 m に分けて取り出す
    total_min = round(m, 1)                                  # 合計分（小数1桁）
    # .get(a, 0)：辞書にそのアプリがなければ 0 にする（片方のグループで使っていないアプリ用）
    over_pct = round(share_over.get(a, 0), 1)                # 使いすぎの日の占有率(%)
    normal_pct = round(share_normal.get(a, 0), 1)            # 通常の日の占有率(%)
    table.append([a, total_min, over_pct, normal_pct])       # 1アプリぶんの行を、リストの末尾に追加
save_csv(str(OUT_DIR / 'result_C_app_share.csv'),
         ['アプリ', '合計(分・54日)', '使いすぎの日の占有率(%)', '通常の日の占有率(%)'], table)


# ---------------------------------------------------------------
# D) 連続利用の長さ
# ---------------------------------------------------------------
def session_lengths(rows, full_days):
    """同じアプリで MERGE_GAP 秒以内の再開を1回にまとめ、1回ごとの記録を返す
    返す形：[[日, アプリ名, 開始時刻, 長さ(分)], ...]"""
    full = set(full_days)

    # --- 1) 「その日の、そのアプリ」ごとに、記録を集める
    # 入れ物：キーが (日, パッケージ)、値が [(開始時刻, 秒), (開始時刻, 秒), ...] のリスト
    # 例）grouped[('2026-09-21', 'com.supercell.clashroyale')] = [(5:40, 470秒), (5:55, 30秒), ...]
    grouped = defaultdict(list)                 # 初めてのキーは自動で空リストから始まる
    app_name = {}                               # パッケージ → アプリ名（表示用）
    for r in rows:
        if r['day4'] in full:
            # そのアプリ・その日のリストに、(開始, 秒) を1つ追加する
            grouped[(r['day4'], r['package'])].append((r['t'], r['sec']))
            app_name[r['package']] = r['app']

    # --- 2) 各グループの記録を時間順に並べ、すき間が短ければ1回につなぐ
    sessions = []                               # 完成した1回ごとの記録を入れるリスト
    for (day, package), events in grouped.items():   # グループを1つずつ取り出す
        events.sort()                           # 開始時刻の早い順に並べる
        current = None                          # 今つないでいる利用 [開始, 終了, 秒]。最初は無し
        for start, sec in events:               # そのグループの記録を、時間順に1つずつ見る
            end = start + timedelta(seconds=sec)
            # 「つないでいる利用があって、前の終了から今回の開始まで MERGE_GAP 秒以内」か
            gap_ok = current and (start - current[1]).total_seconds() <= MERGE_GAP
            if gap_ok:
                # すき間が短い → 同じ1回の続き
                current[1] = max(current[1], end)     # 終了を延ばす
                current[2] += sec                     # 使った秒を足す
            else:
                # すき間が長い → 前の利用はここで終わり。確定して sessions に入れる
                if current:
                    sessions.append([day, app_name[package], current[0], current[2] / 60])
                current = [start, end, sec]           # 今回の記録から、新しい1回を始める
        # グループの最後の1回は、ループの中では確定されないので、ここで入れる
        sessions.append([day, app_name[package], current[0], current[2] / 60])
    return sessions


def report_sessions(lengths):
    p90 = np.percentile(lengths, 90)            # 上位10%の境目（長い順に10%目の長さ）
    print(f'\n[D] 連続利用 {len(lengths)}回  中央値{st.median(lengths):.1f}分 / '
          f'上位10%={p90:.0f}分以上 / 最長{max(lengths):.0f}分')

    total = sum(lengths)                        # 全部の連続利用の合計分
    for minutes in (5, 10, 15, 30, 60):
        long_ones = [x for x in lengths if x >= minutes]    # ○分以上の連続利用だけ集める
        # 回数と、娯楽時間全体に占める割合
        print(f'  {minutes}分以上: {len(long_ones)}回、'
              f'娯楽時間の{sum(long_ones) / total * 100:.0f}%')


sessions = session_lengths(rows, full_days)
lengths = [s[3] for s in sessions]              # 各回の4つ目（長さ(分)）だけ取り出したリスト
report_sessions(lengths)

# CSV保存：連続利用1回につき1行（開始が早い順）
sessions.sort(key=lambda s: s[2])               # s[2] は開始時刻。早い順に並べる
table = []
for day, app, start, minutes in sessions:       # 1回ぶんを、4つの変数に分けて受け取る
    table.append([day, app, start.isoformat(), round(minutes, 2)])
save_csv(str(OUT_DIR / 'result_D_sessions.csv'),
         ['日(4時区切り)', 'アプリ', '開始時刻', '長さ(分)'], table)


# ---------------------------------------------------------------
# 保存：次の手順で使う
# ---------------------------------------------------------------
saved = {
    'daily': {d: round(day_min[d], 1) for d in all_days},
    'hour': {h: round(m, 1) for h, m in per_hour.items()},
}
with open(str(OUT_DIR / 'step3_data.json'), 'w') as f:
    json.dump(saved, f, ensure_ascii=False)
