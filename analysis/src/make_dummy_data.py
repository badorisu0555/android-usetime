# ==== ダミーデータ作成：ActivityWatch(Android)の書き出しと同じ形のJSONを、乱数で作る ====
# 個人の利用履歴は公開しないので、同じ形式の「それらしいデータ」を作って、分析コードが動くことを確かめられるようにする。
#   ・56日分（初日と最終日は途中から/途中まで。実データと同じ状況）
#   ・約4割の日は「使いすぎの日（娯楽が240分超）」になるようにする
#   ・乱数の種を固定しているので、何回実行しても同じデータになる
# 出力：data/sample/aw-buckets-export.json（本体）と aw-buckets-export-oldest.json（ロック解除の補完用）
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent       # リポジトリの直下
OUT_DIR = ROOT / 'data' / 'sample'
OUT_DIR.mkdir(parents=True, exist_ok=True)

JST = timezone(timedelta(hours=9))                  # 日本時間
UTC = timezone.utc
rng = random.Random(42)                             # 乱数の種を固定

N_DAYS = 56
FIRST_DAY = datetime(2026, 1, 5, 4, 0, tzinfo=JST)           # 1日目の朝4:00（1日の区切り）
RECORD_START = datetime(2026, 1, 5, 11, 22, tzinfo=JST)      # 記録の開始（初日は昼から）
RECORD_END = FIRST_DAY + timedelta(days=N_DAYS - 1, hours=19, minutes=53)   # 記録の終了（最終日は23:53まで）

# 娯楽アプリ：(パッケージ, アプリ名, 通常の日の出やすさ, 使いすぎの日の出やすさ, 1回の長さの目安[分])
ENT_APPS = [
    ('com.scatterlab.messenger',            'zeta',        3.0, 8.0, 16),
    ('com.google.android.youtube',          'YouTube',     4.0, 4.0, 12),
    ('com.supercell.clashroyale',           'クラロワ',     4.0, 2.0, 7),
    ('com.instagram.android',               'Instagram',   2.0, 1.0, 5),
    ('com.twitter.android',                 'X',           2.0, 1.0, 5),
    ('com.amazon.avod.thirdpartyclient',    'Prime Video', 0.3, 2.0, 30),
    ('jp.unext.mediaplayer',                'U-NEXT',      0.1, 0.2, 25),
]
# 娯楽以外のアプリ：(パッケージ, アプリ名)
OTHER_APPS = [
    ('com.sec.android.app.launcher',        'One UIホーム'),
    ('com.android.chrome',                  'Chrome'),
    ('jp.naver.line.android',               'LINE'),
    ('com.google.android.apps.maps',        'マップ'),
    ('com.anthropic.claude',                'Claude'),
    ('com.amazon.kindle',                   'Kindle'),
]

# 使い始める時刻の出やすさ（4〜27時。24〜27は深夜0〜3時）
def hour_weights(heavy):
    w = {}
    for h in range(4, 28):
        if 6 <= h < 9:
            w[h] = 3.0                               # 朝
        elif 9 <= h < 18:
            w[h] = 3.0 if heavy else 1.0             # 日中：使いすぎの日は日中から使う
        elif 18 <= h < 19:
            w[h] = 2.0
        elif 19 <= h < 22:
            w[h] = 6.0                               # 夜
        elif 22 <= h < 24:
            w[h] = 3.0
        elif 24 <= h < 27:
            w[h] = 1.5 if heavy else 0.4             # 深夜
        else:
            w[h] = 0.05
    return w


def pick(weights):
    """辞書 {候補: 重み} から、重みに比例して1つ選ぶ"""
    keys = list(weights.keys())
    return rng.choices(keys, weights=[weights[k] for k in keys])[0]


def iso_z(t):
    """datetime → ActivityWatchの形式（UTC、ミリ秒、末尾Z）"""
    return t.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.') + f'{t.microsecond // 1000:03d}Z'


events = []             # 前面アプリのイベント [(開始, 秒, パッケージ, アプリ名)]
unlock_times = []       # ロック解除の時刻
day_totals = []         # 確認用：日ごとの娯楽の分

for i in range(N_DAYS):
    day_start = FIRST_DAY + timedelta(days=i)        # その日の朝4:00
    heavy = rng.random() < 0.42                      # 約4割が「使いすぎの日」
    target = rng.uniform(260, 430) if heavy else rng.uniform(70, 235)   # その日の娯楽の目標（分）
    app_w = {a[0]: (a[3] if heavy else a[2]) for a in ENT_APPS}
    app_info = {a[0]: a for a in ENT_APPS}

    # --- 1) 娯楽の「連続利用」を、目標の分に届くまで作る ---
    sessions = []                                    # [開始時刻, 長さ(分), パッケージ, アプリ名]
    made = 0.0
    while made < target:
        pkg = pick(app_w)
        _, name, _, _, mean_len = app_info[pkg]
        length = max(1.0, rng.gammavariate(1.6, mean_len / 1.6))        # 長さは、短いものが多く、たまに長い
        hour = pick(hour_weights(heavy))
        start = day_start + timedelta(hours=hour - 4, minutes=rng.uniform(0, 59.9))
        sessions.append([start, length, pkg, name])
        made += length
    sessions.sort(key=lambda s: s[0])
    day_totals.append(made)

    # --- 2) 並べる：前の利用が終わるまで次を始めない。間に娯楽以外のアプリを挟む ---
    cursor = day_start
    day_limit = day_start + timedelta(hours=24 + 0.5)                   # 朝4時を少しまたぐのはOK
    for start, length, pkg, name in sessions:
        start = max(start, cursor + timedelta(seconds=rng.uniform(20, 240)))
        if start > day_limit:
            continue
        unlock_times.append(start - timedelta(seconds=1))               # 使い始めにロック解除
        # 娯楽以外のアプリを1〜3回、短く挟む
        for _ in range(rng.randint(1, 3)):
            opkg, oname = rng.choice(OTHER_APPS)
            dur = rng.uniform(5, 120)
            events.append((cursor, dur, opkg, oname))
            cursor += timedelta(seconds=dur + rng.uniform(1, 15))
        start = max(start, cursor)
        # 連続利用を、15〜180秒のイベントに刻む（すき間は20秒以内＝60秒以内の再開なので「1回」にまとまる）
        remain = length * 60
        t = start
        while remain > 0:
            dur = min(remain, rng.uniform(15, 180))
            events.append((t, dur, pkg, name))
            t += timedelta(seconds=dur + rng.uniform(0, 20))
            remain -= dur
        cursor = t

    # --- 3) 日中のロック解除（忙しさの目安）：1日10〜40回、6〜27時にばらまく ---
    for _ in range(rng.randint(10, 40)):
        unlock_times.append(day_start + timedelta(hours=rng.uniform(2, 23), seconds=rng.uniform(0, 59)))

# 記録の範囲外（初日の昼より前、最終日の23:53より後）は捨てる
events = [e for e in events if RECORD_START <= e[0] < RECORD_END]
unlock_times = [t for t in unlock_times if RECORD_START <= t < RECORD_END]
events.sort(key=lambda e: e[0])
unlock_times.sort()


def bucket(bucket_id, btype, event_list):
    """ActivityWatchの1つのバケットの形にする（メタ情報は最小限）"""
    return {'id': bucket_id, 'type': btype, 'client': 'aw-android', 'hostname': 'dummy-phone',
            'created': iso_z(RECORD_START), 'data': {}, 'last_updated': None,
            'metadata': {}, 'events': event_list}


app_events = []
for n, (t, dur, pkg, name) in enumerate(events):
    app_events.append({'id': n + 1, 'timestamp': iso_z(t), 'duration': round(dur, 3),
                       'data': {'app': name, 'classname': pkg + '.MainActivity', 'package': pkg}})

# ロック解除：本体ファイルは一部の日（10〜13日目）が欠けている状態にして、最古のファイルで補う流れを再現する
def day_index(t):
    return int((t - FIRST_DAY) / timedelta(days=1))

unlock_main = []
unlock_oldest = []
for n, t in enumerate(unlock_times):
    ev = {'id': 100000 + n, 'timestamp': iso_z(t), 'duration': 0.0, 'data': {}}
    if not (10 <= day_index(t) <= 13):
        unlock_main.append(ev)
    if day_index(t) <= 20:
        unlock_oldest.append(ev)

# Webバケット：分析では使わない（URLが入るので）。形だけ、ダミーを少し入れる
web_events = [{'id': 200000 + k, 'timestamp': iso_z(RECORD_START + timedelta(hours=k * 7)), 'duration': 8.0,
               'data': {'audible': False, 'browser': 'com.android.chrome', 'incognito': False,
                        'title': '', 'url': 'example.com/page' + str(k)}} for k in range(20)]

main = {'buckets': {
    'aw-watcher-android': bucket('aw-watcher-android', 'currentwindow', app_events),
    'aw-watcher-android-unlock': bucket('aw-watcher-android-unlock', 'os.lockscreen.unlocks', unlock_main),
    'aw-watcher-android-web': bucket('aw-watcher-android-web', 'web.tab.current', web_events),
}}
oldest = {'buckets': {
    'aw-watcher-android-unlock': bucket('aw-watcher-android-unlock', 'os.lockscreen.unlocks', unlock_oldest),
}}

with open(OUT_DIR / 'aw-buckets-export.json', 'w', encoding='utf-8') as f:
    json.dump(main, f, ensure_ascii=False)
with open(OUT_DIR / 'aw-buckets-export-oldest.json', 'w', encoding='utf-8') as f:
    json.dump(oldest, f, ensure_ascii=False)

over = sum(1 for m in day_totals[1:-1] if m > 240)
print(f'ダミーデータを作成：{N_DAYS}日、前面アプリ {len(app_events):,} 件、ロック解除 {len(unlock_main):,}件（本体）/{len(unlock_oldest):,}件（最古）')
print(f'目標の娯楽が240分超の日：{over}日 / {N_DAYS - 2}日（初日・最終日を除く）  → {OUT_DIR}')
